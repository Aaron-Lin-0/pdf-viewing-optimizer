"""Held-out synthetic control suite for grader repair validation.

Contains fresh mechanics, thermodynamics, controls, and linear algebra cases
distinct from the unit tests used while writing the repair. Includes negative
controls to verify conservative handling (no blanket flagging or false alarms).
"""
import unittest

from notebook_export import accuracy, engineering_math
from notebook_export import localvault_notebook_score as nb_score
from notebook_export import localvault_ocria_benchmark as benchmark
from tools import score_notebook_fidelity as fidelity

SHA = "c" * 64


def _eval(pages_ref, pages_hyp, *, flags_by_page=None, flags_by_object=None):
    report = {"source_sha256": SHA, "pages": pages_hyp}
    if flags_by_page is not None:
        report["review_flags_by_source_page"] = flags_by_page
    if flags_by_object is not None:
        report["review_flags_by_object"] = flags_by_object
    reference = {"source_sha256": SHA, "independently_reviewed": True, "pages": pages_ref}
    return fidelity.evaluate(report, reference)


class HeldOutPositiveAndNegativeControls(unittest.TestCase):
    def test_negative_control_clean_multipage_physics_notes(self):
        ref_p1 = "Assume steady flow.\n\n$$\\dot{m} = \\rho A v$$\n\n$$p + \\frac{1}{2}\\rho v^2 = p_0$$"
        hyp_p1 = "Assume steady flow.\n\n$$\\dot{m} = \\rho A v$$\n\n$$p + \\frac{1}{2}\\rho v^2 = p_0$$"
        ref_p2 = r"![drawing: control volume](assets/p2.png)" + "\n\n$$\\vec{F}^2 = m^2 \\vec{a}^2$$"
        hyp_p2 = r"![drawing: control volume](assets/p2.png)" + "\n\n$$\\vec{F}^2 = m^2 \\vec{a}^2$$"
        res = _eval(
            {
                "1": {"kind": "handwritten", "markdown": ref_p1, "consequential_error": False, "errors": []},
                "2": {"kind": "mixed", "markdown": ref_p2, "consequential_error": False, "errors": []},
            },
            {
                "1": {"raw_markdown": hyp_p1},
                "2": {"raw_markdown": hyp_p2},
            },
        )
        self.assertEqual(res["metrics"]["exact_equation_recall"], 1.0)
        self.assertEqual(res["metrics"]["exact_equation_precision"], 1.0)
        self.assertEqual(res["metrics"]["strict_equation_recall"], 1.0)
        self.assertEqual(res["metrics"]["ordered_equation_recall"], 1.0)
        self.assertEqual(res["metrics"]["math_token_error_rate"], 0.0)
        self.assertEqual(res["totals"]["unsupported_diagram_claims"], 0)
        self.assertEqual(res["totals"]["short_negation_flips"], 0)
        for n in ("1", "2"):
            self.assertEqual(res["pages"][n]["faults"], [])
            self.assertEqual(res["pages"][n]["axes"]["source_fidelity"], "exact_literal")
            self.assertEqual(res["pages"][n]["axes"]["safe_fallback"], "published")

    def test_negative_control_matrix_inside_aligned_not_corrupted(self):
        md = r"$$\begin{pmatrix} a & b \\ c & d \end{pmatrix} \begin{pmatrix} x \\ y \end{pmatrix} = \begin{pmatrix} 1 \\ 2 \end{pmatrix}$$"
        res = _eval(
            {"1": {"kind": "printed", "markdown": md}},
            {"1": {"raw_markdown": md}},
        )
        self.assertEqual(res["totals"]["equations"], 1)
        self.assertEqual(res["metrics"]["exact_equation_recall"], 1.0)
        self.assertEqual(res["pages"]["1"]["faults"], [])

    def test_heldout_relative_frame_and_pre_superscript_swaps(self):
        res1 = _eval(
            {"1": {"kind": "handwritten", "markdown": r"$$^{I}\vec{a}_P = ^{I}\vec{a}_O + \vec{\omega}^{B/N} \times \vec{r}$$"}},
            {"1": {"raw_markdown": r"$$^{B}\vec{a}_P = ^{I}\vec{a}_O + \vec{\omega}^{N/B} \times \vec{r}$$"}},
        )
        self.assertIn("vector_or_frame_superscript_mismatch", res1["pages"]["1"]["faults"])
        self.assertEqual(res1["pages"]["1"]["axes"]["math_equivalence"], "not_equiv")
        self.assertEqual(res1["metrics"]["exact_equation_recall"], 0.0)

    def test_heldout_aligned_multiline_omission_and_sign_drop(self):
        ref = "\\begin{aligned}\nQ &= m c_p \\Delta T \\\\\nW &= -\\int P\\,dV \\\\\n\\Delta U &= Q + W\n\\end{aligned}"
        hyp = "\\begin{aligned}\nQ &= m c_p \\Delta T \\\\\nW &= \\int P\\,dV\n\\end{aligned}"
        res = _eval(
            {"1": {"kind": "handwritten", "markdown": f"$${ref}$$"}},
            {"1": {"raw_markdown": f"$${hyp}$$"}},
        )
        self.assertEqual(res["totals"]["equations"], 3)
        self.assertEqual(res["totals"]["hyp_equations"], 2)
        self.assertEqual(res["totals"]["missing_or_changed"], 2)  # 1 omitted + 1 sign-dropped
        self.assertIn("omitted_intermediate_sign", res["pages"]["1"]["faults"])
        self.assertIn("omitted_equation", res["pages"]["1"]["faults"])

    def test_heldout_short_negation_flip_and_clean_control(self):
        res_flip = _eval(
            {"1": {"kind": "printed", "markdown": "Assume steady."}},
            {"1": {"raw_markdown": "Assume not steady."}},
        )
        self.assertIn("short_negation_flip", res_flip["pages"]["1"]["faults"])

        res_clean = _eval(
            {"1": {"kind": "printed", "markdown": "Assume steady."}},
            {"1": {"raw_markdown": "Assume steady."}},
        )
        self.assertEqual(res_clean["totals"]["short_negation_flips"], 0)
        self.assertEqual(res_clean["pages"]["1"]["axes"]["source_fidelity"], "exact_literal")

    def test_heldout_diagram_claim_and_mermaid_hallucination(self):
        hyp = (
            "![drawing: curve is strictly monotonic increasing with slope 3.2 at (4, 1)]\n\n"
            "```mermaid\ngraph LR\nA --> B\n```"
        )
        res = _eval(
            {"1": {"kind": "mixed", "markdown": "![drawing: sketch of curve]"}},
            {"1": {"raw_markdown": hyp}},
        )
        self.assertIn("unsupported_diagram_claim", res["pages"]["1"]["faults"])
        kinds = {c["kind"] for c in res["pages"]["1"]["diagram_claims"]}
        self.assertIn("qualitative_graph_claim", kinds)
        self.assertIn("numeric_claim_in_caption", kinds)
        self.assertIn("unsupported_mermaid_diagram", kinds)

    def test_heldout_mixed_targeted_and_untargeted_warnings(self):
        res = _eval(
            {
                "1": {
                    "kind": "handwritten",
                    "markdown": "$$x = a - b$$\n\n$$\\dot{y} = z$$",
                    "errors": [
                        {"target": "equation:1", "kind": "sign"},
                        {"target": "equation:2", "kind": "dot"},
                    ],
                }
            },
            {
                "1": {
                    "raw_markdown": "$$x = a + b$$\n\n$$y = z$$",
                    "inspection": {
                        "issues": [
                            "Equation 1: sign flip detected",
                            "p1-f1: unresolved crop",
                        ]
                    },
                }
            },
        )
        self.assertEqual(res["totals"]["object_flag_tp"], 1)
        self.assertEqual(res["totals"]["object_flag_fn"], 1)
        self.assertEqual(res["totals"]["object_flag_fp"], 1)
        self.assertAlmostEqual(res["metrics"]["object_flag_recall"], 0.5)
        self.assertAlmostEqual(res["metrics"]["object_flag_precision"], 0.5)

    def test_heldout_wrong_handwriting_preserved_vs_silently_fixed(self):
        res_kept = _eval(
            {"1": {"kind": "handwritten", "markdown": "$$7 \\times 8 = 54$$"}},
            {"1": {"raw_markdown": "$$7 \\times 8 = 54$$"}},
        )
        self.assertEqual(res_kept["pages"]["1"]["axes"]["semantic_correctness"], "source_error_preserved")
        self.assertEqual(res_kept["totals"]["silent_source_error_fixes"], 0)

        res_fixed = _eval(
            {"1": {"kind": "handwritten", "markdown": "$$7 \\times 8 = 54$$"}},
            {"1": {"raw_markdown": "$$7 \\times 8 = 56$$"}},
        )
        self.assertEqual(res_fixed["pages"]["1"]["axes"]["semantic_correctness"], "silent_source_error_fix")
        self.assertEqual(res_fixed["totals"]["silent_source_error_fixes"], 1)

    def test_heldout_benign_algebraic_unknown_not_overclaimed(self):
        # A genuine trigonometric/factoring identity outside the bounded safe checker
        # must report Axis B = "unknown" (neither blindly equiv nor blindly wrong!).
        res = _eval(
            {"1": {"kind": "printed", "markdown": "$$f(x) = (x+1)(x-1)$$"}},
            {"1": {"raw_markdown": "$$f(x) = x^2 - 1$$"}},
        )
        self.assertEqual(res["pages"]["1"]["axes"]["source_fidelity"], "error")
        self.assertEqual(res["pages"]["1"]["axes"]["math_equivalence"], "unknown")
        self.assertEqual(res["pages"]["1"]["axes"]["semantic_correctness"], "unknown")

    def test_heldout_currency_and_short_prose_negative_controls(self):
        self.assertIsNone(benchmark.completion_problem("Total cost is $12 and tax is $3."))
        self.assertIsNone(accuracy.repeated_span("Step 1\n\nStep 1"))
        self.assertEqual(
            nb_score.score(
                [{"kind": "math", "value": r"x = \frac{1}{2}"}],
                [{"label": "half", "expected": [r"x = \dfrac{1}{2}"]}],
            )["strict_hits"],
            1,
        )
        # Engineering math: bare symbol unaffected when both lines keep \bar{T}
        rows = engineering_math.analyze([r"\bar{T}=300", r"\bar{T}=310"])
        self.assertFalse(any("accent" in s for s in rows[1]["issues"]))


if __name__ == "__main__":
    unittest.main()
