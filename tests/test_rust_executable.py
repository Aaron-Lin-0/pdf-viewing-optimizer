import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

from pdf_runtime import filehash


@unittest.skipUnless(os.environ.get('PDF_RUST_PROBE_EXE'), 'Rust probe executable not built')
class RustExecutableTests(unittest.TestCase):
    def test_both_probes_run_from_the_executable_without_a_sibling_library(self):
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, 'PDF_PYTHON': sys.executable}
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            executable = folder / Path(os.environ['PDF_RUST_PROBE_EXE']).name
            shutil.copyfile(os.environ['PDF_RUST_PROBE_EXE'], executable)
            source = folder / 'ink with café.pdf'
            with PdfWriter() as writer:
                page = writer.add_blank_page(200, 300)
                ink = DictionaryObject({
                    NameObject('/Subtype'): NameObject('/Ink'),
                    NameObject('/InkList'): ArrayObject([ArrayObject([NumberObject(n) for n in (1, 2, 3, 4)])]),
                    NameObject('/Contents'): TextStringObject('Exact (ink)'),
                })
                page[NameObject('/Annots')] = ArrayObject([writer._add_object(ink)])
                with source.open('xb') as stream:
                    writer.write(stream)
            expected_hash = filehash(source)

            def probe(*args):
                result = subprocess.run([str(executable), args[0], str(source), *args[1:]],
                                        cwd=root, env=env, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report['source_sha256'], expected_hash)
                self.assertEqual(report['executable_sha256'], filehash(executable))
                return report

            tokens = probe('tokens')
            self.assertGreater(tokens['tokens']['name']['matched'], 0)
            self.assertGreater(tokens['tokens']['literal']['matched'], 0)
            navigation = probe('navigation', '--repeats', '1')
            self.assertGreater(navigation['samples']['rust'][0]['arrays'], 0)
            self.assertEqual(filehash(source), expected_hash)
