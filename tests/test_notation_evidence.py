"""Offline notation regressions with synthetic expressions."""

from importlib.util import find_spec
import unittest

if not all(find_spec(m) for m in ("pymupdf", "httpx", "pdfplumber", "cv2", "yaml", "requests")):
    raise unittest.SkipTest("Notebook dependencies unavailable")

from notebook_export import accuracy, equation_review, review_gui
from notebook_export.notation_evidence import inconsistent_scale, differences


class NotationEvidenceTests(unittest.TestCase):
    def test_ratio_evidence_needs_same_factor_and_explicit_step(self):
        first = r"\frac{3}{5}\times 4=2\cdot\frac{6}{7} q_{1}"
        good = r"\Rightarrow \frac{7}{5}=q_{1}"
        bad = r"\Rightarrow \frac{7}{10}=q_{1}"
        self.assertFalse(inconsistent_scale(first, good))
        self.assertTrue(inconsistent_scale(first, bad))
        for other in (bad.replace("1}", "2}"), bad.replace(r"\Rightarrow", ""), bad + "+a", bad + " z"):
            self.assertFalse(inconsistent_scale(first, other))
        for line in (r"\frac{2}{0}=3q_{1}", r"3=0q_{1}", r"3=2.1q_{1}", r"3=2xq_{1}", r"3=2q_{1}+z"):
            self.assertFalse(inconsistent_scale(line, bad))
        self.assertIn("factor across", str(accuracy.notation_risks("$$" + first + "$$\n$$" + bad + "$$")))

    def test_differences_without_rewriting(self):
        for a, b, label in [
            (r"-\frac{u+v}{t}", r"\frac{-u+v}{t}", "minus scope"),
            (r"\int_{V} q\,dV", r"\int q\,dV", "integral bounds"),
            (r"\int_a^b q", r"\int_b^a q", "integral bounds"),
            (r"\cancel{v}+y", "v+y", "cancellation"),
            (r"a+b", "a-b", "additive signs"),
            (r"\dot{q}", r"\ddot{q}", "derivatives"),
            (r"\vec{j}", r"j", "vector marks"),
        ]:
            self.assertIn(label, differences(a, b))
        self.assertFalse(differences(r"\int_{a}^{b} x\,dx", r"\int_a^b x dx"))

    def test_weak_frames_never_become_bulk_replacements(self):
        expr = r"\vec{w}=\dot{x}_i+\vec{z}"
        alt = r"\stackrel{C\to D}{w}=\dot{x}_i+\stackrel{C\to D}{z}"
        row = dict(expression=expr, issues=[], equation=1, status="review")
        readings = [dict(markdown="$$" + alt + "$$", bbox=[10, 20, 900, 950])]
        equation_review.align_readings([row], readings)
        self.assertTrue(row["alternatives"][0]["review_only"])
        self.assertEqual(row["expression"], expr)
        report = {
            "pages": {"1": {"raw_markdown": "$$" + expr + "$$", "inspection": {"math_review": [row]}}}
        }
        item = review_gui.build_review_queue(report)[0]
        self.assertIsNone(item["suggestion"])
        self.assertIsNone(item["source_bbox"])
        repeated = [dict(expression=expr, issues=[]) for i in range(2)]
        equation_review.align_readings(repeated, readings)
        self.assertFalse(any(r.get("alternatives") for r in repeated))
