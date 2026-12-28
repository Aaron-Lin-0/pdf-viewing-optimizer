"""Score complete, independently reviewed Markdown pages. Never load a model or change a bundle."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from notebook_export.localvault_notebook_score import normalize
from notebook_export.localvault_ocria_benchmark import MATH, math_value


def distance(a, b):
    """Exact edit distance by bit-parallel dynamic programming."""
    if len(a) > len(b):
        a, b = b, a
    if not a:
        return len(b)
    masks = {}
    for i, char in enumerate(a):
        masks[char] = masks.get(char, 0) | (1 << i)
    pos, neg, score = ~0, 0, len(a)
    high = 1 << (score-1)
    for char in b:
        eq = masks.get(char, 0)
        diagonal = (((eq & pos)+pos) ^ pos) | eq | neg
        up = neg | ~(diagonal | pos)
        down = diagonal & pos
        score += bool(up & high)-bool(down & high)
        up = (up << 1) | 1
        pos = (down << 1) | ~(diagonal | up)
        neg = up & diagonal
    return score


def parts(raw):
    text = unicodedata.normalize("NFC", raw.replace("\r\n","\n"))
    formulas = [normalize(math_value(m)) for m in MATH.finditer(text)]
    text = MATH.sub(" ", text)
    text = re.sub(r"<!--.*?-->|!\[[^\]]*\](?:\([^)]*\))?|<[^>]*>", " ", text, flags=re.S)
    text = re.sub(r"(?m)^(\x60{3}(?:markdown)?|#{1,6}\s+)", "", text)
    return " ".join(text.split()), formulas


def symbols(rows):
    return [s for row in rows for s in (*row, "<end>")]


def evaluate(report, reference):
    if (not re.fullmatch("[a-f0-9]{64}", str(report.get("source_sha256")))
            or report["source_sha256"] != reference.get("source_sha256")):
        raise ValueError("Reference PDF digest mismatch")
    if not reference.get("pages") or reference.get("independently_reviewed") is not True:
        raise ValueError("Require independent, complete reference pages.")
    results, totals = {}, Counter()
    for n, ref in reference["pages"].items():
        if n not in report["pages"]:
            raise ValueError(f"Missing source page {n}")
        if ref.get("exclude"):
            results[n] = {"excluded":ref["exclude"]}
            continue
        if ref.get("kind") not in ("printed","handwritten","mixed") or not isinstance(ref.get("markdown"), str):
            raise ValueError("Provide kind and full Markdown per scored page.")
        page = report["pages"][n]
        original, math = parts(ref["markdown"])
        actual, read = parts(page["raw_markdown"])
        expected_symbols = symbols(math)
        counts = Counter({
            "pages":1, "withheld":int(page.get("inspection",{}).get("presentation")=="original"),
            ref["kind"]+"_characters":len(original), ref["kind"]+"_edits":distance(original,actual),
            "math_tokens":len(expected_symbols),"math_edits":distance(expected_symbols,symbols(read)),
            "equations":len(math), "exact_occurrences":(Counter(math)&Counter(read)).total(),
            "extra_or_changed":(Counter(read)-Counter(math)).total(),
            "missing_or_changed":(Counter(math)-Counter(read)).total(),
            "equation_order_edits":distance(math,read),
        })
        if "consequential_error" in ref:
            if type(ref["consequential_error"]) is not bool:
                raise ValueError("Use true or false for consequential_error")
            flagged = bool(report.get("review_flags_by_source_page",{}).get(n))
            counts["flagged" if flagged else "unflagged"] += 1
            counts[("true_" if flagged == ref["consequential_error"] else "false_")+
                   ("positive" if flagged else "negative")] += 1
        if "figure_ids" in ref:
            expected = Counter(ref["figure_ids"])
            seen = Counter(f["figure_id"] for f in report.get("figures",{}).get(n,[]))
            counts["missing_ids"] = (expected-seen).total()
            counts["extra_ids"] = (seen-expected).total()
        totals.update(counts)
        results[n] = dict(counts)
    def ratio(numerator, denominator):
        return numerator/denominator if denominator else None
    metrics = {k+"_error_rate":ratio(totals[k+"_edits"], totals[k+"_characters"])
               for k in ("printed","handwritten","mixed")}
    metrics.update(math_token_error_rate=ratio(totals["math_edits"],totals["math_tokens"]),
                   exact_equation_recall=ratio(totals["exact_occurrences"],totals["equations"]),
                   page_flag_recall=ratio(totals["true_positive"],totals["true_positive"]+totals["false_negative"]),
                   page_flag_precision=ratio(totals["true_positive"],totals["flagged"]))
    return {"scope":"raw draft including withheld pages; figure identity does not prove crop correctness",
            "source_sha256":report["source_sha256"], "pages":results, "totals":dict(totals), "metrics":metrics,
            "unscored":sorted(set(report["pages"])-results.keys(),key=int)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report",type=Path)
    parser.add_argument("reference",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    raw, ref = args.report.read_bytes(), args.reference.read_bytes()
    results = evaluate(json.loads(raw),json.loads(ref))
    results.update(report_sha256=hashlib.sha256(raw).hexdigest(), reference_sha256=hashlib.sha256(ref).hexdigest())
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(results,stream,indent=2)


if __name__ == "__main__":
    main()
