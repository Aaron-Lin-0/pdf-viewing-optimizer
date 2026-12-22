import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfWriter, PdfReader
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, IndirectObject, NameObject,
                           NumberObject, TextStringObject)

from bitmap_study import optimize_bitmap, preflight, settings


class BitmapStudyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.source = self.root/'source.pdf'
        self.output = self.root/'study.pdf'

    def fixture(self, *, rotate=False, text=False, annotation=False):
        with PdfWriter() as writer:
            page = writer.add_blank_page(72, 96)
            stream = DecodedStreamObject()
            stream.set_data(b'0 0 0 RG 1 w 5 5 m 65 90 l S 10 15 2 2 re f\n')
            page[NameObject('/Contents')] = writer._add_object(stream)
            if rotate: page.rotate(90)
            if text:
                page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({
                    NameObject('/F1'): writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                    NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))})})
                stream.set_data(b'BT /F1 12 Tf 10 20 Td (search) Tj ET')
            if annotation:
                from pypdf.annotations import Text
                writer.add_annotation(0, Text(rect=(1, 1, 20, 20), text='keep comment'))
            writer.add_metadata({'/Title': 'Generated study control'})
            writer.add_attachment('control.txt', b'attachment data')
            writer.add_outline_item('Page one', 0)
            writer.set_page_label(0, 0, style='/D', prefix='Study ', start=1)
            writer.write(self.source)

    def test_saved_images_features_and_batch_identity(self):
        self.fixture()
        from batch_workflow import Job, validate_result
        from pdf_runtime import filehash
        before = filehash(self.source)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertEqual(report['pages'][0]['pixels'], [300, 400])
        self.assertTrue(report['verification']['complete'])
        stage_times = {row['stage']: row['wall_seconds'] for row in report['stages']}
        self.assertIn('study writer preparation', stage_times)
        self.assertIn('study rasterization', stage_times)
        self.assertIn('study saved verification', stage_times)
        self.assertAlmostEqual(sum(stage_times.values()), report['total_elapsed_seconds'], places=6)
        self.assertEqual(filehash(self.source), before)
        with PdfReader(self.output) as reader:
            self.assertEqual(reader.metadata.title, 'Generated study control')
            self.assertEqual(reader.attachments['control.txt'], [b'attachment data'])
            self.assertEqual(reader.outline[0].title, 'Page one')
            self.assertEqual(reader.page_labels, ['Study 1'])
        job = Job(self.source, self.output, before, 'ready', profile='bitmap', study_paper='source', skip_verification=False)
        self.assertEqual(validate_result(job)[0], 'optimized')
        from dataclasses import replace
        with self.assertRaisesRegex(RuntimeError, 'settings'):
            validate_result(replace(job, study_dpi=450))

    def test_parallel_saved_images_check_final_page_and_progress(self):
        from bitmap_study import _verify_images
        with PdfWriter() as writer:
            for width in (72, 90, 108):
                writer.add_blank_page(width, 96)
            writer.write(self.source)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertEqual(report['image_verification_workers'], 1)
        records = report['pages']
        with PdfReader(self.output) as reader, patch('builtins.print') as progress:
            _verify_images(reader, records, lambda _: None, 2)
            self.assertEqual([c.args[0] for c in progress.call_args_list],
                             [f'Study pages verified: {n}/3' for n in (1, 2, 3)])
            progress.reset_mock()
            records[-1]['image_sha256'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'image changed'):
                _verify_images(reader, records, lambda _: None, 2)
            self.assertEqual(progress.call_count, 2)

    def test_saved_image_rejects_excess_or_trailing_bytes(self):
        import hashlib
        import zlib
        from bitmap_study import _verify_pixels
        from lossless_verify import UnsupportedPDF, _transport_digest
        data = b'x' * 131072
        encoded = zlib.compress(data)
        digest = hashlib.sha256(data).hexdigest()
        with self.assertRaisesRegex(ValueError, 'image changed'):
            _verify_pixels(encoded, 1, digest, lambda _: None)
        with self.assertRaisesRegex(UnsupportedPDF, 'trailing'):
            _verify_pixels(encoded + b'x', len(data), digest, lambda _: None)
        stream = DecodedStreamObject()
        stream[NameObject('/Filter')] = NameObject('/FlateDecode')
        stream._data = encoded + b'x'
        with self.assertRaisesRegex(UnsupportedPDF, 'trailing'):
            _transport_digest(stream, lambda: None, [0])

    def test_rotated_letter_fit(self):
        self.fixture(rotate=True)
        optimize_bitmap(self.source, self.output, skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertEqual(report['pages'][0]['pixels'], [2550, 1913])
        with PdfReader(self.output) as reader:
            self.assertEqual(list(reader.pages[0].mediabox), [0, 0, 612, 792])
            self.assertEqual(reader.pages[0].rotation, 0)

    def test_source_paper_preserves_fractional_physical_dimensions(self):
        from pypdf.generic import NumberObject
        with PdfWriter() as writer:
            page = writer.add_blank_page(72.123456, 96)
            page[NameObject('/UserUnit')] = NumberObject(2)
            page.rotate(90)
            writer.write(self.source)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertEqual(report['pages'][0]['pixels'], [800, 602])
        with PdfReader(self.output) as reader:
            page = reader.pages[0]
            self.assertEqual(page.user_unit, 1)
            self.assertEqual(page.mediabox.width, 192)
            self.assertAlmostEqual(page.mediabox.height, 144.246912, places=4)
            self.assertEqual(list(map(float, page.mediabox))[2:], report['pages'][0]['paper_points'])

    def test_whole_page_bookmark_with_chained_action_is_rejected(self):
        from pypdf.generic import TextStringObject
        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            bookmark = writer.add_outline_item('Page one', 0).get_object()
            bookmark['/A'][NameObject('/Next')] = DictionaryObject({
                NameObject('/S'): NameObject('/URI'), NameObject('/URI'): TextStringObject('https://example.invalid/')})
            writer.write(self.source)
        with self.assertRaisesRegex(ValueError, 'bookmark actions'):
            preflight(self.source)
        with self.assertRaisesRegex(ValueError, 'bookmark actions'):
            optimize_bitmap(self.source, self.output, skip_verification=False)
        self.assertFalse(self.output.exists())

    def test_encryption_and_signature_fields_fail_preflight_and_publication(self):
        for protected in ('Encrypted', 'signatures'):
            with self.subTest(protected=protected), PdfWriter() as writer:
                writer.add_blank_page(72, 96)
                if protected == 'Encrypted':
                    writer.encrypt('secret')
                else:
                    writer._root_object[NameObject('/AcroForm')] = DictionaryObject({
                        NameObject('/Fields'): ArrayObject([
                            writer._add_object(DictionaryObject({NameObject('/FT'): NameObject('/Sig')}))])})
                writer.write(self.source)
                with self.assertRaisesRegex(ValueError, protected):
                    preflight(self.source)
                with self.assertRaises(ValueError):
                    optimize_bitmap(self.source, self.output, skip_verification=False)
                self.assertFalse(any(self.output.with_suffix(suffix).exists() for suffix in ('.pdf', '.json', '.md')))

    def test_search_and_annotations_declined(self):
        for option in ('text', 'annotation'):
            with self.subTest(option=option):
                self.fixture(**{option: True})
                with self.assertRaises(ValueError): preflight(self.source)
                self.assertFalse(self.output.exists())
        self.fixture(text=True, annotation=True)
        with self.assertRaisesRegex(ValueError, 'annotations'):
            preflight(self.source, flatten_text=True)

    def handwriting_fixture(self, *, comment=False, hidden=False, missing_resource=False, missing_layer=False,
                            bad_state=False):
        with PdfWriter() as writer:
            def numbers(*values):
                return ArrayObject([NumberObject(value) for value in values])

            for subtype in ('/Stamp', '/Ink'):
                page = writer.add_blank_page(72, 96)
                annotation = DictionaryObject({NameObject('/Type'): NameObject('/Annot'),
                                               NameObject('/Subtype'): NameObject(subtype),
                                               NameObject('/F'): NumberObject(2 if hidden else 4),
                                               NameObject('/Rect'): numbers(8, 12, 56, 68)})
                if subtype == '/Stamp':
                    form = DecodedStreamObject()
                    body = b'/GS gs 0 0 1 rg 2 2 44 50 re f'
                    if missing_resource:
                        body = b'/Missing Do'
                    if bad_state:
                        body = b'/GS gs 1 /GS gs 2 2 44 50 re f'
                    form.set_data(body)
                    states = DictionaryObject({NameObject('/GS'): DictionaryObject()})
                    form.update({NameObject('/Subtype'): NameObject('/Form'),
                                 NameObject('/BBox'): numbers(0, 0, 48, 56),
                                 NameObject('/Resources'): DictionaryObject({NameObject('/ExtGState'): states})})
                    annotation[NameObject('/Name')] = NameObject('/#ONYX-STROKE')
                    appearance = writer._add_object(form)
                    annotation[NameObject('/AP')] = DictionaryObject({NameObject('/N'): appearance})
                    writer.root_object[NameObject('/PrivateAppearance')] = appearance
                    annotation[NameObject('/OnyxMatrix')] = numbers(1, 0, 0, 1, 0, 0)
                    annotation[NameObject('/OnyxRect')] = numbers(8, 12, 56, 68)
                    annotation[NameObject('/Rotate')] = NumberObject(90)
                    if missing_layer:
                        annotation[NameObject('/OC')] = IndirectObject(0, 0, writer)
                else:
                    annotation[NameObject('/InkList')] = ArrayObject([numbers(14, 18, 28, 63, 49, 30)])
                    annotation[NameObject('/C')] = numbers(1, 0, 0)
                if comment:
                    annotation[NameObject('/Contents')] = TextStringObject('Keep this visible comment')
                page[NameObject('/Annots')] = ArrayObject([writer._add_object(annotation)])
            writer.add_outline_item('Handwritten notes', 0)
            writer.write(self.source)

    def test_bitmap_rasterizes_boox_stamps_and_standard_ink(self):
        from contextlib import closing
        import pypdfium2 as pdfium

        self.handwriting_fixture()
        self.assertEqual(preflight(self.source)['page_ink_counts'], [1, 1])
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(report['ink_annotations_flattened'], 2)
        with pdfium.PdfDocument(self.source) as original, PdfReader(self.output) as saved:
            self.assertEqual(saved.outline[0].title, 'Handwritten notes')
            self.assertEqual(saved.root_object['/PrivateAppearance'].get_data(), b'/GS gs 0 0 1 rg 2 2 44 50 re f')
            for index, written in enumerate(saved.pages):
                self.assertNotIn('/Annots', written)
                image = written['/Resources']['/XObject']['/StudyImage']
                self.assertEqual(image['/ColorSpace'], '/DeviceRGB')
                with closing(original[index]) as page:
                    for draw in (False, True):
                        with closing(page.render(scale=300/72, draw_annots=draw)) as bitmap:
                            with bitmap.to_pil().convert('RGB') as pixels:
                                if draw:
                                    self.assertTrue(image.get_data() == pixels.tobytes())
                                else:
                                    self.assertTrue(image.get_data() != pixels.tobytes())

    def test_bitmap_prepares_classic_incremental_boox_ink_with_a_missing_layer(self):
        from batch_workflow import BatchController, plan_batch
        from test_overnight import BooxPreprocessingTests
        from tools.normalize_boox import CLASSIC_INCREMENTAL_POLICY
        self.handwriting_fixture(missing_layer=True)
        incremental = BooxPreprocessingTests().incremental(self.root, seed=self.source)
        job, = plan_batch([incremental], profile='bitmap', study_paper='a5', skip_verification=False)
        self.assertEqual(job.status, 'ready', job.error)
        self.assertEqual(job.current_revision, CLASSIC_INCREMENTAL_POLICY)
        result, = BatchController([job]).run()
        self.assertEqual(result.status, 'optimized', result.error)
        report = json.loads(result.output.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(report['ink_annotations_flattened'], 2)
        self.assertEqual(report['source_preparation']['normalized_missing_OC'], [[0, 0]])
        self.assertTrue(report['source_preparation']['preservation']['complete'])
        self.assertNotIn('snapshot_method', report['source_preparation'])
        self.assertTrue(report['snapshot_reader_reused'])
        self.assertNotIn('review_inventory_reused', report)

    def test_flat_classic_snapshot_matches_full_rewrite(self):
        from test_overnight import BooxPreprocessingTests
        from tools import normalize_boox
        from pdf_runtime import filehash
        self.fixture(rotate=True)
        source = BooxPreprocessingTests().incremental(self.root, seed=self.source)
        original = filehash(source)
        reference = self.root/'reference.pdf'
        with patch('tools.normalize_boox._flat_bitmap_index', return_value=None):
            optimize_bitmap(source, reference, paper='source', skip_verification=False)
        with patch('tools.normalize_boox.build_qpdf_candidate', side_effect=AssertionError('Unexpected rewrite')):
            optimize_bitmap(source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text(encoding='utf-8'))
        previous = json.loads(reference.with_suffix('.json').read_text(encoding='utf-8'))
        proof = report['source_preparation']
        self.assertEqual(proof['snapshot_method'], 'flat-classic-index')
        self.assertTrue(proof['active_index']['agreement'])
        self.assertTrue(proof['preservation']['complete'])
        self.assertTrue(report['snapshot_reader_reused'])
        self.assertTrue(report['verification']['complete'])
        self.assertEqual(report['pages'], previous['pages'])
        self.assertEqual(report['inventory'], previous['inventory'])
        self.assertEqual(filehash(source), original)
        direct = normalize_boox.normalize_classic_incremental(source, self.root/'direct.pdf')
        self.assertNotIn('snapshot_method', direct)

    def test_classic_source_preload_matches_independent_reader(self):
        from bitmap_study import open_bitmap_input
        from test_overnight import BooxPreprocessingTests
        from tools.normalize_boox import open_direct_input

        with PdfWriter() as writer:
            page = writer.add_blank_page(120, 100)
            stream = DecodedStreamObject()
            stream.set_data(b'1 w 5 5 m 60 90 l S\n')
            contents = writer._add_object(stream.flate_encode())
            page[NameObject('/Contents')] = contents
            orphan = writer._add_object(DictionaryObject({
                NameObject('/Type'): NameObject('/Annot'),
                NameObject('/Subtype'): NameObject('/Stamp'),
                NameObject('/AP'): DictionaryObject({NameObject('/N'): contents}),
                NameObject('/T'): TextStringObject('Example'),
            }))
            writer.add_metadata({'/Title': 'Compressed drawing'})
            writer.write(self.source)
        source = BooxPreprocessingTests().incremental(self.root, seed=self.source)
        progress = []
        with open_bitmap_input(source, input_progress=lambda *args: progress.append(args)) as (fast, policy):
            self.assertEqual(fast.bitmap_input_scan['preloaded'], 2)
            self.assertEqual(progress[-1], (len(fast.xref[0]), len(fast.xref[0])))
            with open_direct_input(source) as (plain, other_policy):
                self.assertEqual(policy, other_policy)
                self.assertFalse(hasattr(plain, 'bitmap_input_scan'))
                for reader in (fast, plain):
                    stamp = reader.get_object(orphan.idnum)
                    self.assertIs(stamp.indirect_reference.pdf, reader)
                    self.assertEqual(stamp['/T'].original_bytes, b'Example')
                    self.assertIs(stamp['/AP']['/N'], reader.get_object(contents.idnum))
                self.assertEqual(fast.get_object(contents.idnum)._data, plain.get_object(contents.idnum)._data)
        optimize_bitmap(source, self.output, paper='source', skip_verification=True)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertEqual(report['input_scan']['preloaded'], 2)
        self.assertTrue(report['source_preparation']['preservation']['complete'])
        self.assertTrue(report['snapshot_reader_reused'])

    def test_classic_source_preload_still_rejects_orphan_signature_fields(self):
        from test_overnight import BooxPreprocessingTests
        from tools.bitmap_objects import preload_classic_objects
        with PdfWriter() as writer:
            writer.add_blank_page(120, 100)
            writer._add_object(DictionaryObject({
                NameObject('/Type'): NameObject('/Annot'), NameObject('/FT'): NameObject('/Sig')}))
            writer.add_metadata({'/Title': 'Orphan signature'})
            writer.write(self.source)
        source = BooxPreprocessingTests().incremental(self.root, seed=self.source)
        scans = []

        def observe(reader, **options):
            preload_classic_objects(reader, **options)
            scans.append(reader.bitmap_input_scan)

        with patch('bitmap_study.preload_classic_objects', observe):
            with self.assertRaisesRegex(ValueError, 'signature'):
                optimize_bitmap(source, self.output, paper='source', skip_verification=True)
        self.assertEqual(scans[0]['preloaded'], 1)
        self.assertFalse(self.output.exists())

    def test_source_dictionary_subset_and_fallback(self):
        from io import BytesIO
        from lossless_verify import strict_parsing
        from pypdf.generic import read_object
        from tools.bitmap_objects import _dictionary

        class Reader:
            strict = True

        reader = Reader()
        header = b'17 0 obj\r\n'
        body = (rb'<</Type/Annot/Name/#23ink/Rect[.1234567890123456789 2 -4 7.5]'
                rb'/T(a\\b\(c\))/AP<</N 19 0 R>>/Flags[true false]>>')
        data = header + body + b'\r\nendobj\n'
        actual = _dictionary(data, 0, len(data), 17, reader, {})
        with strict_parsing():
            expected = read_object(BytesIO(body + b'\nendobj\n'), reader)
        self.assertEqual(actual, expected)
        self.assertEqual(actual['/Rect'][0].exact_decimal, expected['/Rect'][0].exact_decimal)
        self.assertEqual(actual['/T'].original_bytes, expected['/T'].original_bytes)
        keys = {}
        first = _dictionary(data, 0, len(data), 17, reader, keys)
        second = _dictionary(data, 0, len(data), 17, reader, keys)
        self.assertIs(next(iter(first)), next(iter(second)))
        self.assertIsNot(first['/Type'], second['/Type'])
        self.assertIsNot(first['/AP'], second['/AP'])
        self.assertEqual(first['/T'].autodetect_pdfdocencoding, expected['/T'].autodetect_pdfdocencoding)
        self.assertIsNone(_dictionary(data, 0, len(data), 18, reader, {}))
        self.assertIsNone(_dictionary(data, 0, len(data)-4, 17, reader, {}))
        for invalid in (
                b'<</Type/Annot/Type/Sig>>', b'<</Type/Annot/T#79pe/Sig>>',
                b'<</Type/Annot/X<4142>>>', b'<</Type/Annot/X(a(b)c)>>',
                rb'<</Type/Annot/X(\101)>>', b'<</Type/Annot/X 1 2 R>>',
                b'<</Type/Annot/X 1 %comment\n>>', b'<</Type/Annot/X>>',
                b'<</Type/Annot/X[1 2>>', b'<</Type/Annot/X[' + b'1 '*260 + b']>>',
                b'<</Type/Annot/X' + b'['*9 + b']'*9 + b'>>',
                b'<</Type/Annot/X(' + b'y'*16384 + b')>>',
                b'<</Filter/FlateDecode/Length 5 0 R>>stream\nabc\nendstream',
                b'<</Filter/FlateDecode/Length 2>>stream\nabc\nendstream',
                b'<</Filter/FlateDecode/Length 3>>stream\nabc\nunexpected',
                b'<</Filter/FlateDecode/Length 4>>stream\nabc\nendstream'):
            record = header + invalid + b'\nendobj\n'
            with self.subTest(record=invalid[:60]):
                self.assertIsNone(_dictionary(record, 0, len(record), 17, reader, {}))

    def test_flat_snapshot_checks_candidate_index_and_refuses_changed_orphans(self):
        from test_overnight import BooxPreprocessingTests
        from tools import normalize_boox
        from lossless_verify import PreservationMismatch

        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            writer._add_object(TextStringObject('UnusedValue'))
            writer.add_metadata({'/Title': 'Original'})
            writer.write(self.source)
        source = BooxPreprocessingTests().incremental(self.root, seed=self.source)
        verify_index = normalize_boox._verify_active_index

        def disagree(path, *args):
            if Path(path) != source:
                raise ValueError('Candidate index disagreement')
            return verify_index(path, *args)

        with patch('tools.normalize_boox._verify_active_index', disagree):
            with self.assertRaisesRegex(ValueError, 'Candidate index disagreement'):
                optimize_bitmap(source, self.output, paper='source', skip_verification=True)
        self.assertFalse(self.output.exists())
        verify = normalize_boox.verify_lossless

        def change_orphan(original, candidate, *args, **kwargs):
            data = candidate.read_bytes()
            self.assertIn(b'UnusedValue', data)
            candidate.write_bytes(data.replace(b'UnusedValue', b'EditedValue'))
            return verify(original, candidate, *args, **kwargs)

        with patch('tools.normalize_boox.verify_lossless', change_orphan):
            with self.assertRaisesRegex(PreservationMismatch, 'unreferenced'):
                optimize_bitmap(source, self.output, paper='source', skip_verification=False)
        self.assertFalse(self.output.exists())

    def test_retained_snapshot_is_bound_to_prepared_bytes_and_closed_on_failure(self):
        from test_overnight import BooxPreprocessingTests
        from tools.normalize_boox import normalize_classic_incremental

        self.fixture()
        source = BooxPreprocessingTests().incremental(self.root, seed=self.source)
        retained = []

        def change_snapshot(*args, _retain_snapshot_reader, **kwargs):
            def alter(reader, scope):
                retained.append(reader)
                _retain_snapshot_reader(reader, scope)
                reader.stream.seek(0, 2)
                reader.stream.write(b'changed')
            return normalize_classic_incremental(*args, _retain_snapshot_reader=alter, **kwargs)

        with patch('tools.normalize_boox.normalize_classic_incremental', change_snapshot):
            with self.assertRaisesRegex(ValueError, 'does not match the verified snapshot'):
                optimize_bitmap(source, self.output, paper='source', skip_verification=True)
        self.assertEqual(len(retained), 1)
        self.assertTrue(retained[0].stream.closed)
        self.assertFalse(self.output.exists())

    def test_bitmap_declines_handwriting_with_comments_hidden_flags_or_missing_resources(self):
        cases = (('comment', 'interactive annotations'), ('hidden', 'visibility flags'),
                 ('missing_resource', 'Unresolved drawing resource'), ('bad_state', 'Invalid drawing resource operands'))
        for option, message in cases:
            with self.subTest(option=option):
                self.handwriting_fixture(**{option: True})
                with self.assertRaisesRegex(ValueError, message):
                    preflight(self.source)
                with self.assertRaisesRegex(ValueError, message):
                    optimize_bitmap(self.source, self.output, skip_verification=False)
                self.assertFalse(self.output.exists())

    def test_selected_iso_paper_size_reaches_output_and_batch_report(self):
        from batch_workflow import PAPER_LABELS, plan_batch
        self.fixture(rotate=True)
        for paper in ('a3', 'a4', 'a5', 'a6', 'b5', 'legal', 'tabloid'):
            self.assertIn(paper, PAPER_LABELS)
            self.assertEqual(plan_batch([self.source], profile='bitmap', study_paper=paper, skip_verification=False)[0].status, 'ready')
        checked = []
        plan_batch([self.source], profile='bitmap', study_paper='a5',
                   page_progress=lambda path, done, total: checked.append((path, done, total)), skip_verification=False)
        self.assertEqual(checked, [(self.source.resolve(), 1, 1)])
        optimize_bitmap(self.source, self.output, paper='a5', skip_verification=False)
        with PdfReader(self.output) as reader:
            page = reader.pages[0]
            self.assertAlmostEqual(float(page.mediabox.width) * 25.4 / 72, 148.0, places=3)
            self.assertAlmostEqual(float(page.mediabox.height) * 25.4 / 72, 210.0, places=3)
            self.assertEqual(page.rotation, 0)

    def test_reviewed_flatten_text_preserves_pixels_and_nested_bookmarks(self):
        from contextlib import closing
        from dataclasses import replace
        import pypdfium2 as pdfium
        from batch_workflow import BatchController, confirmation_text, plan_batch, validate_result
        from pdf_runtime import filehash
        from test_overnight import BooxPreprocessingTests

        self.fixture(text=True)
        base = self.root/'nested.pdf'
        with closing(PdfWriter(clone_from=self.source)) as writer:
            writer.add_blank_page(48, 72)
            parent = writer.add_outline_item('Chapter', 0)
            writer.add_outline_item('Section', 1, parent=parent)
            writer.write(base)
        incremental = BooxPreprocessingTests().incremental(self.root, seed=base)
        digest = filehash(incremental)
        unchecked, = plan_batch([incremental], profile='bitmap', study_paper='source', skip_verification=False)
        self.assertEqual(unchecked.status, 'rejected')
        self.assertIn('Enable Flatten text', unchecked.error)
        job, = plan_batch([incremental], profile='bitmap', study_paper='source', study_flatten_text=True, skip_verification=False)
        self.assertEqual(job.status, 'ready', job.error)
        self.assertTrue(job.current_revision)
        review = confirmation_text([job])
        self.assertIn('Text search, selection, copying and OCR are lost', review)
        self.assertIn('snapshot of the current revision', review)
        result, = BatchController([job]).run()
        self.assertEqual(result.status, 'optimized', result.error)
        report = json.loads(result.output.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertTrue(report['settings']['flatten_text'])
        self.assertEqual(report['pages_with_searchable_text_flattened'], 1)
        self.assertTrue(report['source_preparation']['preservation']['complete'])
        self.assertEqual(report['inventory']['bookmarks'], 3)
        with PdfReader(result.output) as reader:
            self.assertEqual(reader.outline[1].title, 'Chapter')
            self.assertEqual(reader.outline[2][0].title, 'Section')
            self.assertEqual(reader.get_destination_page_number(reader.outline[2][0]), 1)
            self.assertEqual(reader.pages[0].extract_text(), '')
            self.assertEqual(reader.attachments['control.txt'], [b'attachment data'])
            image_data = reader.pages[0]['/Resources']['/XObject']['/StudyImage'].get_data()
        with pdfium.PdfDocument(incremental) as original, closing(original[0]) as page:
            with closing(page.render(scale=300/72, draw_annots=True)) as bitmap:
                self.assertEqual(bitmap.to_pil().convert('L').tobytes(), image_data)
        self.assertEqual(filehash(incremental), digest)
        with self.assertRaisesRegex(RuntimeError, 'settings'):
            validate_result(replace(job, study_flatten_text=False))

    def test_nested_whole_page_bookmarks_work_without_text_loss_opt_in(self):
        from pypdf.generic import Fit

        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            writer.add_blank_page(48, 72)
            parent = writer.add_outline_item('Chapter', 0)
            writer.add_outline_item('Section', 1, parent=parent)
            writer.write(self.source)
            self.assertEqual(preflight(self.source)['bookmarks'], 2)
            optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
            with PdfReader(self.output) as saved:
                self.assertEqual(saved.get_destination_page_number(saved.outline[1][0]), 1)
            writer.add_outline_item('Position', 1, parent=parent, fit=Fit.xyz(left=10))
            writer.write(self.source)
        with self.assertRaisesRegex(ValueError, 'whole-page bookmarks'):
            preflight(self.source, flatten_text=True)

    def test_flatten_text_rejects_unresolved_font_selection(self):
        with PdfWriter() as writer:
            page = writer.add_blank_page(72, 96)
            content = DecodedStreamObject()
            content.set_data(b'BT /Missing 10 Tf 10 20 Td (visible) Tj ET')
            page[NameObject('/Contents')] = writer._add_object(content)
            writer.write(self.source)
        with self.assertRaisesRegex(ValueError, '/Font /Missing'):
            preflight(self.source, flatten_text=True)

    def test_collision_and_failed_publication(self):
        self.fixture()
        self.output.with_suffix('.md').write_text('existing')
        with self.assertRaises(FileExistsError): optimize_bitmap(self.source, self.output, skip_verification=False)
        self.assertEqual(self.output.with_suffix('.md').read_text(), 'existing')
        self.output.with_suffix('.md').unlink()
        with patch('bitmap_study.shutil.copyfileobj', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError): optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.output.with_suffix('.json').exists())


    def test_cli_rejects_undefined_xobject_in_page_and_nested_form(self):
        import subprocess
        import sys
        from pypdf.generic import NumberObject
        from pdf_runtime import check_qpdf, qpdf_identity

        for in_form in (False, True):
            with self.subTest(in_form=in_form), PdfWriter() as writer:
                page = writer.add_blank_page(72, 96)
                content = DecodedStreamObject()
                body = b'0 0 12 12 re f /MissingMark Do'
                if in_form:
                    form = DecodedStreamObject()
                    form.set_data(body)
                    form.update({NameObject('/Type'): NameObject('/XObject'),
                                 NameObject('/Subtype'): NameObject('/Form'),
                                 NameObject('/BBox'): ArrayObject([NumberObject(n) for n in (0, 0, 72, 96)]),
                                 NameObject('/Resources'): DictionaryObject()})
                    page[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'): DictionaryObject({
                        NameObject('/Form'): writer._add_object(form)})})
                    body = b'/Form Do'
                content.set_data(body)
                page[NameObject('/Contents')] = writer._add_object(content)
                writer.write(self.source)
                original = self.source.read_bytes()
                check_qpdf(self.source, qpdf_identity())
                with self.assertRaisesRegex(ValueError, '/XObject /MissingMark'):
                    preflight(self.source)
                result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1]/'optimize_pdf.py'),
                                         str(self.source), str(self.output), '--viewing-copy',
                                         '--viewing-profile', 'bitmap', '--study-paper', 'source'],
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('/XObject /MissingMark', result.stderr)
                self.assertNotIn('Study pages rasterized', result.stdout)
                self.assertEqual(self.source.read_bytes(), original)
                self.assertFalse(any(self.output.with_suffix(ext).exists() for ext in ('.pdf', '.json', '.md')))

    def test_review_rejects_definite_document_budget_before_rasterizing(self):
        from batch_workflow import plan_batch

        with PdfWriter() as writer:
            for _ in range(2):
                writer.add_blank_page(72, 72)
            writer.write(self.source)
        with patch('bitmap_study.MAX_DECODED_BYTES', 100_000):
            job, = plan_batch([self.source], profile='bitmap', study_paper='source', skip_verification=False)
        self.assertEqual(job.status, 'rejected')
        self.assertIn('By page 2, even grayscale images exceed', job.error)
        self.assertIsNone(job.output)

    def test_cumulative_image_budget_and_completed_page_progress(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from viewing_copy_gui import stage_progress, verified_page_fraction

        def make(count):
            with PdfWriter() as writer:
                for _ in range(count):
                    writer.add_blank_page(72, 72)
                writer.write(self.source)

        single_page_log = StringIO()
        with patch('bitmap_study.MAX_ENCODED_IMAGE_BYTES', 200):
            make(1)
            with redirect_stdout(single_page_log):
                optimize_bitmap(self.source, self.root/'single.pdf', paper='source', skip_verification=False)
            make(2)
            over_budget_log = StringIO()
            with redirect_stdout(over_budget_log), self.assertRaisesRegex(ValueError, 'total encoded image limit'):
                optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        self.assertFalse(any(self.output.with_suffix(ext).exists() for ext in ('.pdf', '.json', '.md')))
        self.assertIn('Study pages rasterized: 1/2', over_budget_log.getvalue())
        self.assertNotIn('Study pages rasterized: 2/2', over_budget_log.getvalue())
        self.assertNotIn('Stage: study saved verification', over_budget_log.getvalue())

        progress = single_page_log.getvalue().splitlines()
        milestones = ['Stage: study rasterization', 'Study pages rasterized: 1/1',
                      'Stage: study packing', 'Stage: study saved verification',
                      'Study pages verified: 1/1', 'Stage: publication']
        self.assertEqual([line for line in progress if line in milestones], milestones)
        self.assertEqual(verified_page_fraction('Study pages rasterized: 1/2'), .5)
        self.assertEqual(verified_page_fraction('Study input objects scanned: 4096/16384'), .25)
        self.assertEqual(verified_page_fraction('Study pages verified: 1/1'), 1)
        _, raster_end = stage_progress('study rasterization', 10)
        verification_start, verification_end = stage_progress('study saved verification', raster_end)
        publication_start, publication_end = stage_progress('publication', verification_end)
        self.assertTrue(raster_end < verification_start < verification_end < publication_start < publication_end < 100)

    def test_settings_and_source_hash(self):
        from optimize_pdf import optimize

        self.fixture()
        with self.assertRaises(ValueError): settings('letter', 100)
        with self.assertRaisesRegex(ValueError, 'require the bitmap profile'):
            optimize(self.source, self.output, viewing_copy=True, viewing_profile='quick', study_flatten_text=True)
        with self.assertRaisesRegex(ValueError, 'hash'):
            optimize_bitmap(self.source, self.output, '0'*64, skip_verification=False)

    def test_budgets_and_batch_recovery_settings(self):
        self.fixture()
        from pdf_runtime import DiskBudgetExceeded
        with self.assertRaises(DiskBudgetExceeded):
            optimize_bitmap(self.source, self.output, paper='source', disk_budget_bytes=1, skip_verification=False)
        self.assertFalse(self.output.exists())
        from batch_workflow import plan_batch, _save_job, confirmation_text
        job = plan_batch([self.source], profile='bitmap', study_paper='source', study_dpi=450, skip_verification=False)[0]
        self.assertEqual(job.status, 'ready', job.error)
        _save_job(job)
        self.assertEqual(plan_batch([self.source], profile='bitmap', study_paper='source', study_dpi=450, skip_verification=False)[0].output, job.output)
        self.assertNotEqual(plan_batch([self.source], profile='bitmap', skip_verification=False)[0].output, job.output)
        self.assertNotEqual(plan_batch([self.source], profile='bitmap', study_paper='source',
                                       study_dpi=450, study_flatten_text=True, skip_verification=False)[0].output, job.output)
        self.assertIn('450 DPI', confirmation_text([job]))
        self.assertIn('Compare equations and small marks with the original', confirmation_text([job]))

    def test_review_rejects_oversized_page_using_selected_paper_and_resolution(self):
        from batch_workflow import confirmation_text, plan_batch

        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            writer.add_blank_page(1296, 1728)
            writer.write(self.source)
        original = self.source.read_bytes()
        rejected = plan_batch([self.source], profile='bitmap', study_paper='source', study_dpi=600, skip_verification=False)[0]
        self.assertEqual(rejected.status, 'rejected')
        self.assertIsNone(rejected.output)
        self.assertIn('Page 2.', confirmation_text([rejected]))
        self.assertIn('Choose a smaller paper size or a lower DPI', rejected.error)
        with self.assertRaisesRegex(ValueError, 'Page 2.*smaller paper size'):
            preflight(self.source, paper='source', dpi=600, flatten_text=True)
        for paper, dpi in (('source', 300), ('letter', 600)):
            with self.subTest(paper=paper, dpi=dpi):
                job = plan_batch([self.source], profile='bitmap', study_paper=paper, study_dpi=dpi, skip_verification=False)[0]
                self.assertEqual(job.status, 'ready', job.error)
        with self.assertRaisesRegex(ValueError, 'Choose a smaller paper size or a lower DPI'):
            optimize_bitmap(self.source, self.output, paper='source', dpi=600, skip_verification=False)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_review_reads_sizes_without_loading_drawings_only_with_text_consent(self):
        from contextlib import closing
        import pypdfium2 as pdfium
        from pypdf.generic import FloatObject, RectangleObject
        with PdfWriter() as writer:
            for angle in (0, 90, 180, 270):
                page = writer.add_blank_page(150, 200)
                page.cropbox = RectangleObject([3.25, 9, 120.5, 183.75])
                page.rotate(angle)
                page[NameObject('/UserUnit')] = FloatObject('1.25')
            writer.write(self.source)
        with pdfium.PdfDocument(self.source) as document:
            for i in range(len(document)):
                with closing(document[i]) as page:
                    self.assertEqual(document.get_page_size(i), page.get_size())
        with patch.object(pdfium.PdfDocument, '__getitem__', side_effect=AssertionError('Loaded page')):
            self.assertEqual(preflight(self.source, paper='source', flatten_text=True)['pages'], 4)
            with patch('bitmap_study.MAX_DECODED_BYTES', 1):
                with self.assertRaisesRegex(ValueError, 'grayscale'):
                    preflight(self.source, flatten_text=True)
        with patch.object(pdfium.PdfDocument, 'get_page_size', side_effect=AssertionError('Skipped text check')):
            self.assertEqual(preflight(self.source, flatten_text=False)['pages'], 4)

    def test_known_xref_wrapper_requires_complete_graph_proof(self):
        data = bytearray(b'%PDF-1.5\n')
        bodies = [b'<< /Type /Catalog /Pages 2 0 R >>',
                  b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                  b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 96] /Resources << >> >>']
        offsets = []
        for index, body in enumerate(bodies, 1):
            offsets.append(len(data))
            data.extend(f'{index} 0 obj\n'.encode()+body+b'\nendobj\n')
        xref = len(data)
        rows = b'\0\0\0\0\0\xff\xff'+b''.join(b'\1'+offset.to_bytes(4, 'big')+b'\0\0' for offset in offsets)
        data.extend(f'4 0 obj\n<< /Type /XRef /Size 5 /Root 1 0 R /W [1 4 2] /Index [0 4] /Length {len(rows)} >>\nstream\n'.encode()+rows+b'\nendstream\n')
        data.extend(f'startxref\n{xref}\n%%EOF\n'.encode())
        self.source.write_bytes(data)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertTrue(report['source_preparation']['preservation']['complete'])
        self.output.unlink(); self.output.with_suffix('.json').unlink(); self.output.with_suffix('.md').unlink()
        with patch('bitmap_study.verify_xref_snapshot', side_effect=ValueError('graph changed')):
            with self.assertRaisesRegex(ValueError, 'graph changed'):
                optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        self.assertFalse(self.output.exists())
        from bitmap_study import prepare_source, verify_xref_snapshot
        from pdf_runtime import RunBudget, qpdf_identity
        from lossless_verify import strict_reader
        budget = RunBudget()
        snapshot, _ = prepare_source(self.source, self.root, qpdf_identity(), budget)
        data = snapshot.read_bytes().replace(b'[0 0 72 96]', b'[0 0 73 96]')
        self.assertNotEqual(data, snapshot.read_bytes())
        snapshot.write_bytes(data)
        with strict_reader(self.source) as reader:
            with self.assertRaisesRegex(ValueError, 'object bytes changed'):
                verify_xref_snapshot(self.source, snapshot, reader, 4, reader._startxref, budget)

    def test_small_marks_survive_letter_300dpi_and_deleted_dot_control_differs(self):
        from PIL import Image
        commands = b'q 1 J 0.8 w 100 100 m 100 100 l S Q\n150 100 m 160 100 l S\n200 100 m 212 100 l S\n250 104 m 253 107 l 256 104 l S\n300 100 m 305 100 l 305 105 l 300 105 l h S\n'
        def make(body):
            with PdfWriter() as writer:
                page = writer.add_blank_page(1404, 1872)
                content = DecodedStreamObject(); content.set_data(body)
                page[NameObject('/Contents')] = writer._add_object(content)
                writer.write(self.source)
        make(commands)
        optimize_bitmap(self.source, self.output, skip_verification=False)
        with PdfReader(self.output) as reader:
            obj = reader.pages[0]['/Resources']['/XObject']['/StudyImage']
            with Image.frombytes('L', (obj['/Width'], obj['/Height']), obj.get_data()) as image:
                for x in (100, 155, 206, 253, 302):
                    center = (round(x*2475/1404), round((1872-102)*3300/1872))
                    with image.crop((center[0]-10, center[1]-12, center[0]+10, center[1]+12)) as crop:
                        self.assertLess(crop.getextrema()[0], 250)
                reference = obj.get_data()
        make(commands.replace(b'100 100 m 100 100 l S', b''))
        damaged = self.root/'damaged.pdf'
        optimize_bitmap(self.source, damaged, skip_verification=False)
        with PdfReader(damaged) as reader:
            self.assertNotEqual(reference, reader.pages[0]['/Resources']['/XObject']['/StudyImage'].get_data())

    def test_unrecognized_syntax_warning_is_never_repaired(self):
        from subprocess import CompletedProcess
        self.fixture()
        with patch('bitmap_study._run', return_value=CompletedProcess([], 3, '', 'WARNING: other damage')):
            with self.assertRaisesRegex(ValueError, 'Unresolved source syntax'):
                optimize_bitmap(self.source, self.output, skip_verification=False)
        self.assertFalse(self.output.exists())

    def test_real_batch_child_receives_reviewed_settings(self):
        self.handwriting_fixture()
        from batch_workflow import BatchController, plan_batch
        job = plan_batch([self.source], profile='bitmap', study_paper='source', study_dpi=450, skip_verification=False)[0]
        controller = BatchController([job])
        controller.run()
        self.assertEqual(controller.jobs[0].status, 'optimized', controller.jobs[0].error)
        report = json.loads(job.output.with_suffix('.json').read_text())
        self.assertEqual(report['settings'], {'paper': 'source', 'dpi': 450, 'flatten_text': False})
        self.assertTrue(report['review_inventory_reused'])
        self.assertTrue(report['verification']['complete'])
        self.assertEqual(report['inventory']['page_ink_counts'], [1, 1])

        optimize_bitmap(self.source, self.output, paper='source', dpi=450, skip_verification=False)
        with PdfReader(job.output) as reviewed, PdfReader(self.output) as fresh:
            self.assertEqual(len(reviewed.pages), len(fresh.pages))
            for left, right in zip(reviewed.pages, fresh.pages):
                self.assertEqual(left.mediabox, right.mediabox)
                self.assertEqual(left.get_contents().get_data(), right.get_contents().get_data())
                self.assertEqual(left['/Resources']['/XObject']['/StudyImage'].get_data(),
                                 right['/Resources']['/XObject']['/StudyImage'].get_data())

    def test_stale_or_unusable_review_inventory_runs_full_intake(self):
        from copy import deepcopy
        from bitmap_study import inventory
        from batch_workflow import plan_batch

        self.fixture()
        job, = plan_batch([self.source], profile='bitmap', study_paper='source', skip_verification=False)
        evidence = job._bitmap_review
        stale_code = deepcopy(evidence)
        stale_code['context']['code_sha256'] = '0'*64
        stale_tool = deepcopy(evidence)
        stale_tool['context']['tools']['pypdf'] = '0'
        malformed = deepcopy(evidence)
        malformed['inventory']['page_ink_counts'] = []
        cases = (
            ('paper', evidence, {'paper': 'a5'}),
            ('dpi', evidence, {'dpi': 450}),
            ('text', evidence, {'flatten_text': True}),
            ('unverified', evidence, {'skip_verification': True}),
            ('stale-code', stale_code, {}),
            ('stale-tool', stale_tool, {}),
            ('malformed', malformed, {}),
        )
        for label, review, overrides in cases:
            with self.subTest(label=label), patch('bitmap_study.inventory', wraps=inventory) as inspected:
                output = self.root/f'{label}.pdf'
                options = {'paper': 'source', 'skip_verification': False, **overrides}
                optimize_bitmap(self.source, output, job.source_sha256, _review_evidence=review, **options)
                inspected.assert_called_once()
                report = json.loads(output.with_suffix('.json').read_text())
                self.assertNotIn('review_inventory_reused', report)
                self.assertEqual(report['verification']['complete'], label != 'unverified')

    def test_review_inventory_cannot_cover_changed_source(self):
        from batch_workflow import BatchController, filehash, plan_batch

        self.fixture()
        job, = plan_batch([self.source], profile='bitmap', study_paper='source', skip_verification=False)
        self.assertIsNotNone(job._bitmap_review)
        self.fixture(annotation=True)

        result, = BatchController([job]).run()
        self.assertEqual(result.status, 'rejected')
        self.assertIn('source changed', result.error)
        with self.assertRaisesRegex(ValueError, 'reviewed source hash'):
            optimize_bitmap(self.source, self.output, job.source_sha256, paper='source',
                            _review_evidence=job._bitmap_review, skip_verification=False)
        with self.assertRaisesRegex(ValueError, 'interactive annotations'):
            optimize_bitmap(self.source, self.output, filehash(self.source), paper='source',
                            _review_evidence=job._bitmap_review, skip_verification=False)
        self.assertFalse(self.output.exists())
        self.assertFalse(job.output.exists())

    def test_source_race_and_hidden_layers_never_publish(self):
        from bitmap_study import filehash
        self.fixture()
        reads = 0
        def changed(path):
            nonlocal reads
            if Path(path) == self.source:
                reads += 1
                if reads > 1: return '0'*64
            return filehash(path)
        with patch('bitmap_study.filehash', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'Original changed'):
                optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        self.assertFalse(self.output.exists())
        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            writer._root_object[NameObject('/OCProperties')] = DictionaryObject({
                NameObject('/D'): DictionaryObject({NameObject('/BaseState'): NameObject('/OFF')})})
            writer.write(self.source)
        with self.assertRaisesRegex(ValueError, 'Hidden'):
            preflight(self.source)

    def test_color_is_retained(self):
        self.fixture()
        # The replacement has equal byte length, retaining the generated source index.
        self.source.write_bytes(self.source.read_bytes().replace(b'0 0 0 RG', b'0 0 1 RG'))
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        report = json.loads(self.output.with_suffix('.json').read_text())
        self.assertEqual(report['pages'][0]['color'], 'RGB')
        from PIL import Image
        with PdfReader(self.output) as reader:
            obj = reader.pages[0]['/Resources']['/XObject']['/StudyImage']
            with Image.frombytes('RGB', (obj['/Width'], obj['/Height']), obj.get_data()) as image:
                self.assertTrue(any(b > r+20 for r, g, b in image.get_flattened_data()))

    def test_indirect_visible_layer_list_is_supported(self):
        from pypdf.generic import ArrayObject, TextStringObject
        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            group = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/OCG'),
                NameObject('/Name'): TextStringObject('Visible'), NameObject('/Usage'): DictionaryObject({
                    NameObject('/CreatorInfo'): DictionaryObject({NameObject('/Creator'): TextStringObject('Generated')})})}))
            writer._root_object[NameObject('/OCProperties')] = DictionaryObject({
                NameObject('/D'): DictionaryObject(), NameObject('/OCGs'): writer._add_object(ArrayObject([group]))})
            writer.write(self.source)
        self.assertEqual(preflight(self.source)['flattened_layers'], 1)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)

    def test_inherited_crop_and_rotation_do_not_clip_output(self):
        from pypdf.generic import ArrayObject, NumberObject
        with PdfWriter() as writer:
            writer.add_blank_page(72, 96)
            parent = writer._pages.get_object()
            parent[NameObject('/CropBox')] = ArrayObject([NumberObject(n) for n in (0, 0, 36, 96)])
            parent[NameObject('/Rotate')] = NumberObject(90)
            writer.write(self.source)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        with PdfReader(self.output) as reader:
            self.assertEqual(list(reader.pages[0].mediabox), [0, 0, 96, 36])
            self.assertEqual(reader.pages[0].cropbox, reader.pages[0].mediabox)
            self.assertEqual(reader.pages[0].rotation, 0)

    def test_original_resource_cycles_are_removed(self):
        from navigation import _current_objects
        with PdfWriter() as writer:
            page = writer.add_blank_page(72, 96)
            form = DecodedStreamObject(); form.set_data(b'')
            form[NameObject('/Subtype')] = NameObject('/Form')
            ref = writer._add_object(form)
            resources = DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/Cycle'): ref})})
            form[NameObject('/Resources')] = resources
            page[NameObject('/Resources')] = resources
            writer.write(self.source)
        optimize_bitmap(self.source, self.output, paper='source', skip_verification=False)
        with PdfReader(self.output) as reader:
            self.assertFalse(any(isinstance(obj, dict) and obj.get('/Subtype') == '/Form' for obj in _current_objects(reader)))


if __name__ == '__main__':
    unittest.main()
