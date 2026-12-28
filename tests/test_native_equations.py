"""No model. Compare independently generated visual lines with altered drafts."""

from importlib.util import find_spec
import unittest

if not all(find_spec(name) for name in ("pymupdf", "pdfplumber", "requests", "httpx", "yaml")):
    raise unittest.SkipTest("Notebook dependencies unavailable")

import pymupdf
from notebook_export import native_equations as check
from tools.score_notebook_fidelity import classify_equation_pair


class NativeEquations(unittest.TestCase):
    def setUp(self):
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        self.pg = self.doc.new_page(width=460, height=540)

    def line(self, y, text, font="tiro", x=150, **kwargs):
        self.pg.insert_text((x, y), text, fontsize=12, fontname=font, **kwargs)
        return x + pymupdf.get_text_length(text, fontname=font, fontsize=12)

    def test_case_sign_prime_and_bold_are_separate(self):
        self.line(80, "J=a+b")
        self.line(130, "I=k-u")
        self.line(180, "y'=Rt")
        x = self.line(230, "u=3")
        self.line(230, "Q", "tibi", x=x)
        report = check.compare(self.pg, "$$J=A+b$$\n$$I=k+u$$\n$$y=Rt$$\n$$u=3Q$$")
        self.assertEqual([x["display"] for x in report], [1, 2, 3, 4])
        self.assertEqual([x["risks"][0].split()[0] for x in report], ["case", "sign", "prime", "bold"])
        self.assertFalse(check.compare(self.pg, r"$$J=a+b$$ $$I=k-u$$ $$y'=Rt$$ $$u=3\mathbf{Q}$$"))

    def test_no_guess_for_repetitions_hidden_text_or_balanced_operand(self):
        self.line(80, "J=a+b")
        self.assertFalse(check.compare(self.pg, "$$J=A+b$$ $$J=A+b$$"))
        self.line(130, "J=a+b")
        self.assertFalse(check.compare(self.pg, "$$J=A+b$$"))
        self.line(180, "q=3u", render_mode=3)
        self.assertFalse(check.compare(self.pg, "$$q=3U$$"))
        self.assertIsNone(check.baseline(r"J=\frac{a}{b+c}"))
        self.assertIsNone(check.baseline(r"J=\dot{x}"))

    def test_meaning_and_presentation(self):
        for a, b in [(r"F^\prime", "F′"), ("u″", "u''"), ("c_{v}", "c_v")]:
            self.assertNotEqual(classify_equation_pair(a, b)["source_fidelity"], "error")
        for a, b in [
            (r"V=2\,mW", r"V=2\,MW"),
            ("r′", "r"),
            (r"\int_a^b q", r"\int_b^a q"),
            (r"\vec{j}", r"j"),
            (r"\dot{x}", r"x"),
            (r"\frac{u}{v+w}", r"u/v+w"),
            (r"k^2", r"k_2"),
            ("J_x", "j_x"),
            ("b-a", "b+a"),
        ]:
            self.assertEqual(classify_equation_pair(a, b)["source_fidelity"], "error", (a, b))
        self.assertIn("symbol_case_mismatch", classify_equation_pair("mA", "MA")["faults"])
        self.assertIn(
            "integral_bounds_mismatch", classify_equation_pair(r"\int_a^b q", r"\int_b^a q")["faults"]
        )
