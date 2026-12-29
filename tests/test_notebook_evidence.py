"""Synthetic engineering review cases. No real models, source notes or network."""
from contextlib import nullcontext, closing
from pathlib import Path
from importlib.util import find_spec
from unittest.mock import patch, Mock
import json
import shutil
import tempfile
import unittest

if not all(find_spec(m) for m in ("pymupdf","httpx","requests","cv2","numpy","pdfplumber","yaml","jinja2")):
    raise unittest.SkipTest("Install notebook requirements")

import pymupdf
import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from notebook_export import accuracy, config, equation_review, focused_ocr, review_tools, source_evidence
from notebook_export import localvault_ocria_benchmark as ocr
from notebook_gui import notebook_args


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pdf = self.root/"example.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=500)
            page.insert_text((60,80), "Pressure and velocity", fontsize=17)
            page.draw_line((40,110),(180,110), color=(1,0,0), width=3)
            page.draw_rect((60,160,200,260), width=2)
            page.insert_text((90,225), "F = m a", fontsize=18)
            doc.save(self.pdf)
        with pdfium.PdfDocument(self.pdf) as doc, closing(doc[0]) as page:
            self.image = source_evidence.crop_page(page,(0,0,1000,1000),limit=500_000)
        self.addCleanup(self.image.close)

    def test_independent_preview_jobs_keep_page_order_and_failures_local(self):
        import threading
        owner = threading.get_ident()
        rows = [{"equation": n+1, "expression": f"x={n}"} for n in range(70)]
        pages = {1: {"inspection": {"math_review": rows, "issues": []}}}
        seen = []
        def compile_batch(directory, batch):
            self.assertNotEqual(threading.get_ident(), owner)
            (directory/"claimed").write_text(str(batch[0]["equation"]))
            return batch[0]["equation"] != 33
        def render(directory, batch):
            self.assertEqual(threading.get_ident(), owner)
            self.assertEqual((directory/"claimed").read_text(),str(batch[0]["equation"]))
            seen.append(batch[0]["equation"])
            return True
        with patch.object(equation_review,"_compile_batch",side_effect=compile_batch), \
                patch.object(equation_review,"render_batch",side_effect=render):
            equation_review.previews(self.root,pages,None)
        self.assertEqual(seen,[1,65])
        self.assertEqual([r["equation"] for r in rows if "preview_error" in r],list(range(33,65)))
        self.assertFalse(list((self.root/"evidence").iterdir()))

    def test_path_views_and_coverage(self):
        with pymupdf.open(self.pdf) as doc:
            page = doc[0]
            result = source_evidence.layers(page,self.image,[],self.root,1)
            native = source_evidence.native_lines(page)
        self.assertGreaterEqual(result["path_count"], 2)
        self.assertEqual(result["colored_paths"], 1)
        self.assertTrue((self.root/"colored-1.png").is_file())
        self.assertTrue((self.root/"paths-1.jsonl.gz").is_file())
        raw = "Pressure and velocity\n\n$$F=ma$$"
        rows = source_evidence.coverage_map(self.image,raw,[],[],[],native)
        self.assertIn("unmapped", rows["counts"])
        region = rows["regions"][0]
        result = source_evidence.coverage_map(self.image, raw, [], [{"bbox":region["bbox"],"markdown":"$$F=ma$$"}], [])
        self.assertIn("associated", result["counts"])
        self.assertTrue(source_evidence.targets(self.image, 2))

    def test_unit_file_and_advanced_controls(self):
        path = self.root/"units.json"
        path.write_text(json.dumps({"p":"Pa","V":"m/s"}))
        opts = {"engine":"ocria","source":str(self.pdf),"output":str(self.root/"new"),
                "accuracy":"thorough","units-file":str(path),"independent":True,
                "retry-region":"10,20,400,600","slots":"auto","mtp":"4"}
        args = notebook_args(opts)
        self.assertIn("--independent",args)
        self.assertIn("--retry-region",args)
        self.assertIn("--units-file",args)
        with self.assertRaises(ValueError):
            notebook_args(dict(opts,accuracy="fast"))
        a = accuracy.inspect(r"$$p+V=0$$",[],[],[],advanced=True,units={"p":"Pa","V":"m/s"})
        self.assertIn("incompatible", str(a["issues"]))

    def test_personal_examples_only_when_saved(self):
        self.assertFalse(list(self.root.glob("example-*.json")))
        self.assertEqual(review_tools.similar_examples(self.root,self.image),[])
        review_tools.save_example(self.root,self.image,"a")
        review_tools.save_example(self.root,self.image,"b")
        self.assertEqual(review_tools.similar_examples(self.root,self.image),["a","b"])
        self.assertEqual(len(list(self.root.glob("example-*.json"))),2)

    def test_independent_reading_rejects_unstructured_answer(self):
        session = Mock()
        response = session.post.return_value
        choice = dict(finish_reason="stop",message={"content":"correct"})
        response.json.return_value = {"choices":[choice]}
        with self.assertRaises(ValueError):
            focused_ocr.assess(session,"mock",self.image,"draft")
        choice["message"]["content"] = json.dumps(dict(verdict="uncertain",reason="cropped exponent"))
        self.assertEqual(focused_ocr.assess(session,"mock",self.image,"draft")["verdict"],"uncertain")
        self.assertFalse(session.post.call_args.kwargs["allow_redirects"])

    def test_focused_and_verifier_cache_are_independent(self):
        prompt = self.root/"prompt"
        prompt.write_text("Read")
        pages = {1:dict(raw_markdown="$$a=b$$",warnings=[],region_readings=[dict(markdown="$$a=c$$")])}
        def read(session,url,image,prompt,folder,**kwargs):
            (folder/"raw.md").write_text("$$a=c$$")
        spec = ocr.notebook_profile(ocr.ocria_spec(), 1)
        models = ([self.root/"model", self.root/"projector"],["1"*64,"2"*64])
        with pdfium.PdfDocument(self.pdf) as doc, patch.object(ocr,"wait_for_idle"), \
                patch.object(ocr,"server", side_effect=lambda *a,**kw:nullcontext("mock")) as server, \
                patch.object(config,"OCRIA_PROMPT",prompt), patch.object(ocr,"transcribe",side_effect=read), \
                patch.object(focused_ocr, "assess",return_value=dict(verdict="mismatch",reason="subscript")):
            for _ in range(2):
                focused_ocr.focused_pass(doc,pages,self.root,spec,verifier=models)
            self.assertEqual(server.call_count,2)
            self.assertEqual(pages[1]["verifier"]["readings"][0]["verdict"],"mismatch")
            self.assertEqual(pages[1]["raw_markdown"],"$$a=b$$")
            focused_ocr.focused_pass(doc,pages,self.root,spec,retry_box=[10,20,800,300])
            self.assertEqual(server.call_count,3)

    def test_prose_and_visual_features(self):
        raw = "The pipe is fixed to a rotating frame."
        bands = [{"markdown":raw+" An extra line is visible below this sketch."}]
        self.assertTrue(accuracy.compare_prose(raw,bands)["region_only"])
        self.assertEqual(accuracy.compare_prose(raw,[{"markdown":raw}])["region_only"],[])
        self.assertIsNone(equation_review.safe_formula(r"\input{secret}"))
        self.assertEqual(source_evidence.signature(r"\int x_2^2dx")["integrals"],1)
        with Image.new("RGB",(400,200),"white") as image:
            d = ImageDraw.Draw(image)
            for y in (40,100,160):
                d.line((160,y,240,y),fill="black",width=3)
            self.assertTrue(source_evidence.structure(image)["bars"])

    @unittest.skipUnless(shutil.which("xelatex"), "XeLaTeX required")
    def test_real_equation_render_and_crop_comparison(self):
        raw = r"$$a=\frac{b_1}{c^2}$$"
        audit = accuracy.inspect(raw,[],[],[],advanced=True)
        page = {"inspection":audit, "detail_readings":[dict(bbox=[0,0,1000,500],markdown=raw)]}
        with pdfium.PdfDocument(self.pdf) as doc:
            equation_review.previews(self.root,{1:page},doc)
        row = audit["math_review"][0]
        self.assertTrue((self.root/row["preview"]).exists())
        self.assertEqual(row["notation"]["fractions"],1)
        self.assertIn("source_structure",row)
        self.assertIn("rendered_structure",row)

    def test_cached_layer_bytes_and_corruption_recovery(self):
        import numpy as np
        snapshot = self.root/"sample.png"
        self.image.save(snapshot)
        with pymupdf.open(self.pdf) as doc:
            def render(dest):
                return source_evidence.cached_layers(doc[0],self.image,[{"has_axes":np.bool_(True)}],self.root/dest,1,
                                                     self.root/"cache","a"*64,snapshot)
            first = render("first")
            with patch.object(source_evidence,"layers",side_effect=AssertionError("cache miss")):
                self.assertEqual(first, render("warm"))
            file = next((self.root/"cache").rglob("paths-1.png"))
            file.write_bytes(b"bad image")
            render("retry")
            self.assertEqual((self.root/"first/paths-1.png").read_bytes(),
                             (self.root/"retry/paths-1.png").read_bytes())
            self.assertEqual(file.read_bytes(),b"bad image")

    def test_shared_endpoint_is_owned_and_closed(self):
        from contextlib import ExitStack, contextmanager
        calls = []
        @contextmanager
        def serving(*args, **kwargs):
            calls.append("open")
            try:
                yield "local"
            finally:
                calls.append("close")

        def read(session, url, image, prompt, folder, **kwargs):
            calls.append("read")
            (folder/"raw.md").write_text("$$a=c$$")

        prompt = self.root/"prompt"
        prompt.write_text("Read")
        pages = {1:dict(raw_markdown="$$a=b$$",warnings=[])}
        spec = ocr.notebook_profile(ocr.ocria_spec(), 1)
        with pdfium.PdfDocument(self.pdf) as doc, patch.object(ocr,"wait_for_idle"), \
                patch.object(ocr,"server",serving), patch.object(config,"OCRIA_PROMPT",prompt), \
                patch.object(ocr,"transcribe",side_effect=read):
            with ExitStack() as owner:
                url = ocr.regional_readings(doc,pages,self.root,spec,owner=owner)
                focused_ocr.focused_pass(doc,pages,self.root,spec,shared_url=url)
        self.assertEqual(calls, ["open","read","read","read","close"])

    def test_full_page_benchmark_mutations_and_controls(self):
        from tools.score_notebook_fidelity import distance, evaluate
        self.assertEqual(distance("kitten","sitting"), 3)
        self.assertEqual(distance([],["x"]), 1)
        draft = {"source_sha256":"f"*64, "pages":{
            "1":{"raw_markdown":"Known $x_1+y$ and $v^2$"},
            "2":{"raw_markdown":"Control $1=1$"},
            "3":{"raw_markdown":"Unclear"}},
            "review_flags_by_source_page":{"1":["sign"]}}
        reference = {"independently_reviewed":True,"source_sha256":"f"*64,"pages":{
            "1":{"kind":"handwritten","markdown":"Known $x_1-y$ and $v^2$","consequential_error":True},
            "2":{"kind":"printed","markdown":"Control $1=1$","consequential_error":False},
            "3":{"exclude":"unreadable"}}}
        result = evaluate(draft,reference)
        self.assertEqual(result["totals"]["math_edits"],1)
        self.assertEqual(result["metrics"]["exact_equation_recall"],2/3)
        self.assertEqual(result["metrics"]["page_flag_recall"],1)
        self.assertIsNone(result["metrics"]["mixed_error_rate"])
        reference["source_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            evaluate(draft,reference)

    # Exercise provider validation independently of the local TeX installation.
    @patch("shutil.which", return_value="xelatex")
    def test_optional_verifier_does_not_run_offline(self, _which):
        from notebook_export.localvault_notebook import build
        with patch.object(ocr,"server",side_effect=AssertionError("inference")):
            with self.assertRaisesRegex(ValueError, "live OCRia"):
                build(None,self.root/"new", from_cache=self.root, independent=True, accuracy="thorough")

    def test_alternate_spelling_is_not_ground_truth(self):
        rows = [dict(expression=r"V_1^2=x+y", issues=[])]
        reading = dict(bbox=[0,0,500,500], markdown=r"$$V_1^2=x-y$$")
        equation_review.align_readings(rows, [reading])
        self.assertEqual(rows[0]["alternatives"][0]["token_changes"],[{"draft":["+"],"other":["-"]}])
        self.assertEqual(rows[0]["expression"],r"V_1^2=x+y")
        ambiguous = [dict(expression=r"V_1^2=x+y", issues=[]) for _ in range(2)]
        equation_review.align_readings(ambiguous, [reading])
        self.assertFalse(any("alternatives" in row for row in ambiguous))

    def test_second_model_cannot_resolve_a_conflict(self):
        region = {"bbox":[120,20,750,340], "markdown":r"$$p=\frac{A}{rt}$$"}
        verdict = {"bbox":region["bbox"], "verdict":"match", "reason":"Same",
                   "candidate_sha256":accuracy.fingerprint(region["markdown"])}
        page = {"detail_readings":[region], "verifier":{"readings":[verdict]}}
        notes = accuracy.verifier_notes(r"$$p=\frac{A}{r^2}$$", page)
        self.assertIn("Conflicting readings", notes[0])
        self.assertFalse(accuracy.verifier_notes(region["markdown"], page))
        verdict["candidate_sha256"] = "0"*64
        self.assertIn("cannot be bound", accuracy.verifier_notes(region["markdown"],page)[0])
