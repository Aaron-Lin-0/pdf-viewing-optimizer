"""Differential and integration checks for the optional Rust snapshot scanner."""
from decimal import Decimal
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from pypdf.generic import read_object


class ReaderStub:
    strict = True


class SnapshotSchedulingTests(unittest.TestCase):
    def test_parallel_hash_checks_detect_changes_to_either_copy(self):
        from types import SimpleNamespace
        from bitmap_study import _check_retained_snapshot
        from pdf_runtime import filehash
        from tools.normalize_boox import _snapshot_hashes
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source, snapshot = Path(folder)/'source', Path(folder)/'candidate'
            source.write_bytes(b'source')
            snapshot.write_bytes(b'saved')
            reader = SimpleNamespace(stream=BytesIO(b'saved'))
            proof = {'output_sha256': filehash(snapshot), 'snapshot_scan': {'syntax_workers': 2}}
            self.assertEqual(_snapshot_hashes(source, snapshot, True), (filehash(source), filehash(snapshot)))
            _check_retained_snapshot(reader, snapshot, proof)
            snapshot.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'Retained Bitmap reader'):
                _check_retained_snapshot(reader, snapshot, proof)
            snapshot.write_bytes(b'saved')
            reader.stream.write(b'other')
            with self.assertRaisesRegex(ValueError, 'Retained Bitmap reader'):
                _check_retained_snapshot(reader, snapshot, proof)

    def test_flat_publication_collision_fallback_and_hash_failure(self):
        from pdf_runtime import filehash
        from tools.normalize_boox import _publish_snapshot
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            source, candidate, output = (root/n for n in ('source', 'candidate', 'output'))
            source.write_bytes(b'original')
            candidate.write_bytes(b'snapshot')
            args = (candidate, output, source, filehash(source), filehash(candidate), root, None)
            output.write_bytes(b'keep me')
            with self.assertRaises(FileExistsError):
                _publish_snapshot(*args, flat=True)
            self.assertEqual(output.read_bytes(), b'keep me')
            output.unlink()
            with patch.object(Path, 'rename', side_effect=PermissionError):
                _publish_snapshot(*args, flat=True)
            self.assertEqual(output.read_bytes(), b'snapshot')
            output.unlink()
            candidate.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'changed during publication'):
                _publish_snapshot(*args, flat=True)
            self.assertFalse(output.exists())
            self.assertEqual(source.read_bytes(), b'original')

    def test_cache_build_restores_collection_on_error_and_nested_calls(self):
        import gc
        from lossless_verify import building_object_cache
        initial = gc.isenabled()
        try:
            for enabled in (True, False):
                (gc.enable if enabled else gc.disable)()
                with self.assertRaisesRegex(ValueError, 'interrupted'):
                    with building_object_cache():
                        with building_object_cache():
                            self.assertFalse(gc.isenabled())
                        self.assertFalse(gc.isenabled())
                        raise ValueError('interrupted')
                self.assertEqual(gc.isenabled(), enabled)
        finally:
            (gc.enable if initial else gc.disable)()

    def test_unknown_or_limited_resources_keep_qpdf_sequential(self):
        from tools.normalize_boox import _snapshot_syntax_workers

        for cpu, available, expected in ((8, None, 1), (2, 8, 1), (4, 3, 1), (4, 4, 2)):
            resources = {'logical_cpu_count': cpu, 'available_ram_bytes': available and available * 1024**3}
            with self.subTest(resources=resources), patch('batch_workflow.system_resources', return_value=resources):
                self.assertEqual(_snapshot_syntax_workers(), expected)


class SnapshotObjectScannerTests(unittest.TestCase):
    def test_native_scalars_preserve_encoding_and_do_not_share_metadata(self):
        from lossless_verify import strict_parsing
        literal = bytes(range(32, 127)).replace(b'\\', b'\\\\').replace(b'(', b'\\(').replace(b')', b'\\)')
        for raw in (literal, b'', rb'a\(b\)\\c'):
            body = b'<</Type/Annot/T(' + raw + b')/A 0/B 0/C -12345/D +92>>\nendobj\n'
            actual = self.parse(b'17 0 obj\n' + body)
            with strict_parsing():
                expected = read_object(BytesIO(body), ReaderStub())
            self.assertEqual(actual, expected)
            self.assertIsNot(actual['/A'], actual['/B'])
            self.assertEqual(vars(actual['/T']), vars(expected['/T']))
            for key in ('/A', '/C', '/D', '/T'):
                left, right = BytesIO(), BytesIO()
                actual[key].write_to_stream(left)
                expected[key].write_to_stream(right)
                self.assertEqual(left.getvalue(), right.getvalue())

    def test_native_index_verification_and_row_bytes(self):
        from types import SimpleNamespace
        from tools.normalize_boox import _verify_active_index, UnsupportedPDF
        index = self.scanner.index
        self.assertIsNotNone(index)
        offsets = {2: 948, 1: 21}
        table = '1/0: uncompressed; offset = 21\n2/0: uncompressed; offset = 948\n'
        self.assertTrue(index.matches(offsets, table))
        self.assertFalse(index.matches({1: 21, 3: 948}, table))
        self.assertFalse(index.matches(offsets, table + table))
        self.assertEqual(index.format_rows(offsets), b'0000000021 00000 n \n0000000948 00000 n \n')
        self.assertIsNone(index.format_rows({1: -1}))
        reader = SimpleNamespace(bitmap_index=index, xref={0: offsets}, xref_objStm={},
                                 xref_free_entry={}, zero_offset_rows={})
        with patch('tools.normalize_boox._inspect_qpdf', return_value=table):
            self.assertTrue(_verify_active_index(None, reader, None, None)['rust_index'])
        # An unrecognized ordering still requires the standard checker.
        with patch('tools.normalize_boox._inspect_qpdf', return_value='\n'.join(reversed(table.splitlines()))):
            proof = _verify_active_index(None, reader, None, None)
            self.assertTrue(proof['agreement'])
            self.assertNotIn('rust_index', proof)
        for bad in (table.replace('948', '949'), table + table, table.splitlines()[0]):
            with patch('tools.normalize_boox._inspect_qpdf', return_value=bad), self.assertRaises(UnsupportedPDF):
                _verify_active_index(None, reader, None, None)

    @classmethod
    def setUpClass(cls):
        library = os.environ.get('PDF_RUST_NAV_LIBRARY')
        if not library:
            raise unittest.SkipTest('PDF_RUST_NAV_LIBRARY is not configured')
        from rust_optimizer import RustBitmapDeflater
        cls.backend = RustBitmapDeflater(Path(library))
        cls.scanner = getattr(cls.backend, 'snapshot_scanner', None)
        if cls.scanner is None:
            raise AssertionError('Rust backend must expose snapshot_scanner when configured')

    def parse(self, body, number=17, reader=None):
        from lossless_verify import strict_parsing
        reader = reader or ReaderStub()
        data = memoryview(bytearray(body))
        with strict_parsing():
            return self.scanner.parse(data, number, reader)

    def test_supported_objects_match_pypdf_values_and_reader_links(self):
        from lossless_verify import strict_parsing

        reader = ReaderStub()
        cases = (
            b'17 0 obj\n<< /Type /Annot /N 1.2500 /Name /A#23B /Nested [true (escaped\\(value\\)) 2 0 R] >>\nendobj\n',
            b'17 0 obj\n<< /Type /Annot /Payload 2 0 R /Bounds [0 -1.5 24 36.] >>\nendobj\n',
        )
        for body in cases:
            with self.subTest(body=body):
                actual = self.parse(body, reader=reader)
                self.assertIsNotNone(actual)
                expected_data = body[body.index(b'<<'):]
                with strict_parsing():
                    expected = read_object(BytesIO(expected_data), reader)
                self.assertEqual(actual, expected)
                if b'/N 1.2500' in body:
                    self.assertEqual(actual['/N'].exact_decimal, Decimal('1.2500'))
                    self.assertIs(actual['/Nested'][2].pdf, reader)
                self.assertIsNot(actual, self.parse(body, reader=reader))
                if '/Payload' in actual:
                    self.assertIs(actual.raw_get('/Payload').pdf, reader)

        stream = self.parse(b'17 0 obj\n<< /Type /Annot /Length 4 /Filter /FlateDecode >>\nstream\nA\nB\n\nendstream\nendobj\n', reader=reader)
        self.assertEqual(stream._data, b'A\nB\n')

    def test_incremental_native_input_matches_independent_strict_parser(self):
        from tools.bitmap_objects import preload_classic_objects
        from tools.normalize_boox import _IndexHoleReader
        from test_overnight import BooxPreprocessingTests
        from lossless_verify import strict_parsing
        from pypdf.generic import DictionaryObject, NameObject, NumberObject, DecodedStreamObject
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            seed = root/'seed.pdf'
            with PdfWriter() as writer:
                writer.add_blank_page(70, 90)
                writer.add_metadata({'/Title': 'Test'})
                refs = []
                for i in range(18):
                    content = DecodedStreamObject()
                    content.set_data(bytes(range(1+i)))
                    stream = writer._add_object(content.flate_encode())
                    ref = writer._add_object(DictionaryObject({
                        NameObject('/Type'): NameObject('/Annot'), NameObject('/F'): NumberObject(i),
                        NameObject('/AP'): DictionaryObject({NameObject('/N'):stream})}))
                    refs.append(ref.idnum)
                writer.write(seed)
            source = BooxPreprocessingTests().incremental(root, seed=seed)
            with (strict_parsing(), _IndexHoleReader(source, strict=True) as native,
                  _IndexHoleReader(source, strict=True) as plain):
                preload_classic_objects(native, scanner=self.scanner)
                self.assertEqual(native.bitmap_input_scan['rust_objects'], 36)
                for n in refs:
                    a, b = native.get_object(n), plain.get_object(n)
                    self.assertEqual((a['/Type'],a['/F']), (b['/Type'],b['/F']))
                    self.assertIs(a['/AP'].raw_get('/N').pdf, native)
                    self.assertIsNot(a['/AP']['/N'], b['/AP']['/N'])
                    self.assertEqual(a['/AP']['/N']._data, b['/AP']['/N']._data)

    def test_unsupported_and_malformed_frames_fall_back(self):
        cases = (
            b'17 0 obj\n<< /Type /Annot /A 1 /A 2 >>\nendobj\n',
            b'17 0 obj\n<< /Type /Annot /A (octal\\101) >>\nendobj\n',
            b'17 0 obj\n<< /Length 2 0 R /Filter /FlateDecode >>\nstream\nx\nendstream\nendobj\n',
            b'17 0 obj\n<< /Length 2 /Filter /FlateDecode >>\nstream\nxyz\nendstream\nendobj\n',
            b'17 0 obj\n<< /Type /Annot /A [1 2 >>\nendobj\n',
            b'18 0 obj\n<< /Type /Annot >>\nendobj\n',
        )
        for body in cases:
            with self.subTest(body=body):
                self.assertIsNone(self.parse(body))

    def test_generated_incremental_source_uses_snapshot_scanner_and_fallback_matches(self):
        import gc
        from contextlib import ExitStack
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, TextStringObject
        from test_overnight import BooxPreprocessingTests
        from bitmap_study import optimize_bitmap

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            source = root/'source.pdf'
            with PdfWriter() as writer:
                page = writer.add_blank_page(120, 100)
                stream = DecodedStreamObject()
                stream.set_data(b'1 w 5 5 m 60 90 l S\n')
                page[NameObject('/Contents')] = writer._add_object(stream.flate_encode())
                writer._add_object(DictionaryObject({
                    NameObject('/Type'): NameObject('/Annot'),
                    NameObject('/Subtype'): NameObject('/Stamp'),
                    NameObject('/T'): TextStringObject('orphan'),
                }))
                writer.add_metadata({'/Title': 'Generated snapshot test'})
                writer.write(source)
            source = BooxPreprocessingTests().incremental(root, seed=source)
            from bitmap_study import open_bitmap_input
            initial = gc.isenabled()
            for threads in (1, 2):
                with self.assertRaisesRegex(ValueError, 'cancelled'):
                    with ExitStack() as lifetime, patch('tools.bitmap_objects.threading.active_count', return_value=threads):
                        with open_bitmap_input(source, scanner=self.scanner, cache_scope=lifetime):
                            self.assertEqual(gc.isenabled(), initial and threads > 1)
                            raise ValueError('cancelled')
                self.assertEqual(gc.isenabled(), initial)
            output = root/'rust.pdf'
            with patch.dict(os.environ, {'PDF_RUST_BITMAP_DEFLATE': os.environ['PDF_RUST_NAV_LIBRARY']}):
                optimize_bitmap(source, output, paper='source', skip_verification=True)
            report = json.loads(output.with_suffix('.json').read_text())
            self.assertEqual(gc.isenabled(), initial)
            prep = report['source_preparation']
            self.assertGreaterEqual(report['input_scan']['rust_objects'], 2)
            counts = prep['snapshot_scan']
            self.assertTrue(counts['early_syntax'])
            self.assertTrue(counts['rust_index'])
            self.assertTrue(prep['active_index']['rust_index'])
            self.assertGreaterEqual(counts['rust_objects'], 2)
            self.assertEqual(counts['indexed'], counts['rust_objects'] + counts['python_objects'])
            self.assertGreater(counts['python_objects'], 0)
            self.assertTrue(prep['preservation']['complete'])
            times = prep['snapshot_timings']
            for task in ('source_qpdf', 'candidate_qpdf', 'source_recheck', 'candidate_index', 'candidate_read', 'graph_comparison'):
                self.assertGreaterEqual(times[task], 0)
                self.assertLessEqual(times[task], times['parallel_wall'])

            fallback = root/'fallback.pdf'
            with patch.dict(os.environ, {'PDF_RUST_BITMAP_DEFLATE': ''}):
                optimize_bitmap(source, fallback, paper='source', skip_verification=True)
            previous = json.loads(fallback.with_suffix('.json').read_text())['source_preparation']
            self.assertNotIn('snapshot_scan', previous)
            self.assertEqual(prep['preservation'], previous['preservation'])
            self.assertEqual(prep['output_sha256'], previous['output_sha256'])
            with PdfReader(output) as accelerated, PdfReader(fallback) as ordinary:
                self.assertEqual(len(accelerated.pages), len(ordinary.pages))
                self.assertEqual(accelerated.pages[0].get_contents().get_data(),
                                 ordinary.pages[0].get_contents().get_data())
                image_a = accelerated.pages[0]['/Resources']['/XObject']['/StudyImage'].get_data()
                image_b = ordinary.pages[0]['/Resources']['/XObject']['/StudyImage'].get_data()
                self.assertEqual(image_a, image_b)

    def test_early_syntax_still_requires_reviewed_source_bytes(self):
        from threading import Event
        from bitmap_study import open_bitmap_input
        from pdf_runtime import filehash
        from test_overnight import BooxPreprocessingTests
        from tools import normalize_boox

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            seed = root/'seed.pdf'
            with PdfWriter() as writer:
                writer.add_blank_page(64, 70)
                writer.add_metadata({'/Title': 'Original'})
                writer.write(seed)
            source = BooxPreprocessingTests().incremental(root, seed=seed)
            digest = filehash(source)
            output = root/'snapshot.pdf'
            for change in ('memory', 'disk'):
                candidate_started = Event()
                def syntax(path, *_):
                    if path != source:
                        candidate_started.set()

                with (self.subTest(change=change),
                      open_bitmap_input(source, scanner=self.scanner) as (reader, policy),
                      patch.object(normalize_boox, 'check_qpdf', syntax),
                      patch.object(normalize_boox, '_snapshot_syntax_workers', return_value=2)):
                    prepare, _ = normalize_boox.snapshot_preparation(
                        policy, reader, for_bitmap=True, snapshot_scanner=self.scanner)
                    if change == 'memory':
                        reader.stream.seek(0)
                        reader.stream.write(b'!')
                    else:
                        with source.open('ab') as f:
                            f.write(b' ')
                    with self.assertRaisesRegex(ValueError, 'Original'):
                        prepare(source, output, expected_source_sha256=digest)
                    self.assertTrue(candidate_started.is_set())
                    self.assertFalse(output.exists())
                    self.assertFalse(list(root.glob('pdf-index-*')))

    def test_rust_snapshot_rejects_changed_orphans_and_both_syntax_failures(self):
        from bitmap_study import optimize_bitmap
        from lossless_verify import PreservationMismatch, _ExactFloat
        from pypdf.generic import DictionaryObject, NameObject, NumberObject
        from test_overnight import BooxPreprocessingTests
        from tools import normalize_boox

        with (tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder,
              patch.dict(os.environ, {'PDF_RUST_BITMAP_DEFLATE': os.environ['PDF_RUST_NAV_LIBRARY']}),
              patch('tools.normalize_boox._snapshot_syntax_workers', return_value=2)):
            root = Path(folder)
            seed = root/'seed.pdf'
            with PdfWriter() as writer:
                writer.add_blank_page(80, 100)
                writer.add_metadata({'/Title': 'Snapshot rejection'})
                writer._add_object(DictionaryObject({
                    NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Stamp'),
                    NameObject('/Counter'): NumberObject(4567),
                    NameObject('/Value'): _ExactFloat('1.00000000000000001')}))
                writer.write(seed)
            source = BooxPreprocessingTests().incremental(root, seed=seed)
            output = root/'output.pdf'
            verify = normalize_boox.verify_lossless

            for before, after in ((b'4567', b'4568'), (b'/Stamp', b'/Other'),
                                  (b'1.00000000000000001', b'1.00000000000000002')):
                def tamper(original, candidate, *args, **kwargs):
                    data = candidate.read_bytes()
                    self.assertIn(before, data)
                    candidate.write_bytes(data.replace(before, after, 1))
                    return verify(original, candidate, *args, **kwargs)

                with (self.subTest(value=before), patch('tools.normalize_boox.verify_lossless', tamper),
                      self.assertRaisesRegex(PreservationMismatch, 'unreferenced')):
                    optimize_bitmap(source, output, paper='source', skip_verification=True)
                self.assertFalse(output.exists())

            for fail_on_source in (True, False):
                def syntax(path, *args):
                    if (path == source) == fail_on_source:
                        raise ValueError('Syntax check failed')

                with (self.subTest(source=fail_on_source), patch('tools.normalize_boox.check_qpdf', syntax),
                      self.assertRaisesRegex(ValueError, 'Syntax check failed')):
                    optimize_bitmap(source, output, paper='source', skip_verification=True)
                self.assertFalse(output.exists())
                self.assertFalse(output.with_suffix('.json').exists())


if __name__ == '__main__':
    unittest.main()
