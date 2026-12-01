"""Optional native drawing analysis and exact signatures for Direct optimization."""

import ctypes
from decimal import Decimal
import os
from pathlib import Path
import subprocess
from time import perf_counter

from lossless_verify import _ExactFloat
from navigation import Graph
from pdf_runtime import DiskBudgetExceeded, TimeBudgetExceeded, _run, filehash
from pypdf.generic import FloatObject, NumberObject


MAX_INPUT_BYTES = 1 << 20
MAX_FORM_CALLS = 16_384
MISSING_DECIMAL = object()
DIGEST = ctypes.c_ubyte * 32
FORM_CALL = ctypes.c_uint32 * 5


def configured_library():
    requested = os.environ.get('PDF_RUST_BACKEND')
    if requested:
        return Path(requested).resolve(strict=True)
    return None


def backend_identity(path):
    return {'abi': 'direct-rust-1', 'library_sha256': filehash(path)}


class FlpdfPacker:
    @classmethod
    def configured(cls):
        path = os.environ.get('PDF_RUST_PACKER')
        return cls(Path(path).resolve(strict=True)) if path else None

    def __init__(self, path):
        self.path = path
        self.identity = {'abi': 'flpdf-pack-1', 'executable_sha256': filehash(path)}

    def check_identity(self):
        if filehash(self.path) != self.identity['executable_sha256']:
            raise ValueError('The Rust packer changed during optimization.')

    def try_pack(self, source, destination, budget, report, verify):
        """Return proof for smaller, independently verified bytes or use qpdf."""
        self.check_identity()
        if destination.exists() or destination.is_symlink():
            raise FileExistsError('Rust packing destination already exists.')
        attempt = report['packing'] = {'engine': 'qpdf', 'attempted': 'flpdf'}
        budget.check('Rust packing', (destination.parent,))
        started = perf_counter()
        try:
            result = _run([str(self.path), str(source), str(destination)], 1800, budget, 'flpdf packing',
                          capture_output=True, text=True, errors='replace',
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            attempt['flpdf_wall_seconds'] = perf_counter() - started
            if result.returncode or result.stderr.strip():
                raise ValueError(result.stderr.strip()[-1000:] or f'flpdf exited with status {result.returncode}.')
            budget.check('Rust-packed candidate verification', (destination.parent,))
            if destination.stat().st_size >= source.stat().st_size:
                raise ValueError('The Rust-packed candidate did not shrink the intermediate.')
            saved_hash = filehash(destination)
            proof = verify(destination)
            if filehash(destination) != saved_hash:
                raise ValueError('The Rust-packed candidate changed during verification.')
        except (TimeBudgetExceeded, DiskBudgetExceeded):
            raise
        except Exception as error:
            self.check_identity()
            destination.unlink(missing_ok=True)
            attempt['fallback_reason'] = str(error)
            print('flpdf packing declined. Trying qpdf.', flush=True)
            return None
        self.check_identity()
        attempt.update(engine='flpdf', verified_sha256=saved_hash)
        return proof


class RustBitmapDeflater:
    @classmethod
    def configured(cls):
        path = os.environ.get('PDF_RUST_BITMAP_DEFLATE')
        return cls(Path(path).resolve(strict=True)) if path else None

    def __init__(self, path):
        self.path = path
        self.identity = {'abi': 'bitmap-deflate-1', 'library_sha256': filehash(path)}
        try:
            self.library = ctypes.CDLL(str(path))
            self.bound = self.library.pdf_bitmap_deflate_bound_v1
            self.encode = self.library.pdf_bitmap_deflate_v1
        except (OSError, AttributeError) as error:
            raise ValueError('Could not load Rust bitmap compression. Rebuild with flpdf-pack.') from error
        self.bound.argtypes = [ctypes.c_size_t]
        self.bound.restype = ctypes.c_size_t
        self.encode.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        self.encode.restype = ctypes.c_size_t
        self.check_identity()

    def check_identity(self):
        if filehash(self.path) != self.identity['library_sha256']:
            raise ValueError('The Rust bitmap compressor changed during optimization.')

    def compress(self, raw):
        bound = self.bound(len(raw))
        if not bound:
            return None
        output = ctypes.create_string_buffer(bound)
        length = self.encode(raw, len(raw), output, bound)
        return ctypes.string_at(output, length) if 0 < length <= bound else None


class RustArrayDigest:
    def __init__(self, library):
        self.library = ctypes.CDLL(str(Path(library).resolve(strict=True)))
        self.digest = self._digest_function('pdf_nav_array_digest_v1')

    def _digest_function(self, name):
        function = getattr(self.library, name)
        function.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_ubyte)]
        function.restype = ctypes.c_int
        return function

    def __call__(self, tokens):
        payload = ' '.join(tokens).encode('ascii')
        output = DIGEST()
        if self.digest(payload, len(payload), output) != 1:
            return None
        return bytes(output).hex()


class RustNavigationGraph(Graph):
    def __init__(self, reader, digest_array, counts):
        super().__init__(reader)
        self.digest_array = digest_array
        self.counts = counts

    def _array_digest(self, obj):
        if len(obj) >= 4:
            tokens = []
            for value in obj:
                if type(value) not in (NumberObject, FloatObject, _ExactFloat):
                    break
                exact = getattr(value, 'exact_decimal', MISSING_DECIMAL)
                if exact is MISSING_DECIMAL:
                    tokens.append(str(int(value)) if type(value) is NumberObject else str(value))
                elif type(exact) is Decimal:
                    tokens.append(str(exact))
                else:
                    break
            else:
                digest = self.digest_array(tokens)
                if digest is not None:
                    self.counts['arrays'] += 1
                    self.counts['values'] += len(tokens)
                    return digest
        return super()._array_digest(obj)


class RustDirectBackend(RustArrayDigest):
    def __init__(self, library):
        self.path = library
        self.identity = backend_identity(library)
        try:
            super().__init__(library)
            self.ink = self._digest_function('pdf_ink_body_digest_v1')
            self.calls = self.library.pdf_form_call_spans_v1
        except (OSError, AttributeError) as error:
            raise ValueError('Could not load the Direct Rust backend. Rebuild the optimizer and its sibling library.') from error
        self.calls.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(FORM_CALL), ctypes.c_size_t]
        self.calls.restype = ctypes.c_int
        self.counts = dict(arrays=0, values=0, form_containers=0, form_calls=0, ink_bodies=0)
        self.check_identity()

    def check_identity(self):
        if backend_identity(self.path) != self.identity:
            raise ValueError('The Rust backend changed during optimization.')

    def graph(self, reader):
        return RustNavigationGraph(reader, self, self.counts)

    def ink_digest(self, body):
        output = DIGEST()
        if self.ink(body, len(body), output) != 1:
            return None
        self.counts['ink_bodies'] += 1
        return bytes(output).hex()

    def form_calls(self, data):
        if not 25 <= len(data) <= MAX_INPUT_BYTES:
            return None
        capacity = min(MAX_FORM_CALLS, len(data) // 25)
        spans = (FORM_CALL * capacity)()
        count = self.calls(data, len(data), spans, capacity)
        if not count:
            return None
        if not 0 < count <= capacity:
            raise ValueError('Rust returned an invalid Form call count.')
        result = []
        cursor = 0
        for start, matrix_end, name_start, name_end, end in spans[:count]:
            if start != cursor or not start + 2 < matrix_end < name_start < name_end < end <= len(data):
                raise ValueError('Rust returned an invalid Form call span.')
            result.append((data[start:end], data[start + 2:matrix_end], data[name_start:name_end]))
            cursor = end
        if cursor != len(data):
            raise ValueError('Rust returned an incomplete Form call stream.')
        self.counts['form_containers'] += 1
        self.counts['form_calls'] += count
        return result
