"""Private matched notebook trials. Each pair has a new cache and two fresh CLI processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def worker():
    # Module imports are measured as startup. Timings are inclusive and may overlap.
    start = time.perf_counter()
    sys.path.insert(0, str(Path.cwd()))
    import runpy
    import functools
    from notebook_export import (localvault_notebook as nb, localvault_ocria_benchmark as ocr,
                                 localvault_figures as figs, source_evidence, equation_review,
                                 localvault_ocria_render, focused_ocr)
    events = Path(sys.argv[2]).open("x", encoding="utf8", buffering=1)
    def event(name, t):
        events.write(json.dumps(dict(stage=name, start=t-start, seconds=time.perf_counter()-t))+"\n")

    def trace(module, name):
        actual = getattr(module, name)
        @functools.wraps(actual)
        def measured(*args, **kwargs):
            t = time.perf_counter()
            try:
                return actual(*args, **kwargs)
            finally:
                event(name, t)
        setattr(module, name, measured)

    for module, funcs in (
        (nb, "check_source_pdf compute_content_hash build_sources compile_book _save_deduplicated_source_page _stage_compile_and_publish atomic_write_json review_flags"),
        (ocr, "preflight_ocria extract_pages regional_readings provider_image transcribe"),
        (figs, "resolve_page_figures"), (source_evidence, "layers coverage_map crop_page"),
        (equation_review, "previews"), (localvault_ocria_render, "render_page"),
        (focused_ocr, "focused_pass"),
    ):
        for name in funcs.split():
            trace(module, name)
    event("imports", start)
    sys.argv = ["notebook_pdf.py", *sys.argv[3:]]
    try:
        runpy.run_path("notebook_pdf.py", run_name="__main__")
    finally:
        events.close()


def sample(processes, seen):
    import psutil
    data = dict(rss=0, private=0, free=psutil.virtual_memory().available,
                cpu_system=psutil.cpu_percent(), seconds=time.time())
    for proc in processes:
        try:
            with proc.oneshot():
                cpu, mem, io = proc.cpu_times(), proc.memory_info(), proc.io_counters()
                data["rss"] += mem.rss
                data["private"] += getattr(mem, "private", 0)
                seen[proc.pid] = (cpu.user+cpu.system, io.read_bytes, io.write_bytes, getattr(mem,"num_page_faults",0))
        except psutil.Error:
            pass
    for key, col in zip(("cpu_seconds", "read_bytes", "write_bytes", "faults"), zip(*seen.values())):
        data[key] = sum(col)
    try:
        raw = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu,temperature.gpu",
                                       "--format=csv,noheader,nounits"], timeout=3, text=True,
                                      creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        data.update(zip(("vram_mib","gpu_percent","gpu_celsius"), map(float,raw.splitlines()[0].split(","))))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return data


def verify(dest, source_hash, pages):
    import pypdfium2 as pdfium
    from contextlib import closing
    report = json.loads((dest/"review.json").read_text("utf8"))
    if (report["source_sha256"] != source_hash or report["accuracy_mode"] != "thorough"
            or sorted(map(int, report["pages"])) != pages or report["verified"] is not False):
        raise ValueError("Source, accuracy or page selection changed")
    result = dict(flags=report["review_flags_by_source_page"], originals=report["original_pages"],
                  warnings=report["warnings"], pages={}, rendering=[], tex=digest(dest/"notebook.tex"),
                  markdown=digest(dest/"notebook.md"))
    for n, p in report["pages"].items():
        raw = digest(dest/f"source-{n}.md")
        if p.get("incomplete") or raw != p["raw_sha256"] or p["inspection"]["regional_status"] == "incomplete":
            raise ValueError(f"Incomplete or inconsistent page {n}")
        a = p["inspection"]
        result["pages"][n] = dict(raw=raw, regions=[item["sha256"] for item in p.get("region_readings",[])],
            details=[item["sha256"] for item in p.get("detail_readings",[])], warnings=p["warnings"],
            figures=[(f["figure_id"], f["caption"], f["bbox"], digest(dest/f["asset_rel"]))
                     for f in report["figures"].get(n,[])],
            math=a["math_review"], coverage=a.get("coverage"), layers=a.get("layers"))
    with pdfium.PdfDocument(dest/"notebook.pdf") as document:
        if len(document) != report["output_pages"]:
            raise ValueError("Output page count mismatch")
        for page in document:
            with closing(page), closing(page.render(scale=1.5)) as bitmap:
                result["rendering"].append(hashlib.sha256(bitmap.to_pil().tobytes()).hexdigest())
    return result


def server_times(folder):
    rows = []
    for path in folder.rglob("server.log"):
        for line in path.read_text("utf8", errors="replace").splitlines():
            match = re.search(r"(prompt eval|eval) time\s*=\s*([\d.]+) ms / +(\d+) tokens", line)
            if match:
                rows.append([path.parent.name, match[1], float(match[2])/1000, int(match[3])])
    return rows


def trial(args, folder, mode, source_hash):
    import psutil
    dest = folder/mode
    prefix = folder/mode
    cancel = folder.parent/"cancel"
    cmd = [sys.executable, "-X", "utf8", "-u", str(Path(__file__).resolve()), "--worker", str(prefix)+".events",
           "--gui-worker",str(cancel),str(args.source),"--engine","ocria","--accuracy","thorough",
           "--pages",",".join(map(str,args.pages)),"--theme","times-academic","--figure-sizing","proportional",
           "--ocria-slots",args.slots,"--ocria-mtp",str(args.mtp),"--output",str(dest)]
    env = dict(os.environ, NOTEBOOK_OUTPUT=str(folder), TEMP=str(folder), TMP=str(folder), PYTHONDONTWRITEBYTECODE="1")
    seen, samples = {}, []
    started = time.perf_counter()
    with prefix.with_suffix(".log").open("xb") as log, prefix.with_suffix(".samples").open("x") as telemetry:
        child = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 cwd=args.build, env=env)
        proc = psutil.Process(child.pid)
        try:
            while child.poll() is None:
                try:
                    sample_row = sample([proc, *proc.children(recursive=True)], seen)
                    samples.append(sample_row)
                    telemetry.write(json.dumps(sample_row)+"\n")
                    telemetry.flush()
                    if sample_row["free"] < 4*(1<<30):
                        cancel.touch()
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    continue
                except psutil.NoSuchProcess:
                    child.wait()
        finally:
            if child.poll() is None:
                cancel.touch()
                child.wait()
    elapsed = time.perf_counter()-started
    if child.returncode:
        raise RuntimeError(f"{mode} exit {child.returncode}. See {prefix}.log")
    events = [json.loads(line) for line in prefix.with_suffix(".events").read_text().splitlines()]
    if mode == "warm" and any(row["stage"]=="transcribe" for row in events):
        raise RuntimeError("Warm run had a model cache miss")
    if mode == "cold" and not any(row["stage"]=="transcribe" for row in events):
        raise RuntimeError("Cold run did not invoke transcription")
    if digest(args.source) != source_hash:
        raise RuntimeError("Source changed")
    evidence = verify(dest, source_hash, args.pages)
    write(prefix.with_suffix(".evidence.json"), evidence)
    result = dict(mode=mode, seconds=elapsed, pages_per_minute=60*len(args.pages)/elapsed,
                  stages={name:sum(e["seconds"] for e in events if e["stage"]==name)
                          for name in sorted({e["stage"] for e in events})},
                  max_samples={key:max(row.get(key,0) for row in samples) for key in samples[0]},
                  min_free=min(row["free"] for row in samples), output_pages=len(evidence["rendering"]),
                  server=server_times(folder) if mode=="cold" else [])
    write(prefix.with_suffix(".summary.json"), result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--pages", required=True)
    parser.add_argument("--slots", choices=("1","2","auto"), default="auto")
    parser.add_argument("--mtp", type=int, choices=range(9), default=4)
    parser.add_argument("--pairs", type=int, choices=range(1,6), default=2)
    args = parser.parse_args()
    args.pages = sorted(set(int(n) for n in args.pages.split(",")))
    args.source, args.output, args.build = [p.resolve() for p in (args.source,args.output,args.build)]
    args.output.mkdir()
    status = dict(pid=os.getpid(), source_sha256=digest(args.source), pages=args.pages, slots=args.slots,
                  mtp=args.mtp, trials=[], state="starting")
    def update(state):
        status["state"] = state
        write(args.output/"status.json",status)
    try:
        for i in range(1,args.pairs+1):
            folder = args.output/str(i)
            folder.mkdir()
            for mode in ("cold","warm"):
                if (args.output/"cancel").exists():
                    raise RuntimeError("Cancelled")
                update(f"pair {i} {mode}")
                result = trial(args,folder,mode,status["source_sha256"])
                status["trials"].append(dict(pair=i, mode=mode, seconds=result["seconds"]))
            if digest(folder/"cold.evidence.json") != digest(folder/"warm.evidence.json"):
                raise RuntimeError("Cold/warm evidence differs. Inspect the reports before using timing.")
        update("complete")
    except BaseException as exc:
        update(f"stopped: {exc}")
        raise


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker()
    else:
        main()
