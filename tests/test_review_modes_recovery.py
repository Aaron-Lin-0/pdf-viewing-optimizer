"""Synthetic regression tests for legacy derived-row recovery, review queue bulk actions,
and fast-unverified notebook mode. No private notes, real OCR, network, or GPU.
"""
from contextlib import closing
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from importlib.util import find_spec

if not all(find_spec(x) for x in ("pdfplumber", "pymupdf", "cv2", "requests", "httpx", "yaml", "jinja2")):
    raise unittest.SkipTest("Notebook dependencies unavailable")

import pymupdf
from notebook_export import accuracy, config, localvault_notebook as book
from notebook_export import localvault_ocria_benchmark as ocr
from notebook_export import review_gui, source_evidence
from notebook_export.localvault_utils import compute_content_hash as digest
from notebook_gui import notebook_args, summarize_export_status

HAVE_TEX = bool(shutil.which("xelatex") and shutil.which("pandoc"))


def _make_synthetic_pdf(path: Path, pages: int = 2) -> Path:
    with pymupdf.open() as doc:
        for i in range(1, pages + 1):
            page = doc.new_page(width=450, height=600)
            page.insert_text((40, 60), f"Synthetic lecture page {i}")
            page.insert_text((40, 120), f"Equation: y = {i}*x + 1")
            page.draw_rect((60, 180, 320, 260), color=(0.1, 0.2, 0.7), width=2)
            page.insert_text((80, 225), f"F_{i} = m * a_{i}")
        doc.save(path)
    return path


class LegacyRowsRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = _make_synthetic_pdf(self.root / "source.pdf", pages=1)
        self.pdf_sha = digest(self.pdf)
        patcher = patch.object(config, "NOTEBOOK_OUTPUT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_legacy_bundle(self, raw_md, rows, *, raw_sha=None, include_sha=True, source_sha=None):
        self._bundle_seq = getattr(self, "_bundle_seq", 0) + 1
        bundle = self.root / f"bundle-{self._bundle_seq}"
        bundle.mkdir()
        page_entry = {"page": 1, "raw_markdown": raw_md, "rows": rows, "warnings": []}
        if include_sha:
            page_entry["raw_sha256"] = accuracy.fingerprint(raw_md) if raw_sha is None else raw_sha
        review = {
            "engine": "ocria",
            "source": str(self.pdf),
            "source_sha256": self.pdf_sha if source_sha is None else source_sha,
            "outline": {"1": {"chapter": "Synthetic Legacy"}},
            "pages": {"1": page_entry},
        }
        review_path = bundle / "review.json"
        review_path.write_text(json.dumps(review, indent=2), encoding="utf-8")
        return bundle, review_path

    def test_default_fails_closed_with_actionable_command_and_preserves_original(self):
        raw_md = "Kinematics note.\n\n$$\\dot{x} = \\left( v_0 + a t \\right)$$"
        canonical = ocr.rows_from_markdown(raw_md)
        # Simulate older 5432b2f-style transformed/normalized derived equation rows
        legacy_rows = [
            {"kind": "text", "value": "Kinematics note."},
            {"kind": "math", "value": r"\dot x = (v_0 + at)"},
        ]
        self.assertNotEqual(legacy_rows, canonical)
        bundle, review_path = self._make_legacy_bundle(raw_md, legacy_rows)
        before_bytes = review_path.read_bytes()

        with self.assertRaisesRegex(ValueError, "--rebuild-rows-from-raw"):
            book.load_cached_source(bundle)
        self.assertEqual(review_path.read_bytes(), before_bytes)

        # Explicit opt-in loads cleanly in memory while preserving previous_rows + mismatch metadata
        loaded = book.load_cached_source(bundle, rebuild_rows_from_raw=True)
        self.assertEqual(review_path.read_bytes(), before_bytes)
        p1 = loaded.pages[1]
        self.assertEqual(p1["rows"], canonical)
        self.assertEqual(p1["previous_rows"], legacy_rows)
        self.assertEqual(p1["rows_provenance"], "rebuilt_from_verified_raw")
        self.assertEqual(p1["legacy_rows_mismatch"]["tamper_distinguishable"], False)
        self.assertEqual(p1["legacy_rows_mismatch"]["verified"], False)
        self.assertTrue(any("legacy mismatch recorded" in w for w in p1["warnings"]))

    def test_rebuild_refuses_tampered_or_unverified_raw_and_wrong_source(self):
        raw_md = "Test.\n\n$$x = 2$$"
        bad_rows = [{"kind": "text", "value": "Test."}, {"kind": "math", "value": "x = 9"}]

        # 1. Mismatched raw_sha256 MUST fail closed even with opt-in
        b_bad_sha, _ = self._make_legacy_bundle(raw_md, bad_rows, raw_sha=accuracy.fingerprint("tampered"))
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            book.load_cached_source(b_bad_sha, rebuild_rows_from_raw=True)

        # 2. Missing raw_sha256 MUST fail closed for rebuild
        b_no_sha, _ = self._make_legacy_bundle(raw_md, bad_rows, include_sha=False)
        with self.assertRaisesRegex(ValueError, "not digest-verified"):
            book.load_cached_source(b_no_sha, rebuild_rows_from_raw=True)

        # 3. Invalid raw_sha256 format MUST fail closed
        b_inv_sha, _ = self._make_legacy_bundle(raw_md, bad_rows, raw_sha="not-a-sha")
        with self.assertRaisesRegex(ValueError, "invalid raw_sha256"):
            book.load_cached_source(b_inv_sha, rebuild_rows_from_raw=True)

        # 4. Wrong source_sha256 MUST fail closed
        b_wrong_src, _ = self._make_legacy_bundle(raw_md, bad_rows, source_sha="0" * 64)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            book.load_cached_source(b_wrong_src, rebuild_rows_from_raw=True)

        # 5. Profiled v3 checkpoint tamper MUST STILL be rejected by cached_page()
        sig = "f" * 64
        pdir = self.root / ("a" * 64) / "ocria" / ("profile-" + sig[:16]) / "1"
        pdir.mkdir(parents=True)
        (pdir / "raw.md").write_text("$$x=1$$", encoding="utf-8")
        (pdir / "page.json").write_text(json.dumps({
            "page": 1,
            "spec_hash": sig,
            "raw_sha256": accuracy.fingerprint("$$x=1$$"),
            "rows": [{"kind": "math", "value": "x=999"}],
        }), encoding="utf-8")
        self.assertIsNone(ocr.cached_page(pdir, sig, 1))

    @unittest.skipUnless(HAVE_TEX, "XeLaTeX and Pandoc required")
    def test_rebuild_end_to_end_into_new_output_preserves_original(self):
        raw_md = "Legacy note.\n\n$$E = mc^2$$"
        legacy_rows = [{"kind": "text", "value": "Legacy note."}, {"kind": "math", "value": "E=m*c^2"}]
        bundle, review_path = self._make_legacy_bundle(raw_md, legacy_rows)
        orig_bytes = review_path.read_bytes()
        dest = self.root / "rebuilt-out"

        book.build(None, dest, from_cache=bundle, rebuild_rows_from_raw=True)
        self.assertEqual(review_path.read_bytes(), orig_bytes)
        self.assertTrue((dest / "notebook.pdf").is_file())
        out_review = json.loads((dest / "review.json").read_text(encoding="utf-8"))
        self.assertFalse(out_review["verified"])
        rec = out_review["legacy_rows_recovery"]
        self.assertEqual(rec["pages"], [1])
        self.assertFalse(rec["tamper_distinguishable"])
        self.assertFalse(rec["verified"])
        self.assertEqual(out_review["pages"]["1"]["previous_rows"], legacy_rows)
        # Refuse overwrite
        with self.assertRaises(FileExistsError):
            book.build(None, dest, from_cache=bundle, rebuild_rows_from_raw=True)


class ReviewQueueBulkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = _make_synthetic_pdf(self.root / "notes.pdf", pages=2)
        self.pdf_sha = digest(self.pdf)
        patcher = patch.object(config, "NOTEBOOK_OUTPUT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _sample_report(self):
        raw1 = "Intro\n\n$$F_1 = m a_1$$\n\n$$x = 2$$"
        raw2 = "Second\n\n$$y = 3$$"
        return {
            "source": str(self.pdf),
            "source_sha256": self.pdf_sha,
            "pages": {
                "1": {
                    "page": 1,
                    "raw_markdown": raw1,
                    "warnings": [],
                    "inspection": {
                        "math_review": [
                            {
                                "equation": 1,
                                "expression": "F_1 = m a_1",
                                "status": "review",
                                "issues": ["Alternate reading differs"],
                                "source_boxes": [[100, 280, 700, 440]],
                                "alternatives": [{"bbox": [100, 280, 700, 440], "expression": "F_1 = -m a_1"}],
                            },
                            {
                                "equation": 2,
                                "expression": "x = 2",
                                "status": "unresolved",
                                "issues": ["No alternate reading"],
                                "source_boxes": [],
                                "alternatives": [],
                            },
                        ]
                    },
                },
                "2": {
                    "page": 2,
                    "raw_markdown": raw2,
                    "warnings": [],
                    "inspection": {
                        "math_review": [
                            {
                                "equation": 1,
                                "expression": "y = 3",
                                "status": "review",
                                "issues": ["Check sign"],
                                "source_boxes": [[100, 280, 700, 440]],
                                "alternatives": [{"bbox": [100, 280, 700, 440], "expression": "y = -3"}],
                            }
                        ]
                    },
                },
            },
            "figures": {
                "1": [{"figure_id": "p1-f1", "bbox": [100, 280, 700, 440], "caption": "Diagram", "uncertain": True}]
            },
            "review_flags_by_source_page": {"1": ["Manual check advised on page 1."]},
        }

    def test_unique_math_anchors_and_non_cascading_edits(self):
        def edit(expr,target):
            return dict(action="edit", original_expr=expr, replacement=target)

        raw="$$x=1$$\n\n$$x=2$$"
        result,records,hold,warnings=book._apply_item_decisions(raw,1,[
            ("one",edit("x=1","x=2")),("two",edit("x=2","x=3"))])
        self.assertEqual(result,"$$x=2$$\n\n$$x=3$$")
        self.assertFalse(hold or warnings)
        for original in ("$$x=10$$", "x=1", "$x=1$ and $$x=1$$",
                         "![drawing: $x=1$]", "\x60\x60\x60python\n$x=1$\n\x60\x60\x60"):
            result,records,_,warnings=book._apply_item_decisions(original,1,[("one",edit("x=1","z"))])
            self.assertEqual(result,original)
            self.assertEqual(records[0]["decision_state"],"unresolved")
            self.assertTrue(warnings)

    def test_stale_suggestion_and_ambiguous_crops(self):
        report=self._sample_report()
        queue=review_gui.ReviewDecisionLog(review_gui.build_review_queue(report))
        queue.apply_single("p1-eq-1","accept_suggestion")
        records=queue.export_items()
        changed=report['pages']['1']['inspection']['math_review'][0]
        changed["alternatives"][0]["expression"]="different"
        items=review_gui.build_review_queue(report)
        reloaded=review_gui.ReviewDecisionLog(items,records)
        self.assertEqual(reloaded.counts()["stale"],1)
        self.assertFalse(reloaded.export_items())
        path=self.root/"stale.json"
        review_gui.save_decisions(path,self.pdf_sha,{},items=records)
        with self.assertRaisesRegex(ValueError,"Suggestion changed"):
            accuracy.load_item_decisions(path,self.pdf_sha,{int(k):v for k,v in report["pages"].items()})
        changed["source_boxes"].append([0,0,100,100])
        changed["alternatives"].append({"expression":"other"})
        first=review_gui.build_review_queue(report)[0]
        self.assertIsNone(first["source_bbox"])
        self.assertIsNone(first["suggestion"])

    def test_numeric_table_source_guard_in_unverified_mode(self):
        raw="<table><tr><th>Angle</th><td>3.45</td></tr></table>"
        pages={1:dict(page=1,raw_markdown=raw,warnings=[])}
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(self.pdf) as doc:
            tex=book.build_sources(self.root,"Notes",pages,{},doc,accuracy="fast-unverified")
        self.assertNotIn("3.45",tex)
        self.assertIn("source-p1.png",tex)
        self.assertEqual(pages[1]["inspection"]["presentation"],"original")
        self.assertEqual((self.root/"source-1.md").read_text(),raw)
        self.assertTrue(pages[1]["inspection"]["verification_skipped"])

    @unittest.skipUnless(HAVE_TEX, "XeLaTeX and Pandoc required")
    def test_bulk_edits_reach_tex_without_changing_raw(self):
        data=self._sample_report()
        data["engine"]="ocria"
        bundle=self.root/"review-items"
        bundle.mkdir()
        (bundle/"review.json").write_text(json.dumps(data))
        log=review_gui.ReviewDecisionLog(review_gui.build_review_queue(data))
        log.apply_bulk("accept_suggestion", scope="document")
        log.apply_single("p1-eq-2","edit",replacement="x = 8")
        path=self.root/"item-actions.json"
        review_gui.save_decisions(path,self.pdf_sha,{},items=log.export_items())
        dest=self.root/"with-actions"
        book.build(None,dest,from_cache=bundle,review_decisions=path)
        tex=(dest/"notebook.tex").read_text("utf8")
        for value in ("F_1 = -m a_1","x = 8","y = -3"):
            self.assertIn(value,tex)
        for key,p in data["pages"].items():
            self.assertEqual((dest/f"source-{key}.md").read_bytes().decode(),p["raw_markdown"])
        result=json.loads((dest/"review.json").read_text("utf8"))
        self.assertFalse(result["verified"])
        self.assertEqual(result["review_decision_summary"]["accepted_suggestion"],2)
        self.assertEqual(result["review_decision_summary"]["edited"],1)

    def test_queue_bulk_undo_stale_and_schema2_validation(self):
        report = self._sample_report()
        items = review_gui.build_review_queue(report)
        self.assertEqual(len(items), 5)
        log = review_gui.ReviewDecisionLog(items)
        self.assertEqual(log.counts()["with_suggestion"], 2)
        self.assertEqual(log.counts()["no_suggestion"], 3)
        self.assertEqual(log.counts()["verified"], 0)

        # Bulk accept suggestions on page 1 only -> updates 1, skips 3 no-suggestion items
        p_preview = log.preview_bulk("accept_suggestion", scope="page", page=1)
        self.assertEqual(p_preview["apply_count"], 1)
        self.assertEqual(p_preview["skipped_no_suggestion"], 3)
        log.apply_bulk("accept_suggestion", scope="page", page=1)
        self.assertEqual(log.counts()["accepted_suggestion"], 1)
        self.assertEqual(log.counts()["verified"], 0)

        # Single manual source-confirm on page 2 is distinct from accept_suggestion
        log.apply_single("p2-eq-1", "source_confirm")
        self.assertEqual(log.counts()["manual_source_confirmed"], 1)
        self.assertEqual(log.decisions["p2-eq-1"]["verified"], False)
        self.assertTrue(log.decisions["p2-eq-1"]["manual_source_confirmed"])

        # Cannot accept suggestion on item with no suggestion
        with self.assertRaisesRegex(ValueError, "no suggested fix"):
            log.apply_single("p1-eq-2", "accept_suggestion")

        # Bulk ignore across document overwrites 2 existing decisions
        doc_prev = log.preview_bulk("ignore_warning", scope="document")
        self.assertEqual(doc_prev["apply_count"], 5)
        self.assertEqual(doc_prev["overwrite_count"], 2)
        log.apply_bulk("ignore_warning", scope="document")
        self.assertEqual(log.counts()["ignored_warning"], 5)

        # Undo restores entire bulk operation atomically!
        self.assertEqual(log.undo(), 5)
        self.assertEqual(log.counts()["ignored_warning"], 0)
        self.assertEqual(log.counts()["accepted_suggestion"], 1)
        self.assertEqual(log.counts()["manual_source_confirmed"], 1)

        # Undo single source_confirm
        self.assertEqual(log.undo(), 1)
        self.assertEqual(log.counts()["manual_source_confirmed"], 0)

        # Stale detection excludes drifted item from export
        stale_map = dict(log.decisions)
        stale_map["p1-eq-1"] = dict(stale_map["p1-eq-1"], raw_sha256="0" * 64)
        log2 = review_gui.ReviewDecisionLog(items, initial_decisions=stale_map)
        self.assertEqual(log2.counts()["stale"], 1)
        self.assertNotIn("p1-eq-1", log2.export_items())

        # Save schema 2 (exclusive, refuses overwrite) & validate round-trip
        dec_path = self.root / "decisions-v2.json"
        review_gui.save_decisions(dec_path, self.pdf_sha, {}, items=log.export_items())
        with self.assertRaises(FileExistsError):
            review_gui.save_decisions(dec_path, self.pdf_sha, {}, items=log.export_items())
        pages_dict = {int(k): v for k, v in report["pages"].items()}
        self.assertEqual(accuracy.load_decisions(dec_path, self.pdf_sha, pages_dict), {})
        loaded_items = accuracy.load_item_decisions(dec_path, self.pdf_sha, pages_dict)
        self.assertIn("p1-eq-1", loaded_items)

        # Tampered verified=True must be rejected
        bad_path = self.root / "bad-verified.json"
        bad_payload = json.loads(dec_path.read_text(encoding="utf-8"))
        bad_payload["items"]["p1-eq-1"]["verified"] = True
        bad_path.write_text(json.dumps(bad_payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "self-assert verified"):
            accuracy.load_item_decisions(bad_path, self.pdf_sha, pages_dict)

    @unittest.skipUnless(HAVE_TEX, "XeLaTeX and Pandoc required")
    def test_offline_export_with_source_clip_fallback_and_partial_queue(self):
        raw1 = "Intro paragraph.\n\n$$F_1 = m a_1$$\n\n$$x = 2$$"
        bundle = self.root / "bundle"
        bundle.mkdir()
        (bundle / "review.json").write_text(json.dumps({
            "engine": "ocria",
            "source": str(self.pdf),
            "source_sha256": self.pdf_sha,
            "outline": {"1": {"chapter": "Test"}},
            "pages": {"1": {"page": 1, "raw_markdown": raw1, "warnings": []}},
        }), encoding="utf-8")
        raw_sha = accuracy.fingerprint(raw1)
        dec_path = self.root / "clip-decisions.json"
        # p1-eq-1 has bbox -> PNG crop figure fallback; p1-eq-2 unresolved (partial queue allowed!)
        review_gui.save_decisions(dec_path, self.pdf_sha, {}, items={
            "p1-eq-1": {
                "page": 1,
                "item_kind": "equation",
                "action": "keep_source_clip",
                "decision_state": "keep_source_clip",
                "raw_sha256": raw_sha,
                "original_expr": "F_1 = m a_1",
                "source_bbox": [100, 280, 700, 440],
                "verified": False,
                "manual_source_confirmed": False,
                "provenance": {"mode": "bulk", "scope": "page"},
            }
        })
        dest = self.root / "exported-clip"
        book.build(None, dest, from_cache=bundle, review_decisions=dec_path)
        self.assertTrue((dest / "notebook.pdf").is_file())
        self.assertEqual((dest / "source-1.md").read_text(encoding="utf-8"), raw1)
        out_review = json.loads((dest / "review.json").read_text(encoding="utf-8"))
        self.assertFalse(out_review["verified"])
        self.assertEqual(out_review["review_decision_summary"]["keep_source_clip"], 1)
        self.assertTrue(out_review["figures"]["1"])

        # Missing bbox case safely holds original page fallback without fabricating crop
        dec_nobox = self.root / "clip-nobox.json"
        review_gui.save_decisions(dec_nobox, self.pdf_sha, {}, items={
            "p1-eq-2": {
                "page": 1,
                "item_kind": "equation",
                "action": "keep_source_clip",
                "decision_state": "keep_source_clip",
                "raw_sha256": raw_sha,
                "original_expr": "x = 2",
                "source_bbox": None,
                "verified": False,
                "manual_source_confirmed": False,
                "provenance": {"mode": "single", "scope": "item"},
            }
        })
        dest_nobox = self.root / "exported-nobox"
        book.build(None, dest_nobox, from_cache=bundle, review_decisions=dec_nobox)
        nobox_review = json.loads((dest_nobox / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(nobox_review["original_pages"], [1])

    @unittest.skipUnless(HAVE_TEX, "XeLaTeX and Pandoc required")
    def test_review_gui_queue_tab_offline_smoke(self):
        import tkinter as tk
        from tkinter import ttk
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No Tk display")
        self.addCleanup(root.destroy)
        bundle = self.root / "gui-bundle"
        book.build(self.pdf, bundle, engine="digital", accuracy="fast")
        review_path = bundle / "review.json"
        data = json.loads(review_path.read_text(encoding="utf-8"))
        data["pages"]["1"].setdefault("inspection", {})["math_review"] = [{
            "equation": 1,
            "expression": "y = x + 1",
            "status": "review",
            "checks": [],
            "issues": ["Synthetic check"],
            "notation": {},
            "source_boxes": [[100, 280, 700, 440]],
            "alternatives": [{"bbox": [100, 280, 700, 440], "expression": "y = x - 1", "token_changes": []}],
        }]
        review_path.write_text(json.dumps(data), encoding="utf-8")

        win = review_gui.show_review(root, bundle, lambda _p: None)
        self.addCleanup(lambda: win.winfo_exists() and win.destroy())
        root.update()

        def walk(w):
            for c in w.winfo_children():
                yield c
                yield from walk(c)

        btn = lambda label: next(w for w in walk(win) if isinstance(w, ttk.Button) and str(w["text"]) == label)
        tk_errors = []
        root.report_callback_exception = lambda exc, val, tb: tk_errors.append(val)
        # Cancel bulk confirm changes nothing
        with patch("notebook_export.review_gui.messagebox.askyesno", return_value=False) as ask:
            btn("Bulk accept sug").invoke()
            self.assertTrue(ask.called)
        # Confirm bulk ignore then undo works without crashing or silent Tk errors
        with patch("notebook_export.review_gui.messagebox.askyesno", return_value=True):
            btn("Bulk ignore").invoke()
        btn("Undo").invoke()
        root.update()
        self.assertEqual(tk_errors, [])


class FastUnverifiedModeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = _make_synthetic_pdf(self.root / "fast.pdf", pages=2)
        patcher = patch.object(config, "NOTEBOOK_OUTPUT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_gui_and_cli_options_and_status(self):
        self.assertIn("fast-unverified", accuracy.MODES)
        self.assertEqual(accuracy.MODES[1], "fast")
        base = dict(source=str(self.pdf), output=str(self.root / "out"), engine="ocria",
                    slots="auto", mtp="4", accuracy="fast-unverified", theme="textbook")
        args = notebook_args(base)
        self.assertIn("--accuracy", args)
        self.assertIn("fast-unverified", args)
        # Blocks advanced options in fast-unverified
        with self.assertRaisesRegex(ValueError, "thorough or fidelity-first"):
            notebook_args(dict(base, independent=True))
        with self.assertRaisesRegex(ValueError, "thorough or fidelity-first"):
            notebook_args(dict(base, **{"retry-region": "0,0,100,100"}))
        status = summarize_export_status({
            "pages": {"1": {}},
            "verification_skipped": True,
            "original_pages": [],
            "review_flags_by_source_page": {},
            "warnings": [],
            "math_status_counts": {},
        })
        self.assertIn("UNVERIFIED FAST EXPORT", status)
        self.assertIn("distinct from ignored warnings", status)

    @unittest.skipUnless(HAVE_TEX, "XeLaTeX and Pandoc required")
    def test_fast_unverified_skips_checks_and_allows_later_verify_from_cache(self):
        bundle_fast = self.root / "fast-unverified-out"
        with patch.object(accuracy, "inspect", wraps=accuracy.inspect) as spy_inspect, \
                patch.object(source_evidence, "coverage_map", wraps=source_evidence.coverage_map) as spy_cov, \
                patch.object(source_evidence, "cached_layers", wraps=source_evidence.cached_layers) as spy_layers, \
                patch.object(book, "review_flags", wraps=book.review_flags) as spy_flags:
            t0 = time.perf_counter()
            book.build(self.pdf, bundle_fast, engine="digital", accuracy="fast-unverified")
            dt_unverified = time.perf_counter() - t0
            self.assertEqual(spy_inspect.call_count, 0)
            self.assertEqual(spy_cov.call_count, 0)
            self.assertEqual(spy_layers.call_count, 0)
            self.assertEqual(spy_flags.call_count, 0)

        rep = json.loads((bundle_fast / "review.json").read_text(encoding="utf-8"))
        self.assertFalse(rep["verified"])
        self.assertTrue(rep["verification_skipped"])
        self.assertEqual(rep["verification_status"], "skipped-unverified")
        self.assertEqual(rep["accuracy_mode"], "fast-unverified")
        self.assertEqual(rep["review_flags_status"], "skipped")
        self.assertIn("later_verify_command", rep)
        self.assertIn("UNVERIFIED FAST EXPORT", (bundle_fast / "notebook.md").read_text(encoding="utf-8"))
        self.assertIn("UNVERIFIED FAST EXPORT", (bundle_fast / "notebook.tex").read_text(encoding="utf-8"))
        self.assertTrue((bundle_fast / "source-1.md").is_file())

        # Matched synthetic offline timing vs fast and later thorough verify (NO OCR repeated)
        bundle_std_fast = self.root / "fast-out"
        t1 = time.perf_counter()
        book.build(self.pdf, bundle_std_fast, engine="digital", accuracy="fast")
        dt_fast = time.perf_counter() - t1

        bundle_verified = self.root / "verified-later-out"
        t2 = time.perf_counter()
        book.build(self.pdf, bundle_verified, from_cache=bundle_fast, accuracy="thorough")
        dt_thorough = time.perf_counter() - t2

        rep_later = json.loads((bundle_verified / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(rep_later["accuracy_mode"], "thorough")
        self.assertFalse(rep_later["verification_skipped"])
        self.assertEqual(rep_later["verification_status"], "unverified-draft")
        self.assertTrue((bundle_verified / "notebook.pdf").is_file())
        print(
            f"\n[Synthetic offline mode timing, 2p PDF] "
            f"fast-unverified={dt_unverified:.3f}s  fast={dt_fast:.3f}s  "
            f"later-thorough-from-cache={dt_thorough:.3f}s"
        )


if __name__ == "__main__":
    unittest.main()
