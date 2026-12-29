import json
from pathlib import Path
import tempfile
import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("pdfplumber", "httpx", "requests", "jinja2", "yaml", "numpy")):
    raise unittest.SkipTest("Optional requirements-notebook.txt unavailable")
from unittest.mock import patch, Mock

from PIL import Image
from notebook_export import config
from notebook_export import localvault_converter as converter
from notebook_export import localvault_notebook as nb
from notebook_export import localvault_notebook_vision as vision
from notebook_export import localvault_notebook_review as review


class NotebookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "Course & notes.pdf"
        pages = [Image.new("RGB", (210, 300), color) for color in ("red", "green", "blue")]
        pages[0].save(self.source, save_all=True, append_images=pages[1:])
        output = patch.object(config, "NOTEBOOK_OUTPUT", self.root)
        output.start()
        self.addCleanup(output.stop)
        self.client = Mock()
        self.rows = [
            [{"kind":"heading","value":"States"}, {"kind":"math","value":"x_1 = 3"}],
            [{"kind":"math","value":"x_2=x_1+2"}],
            [{"kind":"text","value":"Final topic"}, {"kind":"keep","value":"Sketch","box":[0,0,500,500]}]]
        self.outline = [{"page":1,"chapter":"Mechanics","section":"Energy"},
                        {"page":2,"chapter":None,"section":None},
                        {"page":3,"chapter":"Thermodynamics","section":"Heat"}]

    def test_review_flags_are_page_specific_and_leave_transcription_untouched(self):
        raw = "One repeated line here\nOne repeated line here\n\n$x_{}$ and $y\n![drawing: sample]"
        entry = {"raw_markdown": raw, "rows": [{"kind": "math", "value": "x^2"},
                                               {"kind": "math", "value": "y"}]}
        pages = {3: entry, 5: entry, 6: {"incomplete": True},
                 8: {"raw_markdown": r"Price \$5. $x_i^2$", "rows": [{"kind": "math", "value": "x_i^2"}]}}
        flags = nb.review_flags(pages, {}, "% OCRIA FALLBACK 3\n")
        for term in ("delimiters", "Equation counts", "subscript", "superscript", "Repeated",
                     "Figure count", "Literal fallback"):
            self.assertIn(term, " ".join(flags["3"]))
        self.assertIn("source page 3", " ".join(flags["5"]))
        self.assertIn("Incomplete", " ".join(flags["6"]))
        self.assertNotIn("8", flags)
        split = nb.review_flags({2: {"raw_markdown": "## 𝐸 =\n\n## ∑\n\n𝑥"}}, {}, "")
        self.assertIn("split equation", " ".join(split["2"]))
        self.assertEqual(entry["raw_markdown"], raw)

    def test_neighbors_and_resume(self):
        self.client.complete.side_effect = [self.rows[0], RuntimeError("interrupted")]
        with nb.pdfium.PdfDocument(self.source) as doc, patch.object(
                vision, "render", side_effect=lambda page, **kw: Image.new("RGB", (60, 80))):
            def extract():
                return converter.extract_notebook_pages(self.source, doc, [1,2,3], self.root, self.client)
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                extract()
            self.client.reset_mock()
            self.client.complete.side_effect = self.rows[1:]
            pages = extract()
            self.assertEqual(self.client.complete.call_count, 2)
            content = self.client.complete.call_args_list[0].args[0]
            self.assertIn("x_1 = 3", content[0]["text"])
            self.assertIn("NEXT PAGE", content[-2]["text"])
            self.assertEqual(pages[2]["context"], [1,3])
            self.assertEqual(pages[3]["context"], [2,None])
            self.assertTrue(pages[2]["chunks"])
            self.client.reset_mock()
            extract()
            self.client.complete.assert_not_called()

    def test_outline_requires_exact_order_and_preserves_continuations(self):
        pages = {i: {"rows":r, "chunks":[]} for i,r in enumerate(self.rows,1)}
        self.client.complete.return_value = self.outline
        self.assertEqual(nb.plan_outline(pages, self.client)[2], {})
        self.client.complete.return_value = self.outline[::-1]
        with self.assertRaises(ValueError):
            nb.plan_outline(pages, self.client)

    def test_blank_transcription_does_not_drop_page(self):
        self.client.complete.return_value = []
        entry = {"warnings": []}
        with Image.new("RGB", (100, 100)) as image:
            rows = vision.transcribe(image, self.client, 1, entry, {}, None)
        self.assertEqual(rows[0]["box"], [0, 0, 1000, 1000])
        self.assertTrue(entry["warnings"])

    def test_large_outline_keeps_section_across_batches(self):
        pages = {n: {"rows": [], "chunks": []} for n in range(1, 92)}
        plan = [{"page": n, "chapter": None, "section": None} for n in pages]
        plan[0].update(chapter="Mechanics", section="Energy")
        plan[50].update(chapter="Heat", section="Entropy")
        self.client.complete.side_effect = [plan[:48], plan[48:]]
        result = nb.plan_outline(pages, self.client)
        self.assertEqual(list(result), list(pages))
        self.assertEqual(result[49], {})
        self.assertEqual(result[51]["chapter"], "Heat")
        self.assertIn("Energy", self.client.complete.call_args.args[0][0]["text"])

    def test_wrong_outline_is_not_cached(self):
        client = vision.NotebookClient(self.root)
        pages = {1: {"rows": [], "chunks": []}}
        def reply(value):
            response = Mock(status_code=200)
            response.json.return_value = {"choices": [{"message": {"content": json.dumps(value)}}]}
            return response
        with patch.object(vision.httpx.Client, "post", side_effect=[
            reply([{"page": 2}]), reply(self.outline[:1])
        ]) as post:
            with self.assertRaises(ValueError):
                nb.plan_outline(pages, client)
            for _ in range(2):
                self.assertEqual(nb.plan_outline(pages, client)[1]["section"], "Energy")
            self.assertEqual(post.call_count, 2)

    def test_fast_verification_and_cache_keys(self):
        self.client.complete.return_value = dict(checked=[1], changes=[], missing=[], uncertain=[])
        with Image.new("L", (2400, 3200)) as image:
            entry = {"warnings": []}
            self.assertEqual(vision.verify_page(image, self.client, 1, entry, self.rows[1], fast=True),
                             self.rows[1])
        self.assertEqual(len(entry["verification"]["tiles"]), 4)
        for call in self.client.complete.call_args_list:
            self.assertEqual(len(call.args[0]), 4)
            self.assertIn("consecutive overlapping", call.args[0][0]["text"])
            self.assertEqual(call.kwargs["sampling"]["reasoning_effort"], "low")

    def test_smart_review_only_flagged_pages_and_keep_original_draft(self):
        pages = {i: {"rows": r, "draft": r, "warnings": []} for i,r in enumerate(self.rows, 1)}
        outline = {1: {"chapter":"Intro"}, 2:{}, 3:{"chapter":"Next"}}
        self.client.complete.side_effect = [
            {"issues":[{"page":2,"id":1,"why":"subscript"}]}, {"issues":[]},
            {"checks":[{"id":1, "value":"x_3=x_1+2"}]}]
        with nb.pdfium.PdfDocument(self.source) as doc, patch.object(
                review, "render", return_value=Image.new("RGB", (60,80))) as render:
            stats = review.review(pages, outline, doc, self.client)
        render.assert_called_once()
        self.assertEqual(stats["visual_pages"], [2])
        self.assertEqual(len(stats["windows"]), 2)
        self.assertEqual(pages[2]["draft"][0]["value"], "x_2=x_1+2")
        self.assertEqual(pages[2]["rows"][0]["value"], "x_3=x_1+2")
        self.assertEqual(self.client.complete.call_args.kwargs["sampling"]["seed"], 43)

    def test_math_guard(self):
        self.assertIsNone(vision.latex("math", r"\input{secret}"))
        self.assertIsNotNone(vision.latex("math", r"\begin{cases}x&y\\a&b\end{cases}"))

    # Exercise provider validation independently of the local TeX installation.
    @patch("shutil.which", return_value="xelatex")
    def test_live_qwen_and_injected_model_rejected(self, _which):
        destination = self.root / "book"
        with self.assertRaisesRegex(ValueError, "only digital PDF or OCRia"):
            nb.build(self.source, destination, engine="qwen")
        with self.assertRaisesRegex(ValueError, "only digital PDF or OCRia"):
            nb.build(self.source, destination, client=self.client)
        self.client.complete.assert_not_called()
        self.assertFalse(destination.exists())
