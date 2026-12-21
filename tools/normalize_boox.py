"""Verified snapshots for supported PDF save layouts."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
from functools import partial
from io import BytesIO
from itertools import chain
import logging
import mmap
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import monotonic

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import (ArrayObject, ByteStringObject, DictionaryObject, IndirectObject,
                           NameObject, NumberObject, StreamObject, TextStringObject)

from lossless_verify import (_StrictReader, _check_file, INCREMENTAL_WARNING, MAX_FILE_BYTES, MAX_OBJECTS, UnsupportedPDF,
                             strict_parsing, strict_reader, verify_lossless)
from navigation import Graph, _current_objects, _missing_layer_references, validate_input
from pdf_runtime import _run, build_qpdf_candidate, check_qpdf, filehash, qpdf_identity, temporary_directory


INDEX_WARNING = 'Xref table not zero-indexed. ID numbers for objects will be corrected.'
CURRENT_REVISION_POLICY = 'neopdf-current-revision-2'
FAST_WEB_VIEW_POLICY = 'fast-web-view-1'
FAST_WEB_VIEW_STREAM_POLICY = 'fast-web-view-stream-1'
CLASSIC_INCREMENTAL_POLICY = 'classic-incremental-1'
STREAM_INCREMENTAL_POLICY = 'stream-incremental-1'
UNREFERENCED_INDEX_HOLES_POLICY = 'classic-unreferenced-index-holes-1'
CLASSIC_OBJECT_LINE_POLICY = 'classic-object-line-prefix-1'


class UnsupportedExporter(UnsupportedPDF):
    """The PDF does not declare the exporter qualified for this preparation."""


class _IndexStream(UnsupportedPDF):
    """The classic-table reader encountered a cross-reference stream."""


class CurrentRevisionReader(_StrictReader):
    def _process_xref_stream(self, stream):
        trailer = {key: value for key, value in stream.items()
                   if key not in {'/Type','/W','/Index','/Length','/Filter','/DecodeParms'}}
        self.quick_trailer = getattr(self, 'quick_trailer', {})
        for key, value in trailer.items():
            self.quick_trailer.setdefault(key, value)
        return PdfReader._process_xref_stream(self, stream)


@contextmanager
def _snapshot_reader(path, reader_class=CurrentRevisionReader, *, _preload=None):
    _check_file(path)
    with reader_class(path, strict=True) as reader:
        for key, value in getattr(reader, 'quick_trailer', {}).items():
            reader.trailer.setdefault(key, value)
        if _preload is not None:
            _preload(reader)
        validate_input(reader)
        root = reader.trailer['/Root']
        if '/AcroForm' in root and '/XFA' in root['/AcroForm']:
            raise UnsupportedPDF('XFA is unsupported.')
        if len(reader.xref_objStm) + sum(map(len, reader.xref.values())) > MAX_OBJECTS:
            raise UnsupportedPDF('Current-revision object limit exceeded.')
        yield reader


@contextmanager
def current_reader(path):
    with _snapshot_reader(path) as reader:
        if not reader.metadata or reader.metadata.producer != 'NeoPdf':
            raise UnsupportedExporter('Current-revision preprocessing is restricted to NeoPdf exports.')
        yield reader


class _FastWebViewReader(CurrentRevisionReader):
    def __init__(self, *args, **kwargs):
        self.sections = []
        self.stream_sections = []
        super().__init__(*args, **kwargs)

    def _read_xref(self, stream):
        offset = stream.tell() - 1
        previous = super()._read_xref(stream)
        self.sections.append((offset, previous))
        return previous

    def _read_pdf15_xref_stream(self, stream):
        offset = stream.tell() - 1
        section = super()._read_pdf15_xref_stream(stream)
        self.stream_sections.append((offset, section.get('/Prev'), '/XRefStm' in section))
        return section


class _ClassicSaveReader(_FastWebViewReader):
    """Read classic tables newest first, including entries that free older objects."""

    allow_zero_offsets = False

    def __init__(self, *args, **kwargs):
        self.bindings = {}
        self.zero_offset_rows = {}
        self.entry_count = 0
        super().__init__(*args, **kwargs)

    def _read_xref(self, stream):
        offset = stream.tell() - 1
        expected = self.sections[-1][1] if self.sections else self._startxref
        if offset != expected:
            raise UnsupportedPDF('Classic save has an inexact cross-reference offset.')
        previous = super()._read_xref(stream)
        if previous is not None and (not isinstance(previous, int) or not 0 < previous < offset):
            raise UnsupportedPDF('Classic save requires a strictly descending cross-reference chain.')
        if previous is None and self._empty_table:
            raise UnsupportedPDF('The base cross-reference table is empty.')
        return previous

    def _read_pdf15_xref_stream(self, stream):
        raise _IndexStream('This incremental save uses a cross-reference stream.')

    def _read_standard_xref_table(self, stream):
        table_offset = stream.tell() - 1
        if not re.fullmatch(rb'ref[ \t]*\r?\n', stream.readline(64)):
            raise UnsupportedPDF('Unsupported classic cross-reference header.')
        seen = set()
        empty_prefix = False
        while True:
            position = stream.tell()
            line = stream.readline(128)
            if re.match(rb'trailer(?=[\x00\x09\x0a\x0c\x0d\x20<])', line):
                if not (seen or empty_prefix):
                    raise UnsupportedPDF('Empty classic cross-reference table.')
                self._empty_table = not seen
                stream.seek(position + len(b'trailer'))
                return
            section = re.fullmatch(rb'([0-9]{1,10})[ \t]+([0-9]{1,10})[ \t]*\r?\n', line)
            if section is None:
                raise UnsupportedPDF('Unsupported classic cross-reference subsection.')
            start, count = map(int, section.groups())
            if not count:
                if start or empty_prefix or seen:
                    raise UnsupportedPDF('Unexpected empty cross-reference subsection.')
                empty_prefix = True
                continue
            self.entry_count += count
            if self.entry_count > MAX_OBJECTS:
                raise UnsupportedPDF('Classic save cross-reference entry limit exceeded.')
            for number in range(start, start + count):
                row_offset = stream.tell()
                row = re.fullmatch(rb'([0-9]{10}) ([0-9]{5}) ([nf])(?: \r| \n|\r\n)', stream.read(20))
                if row is None or number in seen:
                    raise UnsupportedPDF('Malformed or duplicate classic cross-reference entry.')
                seen.add(number)
                offset, generation = int(row[1]), int(row[2])
                in_use = row[3] == b'n'
                hole = self.allow_zero_offsets and in_use and offset == 0
                if (generation > 65535 or (in_use and (not number or generation == 65535 or
                                                        not (hole or 0 < offset < table_offset)))):
                    raise UnsupportedPDF('Invalid classic cross-reference entry.')
                if hole and (generation != 0 or number in self.bindings):
                    raise UnsupportedPDF('Only active never-used generation-zero index holes are supported.')
                if number in self.bindings:
                    continue
                self.bindings[number] = (generation, offset if in_use and not hole else None)
                if hole:
                    self.zero_offset_rows[number, generation] = row_offset + 17
                elif in_use:
                    self.xref.setdefault(generation, {})[number] = offset

    def get_object(self, indirect_reference):
        if isinstance(indirect_reference, int):
            number, generation = indirect_reference, 0
        else:
            number, generation = indirect_reference.idnum, indirect_reference.generation
        binding = self.bindings.get(number)
        if binding is None or binding[0] != generation or binding[1] is None:
            raise UnsupportedPDF(f'Unresolved current-revision reference {number} {generation}. Re-export this PDF from its source app.')
        return super().get_object(indirect_reference)


class _IndexHoleReader(_ClassicSaveReader):
    allow_zero_offsets = True


class _ObjectLineReader(_ClassicSaveReader):
    """Allow one line ending at a recorded classic object offset."""

    def _read_xref_tables_and_trailers(self, stream, startxref, xref_issue_nr):
        self.line_prefixes = {}
        super()._read_xref_tables_and_trailers(stream, startxref, xref_issue_nr)
        if len(self.sections) != 1 or '/XRefStm' in self.trailer:
            raise UnsupportedPDF('Object line-prefix preparation requires a single classic table.')
        position = stream.tell()
        header = re.compile(rb'(\r\n|[\r\n])?([0-9]+)[ \t]+([0-9]+)[ \t]+'
                            rb'obj(?=[\x00\x09\x0a\x0c\x0d\x20()<>\[\]{}/%])')
        for number, (generation, offset) in self.bindings.items():
            if offset is None:
                continue
            stream.seek(offset)
            match = header.match(stream.read(64))
            if match is None or int(match[2]) != number or int(match[3]) != generation:
                raise UnsupportedPDF('The recorded object offset has no immediate matching header.')
            if match[1]:
                self.line_prefixes[offset] = len(match[1])
        stream.seek(position)
        if not self.line_prefixes:
            raise UnsupportedPDF('No proven object line-prefix offsets were found.')

    def read_object_header(self, stream):
        if prefix := self.line_prefixes.get(stream.tell()):
            stream.seek(prefix, 1)
        return super().read_object_header(stream)


@contextmanager
def open_classic_object_lines(path):
    with strict_parsing(), _snapshot_reader(path, _ObjectLineReader) as reader:
        yield reader


def _verify_unused_index_holes(path, reader):
    _validate_tagged_links(reader)
    numbers = {number for number, _ in reader.zero_offset_rows}
    for root in chain((reader.trailer,), _current_objects(reader)):
        pending = [root]
        while pending:
            value = pending.pop()
            if isinstance(value, IndirectObject) and value.idnum in numbers:
                raise UnsupportedPDF('An index hole is still referenced. Re-export this PDF from its source app.')
            if isinstance(value, dict):
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
    # Check the entire file, including earlier revisions that could define the object.
    gap = rb'(?:[\x00\x09\x0a\x0c\x0d\x20]|%[^\r\n]*[\r\n])+'
    header = re.compile(rb'(?<![0-9])0*([0-9]{1,10})' + gap + rb'[+-]?[0-9]+' + gap +
                        rb'obj(?=[\x00\x09\x0a\x0c\x0d\x20()<>\[\]{}/%]|$)')
    with Path(path).open('rb') as stream, mmap.mmap(stream.fileno(), length=0, access=mmap.ACCESS_READ) as data:
        if any(int(match[1]) in numbers for match in header.finditer(data)):
            raise UnsupportedPDF('An index hole has an alternate object definition. Re-export this PDF from its source app.')


@contextmanager
def open_unreferenced_index_holes(path):
    with strict_parsing(), _snapshot_reader(path, _IndexHoleReader) as reader:
        if not reader.zero_offset_rows:
            raise UnsupportedPDF('Index-hole recovery requires active zero-offset entries in classic tables.')
        _verify_unused_index_holes(path, reader)
        yield reader


@contextmanager
def open_classic_incremental(path):
    with strict_parsing(), _snapshot_reader(path, _ClassicSaveReader) as reader:
        if len(reader.sections) < 2:
            raise UnsupportedPDF('Classic incremental preparation requires an appended save.')
        _discard_absent_boox_layers(reader)
        yield reader


@contextmanager
def open_stream_incremental(path):
    with strict_parsing(), known_index_warning([]), _snapshot_reader(path) as reader:
        prev = reader.trailer.get('/Prev')
        if (not isinstance(prev, int) or not 0 < prev < reader._startxref or
                not getattr(reader, 'quick_xref_ids', set())):
            raise UnsupportedPDF('Stream-based incremental preparation requires an appended save.')
        _discard_absent_boox_layers(reader)
        yield reader


def _discard_absent_boox_layers(reader):
    from annotation_ink import boox_handwriting_marker

    references = list(_missing_layer_references(reader))
    warning_sites = set()
    for annotation, missing in references:
        if not boox_handwriting_marker(annotation):
            raise UnsupportedPDF('Only recognized BOOX ink can use an absent optional-layer binding.')
        owner = getattr(annotation, 'indirect_reference', None)
        if isinstance(owner, IndirectObject) and missing[0] in (-1, 0):
            warning_sites.add((owner.idnum, owner.generation, *missing))
    for annotation, _ in references:
        annotation.pop('/OC', None)
    reader.missing_optional_content = sorted({identity for _, identity in references})
    reader.missing_optional_warnings = warning_sites


def _verify_layer_warnings(source, approved_sites, stderr, *, writing):
    lines = stderr.splitlines()
    trailer = 'qpdf: operation succeeded with warnings'
    if writing:
        trailer += '; resulting file may have some problems'
    if len(lines) < 2 or lines[-1] != trailer:
        raise UnsupportedPDF('qpdf reported an unexpected diagnostic during BOOX layer recovery.')
    prefix = re.escape(f'WARNING: {source} ')
    pattern = re.compile(prefix + r'\(object (\d+) (\d+), offset \d+\): '
                         r'treating bad indirect reference \((-1|0) (0) R\) as null')
    seen = set()
    for line in lines[:-1]:
        match = pattern.fullmatch(line)
        site = tuple(map(int, match.groups())) if match else None
        if site not in approved_sites or site in seen:
            raise UnsupportedPDF('qpdf reported a warning outside the proven BOOX layer references.')
        seen.add(site)
    return dict(Counter(f'{number} {generation} R' for _, _, number, generation in seen))


def _validate_tagged_links(reader):
    tree = reader.root_object.get('/StructTreeRoot')
    if tree is None:
        return
    graph = Graph(reader)
    try:
        # Validate this root with the same reference rules used for navigation.
        graph.value(tree)
    except ValueError as exc:
        if not str(exc).startswith(('Unresolved PDF reference', 'Unresolved current-revision reference')):
            raise
        raise UnsupportedPDF('This tagged PDF is missing a structure-tree object. Re-export it from the app that created it.') from exc


@contextmanager
def fast_web_view_reader(path):
    with _snapshot_reader(path, _FastWebViewReader) as reader:
        if not _has_linearized_tables(reader):
            raise UnsupportedPDF('Fast Web View requires two classic index tables with no appended saves.')
        yield reader


def _has_linearized_tables(reader):
    # The final startxref points to the first-page table, which points
    # forward to the main table. Any additional save needs a different proof.
    prev = reader.trailer.get('/Prev')
    return (isinstance(prev, int) and prev > reader._startxref and not reader.xref_objStm and
            not getattr(reader, 'quick_xref_ids', set()) and '/XRefStm' not in reader.trailer and
            reader.sections == [(reader._startxref, prev), (prev, None)])


def _has_linearized_streams(path, reader):
    prev = reader.trailer.get('/Prev')
    if (not isinstance(prev, int) or prev <= reader._startxref or reader.sections or
            reader.stream_sections != [(reader._startxref, prev, False), (prev, None, False)]):
        return False
    first = min(((offset, number, generation) for generation, entries in reader.xref.items()
                 for number, offset in entries.items() if number and 0 < offset < reader._startxref and
                 not reader.xref_free_entry.get(generation, {}).get(number, False)), default=None)
    if first is None:
        return False
    _, number, generation = first
    wrapper = reader.get_object(IndirectObject(number, generation, reader))
    return (isinstance(wrapper, DictionaryObject) and not isinstance(wrapper, StreamObject) and
            wrapper.get('/Linearized') == 1 and wrapper.get('/L') == Path(path).stat().st_size and
            wrapper.get('/N') == len(reader.pages) and wrapper.get('/O') == reader.pages[0].indirect_reference.idnum)


@contextmanager
def open_fast_web_view_streams(path):
    with strict_parsing(), known_index_warning([]), _snapshot_reader(path, _FastWebViewReader) as reader:
        if not _has_linearized_streams(path, reader):
            raise UnsupportedPDF('Fast Web View requires two forward-linked cross-reference streams without appended saves.')
        yield reader


def _inspect_qpdf(source, identity, budget, option, *, verify_warnings=None, raw=False):
    if identity[1] != 'qpdf version 12.4.2':
        raise UnsupportedPDF('Save-layout verification requires the bundled qpdf 12.4.2.')
    result = _run([identity[0], option, str(source)], 1800, budget, f'Save layout {option}',
                  capture_output=True, text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode == 3 and verify_warnings is not None:
        verify_warnings(result.stderr)
    elif result.returncode or result.stderr.strip():
        raise UnsupportedPDF('Save-layout verification failed: '+(result.stderr or result.stdout)[-1500:].strip())
    return result.stdout if raw else result.stdout.splitlines()


_LINEARIZATION_HINT = re.compile(
    r'linearized file contains an uncompressed object after a compressed one in a cross-reference stream'
    r'|page \d+ has shared identifier entries'
    r'|page \d+: shared object \d+: in hint table but not computed list'
    r'|first shared object offset mismatch: hint table = \d+; computed = \d+'
    r'|object count mismatch for page \d+: hint table = \d+; computed = \d+'
    r'|incorrect offset in outlines table: hint table = \d+; computed = \d+'
    r'|end of first page section \(/E\) mismatch: /E = \d+; computed = \d+\.\.\d+'
    r'|part 8 is empty but nshared_total > nshared_first_page')


def _hint_warnings(source, stderr):
    lines = stderr.splitlines()
    prefix = f'WARNING: {source}: '
    if len(lines) < 2 or lines[-1] != 'qpdf: operation succeeded with warnings' or any(
            not line.startswith(prefix) or not _LINEARIZATION_HINT.fullmatch(line[len(prefix):])
            for line in lines[:-1]):
        raise UnsupportedPDF('Save-layout verification reported warnings outside the supported Fast Web View hints: '+
                             stderr[-1000:].strip())
    return [line[len(prefix):] for line in lines[:-1]]


def _linearization_status(source, identity, budget):
    warnings = []
    lines = _inspect_qpdf(source, identity, budget, '--check-linearization',
                          verify_warnings=lambda stderr: warnings.extend(_hint_warnings(source, stderr)))
    return bool(warnings) or (len(lines) == 1 and lines[0].endswith(': no linearization errors')), warnings


def _verify_active_index(source, reader, identity, budget):
    native = getattr(reader, 'bitmap_index', None)
    if (native is not None and set(reader.xref) == {0} and not reader.xref_objStm
            and not reader.zero_offset_rows and not any(reader.xref_free_entry.get(0, {}).values())):
        text = _inspect_qpdf(source, identity, budget, '--show-xref', raw=True)
        if native.matches(reader.xref[0], text):
            return {'active_objects': len(reader.xref[0]), 'agreement': True, 'rust_index': True}
        lines = text.splitlines()
    else:
        lines = _inspect_qpdf(source, identity, budget, '--show-xref')
    pypdf_index = {(number, generation): ('offset', offset) for generation, entries in reader.xref.items()
                   for number, offset in entries.items() if number and offset > 0 and
                   not reader.xref_free_entry.get(generation, {}).get(number, False)}
    for number, (container, index) in reader.xref_objStm.items():
        if (number, 0) in pypdf_index:
            raise UnsupportedPDF('The source reader found multiple active bindings for one object.')
        pypdf_index[number, 0] = ('stream', container, index)
    qpdf_index = {}
    for line in lines:
        match = re.fullmatch(r'(\d+)/(\d+): (?:uncompressed; offset = (\d+)|compressed; stream = (\d+), index = (\d+))', line)
        if match is None:
            raise UnsupportedPDF('Unsupported active index entry.')
        number, generation = int(match[1]), int(match[2])
        if (number, generation) in qpdf_index:
            raise UnsupportedPDF('Duplicate active index entry.')
        qpdf_index[number, generation] = ('offset', int(match[3])) if match[3] else ('stream', int(match[4]), int(match[5]))
    holes = getattr(reader, 'zero_offset_rows', {})
    if not qpdf_index or qpdf_index != {**pypdf_index, **dict.fromkeys(holes, ('offset', 0))}:
        raise UnsupportedPDF('The active index disagrees between qpdf and the source reader.')
    return {'active_objects': len(pypdf_index), 'agreement': True}


@contextmanager
def known_index_warning(warnings):
    class IndexWarning(logging.Filter):
        def filter(self, record):
            if record.getMessage() == INDEX_WARNING:
                warnings.append(record.getMessage())
                return False
            return True
    logger = logging.getLogger('pypdf._reader')
    policy = IndexWarning()
    logger.addFilter(policy)
    try:
        yield
    finally:
        logger.removeFilter(policy)


@contextmanager
def open_fast_web_view(path):
    with strict_parsing(), known_index_warning([]), fast_web_view_reader(path) as reader:
        yield reader


@contextmanager
def normalization_source_reader(path):
    """Read an original under the explicitly approved current-revision policy."""
    with strict_parsing(), known_index_warning([]), current_reader(path) as reader:
        yield reader


@contextmanager
def review_source_reader(source, *, allow_fast_web_view=False, budget=None, _bitmap_preload=None):
    """Open the source for review and indicate whether it needs a verified snapshot."""
    with strict_parsing():
        try:
            reader = strict_reader(source)
        except ValueError as error:
            rejection = str(error)
            parser_error = error if isinstance(error, UnsupportedPDF) else error.__cause__
            object_repair = (allow_fast_web_view and isinstance(parser_error, UnsupportedPDF) and
                             re.fullmatch(r'PDF parser warning: Object ID \d+,\d+ ref repaired', str(parser_error)))
            if not object_repair and (not isinstance(error, UnsupportedPDF) or
                                      rejection not in (INCREMENTAL_WARNING, f'PDF parser warning: {INDEX_WARNING}')):
                raise
        else:
            with reader:
                yield reader, False
            return
    if allow_fast_web_view:
        identity = qpdf_identity(budget)
        if object_repair:
            with open_classic_object_lines(source) as reader:
                _verify_active_index(source, reader, identity, budget)
                check_qpdf(source, identity, budget)
                yield reader, CLASSIC_OBJECT_LINE_POLICY
            return
        try:
            linearized, hint_warnings = _linearization_status(source, identity, budget)
        except UnsupportedPDF as exc:
            if rejection == INCREMENTAL_WARNING:
                raise UnsupportedPDF(f'{rejection} {exc}') from exc
            raise
        if linearized:
            with strict_parsing(), known_index_warning([]), _snapshot_reader(source, _FastWebViewReader) as reader:
                if not hint_warnings and _has_linearized_tables(reader):
                    policy = FAST_WEB_VIEW_POLICY
                elif _has_linearized_streams(source, reader):
                    policy = FAST_WEB_VIEW_STREAM_POLICY
                else:
                    raise UnsupportedPDF('Fast Web View index layout or extent could not be verified.')
                _verify_active_index(source, reader, identity, budget)
                yield reader, policy
            return
        with ExitStack() as readers:
            readers.enter_context(strict_parsing())
            try:
                reader = readers.enter_context(_snapshot_reader(source, _IndexHoleReader, _preload=_bitmap_preload))
            except (UnsupportedPDF, PdfReadError) as exc:
                if not isinstance(exc.__context__, _IndexStream):
                    raise
                reader = readers.enter_context(open_stream_incremental(source))
                _verify_active_index(source, reader, identity, budget)
                yield reader, STREAM_INCREMENTAL_POLICY
                return
            if len(reader.sections) > 1:
                _verify_active_index(source, reader, identity, budget)
                if reader.zero_offset_rows:
                    _verify_unused_index_holes(source, reader)
                    yield reader, UNREFERENCED_INDEX_HOLES_POLICY
                else:
                    _discard_absent_boox_layers(reader)
                    yield reader, CLASSIC_INCREMENTAL_POLICY
                return
    with strict_parsing(), known_index_warning([]), _snapshot_reader(source) as reader:
        if reader.metadata and reader.metadata.producer == 'NeoPdf':
            yield reader, True
        else:
            raise UnsupportedPDF(rejection)


@contextmanager
def open_direct_input(source, budget=None, *, _bitmap_preload=None):
    """Open the validated source and yield its preparation policy."""
    with review_source_reader(source, allow_fast_web_view=True, budget=budget,
                              _bitmap_preload=_bitmap_preload) as (reader, snapshot):
        _validate_tagged_links(reader)
        if snapshot or not any(number and offset == 0 for entries in reader.xref.values()
                               for number, offset in entries.items()):
            yield reader, snapshot
            return
    with open_unreferenced_index_holes(source) as reader:
        _verify_active_index(source, reader, qpdf_identity(budget), budget)
        yield reader, UNREFERENCED_INDEX_HOLES_POLICY


def validate_direct_input(source, budget=None):
    """Return page count and any required preparation policy."""
    with open_direct_input(source, budget) as (reader, snapshot):
        return len(reader.pages), snapshot


def normalize(source, destination, *, identity=None, budget=None, expected_source_sha256=None):
    result = _normalize(source, destination, current_reader, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256)
    result.update(policy=CURRENT_REVISION_POLICY, path=str(destination),
                  history='Current logical objects/streams preserved; historical revision layout is not retained. Original untouched.')
    return result


def normalize_index_warning(source, destination):
    """Qualify only the known index warning; incremental history remains rejected."""
    return _normalize(source, destination, strict_reader, True)


def normalize_fast_web_view(source, destination, *, identity=None, budget=None, expected_source_sha256=None):
    result = _normalize(source, destination, fast_web_view_reader, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256, fast_web_view=True)
    result.update(policy=FAST_WEB_VIEW_POLICY, path=str(destination))
    return result


def normalize_fast_web_view_streams(source, destination, *, identity=None, budget=None, expected_source_sha256=None):
    result = _normalize(source, destination, open_fast_web_view_streams, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256, fast_web_view=True)
    result.update(policy=FAST_WEB_VIEW_STREAM_POLICY, path=str(destination))
    return result


def normalize_classic_incremental(source, destination, *, identity=None, budget=None, expected_source_sha256=None,
                                  _reviewed_reader=None, _retain_snapshot_reader=None, _for_bitmap=False,
                                  _snapshot_scanner=None):
    result = _normalize(source, destination, open_classic_incremental, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256, incremental=True,
                        _reviewed_reader=_reviewed_reader, _retain_snapshot_reader=_retain_snapshot_reader,
                        _for_bitmap=_for_bitmap, _snapshot_scanner=_snapshot_scanner)
    result.update(policy=CLASSIC_INCREMENTAL_POLICY, path=str(destination))
    return result


def normalize_stream_incremental(source, destination, *, identity=None, budget=None, expected_source_sha256=None):
    result = _normalize(source, destination, open_stream_incremental, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256, incremental=True)
    result.update(policy=STREAM_INCREMENTAL_POLICY, path=str(destination))
    return result


def normalize_unreferenced_index_holes(source, destination, *, identity=None, budget=None,
                                       expected_source_sha256=None, _reviewed_reader=None):
    result = _normalize(source, destination, open_unreferenced_index_holes, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256, _reviewed_reader=_reviewed_reader)
    result.update(policy=UNREFERENCED_INDEX_HOLES_POLICY, path=str(destination))
    return result


def normalize_classic_object_lines(source, destination, *, identity=None, budget=None, expected_source_sha256=None):
    result = _normalize(source, destination, open_classic_object_lines, False, identity=identity, budget=budget,
                        expected_source_sha256=expected_source_sha256)
    result.update(policy=CLASSIC_OBJECT_LINE_POLICY, path=str(destination))
    return result


def snapshot_preparation(policy, reviewed_reader=None, *, retain_snapshot_reader=None, for_bitmap=False,
                         snapshot_scanner=None):
    """Select the proven rewrite and original reader for a reviewed save layout."""
    routes = {
        True: (normalize, None),
        FAST_WEB_VIEW_POLICY: (normalize_fast_web_view, open_fast_web_view),
        FAST_WEB_VIEW_STREAM_POLICY: (normalize_fast_web_view_streams, open_fast_web_view_streams),
        CLASSIC_INCREMENTAL_POLICY: (normalize_classic_incremental, open_classic_incremental),
        STREAM_INCREMENTAL_POLICY: (normalize_stream_incremental, open_stream_incremental),
        UNREFERENCED_INDEX_HOLES_POLICY: (normalize_unreferenced_index_holes, open_unreferenced_index_holes),
        CLASSIC_OBJECT_LINE_POLICY: (normalize_classic_object_lines, open_classic_object_lines),
    }
    prepare, original_reader = routes[policy]
    if policy == CLASSIC_INCREMENTAL_POLICY:
        prepare = partial(prepare, _reviewed_reader=reviewed_reader, _retain_snapshot_reader=retain_snapshot_reader,
                          _for_bitmap=for_bitmap, _snapshot_scanner=snapshot_scanner)
    elif policy == UNREFERENCED_INDEX_HOLES_POLICY:
        prepare = partial(prepare, _reviewed_reader=reviewed_reader)
    return prepare, original_reader


def _verify_hole_warnings(source, holes, stderr):
    lines = stderr.splitlines()
    pattern = re.compile(re.escape(f'WARNING: {source} ') + r'\(object (\d+) (\d+)\): object has offset 0 - '
                         r'a common error handled correctly by qpdf and most other applications')
    found = [tuple(map(int, match.groups())) for line in lines[:-1] if (match := pattern.fullmatch(line))]
    if (not lines or lines[-1] != 'qpdf: operation succeeded with warnings' or
            len(found) != len(lines) - 1 or len(found) != len(holes) or set(found) != holes.keys()):
        raise UnsupportedPDF('qpdf reported warnings outside the proven unreferenced index holes.')


def _mark_holes_free(source, candidate, holes):
    with source.open('rb') as original, candidate.open('x+b') as output:
        shutil.copyfileobj(original, output)
        for offset in holes.values():
            output.seek(offset)
            if output.read(1) != b'n':
                raise UnsupportedPDF('The verified index entry changed before snapshot creation.')
            output.seek(offset)
            output.write(b'f')


def _flat_bitmap_index(reader):
    """Build a standalone last table for a private, temporary Bitmap input.

    Copying the object area also keeps historical bytes. This layout is never
    used as a deliverable or as a Direct compression candidate.
    """
    if (not isinstance(reader, _ClassicSaveReader) or len(reader.sections) < 2
            or reader.missing_optional_content or reader.zero_offset_rows or reader.xref_objStm
            or set(reader.trailer) - {'/Size', '/Root', '/Info', '/ID', '/Prev'}
            or set(reader.xref) != {0} or not isinstance(reader.stream, BytesIO)):
        return None
    offsets = reader.xref[0]
    size = reader.trailer.get('/Size')
    if (not isinstance(size, NumberObject) or size != len(offsets) + 1
            or size > MAX_OBJECTS or reader.bindings.get(0) != (65535, None)
            or len(reader.bindings) != size or len(set(offsets.values())) != len(offsets)):
        return None
    trailer = DictionaryObject({NameObject('/Size'): size})
    for key in ('/Root', '/Info'):
        if key == '/Info' and key not in reader.trailer:
            continue
        ref = reader.trailer.get(key)
        if not isinstance(ref, IndirectObject) or ref.generation or ref.idnum not in offsets:
            return None
        trailer[NameObject(key)] = ref
    if '/ID' in reader.trailer:
        ids = reader.trailer.get('/ID')
        if (not isinstance(ids, ArrayObject) or len(ids) != 2 or
                any(not isinstance(value, (ByteStringObject, TextStringObject)) or len(value) > 64
                    for value in ids)):
            return None
        trailer[NameObject('/ID')] = ArrayObject([ByteStringObject(value.original_bytes) for value in ids])
    start = reader.sections[0][0]
    table = BytesIO()
    table.write(f'xref\n0 {size}\n0000000000 65535 f \n'.encode('ascii'))
    native = getattr(reader, 'bitmap_index', None)
    rows = native.format_rows(offsets) if native is not None else None
    for number in range(1, size):
        offset = offsets.get(number)
        if not offset or offset >= start or reader.bindings.get(number) != (0, offset):
            return None
        if rows is None:
            table.write(f'{offset:010d} 00000 n \n'.encode('ascii'))
    if rows is not None:
        table.write(rows)
    table.write(b'trailer\n')
    trailer.write_to_stream(table)
    table.write(f'\nstartxref\n{start}\n%%EOF\n'.encode('ascii'))
    if start + table.tell() > MAX_FILE_BYTES:
        return None
    return start, table.getvalue()


def _snapshot_syntax_workers():
    from batch_workflow import system_resources
    resources = system_resources()
    # Allow for the second qpdf process and the growing candidate reader.
    # Unknown memory availability keeps the two syntax passes sequential.
    if resources['logical_cpu_count'] >= 4 and (resources['available_ram_bytes'] or 0) >= 4 * 1024**3:
        return 2
    return 1


def _verify_flat_bitmap_snapshot(source, candidate, reader, index, identity, budget, check, retain, scanner,
                                 *, recheck_source=None):
    start, table = index
    timings = {}
    counts = {}

    def timed(name, operation, *args, **kwargs):
        then = monotonic()
        result = operation(*args, **kwargs)
        timings[name] = monotonic() - then
        return result

    def open_candidate(path):
        preload = partial(scanner.preload, check=check, counts=counts) if scanner is not None else None
        return timed('candidate_read', strict_reader, path, _preload=preload)

    started = monotonic()
    workers = _snapshot_syntax_workers() if scanner is not None else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        source_syntax = pool.submit(timed, 'source_qpdf', check_qpdf, source, identity, budget)
        with candidate.open('xb') as output, reader.stream.getbuffer() as data:
            output.write(data[:start])
            output.write(table)
        check()
        candidate_syntax = pool.submit(timed, 'candidate_qpdf', check_qpdf, candidate, identity, budget)
        # The private candidate was written from the already reviewed reader.
        # Hash the common prefix once, then bind each file's distinct suffix.
        with reader.stream.getbuffer() as data:
            expected = sha256(data[:start])
            if recheck_source is not None:
                original = expected.copy()
                original.update(data[start:])
                timed('source_recheck', recheck_source, original.hexdigest())
            expected.update(table)
        # Read qpdf's index before the CPU-heavy graph walk. On Windows the
        # subprocess pipe reader otherwise competes with it for the Python GIL.
        index_check = timed('candidate_index', _verify_active_index, candidate, reader, identity, budget)
        before_proof = monotonic()
        proof = verify_lossless(source, candidate, check, _source_reader=lambda _: nullcontext(reader),
                                _candidate_reader=open_candidate, _same_index=True,
                                _retain_verified_candidate=retain)
        timings['graph_comparison'] = monotonic() - before_proof - timings['candidate_read']
        source_syntax.result()
        candidate_syntax.result()
        snapshot_hash = expected.hexdigest()
    timings['parallel_wall'] = monotonic() - started
    if counts:
        counts['syntax_workers'] = workers
        counts['rust_index'] = index_check.get('rust_index', False)
        counts['early_syntax'] = recheck_source is not None
    return proof, counts, timings, snapshot_hash


def _snapshot_hashes(source, snapshot, parallel):
    """Read both files afresh at each boundary. Never reuse a pre-move hash."""
    if parallel:
        with ThreadPoolExecutor(max_workers=1) as pool:
            other = pool.submit(filehash, snapshot)
            return filehash(source), other.result()
    return filehash(source), filehash(snapshot)


def _publish_snapshot(candidate, destination, source, original_hash, snapshot_hash, temporary, budget, *, flat,
                      parallel=False):
    # Both paths are in the private Bitmap workspace. Windows rename is
    # exclusive, while POSIX rename can replace an existing destination.
    published = False
    try:
        if flat and os.name == 'nt':
            try:
                candidate.rename(destination)
                published = True
            except FileExistsError:
                raise
            except OSError:
                # A file lock or filesystem restriction may still permit a copy.
                pass
        if not published:
            with destination.open('xb') as output:
                published = True
                with candidate.open('rb') as incoming:
                    shutil.copyfileobj(incoming, output)
        if budget is not None:
            budget.check('current-revision snapshot publication', (temporary, destination))
        if _snapshot_hashes(source, destination, parallel) != (original_hash, snapshot_hash):
            raise ValueError('Source or snapshot changed during publication.')
    except BaseException:
        if published:
            destination.unlink()
        raise


def _normalize(source, destination, source_reader, require_warning, *, identity=None, budget=None,
               expected_source_sha256=None, fast_web_view=False, incremental=False, _reviewed_reader=None,
               _retain_snapshot_reader=None, _for_bitmap=False, _snapshot_scanner=None):
    source, destination = Path(source), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('Snapshot already exists.')
    reviewed_flat = (_flat_bitmap_index(_reviewed_reader)
                     if _for_bitmap and incremental and _reviewed_reader is not None else None)
    early = reviewed_flat is not None and _snapshot_scanner is not None and expected_source_sha256 is not None
    if early:
        original_hash = expected_source_sha256
    else:
        original_hash = filehash(source)
        if expected_source_sha256 is not None and original_hash != expected_source_sha256:
            raise ValueError('Original does not match the reviewed source hash.')
        if _reviewed_reader is not None:
            with _reviewed_reader.stream.getbuffer() as data:
                if sha256(data).hexdigest() != original_hash:
                    raise ValueError('Original changed since its active index was read.')
    warnings = []
    identity = identity or qpdf_identity(budget)
    hint_warnings = []
    if fast_web_view:
        linearized, hint_warnings = _linearization_status(source, identity, budget)
        if not linearized or (hint_warnings and source_reader is not open_fast_web_view_streams):
            raise UnsupportedPDF('Source does not have a supported Fast Web View layout.')
    index_proof = None
    missing_layers = []
    warning_sites = set()
    source_warnings = {}
    inline_opportunity = None

    def recheck_source(reader_hash):
        nonlocal index_proof
        if reader_hash != original_hash:
            raise ValueError('Original changed since its active index was read.')
        if filehash(source) != original_hash:
            raise ValueError('Original does not match the reviewed source hash.')
        index_proof = _verify_active_index(source, _reviewed_reader, identity, budget)

    def record_warnings(diagnostics, stage, *, writing):
        source_warnings[stage] = _verify_layer_warnings(source, warning_sites, diagnostics, writing=writing)

    def verify_hints(diagnostics):
        if Counter(_hint_warnings(source, diagnostics)) != Counter(hint_warnings):
            raise UnsupportedPDF('qpdf source validation does not match the verified Fast Web View hint diagnostics.')

    def inspect_snapshot(reader):
        from handwriting import has_supported_inlining

        nonlocal inline_opportunity
        try:
            inline_opportunity = has_supported_inlining(_current_objects(reader))
        except (AttributeError, KeyError, TypeError, ValueError):
            # An unresolved screen leaves the ordinary transformation chain in control.
            pass

    def retain_snapshot(reader, scope):
        # Bitmap consumes the verified snapshot regardless of Direct's inlining decision.
        if _for_bitmap or inline_opportunity is False:
            _retain_snapshot_reader(reader, scope)

    with temporary_directory(prefix='pdf-index-', dir=destination.parent) as temporary:
        candidate = Path(temporary) / 'snapshot.pdf'
        next_budget_check = 0.0

        def check():
            nonlocal next_budget_check
            if budget is not None and (now := monotonic()) >= next_budget_check:
                budget.check('current-revision proof', (temporary,))
                next_budget_check = now + 1

        with (strict_parsing(), known_index_warning(warnings),
              (source_reader(source) if _reviewed_reader is None else nullcontext(_reviewed_reader)) as reader):
            pages = len(reader.pages)
            holes = getattr(reader, 'zero_offset_rows', {})
            if fast_web_view or incremental or holes or source_reader is open_classic_object_lines:
                if not early:
                    index_proof = _verify_active_index(source, reader, identity, budget)
                if source_reader is open_classic_object_lines:
                    index_proof['line_prefix_offsets'] = len(reader.line_prefixes)
                if incremental:
                    missing_layers = reader.missing_optional_content
                    warning_sites = reader.missing_optional_warnings
            elif not reader.metadata or reader.metadata.producer != 'NeoPdf':
                raise UnsupportedPDF('Index normalization is restricted to NeoPdf exports.')
            if require_warning and not warnings:
                raise UnsupportedPDF('The recognized index warning is required for normalization.')
            flat_index = (_flat_bitmap_index(reader) if _for_bitmap and incremental and _reviewed_reader is None
                          else reviewed_flat)
            if flat_index is not None:
                proof, scan, timings, snapshot_hash = _verify_flat_bitmap_snapshot(
                    source, candidate, reader, flat_index, identity, budget, check,
                    retain_snapshot if _retain_snapshot_reader else None, _snapshot_scanner,
                    recheck_source=recheck_source if early else None)
            elif holes:
                check_qpdf(source, identity, budget,
                           verify_warnings=lambda stderr: _verify_hole_warnings(source, holes, stderr))
                if len(reader.sections) > 1:
                    corrected = candidate.with_name('index-corrected.pdf')
                    _mark_holes_free(source, corrected, holes)
                    check_qpdf(corrected, identity, budget)
                    build_qpdf_candidate(corrected, candidate, budget=budget, identity=identity, strict=True)
                else:
                    _mark_holes_free(source, candidate, holes)
            else:
                source_warning_check = verify_hints if hint_warnings else None
                if warning_sites:
                    source_warning_check = lambda stderr: record_warnings(stderr, 'check', writing=False)
                check_qpdf(source, identity, budget,
                           verify_warnings=source_warning_check)
                build_qpdf_candidate(source, candidate, budget=budget, identity=identity, strict=True,
                                     verify_warnings=(lambda stderr: record_warnings(stderr, 'rewrite', writing=True))
                                     if warning_sites else None)
            if index_proof is not None and isinstance(reader, _ClassicSaveReader):
                index_proof.update(revisions=len(reader.sections),
                                   free_entries=sum(offset is None and number != 0
                                                    for number, (_, offset) in reader.bindings.items()))
            if flat_index is None:
                check_qpdf(candidate, identity, budget)
                # Use the same strict graph that established the active bindings.
                inspect = (inspect_snapshot if not _for_bitmap and _reviewed_reader is not None and missing_layers and
                           candidate.stat().st_size < source.stat().st_size else None)
                proof = verify_lossless(source, candidate, check, _source_reader=lambda _: nullcontext(reader),
                                        _retain_source_transport=source_reader in (open_stream_incremental, open_fast_web_view_streams),
                                        _inspect_verified_candidate=inspect,
                                        _retain_verified_candidate=retain_snapshot if _retain_snapshot_reader else None)
        parallel = early and scan.get('syntax_workers') == 2
        current_hash, candidate_hash = _snapshot_hashes(source, candidate, parallel)
        if current_hash != original_hash:
            raise ValueError('Original changed during normalization.')
        if flat_index is None:
            snapshot_hash = candidate_hash
        elif candidate_hash != snapshot_hash:
            raise ValueError('The flat Bitmap snapshot changed during verification.')
        _publish_snapshot(candidate, destination, source, original_hash, snapshot_hash, temporary, budget,
                          flat=flat_index is not None, parallel=parallel)
    result = {'policy': 'neopdf-index-only-1', 'source_sha256': original_hash,
            'output_sha256': snapshot_hash, 'pages': pages,
            'index_warnings': warnings, 'preservation': proof}
    if index_proof is not None:
        result['active_index'] = index_proof
    if flat_index is not None:
        result['snapshot_method'] = 'flat-classic-index'
        result['snapshot_timings'] = timings
        if scan:
            result['snapshot_scan'] = scan
    if missing_layers:
        result['normalized_missing_OC'] = missing_layers
    if inline_opportunity is not None:
        result['snapshot_has_inline_opportunity'] = inline_opportunity
    if source_warnings:
        result['qpdf_layer_warnings'] = source_warnings
    if hint_warnings:
        result['qpdf_linearization_warnings'] = hint_warnings
    if holes:
        result['unreferenced_index_holes'] = len(holes)
    return result
