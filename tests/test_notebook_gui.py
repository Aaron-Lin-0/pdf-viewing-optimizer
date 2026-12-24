"""Check that the optional dialog is independent of normal optimizer profiles."""
from pathlib import Path
import tempfile
import unittest

from notebook_gui import notebook_args


class NotebookDialogTests(unittest.TestCase):
    def test_engine_specific_options_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf = root / "notes.pdf"
            pdf.touch()
            settings = dict(source=str(pdf), output=str(root / "new"), engine="ocria",
                            slots="auto", mtp="4", start=True, theme="compact", pages="1-3")
            args = notebook_args(settings)
            self.assertEqual(args[-4:], ["--ocria-slots", "auto", "--ocria-mtp", "4"])
            self.assertNotIn("--start-server", args)
            settings.update(engine="qwen")
            with self.assertRaisesRegex(ValueError, "Choose Auto"):
                notebook_args(settings)
            settings.update(engine="render-only", source=str(root))
            offline = notebook_args(settings)
            self.assertEqual(offline[:3], ["--from-cache", str(root), "--render-only"])
            self.assertNotIn("--ocria-mtp", offline)
            self.assertNotIn("--start-server", offline)
            settings.update(output=str(root))
            with self.assertRaises(ValueError):
                notebook_args(settings)
