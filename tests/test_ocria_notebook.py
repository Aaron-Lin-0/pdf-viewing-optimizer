import json
from contextlib import nullcontext
from pathlib import Path
import shutil
import tempfile
import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("pdfplumber", "httpx", "requests", "jinja2", "yaml", "numpy")):
    raise unittest.SkipTest("Optional requirements-notebook.txt unavailable")
from unittest.mock import Mock, patch

from PIL import Image
from notebook_export import config
from notebook_export import localvault_notebook as nb
from notebook_export import localvault_notebook_vision as vision
from notebook_export import localvault_ocria_benchmark as backend
from notebook_export import localvault_ocria_render as renderer
from notebook_export.localvault_utils import atomic_write_text


class OCRNotebookTests(unittest.TestCase):
    def test_outline(self):
        doc = Mock()
        bookmarks = []
        for level, number, title in [(0,2,"Ch 1: Gas"), (1,3,"Work"), (2,4,"Problem")]:
            item = Mock(level=level)
            item.get_dest.return_value.get_index.return_value = number-1
            item.get_title.return_value = title
            bookmarks.append(item)
        doc.get_toc.return_value = bookmarks
        self.assertEqual(nb.source_outline(doc,[1,2,3,4],"book"),
                         {1:{},2:{"chapter":"Gas"},3:{"section":"Work"},4:{"subsection":"Problem"}})
        self.assertEqual(nb.source_outline(doc,[3],"book")[3]["chapter"], "Gas")

    def test_math_commands_and_unicode(self):
        self.assertEqual(vision.latex("math","Θν ε").strip(),r"\(\displaystyle \Theta \nu  \epsilon \)")
        for cmd in ("ll","gg","therefore","boxed"):
            self.assertIsNotNone(vision.latex("math", "a \\"+cmd+"{b}"))
        self.assertIsNone(vision.latex("math",r"\input{private}"))

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("pandoc"),"TeX and Pandoc required")
    def test_real_compile_and_cache_reuse(self):
        raw = r"""~~~markdown
# <u>Study</u>

Inline $a \ll b$ and $x \gg y$ stay together.

<u>Water</u> H<sub>2</sub>O and t<sup>2</sup> <mark>highlight</mark>

$$\boxed{E=mc^2}\therefore x>0$$

<table><tr><th colspan="2">Units</th></tr><tr><td rowspan="2">A</td><td>B</td></tr><tr><td>C</td></tr></table>

~~~mermaid
graph TD
A --> B
~~~

![drawing: Test]

$$\input{secret}$$
~~~
""".replace("~~~", chr(96)*3)
        def fake(session, url, image, prompt, cache):
            atomic_write_text(cache/"raw.md", raw)
            return backend.rows_from_markdown(raw), {}, 2
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp, patch.object(config, "NOTEBOOK_OUTPUT",Path(tmp)), \
                patch.object(backend,"server",return_value=nullcontext("mock")) as server, \
                patch.object(backend,"idle",return_value=True) as idle, \
                patch.object(backend,"preflight_ocria",return_value=backend.ocria_spec()), \
                patch.object(backend,"transcribe",side_effect=fake) as read:
            folder = Path(tmp)
            src = folder/"Study.pdf"
            Image.new("RGB",(120,100),"white").save(src)
            with patch.object(config,"OCRIA_PROMPT",src.with_suffix(".txt")):
                config.OCRIA_PROMPT.write_text("prompt")
                nb.build(src,folder/"plan",engine="ocria",plan=True)
                self.assertFalse(server.called)
                dest = folder/"draft"
                nb.build(src,dest,engine="ocria")
                nb.build(src,folder/"reused",engine="ocria")
            idle.assert_called_once()
            server.assert_called_once()
            read.assert_called_once()
            tex = (dest/"notebook.tex").read_text(encoding="utf8")
            self.assertNotIn(r"\input{secret}",tex)
            self.assertNotIn(r"\subsection{Study}",tex)
            for token in [r"\(a \ll b\)",r"\formula{\boxed",r"\multirow",r"\multicolumn",
                          r"\uline{Water}",r"\textsuperscript{2}",r"\textsubscript{2}",
                          "highlight","graph TD",r"\lvfigure{assets/source-p1.png}{Test}{1}{1}"]:
                self.assertIn(token,tex)
            self.assertEqual(raw,(dest/"source-1.md").read_text(encoding="utf8"))
            md_out = (dest/"notebook.md").read_text(encoding="utf8")
            self.assertIn("![Test](assets/source-p1.png)", md_out)
            record=json.loads((dest/"review.json").read_text(encoding="utf8"))
            self.assertEqual(record["pages"]["1"]["rows"],backend.rows_from_markdown(raw))
            self.assertTrue((dest/"assets/source-p1.png").is_file())
            self.assertFalse((dest/"ink-1.png").exists())

    def test_fence_and_duplicate_heading(self):
        self.assertEqual(renderer.clean("# <u>Test</u>\n\nBody",["TEST"]), "Body")
