import os
import sys
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("pdfplumber", "httpx", "requests", "jinja2", "yaml", "numpy")):
    raise unittest.SkipTest("Optional requirements-notebook.txt unavailable")
import xml.etree.ElementTree as ET
from unittest.mock import patch

from PIL import Image, ImageDraw
import pypdfium2 as pdfium

from notebook_export import config
from notebook_export import localvault_figures as figures
from notebook_export import localvault_latex as lv_latex
from notebook_export import localvault_notebook as nb
from notebook_export import localvault_ocria_benchmark as ocria
from notebook_export import localvault_ocria_render as renderer


def boundary_bundle(root):
    """Offline scan with tall adjacent crops, a wide plot and dense display math."""
    cache = root / "bundle"
    (cache / "input").mkdir(parents=True)
    source = root / "Mechanics.pdf"
    boxes = [(80, 60, 410, 650), (450, 60, 780, 650), (80, 730, 905, 950)]
    raw = [rf"$$E_{{{i}}} = \sum_{{j=1}}^n k_j x_j^2 / 2$$" for i in range(12)]
    raw.append("## Load paths")
    edits = {}
    with Image.new("RGB", (800, 1000), "white") as img:
        draw = ImageDraw.Draw(img)
        for index, (name, box) in enumerate(zip(("Axial", "Radial", "Combined"), boxes), 1):
            x, y, r, b = box
            draw.rectangle((x*.8+8, y+8, r*.8-8, b-8), outline="black", width=4)
            draw.line((x*.8+12, b-12, r*.8-12, y+index*20), fill="black", width=4)
            raw.append(f"![drawing: {name}]")
            edits[f"p1-f{index}"] = {"bbox": box, "caption": name + " load. " +
                "The dotted reference axis intersects the span at the center of the test section. " * 2}
        img.save(cache / "input/1.png")
        img.save(source)
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    (cache / "review.json").write_text(json.dumps({
        "source": str(source), "source_sha256": sha, "engine": "ocria",
        "outline": {"1": {"chapter": "Energy"}},
        "pages": {"1": {"page": 1, "raw_markdown": "\n\n".join(raw)}}}))
    override = root / "edits.json"
    override.write_text(json.dumps({"source_sha256": sha, "coord_system": figures.COORD_SYSTEM, "figures": edits}))
    return cache, source, sha, override


class NotebookRenderingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = patch.object(config, "NOTEBOOK_OUTPUT", self.root / "nb_out")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_blank_pdf(self, name: str, num_pages: int = 3, color: str = "white") -> Path:
        path = self.root / name
        pages = [Image.new("RGB", (240, 320), color) for _ in range(num_pages)]
        pages[0].save(path, save_all=True, append_images=pages[1:])
        for p in pages:
            p.close()
        return path

    def _make_diagram_png(self, dest: Path, box=(100, 100, 460, 360), size=(600, 800)) -> Path:
        img = Image.new("RGB", size, "white")
        draw = ImageDraw.Draw(img)
        px0, py0, px1, py1 = [round(v * d / 1000.0) for v, d in zip(box, (size[0], size[1], size[0], size[1]))]
        draw.rectangle([px0 + 4, py0 + 4, px1 - 4, py1 - 4], outline="black", width=3)
        draw.line([px0 + 10, py1 - 15, px1 - 10, py0 + 15], fill="black", width=3)
        img.save(dest)
        img.close()
        return dest

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "TeX and Pandoc required")
    def test_boundary_captions_and_heading_from_cache(self):
        cache, source, sha, edits = boundary_bundle(self.root)
        for theme, columns, sizing in (("times-academic", 1, "bounded"),
                                       ("times-academic", 2, "proportional"),
                                       ("none", 1, "proportional")):
            with self.subTest(theme=theme, columns=columns):
                dest = self.root / (theme + str(columns))
                if sizing == "bounded":
                    # Leave space for a heading alone above the bottom margin.
                    data = json.loads((cache / "review.json").read_text())
                    raw = data["pages"]["1"]["raw_markdown"]
                    data["pages"]["1"]["raw_markdown"] = "\n\n".join(raw.split("\n\n")[3:])
                    variant = self.root / "shorter"
                    shutil.copytree(cache, variant)
                    (variant / "review.json").write_text(json.dumps(data))
                else:
                    variant = cache
                nb.build(None, dest, from_cache=variant, theme=theme, figure_overrides=edits,
                         theme_overrides={"columns": columns, "figure_sizing": sizing})
                report = json.loads((dest / "review.json").read_text())
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), sha)
                self.assertEqual(report["source_sha256"], sha)
                self.assertFalse(report["warnings"], report["warnings"])
                self.assertEqual([f["figure_id"] for f in report["figures"]["1"]],
                                 ["p1-f1", "p1-f2", "p1-f3"])
                tex = (dest / "notebook.tex").read_text()
                self.assertEqual(tex.count(r"\formula{E_"), 12 if sizing == "proportional" else 9)
                pages = []
                with pdfium.PdfDocument(dest / "notebook.pdf") as doc:
                    for page in doc:
                        with nb.closing(page.get_textpage()) as text:
                            pages.append(" ".join(text.get_text_bounded().split()))
                        page.close()
                for caption in ("Axial", "Radial", "Combined"):
                    self.assertEqual(sum(t.count(caption) for t in pages), 1)
                first = next(t for t in pages if "Axial" in t)
                if sizing == "proportional":
                    self.assertIn(r"\hfill\begin{minipage}", tex)
                    self.assertIn("Radial", first)
                else:
                    self.assertIn("1.1 Load paths", first)

    def test_cancellation_after_staging_removes_partial_files(self):
        cache, source, sha, _ = boundary_bundle(self.root)
        stop = self.root / "stop"
        dest = self.root / "out"

        def stage(folder, *args, **kwargs):
            (folder / "assets").mkdir()
            with (folder / "assets/partial.png").open("wb") as stream:
                stop.touch()
                stream.write(b"partial")
            return "staged"

        with patch.object(config, "cancel_request", stop), patch.object(nb, "build_sources", stage), \
                patch.object(nb, "compile_book") as compile_book, patch.object(nb.shutil, "which", return_value="tool"):
            with self.assertRaises(KeyboardInterrupt):
                nb.build(None, dest, from_cache=cache)
            compile_book.assert_not_called()
        self.assertFalse(dest.exists())
        self.assertFalse(list(self.root.rglob("partial.png")))
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), sha)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_matrix_layout_preserves_headings_and_mixed_prose(self):
        expr = r"\begin{bmatrix}1&0\\\vdots&\ddots\end{bmatrix}"
        inline = "$"+expr+"$"
        warnings = []
        self.assertIn(r"\formula{"+expr+"}", renderer.convert("Where: "+inline, warnings, layout=True))
        self.assertIn(r"\begin{minipage}{\linewidth}Where:\formula", renderer.convert(
            "Where: "+inline, warnings, layout=True))
        for text in ("Use "+inline+" here.", "# "+inline, "Caption "+inline):
            self.assertNotIn(r"\formula{", renderer.convert(text, warnings, layout=True))
        self.assertNotIn(r"\formula{", renderer.convert(inline, warnings))
        self.assertEqual(warnings, [])
        self.assertIsNone(renderer.latex("math", r"\vdots\input{secret}"))

    def test_short_source_blocks_retain_full_linked_assets(self):
        from notebook_export import localvault_notebook_themes as themes
        for name in ("times-academic", "none"):
            folder = self.root/name
            folder.mkdir()
            pages = {n:dict(raw_markdown="Draft", warnings=[]) for n in (1,2)}
            images = {n:self._make_diagram_png(folder/f"{n}.png",size=(720,180)) for n in pages}
            tex = nb.build_sources(folder,"Sample",pages,{},theme=themes.load_theme(name),
                                   page_images=images,accuracy="fidelity-first")
            for n in pages:
                self.assertEqual((folder/f"source-{n}.md").read_text(), "Draft")
                self.assertIn(f"assets/source-p{n}.png",tex)
            self.assertEqual(r"\lvsourceblock{2}" in tex, name!="none")
            self.assertEqual(r"\Needspace{.91\textheight}" in tex, name=="none")

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "TeX and Pandoc required")
    def test_two_column_appendix_uses_complete_rows(self):
        source = self._make_blank_pdf("reference.pdf", 3)
        cache = self.root / "cache"
        cache.mkdir()
        (cache/"review.json").write_text(json.dumps({
            "source": str(source), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "engine": "ocria", "outline": {"1": {"chapter": "Illustrations"}},
            "pages": {str(n): {"page": n, "raw_markdown": f"Paragraph {n}."} for n in (1, 2, 3)}
        }))
        dest = self.root/"out"
        nb.build(None, dest, from_cache=cache, accuracy="thorough", theme="compact", theme_overrides={"columns":2})
        report = json.loads((dest/"review.json").read_text("utf8"))
        self.assertFalse(report["warnings"])
        with pdfium.PdfDocument(dest/"notebook.pdf") as doc:
            labels = []
            for page in doc:
                with nb.closing(page.get_textpage()) as text:
                    labels.append(text.get_text_bounded())
                page.close()
        self.assertEqual(sum(t.count("Back to source page") for t in labels), 3)
        self.assertTrue(any("Back to source page 1" in t and "Back to source page 2" in t for t in labels))

    def test_header_defaults_and_warning_scope(self):
        from notebook_export import localvault_notebook_themes as themes
        for name in themes.BUILTIN_THEMES:
            theme = themes.load_theme(name)
            if not theme.native_defaults:
                self.assertEqual(theme.headheight, "28pt")
        self.assertIsNone(nb._header_warning("Package unicode-math Warning: mathtools"))
        warning = "Package fancyhdr Warning: \\headheight is too small (12.0pt):\n"
        log = "".join(warning+f"(fancyhdr)       Make it at least {h}pt, for example:\n"
                      for h in ("9.9", "27.45", "19.0"))
        self.assertIn("27.45pt", nb._header_warning(log))

    @unittest.skipUnless(shutil.which("xelatex"), "XeLaTeX required")
    def test_custom_header_warning_survives_compilation(self):
        from notebook_export import localvault_notebook_themes as themes
        theme = themes.load_theme("textbook", overrides={"headheight":"5pt", "font_size":13})
        tex = themes.render_document_tex(theme, title="Engineering", body_tex=(
            r"\chapter{Examples}First\newpage\section{A tall heading}Second\newpage Third"))
        self.assertIn("headheight=5pt", tex)
        warnings = []
        nb.compile_book(self.root, tex, warnings)
        headers = [w for w in warnings if "headheight" in w]
        self.assertEqual(len(headers), 1)
        self.assertIn("at least", headers[0])

    def test_selectable_font_presets(self):
        from notebook_export import localvault_notebook_themes as themes
        self.assertEqual(set(themes.BUILTIN_THEMES), {
            "textbook", "compact", "modern-engineering", "compact-reference", "classic-monograph",
            "latex-default", "times-academic", "none"
        })
        for name in ("textbook", "compact", "latex-default"):
            theme = themes.load_theme(name)
            self.assertIsNone(theme.math_font)
            tex = themes.render_document_tex(theme, title="Notes", body_tex="Text")
            self.assertNotIn(r"\usepackage[math-style=", tex)
        for name, font in (("modern-engineering", "STIXTwoMath-Regular.otf"),
                           ("compact-reference", "texgyretermes-math.otf"),
                           ("classic-monograph", "NewCMMath-Book.otf"),
                           ("times-academic", "texgyretermes-math.otf")):
            with self.subTest(name=name):
                theme = themes.load_theme(name)
                self.assertEqual(theme.math_font, font)
                tex = themes.render_document_tex(theme, title="Notes", body_tex="Text")
                self.assertIn(r"\setmathfont{" + font + "}", tex)
                self.assertIn("BoldFont=", tex)
                path = self.root / (name + ".yaml")
                themes.save_theme(theme, path)
                self.assertEqual(themes.load_theme(path), theme)
        with self.assertRaises(ValueError):
            themes.load_theme("modern-engineering", overrides={"math_style": "unexpected"})

    def test_theme_family_applies_to_captions_headers_and_toc(self):
        from notebook_export import localvault_notebook_themes as themes
        for name in themes.BUILTIN_THEMES:
            if name == "none":
                continue  # Native mode intentionally omits preset styling.
            theme = themes.load_theme(name)
            tex = themes.render_document_tex(theme, title="Sample", body_tex="Body")
            family = "rmfamily" if theme.heading_family == "serif" else "sffamily"
            caption = "rm" if family == "rmfamily" else "sf"
            self.assertIn("\\DeclareRobustCommand{\\lvheadingfamily}{\\" + family + "}", tex)
            self.assertIn("font={small," + caption + "}", tex)
            for token in (r"\fancyhead[L]{\adjustbox{max width=.40\headwidth}{\small\lvheadingfamily",
                          r"\fancyhead[R]{\adjustbox{max width=.57\headwidth}{\small\lvheadingfamily",
                          r"\renewcommand{\cftchapfont}{\lvheadingfamily",
                          r"\renewcommand{\cftsecfont}{\lvheadingfamily",
                          r"\footnotesize\lvheadingfamily\color{lvMuted}",
                          r"\lvheadingfamily\bfseries\Large\color{lvAccent}"):
                # Compact layouts deliberately use \large instead of \Large.
                if token.endswith(r"\Large\color{lvAccent}") and theme.chapter_style == "banner":
                    token = token.replace(r"\Large", r"\large")
                self.assertIn(token, tex)
        override = themes.load_theme("latex-default", overrides={"heading_family": "sans"})
        self.assertIn("font={small,sf}", themes.render_document_tex(override,title="Notes",body_tex="Body"))

    def test_native_theme_has_no_typography_overrides(self):
        from notebook_export import localvault_notebook_themes as themes
        theme = themes.load_theme("none")
        tex = themes.render_document_tex(theme, title="Example", body_tex="Body")
        self.assertIn(r"\documentclass{report}", tex)
        for command in (r"\setmainfont", r"\setmathfont", r"\usepackage{geometry}",
                        r"\usepackage[fontsize=", r"\captionsetup", r"\titleformat",
                        r"\linespread", r"\linespread{1.0}", r"\fancyhead",
                        r"\definecolor", r"\setlist"):
            self.assertNotIn(command, tex)
        path = self.root / "theme.yaml"
        themes.save_theme(theme, path)
        self.assertEqual(themes.load_theme(path), theme)
        override = themes.load_theme("none", overrides={"margin": ".75in", "paper": "a4",
                                                          "font_size": 11, "main_font": "Cambria"})
        tex = themes.render_document_tex(override, title="Example", body_tex="Body")
        for command in (r"\documentclass[a4paper]{report}", r"\geometry{margin=.75in}",
                        r"\usepackage[fontsize=11pt]{fontsize}", r"\setmainfont{Cambria}"):
            self.assertIn(command, tex)
        self.assertNotIn(r"\captionsetup", tex)
        themes.save_theme(override, path)
        self.assertEqual(themes.load_theme(path), override)
        self.assertEqual(themes.render_document_tex(themes.load_theme(path), title="Example", body_tex="Body"), tex)
        template, _ = themes.export_editable_template(self.root/"editable", override)
        self.assertIn(r"\documentclass", template.read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("xelatex"), "real XeLaTeX required")
    def test_native_theme_real_pdf_keeps_figures_and_math(self):
        from notebook_export import localvault_notebook_themes as themes
        self._make_diagram_png(self.root / "chart.png")
        body = (r"\chapter{Native chapter}\section{Native section}\sourcemarker{1}"
                r"\formula{E=mc^2}\lvfigurewidth{chart.png}{A diagram}{1}{0}{0.5}"
                r"\checkline{Review source} \par More prose.")
        tex = themes.render_document_tex("none", title="Sample notes", body_tex=body)
        warnings = []
        count = nb.compile_book(self.root, tex, warnings)
        self.assertGreaterEqual(count, 3)
        self.assertFalse(warnings, warnings)
        with pdfium.PdfDocument(self.root/"notebook.pdf") as doc:
            extracted = []
            for page in doc:
                text = page.get_textpage()
                try:
                    extracted.append(text.get_text_range())
                finally:
                    text.close()
                    page.close()
        self.assertIn("A diagram", " ".join(extracted))
        self.assertIn("Review source", " ".join(extracted))

    def test_caption_escaped_markup_and_greek_symbols(self):
        for glyph, letter in zip("𝐸𝑗ℎ𝑥", "Ejhx"):
            self.assertIn(r"\ensuremath{" + letter + "}", lv_latex.notebook_visible_symbols(glyph))
        cap = lv_latex.notebook_caption_tex("\u03c1<sub>f</sub> & \u03b8 [A] <sup>2</sup> \\input{secret}")
        self.assertIn(r"\ensuremath{\rho}", cap)
        self.assertIn(r"\textsubscript{f}", cap)
        self.assertIn(r"\ensuremath{\theta}", cap)
        self.assertIn(r"\textsuperscript{2}", cap)
        self.assertIn(r"\&", cap)
        self.assertIn("{[}A{]}", cap)
        self.assertNotIn("<sub>", cap)
        self.assertNotIn(r"\input{secret}", cap)
        self.assertIn(r"\textbackslash{}", cap)

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pdftohtml"),
                         "real TeX and pdftohtml required")
    def test_real_pdf_heading_and_caption_fonts(self):
        from notebook_export import localvault_notebook_themes as themes
        for family, expected in (("serif", "LMRoman"), ("sans", "LMSans")):
            with self.subTest(family=family):
                out = self.root / family
                out.mkdir()
                self._make_diagram_png(out / "chart.png")
                cap = lv_latex.notebook_caption_tex("Caption sample \u03c1<sub>f</sub> \u03b8")
                body = (r"\chapter{Chapter sample}\section{Section sample θ}\sourcemarker{1}"
                        r"\lvfigure{chart.png}{" + cap + r"}{1}{0}"
                        r"\clearpage\section{Next heading}Body ① ∂ ■ ✓.")
                theme = themes.load_theme("latex-default", overrides={"heading_family": family})
                tex = themes.render_document_tex(theme, title="Notebook sample", body_tex=body)
                warnings = []
                nb.compile_book(out, tex, warnings)
                self.assertFalse(any("Missing character" in w for w in warnings), warnings)
                proc = subprocess.run(["pdftohtml", "-q", "-xml", "-i", "-stdout", str(out/"notebook.pdf")],
                                      capture_output=True, check=True)
                doc = ET.fromstring(proc.stdout)
                font_names = {f.get("id"): f.get("family", "") for f in doc.iter("fontspec")}
                for label in ("Chapter sample", "Section sample", "Caption sample", "Notebook sample"):
                    hits = [font_names[t.get("font")] for t in doc.iter("text")
                            if label in "".join(t.itertext())]
                    self.assertTrue(hits, label)
                    self.assertTrue(all(expected in f for f in hits), (label, hits))
                self.assertTrue(any("Source p." in "".join(t.itertext()) for t in doc.iter("text")))

    def test_cli_theme_overrides_passed_to_renderer(self):
        argv = ["localvault_notebook.py", "--from-cache", str(self.root / "cache"),
                "--render-only", "--theme", "times-academic", "--font-size", "11.25",
                "--paper", "a4", "--margin", "0.72in", "--columns", "2",
                "--main-font", "STIX Two Text", "--math-font", "STIXTwoMath-Regular.otf",
                "--heading-family", "serif", "--output", str(self.root / "target")]
        with patch.object(sys, "argv", argv), patch.object(nb, "build") as build:
            nb.main()
        kwargs = build.call_args.kwargs
        from notebook_export import localvault_notebook_themes as themes
        theme = themes.load_theme(kwargs["theme"], overrides=kwargs["theme_overrides"])
        self.assertEqual(theme.paper, "a4paper")
        self.assertEqual(theme.font_size, 11.25)
        self.assertEqual(theme.columns, 2)
        self.assertEqual(theme.main_font, "STIX Two Text")
        self.assertEqual(theme.math_font, "STIXTwoMath-Regular.otf")
        self.assertEqual(theme.heading_family, "serif")
        for side in ("top", "bottom", "left", "right"):
            self.assertEqual(getattr(theme, f"margin_{side}_eff"), "0.72in")

    def test_math_in_headings_has_safe_bookmark_representation(self):
        original = r"\subsection{Isentropic gas (\(\Delta S = 0\))}"
        guarded = renderer._bookmark_safe_heading_math(original)
        self.assertIn(r"\texorpdfstring{\(\Delta S = 0\)}{Delta S = 0}", guarded)
        body = r"Normal math \(\Delta S = 0\)"
        self.assertEqual(renderer._bookmark_safe_heading_math(body), body)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_pandoc_heading_math_is_bookmark_safe(self):
        tex = renderer.convert(r"## Isentropic gas ($\Delta S = 0$)", [])
        self.assertIn(r"\texorpdfstring{\(\Delta S = 0\)}{Delta S = 0}", tex)

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_pair_keeps_parallel_labels_and_rejects_intervening_content(self):
        figs = [figures.ResolvedFigure(f"p1-f{i}", 1, f"chart {i}", "drawing",
                                       (x, 100, x+250, 220), f"assets/{i}.png", "png_crop", .8, False)
                for i, x in enumerate((100, 400), 1)]
        widths = {f.figure_id: .3 for f in figs}

        def render(gap):
            md = "$$T = 1$$\n\n![drawing: a]\n\n" + gap + "\n\n![drawing: b]"
            return renderer.convert(md, [], figure_markers=figures.extract_figure_markers(md, 1),
                                    resolved_figures=figs, figure_widths=widths)

        tex = render("$$T = 2$$")
        self.assertIn(r"\hfill", tex)
        tokens = ["T = 1", "chart 1", "T = 2", "chart 2"]
        self.assertEqual(sorted(tokens, key=tex.index), tokens)
        for gap in ("intervening text", "$$U = 3$$", "$$T = 2$$\n\nMore"):
            self.assertNotIn(r"\hfill", render(gap))
        self.assertIn(r"\hfill", render(""))
        figs[1].uncertain = True
        self.assertNotIn(r"\hfill", render(""))
        figs[1].uncertain = False
        figs.reverse()
        self.assertNotIn(r"\hfill", render(""))

    def test_manual_crop_and_caption(self):
        path = self.root / "edit.json"
        digest = "a" * 64
        edit = {"caption": "Chart [A] & B", "bbox": [100, 100, 600, 600]}
        spec = {"source_sha256": digest, "coord_system": figures.COORD_SYSTEM, "figures": {"p1-f1": edit}}
        path.write_text(json.dumps(spec))
        with self.assertRaises(ValueError):
            figures.load_figure_overrides(path, "b" * 64)
        edits = figures.load_figure_overrides(path, digest)
        image = Image.new("RGB", (500, 500), "white")
        ImageDraw.Draw(image).rectangle((90, 90, 240, 240), outline="black", width=6)
        markers = figures.extract_figure_markers("![drawing: original]", 1)
        result, _ = figures.resolve_page_figures(1, markers, self.root / "assets",
                                                 page_image=image, overrides=edits)
        self.assertEqual(result[0].source, "manual")
        self.assertEqual(result[0].bbox, tuple(edit["bbox"]))
        self.assertEqual(result[0].caption, edit["caption"])
        self.assertEqual(markers[0].caption, "original")
        edits["p1-f1"]["bbox"] = (700, 700, 950, 950)
        result, _ = figures.resolve_page_figures(1, markers, self.root / "assets",
                                                 page_image=image, overrides=edits)
        self.assertEqual(result[0].asset_type, "full_page_fallback")
        for bad in ({"bbox": [1, 2, 3, 1001]}, {"caption": "a\nb"}, {"confidence": 1}):
            spec["figures"]["p1-f1"] = bad
            path.write_text(json.dumps(spec))
            with self.assertRaises(ValueError):
                figures.load_figure_overrides(path, digest)

    def test_proportional_figure_width_and_manual_override(self):
        from notebook_export import localvault_notebook_themes as themes
        theme = themes.load_theme("modern-engineering", overrides={
            "figure_sizing": "proportional", "figure_width_overrides": {"p1-f2": 0.4}
        })
        self.assertEqual(theme.figure_width_fraction("p1-f1", [100, 0, 180, 100]), .28)
        self.assertAlmostEqual(theme.figure_width_fraction("p1-f1", [100, 0, 700, 100]), 2/3)
        self.assertEqual(theme.figure_width_fraction("p1-f2", [100, 0, 700, 100]), .4)
        self.assertIsNone(theme.figure_width_fraction("p1-f2", [100, 0, 700, 100], uncertain=True))
        self.assertIsNone(themes.load_theme("textbook").figure_width_fraction("p1-f1", [100, 0, 700, 100]))
        with self.assertRaises(ValueError):
            themes.load_theme("textbook", overrides={"figure_width_overrides": {"p1-f1": 2}})

    def test_heading_hierarchy_preserved_relative_to_outline(self):
        raw = (
            "```markdown\n"
            "# <u>Thermodynamics</u>\n\n"
            "## Subtopic One\n\n"
            "### Detail Alpha\n\n"
            "#### Deep Note\n"
            "```"
        )
        # Base level 1 (only chapter in outline -> duplicate # Thermodynamics stripped,
        # remaining ##, ###, #### preserve relative spacing starting at #).
        cleaned_top = renderer.clean(raw, ["Thermodynamics"], base_level=1)
        self.assertEqual(
            cleaned_top,
            "# Subtopic One\n\n## Detail Alpha\n\n### Deep Note",
        )
        # Base level 2 (section already active -> starts at ## and preserves hierarchy).
        cleaned_sec = renderer.clean(raw, ["Thermodynamics"], base_level=2)
        self.assertEqual(
            cleaned_sec,
            "## Subtopic One\n\n### Detail Alpha\n\n#### Deep Note",
        )

        if shutil.which("pandoc"):
            warnings = []
            _, tex = renderer.render_page(
                "# Major\n\n## Minor\n\n### Leaf",
                [],
                warnings,
                base_level=2,
            )
            self.assertIn(r"\subsection{Major}", tex)
            self.assertIn(r"\subsubsection{Minor}", tex)
            self.assertIn(r"\subsubsection*{Leaf}", tex)
            self.assertIn(r"\Needspace{5\baselineskip}", tex)
            self.assertIn(r"\Needspace{4\baselineskip}", tex)

    def test_prose_soft_wrap_joining_preserves_lists_arrows_and_math_lines(self):
        if not shutil.which("pandoc"):
            self.skipTest("Pandoc required")
        raw = "\n".join([
            "more particles",
            "at higher energy",
            "states",
            "",
            "Features:",
            "* first level",
            "* second level",
            "",
            r"Quantum mechanics $\rightarrow E_j = (j + \frac{1}{2})h\nu$",
            r"$\uparrow$",
            "Schrodinger eq.",
            r"$\downarrow$",
            "$h$ is Planck const.",
            "",
            r"$\Delta U = Q - W$",
            r"$\Delta A = Q - W - T\Delta S$",
        ])
        warnings = []
        _, tex = renderer.render_page(raw, [], warnings)
        self.assertIn("more particles at higher energy states", tex)
        self.assertNotIn("more particles\\\\", tex)
        self.assertIn(r"\begin{itemize}", tex)
        # Arrow annotations and consecutive inline equations retain explicit breaks.
        self.assertIn(r"Schrodinger eq.\\", tex)
        self.assertIn(r"\(\Delta U = Q - W\)\\", tex)

    def test_table_clamping_for_longtable_and_tabular(self):
        sample_tabular = (
            "\\begin{tabular}{llll}\n"
            "Col1 & Col2 & Col3 & Col4 \\\\\n"
            "VeryLongCellA & VeryLongCellB & VeryLongCellC & VeryLongCellD \\\\\n"
            "\\end{tabular}"
        )
        clamped_tab = lv_latex.clamp_latex_tables(sample_tabular)
        self.assertIn(r"\adjustbox{max width=\linewidth}", clamped_tab)

        if not shutil.which("pandoc"):
            self.skipTest("Pandoc required")
        wide_html = (
            "<table><thead><tr>"
            + "".join(f"<th>Header{i}</th>" for i in range(1, 7))
            + "</tr></thead><tbody><tr>"
            + "".join("<td>Long descriptive measurement cell value in table</td>" for _ in range(6))
            + "</tr></tbody></table>"
        )
        warnings = []
        _, tex = renderer.render_page(wide_html, [], warnings)
        self.assertIn(r"\setlength{\LTleft}{0pt}\setlength{\LTright}{0pt}", tex)
        self.assertIn(r"\endhead", tex)
        self.assertIn(r"\real{", tex)
        reals = [float(x) for x in __import__("re").findall(r"\\real\{([0-9.]+)\}", tex)]
        self.assertTrue(reals)
        self.assertLessEqual(sum(reals), 0.9605)

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "XeLaTeX and Pandoc required")
    def test_natural_pagination_and_multipage_source_markers(self):
        cache_dir = self.root / "cache_bundle"
        (cache_dir / "input").mkdir(parents=True)
        pages = {}
        outline = {
            "1": {"chapter": "Statistical Mechanics", "section": "Oscillators"},
            "2": {"section": "Partition Function"},
            "3": {"section": "Heat Capacity"},
        }
        for n, text in [
            (1, "Short paragraph on page one.\n\n$$Z = \\sum_j e^{-E_j / k_B T}$$"),
            (2, "Short paragraph on page two continuing the derivation."),
            (3, "Short paragraph on page three finishing the section."),
        ]:
            pages[str(n)] = {"page": n, "raw_markdown": text, "rows": ocria.rows_from_markdown(text), "warnings": []}
        (cache_dir / "review.json").write_text(
            json.dumps({"source": "notes.pdf", "engine": "ocria", "outline": outline, "pages": pages}),
            encoding="utf-8",
        )
        dest = self.root / "natural_out"
        nb.build(None, dest, from_cache=cache_dir, theme="textbook")
        tex = (dest / "notebook.tex").read_text(encoding="utf-8")
        # No unconditional \clearpage between source page 1 -> 2 -> 3.
        s1 = tex.index("% OCRIA START 1")
        s3 = tex.index("% OCRIA END 3")
        self.assertNotIn(r"\clearpage", tex[s1:s3])
        for n in (1, 2, 3):
            self.assertIn(rf"\sourcemarker{{{n}}}", tex)
        with pdfium.PdfDocument(dest / "notebook.pdf") as pdf_doc:
            # 1 TOC page + 1 content page (all 3 short source pages fit together naturally).
            self.assertEqual(len(pdf_doc), 2)
            with nb.closing(pdf_doc[1].get_textpage()) as tp:
                txt = tp.get_text_bounded()
            self.assertRegex(txt, r"Source p(?:age)?\.?\s*1\b")
            self.assertRegex(txt, r"Source p(?:age)?\.?\s*2\b")
            self.assertRegex(txt, r"Source p(?:age)?\.?\s*3\b")

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "XeLaTeX and Pandoc required")
    def test_separated_load_cached_source_render_only_custom_theme_and_overwrite(self):
        # 1. Test E2E bundle layout (book/review.json + source_sha256 + page-*/raw.md + input/*.png)
        e2e = self.root / "e2e_bundle"
        (e2e / "book").mkdir(parents=True)
        (e2e / "input").mkdir(parents=True)
        (e2e / "page-22").mkdir(parents=True)
        pdf_path = self.root/"lecture.pdf"
        self._make_diagram_png(e2e / "input" / "22.png", box=(150, 120, 450, 340))
        with Image.open(e2e/"input/22.png") as diagram, Image.new("RGB",diagram.size,"white") as blank:
            blank.save(pdf_path,save_all=True,append_images=[blank]*20+[diagram.convert("RGB")])
        sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        raw22 = (
            "# <u>Harmonic Oscillator</u>\n\n"
            "<!-- lv-figure: {\"page\":22,\"bbox\":[150,120,450,340],\"kind\":\"drawing\",\"caption\":\"Bond\"} -->\n"
            "![drawing: Bond]\n\n"
            "Energy levels $E_j = (j + 1/2)h\\nu$."
        )
        (e2e / "page-22" / "raw.md").write_text(raw22, encoding="utf-8")
        (e2e / "book" / "review.json").write_text(
            json.dumps({
                "source": str(pdf_path),
                "source_sha256": sha,
                "outline": {"22": {"chapter": "Solids", "section": "Harmonic Oscillator"}},
                "pages": {"22": {"page": 22, "rows": ocria.rows_from_markdown(raw22), "warnings": []}},
            }),
            encoding="utf-8",
        )
        loaded_e2e = nb.load_cached_source(e2e)
        self.assertEqual(list(loaded_e2e.pages), [22])
        self.assertIn(22, loaded_e2e.page_images)
        self.assertIn("raw_markdown", loaded_e2e.pages[22])

        # 2. Test .localvault_cache/<sha>/ocria, Qwen pages/, and export-report.json layouts
        ocria_cache = self.root / "lv_cache" / sha / "ocria" / "1"
        ocria_cache.mkdir(parents=True)
        (ocria_cache / "raw.md").write_text("Cached OCRia page 1", encoding="utf-8")
        (ocria_cache / "page.json").write_text(
            json.dumps({"page": 1, "rows": [{"kind": "text", "value": "Cached OCRia page 1"}]}),
            encoding="utf-8",
        )
        self.assertEqual(list(nb.load_cached_source(ocria_cache.parent.parent).pages), [1])

        qwen_pages = self.root / "lv_cache" / sha / "pages"
        qwen_pages.mkdir(parents=True)
        (qwen_pages / "1-abc123.json").write_text(
            json.dumps({"page": 1, "rows": [{"kind": "text", "value": "Qwen row"}], "warnings": []}),
            encoding="utf-8",
        )
        self.assertEqual(nb.load_cached_source(qwen_pages).engine, "qwen")

        exp_bundle = self.root / "offline_exp"
        exp_bundle.mkdir()
        (exp_bundle / "export-report.json").write_text(json.dumps({"source": "Sheet.pdf"}), encoding="utf-8")
        (exp_bundle / "source-1.md").write_text("Sheet equation $x=1$", encoding="utf-8")
        self.assertEqual(list(nb.load_cached_source(exp_bundle).pages), [1])

        # 3. Build offline with export_template + preview_pages, then customize theme & template with render_only
        out1 = self.root / "out_textbook"
        nb.build(
            None,
            out1,
            from_cache=e2e,
            theme="textbook",
            export_template=True,
            preview_pages="1",
        )
        self.assertTrue((out1 / "notebook.pdf").is_file())
        self.assertTrue((out1 / "theme.yaml").is_file())
        self.assertTrue((out1 / "book.tex.j2").is_file())
        self.assertTrue((out1 / "preview" / "page-1.png").is_file())
        self.assertTrue((out1 / "assets" / "fig-p22-1.png").is_file())
        self.assertFalse((out1 / "assets" / "source-p22.png").exists())
        self.assertFalse((out1 / "ink-22.png").exists())

        # Refuse overwriting existing folder even for offline rendering
        with self.assertRaises(FileExistsError):
            nb.build(None, out1, from_cache=e2e, render_only=True)

        custom_yaml = self.root / "custom_theme.yaml"
        custom_yaml.write_text(
            (out1 / "theme.yaml").read_text(encoding="utf-8") + "\n# CUSTOM_YAML\n",
            encoding="utf-8",
        )
        custom_tpl = self.root / "custom.tex.j2"
        custom_tpl.write_text(
            "% CUSTOM_TEMPLATE_MARKER\n" + (out1 / "book.tex.j2").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        out1 = self.root / "custom_book"
        nb.build(
            None,
            out1,
            from_cache=e2e,
            render_only=True,
            theme_config=custom_yaml,
            template_path=custom_tpl,
        )
        tex1 = (out1 / "notebook.tex").read_text(encoding="utf-8")
        self.assertIn("% CUSTOM_TEMPLATE_MARKER", tex1)

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "XeLaTeX and Pandoc required")
    def test_asset_deduplication_for_multiple_uncertain_figures(self):
        bundle = self.root / "uncertain_bundle"
        (bundle / "input").mkdir(parents=True)
        # Blank page forces both figures to fall back to assets/source-p1.png.
        Image.new("RGB", (300, 400), "white").save(bundle / "input" / "1.png")
        raw = "# Notes\n\n![drawing: Fig A]\n\nMiddle text.\n\n![drawing: Fig B]"
        (bundle / "review.json").write_text(
            json.dumps({
                "source": str(self._make_blank_pdf("blank.pdf", 1)),
                "engine": "ocria",
                "outline": {"1": {"chapter": "Blank", "section": "Diagrams"}},
                "pages": {"1": {"page": 1, "raw_markdown": raw, "rows": ocria.rows_from_markdown(raw), "warnings": []}},
            }),
            encoding="utf-8",
        )
        dest = self.root / "dedup_out"
        nb.build(None, dest, from_cache=bundle)
        assets = list((dest / "assets").iterdir())
        self.assertEqual([p.name for p in assets], ["source-p1.png"])
        tex = (dest / "notebook.tex").read_text(encoding="utf-8")
        self.assertIn(r"\lvfigure{assets/source-p1.png}{Fig A}{1}{1}", tex)
        self.assertIn(r"\lvfigure{assets/source-p1.png}{Fig B}{1}{1}", tex)
        self.assertEqual(tex.count(r"\hypertarget{appendix-p1}"), 1)
        self.assertFalse((dest / "ink-1.png").exists())

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "XeLaTeX and Pandoc required")
    def test_digital_pdf_extraction_and_vector_figure_clip(self):
        # Compile a genuine born-digital PDF with heading, prose, table, and vector plot via xelatex.
        src_dir = self.root / "digital_src"
        src_dir.mkdir()
        digital_tex = src_dir / "digital.tex"
        digital_tex.write_text(
            r"""\documentclass[11pt]{article}
\usepackage{booktabs}
\begin{document}
\section*{Bragg Diffraction Overview}
Coherent X-ray scattering from crystal planes obeys Bragg's law at discrete incident angles across the lattice planes.
\par{\Large\bfseries 731\par}
\vspace{12pt}

\noindent\begin{tabular}{ll}
\toprule
Plane & Spacing \\
\midrule
(111) & 2.34 A \\
(200) & 2.03 A \\
\bottomrule
\end{tabular}

\vspace{16pt}
\noindent\begin{picture}(240,120)
\put(20,20){\line(1,0){180}}
\put(20,20){\line(0,1){90}}
\put(20,25){\line(2,1){140}}
\put(100,6){\makebox(0,0){2-theta (deg)}}
\end{picture}

\noindent Figure 1. Simulated diffraction intensity curve.
\end{document}
""",
            encoding="utf-8",
        )
        subprocess.run(
            ["xelatex", "-no-shell-escape", "-interaction=nonstopmode", "digital.tex"],
            cwd=src_dir,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        digital_pdf = src_dir / "digital.pdf"
        out_dir = self.root / "digital_out"
        subprocess.run([sys.executable, str(Path(nb.__file__).parents[1] / "notebook_pdf.py"),
                        str(digital_pdf), "--engine", "digital", "--output", str(out_dir)],
                       check=True, env={**os.environ, "NOTEBOOK_OUTPUT": str(self.root)})
        self.assertTrue((out_dir / "notebook.pdf").is_file())
        md = (out_dir / "notebook.md").read_text(encoding="utf-8")
        self.assertIn("Bragg", md)
        self.assertIn("731", md)
        self.assertNotRegex(md, r"(?m)^#+\s+731$")
        self.assertTrue(list((out_dir / "assets").glob("fig-p1-*")))
        review = json.loads((out_dir / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(review["ocr_accuracy"], "not measured")
        self.assertIsInstance(review["review_flags_by_source_page"], dict)
        self.assertEqual(review["engine"], "digital")
        self.assertFalse(review["verified"])
        self.assertEqual(review["source_sha256"], hashlib.sha256(digital_pdf.read_bytes()).hexdigest())
        with digital_pdf.open("ab") as changed:
            changed.write(b"%changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            nb.build(None, self.root / "changed", from_cache=out_dir, render_only=True)

    def test_opt_in_ocria_localization_prompt_keeps_default_untouched(self):
        default_spec = ocria.ocria_spec()
        loc_spec = ocria.ocria_spec(localize_figures=True)
        self.assertNotIn("localize_figures", default_spec)
        self.assertTrue(loc_spec["localize_figures"])
        h_def = hashlib.sha256(json.dumps(default_spec, sort_keys=True).encode()).hexdigest()
        h_loc = hashlib.sha256(json.dumps(loc_spec, sort_keys=True).encode()).hexdigest()
        self.assertNotEqual(h_def, h_loc)

        base = "Base OCRia prompt"
        self.assertEqual(ocria.build_ocria_prompt(base, localize_figures=False, page_num=22), base)
        loc_prompt = ocria.build_ocria_prompt(base, localize_figures=True, page_num=22)
        self.assertIn('"page":22', loc_prompt)
        self.assertIn("lv-figure", loc_prompt)

        # Structured localization comments must not pollute rows_from_markdown.
        md = (
            '<!-- lv-figure: {"page":22,"bbox":[100,100,300,200],"kind":"drawing","caption":"O=O"} -->\n'
            "![drawing: O=O]\n\n"
            "$$E = mc^2$$"
        )
        rows = ocria.rows_from_markdown(md)
        self.assertEqual([r["value"] for r in rows], ["![drawing: O=O]", "E = mc^2"])

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "XeLaTeX and Pandoc required")
    def test_cli_from_cache_compact_theme_and_wide_table_compile(self):
        bundle = self.root / "cli_bundle"
        bundle.mkdir()
        wide_tbl = (
            "<table><thead><tr>"
            + "".join(f"<th>Column{i}</th>" for i in range(1, 7))
            + "</tr></thead><tbody><tr>"
            + "".join(f"<td>Measured value {i} with long physical description text</td>" for i in range(1, 7))
            + "</tr></tbody></table>"
        )
        raw1 = f"# Chapter One\n\nIntro prose.\n\n{wide_tbl}"
        raw2 = "Second chapter content flowing compactly."
        (bundle / "review.json").write_text(
            json.dumps({
                "source": "CLI_Test.pdf",
                "engine": "ocria",
                "outline": {
                    "1": {"chapter": "Chapter One", "section": "Tables"},
                    "2": {"chapter": "Chapter Two", "section": "Compact Flow"},
                },
                "pages": {
                    "1": {"page": 1, "raw_markdown": raw1, "rows": ocria.rows_from_markdown(raw1), "warnings": []},
                    "2": {"page": 2, "raw_markdown": raw2, "rows": ocria.rows_from_markdown(raw2), "warnings": []},
                },
            }),
            encoding="utf-8",
        )
        dest = self.root / "cli_out"
        with patch.object(
            sys,
            "argv",
            [
                "localvault_notebook.py",
                "--from-cache",
                str(bundle),
                "--render-only",
                "--theme",
                "compact",
                "--figure-mode",
                "markers",
                "--preview-pages",
                "all",
                "--output",
                str(dest),
            ],
        ):
            with patch.object(ocria, "extract_pages", side_effect=AssertionError), \
                    patch.object(nb, "NotebookClient", side_effect=AssertionError):
                nb.main()
        self.assertTrue((dest / "notebook.pdf").is_file())
        self.assertTrue((dest / "preview" / "page-1.png").is_file())
        review = json.loads((dest / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(review["theme"], "compact")
        self.assertEqual(review["figure_mode"], "markers")
        self.assertTrue(review["render_only"])
        # Compact mode flows chapters without mandatory clearpage (1 or 2 pages total).
        with pdfium.PdfDocument(dest / "notebook.pdf") as pdf_doc:
            self.assertLessEqual(len(pdf_doc), 2)
