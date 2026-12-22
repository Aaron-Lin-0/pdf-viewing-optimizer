from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfReader
from pypdf.generic import ArrayObject, NameObject, NumberObject, TextStringObject

from batch_workflow import BatchController, plan_batch
from geometry import ink_body, page_signature
from handwriting import FORM_CALL
from pdf_runtime import filehash
from rust_optimizer import RustDirectBackend
from test_inline_handwriting import BODY, IDENTITY, TRANSFORMED, fixture


@unittest.skipUnless(os.environ.get('PDF_RUST_OPTIMIZER_CLI'), 'Rust optimizer executable not built')
class RustOptimizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.executable = Path(os.environ['PDF_RUST_OPTIMIZER_CLI']).resolve(strict=True)
        cls.library = cls.executable.with_name('pdf_navigation_pilot.dll')

    def test_native_form_and_ink_analysis_matches_python(self):
        backend = RustDirectBackend(self.library)
        separate = b'2. w -0.0 +.5 m 12 12 l S\n3 w 1 1 m 1 1 l S\n'
        for body in (BODY, separate):
            self.assertEqual(backend.ink_digest(body), ink_body(body))
            self.assertIsNone(backend.ink_digest(body + b'q'))
        self.assertIsNone(backend.ink_digest(BODY + separate))
        self.assertNotEqual(backend.ink_digest(separate), backend.ink_digest(separate.replace(b'12 12', b'12.00001 12')))
        calls = IDENTITY + TRANSFORMED + IDENTITY
        self.assertEqual(backend.form_calls(calls), [
            (match[0], match[1], match[2]) for match in FORM_CALL.finditer(calls)])
        self.assertIsNone(backend.form_calls(calls + b'\n'))

    def test_cli_and_reviewed_batch_publish_real_verified_viewing_copies(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            source, cli = root / 'original café.pdf', root / 'rust-cli.pdf'
            with closing(fixture()[0]) as writer:
                writer.root_object[NameObject('/NumericFixture')] = ArrayObject([NumberObject(n) for n in (1, 2, 3, 4)])
                writer._add_object(TextStringObject('discarded writer history ' * 3000))
                with source.open('xb') as stream:
                    writer.write(stream)
            original_hash = filehash(source)
            env = {**os.environ, 'PDF_PYTHON': sys.executable}
            default = root / 'default.pdf'
            result = subprocess.run([str(self.executable), str(source), str(default)], env=env,
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(default.with_suffix('.json').read_bytes())['status'], 'unverified')
            command = [str(self.executable), str(source), str(cli), '--verify', '--expected-source-sha256', original_hash]
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_verified(source, cli, original_hash)

            with patch.dict(os.environ, {'PDF_RUST_BACKEND': str(self.library)}):
                jobs = plan_batch([source], profile='quick', optimizer='adaptive', skip_verification=False)
                self.assertEqual(jobs[0].status, 'ready', jobs[0].error)
                job, = BatchController(jobs).run()
            self.assertEqual(job.status, 'optimized', job.error)
            self.assert_verified(source, job.output, original_hash)

    def assert_verified(self, source, output, original_hash):
        report = json.loads(output.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(report['status'], 'optimized', report.get('reason'))
        self.assertEqual(report['source_sha256'], original_hash)
        self.assertEqual(filehash(source), original_hash)
        self.assertEqual(report['output_sha256'], filehash(output))
        self.assertLess(output.stat().st_size, source.stat().st_size)
        self.assertEqual(report['acceptance_context']['rust_backend']['library_sha256'], filehash(self.library))
        self.assertGreater(report['rust_work']['arrays'], 0)
        self.assertGreater(report['rust_work']['form_calls'], 0)
        self.assertGreater(report['rust_work']['ink_bodies'], 0)
        self.assertTrue(report['verification']['exact'])
        self.assertTrue(report['verification']['complete'])
        self.assertTrue(all(page['exact'] for page in report['pdfjs_all_pages']))
        self.assertEqual(report['transformations']['inlined_form_calls'], 2)
        with PdfReader(source) as before, PdfReader(output) as after:
            for index in range(len(before.pages)):
                self.assertEqual(page_signature(before, index), page_signature(after, index))
