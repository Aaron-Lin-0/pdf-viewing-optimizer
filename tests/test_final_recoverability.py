"""Regression tests for final targeted recoverability and failure-feedback fixes.

Uses only synthetic fixtures and local stubs (no real notes, network, GPU, or installs).
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile

SRC = Path(__file__).resolve().parents[1]
_ADDED_STUBS: list[str] = []


def _ensure_optional_stubs() -> None:
    for name in ("pypdfium2", "pypdfium2.raw", "pdfplumber", "pymupdf", "cv2", "pypdf"):
        root_pkg = name.split(".", 1)[0]
        if name not in sys.modules and (root_pkg in sys.modules or importlib.util.find_spec(root_pkg) is None):
            mod = types.ModuleType(name)
            if name == "pypdfium2":
                mod.PdfDocument = object
            elif name == "pypdf":
                mod.PdfReader = object
                mod.PdfWriter = object
            sys.modules[name] = mod
            _ADDED_STUBS.append(name)


def tearDownModule():
    for name in reversed(_ADDED_STUBS):
        sys.modules.pop(name, None)
    _ADDED_STUBS.clear()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReviewAndLegacyRecoverabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_optional_stubs()
        if str(SRC) not in sys.path:
            sys.path.insert(0, str(SRC))
        cls.nb = importlib.import_module("notebook_export.localvault_notebook")
        cls.bench = importlib.import_module("notebook_export.localvault_ocria_benchmark")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_review_bundle_corrupt_source_md_reports_paths_and_guidance(self):
        bundle = self.root / "bundle"
        bundle.mkdir()
        bad_md = bundle / "source-1.md"
        bad_md.write_bytes(b"\xff\xfeinvalid")
        review_path = bundle / "review.json"
        review_path.write_text(json.dumps({"pages": {"1": {"page": 1, "warnings": []}}}), encoding="utf-8")

        with self.assertRaises(ValueError) as ctx:
            self.nb._load_review_bundle(bundle)
        msg = str(ctx.exception)
        self.assertIn(str(bad_md), msg)
        self.assertIn(str(review_path), msg)
        self.assertIn("Keep the original source and bundle intact", msg)

    def test_review_bundle_prefers_valid_digest_candidate_over_corrupt_sibling(self):
        bundle_root = self.root / "wrap"
        book = bundle_root / "book"
        page_dir = bundle_root / "page-1"
        book.mkdir(parents=True)
        page_dir.mkdir(parents=True)
        raw = "Valid $$a=1$$\n"
        (book / "source-1.md").write_bytes(b"\xff\xfe")
        (page_dir / "raw.md").write_bytes(raw.encode("utf-8"))
        (book / "review.json").write_text(
            json.dumps({"pages": {"1": {"page": 1, "raw_sha256": _sha256_text(raw), "warnings": []}}}),
            encoding="utf-8",
        )
        loaded = self.nb._load_review_bundle(book)
        self.assertEqual(loaded.pages[1]["raw_provenance"], "verified")
        self.assertEqual(loaded.pages[1]["raw_markdown"], raw)

    def test_review_bundle_invalid_outline_reports_review_path(self):
        for outline in ({"bad": {"chapter": "A"}}, {"1": "not-a-dict"}, {"0": {"chapter": "A"}}, ["bad"]):
            bundle = self.root / f"out-{len(list(self.root.iterdir()))}"
            bundle.mkdir()
            review_path = bundle / "review.json"
            review_path.write_text(
                json.dumps(
                    {
                        "pages": {"1": {"page": 1, "raw_markdown": "ok", "warnings": []}},
                        "outline": outline,
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                self.nb._load_review_bundle(bundle)
            msg = str(ctx.exception)
            self.assertIn(str(review_path), msg)
            self.assertIn("outline", msg.lower())

    def test_legacy_page_entry_malformed_reports_path_and_keeps_files(self):
        # Torn JSON
        p1 = self.root / "torn" / "page-1"
        p1.mkdir(parents=True)
        entry1 = p1 / "entry.json"
        entry1.write_text("{torn", encoding="utf-8")
        (p1 / "raw.md").write_text("hello", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self.nb.load_cached_source(p1.parent)
        self.assertIn(str(entry1), str(ctx.exception))
        self.assertIn("Keep original files intact", str(ctx.exception))
        self.assertEqual(entry1.read_text(encoding="utf-8"), "{torn")

        # Non-object entry.json
        p2 = self.root / "list" / "page-1"
        p2.mkdir(parents=True)
        entry2 = p2 / "entry.json"
        entry2.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self.nb.load_cached_source(p2.parent)
        self.assertIn(str(entry2), str(ctx.exception))
        self.assertIn("JSON object", str(ctx.exception))

        # Non-list warnings field
        p3 = self.root / "warn" / "page-1"
        p3.mkdir(parents=True)
        entry3 = p3 / "entry.json"
        entry3.write_text(json.dumps({"page": 1, "warnings": "not-a-list"}), encoding="utf-8")
        (p3 / "raw.md").write_text("hello", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self.nb.load_cached_source(p3.parent)
        self.assertIn(str(entry3), str(ctx.exception))
        self.assertIn("warnings", str(ctx.exception).lower())

        # Corrupt UTF-8 raw.md
        p4 = self.root / "utf8" / "page-1"
        p4.mkdir(parents=True)
        raw4 = p4 / "raw.md"
        raw4.write_bytes(b"\xff\xfe")
        with self.assertRaises(ValueError) as ctx:
            self.nb.load_cached_source(p4.parent)
        self.assertIn(str(raw4), str(ctx.exception))
        self.assertIn("Keep the original source and bundle intact", str(ctx.exception))

    def test_legacy_page_entry_rejects_mismatched_rows_and_digest_with_path(self):
        # Mismatched rows
        p1 = self.root / "bad_rows" / "page-1"
        p1.mkdir(parents=True)
        entry1 = p1 / "entry.json"
        orig_raw = "$$x=-5$$"
        orig_entry = json.dumps({"page": 1, "rows": [{"kind": "math", "value": "x=+5"}]})
        (p1 / "raw.md").write_text(orig_raw, encoding="utf-8")
        entry1.write_text(orig_entry, encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self.nb.load_cached_source(p1.parent)
        self.assertIn(str(entry1), str(ctx.exception))
        self.assertIn("derived rows disagree", str(ctx.exception))
        self.assertEqual(entry1.read_text(encoding="utf-8"), orig_entry)
        self.assertEqual((p1 / "raw.md").read_text(encoding="utf-8"), orig_raw)

        # Mismatched raw_sha256
        p2 = self.root / "bad_sha" / "page-1"
        p2.mkdir(parents=True)
        entry2 = p2 / "entry.json"
        (p2 / "raw.md").write_text("hello", encoding="utf-8")
        entry2.write_text(json.dumps({"page": 1, "raw_sha256": "0" * 64}), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self.nb.load_cached_source(p2.parent)
        self.assertIn(str(entry2), str(ctx.exception))
        self.assertIn("digest mismatch", str(ctx.exception))

    def test_legacy_page_entry_valid_crlf_missing_digest_and_caption_migration(self):
        # Valid CRLF file with LF digest and omitted rows -> verified raw, derived rows
        p1 = self.root / "crlf" / "page-1"
        p1.mkdir(parents=True)
        lf_text = "Line 1\n$$y=2$$\n"
        (p1 / "raw.md").write_bytes(lf_text.replace("\n", "\r\n").encode("utf-8"))
        (p1 / "entry.json").write_text(json.dumps({"page": 1, "raw_sha256": _sha256_text(lf_text)}), encoding="utf-8")
        loaded1 = self.nb.load_cached_source(p1.parent)
        self.assertEqual(loaded1.pages[1]["raw_provenance"], "verified")
        self.assertEqual(loaded1.pages[1]["rows_provenance"], "derived")

        # Missing digest explicitly labeled unavailable
        p2 = self.root / "nodigest" / "page-1"
        p2.mkdir(parents=True)
        (p2 / "raw.md").write_text("No digest here\n", encoding="utf-8")
        loaded2 = self.nb.load_cached_source(p2.parent)
        self.assertEqual(loaded2.pages[1]["raw_provenance"], "unavailable")
        self.assertEqual(loaded2.pages[1]["rows_provenance"], "derived")

        # Valid legacy pre-repair caption-math rows migrate non-destructively
        p3 = self.root / "migrate" / "page-1"
        p3.mkdir(parents=True)
        cap_raw = "![diagram: plot $x=1$]\n"
        legacy_rows = self.bench._legacy_rows_from_markdown(cap_raw)
        canonical_rows = self.bench.rows_from_markdown(cap_raw)
        if legacy_rows != canonical_rows:
            (p3 / "raw.md").write_text(cap_raw, encoding="utf-8")
            (p3 / "entry.json").write_text(
                json.dumps({"page": 1, "raw_sha256": _sha256_text(cap_raw), "rows": legacy_rows}),
                encoding="utf-8",
            )
            loaded3 = self.nb.load_cached_source(p3.parent)
            self.assertEqual(loaded3.pages[1]["rows_provenance"], "migrated_legacy")
            self.assertEqual(loaded3.pages[1]["previous_rows"], legacy_rows)
            self.assertEqual(loaded3.pages[1]["rows"], canonical_rows)
            self.assertTrue(any("previous_rows retained" in w for w in loaded3.pages[1]["warnings"]))


class GuiStatusSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if str(SRC) not in sys.path:
            sys.path.insert(0, str(SRC))
        cls.gui = importlib.import_module("notebook_gui")

    def test_status_summary_combinations(self):
        # Clean export still discloses accuracy is unmeasured
        clean = self.gui.summarize_export_status(
            {"pages": {"1": {}}, "original_pages": [], "review_flags_by_source_page": {}, "warnings": [], "math_status_counts": {}}
        )
        self.assertIn("Export complete", clean)
        self.assertIn("unmeasured", clean)

        # Held + unchecked + flagged + warnings stay visible together (no "Export complete")
        combo = self.gui.summarize_export_status(
            {
                "pages": {"1": {}, "2": {}},
                "original_pages": [1, 2],
                "review_flags_by_source_page": {"1": ["flag"]},
                "warnings": ["w1", "w2"],
                "math_status_counts": {"unsupported": 2, "unresolved": 1},
            }
        )
        self.assertNotIn("Export complete", combo)
        self.assertIn("2 original page(s)", combo)
        self.assertIn("3 unresolved math", combo)
        self.assertIn("1 flagged page(s)", combo)
        self.assertIn("2 compiler warning(s)", combo)

        # Incomplete source pages keep all secondary counts visible and advise retry
        incomplete = self.gui.summarize_export_status(
            {
                "pages": {"1": {}, "3": {"incomplete": True}},
                "original_pages": [1],
                "review_flags_by_source_page": {"1": ["flag"]},
                "warnings": ["w1"],
                "math_status_counts": {"unsupported": 1, "unresolved": 0},
            }
        )
        self.assertNotIn("Export complete", incomplete)
        self.assertIn("Incomplete source page(s): 3", incomplete)
        self.assertIn("1 original page(s)", incomplete)
        self.assertIn("1 unresolved math", incomplete)
        self.assertIn("1 flagged page(s)", incomplete)
        self.assertIn("1 compiler warning(s)", incomplete)
        self.assertIn("Retry in a new folder", incomplete)

        # Malformed review.json never claims success
        for bad in ([], {"pages": []}, {"pages": {"1": {}}, "math_status_counts": {"unsupported": "bad"}}, {"pages": {"1": {}}, "warnings": "bad"}):
            msg = self.gui.summarize_export_status(bad)
            self.assertEqual(msg, "Could not read review.json. Check the output folder.")


class LauncherHelpAndPackagingTests(unittest.TestCase):
    def test_launcher_missing_interpreter_message_is_actionable(self):
        if os.name != "nt":
            self.skipTest("Windows .cmd launcher check")
        launcher = SRC / "Create LaTeX Notebook.cmd"
        # Case 1: default missing .venv
        env = dict(os.environ)
        env.pop("PDF_PYTHON", None)
        res = subprocess.run(
            ["cmd.exe", "/c", str(launcher), "--help"],
            input="\n",
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("The system cannot find the path specified", res.stderr + res.stdout)
        self.assertIn("Python interpreter not found", res.stdout)
        self.assertIn("Setup Dependencies.cmd", res.stdout)
        self.assertIn("requirements-notebook.txt", res.stdout)

        # Case 2: nonexistent explicit PDF_PYTHON
        env2 = dict(os.environ, PDF_PYTHON=r"C:\nonexistent-ocria-test\python.exe")
        res2 = subprocess.run(
            ["cmd.exe", "/c", str(launcher), "--help"],
            input="\n",
            capture_output=True,
            text=True,
            env=env2,
            timeout=10,
        )
        self.assertEqual(res2.returncode, 1)
        self.assertIn("Python interpreter not found", res2.stdout)

    def test_cli_help_missing_optional_deps_gives_actionable_guidance(self):
        for rel, expected in (
            ("tools/ocria_matched.py", "requirements-notebook.txt"),
            ("optimize_pdf.py", "pypdf"),
        ):
            res = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(SRC / rel), "--help"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode != 0:
                combined = res.stdout + res.stderr
                self.assertNotIn("Traceback (most recent call last):", combined, rel)
                self.assertIn(expected, combined, rel)

    def test_build_release_excludes_stray_cmd_and_cache_files(self):
        if str(SRC) not in sys.path:
            sys.path.insert(0, str(SRC))
        build_mod = importlib.import_module("tools.build_release")
        with self.assertRaisesRegex(ValueError, "Forbidden cache/bytecode"):
            build_mod._assert_clean_member("skill/__pycache__/foo.pyc")
        with self.assertRaisesRegex(ValueError, "Forbidden cache/bytecode"):
            build_mod._assert_clean_member("notebook_export/mod.pyc")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage_src = root / "stage_src"
            shutil.copytree(SRC, stage_src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            (stage_src / "Stray Debug.cmd").write_text("@echo stray\n", encoding="utf-8")
            (stage_src / "skill" / "__pycache__").mkdir(parents=True, exist_ok=True)
            (stage_src / "skill" / "__pycache__" / "stray.cpython-314.pyc").write_bytes(b"pyc")
            (stage_src / "skill" / "stray.pyo").write_bytes(b"pyo")
            out_rel = root / "release"
            res = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(stage_src / "tools" / "build_release.py"), "--output", str(out_rel)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            with zipfile.ZipFile(out_rel / "PDF Optimizer.zip") as zf:
                names = zf.namelist()
            self.assertNotIn("Stray Debug.cmd", names)
            self.assertEqual([n for n in names if "__pycache__" in n or n.endswith((".pyc", ".pyo"))], [])
            stray_skill = [
                p for p in (out_rel / "optimize-pdfs").rglob("*")
                if "__pycache__" in p.parts or p.suffix.lower() in (".pyc", ".pyo")
            ]
            self.assertEqual(stray_skill, [])
            self.assertEqual(sorted(n for n in names if n.endswith(".cmd")), sorted(build_mod.LAUNCHERS))


if __name__ == "__main__":
    unittest.main()
