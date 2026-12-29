"""Freeze a local three-arm OCRia comparison. No server or GPU in plan mode."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import pypdfium2 as pdfium
    from PIL import Image
    import requests
    from notebook_export import config, localvault_ocria_benchmark as ocr, source_evidence
    from notebook_export.localvault_utils import acquire_run_lock, release_run_lock, compute_content_hash
except ImportError as exc:
    if __name__ == "__main__":
        raise SystemExit(
            f"{exc}. Install requirements-notebook.txt in the optimizer environment "
            "(see docs/notebooks.md for optional setup and recovery)."
        ) from exc
    raise


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def save(path, data):
    path = Path(path)
    payload = json.dumps(data, indent=2, sort_keys=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as stream:
            stream.write(payload)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        # Exclusive publish: hard-link fails cleanly if target already exists (no torn writes or overwrites).
        try:
            os.link(tmp_path, path)
        except FileExistsError:
            raise
        except OSError as exc:
            if path.exists():
                raise FileExistsError(path) from exc
            with path.open("x", encoding="utf8") as stream:
                stream.write(payload)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def digest(path):
    value = compute_content_hash(path)
    require(value, f"Cannot hash {path}")
    return value


def validate(manifest, refs):
    require(manifest["spec"] == ocr.notebook_profile(ocr.ocria_spec(), 2), "Unexpected OCRia settings")
    batches = manifest["batches"]
    orders = [tuple(b["order"]) for b in batches]
    require(sorted(orders) == list(itertools.permutations("ABC")), "Unbalanced arm order")
    require(all(len(b["items"]) == 2 for b in batches), "Expected two pages per batch")
    pages = [item["page"] for b in batches for item in b["items"]]
    index = {f"{r['doc']}-p{r['p']}": r for r in refs}
    require(len(refs) == len(set(pages)) == 12 and set(pages) == set(index), "Frozen pages differ")
    for ref in refs:
        require(ref["doc"].isalnum() and type(ref["p"]) is int and ref["p"] > 0, "Invalid source label")
    return index


def identities(manifest_path, sources):
    m = read(manifest_path)
    expected = {**m["sources"], **m["controls"]}
    require(set(expected) == set(sources), "Supply all source and control paths")
    for name, value in expected.items():
        require(digest(Path(sources[name])) == value, f"Source changed: {name}")
    ref = Path(m["input_folder"]).parent / "reference-frozen.json"
    require(digest(ref) == m["reference_sha"], "Frozen reference changed")
    require(ocr.preflight_ocria() == ocr.ocria_spec(), "Model or prompt mismatch")
    return dict(
        manifest=digest(manifest_path),
        sources=expected,
        reference=digest(ref),
        server=digest(config.OCRIA_SERVER),
        harness=digest(Path(__file__)),
        provider=digest(Path(ocr.__file__)),
        regions=digest(Path(source_evidence.__file__)),
        encoder=digest(Path(sys.modules[ocr.image_part.__module__].__file__)),
    )


def prompts(m):
    base = config.OCRIA_PROMPT.read_bytes().decode("utf8")
    start = base.index("Charts, Graphs, and Figures:")
    variant = base[:start] + m["replacement"] + base[base.index("Images:", start) :]
    require(hashlib.sha256(variant.encode()).hexdigest() == m["variant_B_sha256"], "Prompt B changed")
    return {"A": base, "B": variant, "C": base}


def freeze(manifest_path, sources, root):
    m = read(manifest_path)
    archive = Path(m["input_folder"])
    refs = validate(m, read(archive.parent / "reference-frozen.json")["references"])
    identity = identities(manifest_path, sources)
    prompts(m)
    root.mkdir(parents=True, exist_ok=False)
    images = {}
    for batch in m["batches"]:
        for item in batch["items"]:
            label = item["page"]
            ref = refs[label]
            print("Verifying", label, flush=True)
            with pdfium.PdfDocument(sources[ref["doc"]]) as doc, closing(doc[ref["p"] - 1]) as page:
                for arm in ("full", "crop"):
                    path = archive / label / arm / "input.png"
                    require(digest(path) == item[arm + "_sha256"], f"Archived {arm} changed: {label}")
                    with (
                        Image.open(path) as original,
                        (
                            ocr.provider_image(page)
                            if arm == "full"
                            else source_evidence.crop_page(page, ref["box"])
                        ) as rendered,
                    ):
                        require(
                            original.mode == "RGB"
                            and original.size == rendered.size
                            and original.tobytes() == rendered.tobytes(),
                            f"Pixel mismatch: {label} {arm}",
                        )
                full = archive / label / "full/input.png"
                larger = root / (label + ".png")
                with ocr.provider_image(page, pixel_budget=5_120_000) as image, larger.open("xb") as dest:
                    image.save(dest, format="PNG")
                with Image.open(full) as original:
                    require(image.size != original.size, f"No resolution contrast: {label}")
                    images[label] = dict(
                        full=item["full_sha256"],
                        larger=digest(larger),
                        pixels_A_B=original.size,
                        pixels_C=image.size,
                    )
    require(identity == identities(manifest_path, sources), "Inputs changed during planning")
    plan = dict(
        identity=identity,
        images=images,
        batches=m["batches"],
        settings=m["spec"],
        status="planned only",
        requests=36,
        controls="Skipped: no frozen control items",
    )
    save(root / "plan.json", plan)
    print("Plan only. No inference. Plan SHA-256", digest(root / "plan.json"))


def _validate_result_record(folder: Path, label: str, arm: str, plan: dict | None = None) -> dict:
    """Validate a saved `result.json` alongside its raw/response artifacts."""
    result_path = folder / "result.json"
    try:
        record = read(result_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupt or unreadable benchmark result {result_path}: {exc}") from exc
    require(isinstance(record, dict), f"Invalid result object in {result_path}")
    require(record.get("label") == label and record.get("arm") == arm, "Misplaced result")
    files = record.get("files")
    require(isinstance(files, dict), f"Missing or invalid 'files' map in {result_path}")
    for name, expected_sha in files.items():
        require(
            isinstance(name, str) and name in ("raw.md", "response.json"),
            f"Unexpected artifact entry {name!r} in {result_path}",
        )
        require(
            isinstance(expected_sha, str) and re.fullmatch(r"[0-9a-f]{64}", expected_sha),
            f"Invalid checksum for {name} in {result_path}",
        )
        artifact = folder / name
        require(artifact.is_file(), f"Missing recorded artifact {artifact}")
        require(digest(artifact) == expected_sha, f"Changed prediction: {artifact}")
    # Reject unrecorded raw/response artifacts sitting alongside result.json.
    for name in ("raw.md", "response.json"):
        artifact = folder / name
        if artifact.exists():
            require(name in files, f"Unrecorded artifact {artifact} disagrees with {result_path}")
    # Validate optional identity/schema fields when present (backward compatible with legacy records).
    if "schema_version" in record:
        require(record["schema_version"] == 1, f"Unsupported result schema_version in {result_path}")
    if plan and "plan_sha256" in record and plan.get("_plan_sha256"):
        require(record["plan_sha256"] == plan["_plan_sha256"], f"Plan digest mismatch in {result_path}")
    if plan and "source_sha256" in record:
        sources = plan.get("identity", {}).get("sources", {})
        doc_key = label.split("-", 1)[0]
        if doc_key in sources:
            require(record["source_sha256"] == sources[doc_key], f"Source digest mismatch in {result_path}")
    status = record.get("status")
    if status == "awaiting source grading":
        require("raw.md" in files and (folder / "raw.md").is_file(),
                f"Result marked awaiting source grading without raw.md: {result_path}")
        raw_bytes = (folder / "raw.md").read_bytes()
        try:
            raw_text = raw_bytes.decode("utf8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Invalid UTF-8 in {folder / 'raw.md'}: {exc}") from exc
        if "raw_sha256" in record:
            require(record["raw_sha256"] == hashlib.sha256(raw_bytes).hexdigest(),
                    f"raw_sha256 mismatch in {result_path}")
        if "rows" in record:
            require(record["rows"] == ocr.rows_from_markdown(raw_text),
                    f"Derived rows disagree with raw.md in {result_path}")
        if "rows_sha256" in record:
            canonical_rows = json.dumps(
                ocr.rows_from_markdown(raw_text), sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf8")
            require(hashlib.sha256(canonical_rows).hexdigest() == record["rows_sha256"],
                    f"rows_sha256 disagrees with raw.md in {result_path}")
    return record


def pending(root, plan):
    """Each reservation consumes one slot, even if the process dies during HTTP."""
    batches = []
    for i, batch in enumerate(plan["batches"]):
        for arm in batch["order"]:
            todo = []
            for item in batch["items"]:
                label = item["page"]
                folder = root / (label + "-" + arm)
                if not folder.exists():
                    todo.append(label)
                elif (folder / "result.json").exists():
                    _validate_result_record(folder, label, arm, plan)
                else:
                    print("Interrupted reservation retained as a loss:", folder.name)
            if todo:
                batches.append((i, arm, todo))
    return batches


class TimedSession(requests.Session):
    """Measure the HTTP exchange separately from preparation and evidence writes."""

    http_ns = None

    def send(self, *args, **kwargs):
        start = time.perf_counter_ns()
        try:
            return super().send(*args, **kwargs)
        finally:
            self.http_ns = time.perf_counter_ns() - start


def request(root, label, arm, png, prompt, endpoint, session_id):
    folder = root / (label + "-" + arm)
    folder.mkdir()
    result = dict(label=label, arm=arm, session=session_id, status="failed", files={})
    save(folder / "reservation.json", result)
    session = TimedSession()
    t = time.perf_counter_ns()
    try:
        with session, Image.open(png) as image:
            session.trust_env = False
            _, usage, _ = ocr.transcribe(
                session, endpoint, image, prompt, folder, sampling={"max_tokens": 16384}
            )
            result["usage"] = usage
            problem = ocr.completion_problem((folder / "raw.md").read_text("utf8"), region=True)
            if problem:
                raise ValueError(problem)
            result["status"] = "awaiting source grading"
    except (requests.RequestException, ValueError, OSError) as exc:
        result["error"] = str(exc)
    finally:
        result["elapsed_ns"] = time.perf_counter_ns() - t
        result["http_ns"] = session.http_ns
        for name in ("raw.md", "response.json"):
            if (folder / name).is_file():
                result["files"][name] = digest(folder / name)
        result["schema_version"] = 1
        if (folder / "raw.md").is_file() and result["status"] == "awaiting source grading":
            try:
                raw_text = (folder / "raw.md").read_bytes().decode("utf8")
            except UnicodeDecodeError as exc:
                result["status"] = "failed"
                result["error"] = f"Invalid UTF-8 in raw.md: {exc}"
            else:
                result["raw_sha256"] = result["files"]["raw.md"]
                canonical_rows = json.dumps(
                    ocr.rows_from_markdown(raw_text), sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf8")
                result["rows_sha256"] = hashlib.sha256(canonical_rows).hexdigest()
        save(folder / "result.json", result)
    return result["status"]


def monitor(stop, path):
    with path.open("x", encoding="utf8") as stream:
        while not stop.is_set():
            try:
                sample = subprocess.check_output(
                    [
                        "nvidia-smi",
                        "--query-gpu=index,memory.used,temperature.gpu",
                        "--format=csv,noheader,nounits",
                    ],
                    text=True,
                    timeout=3,
                ).strip()
            except (OSError, subprocess.SubprocessError) as exc:
                sample = f"unavailable: {exc}"
            print(json.dumps([time.time_ns(), sample]), file=stream, flush=True)
            stop.wait(0.5)


def live(manifest_path, sources, root, pin):
    require(digest(root / "plan.json") == pin, "Expected the exact plan SHA-256")
    plan = read(root / "plan.json")
    plan["_plan_sha256"] = pin
    require(plan["identity"] == identities(manifest_path, sources), "Plan inputs changed")
    m = read(manifest_path)
    texts = prompts(m)
    require(plan["batches"] == m["batches"] and plan["settings"] == m["spec"], "Plan changed")
    archive = Path(m["input_folder"])
    refs = validate(m, read(archive.parent / "reference-frozen.json")["references"])
    require(set(refs) == set(plan["images"]), "Image roster changed")
    inputs = {}
    for label, info in plan["images"].items():
        full, large = archive / label / "full/input.png", root / (label + ".png")
        require(digest(full) == info["full"] and digest(large) == info["larger"], "Input PNG changed")
        inputs[label] = {"A": full, "B": full, "C": large}
    lock = root / "live.lock"
    require(acquire_run_lock(lock), "Comparison already running")
    try:
        work = pending(root, plan)
        if not work:
            print("No unreserved requests left.")
            return
        session = root / ("session-" + uuid.uuid4().hex)
        session.mkdir()
        stop = threading.Event()
        watcher = threading.Thread(target=monitor, args=(stop, session / "telemetry.jsonl"))
        watcher.start()
        try:
            models = [config.OCRIA_MODEL_DIR / name for name in ocr.FILES]
            with requests.Session() as health, ThreadPoolExecutor(max_workers=2) as pool:
                health.trust_env = False
                ocr.wait_for_idle()
                with ocr.server(
                    models, session, health, config.OCRIA_SERVER, image_limit=8192, slots=2, mtp=4
                ) as url:
                    for i, arm, labels in work:
                        start = time.perf_counter_ns()
                        jobs = [
                            pool.submit(request, root, k, arm, inputs[k][arm], texts[arm], url, session.name)
                            for k in labels
                        ]
                        states = [job.result() for job in jobs]
                        elapsed = time.perf_counter_ns() - start
                        save(
                            session / f"{i}-{arm}.json",
                            dict(labels=labels, status=states, batch_ns=elapsed, partial=len(labels) != 2),
                        )
                        print(i, arm, states, flush=True)
        finally:
            stop.set()
            watcher.join()
        require(plan["identity"] == identities(manifest_path, sources), "Inputs changed. Reject run.")
        for label, paths in inputs.items():
            info = plan["images"][label]
            require(
                digest(paths["A"]) == info["full"] and digest(paths["C"]) == info["larger"],
                "Input changed during run. Reject run.",
            )
        require(not pending(root, plan), "Missing requests")
        save(session / "verified.json", dict(plan_sha256=pin, identity=plan["identity"]))
    finally:
        release_run_lock(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True, help="JSON mapping source IDs to local PDFs")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--live", metavar="PLAN_SHA256", help="Explicitly run or resume a previously frozen plan"
    )
    args = parser.parse_args()
    sources = read(args.sources)
    if args.live is None:
        freeze(args.manifest, sources, args.output)
    else:
        live(args.manifest, sources, args.output, args.live)


if __name__ == "__main__":
    main()
