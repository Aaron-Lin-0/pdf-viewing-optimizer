"""Optional native drawing analysis and exact signatures for Direct optimization."""

from array import array
import ctypes
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
import re
import struct
import subprocess
from time import perf_counter

from lossless_verify import MAX_OBJECTS, _ExactFloat, building_object_cache
from navigation import Graph
from pdf_runtime import DiskBudgetExceeded, TimeBudgetExceeded, _run, filehash
from pypdf.filters import MAX_DECLARED_STREAM_LENGTH
from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, EncodedStreamObject,
                           FloatObject, IndirectObject, NameObject, NumberObject, TextStringObject)


MAX_INPUT_BYTES = 1 << 20
MAX_FORM_CALLS = 16_384
MISSING_DECIMAL = object()
DIGEST = ctypes.c_ubyte * 32
FORM_CALL = ctypes.c_uint32 * 5
RESOURCE_USE = ctypes.c_uint32 * 4
MAX_RESOURCE_USES = 4096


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
        self.pixel_encoder = getattr(self.library, 'pdf_bitmap_encode_pixels_v1', None)
        if self.pixel_encoder is not None:
            self.pixel_encoder.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_ubyte),
                ctypes.POINTER(ctypes.c_ubyte)]
            self.pixel_encoder.restype = ctypes.c_size_t
            self.identity['pixel_encoder'] = 'bitmap-encode-pixels-1'
        scan = getattr(self.library, 'pdf_bitmap_drawing_resources_v1', None)
        self.drawings = RustDrawingScanner(scan) if scan is not None else None
        if self.drawings is not None:
            self.identity['drawing_scanner'] = 'bitmap-drawing-resources-1'
        snapshot = getattr(self.library, 'pdf_bitmap_snapshot_object_v1', None)
        self.snapshot_scanner = RustSnapshotScanner(snapshot) if snapshot is not None else None
        if self.snapshot_scanner is not None:
            self.identity['snapshot_scanner'] = 'bitmap-snapshot-object-1'
            check = getattr(self.library, 'pdf_bitmap_check_index_v1', None)
            rows = getattr(self.library, 'pdf_bitmap_index_rows_v1', None)
            if check is not None and rows is not None:
                self.snapshot_scanner.index = RustFlatIndex(check, rows)
                self.identity['flat_index'] = 'bitmap-flat-index-1'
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

    def encode_pixels(self, bitmap):
        """Borrow PDFium's top-down BGR buffer only for the synchronous call."""
        if (self.pixel_encoder is None or bitmap.rev_byteorder or bitmap.format not in (1, 2, 3, 4)
                or bitmap.width <= 0 or bitmap.height <= 0 or bitmap.stride <= 0
                or bitmap.width * bitmap.height > 40_000_000):
            return None
        bound = self.bound(bitmap.width * bitmap.height * 3)
        if not bound:
            return None
        output = ctypes.create_string_buffer(bound)
        digest = DIGEST()
        channels = ctypes.c_ubyte()
        length = self.pixel_encoder(bitmap.buffer, ctypes.sizeof(bitmap.buffer), bitmap.width, bitmap.height,
                                    bitmap.stride, bitmap.format, output, bound, digest, ctypes.byref(channels))
        if not length:
            return None
        if length > bound or channels.value not in (1, 3):
            raise ValueError('Invalid Rust bitmap encoder result.')
        return ctypes.string_at(output, length), bytes(digest).hex(), 'L' if channels.value == 1 else 'RGB'


class RustFlatIndex:
    """Compare qpdf's whole index in one native call and format dense rows."""

    def __init__(self, check, rows):
        self.check, self.rows = check, rows
        check.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        rows.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        check.restype = rows.restype = ctypes.c_int

    @staticmethod
    def _offsets(entries):
        if not 0 < len(entries) <= MAX_OBJECTS:
            return None
        try:
            values = array('Q', (entries[n] for n in range(1, len(entries)+1)))
        except (KeyError, OverflowError, TypeError):
            return None
        return values if values.itemsize == 8 else None

    def matches(self, entries, text):
        offsets = self._offsets(entries)
        if offsets is None or not text.isascii():
            return False
        data = text.encode('ascii')
        return self.check(data, len(data), *offsets.buffer_info()) == 1

    def format_rows(self, entries):
        offsets = self._offsets(entries)
        if offsets is None:
            return None
        buf = ctypes.create_string_buffer(len(offsets)*20)
        if self.rows(*offsets.buffer_info(), buf, len(buf)) == 1:
            return buf.raw
        return None


class RustSnapshotScanner:
    """Decode one bounded object from a reader's own index and bytes."""

    # ABI shared with rust/snapshot_objects.rs. Each record is a tag and two
    # byte offsets relative to the indexed object, including the outer << >>.
    RECORD = struct.Struct('=III')
    CAPACITY = 257
    ESCAPE = re.compile(rb'\\([\\()])')

    def __init__(self, scan):
        self.index = None
        self.scan = scan
        scan.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32,
                         ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t]
        scan.restype = ctypes.c_int
        self.records = (ctypes.c_uint32 * (3 * self.CAPACITY))()
        self.buffer = memoryview(self.records).cast('B')

    def parse(self, data, number, reader, keys=None):
        if not data or not 0 < number <= 0xffffffff:
            return None
        count = self.scan(ctypes.byref(ctypes.c_ubyte.from_buffer(data)), len(data),
                          number, self.records, self.CAPACITY)
        if count == -1:
            return None
        if not 2 <= count <= self.CAPACITY:
            raise ValueError('Invalid Rust snapshot record count.')
        # Slice a small bytes object for each token instead of constructing
        # memoryviews and copying them individually. Leave stream data in place.
        last = self.RECORD.unpack_from(self.buffer, (count - 1) * self.RECORD.size)
        syntax_end = last[1] if last[0] == 12 else last[2]
        if not 0 < syntax_end <= min(len(data), 16384):
            raise ValueError('Invalid Rust snapshot syntax bounds.')
        syntax = bytes(data[:syntax_end])
        records = self.RECORD.iter_unpack(self.buffer[:count * self.RECORD.size])
        first, start, previous = next(records)
        if first != 8 or previous != start + 2 or data[start:previous] != b'<<':
            raise ValueError('Invalid Rust snapshot dictionary header.')
        # Only immutable dictionary keys are interned, for this reader alone.
        if keys is None:
            keys = {}
        stack = []
        current = DictionaryObject()
        key = None
        for tag, start, end in records:
            if not previous <= start <= end <= syntax_end:
                raise ValueError('Invalid Rust snapshot value span.')
            previous = end
            if tag == 1:
                raw = syntax[start:end]
                if key is None and isinstance(current, dict):
                    key = keys.get(raw)
                    if key is None:
                        key = NameObject(raw.replace(b'#23', b'#').decode('ascii'))
                        if len(keys) < 512:
                            keys[raw] = key
                    if key in current:
                        raise ValueError('Duplicate Rust snapshot dictionary key.')
                    continue
                value = NameObject(raw.replace(b'#23', b'#').decode('ascii'))
            elif tag == 2:
                # Rust already proved the integer grammar and length. Parse
                # once, still creating a distinct pypdf object for each value.
                value = int.__new__(NumberObject, syntax[start:end])
            elif tag == 3:
                value = _ExactFloat(syntax[start:end])
            elif tag == 4:
                value = IndirectObject(int(syntax[start:end]), 0, reader)
            elif tag == 5:
                literal = syntax[start:end]
                if b'\\' in literal:
                    literal = self.ESCAPE.sub(rb'\1', literal)
                # Rust accepts only printable ASCII, where PDFDocEncoding is
                # identical. Preserve pypdf's original bytes and encoding flags
                # without its Python character-by-character encoding probe.
                value = str.__new__(TextStringObject, literal.decode('ascii'))
                value._original_bytes = literal
                value.autodetect_pdfdocencoding = True
                value.autodetect_utf16 = False
                value.utf16_bom = b''
            elif tag in (6, 7):
                value = BooleanObject(tag == 6)
            elif tag in (8, 10):
                stack.append((current, key))
                current = DictionaryObject() if tag == 8 else ArrayObject()
                key = None
                continue
            elif tag in (9, 11):
                if key is not None or (tag == 9) != isinstance(current, dict):
                    raise ValueError('Invalid Rust snapshot container.')
                if not stack:
                    break
                value = current
                current, key = stack.pop()
            else:
                raise ValueError('Unknown Rust snapshot value.')
            if isinstance(current, list):
                current.append(value)
            elif key is not None:
                dict.__setitem__(current, key, value)
                key = None
            else:
                raise ValueError('Missing Rust snapshot key.')
        else:
            raise ValueError('Incomplete Rust snapshot dictionary.')

        payload = next(records, None)
        if payload is None:
            kind = current.get('/Type')
            if not isinstance(kind, NameObject) or kind != '/Annot':
                raise ValueError('Unexpected Rust snapshot object type.')
            return current
        tag, start, end = payload
        length = current.get('/Length')
        encoding = current.get('/Filter')
        if (tag != 12 or next(records, None) is not None or not previous <= start <= end <= len(data)
                or not isinstance(length, NumberObject) or length != end - start or length > MAX_DECLARED_STREAM_LENGTH
                or not isinstance(encoding, NameObject) or encoding != '/FlateDecode'):
            raise ValueError('Invalid Rust snapshot stream.')
        del current['/Length']
        stream = EncodedStreamObject()
        stream.update(current)
        stream._data = bytes(data[start:end])
        return stream

    def preload(self, reader, check, counts):
        """Leave unsupported objects uncached for the full strict reader."""
        offsets = reader.xref.get(0, {})
        if (not isinstance(reader.stream, BytesIO) or reader.xref_objStm or '/Prev' in reader.trailer
                or len(offsets) > MAX_OBJECTS or any(g and rows for g, rows in reader.xref.items())):
            return
        positions = sorted((offset, number) for number, offset in offsets.items())
        loaded = 0
        keys = {}
        with building_object_cache(), reader.stream.getbuffer() as data:
            for i, (offset, number) in enumerate(positions):
                if i % 4096 == 0:
                    check()
                limit = positions[i + 1][0] if i + 1 < len(positions) else reader._startxref
                if not 0 < offset < limit <= len(data) or (0, number) in reader.resolved_objects:
                    continue
                with data[offset:limit] as block:
                    obj = self.parse(block, number, reader, keys)
                if obj is not None:
                    reader.cache_indirect_object(0, number, obj)
                    loaded += 1
        counts.update(indexed=len(positions), rust_objects=loaded, python_objects=len(positions)-loaded)


class RustDrawingScanner:
    """Extract resource operands for one complete path stream at a time."""

    def __init__(self, scan):
        self.scan = scan
        self.scan.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(RESOURCE_USE), ctypes.c_size_t]
        self.scan.restype = ctypes.c_int
        self.records = (RESOURCE_USE * MAX_RESOURCE_USES)()
        self.counts = {'rust_streams': 0, 'python_streams': 0, 'rust_bytes': 0}

    def operations(self, content):
        data = content.get_data()
        count = -1
        if len(data) <= MAX_INPUT_BYTES:
            count = self.scan(data, len(data), self.records, MAX_RESOURCE_USES)
        if count == -1:
            self.counts['python_streams'] += 1
            return content.operations
        if not 0 <= count <= MAX_RESOURCE_USES:
            raise ValueError('Invalid Rust drawing resource count.')
        # Copy all results before following a Form reference. A recursive scan
        # reuses the scratch buffer and must not overwrite the parent's records.
        uses = []
        previous = 0
        for index in range(count):
            first, last, start, end = self.records[index]
            if not previous <= start < end <= len(data):
                raise ValueError('Invalid Rust drawing operator span.')
            op = data[start:end]
            if op in (b'Do', b'gs'):
                if not previous <= first < last < start or data[first:first+1] != b'/':
                    raise ValueError('Invalid Rust drawing name span.')
                operands = [NameObject(data[first:last].decode('ascii'))]
            elif op in (b'G', b'g', b'RG', b'rg', b'K', b'k') and first == last == 0:
                operands = []
            else:
                raise ValueError('Invalid Rust drawing resource operator.')
            uses.append((operands, op))
            previous = end
        self.counts['rust_streams'] += 1
        self.counts['rust_bytes'] += len(data)
        return uses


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
