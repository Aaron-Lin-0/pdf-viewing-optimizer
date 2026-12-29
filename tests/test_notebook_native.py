"""Synthetic native, image and layered engineering pages. No inference."""

from importlib.util import find_spec
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

if not all(
    find_spec(name) for name in ("pdfplumber", "pymupdf", "httpx", "requests", "cv2", "jinja2", "yaml")
):
    raise unittest.SkipTest("Optional notebook dependencies unavailable")

import pymupdf
import pypdfium2 as pdfium
from notebook_export import localvault_notebook as nb, localvault_figures as figures


def fixture(path):
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=600)
        # Paint the end first. Stream order differs from visual order.
        page.insert_text((60, 410), "Closing statement after equation.")
        page.insert_text((60, 60), "Visible introduction before equation.")
        page.insert_text((120, 180), "A =")
        page.insert_text((160, 170), "x")
        page.draw_line((155, 174), (174, 174), width=0.7)
        page.insert_text((160, 186), "y")
        page = pdf.new_page(width=500, height=600)
        x = 60
        for word, y, size in [("Use H", 90, 12), ("2", 93, 8), ("O at x", 90, 12), ("3", 85, 8)]:
            page.insert_text((x, y), word, fontsize=size)
            x += pymupdf.get_text_length(word, fontsize=size)
        page.insert_text((60, 160), "Additional words for native extraction.")
        page = pdf.new_page(width=500, height=600)
        for j in range(6):
            page.insert_text((32, 80 + 20 * j), f"Left paragraph number {j}")
            page.insert_text((284, 80 + 20 * j), f"Right paragraph number {j}")
        with pymupdf.open() as expression:
            equation = expression.new_page(width=180, height=80)
            equation.insert_text((18, 48), "P = F / A", fontsize=27)
            png = equation.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("png")
        for separate in (True, False):
            page = pdf.new_page(width=500, height=600)
            page.insert_text((32, 110), "Pressure follows the applied load.")
            page.insert_text((32, 127), "Inspect the original expression.")
            page.insert_image((260, 70, 440, 150), stream=png)
            page.insert_text((280, 115 if separate else 250), "WRONG P = F + A", render_mode=3)
        pdf.save(path)


class NativeLayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "native.pdf"
        fixture(self.source)

    def extract(self, numbers):
        with pdfium.PdfDocument(self.source) as doc:
            return nb.extract_digital_pages(self.source, doc, numbers)

    def test_visual_order_and_scripts(self):
        pages = self.extract([1, 2, 3])
        raw = pages[1]["raw_markdown"]
        self.assertLess(raw.index("introduction"), raw.index("lv-figure"))
        self.assertLess(raw.index("lv-figure"), raw.index("Closing"))
        self.assertIn("H<sub>2</sub>O", pages[2]["raw_markdown"])
        self.assertIn("x<sup>3</sup>", pages[2]["raw_markdown"])
        self.assertIn("parallel columns", pages[3]["native_bands"][0]["reasons"])

    def test_mixed_regions_discard_wrong_overlay_and_reject_unresolved(self):
        pages = self.extract([4, 5])
        self.assertTrue(pages[4]["digital"])
        self.assertTrue(pages[4]["native_bands"][0]["raster"])
        self.assertIn("Pressure follows", pages[4]["raw_markdown"])
        self.assertNotIn("WRONG", str(pages))
        self.assertTrue(pages[5]["incomplete"])

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "TeX tools required")
    def test_actual_vector_and_bitmap_outputs(self):
        import json

        dest = self.root / "result"
        with patch(
            "notebook_export.localvault_ocria_benchmark.preflight_ocria", side_effect=AssertionError
        ):
            nb.build(self.source, dest, engine="digital")
        review = json.loads((dest / "review.json").read_text("utf8"))
        self.assertEqual(review["original_pages"], [5])
        self.assertFalse(review["warnings"])
        clip = review["figures"]["1"][0]
        self.assertEqual(clip["asset_type"], "pdf_clip")
        with pymupdf.open(dest / clip["asset_rel"]) as doc:
            self.assertTrue(doc[0].get_drawings())
        self.assertEqual(review["figures"]["4"][0]["asset_type"], "png_crop")
        from PIL import Image
        with Image.open(dest/review["figures"]["4"][0]["asset_rel"]) as crop:
            self.assertAlmostEqual(crop.width*72/crop.info["dpi"][0], 180, delta=1)
        self.assertNotIn("WRONG", (dest / "native-4.txt").read_text("utf8"))
        with pymupdf.open(dest / "notebook.pdf") as doc:
            text = " ".join(page.get_text() for page in doc)
            self.assertIn("Pressure follows", text)
            self.assertNotIn("WRONG", text)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_failed_clip_shows_page(self):
        pages = self.extract([1])
        with (
            pdfium.PdfDocument(self.source) as doc,
            patch.object(figures, "export_pdf_clip", return_value=False),
        ):
            tex = nb.build_sources(self.root, "Notes", pages, {}, doc)
        self.assertIn("source-p1.png", tex)
        self.assertEqual(pages[1]["inspection"]["presentation"], "original")
