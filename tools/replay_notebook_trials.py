"""Replay frozen first-pass and regional evidence to isolate warm rendering costs."""
import argparse
import gzip
from pathlib import Path
import shutil
from types import SimpleNamespace

if __package__:
    from .benchmark_notebook import trial, write, digest
    from .compare_notebook_trials import read
else:
    from benchmark_notebook import trial, write, digest
    from compare_notebook_trials import read


def compare_assets(left, right):
    def files(directory):
        return {p.relative_to(directory) for p in directory.rglob("*") if p.is_file()}
    result = {}
    for path in sorted(files(left) | files(right)):
        a, b = left/path, right/path
        kind = "identical"
        if not a.exists() or not b.exists():
            kind = "missing"
        elif digest(a) != digest(b):
            if path.suffix == ".gz":
                with gzip.open(a) as x, gzip.open(b) as y:
                    while True:
                        block = x.read(1<<20)
                        if block != y.read(1<<20):
                            kind = "different"
                            break
                        if not block:
                            break
            else:
                kind = "different"
        result[str(path)] = kind
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "baseline", "candidate", "build", "output"):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    args.source = args.source.resolve()
    args.build = args.build.resolve()
    args.output = args.output.resolve()
    baseline, candidate = [read(path/"status.json") for path in (args.baseline,args.candidate)]
    if (baseline["state"]!="complete" or candidate["state"]!="complete" or
            any(baseline[k]!=candidate[k] for k in ("source_sha256","pages","slots","mtp"))
            or digest(args.source)!=baseline["source_sha256"]):
        raise ValueError("Require matching completed notebook trials and the unchanged original")
    args.output.mkdir()
    status = dict(state="running", trials=[])
    write(args.output/"status.json",status)
    try:
        for t in baseline["trials"]:
            if t["mode"]!="warm":
                continue
            i = str(t["pair"])
            folder = args.output/i
            folder.mkdir()
            original = args.baseline/i
            cache = folder/".localvault_cache"
            shutil.copytree(original/".localvault_cache",cache,
                            ignore=shutil.ignore_patterns("review-layers","*server*","*.log"))
            layers = args.candidate/i/".localvault_cache/review-layers"
            if layers.exists():
                shutil.copytree(layers,cache/"review-layers")
            settings = SimpleNamespace(pages=baseline["pages"],slots=baseline["slots"],mtp=baseline["mtp"],
                                       build=args.build, source=args.source)
            result = trial(settings,folder,"warm",baseline["source_sha256"])
            before = read(original/"warm.evidence.json")
            after = read(folder/"warm.evidence.json")
            assets = compare_assets(original/"warm/evidence",folder/"warm/evidence")
            status["trials"].append(dict(pair=i,baseline=t["seconds"],candidate=result["seconds"],
                differences=[k for k in before if before[k]!=after.get(k)],
                files=len(assets), changed_assets=[k for k,v in assets.items() if v!="identical"]))
            write(args.output/"status.json",status)
        status["state"]="complete"
    except BaseException as exc:
        status["state"]=f"failed: {exc}"
        raise
    finally:
        write(args.output/"status.json",status)


if __name__ == "__main__":
    main()
