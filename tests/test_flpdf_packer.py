import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, TextStringObject

from bitmap_study import optimize_bitmap
from lossless_verify import verify_lossless
from pdf_runtime import check_qpdf, filehash, qpdf_identity
from quick_lossless import optimize_quick
from rust_optimizer import FlpdfPacker


@unittest.skipUnless(os.environ.get('PDF_RUST_PACKER_EXE'), 'flpdf packer not built')
class FlpdfPackerTests(unittest.TestCase):
    def setUp(self):
        self.packer = Path(os.environ['PDF_RUST_PACKER_EXE']).resolve(strict=True)
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.source = self.folder/'source.pdf'

    def fixture(self, *, signature=False, colored=False):
        with PdfWriter() as writer:
            color = b'0.2 0.7 0.9 RG' if colored else b'0 0 0 RG'
            for body in (b'', color + b' 1 w 5 5 m 65 90 l S\n'):
                page = writer.add_blank_page(72, 96)
                stream = DecodedStreamObject()
                stream.set_data(body)
                page[NameObject('/Contents')] = writer._add_object(stream)
            writer.root_object[NameObject('/PackingFixture')] = ArrayObject([
                writer._add_object(TextStringObject(f'Generated metadata entry {n}')) for n in range(36)])
            writer._add_object(TextStringObject('obsolete writer data ' * 1500))
            if signature:
                writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Sig')}))
            with self.source.open('xb') as stream:
                writer.write(stream)

    def test_stream_packing_preserves_empty_streams_and_refuses_existing_outputs(self):
        self.fixture()
        output = self.folder/'packed.pdf'
        command = [str(self.packer), str(self.source), str(output)]
        subprocess.run(command, check=True, capture_output=True, timeout=20)
        self.assertTrue(verify_lossless(self.source, output)['complete'])
        with PdfReader(output) as reader:
            empty = reader.pages[0].raw_get('/Contents').get_object()
            self.assertEqual(empty.get_data(), b'')
            self.assertNotIn('/Filter', empty)
        output_hash = filehash(output)
        result = subprocess.run(command, capture_output=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(filehash(output), output_hash)

    def test_packer_refuses_even_unreferenced_signature_objects(self):
        self.fixture(signature=True)
        output = self.folder/'packed.pdf'
        result = subprocess.run([str(self.packer), str(self.source), str(output)], capture_output=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_direct_and_bitmap_publish_with_rust_packing(self):
        self.fixture(colored=True)
        source_hash = filehash(self.source)
        deflater = self.packer.with_name('pdf_navigation_pilot.dll')
        with patch.dict(os.environ, {'PDF_RUST_PACKER':str(self.packer), 'PDF_RUST_BITMAP_DEFLATE':str(deflater)}):
            for mode, call in (('direct',optimize_quick), ('bitmap',optimize_bitmap)):
                with self.subTest(mode=mode):
                    output = self.folder/f'{mode}.pdf'
                    call(self.source, output, expected_source_sha256=source_hash)
                    report = json.loads(output.with_suffix('.json').read_text(encoding='utf-8'))
                    self.assertEqual(report['status'], 'optimized', report.get('reason'))
                    self.assertEqual(report['packing']['engine'], 'flpdf', report['packing'])
                    self.assertEqual(report['acceptance_context']['rust_packer']['executable_sha256'], filehash(self.packer))
                    self.assertEqual(filehash(output), report['packing']['verified_sha256'])
                    self.assertTrue(report['verification']['complete'])
                    if mode == 'bitmap':
                        self.assertEqual(report['bitmap_compression'], {'rust_pages':2, 'python_pages':0})
                        self.assertEqual([page['color'] for page in report['pages']], ['L', 'RGB'])
                        self.assertEqual(report['acceptance_context']['rust_bitmap_deflater']['library_sha256'],
                                         filehash(deflater))
        self.assertEqual(filehash(self.source), source_hash)

    def test_bitmap_falls_back_after_independent_native_candidate_rejection(self):
        self.fixture()
        output = self.folder/'fallback.pdf'

        def refuse_native(path, *args, **kwargs):
            if path.name == 'rust-packed.pdf':
                raise ValueError('Injected syntax refusal')
            return check_qpdf(path, *args, **kwargs)

        with (patch.dict(os.environ, {'PDF_RUST_PACKER':str(self.packer)}),
              patch('bitmap_study.check_qpdf', side_effect=refuse_native)):
            optimize_bitmap(self.source, output, paper='source')
        report = json.loads(output.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(report['packing']['engine'], 'qpdf')
        self.assertIn('Injected syntax refusal', report['packing']['fallback_reason'])
        self.assertTrue(report['verification']['complete'])
        self.assertEqual(filehash(output), report['output_sha256'])
        check_qpdf(output, qpdf_identity())

    def test_bitmap_refuses_changed_bytes_after_native_verification(self):
        self.fixture()
        output = self.folder/'changed.pdf'
        original_try_pack = FlpdfPacker.try_pack

        def change_verified_bytes(packer, source, destination, *args, **kwargs):
            proof = original_try_pack(packer, source, destination, *args, **kwargs)
            self.assertTrue(proof)
            with destination.open('ab') as stream:
                stream.write(b'\n')
            return proof

        with (patch.dict(os.environ, {'PDF_RUST_PACKER':str(self.packer)}),
              patch.object(FlpdfPacker, 'try_pack', change_verified_bytes),
              self.assertRaisesRegex(ValueError, 'changed after verification')):
            optimize_bitmap(self.source, output, paper='source')
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix('.json').exists())
