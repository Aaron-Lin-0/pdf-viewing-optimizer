from pathlib import Path
import tempfile
import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("pdfplumber", "httpx", "requests", "jinja2", "yaml", "numpy")):
    raise unittest.SkipTest("Optional requirements-notebook.txt unavailable")
from unittest.mock import Mock, MagicMock, patch
from contextlib import contextmanager
import threading
import json
import requests
from notebook_export import config
from notebook_export import localvault_ocria_benchmark as backend
from notebook_export.localvault_utils import atomic_write_text, compute_content_hash

from PIL import Image

from notebook_export.localvault_ocria_benchmark import rows_from_markdown, transcribe


class OCRiaTests(unittest.TestCase):
    def test_stop_with_broken_wrapper_defers_and_keeps_each_attempt(self):
        session = Mock()
        bad = "\x60\x60\x60markdown\n$$F=ma$$\n\nLast incomplete equation $v="
        session.post.return_value.json.return_value = {
            "choices": [{"message": {"content": bad}, "finish_reason": "stop"}]}
        with tempfile.TemporaryDirectory() as tmp, Image.new("RGB", (12, 12)) as image:
            folder = Path(tmp)
            with self.assertRaises(backend.OCRiaTruncated):
                backend.page_result(session,"local",image,"prompt",folder,1,defer_truncation=True)
            self.assertEqual(session.post.call_count,1)
            session.post.return_value.json.return_value = {
                "choices": [{"message": {"content": "<table><tr><td>1"}, "finish_reason": "stop"}]}
            failed = backend.page_result(session,"local",image,"prompt",folder,1)
            self.assertTrue(failed["incomplete"])
            self.assertEqual(failed["raw_markdown"],bad)
            self.assertEqual(session.post.call_count,2)
            self.assertFalse((folder/"page.json").exists())
            session.post.return_value.json.return_value = {
                "choices": [{"message": {"content": "complete"}, "finish_reason": "stop"}]}
            backend.page_result(session,"local",image,"prompt",folder,1)
            previous, = (folder/"retry").glob("previous-*/raw.md")
            self.assertEqual(previous.read_text(),"<table><tr><td>1")
            self.assertTrue(previous.with_name("response.json").is_file())
            self.assertEqual((folder/"raw.md").read_bytes(),bad.encode())

    def test_repeating_tail_and_empty_crops(self):
        self.assertIn("Looping",backend.completion_problem(("long equation\nsecond formula\n")*8))
        self.assertIsNone(backend.completion_problem("| 1 | 2 | 3 | 4 |\n"*10))
        self.assertIn("spacing",backend.completion_problem(r"\qquad "*24+"\\qu"))
        sentinel = "\x60\x60\x60markdown\nNO_CONTENT_HERE\n\x60\x60\x60"
        self.assertIsNone(backend.completion_problem(sentinel))
        self.assertTrue(backend.completion_problem(sentinel,region=True))
        self.assertIsNone(backend.completion_problem("$$x=2$$\n\nProse continued"))

    def test_old_profile_retry_disagreement_is_reviewable_without_rewriting_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            atomic_write_text(root/"raw.md", "$$x=-1$$\n\n$N$")
            atomic_write_text(root/"sequential/raw.md", "$$x=1$$")
            entry = dict(page=1, warnings=[], rows=[{"kind":"math","value":"x=1"}],
                         raw_sha256=compute_content_hash(root/"sequential/raw.md"),
                         spec_hash="profile",sequential_fallback=True)
            source = json.dumps(entry)
            atomic_write_text(root/"page.json",source)
            result = backend.cached_page(root,"profile",1)
            self.assertEqual(result["retry_disagreements"],["x=-1","N"])
            self.assertEqual((root/"page.json").read_text(),source)

    def test_caption_with_inline_variable(self):
        rows = rows_from_markdown("**Volume ($V$):** sample ($V=3$)")
        self.assertEqual(rows[0]["value"], "Volume (V): sample (")
        self.assertEqual(rows[1]["value"], "V=3")

    def test_markdown(self):
        rows = rows_from_markdown("## **<u>Energy</u>**\n<hr/>\n$x=2$ and $$\ny=3\n$$")
        self.assertEqual([row["kind"] for row in rows], ["text", "math", "text", "math"])
        self.assertEqual([row["value"] for row in rows], ["Energy", "x=2", "and", "y=3"])

    def test_truncated_output_preserved_without_score(self):
        session = Mock()
        session.post.return_value.json.return_value = {
            "choices": [{"message": {"content": "$x=2$"}, "finish_reason": "length"}]}
        with tempfile.TemporaryDirectory() as tmp, Image.new("RGB", (32, 32)) as image:
            with self.assertRaises(ValueError):
                transcribe(session, "local", image, "prompt", Path(tmp))
            self.assertEqual((Path(tmp) / "raw.md").read_text(), "$x=2$")
        body = session.post.call_args.kwargs["json"]
        self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(body["temperature"], 0)
        self.assertEqual([p["type"] for p in body["messages"][1]["content"]], ["image_url"])


class OCRiaConcurrencyTests(unittest.TestCase):
    def test_profile_and_legacy(self):
        legacy = backend.ocria_spec()
        self.assertNotIn("slots", legacy)
        single = backend.notebook_profile(legacy, 1)
        pair = backend.notebook_profile(legacy, 5)
        self.assertEqual((single["slots"], single["mtp"], single["context_size"], single["max_tokens"]),
                         (1, 4, 32768, 24576))
        self.assertEqual((pair["slots"], pair["mtp"], pair["context_size"], pair["max_tokens"]),
                         (2, 4, 49152, 16384))
        baseline = backend.notebook_profile(legacy, 5, slots="1", mtp=0)
        self.assertNotEqual(backend.profile_hash(pair), backend.profile_hash(baseline))
        self.assertNotIn("slots", legacy)
        with self.assertRaises(ValueError):
            backend.notebook_profile(legacy, 3, slots=4)

    def test_server_launch_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            health = Mock()
            health.get.return_value.status_code = 200
            proc = Mock()
            proc.poll.return_value = None
            with patch.object(backend.subprocess, "Popen", return_value=proc):
                for slots, mtp in [(1, 0), (1, 4), (2, 4)]:
                    dest = root / f"{slots}-{mtp}"
                    with backend.server(["weights", "projector"], dest, health, "llama-server",
                                        image_limit=8192, slots=slots, mtp=mtp):
                        cmd = json.loads((dest/"command.json").read_text())
                    self.assertEqual(cmd[cmd.index("-np")+1], str(slots))
                    self.assertEqual(cmd[cmd.index("-c")+1], "49152" if slots == 2 else "32768")
                    self.assertEqual("--cont-batching" in cmd, slots == 2)
                    self.assertEqual("--spec-type" in cmd, mtp > 0)
                    if mtp:
                        self.assertEqual(cmd[cmd.index("--spec-draft-n-max")+1], str(mtp))

    def test_parallel_order_checkpoint_and_sequential_fallback(self):
        main_thread = threading.get_ident()
        calls, launches = [], []
        barrier = threading.Barrier(2)
        lock = threading.Lock()
        @contextmanager
        def fake_server(models, directory, health, executable, **kw):
            launches.append(kw["slots"])
            yield "parallel" if kw["slots"] == 2 else "sequential"

        def fake_image(page):
            self.assertEqual(threading.get_ident(), main_thread)
            return Image.new("RGB", (32, 32), "white")

        def fake_page(session, url, image, prompt, folder, n, **kw):
            with lock:
                calls.append((url, n, kw.get("max_tokens"), id(session)))
            if url == "parallel" and n in (1, 2):
                barrier.wait(timeout=10)
            if url == "parallel" and n == 2:
                atomic_write_text(folder/"raw.md", "truncated")
                raise backend.OCRiaTruncated("length")
            text = f"Page {n}: $x={n}$"
            atomic_write_text(folder/"raw.md", text)
            return {"page": n, "rows": backend.rows_from_markdown(text), "warnings": [],
                    "request_seconds": 1, "raw_sha256": compute_content_hash(folder/"raw.md")}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompt = root/"prompt.txt"
            prompt.write_text("prompt")
            doc = MagicMock()
            spec = backend.notebook_profile(backend.ocria_spec(), 3)
            with patch.object(config, "OCRIA_PROMPT", prompt), \
                    patch.object(backend, "idle", return_value=True), \
                    patch.object(backend, "server", side_effect=fake_server), \
                    patch.object(backend, "provider_image", side_effect=fake_image), \
                    patch.object(backend, "page_result", side_effect=fake_page), \
                    patch("notebook_export.localvault_converter.notebook_page_chunks", return_value=[]):
                results = backend.extract_pages(root/"source.pdf", doc, [1, 2, 3], root/"cache", spec)
                self.assertEqual(list(results), [1, 2, 3])
                self.assertEqual(launches, [2, 1])
                self.assertEqual(results[2]["raw_markdown"], "Page 2: $x=2$")
                self.assertTrue(results[2]["sequential_fallback"])
                self.assertEqual(results[2]["inference_slots"], 1)
                self.assertEqual((root/"cache/2/raw.md").read_text(), "truncated")
                self.assertEqual((root/"cache/2/sequential/raw.md").read_text(), "Page 2: $x=2$")
                pair_calls = [c for c in calls if c[0]=="parallel"]
                self.assertEqual(len(pair_calls), 3)
                self.assertEqual({c[2] for c in pair_calls}, {16384})
                self.assertNotEqual(pair_calls[0][3], pair_calls[1][3])
                second = backend.extract_pages(root/"source.pdf", doc, [1, 2, 3], root/"cache", spec)
                self.assertEqual(list(second), [1, 2, 3])
                self.assertEqual(len(calls), 4)
                self.assertEqual(launches, [2, 1])
                from notebook_export import localvault_notebook as nb
                profile = root/"profile-example"
                (root/"cache").rename(profile)
                offline = nb.load_cached_source(profile, engine="ocria")
                self.assertEqual(offline.pages[2]["raw_markdown"], "Page 2: $x=2$")
                atomic_write_text(profile/"2/sequential/raw.md", "changed")
                with self.assertRaisesRegex(ValueError, "checkpoint page 2"):
                    nb.load_cached_source(profile, engine="ocria")
                offline = nb.load_cached_source(profile, engine="ocria", page_spec="1,3")
                self.assertEqual(list(offline.pages), [1, 3])

    def test_parallel_startup_failure_recovers_single_slot(self):
        launches = []
        @contextmanager
        def fake_server(models, directory, health, executable, **kw):
            launches.append(kw["slots"])
            if kw["slots"] == 2:
                raise backend.OCRiaServerStartupError("simulated allocation failure")
            yield "sequential"

        def fake_page(session, url, image, prompt, folder, n, **kw):
            atomic_write_text(folder/"raw.md", f"Page {n}: $x=1$")
            return {"page": n, "rows": [{"kind": "math", "value": "x=1"}],
                    "warnings": [], "request_seconds": 1, "raw_sha256": compute_content_hash(folder/"raw.md")}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompt = root/"prompt.txt"
            prompt.write_text("prompt")
            doc = MagicMock()
            spec = backend.notebook_profile(backend.ocria_spec(), 2)
            with patch.object(config, "OCRIA_PROMPT", prompt), \
                    patch.object(backend, "idle", return_value=True), \
                    patch.object(backend, "server", side_effect=fake_server), \
                    patch.object(backend, "provider_image", side_effect=lambda page: Image.new("RGB", (8, 8))), \
                    patch.object(backend, "page_result", side_effect=fake_page), \
                    patch("notebook_export.localvault_converter.notebook_page_chunks", return_value=[]):
                result = backend.extract_pages(root/"source.pdf", doc, [1, 2], root/"cache", spec)
                self.assertEqual(launches, [2, 1])
                self.assertEqual(list(result), [1, 2])
                self.assertTrue(all(p["sequential_fallback"] for p in result.values()))

    def test_old_benchmark_profile_stays_sequential(self):
        self.assertNotIn("mtp", backend.ocria_spec())


class OCRiaFeedbackTests(unittest.TestCase):
    def test_configurable_gpu_floor_and_competing_process(self):
        with patch.object(config, "OCRIA_MIN_FREE_VRAM_MIB", 6000), \
                patch.object(backend.subprocess, "check_output", side_effect=['"explorer.exe",', "6120\n"]):
            ready, reason = backend.gpu_readiness()
            self.assertTrue(ready)
            self.assertIn("6120", reason)
        with patch.object(backend.subprocess, "check_output", return_value='"llama-server.exe",'):
            ready, reason = backend.gpu_readiness()
            self.assertFalse(ready)
            self.assertIn("llama-server.exe", reason)

    def test_wait_explains_blocker(self):
        with patch.object(backend, "idle", side_effect=[False, True]), \
                patch.object(backend, "gpu_readiness", return_value=(False, "6200 MiB free VRAM")), \
                patch.object(backend.time, "sleep"), patch("builtins.print") as out:
            backend.wait_for_idle()
            self.assertIn("6200 MiB", str(out.call_args_list))

    def test_malformed_completion_is_reviewable(self):
        session = Mock()
        session.post.return_value.json.return_value = {"choices": []}
        with tempfile.TemporaryDirectory() as tmp, Image.new("RGB", (8, 8)) as image:
            with self.assertRaisesRegex(ValueError, "invalid completion"):
                backend.transcribe(session, "local", image, "prompt", Path(tmp))
            self.assertTrue((Path(tmp)/"response.json").exists())

    def test_live_server_page_failure_retains_original_and_continues(self):
        launches, calls = [], []
        @contextmanager
        def fake_server(*args, **kwargs):
            launches.append(kwargs["slots"])
            yield "http://127.0.0.1:1/v1/chat/completions"
        def fake_page(session, url, image, prompt, folder, n, **kw):
            calls.append(n)
            if n == 1:
                raise requests.HTTPError("page rejected")
            atomic_write_text(folder/"raw.md", "valid")
            return {"page": n, "rows": [{"kind":"text","value":"valid"}],
                    "warnings": [], "request_seconds":1, "raw_sha256":compute_content_hash(folder/"raw.md")}

        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            prompt=root/"prompt.txt"; prompt.write_text("prompt")
            fake_session=MagicMock()
            fake_session.__enter__.return_value=fake_session
            fake_session.get.return_value.status_code=200
            with patch.object(config, "OCRIA_PROMPT", prompt), \
                    patch.object(backend, "idle", return_value=True), \
                    patch.object(backend, "server", side_effect=fake_server), \
                    patch.object(backend.requests, "Session", return_value=fake_session), \
                    patch.object(backend, "provider_image", side_effect=lambda page: Image.new("RGB", (8,8))), \
                    patch.object(backend, "page_result", side_effect=fake_page), \
                    patch("notebook_export.localvault_converter.notebook_page_chunks", return_value=[]):
                spec=backend.notebook_profile(backend.ocria_spec(), 2, slots="1")
                result=backend.extract_pages(root/"src.pdf", MagicMock(), [1,2], root/"cache", spec)
            self.assertEqual(calls,[1,2])
            self.assertEqual(launches,[1])
            self.assertTrue(result[1]["incomplete"])
            self.assertIn("original page retained", result[1]["warnings"][0])
            self.assertFalse((root/"cache/1/page.json").exists())
            self.assertTrue((root/"cache/2/page.json").exists())

    def test_dead_server_restarts_only_unfinished(self):
        launches, calls = [], []
        @contextmanager
        def fake_server(*args, **kwargs):
            launches.append(kwargs["slots"])
            yield "http://127.0.0.1:1/v1/chat/completions"
        def fake_page(session, url, image, prompt, folder, n, **kw):
            calls.append(n)
            if n == 2 and calls.count(2) == 1:
                raise requests.ConnectionError("lost server")
            atomic_write_text(folder/"raw.md", "valid")
            return {"page": n, "rows": [{"kind":"text","value":"valid"}],
                    "warnings": [], "request_seconds":1, "raw_sha256":compute_content_hash(folder/"raw.md")}

        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            prompt=root/"prompt.txt"; prompt.write_text("prompt")
            fake_session=MagicMock()
            fake_session.__enter__.return_value=fake_session
            fake_session.get.side_effect=requests.ConnectionError("offline")
            with patch.object(config, "OCRIA_PROMPT", prompt), \
                    patch.object(backend, "idle", return_value=True), \
                    patch.object(backend, "server", side_effect=fake_server), \
                    patch.object(backend.requests, "Session", return_value=fake_session), \
                    patch.object(backend, "provider_image", side_effect=lambda page: Image.new("RGB", (8,8))), \
                    patch.object(backend, "page_result", side_effect=fake_page), \
                    patch("notebook_export.localvault_converter.notebook_page_chunks", return_value=[]):
                spec=backend.notebook_profile(backend.ocria_spec(), 3, slots="1")
                result=backend.extract_pages(root/"src.pdf", MagicMock(), [1,2,3], root/"cache", spec)
            self.assertEqual(calls,[1,2,2,3])
            self.assertEqual(launches,[1,1])
            self.assertEqual(list(result),[1,2,3])
