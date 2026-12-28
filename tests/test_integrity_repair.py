"""Pure-Python regression tests for data integrity repairs.

Uses only synthetic fixtures and stdlib mocks (optional PDF/CV modules are
stubbed locally inside test helpers so these run under base Python).
"""
from __future__ import annotations

import builtins
import ctypes
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

from PIL import Image


_MOD_CACHE = None
_ADDED_STUBS: list[str] = []


def _ensure_optional_stubs() -> None:
    """Provide minimal in-memory import stubs only for optional PDF/CV libs that are absent."""
    for name in ("pypdfium2", "pypdfium2.raw", "pdfplumber", "pymupdf", "cv2", "pypdf"):
        if name not in sys.modules:
            root_pkg = name.split(".", 1)[0]
            if root_pkg not in sys.modules and importlib.util.find_spec(root_pkg) is not None:
                continue
            mod = types.ModuleType(name)
            if name == "pypdfium2":
                mod.PdfDocument = object
            elif name == "pypdf":
                mod.PdfReader = object
                mod.PdfWriter = object
                generic = types.ModuleType("pypdf.generic")
                generic.ArrayObject = list
                generic.DictionaryObject = dict
                generic.NameObject = str
                generic.NumberObject = int
                generic.FloatObject = float
                generic.IndirectObject = object
                generic.StreamObject = dict
                generic.DecodedStreamObject = dict
                generic.EncodedStreamObject = dict
                generic.ContentStream = object
                generic.TextStringObject = str
                generic.ByteStringObject = bytes
                generic.BooleanObject = bool
                generic.NullObject = type(None)
                mod.generic = generic
                sys.modules["pypdf.generic"] = generic
                _ADDED_STUBS.append("pypdf.generic")
            sys.modules[name] = mod
            _ADDED_STUBS.append(name)


def _load_modules():
    global _MOD_CACHE
    if _MOD_CACHE is None:
        _ensure_optional_stubs()
        figs = importlib.import_module("notebook_export.localvault_figures")
        nb = importlib.import_module("notebook_export.localvault_notebook")
        bench = importlib.import_module("notebook_export.localvault_ocria_benchmark")
        utils = importlib.import_module("notebook_export.localvault_utils")
        matched = importlib.import_module("tools.ocria_matched")
        _MOD_CACHE = (figs, nb, bench, utils, matched)
    return _MOD_CACHE


def tearDownModule():
    for name in reversed(_ADDED_STUBS):
        sys.modules.pop(name, None)
    _ADDED_STUBS.clear()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_rows(rows: list[dict]) -> str:
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class BenchmarkIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.figs, cls.nb, cls.bench, cls.utils, cls.matched = _load_modules()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = {
            "_plan_sha256": "p" * 64,
            "identity": {"sources": {"doc": "s" * 64}},
            "batches": [{"order": ["A"], "items": [{"page": "doc-p1"}]}],
        }

    def test_ocria_matched_rejects_torn_and_malformed_result_json(self):
        folder = self.root / "doc-p1-A"
        folder.mkdir()
        result_path = folder / "result.json"

        result_path.write_text("{torn", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Corrupt or unreadable"):
            self.matched.pending(self.root, self.plan)

        result_path.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid result object"):
            self.matched.pending(self.root, self.plan)

        result_path.write_text(json.dumps({"label": "doc-p1", "arm": "A", "files": []}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "files"):
            self.matched.pending(self.root, self.plan)

        result_path.write_text(
            json.dumps({"label": "doc-p1", "arm": "A", "files": {"../evil": "a" * 64}}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Unexpected artifact"):
            self.matched.pending(self.root, self.plan)

        result_path.write_text(
            json.dumps({"label": "doc-p1", "arm": "A", "files": {"raw.md": "not-a-sha"}}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Invalid checksum"):
            self.matched.pending(self.root, self.plan)

    def test_ocria_matched_rejects_unrecorded_or_mismatched_artifacts_and_rows(self):
        folder = self.root / "doc-p1-A"
        folder.mkdir()
        raw = "$$x=-5$$\n"
        raw_path = folder / "raw.md"
        raw_path.write_bytes(raw.encode("utf-8"))
        raw_sha = _sha256_text(raw)
        result_path = folder / "result.json"

        # Unrecorded raw.md alongside files={}
        result_path.write_text(
            json.dumps({"label": "doc-p1", "arm": "A", "status": "failed", "files": {}}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Unrecorded artifact"):
            self.matched.pending(self.root, self.plan)

        # awaiting source grading without raw.md
        raw_path.unlink()
        result_path.write_text(
            json.dumps({"label": "doc-p1", "arm": "A", "status": "awaiting source grading", "files": {}}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "without raw.md"):
            self.matched.pending(self.root, self.plan)

        # Tampered rows / rows_sha256 / raw_sha256 / schema_version / plan_sha256 / source_sha256
        raw_path.write_bytes(raw.encode("utf-8"))
        base = {
            "label": "doc-p1",
            "arm": "A",
            "status": "awaiting source grading",
            "files": {"raw.md": raw_sha},
            "schema_version": 1,
            "plan_sha256": "p" * 64,
            "source_sha256": "s" * 64,
            "raw_sha256": raw_sha,
            "rows_sha256": _sha256_rows(self.bench.rows_from_markdown(raw)),
        }
        result_path.write_text(json.dumps(base), encoding="utf-8")
        self.assertEqual(self.matched.pending(self.root, self.plan), [])

        for field, bad_val, pattern in (
            ("schema_version", 99, "schema_version"),
            ("plan_sha256", "0" * 64, "Plan digest mismatch"),
            ("source_sha256", "0" * 64, "Source digest mismatch"),
            ("raw_sha256", "0" * 64, "raw_sha256 mismatch"),
            ("rows", [{"kind": "math", "value": "x=+5"}], "Derived rows disagree"),
            ("rows_sha256", "0" * 64, "rows_sha256 disagrees"),
        ):
            bad = dict(base, **{field: bad_val})
            result_path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, pattern):
                self.matched.pending(self.root, self.plan)

        # Older legitimate v1 record without optional fields still accepted.
        legacy = {"label": "doc-p1", "arm": "A", "status": "awaiting source grading", "files": {"raw.md": raw_sha}}
        result_path.write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual(self.matched.pending(self.root, self.plan), [])

    def test_ocria_matched_save_is_exclusive_and_request_records_hashes(self):
        target = self.root / "out.json"
        self.matched.save(target, {"ok": True})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})
        with self.assertRaises(FileExistsError):
            self.matched.save(target, {"ok": False})

        png = self.root / "input.png"
        Image.new("RGB", (8, 8), "white").save(png)

        def fake_transcribe(session, url, image, prompt, folder, **kwargs):
            (folder / "raw.md").write_bytes(b"$$a=1$$")
            (folder / "response.json").write_text("{}", encoding="utf-8")
            return self.bench.rows_from_markdown("$$a=1$$"), {"tokens": 3}, 0.1

        with patch.object(self.bench, "transcribe", side_effect=fake_transcribe):
            status = self.matched.request(self.root, "doc-p1", "A", png, "prompt", "mock", "sess-1")
        self.assertEqual(status, "awaiting source grading")
        record = self.matched.read(self.root / "doc-p1-A" / "result.json")
        self.assertEqual(record["schema_version"], 1)
        self.assertEqual(record["raw_sha256"], _sha256_text("$$a=1$$"))
        self.assertEqual(record["rows_sha256"], _sha256_rows(self.bench.rows_from_markdown("$$a=1$$")))

        # Invalid UTF-8 in raw.md must fail cleanly instead of crashing finally block.
        def bad_utf8(session, url, image, prompt, folder, **kwargs):
            (folder / "raw.md").write_bytes(b"\xff\xfe")
            return [], {}, 0.1

        with patch.object(self.bench, "transcribe", side_effect=bad_utf8):
            status2 = self.matched.request(self.root, "doc-p2", "A", png, "prompt", "mock", "sess-1")
        self.assertEqual(status2, "failed")
        rec2 = self.matched.read(self.root / "doc-p2-A" / "result.json")
        self.assertIn("utf-8", rec2["error"].lower())

    def test_cached_page_rejects_corrupt_mismatched_and_quarantines_non_destructively(self):
        source_sha = "a" * 64
        spec_hash = "1" * 64
        folder = self.root / source_sha / "ocria" / ("profile-" + spec_hash[:16]) / "1"
        folder.mkdir(parents=True)
        raw = "$$x=-5$$"
        raw_sha = _sha256_text(raw)
        rows = self.bench.rows_from_markdown(raw)
        (folder / "raw.md").write_bytes(raw.encode("utf-8"))

        valid = {"page": 1, "spec_hash": spec_hash, "source_sha256": source_sha, "raw_sha256": raw_sha, "rows": rows}
        (folder / "page.json").write_text(json.dumps(valid), encoding="utf-8")
        hit = self.bench.cached_page(folder, spec_hash, 1)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["rows"], rows)

        # Tampered rows with matching raw_sha256 must be rejected and NOT deleted.
        tampered = dict(valid, rows=[{"kind": "math", "value": "x=+5"}])
        (folder / "page.json").write_text(json.dumps(tampered), encoding="utf-8")
        with patch("builtins.print"):
            self.assertIsNone(self.bench.cached_page(folder, spec_hash, 1))
        self.assertTrue((folder / "page.json").is_file())

        # Torn JSON rejected with warning and preserved.
        (folder / "page.json").write_text("{bad", encoding="utf-8")
        with patch("builtins.print") as out:
            self.assertIsNone(self.bench.cached_page(folder, spec_hash, 1))
        self.assertTrue(any("corrupt" in str(c).lower() for c in out.call_args_list))
        self.assertTrue((folder / "page.json").is_file())

        # Non-destructive quarantine moves corrupt file and saves reason.
        with patch("builtins.print"):
            quarantined = self.bench._quarantine_corrupt_checkpoint(folder, "torn JSON")
        self.assertIsNotNone(quarantined)
        self.assertTrue(quarantined.is_file())
        self.assertEqual(quarantined.read_text(encoding="utf-8"), "{bad")
        self.assertIn("torn JSON", (quarantined.parent / "reason.txt").read_text(encoding="utf-8"))
        self.assertFalse((folder / "page.json").exists())

        # source_sha256 mismatch rejected.
        (folder / "page.json").write_text(json.dumps(dict(valid, source_sha256="b" * 64)), encoding="utf-8")
        with patch("builtins.print"):
            self.assertIsNone(self.bench.cached_page(folder, spec_hash, 1))

        # Unclosed math in raw.md rejected even if hash & rows match.
        unclosed = "$$x=-"
        (folder / "raw.md").write_bytes(unclosed.encode("utf-8"))
        (folder / "page.json").write_text(
            json.dumps({
                "page": 1,
                "spec_hash": spec_hash,
                "source_sha256": source_sha,
                "raw_sha256": _sha256_text(unclosed),
                "rows": self.bench.rows_from_markdown(unclosed),
            }),
            encoding="utf-8",
        )
        with patch("builtins.print"):
            self.assertIsNone(self.bench.cached_page(folder, spec_hash, 1))

    def test_load_cached_source_profiled_and_legacy_validation(self):
        source_sha = "a" * 64
        spec_hash = "2" * 64
        profile = self.root / source_sha / "ocria" / ("profile-" + spec_hash[:16])
        pdir = profile / "1"
        pdir.mkdir(parents=True)
        raw = "$$y=3$$"
        (pdir / "raw.md").write_bytes(raw.encode("utf-8"))

        # Tampered rows in profiled checkpoint rejected.
        (pdir / "page.json").write_text(
            json.dumps({
                "page": 1,
                "spec_hash": spec_hash,
                "source_sha256": source_sha,
                "raw_sha256": _sha256_text(raw),
                "rows": [{"kind": "math", "value": "y=999"}],
            }),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "derived rows disagree"):
            self.nb.load_cached_source(profile, engine="ocria")

        # Wrong source_sha256 rejected.
        (pdir / "page.json").write_text(
            json.dumps({
                "page": 1,
                "spec_hash": spec_hash,
                "source_sha256": "c" * 64,
                "raw_sha256": _sha256_text(raw),
                "rows": self.bench.rows_from_markdown(raw),
            }),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "source_sha256"):
            self.nb.load_cached_source(profile, engine="ocria")

        # Legacy flat cache with corrupt page.json must fail clearly, not silently ignore metadata.
        legacy_dir = self.root / "legacy" / "1"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "raw.md").write_bytes(b"Plain line")
        (legacy_dir / "page.json").write_text("{corrupt", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Corrupt OCRia checkpoint"):
            self.nb.load_cached_source(legacy_dir.parent, engine="ocria")

        # Legitimate legacy flat cache without raw_sha256 still loads.
        (legacy_dir / "page.json").write_text(
            json.dumps({"page": 1, "rows": [{"kind": "text", "value": "Plain line"}]}),
            encoding="utf-8",
        )
        loaded = self.nb.load_cached_source(legacy_dir.parent, engine="ocria")
        self.assertEqual(loaded.pages[1]["raw_markdown"], "Plain line")

    def test_run_optimization_plan_atomic_and_torn_resume(self):
        tools_dir = str(Path(__file__).resolve().parents[1] / "tools")
        use_fakes = "pypdf" in _ADDED_STUBS or ("pypdf" not in sys.modules and importlib.util.find_spec("pypdf") is None)
        fake_co = types.ModuleType("compare_optimizers")
        fake_co.commands = fake_co.independent_checks = fake_co.load_config = fake_co.run_process = lambda *a, **k: None
        fake_nav = types.ModuleType("navigation")
        fake_nav.reader_for = fake_nav.validate_input = lambda *a, **k: None
        fake_vc = types.ModuleType("viewing_copy")
        fake_vc.filehash = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
        fakes = {"compare_optimizers": fake_co, "navigation": fake_nav, "viewing_copy": fake_vc} if use_fakes else {}
        with (
            patch.dict(sys.modules, fakes),
            patch.object(sys, "path", [tools_dir, *sys.path]),
        ):
            if use_fakes:
                sys.modules.pop("run_optimization_plan", None)
            try:
                rop = importlib.import_module("run_optimization_plan")
                out = self.root / "plan_out"
                out.mkdir()
                rop.write_report(out, {"schema": 1, "status": "complete", "candidates": []})
                saved = json.loads((out / "result.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["status"], "complete")
                with self.assertRaisesRegex(RuntimeError, "schema or source identity"):
                    rop.validate_completed_result(out, {"schema": 2, "source_sha256": "a" * 64}, "a" * 64, [])
                with self.assertRaisesRegex(RuntimeError, "schema or source identity"):
                    rop.validate_completed_result(out, {"schema": 1, "source_sha256": "b" * 64}, "a" * 64, [])
                # Torn result.json and torn context.json must fail cleanly on resume.
                src = self.root / "doc.pdf"
                src.write_bytes(b"%PDF-1.4\n")
                plan_path = self.root / "plan.json"
                plan_path.write_text("{}", encoding="utf-8")
                (out / "context.json").write_text("{torn", encoding="utf-8")
                args = types.SimpleNamespace(
                    pdf=src,
                    plan=plan_path,
                    output=out,
                    tools_config=None,
                    timeout=1,
                    verification_timeout=1,
                    max_output_bytes=100,
                    resume=True,
                )
                with patch.object(rop, "verify_plan", return_value=("a" * 64, [])):
                    with self.assertRaisesRegex(ValueError, "Corrupt or unreadable resume context.json"):
                        rop.execute(args)
                    expected_ctx = {
                        "schema": 1,
                        "source_sha256": "a" * 64,
                        "plan_sha256": rop.filehash(plan_path),
                        "config_sha256": None,
                        "selected": [],
                        "timeout": 1,
                        "verification_timeout": 1,
                        "max_output_bytes": 100,
                        "runner_sha256": rop.filehash(Path(rop.__file__).resolve()),
                    }
                    (out / "context.json").write_text(json.dumps(expected_ctx), encoding="utf-8")
                    (out / "result.json").write_text("{torn", encoding="utf-8")
                    with self.assertRaisesRegex(RuntimeError, "Corrupt or torn result.json"):
                        rop.execute(args)
            finally:
                if use_fakes:
                    sys.modules.pop("run_optimization_plan", None)


class ReviewBundleReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.figs, cls.nb, cls.bench, cls.utils, cls.matched = _load_modules()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _write_review(self, data: dict) -> Path:
        path = self.root / "review.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_rejects_torn_review_and_header_mismatch(self):
        (self.root / "review.json").write_text("{torn", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Corrupt or unreadable"):
            self.nb._load_review_bundle(self.root)

        self._write_review({"sha256": "a" * 64, "source_sha256": "b" * 64, "pages": {"1": {}}})
        with self.assertRaisesRegex(ValueError, "sha256 != source_sha256"):
            self.nb._load_review_bundle(self.root)

        self._write_review({"pages": {"bad": {}}})
        with self.assertRaisesRegex(ValueError, "Invalid page key"):
            self.nb._load_review_bundle(self.root)

    def test_direct_load_review_bundle_rejects_digest_and_rows_disagreement(self):
        raw = "$$x=-5$$\nline"
        review_path = self._write_review({
            "engine": "ocria",
            "pages": {
                "1": {
                    "page": 1,
                    "raw_markdown": raw,
                    "raw_sha256": _sha256_text("$$x=+5$$\nline"),
                    "rows": self.bench.rows_from_markdown(raw),
                }
            },
        })
        original_bytes = review_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.nb._load_review_bundle(self.root)
        # Source file retained untouched.
        self.assertEqual(review_path.read_bytes(), original_bytes)

        # Matching raw_sha256 but tampered derived rows must be rejected.
        self._write_review({
            "engine": "ocria",
            "pages": {
                "1": {
                    "page": 1,
                    "raw_markdown": raw,
                    "raw_sha256": _sha256_text(raw),
                    "rows": [{"kind": "math", "value": "x=+5"}, {"kind": "text", "value": "line"}],
                }
            },
        })
        with self.assertRaisesRegex(ValueError, "derived rows disagree"):
            self.nb._load_review_bundle(self.root)

        # Malformed raw_sha256 format rejected.
        self._write_review({
            "engine": "ocria",
            "pages": {"1": {"page": 1, "raw_markdown": raw, "raw_sha256": "xyz"}},
        })
        with self.assertRaisesRegex(ValueError, "invalid raw_sha256"):
            self.nb._load_review_bundle(self.root)

    def test_accepts_legacy_crlf_missing_sha_qwen_digital_and_migrates_legacy_caption_math(self):
        # 1. Older Windows CRLF hash with LF stored text.
        raw_lf = "x=-5\nline"
        self._write_review({
            "engine": "ocria",
            "pages": {
                "1": {
                    "page": 1,
                    "raw_markdown": raw_lf,
                    "raw_sha256": _sha256_text(raw_lf.replace("\n", "\r\n")),
                }
            },
        })
        loaded = self.nb._load_review_bundle(self.root)
        self.assertEqual(loaded.pages[1]["raw_markdown"], "x=-5\r\nline")
        self.assertEqual(loaded.pages[1]["raw_provenance"], "verified")

        # 2. Older bundle without raw_sha256 marks provenance unavailable.
        self._write_review({"engine": "ocria", "pages": {"1": {"page": 1, "raw_markdown": "$$a=1$$"}}})
        loaded_old = self.nb._load_review_bundle(self.root)
        self.assertEqual(loaded_old.pages[1]["raw_provenance"], "unavailable")
        self.assertEqual(loaded_old.pages[1]["rows"], [{"kind": "math", "value": "a=1"}])

        # 3. Legacy pre-repair caption-math rows migrate explicitly with warning and previous_rows.
        cap_md = "Body.\n\n![drawing: plot of $y=x^2$](p.png)"
        legacy_rows = self.bench._legacy_rows_from_markdown(cap_md)
        canonical_rows = self.bench.rows_from_markdown(cap_md)
        self.assertNotEqual(legacy_rows, canonical_rows)
        self._write_review({
            "engine": "ocria",
            "pages": {
                "1": {
                    "page": 1,
                    "raw_markdown": cap_md,
                    "raw_sha256": _sha256_text(cap_md),
                    "rows": legacy_rows,
                }
            },
        })
        migrated = self.nb._load_review_bundle(self.root)
        p1 = migrated.pages[1]
        self.assertEqual(p1["rows"], canonical_rows)
        self.assertEqual(p1["previous_rows"], legacy_rows)
        self.assertEqual(p1["rows_provenance"], "migrated_legacy")
        self.assertTrue(any("legacy derived rows regenerated" in w for w in p1["warnings"]))

        # 4. Qwen and digital bundles retain their own rows.
        self._write_review({
            "engine": "qwen",
            "pages": {"1": {"page": 1, "raw_markdown": "text", "rows": [{"kind": "custom", "value": "ok"}]}},
        })
        self.assertEqual(self.nb._load_review_bundle(self.root).pages[1]["rows"][0]["kind"], "custom")

        self._write_review({
            "engine": "ocria",
            "pages": {
                "1": {
                    "page": 1,
                    "digital": True,
                    "raw_markdown": "text",
                    "rows": [{"kind": "text", "value": "native"}],
                }
            },
        })
        self.assertEqual(self.nb._load_review_bundle(self.root).pages[1]["rows"][0]["value"], "native")

    def test_prefers_digest_matching_raw_candidate_file(self):
        bundle = self.root / "bundle"
        book = bundle / "book"
        page1 = bundle / "page-1"
        book.mkdir(parents=True)
        page1.mkdir(parents=True)
        good_raw = "$$good=1$$"
        (book / "source-1.md").write_text("$$stale=0$$", encoding="utf-8")
        (page1 / "raw.md").write_text(good_raw, encoding="utf-8")
        (book / "review.json").write_text(
            json.dumps({
                "engine": "ocria",
                "pages": {"1": {"page": 1, "raw_sha256": _sha256_text(good_raw)}},
            }),
            encoding="utf-8",
        )
        loaded = self.nb._load_review_bundle(book)
        self.assertEqual(loaded.pages[1]["raw_markdown"], good_raw)
        self.assertEqual(loaded.pages[1]["raw_provenance"], "verified")


class MalformedFigureConfidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.figs, cls.nb, cls.bench, cls.utils, cls.matched = _load_modules()

    def test_bad_optional_confidence_never_crashes_or_gets_trusted(self):
        for bad in ('"high"', "true", "1.5", "-0.1", "null", "[]"):
            md = (
                "Valid opening text.\n\n"
                f'<!-- lv-figure: {{"bbox":[100,200,300,400],"confidence":{bad}}} -->\n'
                "![drawing: curve]\n\n"
                "$$E=mc^2$$"
            )
            marker, = self.figs.extract_figure_markers(md, 1)
            self.assertTrue(marker.has_explicit_box)
            self.assertIsNone(marker.bbox)
            self.assertEqual(marker.confidence, 0.0)
            self.assertEqual(marker.confidence_status, "unknown")
            self.assertTrue(marker.uncertain)
            self.assertTrue(any("confidence" in w.lower() for w in marker.warnings))
            self.assertIn("confidence", marker.raw_text)
            # Valid page text must NOT be blocked by optional metadata warning.
            self.assertIsNone(self.bench.completion_problem(md))
            rows = self.bench.rows_from_markdown(md)
            self.assertTrue(any(r == {"kind": "text", "value": "Valid opening text."} for r in rows))
            self.assertTrue(any(r == {"kind": "math", "value": "E=mc^2"} for r in rows))

    def test_malformed_lv_figure_json_warns_and_marks_uncertain(self):
        md = "<!-- lv-figure: {broken} -->\n![drawing: sketch]\n\nBody text."
        marker, = self.figs.extract_figure_markers(md, 2)
        self.assertTrue(marker.uncertain)
        self.assertEqual(marker.confidence_status, "unknown")
        self.assertTrue(any("json" in w.lower() for w in marker.warnings))
        self.assertIsNone(self.bench.completion_problem(md))

    def test_format_figure_marker_rejects_invalid_confidence(self):
        for bad in ("high", True, 1.5, -0.01, float("nan"), float("inf")):
            with self.assertRaisesRegex(ValueError, "confidence"):
                self.figs.format_figure_marker(1, (10, 20, 100, 200), "cap", confidence=bad)

    def test_page_result_records_nonblocking_warning_on_first_and_retry(self):
        bad_md = 'Keep me.\n\n<!-- lv-figure: {"bbox":[10,20,100,200],"confidence":"high"} -->\n![drawing: fig]'
        session = Mock()
        session.post.return_value.json.return_value = {
            "choices": [{"finish_reason": "stop", "message": {"content": bad_md}}]
        }
        with tempfile.TemporaryDirectory() as tmp, Image.new("RGB", (8, 8)) as image:
            entry = self.bench.page_result(session, "mock", image, "prompt", Path(tmp), 3)
        self.assertFalse(entry.get("incomplete", False))
        self.assertTrue(any("confidence" in w.lower() for w in entry["warnings"]))
        self.assertTrue(any(r == {"kind": "text", "value": "Keep me."} for r in entry["rows"]))

        # Also check retried path records the confidence warning.
        session2 = Mock()
        first = Mock()
        first.json.return_value = {"choices": [{"finish_reason": "length", "message": {"content": "part"}}]}
        second = Mock()
        second.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": bad_md}}]}
        session2.post.side_effect = [first, second]
        with tempfile.TemporaryDirectory() as tmp, Image.new("RGB", (8, 8)) as image:
            entry2 = self.bench.page_result(session2, "mock", image, "prompt", Path(tmp), 4)
        self.assertTrue(entry2["retried"])
        self.assertFalse(entry2.get("incomplete", False))
        self.assertTrue(any("confidence" in w.lower() for w in entry2["warnings"]))

    def test_resolve_page_figures_surfaces_confidence_warning(self):
        md = '<!-- lv-figure: {"bbox":[100,200,300,400],"confidence":"high"} -->\n![drawing: curve]'
        marker, = self.figs.extract_figure_markers(md, 1)
        with tempfile.TemporaryDirectory() as tmp, Image.new("RGB", (200, 200), "white") as img:
            resolved, warns = self.figs.resolve_page_figures(1, [marker], Path(tmp) / "assets", page_image=img)
        self.assertTrue(resolved[0].uncertain)
        self.assertTrue(any("confidence" in w.lower() for w in warns))
        self.assertTrue(any("confidence" in w.lower() for w in resolved[0].warnings))
        self.assertFalse(any("invalid explicit bounding box" in w.lower() for w in warns))


class _FakeFiletime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


def _unix_ns_to_filetime(unix_ns: int) -> tuple[int, int]:
    ticks = unix_ns // 100 + 116_444_736_000_000_000
    return ticks & 0xFFFFFFFF, (ticks >> 32) & 0xFFFFFFFF


class _FakeKernel32:
    def __init__(
        self,
        *,
        open_handles=None,
        last_errors=None,
        exit_code=0,
        exit_ok=True,
        wait_result=258,
        create_time_ns=None,
        times_ok=True,
    ):
        self.open_handles = list(open_handles if open_handles is not None else [1234])
        self.last_errors = list(last_errors or [])
        self.exit_code = exit_code
        self.exit_ok = exit_ok
        self.wait_result = wait_result
        self.create_time_ns = create_time_ns
        self.times_ok = times_ok
        self.closed = []
        self.open_calls = []
        self._last_error = 0

    def OpenProcess(self, access, inherit, pid):
        self.open_calls.append((access, inherit, pid))
        handle = self.open_handles.pop(0) if self.open_handles else 0
        if not handle and self.last_errors:
            self._last_error = self.last_errors.pop(0)
        return handle

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1

    def GetExitCodeProcess(self, handle, out_ptr):
        if not self.exit_ok:
            return 0
        out_ptr._obj.value = self.exit_code
        return 1

    def WaitForSingleObject(self, handle, ms):
        return self.wait_result

    def GetProcessTimes(self, handle, creation_ptr, exit_ptr, kernel_ptr, user_ptr):
        if not self.times_ok or self.create_time_ns is None:
            return 0
        lo, hi = _unix_ns_to_filetime(self.create_time_ns)
        creation_ptr._obj.dwLowDateTime = lo
        creation_ptr._obj.dwHighDateTime = hi
        return 1


def _block_psutil():
    real_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name == "psutil":
            raise ImportError("psutil unavailable")
        return real_import(name, *args, **kwargs)

    return patch("builtins.__import__", side_effect=guarded)


class WindowsLockFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.figs, cls.nb, cls.bench, cls.utils, cls.matched = _load_modules()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "run.lock"

    def _run_win(self, fake_k32, pid, expected_ct_ns=None):
        with (
            _block_psutil(),
            patch.object(self.utils.os, "name", "nt"),
            patch.object(self.utils, "_get_kernel32", return_value=(fake_k32, _FakeFiletime)),
            patch.object(ctypes, "get_last_error", side_effect=lambda: fake_k32._last_error),
        ):
            return self.utils._pid_is_alive(pid, expected_ct_ns)

    def test_dead_pid_invalid_parameter_and_exit_code_reclaim_lock(self):
        # ERROR_INVALID_PARAMETER (87) -> dead
        fk = _FakeKernel32(open_handles=[0], last_errors=[87])
        self.lock.write_text(f"99999\n{time.time()}\n", encoding="utf-8")
        with (
            _block_psutil(),
            patch.object(self.utils.os, "name", "nt"),
            patch.object(self.utils, "_current_process_create_time_ns", return_value=1_700_000_000_000_000_000),
            patch.object(self.utils, "_get_kernel32", return_value=(fk, _FakeFiletime)),
            patch.object(ctypes, "get_last_error", side_effect=lambda: fk._last_error),
        ):
            self.assertTrue(self.utils.acquire_run_lock(self.lock))
        self.assertEqual(self.utils.read_run_lock_owner(self.lock), str(os.getpid()))

        # Exit code != STILL_ACTIVE -> dead, handle closed
        fk2 = _FakeKernel32(open_handles=[555], exit_code=0)
        self.assertFalse(self._run_win(fk2, 99999))
        self.assertEqual(fk2.closed, [555])

        # Exit code == 259 (STILL_ACTIVE) but WaitForSingleObject == WAIT_OBJECT_0 -> dead
        fk3 = _FakeKernel32(open_handles=[777], exit_code=259, wait_result=0)
        self.assertFalse(self._run_win(fk3, 99999))
        self.assertEqual(fk3.closed, [777])

    def test_active_process_and_access_denied_never_reclaimed(self):
        t0 = 1_700_000_000_000_000_000
        # Active process with matching create_time -> alive, lock untouched.
        fk = _FakeKernel32(open_handles=[42], exit_code=259, wait_result=258, create_time_ns=t0)
        original = f"54321\n{time.time()}\nct_ns={t0}\n"
        self.lock.write_text(original, encoding="utf-8")
        with (
            _block_psutil(),
            patch.object(self.utils.os, "name", "nt"),
            patch.object(self.utils, "_get_kernel32", return_value=(fk, _FakeFiletime)),
            patch.object(ctypes, "get_last_error", side_effect=lambda: fk._last_error),
        ):
            self.assertFalse(self.utils.acquire_run_lock(self.lock))
        self.assertEqual(self.lock.read_text(encoding="utf-8"), original)
        self.assertEqual(fk.closed, [42])

        # Legacy 2-line lock (no ct_ns) with active PID -> conservatively alive.
        fk_legacy = _FakeKernel32(open_handles=[43], exit_code=259, wait_result=258)
        self.assertTrue(self._run_win(fk_legacy, 54321, expected_ct_ns=None))

        # ERROR_ACCESS_DENIED (5) on both opens -> conservatively alive.
        fk_denied = _FakeKernel32(open_handles=[0, 0], last_errors=[5, 5])
        self.assertTrue(self._run_win(fk_denied, 54321))

        # SYNCHRONIZE denied, QUERY_LIMITED succeeds -> still queries exit code safely.
        fk_partial = _FakeKernel32(open_handles=[0, 88], last_errors=[5], exit_code=0)
        self.assertFalse(self._run_win(fk_partial, 54321))
        self.assertEqual(fk_partial.closed, [88])

        # GetProcessTimes failure with expected_ct_ns -> conservatively alive.
        fk_notime = _FakeKernel32(open_handles=[99], exit_code=259, wait_result=258, times_ok=False)
        self.assertTrue(self._run_win(fk_notime, 54321, expected_ct_ns=t0))

    def test_pid_reuse_detected_and_reclaimed_safely(self):
        t_old = 1_700_000_000_000_000_000
        t_new = t_old + 15 * 1_000_000_000
        fk = _FakeKernel32(open_handles=[66], exit_code=259, wait_result=258, create_time_ns=t_new)
        self.lock.write_text(f"54321\n{time.time()}\nct_ns={t_old}\n", encoding="utf-8")
        with (
            _block_psutil(),
            patch.object(self.utils.os, "name", "nt"),
            patch.object(self.utils, "_current_process_create_time_ns", return_value=t_new),
            patch.object(self.utils, "_get_kernel32", return_value=(fk, _FakeFiletime)),
            patch.object(ctypes, "get_last_error", side_effect=lambda: fk._last_error),
        ):
            self.assertTrue(self.utils.acquire_run_lock(self.lock))
        self.assertEqual(self.utils.read_run_lock_owner(self.lock), str(os.getpid()))
        self.assertIn(f"ct_ns={t_new}", self.lock.read_text(encoding="utf-8"))

    def test_indeterminate_error_respects_stale_age_and_empty_lock_not_stolen(self):
        # Unexpected Win32 error (e.g. ERROR_OUTOFMEMORY=14) -> indeterminate (None).
        fk = _FakeKernel32(open_handles=[0], last_errors=[14])
        self.lock.write_text(f"54321\n{time.time()}\n", encoding="utf-8")
        self.assertIsNone(self._run_win(fk, 54321))
        with (
            _block_psutil(),
            patch.object(self.utils.os, "name", "nt"),
            patch.object(self.utils, "_get_kernel32", return_value=(fk, _FakeFiletime)),
            patch.object(ctypes, "get_last_error", side_effect=lambda: fk._last_error),
        ):
            self.assertFalse(self.utils.acquire_run_lock(self.lock))

        # Fresh empty / half-written lock must NEVER be stolen.
        self.lock.write_text("", encoding="utf-8")
        self.assertFalse(self.utils.acquire_run_lock(self.lock))
        self.assertTrue(self.lock.exists())

        # Corrupt timestamp with fresh mtime must NOT be stolen.
        self.lock.write_text("54321\nnot-a-timestamp\n", encoding="utf-8")
        with patch.object(self.utils, "_pid_is_alive", return_value=None):
            self.assertFalse(self.utils.acquire_run_lock(self.lock))
        self.assertTrue(self.lock.exists())

        # Truly stale (>6h both timestamp & mtime) indeterminate lock CAN be reclaimed.
        old_ts = time.time() - (self.utils._STALE_LOCK_AGE_SECONDS + 120)
        self.lock.write_text(f"54321\n{old_ts}\n", encoding="utf-8")
        os.utime(self.lock, (old_ts, old_ts))
        with patch.object(self.utils, "_pid_is_alive", return_value=None):
            self.assertTrue(self.utils.acquire_run_lock(self.lock))

    def test_reentrant_single_retry_and_release_ownership(self):
        self.assertTrue(self.utils.acquire_run_lock(self.lock))
        # Same PID cannot steal its own lock.
        self.assertFalse(self.utils.acquire_run_lock(self.lock))
        self.assertTrue(self.lock.exists())

        # release_run_lock must NOT delete another PID's lock or unparseable lock.
        other_pid = os.getpid() + 10000
        self.lock.write_text(f"{other_pid}\n{time.time()}\n", encoding="utf-8")
        self.utils.release_run_lock(self.lock)
        self.assertTrue(self.lock.exists())

        self.lock.write_text("", encoding="utf-8")
        self.utils.release_run_lock(self.lock)
        self.assertTrue(self.lock.exists())

        # release_run_lock DOES delete its own lock.
        self.lock.write_text(f"{os.getpid()}\n{time.time()}\n", encoding="utf-8")
        self.utils.release_run_lock(self.lock)
        self.assertFalse(self.lock.exists())

        # Single retry guard stops recursion even if a dead lock keeps reappearing.
        self.lock.write_text(f"99999\n{time.time()}\n", encoding="utf-8")
        with patch.object(self.utils, "_pid_is_alive", return_value=False):
            self.assertFalse(self.utils.acquire_run_lock(self.lock, _allow_reclaim=False))
        self.assertTrue(self.lock.exists())

        # TOCTOU: if lock contents change between inspection and removal, do NOT delete replacement.
        original_read_text = Path.read_text
        reads = {"count": 0}
        replaced_text = f"88888\n{time.time()}\n"

        def changing_read_text(path_obj, *args, **kwargs):
            text = original_read_text(path_obj, *args, **kwargs)
            if path_obj == self.lock:
                reads["count"] += 1
                if reads["count"] == 2:
                    return replaced_text
            return text

        with (
            patch.object(self.utils, "_pid_is_alive", return_value=False),
            patch.object(Path, "read_text", autospec=True, side_effect=changing_read_text),
        ):
            self.assertFalse(self.utils.acquire_run_lock(self.lock))
        self.assertTrue(self.lock.exists())


if __name__ == "__main__":
    unittest.main()
