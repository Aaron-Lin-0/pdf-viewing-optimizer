"""Generated notes only. No inference, model downloads or handwriting library."""
import json
from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

if not all(find_spec(m) for m in ("pdfplumber", "httpx", "yaml", "numpy", "jinja2", "requests")):
    raise unittest.SkipTest("Optional notebook dependencies unavailable")

import pymupdf
import pypdfium2 as pdfium
from PIL import Image, ImageDraw
from notebook_export import accuracy, config, review_gui
from notebook_export import localvault_notebook as nb
from notebook_export import localvault_ocria_benchmark as ocr
from notebook_export.localvault_utils import compute_content_hash


class AccuracyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "test.pdf"
        with Image.new("RGB", (240, 400), "white") as image:
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, 239, 80), fill="red")
            draw.rectangle((0, 320, 239, 399), fill="blue")
            image.save(self.source)
        self.sha = compute_content_hash(self.source)

    def test_repetition_math_and_unconfirmed_table(self):
        run = "\n\n".join(["$$a_1 + b_1 = c_1$$", "$$a_2 + b_2 = c_2$$", "$$a_3 + b_3 = c_3$$"])
        self.assertIsNone(accuracy.repeated_span(run))
        self.assertEqual(accuracy.repeated_span(run+"\n\nAside\n\n"+run), [1, 5])
        self.assertTrue(accuracy.numeric_table("<table><tr><td>1</td><td>-3.2</td></tr></table>"))
        self.assertTrue(accuracy.numeric_table("| x | y |\n|---|---|\n|a|2|\n|b|3|"))
        self.assertFalse(accuracy.numeric_table("$$|a|=2$$"))
        self.assertFalse(accuracy.math_checks("$$2+3=5$$"))
        self.assertEqual(len(accuracy.math_checks(r"$$2+3=6$$ $$x=\frac{}{b}$$ $$z=$$")), 3)
        comparison = accuracy.compare_readings("$$V_1=2$$", [{"markdown": "$$V_{1}=2$$ $$V_2=3$$"}]*2)
        self.assertEqual(comparison, {"shared_distinct": 1, "full_only": [], "region_only": ["V_2=3"]})

    def test_crop_overlap_excludes_full_page_fallback(self):
        box = [50, 200, 400, 900]
        assets = [dict(bbox=box, asset_type="png_crop")]
        candidates = [dict(bbox=box), dict(bbox=[500, 200, 700, 900])]
        self.assertEqual([r["covered_by_crop"] for r in accuracy.coverage(candidates, assets)], [True, False])
        assets[0]["asset_type"] = "full_page_fallback"
        self.assertFalse(accuracy.coverage(candidates, assets)[0]["covered_by_crop"])

    def test_embedded_image_placement_on_rotated_page(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=200, height=400)
            page.insert_image((10, 40, 90, 200), stream=self._png())
            page.set_rotation(90)
            with patch("notebook_export.localvault_figures._detect_graphic_candidates_raster", return_value=[]):
                regions = accuracy.image_candidates(pdf, 1, self.root / "sample.png")
            self.assertEqual(regions[0]["bbox"], [500, 50, 900, 450])

    def _png(self):
        path = self.root / "sample.png"
        with Image.new("RGB", (20, 40), "red") as img:
            img.save(path)
        return path.read_bytes()

    def test_regional_readings_see_distinct_ends_and_resume(self):
        prompt = self.root / "prompt.txt"
        prompt.write_text("Test")
        spec = ocr.notebook_profile(ocr.ocria_spec(), 1)
        seen = []

        def fake(session, url, image, prompt, folder):
            seen.append(image.getpixel((image.width//2, 10 if not seen else image.height-10)))
            (folder / "raw.md").write_text("$$x=2$$")

        pages = {1: {"raw_markdown": "$$x=1$$", "warnings": []}}
        with pdfium.PdfDocument(self.source) as doc, patch.object(config, "OCRIA_PROMPT", prompt), \
                patch.object(ocr, "wait_for_idle"), patch.object(ocr, "server", return_value=nullcontext("local")) as start, \
                patch.object(ocr, "transcribe", side_effect=fake) as infer:
            ocr.regional_readings(doc, pages, self.root, spec)
            ocr.regional_readings(doc, pages, self.root, spec)
            self.assertEqual(start.call_count, 1)
            self.assertEqual(infer.call_count, 2)
            self.assertGreater(seen[0][0], 200)
            self.assertLess(seen[0][2], 50)
            self.assertGreater(seen[1][2], 200)
            self.assertLess(seen[1][0], 50)
            self.assertEqual(pages[1]["raw_markdown"], "$$x=1$$")
            self.assertEqual(len(pages[1]["region_readings"]), 2)
            pages[1]["raw_markdown"] = "$$x=3$$"
            ocr.regional_readings(doc, pages, self.root, spec)
            self.assertEqual(infer.call_count, 4)

    def test_decision_scope_and_exclusive_save(self):
        path = self.root/"decisions.json"
        edit = review_gui.decision("draft", "edit", "corrected")
        review_gui.save_decisions(path, self.sha, {"1": edit})
        with self.assertRaises(FileExistsError):
            review_gui.save_decisions(path, self.sha, {})
        pages = {1: {"raw_markdown": "draft"}}
        self.assertEqual(accuracy.load_decisions(path, self.sha, pages)[1], edit)
        for digest, source in [(None, pages), ("b"*64, pages), (self.sha, {}),
                               (self.sha, {1: {"raw_markdown": "changed"}})]:
            with self.assertRaises(ValueError):
                accuracy.load_decisions(path, digest, source)

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "TeX and Pandoc required")
    def test_cache_hold_then_human_edit_and_reopen(self):
        raw = "# Measured\n\n<table><tr><td>11</td><td>22</td></tr></table>"
        report = dict(source=str(self.source), source_sha256=self.sha, engine="ocria",
                      pages={"1": {"page": 1, "raw_markdown": raw}}, outline={"1": {"chapter": "Example"}})
        cache = self.root/"draft"
        cache.mkdir()
        (cache/"review.json").write_text(json.dumps(report))
        held = self.root/"held"
        with patch.object(ocr, "server", side_effect=AssertionError("offline")):
            nb.build(None, held, from_cache=cache, accuracy="thorough")
            self.assertEqual(json.loads((held/"review.json").read_text("utf8"))["original_pages"], [1])
            self.assertNotIn("<table>", (held/"notebook.md").read_text("utf8"))
            self.assertEqual((held/"source-1.md").read_text(), raw)
            path = self.root/"decision.json"
            review_gui.save_decisions(path, self.sha, {"1": review_gui.decision(raw, "edit", "Corrected $x^2$.")})
            out = self.root/"corrected"
            nb.build(None, out, from_cache=held, accuracy="fidelity-first", review_decisions=path)
            self.assertIn("Corrected", (out/"notebook.md").read_text("utf8"))
            self.assertEqual((out/"source-1.md").read_text(), raw)
            self.assertEqual(compute_content_hash(self.source), self.sha)

    def test_strict_requires_decision_even_for_simple_page(self):
        with pdfium.PdfDocument(self.source) as doc:
            pages = {1: dict(page=1, warnings=[], raw_markdown="Plain prose.")}
            nb.build_sources(self.root, "Notes", pages, {}, doc, accuracy="fidelity-first")
            self.assertEqual(pages[1]["inspection"]["presentation"], "original")
            self.assertNotIn("Plain prose.", (self.root/"notebook.md").read_text("utf8"))

    def test_equation_targets_and_script_sign_mutations(self):
        reference = "$$r_0^2=x-y$$ $$V_1=2$$"
        for mutant in ("r_0^2=x+y", "r_0=x-y", "r_1^2=x-y"):
            counts = accuracy.compare_reference(f"$${mutant}$$ $$V_1=2$$ $$V_1=2$$", reference)
            self.assertEqual(counts, dict(draft=3, reviewed=2, matched=1, draft_only=2, reviewed_only=1))
        self.assertEqual(accuracy.compare_reference(reference, reference)["matched"], 2)

    def test_only_expand_unique_automatic_raster_context(self):
        from notebook_export.localvault_figures import ResolvedFigure
        from dataclasses import replace
        self._png()
        fig = ResolvedFigure("p1-f1", 1, "Test", "drawing", (10, 100, 340, 450),
                             "assets/old.png", "png_crop", .9, False)
        candidates = [{"kind": "embedded image", "bbox": [30, 50, 600, 670]}]
        snapshot = self.root/"sample.png"
        skip = [replace(fig, source="manual"), replace(fig, asset_type="pdf_clip"), replace(fig, uncertain=True)]
        self.assertFalse(accuracy.expand_embedded_crops(skip, candidates, snapshot))
        self.assertFalse(accuracy.expand_embedded_crops([fig], candidates*2, snapshot))
        figures = [fig]
        evidence = accuracy.expand_embedded_crops(figures, candidates, snapshot)
        self.assertEqual(evidence[0]["initial_box"], list(fig.bbox))
        self.assertEqual(figures[0].bbox, (10, 50, 600, 670))
        self.assertTrue((self.root/"context-p1-1.png").is_file())

    def test_native_compare_saves_only_selected_page_and_targets_pdf(self):
        import tkinter as tk
        from tkinter import ttk
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No display")
        self.addCleanup(root.destroy)
        with pymupdf.open() as book:
            book.new_page()
            book.save(self.root/"notebook.pdf")
        report = dict(source=str(self.source), source_sha256=self.sha, output_pages=1,
                      pages={"1": {"raw_markdown": "Raw $x_1$"}})
        (self.root/"review.json").write_text(json.dumps(report))
        paths = []
        review = review_gui.show_review(root, self.root, paths.append)
        review.update()

        def children(w):
            for child in w.winfo_children():
                yield child
                yield from children(child)

        widgets = list(children(review))
        buttons = {str(w["text"]): w for w in widgets if isinstance(w, ttk.Button)}
        tabs = next(w for w in widgets if isinstance(w, ttk.Notebook))
        tabs.select(2)
        review.update()
        self.assertTrue(any(hasattr(w, "photo") for w in widgets if isinstance(w, ttk.Label)))
        tabs.select(0)
        editor = next(w for w in widgets if isinstance(w, tk.Text))
        editor.insert("end", " edit")
        buttons["Use correction"].invoke()
        path = self.root/"changes.json"
        with patch("tkinter.filedialog.asksaveasfilename", return_value=str(path)):
            buttons["Save decisions…"].invoke()
        self.assertEqual(paths, [str(path)])
        self.assertEqual(json.loads(path.read_text())["pages"]["1"]["markdown"], "Raw $x_1$ edit")
        self.assertEqual(json.loads((self.root/"review.json").read_text()), report)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_shallow_automatic_crop_links_to_context_in_advanced_mode(self):
        from notebook_export.localvault_figures import ResolvedFigure
        fig = ResolvedFigure("p1-f1", 1, "drawing", "drawing", (10, 10, 400, 50),
                             "assets/wrong.png", "png_crop", .9, False)
        pages = {1: dict(page=1, warnings=[], raw_markdown="![drawing: schematic]")}
        with pdfium.PdfDocument(self.source) as doc, patch(
                "notebook_export.localvault_figures.resolve_page_figures", return_value=([fig], [])):
            tex = nb.build_sources(self.root, "Notes", pages, {}, doc, accuracy="thorough")
        self.assertIn("Check diagram on original page 1", tex)
        self.assertNotIn("assets/wrong.png", tex)
        self.assertIn("assets/source-p1.png", (self.root/"notebook.md").read_text("utf8"))

    def test_strip_crop_includes_both_sides_of_embedded_slide(self):
        from notebook_export.localvault_figures import ResolvedFigure
        from dataclasses import replace
        self._png()
        for i, box in enumerate(((460, 80, 700, 400), (80, 460, 400, 700)), 1):
            fig = ResolvedFigure(f"p{i}-f1", i, "slide", "drawing", box,
                                 "assets/old.png", "png_crop", .9, False)
            anchor = [80, 120, 680, 360] if i == 1 else [120, 80, 360, 680]
            candidates = [{"kind":"embedded image", "bbox":anchor}]
            path = self.root/"sample.png"
            self.assertFalse(accuracy.expand_embedded_crops([replace(fig, source="manual")], candidates, path))
            self.assertFalse(accuracy.expand_embedded_crops([replace(fig, bbox=(660,80,900,400))], candidates, path))
            result = accuracy.expand_embedded_crops([fig], candidates, path)
            self.assertEqual(result[0]["context_box"], [80,80,700,400] if i==1 else [80,80,400,700])

    def test_side_by_side_ink_transfer_never_crosses_prose_or_manual_box(self):
        from notebook_export.localvault_figures import ResolvedFigure, extract_figure_markers
        from dataclasses import replace
        path = self.root/"page.png"
        with Image.new("RGB", (600,600), "white") as img:
            img.save(path)
            left = ResolvedFigure("p2-f1",2,"left","drawing",(30,100,350,500),
                                  "assets/a.png","png_crop",.9,False)
            right = replace(left, figure_id="p2-f2", bbox=(600,100,940,500), asset_rel="assets/b.png")
            def try_join(a, gap):
                md = "![drawing: left]"+gap+"![drawing: right]"
                figures = [a,right]
                hints = accuracy.preserve_intervening_ink(figures,extract_figure_markers(md,2),md,path)
                return hints,figures
            self.assertFalse(try_join(left," ")[0])
            draw = ImageDraw.Draw(img)
            draw.line((245,120,307,202),fill="black",width=4)
            img.save(path)
        self.assertFalse(try_join(left," source text ")[0])
        self.assertFalse(try_join(replace(left,source="manual")," ")[0])
        self.assertFalse(try_join(replace(left, bbox=(50,100,599.5,500)), " ")[0])
        hints,figures = try_join(left," ")
        self.assertEqual(hints[0]["initial_asset"], left.asset_rel)
        self.assertEqual(figures[0].bbox,(30,100,600,500))
        self.assertIs(figures[1],right)
        with Image.open(self.root/"joined-p2-1.png") as crop:
            with Image.open(path) as source:
                self.assertEqual(crop.tobytes(), source.crop((18,60,360,300)).tobytes())
