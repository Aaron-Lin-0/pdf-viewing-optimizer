"""Check batched Rust PDF token decoding against the pinned strict reader."""

import argparse
from contextlib import nullcontext
import ctypes
import json
from pathlib import Path
from struct import pack, unpack
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pypdf
from pypdf.generic import NameObject, TextStringObject
from pypdf.generic import _data_structures as structure

from pdf_runtime import filehash
from tools.normalize_boox import open_direct_input
from tools.rust_probe_process import RustProbeProcess


MAX_TOKEN_BYTES = 16 * 1024
MAX_BATCH_BYTES = 1 << 20
MAX_BATCH_TOKENS = 4096


def token_lengths(tokens):
    lengths = [len(token) for token in tokens]
    size = sum(lengths)
    if len(tokens) > MAX_BATCH_TOKENS or size > MAX_BATCH_BYTES:
        raise ValueError('Rust token batch exceeds its input limit.')
    return lengths, size


def token_results(lengths, decoded_lengths, output):
    decoded = []
    offset = 0
    for length, decoded_length in zip(lengths, decoded_lengths, strict=True):
        if decoded_length == -1:
            decoded.append(None)
        elif 0 <= decoded_length <= length:
            decoded.append(bytes(output[offset:offset + decoded_length]))
        else:
            raise ValueError('Rust returned an invalid token payload length.')
        offset += length
    return decoded


class RustTokenDecoder:
    def __init__(self, library):
        self.library = ctypes.CDLL(str(Path(library).resolve(strict=True)))
        self.decode = self.library.pdf_decode_tokens_v1
        self.decode.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint32),
                                ctypes.c_size_t, ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(ctypes.c_int32)]
        self.decode.restype = ctypes.c_int

    def __call__(self, tokens):
        if not tokens:
            return []
        lengths, size = token_lengths(tokens)
        payload = b''.join(tokens)
        encoded_lengths = (ctypes.c_uint32 * len(tokens))(*lengths)
        output = (ctypes.c_ubyte * size)()
        decoded_lengths = (ctypes.c_int32 * len(tokens))()
        if self.decode(payload, size, encoded_lengths, len(tokens), output, decoded_lengths) != 1:
            raise ValueError('Rust rejected the token batch framing.')

        return token_results(lengths, decoded_lengths, output)


def executable_token_decoder(worker, tokens):
    if not tokens:
        return []
    lengths, size = token_lengths(tokens)
    count = len(lengths)
    request = pack(f'<{count + 1}I', count, *lengths) + b''.join(tokens)
    result = worker.request(request, count * 4 + size)
    if len(result) != count * 4 + size:
        raise ValueError('Rust executable returned an invalid token batch.')
    decoded_lengths = unpack(f'<{count}i', result[:count * 4])
    return token_results(lengths, decoded_lengths, result[count * 4:])


def compare_tokens(source, decode):
    counts = {kind: {'matched': 0, 'python_only': 0} for kind in ('name', 'literal')}
    pending = []
    pending_bytes = 0
    batches = 0

    def flush():
        nonlocal pending_bytes, batches
        if not pending:
            return
        decoded = decode([raw for _, raw, _ in pending])
        for (kind, _, expected), result in zip(pending, decoded, strict=True):
            if result is None:
                counts[kind]['python_only'] += 1
            elif result == expected:
                counts[kind]['matched'] += 1
            else:
                raise ValueError(f'Rust {kind} payload differs from the strict Python parser.')
        pending.clear()
        pending_bytes = 0
        batches += 1

    def record(stream, start, kind, expected=None):
        nonlocal pending_bytes
        end = stream.tell()
        length = end - start
        if not 0 < length <= MAX_TOKEN_BYTES:
            counts[kind]['python_only'] += 1
            return
        stream.seek(start)
        try:
            raw = stream.read(length)
        finally:
            stream.seek(end)
        if len(raw) != length:
            raise ValueError('Python parser token span changed while reading the PDF.')
        if len(pending) >= MAX_BATCH_TOKENS or pending_bytes + length > MAX_BATCH_BYTES:
            flush()
        pending.append((kind, raw, NameObject.unnumber(raw) if kind == 'name' else expected))
        pending_bytes += length

    python_name = NameObject.read_from_stream
    python_literal = structure.read_string_from_stream

    def read_name(stream, pdf):
        start = stream.tell()
        result = python_name(stream, pdf)
        record(stream, start, 'name')
        return result

    def read_literal(stream, forced_encoding=None):
        start = stream.tell()
        result = python_literal(stream, forced_encoding)
        raw = result.original_bytes if isinstance(result, TextStringObject) else bytes(result)
        record(stream, start, 'literal', raw)
        return result

    with (patch.object(NameObject, 'read_from_stream', staticmethod(read_name)),
          patch.object(structure, 'read_string_from_stream', read_literal),
          open_direct_input(source) as (reader, policy)):
        pages = len(reader.pages)
    flush()
    return {'pages': pages, 'source_policy': policy, 'pypdf': pypdf.__version__, 'batches': batches, 'tokens': counts}


def check_tokens(source, library=None, *, executable=None):
    if pypdf.__version__ != '6.10.0':
        raise ValueError('The Rust token probe requires the pinned pypdf 6.10.0 parser.')
    if (library is None) == (executable is None):
        raise ValueError('Select one Rust library or executable.')
    source, native = Path(source), Path(library or executable)
    source_hash, native_hash = filehash(source), filehash(native)
    context = (RustProbeProcess(native, 'tokens') if executable else nullcontext(RustTokenDecoder(native)))
    with context as engine:
        decode = (lambda tokens: executable_token_decoder(engine, tokens)) if executable else engine
        report = compare_tokens(source, decode)
    if filehash(source) != source_hash or filehash(native) != native_hash:
        raise ValueError('The PDF or Rust binary changed during the probe.')
    identity = {'executable_sha256' if executable else 'library_sha256': native_hash}
    return {'source_sha256': source_hash, **identity, **report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    backend = parser.add_mutually_exclusive_group(required=True)
    backend.add_argument('--library', type=Path)
    backend.add_argument('--executable', type=Path)
    args = parser.parse_args()
    print(json.dumps(check_tokens(args.source, args.library, executable=args.executable), indent=2))


if __name__ == '__main__':
    main()
