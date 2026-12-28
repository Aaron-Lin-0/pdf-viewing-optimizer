"""No model. Compare independently generated visual lines with altered drafts."""

from importlib.util import find_spec
import unittest
from pathlib import Path
import json
import tempfile
import shutil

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

    def test_matrix_placement_and_basis_confusion(self):
        from notebook_export.accuracy import notation_risks

        clean = r"$$Q=\begin{pmatrix}1&0&0\\0&\cos x&-\sin x\\0&\sin x&\cos x\end{pmatrix}$$"
        shifted = clean.replace(r"0&\sin x", r"\sin x&0")
        self.assertFalse(notation_risks(clean))
        self.assertIn("matrix columns", str(notation_risks(shifted)))
        self.assertFalse(notation_risks(r"$$\begin{matrix}1&2\\3&4\end{matrix}$$"))
        good = r"$\hat{u}_i=\hat{b}_j\cos t-\hat{b}_i\sin t$"
        self.assertFalse(notation_risks(good))
        self.assertIn("basis label", str(notation_risks(good.replace("{u}", "{b}"))))

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"), "TeX and Pandoc required")
    def test_raw_kept_and_source_display_only_for_conflict(self):
        from notebook_export import localvault_notebook as book, config
        from notebook_export.localvault_utils import compute_content_hash
        from unittest.mock import patch

        self.line(80, "J=a+b")
        self.line(135, "Z=u-v")
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "NOTEBOOK_OUTPUT", Path(tmp)):
            root = Path(tmp)
            source = root / "sample.pdf"
            self.doc.save(source)
            digest = compute_content_hash(source)
            raw = "$$J=A+b$$\n\n$$Z=u-v$$"
            (root / "review.json").write_text(
                json.dumps(
                    dict(
                        source=str(source),
                        source_sha256=digest,
                        engine="ocria",
                        pages={"1": dict(page=1, raw_markdown=raw)},
                    )
                )
            )
            for mode in ("fast", "fast-unverified"):
                dest = root / mode
                book.build(None, dest, from_cache=root, accuracy=mode)
                tex = (dest / "notebook.tex").read_text("utf8")
                self.assertEqual((dest / "source-1.md").read_bytes().decode(), raw)
                self.assertIn(r"\formula{Z=u-v}", tex)
                self.assertEqual("equation-p1-1.pdf" in tex, mode == "fast")
                self.assertEqual(r"\formula{J=A+b}" in tex, mode == "fast-unverified")
                self.assertEqual(digest, compute_content_hash(source))
