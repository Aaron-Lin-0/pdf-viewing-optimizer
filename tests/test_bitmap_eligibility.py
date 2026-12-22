import unittest
from io import BytesIO
from pathlib import Path
import tempfile
import json
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, ArrayObject, DecodedStreamObject
from bitmap_eligibility import check_feature_inventory
from bitmap_study import UnsupportedStudyFeature, optimize_bitmap, preflight, inventory
from navigation import validate_input


def make_pdf(kind, reachable=False):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    obj = DictionaryObject({NameObject('/Type'): NameObject(kind)})
    ref = writer._add_object(obj)
    if reachable:
        writer._root_object[NameObject('/Private')] = ArrayObject([ref])
    data = BytesIO()
    writer.write(data)
    data.seek(0)
    return PdfReader(data, strict=True)


class BitmapEligibilityTests(unittest.TestCase):
    def test_orphan_features(self):
        for kind, flatten in [('/Font', False), ('/OCMD', True)]:
            with self.subTest(kind=kind):
                check_feature_inventory(make_pdf(kind), flatten)
                with self.assertRaises(ValueError):
                    check_feature_inventory(make_pdf(kind, True), flatten)

    def test_reachable_font_requires_consent(self):
        reader = make_pdf('/Font', True)
        check_feature_inventory(reader, True)
        with self.assertRaisesRegex(ValueError, 'Font-bearing'):
            check_feature_inventory(reader, False)

    def test_signature_scan_remains_independent(self):
        reader = make_pdf('/Sig')
        check_feature_inventory(reader, True)
        with self.assertRaisesRegex(ValueError, 'signature'):
            validate_input(reader)

    def test_budget_fails_closed(self):
        with patch('bitmap_eligibility.MAX_WALK_NODES', 1):
            with self.assertRaises(UnsupportedStudyFeature):
                check_feature_inventory(make_pdf('/OCMD'), True)

    def test_unused_declaration_empty_fields_and_open_page_survive(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder, PdfWriter() as writer:
            root = Path(folder)
            page = writer.add_blank_page(75, 100)
            other = writer.add_blank_page(100, 120)
            font = writer._add_object(DictionaryObject({
                NameObject('/Type'):NameObject('/Font'), NameObject('/Subtype'):NameObject('/Type1'),
                NameObject('/BaseFont'):NameObject('/Helvetica')}))
            page[NameObject('/Resources')] = DictionaryObject({
                NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
            writer._add_object(DictionaryObject({NameObject('/Type'):NameObject('/OCMD')}))
            writer._root_object[NameObject('/AcroForm')] = DictionaryObject({NameObject('/Fields'):ArrayObject()})
            writer._root_object[NameObject('/OpenAction')] = ArrayObject([other.indirect_reference,NameObject('/Fit')])
            stream = DecodedStreamObject()
            stream.set_data(b'0 0 m 60 90 l S')
            page[NameObject('/Contents')] = writer._add_object(stream)
            source = root/'source.pdf'
            writer.write(source)
            self.assertEqual(preflight(source)['pages'], 2)
            optimize_bitmap(source,root/'copy.pdf',paper='source', skip_verification=False)
            with PdfReader(root/'copy.pdf') as saved:
                catalog = saved.trailer['/Root']
                self.assertEqual(catalog['/AcroForm']['/Fields'], [])
                self.assertEqual(catalog['/OpenAction'], [saved.pages[1].indirect_reference, '/Fit'])
            stream.set_data(b'BT /F1 10 Tf 3 Tr 5 5 Td (hidden) Tj ET')
            writer.write(root/'ocr.pdf')
            with self.assertRaisesRegex(ValueError, 'Flatten text'):
                preflight(root/'ocr.pdf')
            self.assertEqual(preflight(root/'ocr.pdf',flatten_text=True)['pages'], 2)
            writer._root_object[NameObject('/OpenAction')] = DictionaryObject({
                NameObject('/S'): NameObject('/JavaScript')})
            writer.write(root/'action.pdf')
            with self.assertRaisesRegex(ValueError, 'whole-page'):
                preflight(root/'action.pdf',flatten_text=True)

    def test_reviewed_flat_snapshot_reuses_only_bound_inventory(self):
        from test_overnight import BooxPreprocessingTests
        from batch_workflow import BatchController, plan_batch
        from copy import deepcopy
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            with PdfWriter() as writer:
                writer.add_blank_page(75, 100)
                writer.add_metadata({'/Title':'Reviewed'})
                writer.write(root/'seed.pdf')
            source = BooxPreprocessingTests().incremental(root,seed=root/'seed.pdf')
            job, = plan_batch([source], profile='bitmap', study_paper='a5', skip_verification=False)
            self.assertIn('snapshot_sha256',job._bitmap_review)
            result, = BatchController([job]).run()
            self.assertEqual(result.status,'optimized',result.error)
            report = json.loads(result.output.with_suffix('.json').read_text())
            self.assertTrue(report['review_inventory_reused'])
            self.assertTrue(report['source_preparation']['preservation']['complete'])
            self.assertTrue(report['verification']['complete'])
            for change in ('snapshot', 'count', 'setting'):
                evidence = deepcopy(job._bitmap_review)
                if change == 'snapshot':
                    evidence['snapshot_sha256'] = '0'*64
                elif change == 'count':
                    evidence['inventory']['page_ink_counts'][0] += 1
                else:
                    evidence['context']['settings']['paper'] = 'letter'
                with self.subTest(change=change), patch('bitmap_study.inventory', wraps=inventory) as inspected:
                    optimize_bitmap(source,root/(change+'.pdf'),job.source_sha256,paper='a5',_review_evidence=evidence, skip_verification=False)
                    inspected.assert_called_once()

if __name__ == '__main__':
    unittest.main()
