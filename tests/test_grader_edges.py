"""Edge-case regression tests for tools.score_notebook_fidelity.classify_equation_pair.

Uses only stdlib unittest and synthetic mathematical expressions.
"""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.score_notebook_fidelity import classify_equation_pair


class TestGraderEdges(unittest.TestCase):
    def test_harmless_whitespace_controls(self):
        literal = classify_equation_pair(r"u + v = w", r"  u+v =   w  ")
        self.assertEqual(literal["source_fidelity"], "exact_literal")
        self.assertEqual(literal["math_equivalence"], "exact")
        self.assertEqual(literal["faults"], [])
        self.assertEqual(literal["token_edits"], 0)

        spaced = classify_equation_pair(r"u + v = w", r"u \, + \; v \quad = w")
        self.assertEqual(spaced["source_fidelity"], "presentation_variant")
        self.assertEqual(spaced["math_equivalence"], "presentation_equiv")
        self.assertEqual(spaced["token_edits"], 0)

    def test_sign_change_in_nested_grouping(self):
        res = classify_equation_pair(r"\frac{a - (b + c)}{d}", r"\frac{a - (b - c)}{d}")
        self.assertNotEqual(res["source_fidelity"], "exact_literal")
        self.assertEqual(res["source_fidelity"], "error")
        self.assertEqual(res["math_equivalence"], "not_equiv")
        self.assertIn("sign_mismatch", res["faults"])

    def test_negated_fraction_multi_term_numerator_sign_flip(self):
        # -(p + (q + r))/s != (-p + (q + r))/s because the minus sign is not distributed.
        res = classify_equation_pair(
            r"-\frac{p + (q + r)}{s}",
            r"\frac{-p + (q + r)}{s}",
        )
        self.assertNotEqual(res["source_fidelity"], "exact_literal")
        self.assertEqual(res["source_fidelity"], "error")
        self.assertNotEqual(res["math_equivalence"], "bounded_algebraic_equiv")

    def test_single_atom_sign_transfer_and_power_scope(self):
        ref = r"-\frac{p}{q}"
        hyp = r"\frac{-p}{q}"
        self.assertEqual(classify_equation_pair(ref,hyp)["math_equivalence"],"bounded_algebraic_equiv")
        for a,b in [(ref,hyp),(hyp,ref)]:
            self.assertNotEqual(classify_equation_pair(a+"^2",b+"^2")["math_equivalence"],
                                "bounded_algebraic_equiv")

    def test_negated_fraction_trailing_term_mutation(self):
        cases = (
            ("flipped_tail_sign", r"-\frac{p}{q} + s", r"\frac{-p}{q} - s"),
            ("changed_tail_constant", r"-\frac{p}{q} + s", r"\frac{-p}{q} + 999"),
        )
        for name, ref, hyp in cases:
            with self.subTest(case=name):
                res = classify_equation_pair(ref, hyp)
                self.assertNotEqual(res["source_fidelity"], "exact_literal")
                self.assertEqual(res["source_fidelity"], "error")
                self.assertNotEqual(res["math_equivalence"], "bounded_algebraic_equiv")

    def test_repeated_and_swapped_subscripts(self):
        ctrl = classify_equation_pair(r"x_{i} + x_{i}", r"x_i + x_i")
        self.assertEqual(ctrl["source_fidelity"], "presentation_variant")
        self.assertEqual(ctrl["math_equivalence"], "presentation_equiv")

        changed = classify_equation_pair(r"x_{i} + x_{i}", r"x_{i} + x_{j}")
        self.assertNotEqual(changed["source_fidelity"], "exact_literal")
        self.assertEqual(changed["source_fidelity"], "error")
        self.assertTrue(changed["faults"])

        swapped = classify_equation_pair(r"x_{i} y_{j}", r"x_{j} y_{i}")
        self.assertNotEqual(swapped["source_fidelity"], "exact_literal")
        self.assertEqual(swapped["source_fidelity"], "error")
        self.assertTrue(
            swapped["faults"],
            f"Expected at least one fault for swapped subscripts, got {swapped}",
        )

    def test_accent_mutations_and_control(self):
        ctrl = classify_equation_pair(r"\hat{w} + \vec{r}", r"\hat w + \vec r")
        self.assertEqual(ctrl["source_fidelity"], "presentation_variant")
        self.assertEqual(ctrl["math_equivalence"], "presentation_equiv")

        for name, ref, hyp in (
            ("dropped_accent", r"\hat{w} + v", r"w + v"),
            ("changed_accent", r"\hat{w} + v", r"\tilde{w} + v"),
            ("nested_accent_drop", r"\overline{\hat{z}}", r"\overline{z}"),
        ):
            with self.subTest(case=name):
                res = classify_equation_pair(ref, hyp)
                self.assertNotEqual(res["source_fidelity"], "exact_literal")
                self.assertEqual(res["source_fidelity"], "error")
                self.assertIn("vector_or_accent_mismatch", res["faults"])


if __name__ == "__main__":
    unittest.main()
