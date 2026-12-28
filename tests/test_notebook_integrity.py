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
