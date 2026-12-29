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

    def test_adaptive_geometry_and_safe_abstention(self):
        from notebook_export.source_evidence import adaptive_plan
        with Image.new("RGB", (800, 1200), "white") as image:
            draw = ImageDraw.Draw(image)
            self.assertFalse(adaptive_plan(image)["boxes"])
            for y in range(30, 1170, 25):
                for x in (40, 460):
                    draw.rectangle((x,y,x+290,y+10), fill="black")
            columns = adaptive_plan(image)
            self.assertEqual(columns["reason"], "columns")
            self.assertEqual(len(columns["boxes"]), 2)
            draw.line((400, 0, 400, 1199), fill="orange", width=3)
            self.assertFalse(adaptive_plan(image, [(0,0,1000,1000)])["boxes"])
            draw.rectangle((330,0,460,1199), fill="white")
            for y in range(30,1170,25):
                draw.rectangle((300,y,490,y+10), fill="black")
            plan = adaptive_plan(image, [(0,260,1000,400)])
            self.assertEqual(plan["reason"], "strips")
            for first, second in zip(plan["boxes"], plan["boxes"][1:]):
                self.assertGreater(first[3], second[1])
                self.assertFalse(260 <= first[3] <= 400)
                self.assertEqual(image.getpixel((90, round(first[3]*1.2)-1)), (255,255,255))

    def test_adaptive_partial_cache_keeps_source_order_and_draft(self):
        from notebook_export import source_evidence
        boxes = [[0,0,1000,350],[0,330,1000,690],[0,670,1000,1000]]
        prompt = self.root/"prompt"
        prompt.write_text("test")
        page = dict(raw_markdown="Plain draft", warnings=[])
        def fake(session, url, image, prompt, folder):
            (folder/"raw.md").write_text("$$x=-3$$")
        with pdfium.PdfDocument(self.source) as doc, patch.object(config,"OCRIA_PROMPT",prompt), \
                patch.object(ocr,"wait_for_idle"), patch.object(ocr,"server",return_value=nullcontext("local")), \
                patch.object(ocr,"transcribe",side_effect=fake) as infer, \
                patch.object(source_evidence,"adaptive_plan",return_value={"boxes":boxes}):
            spec = ocr.notebook_profile(ocr.ocria_spec(),1)
            ocr.regional_readings(doc,{1:page},self.root,spec,adaptive=True)
            sig = page["region_readings"][0]["signature"]
            (self.root/"regions"/sig/"reading.json").unlink()
            ocr.regional_readings(doc,{1:page},self.root,spec,adaptive=True)
            self.assertEqual(infer.call_count,4)
            self.assertEqual([r["bbox"] for r in page["region_readings"]],boxes)
            self.assertEqual(page["raw_markdown"],"Plain draft")
            self.assertEqual(len(accuracy.compare_readings("",page["region_readings"])["region_only"]),1)

    def test_margin_grid_and_uncovered_image_are_evidence_only(self):
        from notebook_export import source_evidence as ev
        with Image.new("RGB",(1000,1000),"white") as image:
            draw = ImageDraw.Draw(image)
            draw.rectangle((50,120,110,155),fill="red")
            draw.rectangle((300,120,750,145),fill="black")
            for y in [300,355,410]:
                draw.line((250,y,750,y),fill="black",width=3)
            for x in [250,500,750]:
                draw.line((x,300,x,410),fill="black",width=3)
            audit = dict(coverage=ev.coverage_map(image,"",[],[],[]), issues=[],
                         graphic_regions=[dict(bbox=[200,600,700,800],covered_by_crop=False)])
            ev.retain_unverified(image,audit,self.root/"evidence",1)
            items = audit["unverified_regions"]
            self.assertEqual([r["kind"] for r in items],["margin","possible grid","graphic"])
            self.assertGreater(items[0]["colored_pixels"],0)
            self.assertTrue(all((self.root/r["asset"]).is_file() for r in items))
            self.assertTrue(audit["issues"])
            draw.rectangle((143,120,180,145),fill="black")
            audit = dict(coverage=ev.coverage_map(image,"",[],[],[]), issues=[], graphic_regions=[])
            ev.retain_unverified(image,audit,self.root/"nearby",1)
            self.assertNotIn("margin", [p["kind"] for p in audit["unverified_regions"]])

    def test_structure_and_repeat_gates(self):
        from notebook_export import localvault_ocria_render as renderer
        reading = dict(bbox=[0,0,1000,600],markdown="# 2. B\n# 1. A\n3) text")
        audit = accuracy.structure_audit("# 1. A\n# 2. B",[reading,reading])
        self.assertEqual(audit["region_only"],["3)"])
        self.assertTrue(audit["order_or_count_disputed"])
        self.assertEqual(renderer.clean("# **2.1 Work**", ["2.1 Work"]), "")
        self.assertEqual(renderer.clean("# Motion:", ["Motion"]), "")
        self.assertIn("A-B",renderer.clean("# A-B",["A+B"]))
        self.assertTrue(accuracy.repeated_span("\n\n".join(["Repeated identical paragraph"]*3)))
        pages = {1: dict(page=1, warnings=[], raw_markdown="   ")}
        with pdfium.PdfDocument(self.source) as doc:
            self.assertIn("source-p1.png",nb.build_sources(self.root,"Notes",pages,{},doc))

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_nested_display_delimiters(self):
        from notebook_export import localvault_ocria_render as renderer
        self.assertIn(r"\formula{x=-2}",renderer.convert(r"$$\[x=-2\]$$",[]))
        self.assertNotIn(r"\input{bad}",renderer.convert(r"$$\[\input{bad}\]$$",[]))

    def test_appendix_caption_retains_source_link_and_description(self):
        from notebook_export.localvault_figures import ResolvedFigure, extract_figure_markers
        from notebook_export.localvault_ocria_render import _figure_tex_block
        marker, = extract_figure_markers("![drawing: original label]", 3)
        fig = ResolvedFigure("p3-f1",3,"original label","drawing",None,
                             "assets/source-p3.png","full_page_fallback",0,True)
        self.assertIn("assets/source-p3.png", _figure_tex_block(marker,fig))
        fig.appendix_caption = True
        tex = _figure_tex_block(marker,fig)
        self.assertIn("appendix-p3",tex)
        self.assertIn("Unverified description: original label",tex)
        self.assertNotIn("assets/source-p3.png",tex)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_notice_does_not_disable_heading_guard(self):
        pages = {1: dict(page=1,warnings=[],raw_markdown="Intro"),
                 2: dict(page=2,warnings=[],raw_markdown="# Example\n\n$$x=1+$$")}
        tex = nb.build_sources(self.root,"Notes",pages,{1:{"chapter":"Lessons"}})
        self.assertIn("Review source page 2",tex)
        self.assertIn(r"\Needspace{9\baselineskip}"+"\n"+r"\sourcemarker{2}",tex)
        self.assertNotIn(r"\Needspace",tex.split("% OCRIA START 2")[1].split("% OCRIA END")[0])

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

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_fast_single_axis_preserves_graph_and_withholds_claim(self):
        from notebook_export.localvault_figures import ResolvedFigure
        fig = ResolvedFigure("p1-f1",1,"Graph with guessed slope","drawing",
                             (200,120,270,500),"assets/old.png","png_crop",.9,False)
        pages = {1: dict(page=1,warnings=[],raw_markdown="![drawing: Graph with guessed slope]")}
        with pdfium.PdfDocument(self.source) as doc, pymupdf.open(self.source) as source, patch(
                "notebook_export.localvault_figures.resolve_page_figures",return_value=([fig],[])), patch.object(
                accuracy,"embedded_regions",return_value=[{"bbox":[100,90,900,600],"kind":"embedded image"}]):
            tex=nb.build_sources(self.root,"Notes",pages,{},doc,placement_source=source)
        self.assertIn("context-p1-1.png",tex)
        self.assertNotIn("guessed slope",tex)
        self.assertEqual(pages[1]["inspection"]["expanded_crops"][0]["context_box"],[100,90,900,600])
        self.assertIn("guessed slope",(self.root/"source-1.md").read_text())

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

    def test_chart_tables_and_inline_prose(self):
        table = "<table><tr><th>A</th><td>P_low</td></tr></table>"
        self.assertFalse(accuracy.numeric_table(table))
        for text in ("### Temperature plot\n"+table, table+"\n\n**Figure 3.4** Example",
                     "### Cycle diagram\n| axis | state |\n|---|---|\n| V | B |"):
            self.assertTrue(accuracy.inspect(text, [], [], [])["chart_table"])
            self.assertFalse(accuracy.inspect(text, [], [], [], digital=True)["chart_table"])
        self.assertFalse(accuracy.chart_table("### Terms\n"+table+"\n\nOrdinary prose."))
        self.assertFalse(accuracy.math_checks("$W = 4 +$ the shaded area."))
        self.assertTrue(accuracy.math_checks("$$W = 4 +$$ the shaded area."))
        self.assertTrue(accuracy.math_checks("$W = 4 +$\nOther material."))

    def test_ambiguous_labels_link_original_and_keep_context(self):
        from dataclasses import replace
        from notebook_export.localvault_figures import ResolvedFigure, extract_figure_markers
        snapshot = self.root/"source.png"
        with Image.new("RGB", (360, 640), "white") as image:
            draw = ImageDraw.Draw(image)
            for x in (12, 200):
                draw.rectangle((x,30,x+120,175), outline="black", width=4)
            image.save(snapshot)
        left = ResolvedFigure("p2-f1",2,"first","drawing",(540,40,950,290),
                              "assets/left.png","png_crop",.8,False)
        other = replace(left, figure_id="p2-f2", uncertain=True, asset_type="full_page_fallback")
        def test_pair(a, gap):
            text = "![drawing: first]"+gap+"![drawing: second]"
            return accuracy.ambiguous_pair_context([a,other],extract_figure_markers(text,2),text,snapshot)
        for kind in ("manual","digital"):
            self.assertFalse(test_pair(replace(left, source=kind)," "))
        self.assertFalse(test_pair(left," intervening note "))
        labeled = replace(left, page=3, figure_id="p3-f1")
        labeled_other = replace(other, page=3, figure_id="p3-f2")
        text = "![drawing: first]\n$x=2$\n\n$y=3$\n![drawing: second]"
        hints = accuracy.ambiguous_pair_context([labeled,labeled_other], extract_figure_markers(text,3),text,snapshot)
        self.assertTrue(hints and labeled.context_rel)
        result, = test_pair(left," ")
        self.assertTrue(left.link_only)
        self.assertEqual(result["figures"], ["p2-f1","p2-f2"])
        with Image.open(snapshot) as src, Image.open(self.root/Path(left.context_rel).name) as band:
            self.assertEqual(band.tobytes(), src.crop(result["pixel_box"]).tobytes())
            self.assertEqual(band.width, src.width)

    def test_math_label_and_stale_diagnostics(self):
        from notebook_export.localvault_notebook_vision import latex
        from notebook_export.localvault_latex import notebook_visible_symbols
        raw = r"Q = B_x \quad \text{$B_x$ = factor}"
        self.assertIn(r"\quad {B_x}\text{ = factor}", latex("math", raw))
        self.assertIsNone(latex("math", r"\text{$\input{private}$}"))
        self.assertIsNone(latex("math", r"\text{$x$}\input{private}"))
        self.assertIsNone(latex("math", r"\text{$x$ test $y$}"))
        self.assertEqual(notebook_visible_symbols("one\u2002two\u200athree"),"one two three")
        report = {"pages":{"1":{"page":1,"raw_markdown":"$$"+raw+"$$",
                                 "warnings":["Unsupported math: old","Unconfirmed crop"]}}}
        (self.root/"review.json").write_text(json.dumps(report))
        page = nb.load_cached_source(self.root).pages[1]
        self.assertEqual(page["warnings"],["Unconfirmed crop"])
        self.assertEqual(page["previous_render_warnings"],["Unsupported math: old"])

    def test_two_mispairings_use_complete_unique_source_images(self):
        from dataclasses import replace
        from notebook_export.localvault_figures import ResolvedFigure, extract_figure_markers, norm_to_pixel_box
        markers = extract_figure_markers("![drawing: left]\n\n![photo: right]", 1)
        first = ResolvedFigure("p1-f1", 1, "left", "drawing", (670,300,750,450),
                               "assets/wrong.png", "png_crop", .8, False)
        second = replace(first, figure_id="p1-f2", bbox=(10,790,250,910), caption="right")
        boxes = [(60,160,510,560), (585,190,930,500)]
        candidates = [{"kind":"embedded image","bbox":b} for b in boxes]*2
        candidates.append({"bbox":(20, 30, 440, 420), "score":.8})  # raster detector, no kind
        figs = [first, second]
        self.assertEqual(accuracy.paired_placements(figs, markers, candidates), boxes)
        for changed in (replace(first, source="manual"), replace(first, asset_type="pdf_clip")):
            self.assertFalse(accuracy.paired_placements([changed,second],markers,candidates))
        self.assertFalse(accuracy.paired_placements(figs, markers, candidates+[
            {"kind":"embedded image","bbox":(200,680,800,940)}]))
        snapshot = self.root/"source.png"
        with Image.new("RGB",(400,600),"white") as img:
            draw = ImageDraw.Draw(img)
            draw.line((0,0,399,599), fill="red", width=4)
            img.save(snapshot)
            updates = accuracy.retain_placements(figs, boxes, snapshot)
            self.assertEqual(updates[1]["initial_box"],second.bbox)
            for f,box in zip(figs,boxes):
                self.assertTrue(f.uncertain)
                self.assertNotEqual(f.caption,f.display_caption)
                with Image.open(self.root/Path(f.asset_rel).name) as crop:
                    self.assertEqual(crop.tobytes(),img.crop(norm_to_pixel_box(box,*img.size)).tobytes())
        self.assertFalse(accuracy.paired_placements(
            [replace(first,bbox=boxes[0]), replace(second,bbox=boxes[1])],markers,candidates))

    def test_keep_numbered_caption_separate_from_draft_description(self):
        from notebook_export.localvault_figures import extract_figure_markers, ResolvedFigure
        from notebook_export.localvault_ocria_render import _figure_tex_block, render_page_markdown
        raw = "![drawing: spheres]\n\n**Figure 3-1** A pair of rings."
        marker, = extract_figure_markers(raw,1)
        self.assertEqual(accuracy.source_caption(raw,marker), "Figure 3-1")
        self.assertFalse(accuracy.source_caption(raw.replace("**Figure","Prose about **Figure"),marker))
        fig = ResolvedFigure("p1-f1",1,"spheres","drawing",(10,10,800,800),"assets/a.png",
                             "png_crop",.9,False,display_caption="Source diagram.")
        self.assertNotIn("spheres", _figure_tex_block(marker,fig))
        rendered = render_page_markdown(raw,figure_markers=[marker],resolved_figures=[fig])
        self.assertIn("A pair of rings",rendered)
        self.assertNotIn("spheres",rendered)
        self.assertEqual(fig.caption,"spheres")

    def test_notation_cues_without_rewriting(self):
        samples = [(r"$$\Delta X_1 = \Delta X_1 + p$$","both sides"),
                   (r"$$\vec{v}_A=\frac{d\vec{r}_B}{dt}$$","point label"),
                   (r"$$\sum_{j=k}^k F_j$$","lower bound"),
                   (r"$$\int f(t) \dot{x}$$","differential"),
                   (r"$$x=[a+\sum]$$","operand"),
                   (r"$$u_a=u_a=0$$","repeated indexed")]
        for raw, reason in samples:
            self.assertIn(reason,str(accuracy.notation_risks(raw)))
        for raw in [r"$$\int f(x)\,dx$$", r"$$\vec{v}_B=\frac{d\vec{r}_B}{dt}$$",
                    r"$$\sum_{j=1}^k F_j$$", r"$$x_a=x_b+P$$"]:
            self.assertFalse(accuracy.notation_risks(raw))

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_failed_and_disputed_drafts_keep_source(self):
        raws = ["$$a=b$$\n\nLast equation $z=", "$$F=ma$$",
                "\x60\x60\x60mermaid\ngraph LR\nA --> B\n\x60\x60\x60"]
        for i,raw in enumerate(raws):
            path = self.root/f"case{i}"
            path.mkdir()
            entry = dict(page=1,warnings=[],raw_markdown=raw)
            if i==0:
                entry["incomplete"]=True
            if i==1:
                entry["retry_disagreements"]=accuracy.retry_omissions(raw,["$$F=-ma$$\n\n$N$"])
                self.assertEqual(entry["retry_disagreements"],["F=-ma","N"])
            with pdfium.PdfDocument(self.source) as doc:
                tex = nb.build_sources(path,"Notes",{1:entry},{},doc)
            self.assertIn("source-p1.png",tex)
            if i==2:
                self.assertTrue(entry["inspection"]["generated_diagram"])
                self.assertIn("Mermaid",str(entry["inspection"]["issues"]))
            else:
                self.assertEqual(entry["inspection"]["presentation"],"original")
            self.assertEqual((path/"source-1.md").read_bytes(),raw.encode())

    def test_caption_and_chart_risks_are_not_transcribed_equations(self):
        f = dict(figure_id="p1-f1",asset_type="png_crop",caption="vector equation F = ma")
        audit = accuracy.inspect("![drawing: vector equation F = ma]",[f],[],[])
        self.assertIn("vector notation",str(audit["issues"]))
        self.assertTrue(accuracy.notation_risks(r"$$\sqrt{\frac{a}{b}+x=RT}$$"))
        self.assertFalse(accuracy.notation_risks(r"$$x=\sqrt{\sum_{i=1}^n a_i}$$"))
        self.assertTrue(accuracy.numeric_table("<table><tr><th>−2</th></tr></table>"))
        self.assertTrue(accuracy.numeric_table(r"<table><td>\(1.3\)</td></table>"))

    def test_provider_blank_sentinel_is_not_published_as_text(self):
        raw = "\x60\x60\x60markdown\nNO_CONTENT_HERE\n\x60\x60\x60"
        pages = {1: dict(page=1, warnings=[], raw_markdown=raw)}
        with pdfium.PdfDocument(self.source) as doc:
            tex = nb.build_sources(self.root, "Notes", pages, {}, doc)
        self.assertIn("source-p1.png",tex)
        self.assertNotIn("NO_CONTENT_HERE",(self.root/"notebook.md").read_text())
        self.assertEqual((self.root/"source-1.md").read_text(),raw)
        self.assertTrue(pages[1]["inspection"]["issues"])

    def test_placement_band_preserves_writing_between_photos(self):
        from notebook_export.localvault_figures import ResolvedFigure
        from dataclasses import replace
        first = ResolvedFigure("p1-f1",1,"A","image",(100,150,450,440),"assets/a.png","png_crop",0,True)
        second = replace(first, figure_id="p1-f2", bbox=(600,200,950,400))
        snapshot = self.root/"test.png"
        with Image.new("RGB",(1000,1000),"white") as image:
            draw = ImageDraw.Draw(image)
            draw.rectangle(first.bbox,fill="gray")
            draw.rectangle(second.bbox,fill="gray")
            image.save(snapshot)
            self.assertIsNone(accuracy.shared_placement_band([first,second],snapshot))
            draw.line((300,250,570,360),width=5,fill="black")
            image.save(snapshot)
            result = accuracy.shared_placement_band([first,second],snapshot)
            with Image.open(self.root/Path(result["context"]).name) as band:
                self.assertEqual(band.tobytes(),image.crop(result["pixel_box"]).tobytes())
        self.assertTrue(first.link_only and second.link_only)
        self.assertIsNotNone(first.context_rel)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_numbered_caption_kept_with_crop_and_escaped(self):
        from notebook_export.localvault_figures import ResolvedFigure, extract_figure_markers
        from notebook_export.localvault_ocria_render import convert
        fig = ResolvedFigure("p1-f1",1,"incorrect label","drawing",(20,10,550,310),"assets/a.png",
                             "png_crop",.9,False,caption_label="Figure 3.2")
        text = "![drawing: proposed]\n\n**Figure 3.2** Actual $p$ & $q$.\n\nFollowing text."
        tex = convert(text,[],figure_markers=extract_figure_markers(text,1),resolved_figures=[fig])
        self.assertNotIn("incorrect label", tex)
        self.assertEqual(tex.count("Figure 3.2"),1)
        self.assertIn(r"\&",tex)
        self.assertLess(tex.index("Actual"),tex.index(r"\end{minipage}"))
        self.assertLess(tex.index(r"\end{minipage}"),tex.index("Following text"))

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_fast_notation_warning_links_original_without_changing_ocr(self):
        raw = "$$G_1 = G_1 + F$$"
        pages = {1: dict(page=1, warnings=[], raw_markdown=raw)}
        with pdfium.PdfDocument(self.source) as doc:
            tex = nb.build_sources(self.root, "Notes", pages, {}, doc)
        self.assertIn(r"\hyperlink{appendix-p1}",tex)
        self.assertIn(r"\hypertarget{appendix-p1}",tex)
        self.assertTrue((self.root/"assets/source-p1.png").exists())
        self.assertEqual((self.root/"source-1.md").read_text(), raw)
        self.assertTrue(pages[1]["inspection"]["notation_risks"])
