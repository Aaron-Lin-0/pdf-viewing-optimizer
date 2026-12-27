"""Generated PDF pixels only. No model or personal notebook required."""

from contextlib import ExitStack
from importlib.util import find_spec
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if not all(find_spec(m) for m in ("pdfplumber", "httpx", "numpy", "cv2", "pymupdf")):
    raise unittest.SkipTest("Optional notebook dependencies unavailable")

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from notebook_export import localvault_figures as figures, page_rasters as rasters
from notebook_export.localvault_utils import compute_content_hash


class RasterTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = self.root / "input.pdf"
        pages = [Image.new("RGB", (96, 140), c) for c in ("blue", "red", "green", "yellow")]
        pages[0].save(self.source, save_all=True, append_images=pages[1:])
        self.digest = compute_content_hash(self.source)
        self.doc = self.stack.enter_context(pdfium.PdfDocument(self.source))

    def cache(self, runtime="version", digest=None):
        work = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=self.root)))
        with patch.object(rasters, "renderer_id", return_value=runtime):
            return rasters.RasterCache.open(self.root, work, digest or self.digest, self.doc, self.stack)

    def test_only_committed_source_bound_rasters_reused(self):
        cache = self.cache()
        key = cache.key(1, "coverage")
        with cache.image(self.doc, 1, "coverage") as image:
            pixels = image.tobytes()
        self.assertIsNone(self.cache().read(key))
        cache.commit()
        warm = self.cache()
        with patch.object(rasters, "produce", side_effect=AssertionError("miss")):
            with warm.image(self.doc, 1, "coverage") as image:
                self.assertEqual(image.tobytes(), pixels)
        for k in (
            warm.key(1, "figure"),
            warm.key(2, "coverage"),
            self.cache("updated").key(1, "coverage"),
            self.cache(digest="f" * 64).key(1, "coverage"),
        ):
            self.assertIsNone(warm.read(k))
        with warm.db:
            warm.db.execute("UPDATE rgb SET pixels=?", (b"bad",))
        with warm.image(self.doc, 1, "coverage") as image:
            self.assertEqual(image.tobytes(), pixels)
        warm.commit()
        with warm.read(key) as image:
            self.assertEqual(image.tobytes(), pixels)

    def test_worker_failure_falls_back_to_source(self):
        from concurrent.futures import Future

        cache = self.cache()
        failed = Future()
        failed.set_exception(RuntimeError("worker unavailable"))
        cache.futures[1, "figure"] = failed
        with cache.image(self.doc, 1, "figure") as first:
            self.assertEqual(first.info["notebook_page"], (0, False))
            original = first.tobytes()
        cache.commit()
        with self.cache().image(self.doc, 1, "figure") as warm:
            self.assertEqual(warm.info["notebook_page"], (0, False))
            self.assertEqual(warm.tobytes(), original)

    def test_unknown_runtime_forms_and_unwritable_cache_bypass(self):
        self.assertIsNone(self.cache(None))
        with patch.object(self.doc, "get_formtype", return_value=1):
            self.assertIsNone(self.cache())
        with patch.object(rasters, "renderer_id", return_value="ok"):
            self.assertIsNone(
                rasters.RasterCache.open(self.source, self.root, self.digest, self.doc, self.stack)
            )

    def test_corrupt_and_oversize_payloads_rejected(self):
        with Image.new("RGB", (50, 60), "red") as image:
            data = rasters.pack(image)
        for invalid in (data[:-1], data + b"junk", b"\xff" * 8 + data[8:], b"\0\0\0\1" * 2 + data[8:]):
            with self.assertRaises(ValueError):
                rasters.unpack(invalid)

    def test_worker_pixel_parity_and_no_warm_workers(self):
        cache = self.cache()
        pages = {n: {"raw_markdown": "![drawing: sample]"} for n in range(1, 5)}
        with patch.object(os, "cpu_count", return_value=4):
            cache.prefetch(self.stack, (self.source, self.digest), pages, "fast", {})
            self.assertIsNotNone(cache.pool)
            for n in pages:
                cache.advance()
                for kind in ("figure", "coverage"):
                    with (
                        rasters.produce(self.doc, n, kind) as expected,
                        patch.object(rasters, "produce", side_effect=AssertionError("worker failed")),
                        cache.image(self.doc, n, kind) as actual,
                    ):
                        self.assertEqual((actual.size, actual.tobytes()), (expected.size, expected.tobytes()))
            cache.stop()
            cache.commit()
            warm = self.cache()
            warm.prefetch(self.stack, (self.source, self.digest), pages, "fast", {})
            self.assertIsNone(warm.pool)
            with patch.object(rasters.config, "check_cancelled", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    warm.image(self.doc, 1, "coverage")

    def test_one_mask_per_page_and_equivalent_grid_suppression(self):
        with Image.new("RGB", (420, 600), "white") as image:
            draw = ImageDraw.Draw(image)
            draw.line((0, 77, 419, 77), fill=(180, 180, 180), width=2)
            draw.line((150, 0, 150, 599), fill=(180, 180, 180), width=3)
            draw.rectangle((50, 30, 250, 231), outline="black", width=6)
            ref = figures._ink_mask(image, suppress_grid=False)
            gray = np.asarray(image.convert("L"))
            rows = (ref.mean(axis=1) > 0.55) & (np.median(gray, axis=1) > 155)
            cols = (ref.mean(axis=0) > 0.55) & (np.median(gray, axis=0) > 155)
            ref[rows, :] &= gray[rows, :] < 115
            ref[:, cols] &= gray[:, cols] < 115
            np.testing.assert_array_equal(ref, figures._ink_mask(image))
            markers = figures.extract_figure_markers("![drawing: A]\n\n![drawing: B]", 1)
            with patch.object(figures, "_ink_mask", wraps=figures._ink_mask) as mask:
                figures.resolve_page_figures(
                    1,
                    markers,
                    self.root / "assets",
                    page_image=image,
                    overrides={"p1-f1": {"bbox": [45, 35, 660, 480]}, "p1-f2": {"bbox": [60, 40, 300, 330]}},
                )
                self.assertEqual(mask.call_count, 1)

    def test_cache_evicts_and_skips_changed_staged_bytes(self):
        with Image.new("RGB", (80, 100), "green") as tile:
            size = len(rasters.pack(tile))
        for n in range(1, 4):
            cache = self.cache()
            with patch.object(rasters, "produce", return_value=Image.new("RGB", (80, 100), "green")):
                cache.image(self.doc, n, "coverage").close()
            if n == 3:
                cache.pending[0][2].write_bytes(b"modified")
            with patch.object(rasters, "MAX_BYTES", size * 2):
                cache.commit()
        self.assertIsNone(cache.read(cache.key(1, "coverage")))
        self.assertIsNone(cache.read(cache.key(3, "coverage")))
        with cache.read(cache.key(2, "coverage")) as saved:
            self.assertEqual(saved.size, (80, 100))
