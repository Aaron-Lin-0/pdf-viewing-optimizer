"""Pixel and publication checks for the Bitmap rendering paths."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zlib

import pypdfium2 as pdfium
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, NameObject,
                           NumberObject)

from bitmap_study import optimize_bitmap
from rust_optimizer import RustBitmapDeflater


class RenderSchedulingTests(unittest.TestCase):
    def test_workers_are_bounded_by_cpu_memory_and_pages(self):
        from bitmap_render import render_workers
        for pages, cpu, gib, expected in ((100, 8, None, 1), (100, 8, 4, 1), (32, 2, 32, 1),
                                          (7, 16, 16, 1), (9, 16, 16, 2), (48, 16, 16, 6),
                                          (32, 16, 8, 4)):
            resources = {'logical_cpu_count': cpu, 'available_ram_bytes': gib and gib * 1024**3}
            with self.subTest(pages=pages, cpu=cpu, gib=gib), patch('batch_workflow.system_resources', return_value=resources):
                self.assertEqual(render_workers(pages), expected)
        with patch('batch_workflow.system_resources', return_value={'logical_cpu_count': 16,
                                                                   'available_ram_bytes': 8 * 1024**3}):
            self.assertEqual(render_workers(48, small_canvas=True), 6)
            self.assertEqual(render_workers(48), 4)


class RustBitmapPixelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        library = os.environ.get('PDF_RUST_NAV_LIBRARY')
        if not library:
            raise unittest.SkipTest('PDF_RUST_NAV_LIBRARY with flpdf-pack is not configured')
        cls.backend = RustBitmapDeflater(Path(library))

    def test_padded_pdfium_pixels_match_pillow(self):
        raw = pdfium.raw
        for bitmap_format, channels in ((raw.FPDFBitmap_Gray, 1), (raw.FPDFBitmap_BGR, 3),
                                        (raw.FPDFBitmap_BGRx, 4), (raw.FPDFBitmap_BGRA, 4)):
            colors = (False, True) if channels > 1 else (False,)
            for color in colors:
                with (self.subTest(bitmap_format=bitmap_format, color=color),
                      closing(pdfium.PdfBitmap.new_native(3, 2, bitmap_format, stride=16)) as bitmap):
                    for y in range(bitmap.height):
                        row = bytearray([0xFE] * bitmap.stride)
                        for x in range(bitmap.width):
                            value = 17 + 23 * (y * bitmap.width + x)
                            pixel = bytes([value] * min(channels, 3))
                            if color and (x, y) == (2, 1):
                                pixel = bytes([value, value + 1, value - 1])
                            if channels == 4:
                                pixel += bytes([255 - value])
                            offset = x * channels
                            row[offset:offset + channels] = pixel
                        start = y * bitmap.stride
                        bitmap.buffer[start:start + bitmap.stride] = row

                    with bitmap.to_pil() as image, image.convert('RGB') as rgb:
                        if color:
                            expected = rgb.tobytes()
                        else:
                            with rgb.convert('L') as gray:
                                expected = gray.tobytes()
                    encoded, digest, mode = self.backend.encode_pixels(bitmap)
                    self.assertEqual(mode, 'RGB' if color else 'L')
                    self.assertEqual(zlib.decompress(encoded), expected)
                    self.assertEqual(digest, hashlib.sha256(expected).hexdigest())

    def test_unsupported_format_and_reversed_order_decline(self):
        with closing(pdfium.PdfBitmap.new_native(4, 2, pdfium.raw.FPDFBitmap_BGR)) as bitmap:
            with patch.object(bitmap, 'format', pdfium.raw.FPDFBitmap_BGRA_Premul):
                self.assertIsNone(self.backend.encode_pixels(bitmap))
        with closing(pdfium.PdfBitmap.new_native(4, 2, pdfium.raw.FPDFBitmap_BGR,
                                                rev_byteorder=True)) as bitmap:
            self.assertIsNone(self.backend.encode_pixels(bitmap))


class ParallelBitmapTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root/'source.pdf'

    def fixture(self):
        def numbers(*values):
            return ArrayObject([NumberObject(value) for value in values])

        contents = (b'1 0 0 rg 2 4 13 17 re f', b'0.25 g 8 5 17 19 re f',
                    b'0 g 3 7 14 18 re f', b'', b'')
        with PdfWriter() as writer:
            font = writer._add_object(DictionaryObject({
                NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica')}))
            for index in range(9):
                page = writer.add_blank_page(36 + index, 42 + 2 * index)
                kind = index % len(contents)
                commands = contents[kind]
                if kind == 2:
                    page.rotate(90)
                    page[NameObject('/Resources')] = DictionaryObject({
                        NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
                    commands += b' BT /F1 8 Tf 6 28 Td (Ink) Tj ET'
                if kind == 4:
                    annotation = DictionaryObject({
                        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Ink'),
                        NameObject('/F'): NumberObject(4), NameObject('/Rect'): numbers(5, 7, 32, 38),
                        NameObject('/InkList'): ArrayObject([numbers(8, 10, 20, 32, 28, 18)]),
                        NameObject('/C'): numbers(0, 0, 1)})
                    page[NameObject('/Annots')] = ArrayObject([writer._add_object(annotation)])
                if commands:
                    stream = DecodedStreamObject()
                    stream.set_data(commands)
                    page[NameObject('/Contents')] = writer._add_object(stream)
            writer.add_metadata({'/Title': 'Generated Bitmap rendering control'})
            writer.set_page_label(0, 8, style='/D', prefix='Control ', start=1)
            writer.write(self.source)

    def test_parallel_native_matches_verified_serial_copy(self):
        library = os.environ.get('PDF_RUST_NAV_LIBRARY')
        if not library:
            self.skipTest('PDF_RUST_NAV_LIBRARY with flpdf-pack is not configured')
        self.fixture()
        original = self.source.read_bytes()
        reference = self.root/'serial.pdf'
        output = self.root/'parallel.pdf'
        for destination, workers, deflater in ((reference, 1, ''), (output, 2, library)):
            with (patch.dict(os.environ, {'PDF_RUST_BITMAP_DEFLATE': deflater, 'PDF_RUST_PACKER': ''}),
                  patch('bitmap_render.render_workers', return_value=workers)):
                optimize_bitmap(self.source, destination, paper='source', flatten_text=True, skip_verification=False)

        serial, parallel = (json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
                            for path in (reference, output))
        self.assertTrue(serial['verification']['complete'])
        self.assertTrue(parallel['verification']['complete'])
        self.assertEqual(serial['rasterization']['workers'], 1)
        self.assertEqual(parallel['rasterization']['workers'], 2)
        self.assertEqual(parallel['rasterization']['rust_pixels_pages'], 9)
        self.assertEqual(parallel['pages'], serial['pages'])
        self.assertEqual([record['page'] for record in parallel['pages']], list(range(1, 10)))
        self.assertEqual([record['color'] for record in parallel['pages']],
                         ['RGB', 'L', 'L', 'L', 'RGB', 'RGB', 'L', 'L', 'L'])
        for report in (serial, parallel):
            self.assertEqual(report['pages_with_searchable_text_flattened'], 2)
            self.assertEqual(report['ink_annotations_flattened'], 1)
        with PdfReader(reference) as expected, PdfReader(output) as saved:
            self.assertEqual(saved.metadata.title, 'Generated Bitmap rendering control')
            self.assertEqual(saved.page_labels, [f'Control {number}' for number in range(1, 10)])
            for baseline, actual in zip(expected.pages, saved.pages, strict=True):
                for box in ('mediabox', 'cropbox'):
                    self.assertEqual(getattr(actual, box), getattr(baseline, box))
                self.assertEqual(actual.rotation, 0)
                self.assertNotIn('/Annots', actual)
                self.assertEqual(actual.extract_text(), '')
                actual_image = actual['/Resources']['/XObject']['/StudyImage']
                baseline_image = baseline['/Resources']['/XObject']['/StudyImage']
                self.assertEqual(actual_image.get_data(), baseline_image.get_data())
        self.assertEqual(self.source.read_bytes(), original)

    def test_parallel_cumulative_decoded_budget_refuses_publication(self):
        self.fixture()
        output = self.root/'over-budget.pdf'
        original = self.source.read_bytes()
        # The grayscale minimum fits, but the combined gray and RGB payloads do not.
        with (patch.dict(os.environ, {'PDF_RUST_BITMAP_DEFLATE': ''}),
              patch('bitmap_render.render_workers', return_value=2),
              patch('bitmap_study.MAX_DECODED_BYTES', 350_000),
              self.assertRaisesRegex(ValueError, 'total decoded image limit')):
            optimize_bitmap(self.source, output, paper='source', flatten_text=True, skip_verification=False)
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), original)

    def test_grouped_pages_keep_text_consent_and_worker_cleanup(self):
        from bitmap_render import rasterize_pages
        from pdf_runtime import RunBudget
        self.fixture()
        budget = RunBudget()
        options = {'paper': 'a6', 'dpi': 300, 'flatten_text': False}
        stats = {}
        with (PdfReader(self.source) as reader, patch('bitmap_render.render_workers', return_value=2),
              self.assertRaisesRegex(ValueError, 'Searchable text requires Flatten text')):
            list(rasterize_pages(self.source, [1]*len(reader.pages), [0]*9, options, None, budget, budget.check, stats))
        self.assertEqual(stats['pages_per_open'], 3)
        self.source.rename(self.root/'unlocked.pdf')


if __name__ == '__main__':
    unittest.main()
