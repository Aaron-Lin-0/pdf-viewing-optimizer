"""Synthetic end-to-end source integrity regression cases. No inference."""
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch, Mock
from importlib.util import find_spec

if not all(find_spec(x) for x in ("pdfplumber","pymupdf","cv2","requests","httpx","yaml","jinja2")):
    raise unittest.SkipTest("Notebook dependencies unavailable")

import pymupdf
from PIL import Image
from notebook_export import config, localvault_notebook as book, localvault_figures as figures
from notebook_export import localvault_ocria_benchmark as ocr
from notebook_export.localvault_utils import compute_content_hash as digest


class IntegrityTests(unittest.TestCase):
    def start_patch(self, item):
        item.start()
        self.addCleanup(item.stop)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = self.root/"source.pdf"
        with pymupdf.open() as doc:
            page=doc.new_page(width=400,height=500)
            page.insert_text((35,60),"A selectable original paragraph.")
            page.draw_rect((110,150,290,325))
            note=page.add_ink_annot([[(125,292),(162,215),(220,286),(271,194)]])
            note.set_colors(stroke=(1,0,0))
            note.set_border(width=8)
            note.update()
            doc.save(self.pdf)
        self.start_patch(patch.object(config,"NOTEBOOK_OUTPUT",self.root))
        prompt=self.root/"prompt"
        prompt.write_text("mock")
        self.start_patch(patch.object(config,"OCRIA_PROMPT",prompt))

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"),"TeX required")
    def test_rejected_swap_does_not_seed_checkpoint(self):
        original=self.pdf.read_bytes()
        other=self.root/"other.pdf"
        Image.new("RGB",(80,80),"green").save(other)
        def swap(**kwargs):
            self.pdf.write_bytes(other.read_bytes())
            return ocr.ocria_spec()
        def read(session,url,image,prompt,folder,**kwargs):
            self.assertGreater(image.height,image.width)
            (folder/"raw.md").write_bytes(b"FIRST FILE")
            return ocr.rows_from_markdown("FIRST FILE"),{},0
        with patch.object(ocr,"server",return_value=nullcontext("mock")),patch.object(ocr,"wait_for_idle"), \
                patch.object(ocr,"transcribe",side_effect=read) as infer:
            with patch.object(ocr,"preflight_ocria",side_effect=swap),self.assertRaisesRegex(RuntimeError,"Source changed"):
                book.build(self.pdf,self.root/"rejected",engine="ocria")
            self.assertFalse((self.root/"rejected").exists())
            self.assertFalse(list(self.root.rglob("page.json")))
            self.pdf.write_bytes(original)
            with patch.object(ocr,"preflight_ocria",return_value=ocr.ocria_spec()):
                book.build(self.pdf,self.root/"restored",engine="ocria")
            self.assertEqual(infer.call_count,1)
            self.assertEqual((self.root/"restored/source-1.md").read_text(),"FIRST FILE")

    def bundle(self,raw,**extra):
        cache=self.root/"bundle"
        cache.mkdir()
        (cache/"review.json").write_text(json.dumps(dict(engine="ocria",source=str(self.pdf),
            source_sha256=digest(self.pdf),pages={"1":dict(page=1,raw_markdown=raw,**extra)})))
        return cache

    @staticmethod
    def red(pdf):
        import numpy as np
        with pymupdf.open(pdf) as doc:
            for page in doc:
                pix=page.get_pixmap()
                pixels=np.frombuffer(pix.samples,np.uint8).reshape(-1,3)
                if ((pixels[:,0]>180)&(pixels[:,1]<70)&(pixels[:,2]<70)).sum()>50:
                    return True
        return False

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"),"TeX required")
    def test_original_beats_neighbor_png(self):
        cache=self.bundle("![drawing: plot]",incomplete=True)
        for path in [self.root/"source-1.png",cache/"source-1.png"]:
            Image.new("RGB",(96,96),"green").save(path)
        for mode in ("auto","appendix"):
            dest=self.root/mode
            book.build(None,dest,from_cache=cache,figure_mode=mode)
            self.assertTrue(self.red(dest/"notebook.pdf"))
        self.pdf.rename(self.root/"unavailable.pdf")
        with self.assertRaisesRegex(ValueError,"original PDF"):
            book.build(None,self.root/"without",from_cache=cache)

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"),"TeX required")
    def test_ink_reaches_final_pdf_on_rotated_page(self):
        with pymupdf.open(self.pdf) as doc:
            doc[0].set_rotation(90)
            self.pdf=self.root/"rotated.pdf"
            doc.save(self.pdf)
        original=digest(self.pdf)
        cache=self.bundle(figures.format_figure_marker(1,(250,210,760,790),"Plot",figure_id="p1-f1"))
        dest=self.root/"rotated"
        book.build(None,dest,from_cache=cache,theme="none")
        report=json.loads((dest/"review.json").read_text("utf8"))
        self.assertEqual(report["figures"]["1"][0]["asset_type"],"png_crop")
        self.assertTrue(self.red(dest/"notebook.pdf"))
        self.assertIn("1",report["review_flags_by_source_page"])
        self.assertEqual(digest(self.pdf),original)

    def test_archived_sign_compared_in_both_paths(self):
        for sub in ("","sequential"):
            folder=self.root/("a"*64)/"ocria"/"profile-123"/("2" if sub else "1")
            attempt=folder/sub
            attempt.mkdir(parents=True)
            def reply(raw,finish):
                msg=Mock()
                msg.json.return_value={"choices":[{"finish_reason":finish,"message":{"content":raw}}]}
                return msg
            session=Mock()
            session.post.side_effect=[reply("$$a=1$$","length"),reply("$$a=1$$\n$$b=-2$$","length"),
                                      reply("$$a=1$$\n$$b=2$$","stop")]
            with Image.new("RGB",(8,8)) as image:
                failed=ocr.page_result(session,"mock",image,"prompt",attempt,int(folder.name))
                self.assertTrue(failed["incomplete"])
                chosen=ocr.page_result(session,"mock",image,"prompt",attempt,int(folder.name))
            chosen.update(sequential_fallback=bool(sub),spec_hash="123")
            ocr.attach_retry_evidence(folder,chosen)
            self.assertEqual(chosen["retry_disagreements"],["b=-2"])
            self.assertEqual(chosen["attempt_history"]["source_sha256"],"a"*64)
            self.assertEqual(len(chosen["attempt_history"]["attempts"]),3)
            self.assertEqual(session.post.call_count,3)

    def test_brackets_and_bad_confidence(self):
        from notebook_export import accuracy
        from tools.score_notebook_fidelity import evaluate
        raw = r"$$a=1$$ and \[b=-2\] plus \(c=3\)"
        self.assertEqual(accuracy.equations(raw),["a=1","b=-2","c=3"])
        self.assertEqual(accuracy.retry_omissions(raw.replace("-2","2"),[raw]),["b=-2"])
        report=evaluate(dict(source_sha256="a"*64,pages={"1":dict(raw_markdown=raw)}),
                        dict(source_sha256="a"*64,independently_reviewed=True,
                             pages={"1":dict(kind="handwritten",markdown=raw.replace("-2","2"))}))
        self.assertLess(report["metrics"]["exact_equation_recall"],1)
        text='<!-- lv-figure: {"bbox":[100,200,300,400],"confidence":"high"} -->\n![drawing: line]'
        for _ in range(2):
            marker,=figures.extract_figure_markers(text,1)
            self.assertTrue(marker.has_explicit_box)
            self.assertIsNone(marker.bbox)

    def test_replay_provenance(self):
        from notebook_export.accuracy import fingerprint
        cache=self.bundle("x=5\nline",raw_sha256=fingerprint("x=-5\r\nline"))
        with self.assertRaisesRegex(ValueError,"digest mismatch"):
            book.load_cached_source(cache)
        path=cache/"review.json"
        report=json.loads(path.read_text())
        report["pages"]["1"]["raw_markdown"]="x=-5\nline"
        path.write_text(json.dumps(report))
        self.assertEqual(book.load_cached_source(cache).pages[1]["raw_markdown"],"x=-5\r\nline")
        folder=self.root/("profile-"+"0"*16)/"1"
        folder.mkdir(parents=True)
        (folder/"raw.md").write_bytes(b"value")
        (folder/"page.json").write_text(json.dumps(dict(page=1,rows=[{}],spec_hash="f"*64,
                                                        raw_sha256=fingerprint("value"))))
        with self.assertRaisesRegex(ValueError,"mismatched profile"):
            book.load_cached_source(folder.parent,engine="ocria")
