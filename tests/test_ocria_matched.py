"""Offline checks only. All model calls are simulated."""

import itertools
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from importlib.util import find_spec

if not all(find_spec(m) for m in ("cv2", "pdfplumber", "numpy", "httpx", "requests", "yaml", "jinja2")):
    raise unittest.SkipTest("Optional notebook dependencies unavailable")

from PIL import Image
from tools import ocria_matched as bench


class MatchedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.refs = [dict(doc="class", p=n) for n in range(1, 13)]
        self.plan = dict(
            spec=bench.ocr.notebook_profile(bench.ocr.ocria_spec(), 2),
            batches=[
                dict(order=list(order), items=[{"page": f"class-p{2 * i + j}"} for j in (1, 2)])
                for i, order in enumerate(itertools.permutations("ABC"))
            ],
        )

    def test_fixed_conditions(self):
        bench.validate(self.plan, self.refs)
        self.assertEqual(sum(len(b[2]) for b in bench.pending(self.root, self.plan)), 36)
        self.plan["spec"]["temperature"] = 1
        with self.assertRaisesRegex(ValueError, "settings"):
            bench.validate(self.plan, self.refs)
        self.plan["spec"]["temperature"] = 0
        self.plan["batches"][0]["order"] = list("CBA")
        with self.assertRaisesRegex(ValueError, "order"):
            bench.validate(self.plan, self.refs)

    def test_duplicate_and_changed_plan(self):
        self.plan["batches"][0]["items"][0]["page"] = "class-p2"
        with self.assertRaisesRegex(ValueError, "pages"):
            bench.validate(self.plan, self.refs)
        bench.save(self.root / "plan.json", self.plan)
        with patch.object(bench.ocr, "server", side_effect=AssertionError("server reached")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                bench.live(None, None, self.root, "wrong")

    def test_reservations_and_failed_replies_never_overwrite(self):
        png = self.root / "input.png"
        Image.new("RGB", (10, 10), "white").save(png)

        def simulate(session, url, image, prompt, folder, **kwargs):
            (folder / "raw.md").write_text("partial")
            raise ValueError("truncated")

        with patch.object(bench.ocr, "transcribe", side_effect=simulate):
            self.assertEqual(
                bench.request(self.root, "class-p1", "A", png, "prompt", "mock", "test"), "failed"
            )
            with self.assertRaises(FileExistsError):
                bench.request(self.root, "class-p1", "A", png, "prompt", "mock", "test")
        folder = self.root / "class-p1-A"
        record = bench.read(folder / "result.json")
        self.assertGreater(record["elapsed_ns"], 0)
        self.assertEqual(record["error"], "truncated")
        self.assertEqual(bench.pending(self.root, self.plan)[0], (0, "A", ["class-p2"]))
        (self.root / "class-p2-A").mkdir()
        self.assertEqual(bench.pending(self.root, self.plan)[0][1], "B")
        (folder / "raw.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "prediction"):
            bench.pending(self.root, self.plan)

    def test_http_error_still_records_elapsed_time(self):
        with (
            bench.TimedSession() as session,
            patch.object(bench.requests.Session, "send", side_effect=bench.requests.Timeout("timeout")),
        ):
            with self.assertRaises(bench.requests.Timeout):
                session.send(None)
            self.assertGreater(session.http_ns, 0)

    def test_plan_mode_cannot_start_server(self):
        with (
            patch.object(bench, "freeze") as freeze,
            patch.object(bench, "live") as live,
            patch.object(bench, "read", return_value={}),
            patch("sys.argv", ["tool", "--manifest", "m", "--sources", "s", "--output", "out"]),
        ):
            bench.main()
            freeze.assert_called_once()
            live.assert_not_called()
