import os
from pathlib import Path
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import NameObject, TextStringObject

@unittest.skipUnless(os.environ.get('PDF_RUST_PROBE_GUI'), 'Rust probe GUI executable not built')
class RustProbeGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from tools.rust_probe_gui import ProbeWindow

        self.executable = Path(os.environ['PDF_RUST_PROBE_GUI']).resolve(strict=True)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = ProbeWindow(self.root, self.executable)

    def finish_check(self):
        deadline = monotonic() + 15
        while self.app.process is not None and monotonic() < deadline:
            self.root.update()
            sleep(0.02)
        self.assertIsNone(self.app.process)

    def test_file_picker_runs_both_checks_and_shows_the_matching_report(self):
        from tools.rust_probe_gui import NAVIGATION, TOKENS, command_for

        self.assertTrue(self.app.run_button.instate(('disabled',)))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'generated café.pdf'
            with PdfWriter() as writer:
                writer.add_blank_page(width=200, height=300)
                writer.root_object[NameObject('/Detail')] = TextStringObject('One (literal)')
                with path.open('xb') as stream:
                    writer.write(stream)
            with patch('tools.rust_probe_gui.filedialog.askopenfilename', return_value=str(path)):
                self.app.browse_button.invoke()
            self.assertEqual(self.app.source.get(), str(path))
            self.assertTrue(self.app.run_button.instate(('!disabled',)))
            self.app.repeats.set('0')
            self.app.run_button.invoke()
            self.assertIn('positive', self.app.status.get())
            self.assertIsNone(self.app.process)
            self.app.repeats.set('1')
            self.app.run_button.invoke()
            self.assertTrue(self.app.cancel_button.instate(('!disabled',)))
            self.finish_check()
            self.assertEqual(len(self.app.table.get_children()), 4)
            self.assertIn('fingerprints match', self.app.status.get())
            self.assertTrue(self.app.copy_button.instate(('!disabled',)))

            self.app.mode.set(TOKENS)
            self.assertFalse(self.app.nav_options.winfo_manager())
            self.assertTrue(self.app.copy_button.instate(('disabled',)))
            self.app.run_button.invoke()
            self.finish_check()
            self.assertEqual(len(self.app.table.get_children()), 2)
            self.assertEqual(self.app.report['pages'], 1)
            self.assertGreater(self.app.report['tokens']['literal']['matched'], 0)

            navigation = command_for(self.executable, str(path), NAVIGATION, '2', True)
            self.assertEqual(navigation[-3:], ['--repeats', '2', '--classic-incremental'])

    def test_cancel_stops_the_owned_check_and_reenables_run(self):
        self.app.source.set('queued.pdf')
        with patch('tools.rust_probe_gui.command_for', return_value=[sys.executable, '-c', 'import time; time.sleep(60)']):
            self.app.run_button.invoke()
        process = self.app.process
        self.assertIsNotNone(process)
        self.app.cancel_button.invoke()
        self.finish_check()
        self.assertIsNotNone(process.poll())
        self.assertEqual(self.app.status.get(), 'Check cancelled.')
        self.assertTrue(self.app.run_button.instate(('!disabled',)))
