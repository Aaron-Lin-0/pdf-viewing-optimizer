import json
from pathlib import Path
import tempfile
import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("pdfplumber", "httpx", "requests", "jinja2", "yaml", "numpy")):
    raise unittest.SkipTest("Optional requirements-notebook.txt unavailable")
from unittest.mock import patch

from notebook_export.localvault_notebook_score import evaluate, main, score, validate


class ScoreTests(unittest.TestCase):
    def test_inline_labels_opt_in_and_word_boundaries(self):
        value = r"\mu=k_BT\ln(N/z)\quad\text{chemical potential}"
        label = "chemical potential"
        self.assertEqual(self.result(label, value)["clean_hits"], 0)
        got = self.result(label, value, inline_label=True)
        self.assertEqual(got["evidence"][0]["embedded_ids"], [1])
        self.assertEqual(got["strict_hits"], 0)
        self.assertEqual(self.result("Gibbs", "Gibbs-Helmholtz", inline_label=True)["clean_hits"], 0)
        self.assertEqual(self.result("or", "formula", inline_label=True)["clean_hits"], 0)

    def test_side_by_side_constraints(self):
        left = r"\sum_{j=1}^{n}N_j=N"
        right = r"\sum_{j=1}^n N_j\epsilon_j=U"
        pair = left + r"\quad " + right
        for eq in (left, right):
            self.assertEqual(self.result(eq, pair)["strict_hits"], 1)
        self.assertEqual(self.result("x=1", r"x=1\quad -2")["clean_hits"], 0)

    def result(self, expected, *values, **kwargs):
        rows = [{"kind": "math", "value": v} for v in values]
        checks = [{"label": "test", "expected": [expected], **kwargs}]
        return score(rows, checks)

    def test_no_substring_hits(self):
        for wrong in (
            "x=10",
            "x=1.0",
            "x=1+z",
            "-x=1",
            "xx=1",
            "x=-1",
            r"x=1\quad +2",
            "x=1^2",
            "x=1_2",
            r"\text{x=1}",
            "x=1}",
        ):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.result("x=1", wrong)["clean_hits"], 0)

    def test_symbol_and_command_boundaries(self):
        for expected, wrong in [
            (r"\alpha x=1", r"\alphax=1"),
            ("dS=1", "ds=1"),
            ("U=1", "V=1"),
            ("x_{12}=y", "x_12=y"),
            (r"\mathcal{V}=1", "V=1"),
            (r"PV=nRT", "PV=nRT^2"),
            (r"x=\frac{a}{bc}", r"x=\frac{ab}{c}"),
            (r"C_V=T", r"C_p=T"),
            (r"x=T(1+a)", "x=T"),
        ]:
            with self.subTest(wrong=wrong):
                self.assertEqual(self.result(expected, wrong)["clean_hits"], 0)

    def test_presentation_variants(self):
        got = self.result(
            r"x_i=-\frac{a}{b}(y)", r"\(x_{i} = −\dfrac{a}{b}\,\left(y\right)\)"
        )
        self.assertEqual(got["strict_hits"], 1)
        self.assertEqual(self.result("x=1", r"y=2,\qquad x=1")["clean_hits"], 1)

    def test_occurrences(self):
        for values, status in [
            ([], "unmatched"),
            (["x=1"], "review"),
            (["x=1", "x=1"], "match"),
            (["x=1"] * 3, "review"),
            (["x=1", "x=2"], "mixed"),
            (["x=1", "x=1", "x=3"], "review"),
            (["x=1", "x=1", "x=3}"], "review"),
            (["x=2"], "wrong"),
        ]:
            with self.subTest(values=values):
                got = self.result("x=1", *values, count=2, wrong=["x=2"])
                self.assertEqual(got["evidence"][0]["status"], status)
                self.assertEqual(got["clean_hits"], int(status == "match"))

    def test_ambiguous_keys_are_rejected(self):
        for check in (
            {"expected": []},
            {"expected": "x=1"},
            {"expected": ["  "]},
            {"expected": ["x=(a"]},
            {"expected": ["x=1"], "wrong": ["x = 1"]},
            {"expected": ["x=1"], "count": 0},
            {"expected": ["x=1"], "vairants": ["X=1"]},
        ):
            with self.subTest(check=check), self.assertRaises(ValueError):
                validate([{"label": "check", **check}])

    def test_offline_cli_scores_final_rows_and_reports_uncovered_pages(self):
        draft = [{"kind": "math", "value": "x=2"}]
        data = {
            "sha256": "a" * 64,
            "pages": {
                "1": {"draft": draft, "rows": [{"kind": "math", "value": "x=1"}]},
                "2": {"rows": draft},
            },
        }
        refs = {
            "_source_sha256": "a" * 64,
            "1": [{"label": "test", "expected": ["x=1"]}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            src, ref, out = [
                Path(tmp) / name for name in ("review.json", "refs.json", "audit.json")
            ]
            src.write_text(json.dumps(data))
            ref.write_text(json.dumps(refs))
            with patch(
                "sys.argv",
                ["score", str(src), "--checks", str(ref), "--output", str(out)],
            ):
                main()
                with self.assertRaises(FileExistsError):
                    main()
            result = json.loads(out.read_text())
            self.assertEqual(result["pages"]["1"]["strict_hits"], 1)
            self.assertEqual(result["unscored_pages"], ["2"])
        with self.assertRaises(ValueError):
            evaluate({**data, "sha256": "b" * 64}, refs)
        with self.assertRaises(ValueError):
            evaluate({"rows": draft, "page": 2, "sha256": "a" * 64}, refs, 1)
