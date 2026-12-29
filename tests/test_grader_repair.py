"""Regression tests for repaired grading, accuracy, notation, and safe math fallback logic.

Uses synthetic fixtures only. No real OCR output, private PDFs, network, or GPU.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from notebook_export import accuracy, engineering_math
from notebook_export import localvault_latex as lv_latex
from notebook_export import localvault_notebook_score as nb_score
from notebook_export import localvault_notebook_vision as vision
from notebook_export import localvault_ocria_benchmark as benchmark
from notebook_export import localvault_ocria_render as renderer
from tools import score_notebook_fidelity as fidelity


SHA = "a" * 64


def _make_pair(ref_md, hyp_md, *, kind="handwritten", ref_extra=None, page_extra=None, report_extra=None):
    ref_page = {"kind": kind, "markdown": ref_md}
    if ref_extra:
        ref_page.update(ref_extra)
    hyp_page = {"raw_markdown": hyp_md}
    if page_extra:
        hyp_page.update(page_extra)
    report = {"source_sha256": SHA, "pages": {"1": hyp_page}}
    if report_extra:
        report.update(report_extra)
    reference = {"source_sha256": SHA, "independently_reviewed": True, "pages": {"1": ref_page}}
    return report, reference


class ScoreNotebookFidelityRepairTests(unittest.TestCase):
    def test_comment_and_caption_math_cannot_satisfy_body_equations(self):
        ref_md = "$$F=ma$$"
        hyp_md = '<!-- lv-figure: {"caption":"$F=ma$"} -->\n![drawing: $F=ma$ slope 5 max at (2, 5)]'
        report, ref = _make_pair(ref_md, hyp_md)
        res = fidelity.evaluate(report, ref)
        self.assertEqual(res["schema_version"], 3)
        self.assertEqual(res["metrics"]["exact_equation_recall"], 0.0)
        self.assertIsNone(res["metrics"]["exact_equation_precision"])
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 2)
        self.assertGreaterEqual(res["totals"]["unsupported_diagram_claims"], 1)
        self.assertIn("comment_or_caption_math_leak", res["pages"]["1"]["faults"])
        self.assertIn("unsupported_diagram_claim", res["pages"]["1"]["faults"])
        self.assertEqual(res["pages"]["1"]["axes"]["source_fidelity"], "error")

    def test_precision_recall_f1_and_ordered_multiplicity(self):
        ref_md = "$$a=1$$\n\n$$b=2$$"
        hyp_md = "$$b=2$$\n\n$$a=1$$\n\n$$a=1$$"
        report, ref = _make_pair(ref_md, hyp_md)
        res = fidelity.evaluate(report, ref)
        m = res["metrics"]
        t = res["totals"]
        self.assertEqual(m["exact_equation_recall"], 1.0)
        self.assertAlmostEqual(m["exact_equation_precision"], 2 / 3)
        self.assertAlmostEqual(m["exact_equation_f1"], 4 / 5)
        self.assertEqual(m["ordered_equation_recall"], 0.5)
        self.assertAlmostEqual(m["ordered_equation_precision"], 1 / 3)
        self.assertEqual(t["duplicated_equations"], 1)
        self.assertEqual(t["reordered_equations"], 1)
        self.assertGreaterEqual(t["equation_order_edits"], 2)
        self.assertIn("duplicated_equation", res["pages"]["1"]["faults"])
        self.assertIn("reordered_equations", res["pages"]["1"]["faults"])

    def test_math_token_error_rate_no_end_dilution_and_no_cross_eq_merge(self):
        report, ref = _make_pair("$$x=-1$$", "$$x=1$$")
        res = fidelity.evaluate(report, ref)
        self.assertEqual(res["totals"]["math_edits"], 1)
        self.assertEqual(res["totals"]["math_tokens"], 4)
        self.assertAlmostEqual(res["metrics"]["math_token_error_rate"], 0.25)
        self.assertEqual(res["totals"]["legacy_math_tokens_with_end"], 5)
        self.assertAlmostEqual(res["metrics"]["legacy_math_token_error_rate_with_end"], 0.20)

        # Prevent cross-equation token merge when separator token is removed
        report2, ref2 = _make_pair("$$a=1$$\n\n$$b=2$$", "$$a=1b$$\n\n$$=2$$")
        res2 = fidelity.evaluate(report2, ref2)
        self.assertEqual(res2["totals"]["math_edits"], 2)
        self.assertEqual(res2["totals"]["math_tokens"], 6)
        self.assertAlmostEqual(res2["metrics"]["math_token_error_rate"], 2 / 6)

    def test_object_level_warning_matching_rejects_unrelated_page_warning(self):
        # Unrelated figure warning on a page with an unflagged sign error
        report, ref = _make_pair(
            "$$x=a-b$$",
            "$$x=a+b$$",
            ref_extra={
                "consequential_error": True,
                "errors": [{"target": "equation:1", "kind": "sign"}],
            },
            page_extra={"inspection": {"issues": ["p1-f1: Unresolved figure"]}},
            report_extra={"review_flags_by_source_page": {"1": ["figure"]}},
        )
        res = fidelity.evaluate(report, ref)
        # Legacy page-level metric is preserved (and explicitly deprecated)
        self.assertEqual(res["metrics"]["page_flag_recall"], 1.0)
        # Repaired object-level metric refuses to credit the unrelated figure warning
        self.assertEqual(res["metrics"]["object_flag_recall"], 0.0)
        self.assertEqual(res["metrics"]["object_flag_precision"], 0.0)
        self.assertEqual(res["totals"]["object_flag_fn"], 1)
        self.assertEqual(res["totals"]["object_flag_fp"], 1)
        self.assertEqual(res["totals"]["unrelated_page_warnings"], 1)

        # Now match the actual error object and category
        report_ok, ref_ok = _make_pair(
            "$$x=a-b$$",
            "$$x=a+b$$",
            ref_extra={"errors": [{"target": "equation:1", "kind": "sign"}]},
            page_extra={"inspection": {"issues": ["Equation 1: sign mismatch"]}},
        )
        res_ok = fidelity.evaluate(report_ok, ref_ok)
        self.assertEqual(res_ok["metrics"]["object_flag_recall"], 1.0)
        self.assertEqual(res_ok["metrics"]["object_flag_precision"], 1.0)

        # Wrong category on same equation target must NOT count as TP
        report_cat, ref_cat = _make_pair(
            "$$x=a-b$$",
            "$$x=a+b$$",
            ref_extra={"errors": [{"target": "equation:1", "kind": "sign"}]},
            page_extra={"review_findings": [{"target": "equation:1", "kind": "diagram"}]},
        )
        res_cat = fidelity.evaluate(report_cat, ref_cat)
        self.assertEqual(res_cat["metrics"]["object_flag_recall"], 0.0)
        self.assertEqual(res_cat["totals"]["object_flag_fp"], 1)

    def test_orthogonal_axes_and_explicit_unknowns(self):
        # 1. Presentation variant != strict literal
        report, ref = _make_pair(r"$$\dot{x}=\left|y\right|$$", r"$$\dot x = |y|$$")
        res = fidelity.evaluate(report, ref)
        self.assertEqual(res["pages"]["1"]["axes"]["source_fidelity"], "presentation_variant")
        self.assertEqual(res["pages"]["1"]["axes"]["math_equivalence"], "presentation_equiv")
        self.assertEqual(res["pages"]["1"]["axes"]["semantic_correctness"], "unknown")
        self.assertEqual(res["metrics"]["exact_equation_recall"], 1.0)
        self.assertEqual(res["metrics"]["strict_equation_recall"], 0.0)

        # 2. Bounded algebraic equivalence (a+b=c vs b+a=c) is math_rewrite, NOT exact_literal
        report_eq, ref_eq = _make_pair("$$a+b=c$$", "$$b+a=c$$")
        res_eq = fidelity.evaluate(report_eq, ref_eq)
        self.assertEqual(res_eq["pages"]["1"]["axes"]["source_fidelity"], "math_rewrite")
        self.assertEqual(res_eq["pages"]["1"]["axes"]["math_equivalence"], "bounded_algebraic_equiv")
        self.assertEqual(res_eq["metrics"]["exact_equation_recall"], 0.0)

        # 3. Silent fix of wrong handwritten arithmetic is CRITICAL on Axis C
        report_fix, ref_fix = _make_pair("$$2+3=6$$", "$$2+3=5$$")
        res_fix = fidelity.evaluate(report_fix, ref_fix)
        self.assertEqual(res_fix["pages"]["1"]["axes"]["semantic_correctness"], "silent_source_error_fix")
        self.assertEqual(res_fix["totals"]["silent_source_error_fixes"], 1)

        # 4. Safe fallback axis distinguishes retained vs dropped vs unknown
        for extra, expected_d in [
            ({"inspection": {"presentation": "original"}, "original_page_retained": True}, "safe_fallback"),
            ({"inspection": {"presentation": "original"}, "original_page_retained": False}, "corrupted_fallback"),
            ({"inspection": {"presentation": "original"}}, "unknown"),
        ]:
            rep, rf = _make_pair("$$x=1$$", "$$x=2$$", page_extra=extra)
            out = fidelity.evaluate(rep, rf)
            self.assertEqual(out["pages"]["1"]["axes"]["safe_fallback"], expected_d)

    def test_frame_superscripts_dots_boxed_denominator_negation_incomplete(self):
        # Coordinate-frame superscript mismatch (distinct from boxed frames)
        for ref_s, hyp_s, expected_fault in [
            (r"$$^{B}\vec{r}=x$$", r"$$^{N}\vec{r}=x$$", "vector_or_frame_superscript_mismatch"),
            (r"$$\vec{r}^{B}=\vec{v}$$", r"$$\vec{r}^{A}=\vec{v}$$", "vector_or_frame_superscript_mismatch"),
            (r"$$\vec{\omega}^{B/N}=k$$", r"$$\vec{\omega}=k$$", "vector_or_frame_superscript_mismatch"),
            (r"$$\boxed{x=1}$$", r"$$x=1$$", "boxed_frame_mismatch"),
            (r"$$\dot{x}=v$$", r"$$x=v$$", "dot_derivative_mismatch"),
            (r"$$\vec{F}=m\vec{a}$$", r"$$F=ma$$", "vector_or_accent_mismatch"),
            (r"$$y=\frac{1}{a+b}$$", r"$$y=\frac{1}{a}+b$$", "denominator_grouping_error"),
            (r"$$y=1/(a+b)$$", r"$$y=1/a+b$$", "denominator_grouping_error"),
        ]:
            with self.subTest(ref_s=ref_s, hyp_s=hyp_s):
                rep, rf = _make_pair(ref_s, hyp_s)
                res = fidelity.evaluate(rep, rf)
                self.assertIn(expected_fault, res["pages"]["1"]["faults"])

        # Short negated prose
        rep_n, rf_n = _make_pair("Neglect friction.", "Do not neglect friction.")
        res_n = fidelity.evaluate(rep_n, rf_n)
        self.assertIn("short_negation_flip", res_n["pages"]["1"]["faults"])
        self.assertEqual(res_n["totals"]["short_negation_flips"], 1)

        # Inline non-equality math
        rep_in, rf_in = _make_pair(r"Term $\dot{x}$ and $\frac{1}{2x}$", r"Term $x$ and $\frac{1}{2}+x$")
        res_in = fidelity.evaluate(rep_in, rf_in)
        self.assertEqual(res_in["totals"]["equations"], 2)
        self.assertIn("dot_derivative_mismatch", res_in["pages"]["1"]["faults"])
        self.assertIn("denominator_grouping_error", res_in["pages"]["1"]["faults"])

        # Incomplete output (unclosed delimiter & sentinel)
        rep_u, rf_u = _make_pair("$$x=-1$$", "A valid start\n\n$$x=-")
        res_u = fidelity.evaluate(rep_u, rf_u)
        self.assertIn("unbalanced_or_truncated_math", res_u["pages"]["1"]["faults"])
        self.assertEqual(res_u["totals"]["incomplete_output"], 1)

    def test_backward_compat_with_existing_evidence_and_integrity_contracts(self):
        # Mirrors test_notebook_evidence.test_full_page_benchmark_mutations_and_controls
        draft = {
            "source_sha256": "f" * 64,
            "pages": {
                "1": {"raw_markdown": "Known $x_1+y$ and $v^2$"},
                "2": {"raw_markdown": "Control $1=1$"},
                "3": {"raw_markdown": "Unclear"},
            },
            "review_flags_by_source_page": {"1": ["sign"]},
        }
        reference = {
            "independently_reviewed": True,
            "source_sha256": "f" * 64,
            "pages": {
                "1": {"kind": "handwritten", "markdown": "Known $x_1-y$ and $v^2$", "consequential_error": True},
                "2": {"kind": "printed", "markdown": "Control $1=1$", "consequential_error": False},
                "3": {"exclude": "unreadable"},
            },
        }
        result = fidelity.evaluate(draft, reference)
        self.assertEqual(result["totals"]["math_edits"], 1)
        self.assertEqual(result["metrics"]["exact_equation_recall"], 2 / 3)
        self.assertEqual(result["metrics"]["page_flag_recall"], 1)
        self.assertIsNone(result["metrics"]["mixed_error_rate"])
        # Object-level warning metric explicitly reports unknown (not inflated TP!)
        self.assertIsNone(result["metrics"]["object_flag_recall"])
        self.assertGreaterEqual(result["totals"]["object_flag_unknown"], 1)

        # Mirrors test_notebook_integrity.test_brackets_and_bad_confidence
        raw = r"$$a=1$$ and \[b=-2\] plus \(c=3\)"
        self.assertEqual(accuracy.equations(raw), ["a=1", "b=-2", "c=3"])
        self.assertEqual(accuracy.retry_omissions(raw.replace("-2", "2"), [raw]), ["b=-2"])
        report = fidelity.evaluate(
            dict(source_sha256="a" * 64, pages={"1": dict(raw_markdown=raw)}),
            dict(
                source_sha256="a" * 64,
                independently_reviewed=True,
                pages={"1": dict(kind="handwritten", markdown=raw.replace("-2", "2"))},
            ),
        )
        self.assertLess(report["metrics"]["exact_equation_recall"], 1)


class NotebookScoreAccuracyEngineeringMathTests(unittest.TestCase):
    def test_notebook_score_normalization_and_unlisted_critical_mutations(self):
        self.assertEqual(nb_score.VERSION, 5)
        self.assertEqual(nb_score.normalize(r"\dot{x}"), nb_score.normalize(r"\dot x"))
        self.assertEqual(nb_score.normalize(r"\left|x\right|"), nb_score.normalize(r"|x|"))
        self.assertEqual(nb_score.normalize(r"\left\|v\right\|"), nb_score.normalize(r"\|v\|"))
        # Must NOT collapse dot, boxed, or frame superscript
        self.assertNotEqual(nb_score.normalize(r"\dot{x}"), nb_score.normalize("x"))
        self.assertNotEqual(nb_score.normalize(r"\boxed{x=1}"), nb_score.normalize("x=1"))
        self.assertNotEqual(nb_score.normalize(r"^{B}\vec{r}"), nb_score.normalize(r"^{N}\vec{r}"))

        # Sign flip is classified as wrong (not merely review)
        got = nb_score.score(
            [{"kind": "math", "value": "y = mx - b"}],
            [{"label": "line", "expected": ["y = mx + b"]}],
        )
        self.assertEqual(got["wrong"], ["line"])
        self.assertEqual(got["evidence"][0]["status"], "wrong")
        self.assertIn("sign_mismatch", got["evidence"][0]["wrong_reasons"]["1"])

        # Genuinely ambiguous alternative stays review
        amb = nb_score.score(
            [{"kind": "math", "value": "x = 3"}],
            [{"label": "val", "expected": ["x = 1"]}],
        )
        self.assertEqual(amb["wrong"], [])
        self.assertEqual(amb["evidence"][0]["status"], "review")

    def test_accuracy_module_fixes(self):
        # Comment/caption math excluded
        self.assertEqual(accuracy.equations('<!-- lv-figure: {"caption":"$F=ma$"} -->\n![fig: $E=mc^2$]'), [])
        # Inline non-equality math included, bare variable prose excluded
        self.assertEqual(accuracy.equations(r"Term $\dot{x}$ and $\frac{1}{2x}$ where $t$ is time."), [r"\dot{x}", r"\frac{1}{2x}"])
        # 2x consecutive short equation duplicate detected
        self.assertEqual(accuracy.repeated_span("$$E=mc^2$$\n\n$$E=mc^2$$"), [1, 2])
        # retry_omissions preserves multiplicity
        self.assertEqual(accuracy.retry_omissions("$$a=1$$", ["$$a=1$$\n\n$$a=1$$"]), ["a=1"])
        # Overlapping regions do NOT double-count, single-region duplicate IS caught
        no_dup = accuracy.compare_readings("$$V_1=2$$", [{"markdown": "$$V_{1}=2$$ $$V_2=3$$"}] * 2)
        self.assertEqual(no_dup, {"shared_distinct": 1, "full_only": [], "region_only": ["V_2=3"]})
        has_dup = accuracy.compare_readings("$$V_1=2$$", [{"markdown": "$$V_1=2$$ $$V_1=2$$"}])
        self.assertEqual(has_dup["region_only"], ["V_1=2"])
        # Short negated prose caught
        prose_diff = accuracy.compare_prose("Neglect friction.", [{"markdown": "Do not neglect friction."}])
        self.assertTrue(prose_diff["region_only"])
        # Unclosed math caught
        self.assertTrue(any("Unclosed" in s for s in accuracy.math_checks("A valid start\n\n$$x=-")))
        # Expanded diagram keywords caught
        f = {"figure_id": "p1-f1", "asset_type": "png_crop", "caption": "concave curve with asymptote at (2, 5)"}
        audit = accuracy.inspect("![drawing: concave curve]", [f], [], [])
        self.assertTrue(any("graph interpretation" in s for s in audit["issues"]))

    def test_engineering_math_dot_and_frame_continuity(self):
        rows = engineering_math.analyze([r"\dot{x}=v", r"x=v"])
        self.assertTrue(any("dot-derivative" in s for s in rows[1]["issues"]))
        # Legitimate kinematics: \dot{x}=v followed by \ddot{x}=a must NOT false-flag
        kin = engineering_math.analyze([r"\dot{x}=v", r"\ddot{x}=a"])
        self.assertFalse(any("dot-derivative" in s for s in kin[1]["issues"]))
        # Coordinate-frame superscript change on vector IS flagged
        fr = engineering_math.analyze([r"\vec{v}^A=u", r"\vec{v}^B=u"])
        self.assertTrue(any("coordinate frame" in s for s in fr[1]["issues"]))
        # Numeric power on vector must NOT false-flag as frame change
        pw = engineering_math.analyze([r"\vec{v}^2=u", r"\vec{v}^2=w"])
        self.assertFalse(any("coordinate frame" in s for s in pw[1]["issues"]))


class SafeSanitizerAndCompletionTests(unittest.TestCase):
    def test_vision_latex_rejects_bare_scripts(self):
        for bad in ("x^", "a_", "x^{}", "a_{ }", "x^_"):
            with self.subTest(bad=bad):
                self.assertIsNone(vision.latex("math", bad))
        for good in ("x^2", "x_i", r"\sum_{i=1}^n a_i", r"x\#y", r"^{B}\vec{r}"):
            with self.subTest(good=good):
                self.assertIsNotNone(vision.latex("math", good))

    def test_balance_left_right_preserves_row_break(self):
        fixed = lv_latex._balance_left_right(r"\\left( x \right)")
        self.assertTrue(fixed.startswith(r"\\left("))
        # Valid \left( x \right) stays intact
        self.assertEqual(lv_latex._balance_left_right(r"\left( x \right)"), r"\left( x \right)")

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc required")
    def test_renderer_refuses_silent_denominator_regrouping(self):
        warnings = []
        tex = renderer.convert(r"$$\frac{1}{a+b+c$$", warnings)
        self.assertIn(r"\checkline{", tex)
        self.assertNotIn(r"\formula{\frac{1}{a+b+c}}", tex)
        self.assertTrue(warnings)

    def test_completion_problem_catches_unclosed_math_and_rows_ignores_caption_math(self):
        self.assertIsNotNone(benchmark.completion_problem("A valid start\n\n$$x=-"))
        self.assertIsNotNone(benchmark.completion_problem(r"\[x = a + b"))
        self.assertIsNone(benchmark.completion_problem("The price is $5 today.\n\n$$x=2$$"))
        rows = benchmark.rows_from_markdown("![drawing: $F=ma$]\n\n$$E=mc^2$$")
        math_rows = [r for r in rows if r["kind"] == "math"]
        self.assertEqual(math_rows, [{"kind": "math", "value": "E=mc^2"}])


class ScoreCLITests(unittest.TestCase):
    def test_cli_entry_point_and_exclusive_output(self):
        report, ref = _make_pair("$$x=-1$$", "$$x=1$$")
        script = Path(__file__).resolve().parents[1] / "tools" / "score_notebook_fidelity.py"
        with tempfile.TemporaryDirectory() as tmp:
            rep_p = Path(tmp) / "report.json"
            ref_p = Path(tmp) / "ref.json"
            out_p = Path(tmp) / "out.json"
            rep_p.write_text(json.dumps(report), encoding="utf-8")
            ref_p.write_text(json.dumps(ref), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(rep_p), str(ref_p), "--output", str(out_p)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out_p.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 3)
            self.assertAlmostEqual(data["metrics"]["math_token_error_rate"], 0.25)
            self.assertIn("report_sha256", data)
            self.assertIn("reference_sha256", data)
            # Refuses to overwrite existing output artifact
            proc2 = subprocess.run(
                [sys.executable, str(script), str(rep_p), str(ref_p), "--output", str(out_p)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc2.returncode, 0)


if __name__ == "__main__":
    unittest.main()
