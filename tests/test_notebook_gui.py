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

    def test_auto_preserves_detection_and_checks_paths(self):
        from notebook_gui import fresh_folder
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", NOTEBOOK_OUTPUT=folder):
            source = Path(folder) / "sample.pdf"
            source.touch()
            Path(fresh_folder(source)).mkdir()
            settings = dict(engine="auto", source=str(source), output=fresh_folder(source),
                            slots="2", mtp="4", columns="2", theme="none")
            args = notebook_args(settings)
            self.assertNotIn("--ocria-slots", args)
            self.assertIn("--columns", args)
            self.assertTrue(settings["output"].endswith("-2"))
            with self.assertRaises(ValueError):
                notebook_args(dict(settings, output=str(source / "bad")))
            with self.assertRaises(ValueError):
                notebook_args(dict(settings, **{"figure-overrides": "absent.json"}))

    def test_dialog_offline_plan_export_and_links(self):
        import json
        import time
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from importlib.util import find_spec
        import shutil
        from notebook_gui import show_notebook
        if not all(find_spec(m) for m in ("pdfplumber", "httpx", "yaml", "jinja2", "numpy", "requests")) or not (
                shutil.which("xelatex") and shutil.which("pandoc")):
            self.skipTest("Optional notebook tools unavailable")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No Tk display")
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", NOTEBOOK_OUTPUT=folder):
            cache = Path(folder) / "bundle"
            cache.mkdir()
            (cache / "review.json").write_text(json.dumps({
                "engine": "ocria", "source": "synthetic.pdf", "outline": {"1": {"chapter": "Test"}},
                "pages": {"1": {"page": 1, "raw_markdown": "Test equation $x^2$.",
                                "rows": [{"kind": "text", "value": "Test equation"},
                                         {"kind": "math", "value": "x^2"},
                                         {"kind": "text", "value": "."}], "warnings": []}}}))
            dialog = show_notebook(root)

            def walk(parent):
                for child in parent.winfo_children():
                    yield child
                    yield from walk(child)

            def button(label):
                return next(w for w in walk(dialog) if isinstance(w, (ttk.Button, ttk.Checkbutton))
                            and str(w["text"]) == label)

            def wait():
                deadline = time.monotonic() + 60
                while dialog.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.02)
                self.assertFalse(dialog.busy)

            fields = {w.winfo_name(): w for w in walk(dialog) if isinstance(w, ttk.Entry)}
            button("Advanced settings").invoke()
            for mode in ("ocria", "auto", "render-only"):
                fields["engine"].set(mode)
                fields["engine"].event_generate("<<ComboboxSelected>>")
                self.assertEqual(fields["slots"].instate(["disabled"]), mode != "ocria")
            with patch("notebook_gui.filedialog.askdirectory", side_effect=["", str(cache)]):
                button("Browse…").invoke()
                self.assertFalse(fields["source"].get())
                button("Browse…").invoke()
            fields["theme"].set("times-academic")
            fields["pages"].insert(0, "1")
            dest = Path(fields["output"].get())
            button("Plan only").invoke()
            self.assertTrue(dialog.busy)
            button("Cancel").invoke()
            wait()
            self.assertFalse(dest.exists())
            log = next(w for w in walk(dialog) if isinstance(w, tk.Text))
            self.assertIn("Interrupted", log.get("1.0", "end"))
            button("Plan only").invoke()
            wait()
            self.assertIn("Plan only (offline)", log.get("1.0", "end"))
            button("Export notebook").invoke()
            wait()
            self.assertTrue((dest / "notebook.pdf").exists(), log.get("1.0", "end"))
            with patch("notebook_gui.os.startfile", create=True) as launch:
                for label, name in (("Review", "review.json"), ("PDF", "notebook.pdf"),
                                    ("TeX", "notebook.tex"), ("Markdown", "notebook.md"), ("Folder", "")):
                    button(label).invoke()
                    launch.assert_called_with(dest / name)
