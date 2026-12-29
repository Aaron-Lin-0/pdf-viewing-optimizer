"""Follow-up regression tests for caption/comment scoring, HTML table evaluation,
unsupported/unscored structures, and sequence-aligned equation diagnostics.

Uses synthetic fixtures only. No real OCR output, private PDFs, network, or GPU.
"""
import unittest

from tools import score_notebook_fidelity as fidelity

SHA = "d" * 64


def _eval(ref_md, hyp_md, *, kind="mixed", ref_extra=None, page_extra=None):
    ref_page = {"kind": kind, "markdown": ref_md}
    if ref_extra:
        ref_page.update(ref_extra)
    hyp_page = {"raw_markdown": hyp_md}
    if page_extra:
        hyp_page.update(page_extra)
    report = {"source_sha256": SHA, "pages": {"1": hyp_page}}
    reference = {"source_sha256": SHA, "independently_reviewed": True, "pages": {"1": ref_page}}
    return fidelity.evaluate(report, reference)


class CaptionAndCommentFidelityTests(unittest.TestCase):
    def test_identical_caption_math_is_exact_and_isolated_from_body(self):
        md = "![drawing: plot of $y=x^2$](p.png)"
        res = _eval(md, md)
        p = res["pages"]["1"]
        self.assertEqual(res["schema_version"], 3)
        self.assertEqual(p["axes"]["source_fidelity"], "exact_literal")
        self.assertEqual(p["faults"], [])
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 0)
        self.assertEqual(res["totals"]["unsupported_diagram_claims"], 0)
        self.assertEqual(res["totals"]["equations"], 0)
        self.assertEqual(res["totals"]["hyp_equations"], 0)
        self.assertEqual(res["metrics"]["caption_recall"], 1.0)
        self.assertEqual(res["metrics"]["caption_precision"], 1.0)
        self.assertEqual(res["metrics"]["ordered_caption_recall"], 1.0)

    def test_identical_caption_with_different_asset_path_still_exact(self):
        res = _eval(
            "![drawing: plot of $y=x^2$](source.png)",
            "![drawing: plot of $y=x^2$](assets/p1-f1.png)",
        )
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "exact_literal")
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 0)

    def test_caption_math_presentation_variant_not_flagged_as_leak(self):
        res = _eval(
            "![drawing: plot of $y=x^2$](p.png)",
            "![drawing: plot of $y=x^{2}$](p.png)",
        )
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "presentation_variant")
        self.assertEqual(p["caption_evaluation"]["status"], "presentation_variant")
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 0)
        self.assertNotIn("comment_or_caption_math_leak", p["faults"])

    def test_identical_caption_preserves_missing_body_equation_error(self):
        ref_md = "![drawing: plot of $y=x^2$](p.png)\n\n$$F=ma$$"
        hyp_md = "![drawing: plot of $y=x^2$](p.png)"
        res = _eval(ref_md, hyp_md)
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "error")
        self.assertEqual(res["metrics"]["exact_equation_recall"], 0.0)
        self.assertIn("omitted_equation", p["faults"])
        self.assertNotIn("comment_or_caption_math_leak", p["faults"])
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 0)

    def test_body_equation_moved_into_caption_does_not_satisfy_body(self):
        res = _eval("$$y=x^2$$", "![drawing: plot of $y=x^2$](p.png)")
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "error")
        self.assertEqual(res["metrics"]["exact_equation_recall"], 0.0)
        self.assertIn("omitted_equation", p["faults"])
        self.assertIn("extra_caption", p["faults"])
        self.assertIn("comment_or_caption_math_leak", p["faults"])
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 1)

    def test_caption_moved_into_body_fails_both_surfaces(self):
        res = _eval("![drawing: plot of $y=x^2$](p.png)", "$$y=x^2$$")
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "error")
        self.assertEqual(res["totals"]["equations"], 0)
        self.assertEqual(res["totals"]["hyp_equations"], 1)
        self.assertIn("extra_equation", p["faults"])
        self.assertIn("omitted_caption", p["faults"])

    def test_omitted_hallucinated_and_altered_captions(self):
        res_omit = _eval("![drawing: plot of $y=x^2$](p.png)", "")
        self.assertEqual(res_omit["pages"]["1"]["axes"]["source_fidelity"], "error")
        self.assertIn("omitted_caption", res_omit["pages"]["1"]["faults"])
        self.assertEqual(res_omit["metrics"]["caption_recall"], 0.0)

        res_plain_extra = _eval("", "![drawing: plain box](p.png)")
        self.assertEqual(res_plain_extra["pages"]["1"]["axes"]["source_fidelity"], "error")
        self.assertIn("extra_caption", res_plain_extra["pages"]["1"]["faults"])
        self.assertEqual(res_plain_extra["metrics"]["caption_precision"], 0.0)

        res_altered = _eval(
            "![drawing: plot of $y=x^2$](p.png)",
            "![drawing: plot of $y=x^3$](p.png)",
        )
        p_alt = res_altered["pages"]["1"]
        self.assertEqual(p_alt["axes"]["source_fidelity"], "error")
        self.assertIn("caption_mismatch", p_alt["faults"])
        self.assertIn("comment_or_caption_math_leak", p_alt["faults"])
        self.assertEqual(res_altered["totals"]["comment_or_caption_math_leaks"], 1)

        res_added_claim = _eval(
            "![drawing: plot of $y=x^2$](p.png)",
            "![drawing: plot of $y=x^2$ with slope 2](p.png)",
        )
        p_cl = res_added_claim["pages"]["1"]
        self.assertEqual(p_cl["axes"]["source_fidelity"], "error")
        self.assertIn("caption_mismatch", p_cl["faults"])
        self.assertIn("unsupported_diagram_claim", p_cl["faults"])
        self.assertEqual(res_added_claim["totals"]["comment_or_caption_math_leaks"], 0)

    def test_duplicated_and_reordered_captions(self):
        ref_md = "![fig: A](a.png)\n\n![fig: B](b.png)"
        hyp_md = "![fig: B](b.png)\n\n![fig: A](a.png)\n\n![fig: A](a.png)"
        res = _eval(ref_md, hyp_md)
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "error")
        self.assertIn("reordered_captions", p["faults"])
        self.assertIn("duplicated_caption", p["faults"])
        self.assertEqual(res["metrics"]["caption_recall"], 1.0)
        self.assertAlmostEqual(res["metrics"]["caption_precision"], 2 / 3)
        self.assertEqual(res["metrics"]["ordered_caption_recall"], 0.5)

    def test_identical_comment_math_not_flagged_and_isolated_from_body(self):
        md = '<!-- lv-figure: {"caption":"$y=x^2$"} -->'
        res = _eval(md, md)
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "exact_literal")
        self.assertEqual(p["faults"], [])
        self.assertEqual(res["totals"]["equations"], 0)
        self.assertEqual(res["totals"]["comment_or_caption_math_leaks"], 0)

        res_bad = _eval(md, '<!-- lv-figure: {"caption":"$y=x^3$"} -->')
        p_bad = res_bad["pages"]["1"]
        self.assertEqual(p_bad["axes"]["source_fidelity"], "error")
        self.assertIn("comment_or_caption_math_leak", p_bad["faults"])
        self.assertEqual(res_bad["totals"]["comment_math_leaks"], 1)

        res_omit = _eval(md, "")
        p_omit = res_omit["pages"]["1"]
        self.assertEqual(p_omit["axes"]["source_fidelity"], "error")
        self.assertIn("omitted_comment_math", p_omit["faults"])
        self.assertEqual(p_omit["caption_evaluation"]["omitted_comment_math"], 1)


class TableFidelityTests(unittest.TestCase):
    def test_clean_positive_single_table_and_cell_math_isolated(self):
        md = "<table><tr><th>Quantity</th><th>Value</th></tr><tr><td>Pressure</td><td>100 Pa</td></tr><tr><td>Force</td><td>$F=ma$</td></tr></table>"
        res = _eval(md, md)
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["source_fidelity"], "exact_literal")
        self.assertEqual(p["faults"], [])
        self.assertEqual(res["totals"]["equations"], 0)
        self.assertEqual(res["totals"]["hyp_equations"], 0)
        self.assertEqual(res["metrics"]["table_recall"], 1.0)
        self.assertEqual(res["metrics"]["table_precision"], 1.0)
        self.assertEqual(res["metrics"]["table_row_recall"], 1.0)
        self.assertEqual(res["metrics"]["table_row_precision"], 1.0)

    def test_removed_table_and_changed_numeric_value(self):
        ref_tbl = "<table><tr><td>Pressure</td><td>100 Pa</td></tr></table>"
        res_removed = _eval(ref_tbl, "")
        p_rem = res_removed["pages"]["1"]
        self.assertEqual(p_rem["axes"]["source_fidelity"], "error")
        self.assertIn("omitted_table", p_rem["faults"])
        self.assertEqual(res_removed["metrics"]["table_recall"], 0.0)
        self.assertIsNone(res_removed["metrics"]["table_precision"])

        res_num = _eval(ref_tbl, "<table><tr><td>Pressure</td><td>1000 Pa</td></tr></table>")
        p_num = res_num["pages"]["1"]
        self.assertEqual(p_num["axes"]["source_fidelity"], "error")
        self.assertIn("table_cell_mismatch", p_num["faults"])
        self.assertIn("table_numeric_mismatch", p_num["faults"])
        self.assertEqual(res_num["totals"]["table_numeric_mismatches"], 1)

    def test_missing_table_with_otherwise_perfect_body_text(self):
        body = "Steady flow holds.\n\n$$p + \\frac{1}{2}\\rho v^2 = p_0$$"
        tbl = "<table><tr><td>Pressure</td><td>100 Pa</td></tr></table>"
        res = _eval(f"{body}\n\n{tbl}", body)
        p = res["pages"]["1"]
        self.assertEqual(res["metrics"]["exact_equation_recall"], 1.0)
        self.assertEqual(res["metrics"]["math_token_error_rate"], 0.0)
        self.assertEqual(res["totals"]["mixed_edits"], 0)
        self.assertEqual(p["axes"]["source_fidelity"], "error")
        self.assertIn("omitted_table", p["faults"])
        self.assertEqual(res["metrics"]["table_recall"], 0.0)

    def test_table_cannot_satisfy_missing_body_equation(self):
        res = _eval("$$F=ma$$", "<table><tr><td>Formula</td><td>$F=ma$</td></tr></table>")
        p = res["pages"]["1"]
        self.assertEqual(res["metrics"]["exact_equation_recall"], 0.0)
        self.assertIn("omitted_equation", p["faults"])
        self.assertIn("extra_table", p["faults"])
        self.assertEqual(p["axes"]["source_fidelity"], "error")

    def test_table_cell_math_error_and_presentation_variant(self):
        ref_tbl = "<table><tr><td>Law</td><td>$$F=ma$$</td></tr></table>"
        res_err = _eval(ref_tbl, "<table><tr><td>Law</td><td>$$F=m/a$$</td></tr></table>")
        p_err = res_err["pages"]["1"]
        self.assertEqual(p_err["axes"]["source_fidelity"], "error")
        self.assertIn("table_math_mismatch", p_err["faults"])
        self.assertEqual(res_err["totals"]["table_math_mismatches"], 1)
        math_issues = p_err["table_evaluation"]["details"][0]["math_issues"]
        self.assertTrue(math_issues)

        res_pres = _eval(
            "<table><tr><td>Rate</td><td>$\\dot{x}$</td></tr></table>",
            "<table><tr><td>Rate</td><td>$\\dot x$</td></tr></table>",
        )
        p_pres = res_pres["pages"]["1"]
        self.assertEqual(p_pres["axes"]["source_fidelity"], "presentation_variant")
        self.assertEqual(p_pres["table_evaluation"]["status"], "presentation_variant")

        res_unclosed = _eval(
            "<table><tr><td>Rate</td><td>$x=1$</td></tr></table>",
            "<table><tr><td>Rate</td><td>$x=1</td></tr></table>",
        )
        self.assertIn("unbalanced_or_truncated_math", res_unclosed["pages"]["1"]["faults"])
        self.assertEqual(res_unclosed["pages"]["1"]["axes"]["source_fidelity"], "error")

    def test_table_omitted_rows_extra_rows_duplicated_rows_and_row_reordering(self):
        ref_tbl = (
            "<table>"
            "<tr><th>Item</th><th>Val</th></tr>"
            "<tr><td>A</td><td>1</td></tr>"
            "<tr><td>B</td><td>2</td></tr>"
            "</table>"
        )
        omit_tbl = "<table><tr><th>Item</th><th>Val</th></tr><tr><td>A</td><td>1</td></tr></table>"
        res_omit = _eval(ref_tbl, omit_tbl)
        self.assertEqual(res_omit["pages"]["1"]["axes"]["source_fidelity"], "error")
        self.assertIn("omitted_table_row", res_omit["pages"]["1"]["faults"])
        self.assertEqual(res_omit["totals"]["omitted_table_rows"], 1)

        reorder_tbl = (
            "<table>"
            "<tr><th>Item</th><th>Val</th></tr>"
            "<tr><td>B</td><td>2</td></tr>"
            "<tr><td>A</td><td>1</td></tr>"
            "</table>"
        )
        res_reord = _eval(ref_tbl, reorder_tbl)
        p_reord = res_reord["pages"]["1"]
        self.assertEqual(p_reord["axes"]["source_fidelity"], "error")
        self.assertIn("reordered_table_rows", p_reord["faults"])
        self.assertNotIn("table_cell_mismatch", p_reord["faults"])
        self.assertEqual(res_reord["totals"]["exact_table_rows"], 3)
        self.assertEqual(res_reord["totals"]["ordered_exact_table_rows"], 2)

        dup_tbl = (
            "<table>"
            "<tr><th>Item</th><th>Val</th></tr>"
            "<tr><td>A</td><td>1</td></tr>"
            "<tr><td>A</td><td>1</td></tr>"
            "<tr><td>B</td><td>2</td></tr>"
            "</table>"
        )
        res_dup = _eval(ref_tbl, dup_tbl)
        self.assertIn("duplicated_table_row", res_dup["pages"]["1"]["faults"])
        self.assertIn("extra_table_row", res_dup["pages"]["1"]["faults"])

    def test_table_structure_caption_and_entities(self):
        res_col = _eval(
            "<table><tr><td>A</td><td>B</td></tr></table>",
            "<table><tr><td>A</td></tr></table>",
        )
        self.assertIn("table_structure_mismatch", res_col["pages"]["1"]["faults"])

        res_tag = _eval(
            "<table><tr><th>A</th></tr></table>",
            "<table><tr><td>A</td></tr></table>",
        )
        self.assertIn("table_structure_mismatch", res_tag["pages"]["1"]["faults"])

        res_cap = _eval(
            "<table><caption>Table 1</caption><tr><td>A</td></tr></table>",
            "<table><caption>Table 2</caption><tr><td>A</td></tr></table>",
        )
        self.assertIn("table_caption_mismatch", res_cap["pages"]["1"]["faults"])

        res_ent = _eval(
            "<table><tr><td>R &amp; D</td><td>10 &lt; 20</td></tr></table>",
            "<table><tr><td>R &amp; D</td><td>10 &lt; 20</td></tr></table>",
        )
        self.assertEqual(res_ent["pages"]["1"]["axes"]["source_fidelity"], "exact_literal")

    def test_multiple_tables_order_duplication_and_partial_error(self):
        t1 = "<table><tr><td>T</td><td>300 K</td></tr></table>"
        t2 = "<table><tr><td>P</td><td>101 kPa</td></tr></table>"

        # Clean positive multiple tables
        res_ok = _eval(f"{t1}\n\n{t2}", f"{t1}\n\n{t2}")
        self.assertEqual(res_ok["pages"]["1"]["axes"]["source_fidelity"], "exact_literal")
        self.assertEqual(res_ok["metrics"]["table_recall"], 1.0)
        self.assertEqual(res_ok["metrics"]["ordered_table_recall"], 1.0)

        # Reordered tables
        res_swap = _eval(f"{t1}\n\n{t2}", f"{t2}\n\n{t1}")
        p_swap = res_swap["pages"]["1"]
        self.assertEqual(p_swap["axes"]["source_fidelity"], "error")
        self.assertIn("reordered_tables", p_swap["faults"])
        self.assertNotIn("table_cell_mismatch", p_swap["faults"])
        self.assertEqual(res_swap["metrics"]["table_recall"], 1.0)
        self.assertEqual(res_swap["metrics"]["ordered_table_recall"], 0.5)

        # Duplicated table
        res_dup = _eval(f"{t1}\n\n{t2}", f"{t1}\n\n{t1}\n\n{t2}")
        self.assertIn("duplicated_table", res_dup["pages"]["1"]["faults"])
        self.assertIn("extra_table", res_dup["pages"]["1"]["faults"])
        self.assertAlmostEqual(res_dup["metrics"]["table_precision"], 2 / 3)

        # Second table missing
        res_miss = _eval(f"{t1}\n\n{t2}", t1)
        self.assertIn("omitted_table", res_miss["pages"]["1"]["faults"])
        self.assertEqual(res_miss["metrics"]["table_recall"], 0.5)
        self.assertEqual(res_miss["metrics"]["table_precision"], 1.0)

        # First table exact, second table numeric error
        t2_bad = "<table><tr><td>P</td><td>100 kPa</td></tr></table>"
        res_mix = _eval(f"{t1}\n\n{t2}", f"{t1}\n\n{t2_bad}")
        self.assertIn("table_numeric_mismatch", res_mix["pages"]["1"]["faults"])
        self.assertEqual(res_mix["metrics"]["table_recall"], 0.5)


class UnsupportedStructuresUnknownTests(unittest.TestCase):
    def test_unsupported_or_unscored_structures_return_unknown_not_exact(self):
        cases = [
            ("colspan", '<table><tr><td colspan="2">Merged</td></tr></table>'),
            ("rowspan", '<table><tr><td rowspan="2">Span</td><td>1</td></tr></table>'),
            ("nested_table", "<table><tr><td><table><tr><td>In</td></tr></table></td></tr></table>"),
            ("unclosed_table", "<table><tr><td>Pressure</td><td>100 Pa</td>"),
            ("pipe_table", "| Col A | Col B |\n|---|---|\n| 1 | 2 |"),
            ("latex_tabular", r"\begin{tabular}{cc} a & b \\ \end{tabular}"),
            ("html_img", '<img src="p.png" alt="plot">'),
            ("mermaid", "```mermaid\ngraph LR\nA --> B\n```"),
        ]
        for label, md in cases:
            with self.subTest(label=label):
                res = _eval(md, md)
                self.assertEqual(res["pages"]["1"]["axes"]["source_fidelity"], "unknown")

    def test_unmatched_nonmath_comment_is_unknown_not_exact(self):
        res = _eval("", "<!-- custom-meta: opaque -->")
        self.assertEqual(res["pages"]["1"]["axes"]["source_fidelity"], "unknown")

    def test_confirmed_error_is_not_hidden_by_unknown_structure(self):
        # Removing a colspan table is a confirmed omission error
        res_omit = _eval('<table><tr><td colspan="2">Merged</td></tr></table>', "")
        self.assertEqual(res_omit["pages"]["1"]["axes"]["source_fidelity"], "error")
        self.assertIn("omitted_table", res_omit["pages"]["1"]["faults"])
        self.assertIn("unsupported_table_structure", res_omit["pages"]["1"]["faults"])

        # Numeric change inside a colspan table is still an error
        res_num = _eval(
            '<table><tr><td colspan="2">100 Pa</td></tr></table>',
            '<table><tr><td colspan="2">1000 Pa</td></tr></table>',
        )
        self.assertEqual(res_num["pages"]["1"]["axes"]["source_fidelity"], "error")
        self.assertIn("table_numeric_mismatch", res_num["pages"]["1"]["faults"])


class SequenceAlignedDiagnosticsTests(unittest.TestCase):
    def test_inserted_equation_at_top_does_not_shift_subsequent_diagnostics(self):
        ref_md = "$$a=1$$\n\n$$b=2$$\n\n$$c=3$$"
        hyp_md = "$$x=9$$\n\n$$a=1$$\n\n$$b=2$$\n\n$$c=3$$"
        res = _eval(ref_md, hyp_md, kind="handwritten")
        p = res["pages"]["1"]
        details = p["equation_details"]
        self.assertEqual(details[0]["alignment"], "inserted")
        self.assertEqual(details[0]["hyp_equation"], 1)
        self.assertEqual(details[0]["faults"], ["extra_equation"])
        for offset, expected_ref in enumerate((1, 2, 3), start=1):
            d = details[offset]
            self.assertEqual(d["alignment"], "matched")
            self.assertEqual(d["ref_equation"], expected_ref)
            self.assertEqual(d["hyp_equation"], expected_ref + 1)
            self.assertEqual(d["source_fidelity"], "exact_literal")
            self.assertEqual(d["faults"], [])
        self.assertNotIn("missing_or_extra_term", p["faults"])

    def test_deleted_equation_at_top_preserves_downstream_sign_error(self):
        ref_md = "$$a=1$$\n\n$$\\dot{x}=v$$\n\n$$y=-z$$"
        hyp_md = "$$\\dot{x}=v$$\n\n$$y=z$$"
        res = _eval(ref_md, hyp_md, kind="handwritten")
        p = res["pages"]["1"]
        details = p["equation_details"]
        self.assertEqual(details[0]["alignment"], "deleted")
        self.assertEqual(details[0]["ref_equation"], 1)
        self.assertEqual(details[1]["alignment"], "matched")
        self.assertEqual(details[1]["ref_equation"], 2)
        self.assertEqual(details[1]["hyp_equation"], 1)
        self.assertEqual(details[1]["faults"], [])
        self.assertEqual(details[2]["alignment"], "substituted")
        self.assertEqual(details[2]["ref_equation"], 3)
        self.assertEqual(details[2]["hyp_equation"], 2)
        self.assertIn("omitted_intermediate_sign", details[2]["faults"])
        self.assertNotIn("dot_derivative_mismatch", p["faults"])
        self.assertIn("omitted_intermediate_sign", p["faults"])
        self.assertIn("omitted_equation", p["faults"])

    def test_inserted_equation_preserves_source_wrong_equation_mapping(self):
        ref_md = "$$2+3=6$$\n\n$$a=1$$"
        hyp_md = "$$k=0$$\n\n$$2+3=5$$\n\n$$a=1$$"
        res = _eval(
            ref_md,
            hyp_md,
            kind="handwritten",
            ref_extra={"source_wrong_equations": [1]},
        )
        p = res["pages"]["1"]
        self.assertEqual(p["axes"]["semantic_correctness"], "silent_source_error_fix")
        self.assertEqual(res["totals"]["silent_source_error_fixes"], 1)
        self.assertEqual(p["equation_details"][1]["ref_equation"], 1)
        self.assertEqual(p["equation_details"][1]["hyp_equation"], 2)


if __name__ == "__main__":
    unittest.main()
