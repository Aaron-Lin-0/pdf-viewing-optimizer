"""Read complete private benchmark folders. Never compare incomplete or mismatched trials."""
from pathlib import Path
import argparse
import json
from statistics import median


def read(path):
    return json.loads(path.read_text("utf8"))


def summarize(folder):
    status = read(folder/"status.json")
    if status["state"] != "complete":
        raise ValueError(f"Run incomplete: {folder}")
    rows = {}
    for trial in status["trials"]:
        i, mode = trial["pair"], trial["mode"]
        base = folder/str(i)
        summary = read(base/f"{mode}.summary.json")
        evidence = read(base/f"{mode}.evidence.json")
        if (summary["seconds"] != trial["seconds"] or mode != summary["mode"] or
                sorted(map(int,evidence["pages"])) != status["pages"]):
            raise ValueError(f"Inconsistent phase evidence for {i} {mode}")
        if mode == "warm" and read(base/"cold.evidence.json") != evidence:
            raise ValueError("Warm evidence mismatch")
        samples = [json.loads(line) for line in (base/f"{mode}.samples").read_text().splitlines()]
        stages = summary["stages"]
        events = [json.loads(line) for line in (base/f"{mode}.events").read_text().splitlines()]
        counts = {}
        for group, category, seconds, tokens in summary["server"]:
            entry = counts.setdefault(group, {}).setdefault(category,dict(seconds=0,tokens=0))
            entry["seconds"] += seconds
            entry["tokens"] += tokens
        rows[i,mode] = dict(wall=summary["seconds"], pages_per_minute=summary["pages_per_minute"],
            seconds_by_stage=stages, model_calls=counts, min_free_gib=summary["min_free"]/2**30,
            startup=next((e["start"] for e in events if e["stage"]=="check_source_pdf"),None),
            cpu_seconds=summary["max_samples"]["cpu_seconds"],
            peak_rss_gib=summary["max_samples"]["rss"]/2**30,
            peak_private_gib=summary["max_samples"]["private"]/2**30,
            faults=summary["max_samples"]["faults"], peak_vram_mib=summary["max_samples"].get("vram_mib"),
            peak_celsius=summary["max_samples"].get("gpu_celsius"),
            read_mib=summary["max_samples"]["read_bytes"]/2**20,
            written_mib=summary["max_samples"]["write_bytes"]/2**20,
            gpu_samples_with_load=sum(v.get("gpu_percent",0)>10 for v in samples),
            source_pages=len(evidence["pages"]), output_pages=len(evidence["rendering"]),
            withheld=len(evidence["originals"]), compiler_warnings=len(evidence["warnings"]),
            flags=sum(map(len,evidence["flags"].values())), figures=sum(len(v["figures"]) for v in evidence["pages"].values()),
            math_rows=sum(len(v["math"]) for v in evidence["pages"].values()))
    if not rows or any((i,m) not in rows for i,_ in rows for m in ("cold","warm")):
        raise ValueError("Incomplete pair")
    return status,rows


def compare(base, candidate):
    left,a = summarize(base)
    right,b = summarize(candidate)
    if a.keys()!=b.keys() or any(left[k]!=right[k] for k in ("source_sha256","slots","mtp","pages")):
        raise ValueError("Mismatched input, profile or trial count")
    result = {"pages":left["pages"], "source_sha256":left["source_sha256"], "phases":{}}
    for mode in ("cold","warm"):
        pairs = []
        for i,m in a:
            if m!=mode:
                continue
            x,y = [read(f/str(i)/f"{mode}.evidence.json") for f in (base,candidate)]
            differences = {n:[k for k in row if row[k]!=y["pages"][n].get(k)] for n,row in x["pages"].items()}
            changed = [k for k in x if x[k]!=y.get(k)]
            pairs.append(dict(pair=i,baseline=a[i,m],candidate=b[i,m],same_evidence=not changed,
                              changed=changed, page_differences=differences))
        old,new = [median(p[k]["wall"] for p in pairs) for k in ("baseline","candidate")]
        result["phases"][mode] = dict(pairs=pairs, baseline_median=old,candidate_median=new,
            observed_wall_ratio=old/new, same_evidence=all(row["same_evidence"] for row in pairs))
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline",type=Path)
    p.add_argument("candidate",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    comparison=compare(args.baseline,args.candidate)
    with args.output.open("x",encoding="utf8") as f:
        json.dump(comparison,f,indent=2)
