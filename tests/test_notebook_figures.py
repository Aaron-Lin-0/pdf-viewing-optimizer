"""Unit and integration tests for coordinate math, figure localization, clipping, and benchmarking."""

from __future__ import annotations

from typing import Optional
import ctypes
from pathlib import Path
import tempfile
import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("pdfplumber", "httpx", "requests", "jinja2", "yaml", "numpy")):
    raise unittest.SkipTest("Optional requirements-notebook.txt unavailable")

import numpy as np
from PIL import Image, ImageDraw
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from notebook_export import localvault_figures as lf


def _add_vector_path(
    page: pdfium.PdfPage,
    segments: list[tuple[str, float, float]],
    *,
    fill_rgba: tuple[int, int, int, int] = (0, 0, 0, 0),
    stroke_rgba: tuple[int, int, int, int] = (0, 0, 0, 255),
    stroke_width: float = 2.0,
    fill_mode: int = 0,
    stroke: int = 1,
) -> None:
    kind, x0, y0 = segments[0]
    assert kind == "move"
    path = pdfium_c.FPDFPageObj_CreateNewPath(float(x0), float(y0))
    for op, x, y in segments[1:]:
        if op == "move":
            pdfium_c.FPDFPath_MoveTo(path, float(x), float(y))
        elif op == "line":
            pdfium_c.FPDFPath_LineTo(path, float(x), float(y))
    pdfium_c.FPDFPath_SetDrawMode(path, int(fill_mode), int(stroke))
    if stroke:
        pdfium_c.FPDFPageObj_SetStrokeColor(path, *stroke_rgba)
        pdfium_c.FPDFPageObj_SetStrokeWidth(path, float(stroke_width))
    if fill_mode:
        pdfium_c.FPDFPageObj_SetFillColor(path, *fill_rgba)
    pdfium_c.FPDFPage_InsertObject(page, path)


def _add_text_obj(
    doc: pdfium.PdfDocument,
    page: pdfium.PdfPage,
    font: object,
    text: str,
    x: float,
    y: float,
    size: float = 12.0,
    *,
    render_mode: Optional[int] = None,
) -> None:
    tobj = pdfium_c.FPDFPageObj_CreateTextObj(doc, font, float(size))
    buf = ctypes.create_string_buffer(text.encode("utf-16-le") + b"\x00\x00")
    pdfium_c.FPDFText_SetText(tobj, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)))
    if render_mode is not None:
        pdfium_c.FPDFTextObj_SetTextRenderMode(tobj, int(render_mode))
    pdfium_c.FPDFPageObj_Transform(tobj, 1.0, 0.0, 0.0, 1.0, float(x), float(y))
    pdfium_c.FPDFPage_InsertObject(page, tobj)


def _build_digital_plot_pdf(
    dest: Path,
    *,
    rotation: int = 0,
    cropbox: Optional[tuple[float, float, float, float]] = None,
) -> Path:
    doc = pdfium.PdfDocument.new()
    try:
        page = doc.new_page(612, 792)
        font = pdfium_c.FPDFText_LoadStandardFont(doc, b"Helvetica")
        # White background rectangle (must be filtered by digital detector).
        _add_vector_path(
            page,
            [("move", 0, 0), ("line", 612, 0), ("line", 612, 792), ("line", 0, 792), ("line", 0, 0)],
            fill_rgba=(255, 255, 255, 255),
            fill_mode=2,
            stroke=0,
        )
        # Decorative top/bottom rules near margin (must be filtered).
        _add_vector_path(page, [("move", 60, 750), ("line", 552, 750)], stroke_width=1.0)
        _add_vector_path(page, [("move", 60, 40), ("line", 552, 40)], stroke_width=1.0)
        # Vector plot axes + curve in middle band.
        _add_vector_path(
            page,
            [
                ("move", 150, 560),
                ("line", 150, 400),
                ("line", 430, 400),
                ("move", 150, 400),
                ("line", 260, 470),
                ("line", 340, 450),
                ("line", 420, 540),
            ],
            stroke_rgba=(10, 40, 140, 255),
            stroke_width=2.5,
        )
        _add_text_obj(doc, page, font, "Synthetic digital physics notes with multiple words.", 72, 680, 12.0)
        _add_text_obj(doc, page, font, "y(t)", 118, 475, 11.0)
        _add_text_obj(doc, page, font, "Time", 275, 382, 11.0)
        _add_text_obj(doc, page, font, "Figure 1. Velocity vs time curve", 150, 356, 11.0)
        if cropbox is not None:
            page.set_cropbox(*cropbox)
        if rotation:
            page.set_rotation(rotation)
        pdfium_c.FPDFPage_GenerateContent(page)
        page.close()
        doc.save(dest)
    finally:
        doc.close()
    return dest


class NotebookFigureTests(unittest.TestCase):
    def test_public_symbols_exported(self):
        expected = [
            "COORD_SYSTEM",
            "FigureMarker",
            "ResolvedFigure",
            "validate_norm_box",
            "pad_norm_box",
            "norm_to_pixel_box",
            "pixel_to_norm_box",
            "page_cropbox",
            "pdf_rect_to_norm",
            "norm_to_pdf_rect",
            "format_figure_marker",
            "extract_figure_markers",
            "validate_and_refine_crop",
            "is_digital_page",
            "detect_digital_figures",
            "export_pdf_clip",
            "resolve_page_figures",
        ]
        for sym in expected:
            self.assertTrue(hasattr(lf, sym), f"Missing public symbol: {sym}")

    def test_coordinate_roundtrip_rotations_and_cropbox_offsets(self):
        cropbox = (40.0, 60.0, 640.0, 860.0)
        sample_pdf = (160.0, 260.0, 400.0, 580.0)
        for rot in (0, 90, 180, 270):
            norm = lf.pdf_rect_to_norm(sample_pdf, cropbox, rotation=rot)
            self.assertIsNotNone(norm)
            back = lf.norm_to_pdf_rect(norm, cropbox, rotation=rot)
            for a, b in zip(sample_pdf, back):
                self.assertAlmostEqual(a, b, places=5, msg=f"Failed roundtrip at rot={rot}")

        # Pixel <-> norm roundtrip + padding clamping.
        px = lf.norm_to_pixel_box((100.0, 200.0, 500.0, 600.0), 1000, 2000, padding_norm=(10.0, 10.0))
        self.assertEqual(px, (90, 380, 510, 1220))
        norm_back = lf.pixel_to_norm_box(px, 1000, 2000)
        for a, b in zip(norm_back, (90.0, 190.0, 510.0, 610.0)):
            self.assertAlmostEqual(a, b, places=4)
        self.assertEqual(lf.pad_norm_box((2.0, 3.0, 998.0, 997.0), 10.0, 10.0), (0.0, 0.0, 1000.0, 1000.0))

    def test_export_pdf_clip_rotations_and_cropbox_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = Image.new("RGB", (600, 800), "white")
            draw = ImageDraw.Draw(img)
            draw.rectangle((70, 90, 230, 250), fill="red")
            draw.rectangle((370, 540, 530, 700), fill="blue")
            base_pdf = root / "base.pdf"
            img.save(base_pdf)

            for rot in (0, 90, 180, 270):
                rot_pdf = root / f"rot_{rot}.pdf"
                with pdfium.PdfDocument(base_pdf) as doc:
                    page = doc[0]
                    mb = page.get_mediabox()
                    w, h = mb[2] - mb[0], mb[3] - mb[1]
                    # Apply a shifted non-zero CropBox + page rotation.
                    page.set_cropbox(mb[0] + 0.05 * w, mb[1] + 0.05 * h, mb[2] - 0.05 * w, mb[3] - 0.05 * h)
                    page.set_rotation(rot)
                    page.close()
                    doc.save(rot_pdf)

                with pdfium.PdfDocument(rot_pdf) as doc:
                    disp_img = lf._render_pdf_page_image(doc, 1, dpi=72)
                    arr = np.asarray(disp_img)
                    red_mask = (arr[:, :, 0] > 200) & (arr[:, :, 1] < 50) & (arr[:, :, 2] < 50)
                    ys, xs = np.where(red_mask)
                    self.assertGreater(xs.size, 100)
                    red_norm = lf.pixel_to_norm_box(
                        (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1),
                        disp_img.width,
                        disp_img.height,
                    )
                    clip_path = root / f"clip_{rot}.pdf"
                    self.assertTrue(lf.export_pdf_clip(doc, 1, red_norm, clip_path, padding_norm=(0.0, 0.0)))
                    with pdfium.PdfDocument(clip_path) as clip_doc:
                        clipped_img = lf._render_pdf_page_image(clip_doc, 1, dpi=72)
                        carr = np.asarray(clipped_img)
                        red_frac = float(((carr[:, :, 0] > 200) & (carr[:, :, 1] < 50)).mean())
                        self.assertGreater(red_frac, 0.95, f"Red target lost at rot={rot}")

    def test_validate_and_refine_crop_edge_cases(self):
        img = Image.new("RGB", (600, 800), "white")
        dr = ImageDraw.Draw(img)
        # Clean figure box at [100..400, 200..400] norm => (60..240, 160..320) px.
        dr.rectangle((70, 170, 230, 310), outline="black", width=4)
        # Adjacent prose stripe at y=145..154 px (norm ~181..193) to verify backoff protection.
        dr.rectangle((60, 146, 260, 154), fill="black")

        # Invalid coordinate inputs.
        for bad in (
            [-5, 10, 100, 100],
            [100, 100, 100, 200],
            [200, 100, 100, 200],
            [0, 0, 1005, 500],
            [0, 0, 5, 5],
            [float("nan"), 10, 100, 100],
            [True, 10, 100, 100],
            [10, 20, 30],
        ):
            box, _, unc, warns = lf.validate_and_refine_crop(img, bad)
            self.assertIsNone(box)
            self.assertTrue(unc)
            self.assertTrue(warns)

        # Blank crop region.
        box, _, unc, warns = lf.validate_and_refine_crop(img, (500.0, 500.0, 800.0, 800.0))
        self.assertIsNone(box)
        self.assertTrue(unc)
        self.assertIn("blank", warns[0].lower())

        # Whole-page crop flagged uncertain.
        box, _, unc, warns = lf.validate_and_refine_crop(img, (10.0, 10.0, 990.0, 990.0))
        self.assertIsNotNone(box)
        self.assertTrue(unc)

        # Tight crop on clean figure clears without invading adjacent prose above.
        box, _, unc, _ = lf.validate_and_refine_crop(img, (112.0, 208.0, 388.0, 392.0))
        self.assertIsNotNone(box)
        self.assertFalse(unc)
        self.assertGreater(box[1], 192.0)

        # Unrecoverably clipped border (ink runs continuously far past max_pad_norm) flags uncertain.
        dr.rectangle((300, 500, 580, 700), fill="black")
        box, _, unc, warns = lf.validate_and_refine_crop(img, (550.0, 650.0, 700.0, 780.0))
        self.assertTrue(unc)
        self.assertTrue(warns)

    def test_extract_and_format_figure_markers(self):
        formatted = lf.format_figure_marker(
            22, (145, 70, 328, 105), "O=O bond diagram", figure_id="p22-f1", confidence=0.92
        )
        md = "\n".join([
            "# Heading",
            formatted,
            "![icon: Video icon]",
            "![plot: Bar chart](lv-fig://23/110,80,360,205)",
            "![drawing: Bad URI](lv-fig://23/not_numbers)",
            "```mermaid\ngraph TD\nA --> B\n```",
            "![circuit: RLC filter]",
        ])
        markers = lf.extract_figure_markers(md, default_page=23)
        self.assertEqual(len(markers), 5)
        self.assertEqual(markers[0].page, 22)
        self.assertEqual(markers[0].marker_id, "p22-f1")
        self.assertEqual(markers[0].bbox, (145.0, 70.0, 328.0, 105.0))
        self.assertTrue(markers[0].has_explicit_box)
        self.assertEqual(markers[1].kind, "plot")
        self.assertEqual(markers[1].bbox, (110.0, 80.0, 360.0, 205.0))
        self.assertTrue(markers[2].has_explicit_box)
        self.assertIsNone(markers[2].bbox)
        self.assertTrue(markers[2].uncertain)
        self.assertTrue(markers[3].is_mermaid)
        self.assertEqual(markers[4].kind, "circuit")

    def test_deduplicated_source_fallback_for_invalid_blank_and_uncertain_crops(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "assets"
            blank_page = Image.new("RGB", (400, 500), "white")
            md = "\n".join([
                '<!-- lv-figure: {"page":2,"bbox":[900,100,200,400],"caption":"Inverted"} -->',
                "![drawing: Inverted]",
                '<!-- lv-figure: {"page":2,"bbox":[50,50,250,250],"caption":"Blank region"} -->',
                "![drawing: Blank region]",
                "![drawing: Unboxed on blank page]",
            ])
            markers = lf.extract_figure_markers(md, default_page=2)
            resolved, warns = lf.resolve_page_figures(2, markers, assets, page_image=blank_page, mode="auto")
            self.assertEqual(len(resolved), 3)
            self.assertTrue(warns)
            for item in resolved:
                self.assertTrue(item.uncertain)
                self.assertEqual(item.asset_type, "full_page_fallback")
                self.assertEqual(item.asset_rel, "assets/source-p2.png")
            # Deduplicated: exactly one source-p2.png written.
            self.assertEqual([p.name for p in assets.iterdir()], ["source-p2.png"])

            # Appendix mode also deduplicates to one source-p2.png.
            assets_app = Path(tmp) / "assets_app"
            res_app, _ = lf.resolve_page_figures(2, markers, assets_app, page_image=blank_page, mode="appendix")
            self.assertEqual(len(res_app), 3)
            self.assertEqual([p.name for p in assets_app.iterdir()], ["source-p2.png"])

    def test_multiple_and_side_by_side_scanned_figures_and_distractor_rejection(self):
        img = Image.new("RGB", (1000, 1300), "white")
        dr = ImageDraw.Draw(img)

        def draw_plot(x0: int, y0: int, w: int, h: int) -> None:
            # L-axes + 4 bars
            dr.line((x0, y0, x0, y0 + h), fill="black", width=4)
            dr.line((x0, y0 + h, x0 + w, y0 + h), fill="black", width=4)
            for k in range(4):
                bx = x0 + 30 + k * (w // 5)
                bh = h - 20 - k * 25
                dr.line((bx, y0 + h, bx, y0 + h - bh), fill="black", width=4)

        # Two side-by-side plots at top (y=120..280)
        draw_plot(110, 120, 240, 150)
        draw_plot(520, 120, 240, 150)
        # Underlined heading + boxed equation distractor in middle (y=460..660)
        dr.line((100, 500, 420, 500), fill="black", width=3)  # underline
        dr.rectangle((120, 560, 480, 640), outline="black", width=4)  # boxed eq frame
        dr.rectangle((160, 588, 220, 612), outline="black", width=2)
        # Bottom plot (y=920..1120)
        draw_plot(150, 920, 280, 180)

        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "assets"
            # Case A: 3 distinct markers -> 3 distinct crops in reading order (left, right, bottom).
            md_three = "\n".join([
                "![plot: Top left chart]",
                "![plot: Top right chart]",
                "## Middle heading",
                "$$E = mc^2$$",
                "![plot: Bottom curve]",
            ])
            res3, _ = lf.resolve_page_figures(
                1, lf.extract_figure_markers(md_three, 1), assets, page_image=img, mode="deterministic"
            )
            self.assertEqual(len(res3), 3)
            self.assertTrue(all(r.asset_type == "png_crop" and not r.uncertain for r in res3))
            self.assertLess(res3[0].bbox[0], res3[1].bbox[0])
            self.assertLess(res3[1].bbox[3], res3[2].bbox[1])

            # Case B: 1 marker for the two side-by-side top plots + 1 for bottom -> merges top pair!
            md_two = "\n".join([
                "![drawing: Side-by-side pair]",
                "\n" * 12,
                "![plot: Bottom curve]",
            ])
            assets_b = Path(tmp) / "assets_b"
            res2, _ = lf.resolve_page_figures(
                1, lf.extract_figure_markers(md_two, 1), assets_b, page_image=img, mode="deterministic"
            )
            self.assertEqual(len(res2), 2)
            self.assertFalse(res2[0].uncertain)
            self.assertLess(res2[0].bbox[0], 150.0)
            self.assertGreater(res2[0].bbox[2], 700.0)

    def test_auto_does_not_trust_a_selectable_header_over_ink_or_a_scan(self):
        import pymupdf
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"mixed.pdf"
            with pymupdf.open() as doc:
                for kind in ("native","annotation","paths","raster","hidden","table"):
                    page = doc.new_page(width=500,height=700)
                    page.insert_text((40,40),"A selectable heading and some words")
                    if kind == "annotation":
                        page.add_ink_annot([[(40,200),(90,230),(160,190)]])
                    if kind == "paths":
                        page.draw_polyline([(50+5*i,180+(i%3)*6) for i in range(25)])
                        page.set_rotation(90)
                    if kind == "raster":
                        pix = pymupdf.Pixmap(pymupdf.csRGB, (0,0,100,100), False)
                        pix.clear_with(128)
                        for y in (150,350):
                            page.insert_image((50,y,300,y+200),pixmap=pix,keep_proportion=False)
                    if kind == "hidden":
                        page.insert_text((40,150),"Unreliable invisible OCR",render_mode=3)
                    if kind == "table":
                        for y in range(150,500,20):
                            page.draw_line((40,y),(460,y))
                doc.save(path)
            with pdfium.PdfDocument(path) as pdf, pymupdf.open(path) as source:
                for i, expected in enumerate((False,True,True,True,True,False)):
                    pg = pdf[i]
                    try:
                        self.assertTrue(lf.is_digital_page(pg))
                        self.assertEqual(bool(lf.auto_ocr_reason(pg,source[i],doc=pdf)),expected,i)
                    finally:
                        pg.close()

    def test_digital_pdf_clustering_vector_clip_rotations_and_handwriting_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Digital PDF at 0/90/180/270 rotations.
            for rot in (0, 90, 180, 270):
                pdf_path = _build_digital_plot_pdf(root / f"dig_{rot}.pdf", rotation=rot)
                with pdfium.PdfDocument(pdf_path) as doc:
                    page = doc[0]
                    try:
                        self.assertTrue(lf.is_digital_page(page))
                    finally:
                        page.close()
                    figs = lf.detect_digital_figures(doc, 1)
                    self.assertEqual(len(figs), 1, f"Expected 1 digital figure at rot={rot}")
                    self.assertIn("Figure 1", figs[0]["caption"])

                    markers = [
                        lf.FigureMarker(page=1, caption=figs[0]["caption"], kind="figure", bbox=figs[0]["bbox"], has_explicit_box=True, confidence=0.92)
                    ]
                    res, _ = lf.resolve_page_figures(1, markers, root / f"assets_{rot}", pdf_doc=doc, mode="auto")
                    self.assertEqual(len(res), 1)
                    self.assertEqual(res[0].asset_type, "pdf_clip")
                    self.assertTrue((root / f"assets_{rot}" / "fig-p1-1.pdf").is_file())

            # 2. Handwritten vector PATH PDF (text_len=0, thousands of strokes) -> MUST NOT be digital.
            hw_pdf = root / "handwriting_paths.pdf"
            hw_doc = pdfium.PdfDocument.new()
            try:
                pg = hw_doc.new_page(612, 792)
                for i in range(1200):
                    x = 50.0 + (i % 50) * 10.0
                    y = 700.0 - (i // 50) * 20.0
                    _add_vector_path(pg, [("move", x, y), ("line", x + 6.0, y + 8.0)], stroke_width=1.0)
                pdfium_c.FPDFPage_GenerateContent(pg)
                pg.close()
                hw_doc.save(hw_pdf)
            finally:
                hw_doc.close()
            with pdfium.PdfDocument(hw_pdf) as doc:
                pg = doc[0]
                try:
                    self.assertFalse(lf.is_digital_page(pg))
                finally:
                    pg.close()

            # 3. Scanned full-page bitmap + invisible OCR text (render mode 3) -> MUST NOT be digital.
            scan_pdf = root / "scan_invisible_ocr.pdf"
            scan_img = Image.new("RGB", (600, 800), "white")
            ImageDraw.Draw(scan_img).line((100, 200, 300, 200), fill="black", width=4)
            scan_img.save(scan_pdf)
            with pdfium.PdfDocument(scan_pdf) as doc:
                pg = doc[0]
                font = pdfium_c.FPDFText_LoadStandardFont(doc, b"Helvetica")
                _add_text_obj(doc, pg, font, "Invisible Adobe OCR text layer across scanned page.", 60, 700, 12.0, render_mode=3)
                pdfium_c.FPDFPage_GenerateContent(pg)
                pg.close()
                scan_ocr_pdf = root / "scan_ocr_saved.pdf"
                doc.save(scan_ocr_pdf)
            with pdfium.PdfDocument(scan_ocr_pdf) as doc:
                pg = doc[0]
                try:
                    self.assertFalse(lf.is_digital_page(pg))
                finally:
                    pg.close()
