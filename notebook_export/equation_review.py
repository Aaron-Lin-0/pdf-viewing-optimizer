"""Build a private, source-linked set of math previews and structural comparisons."""
from contextlib import closing, ExitStack
from concurrent.futures import ThreadPoolExecutor
import os
from difflib import SequenceMatcher
import re
import subprocess
import tempfile
from pathlib import Path

import pypdfium2 as pdfium
from PIL import ImageChops

from . import config
from .accuracy import equations
from .notation_evidence import frame_key, differences
from .localvault_notebook_score import normalize
from .localvault_notebook_vision import latex
from .source_evidence import crop_page, structure, signature

PREAMBLE = r"""\documentclass{article}
\usepackage[paperwidth=9in,paperheight=3in,margin=0.18in]{geometry}
\usepackage{amsmath,amssymb,adjustbox,bm}
\pagestyle{empty}
\begin{document}
"""


def safe_formula(expr):
    if len(expr) > 900 or re.search(r"[^\x20-\x7e\s]|\\(?:begin|end|tag|label|include|input|write|read|def)\b", expr):
        return None
    return latex("math", expr)


def _compile_batch(directory, items):
    """Compile validated expressions in bounded batches. Never splice raw OCR into commands."""
    formulae = [safe_formula(item["expression"]) for item in items]
    if not all(formulae):
        raise ValueError("Unsupported preview formula")
    blocks = [r"\noindent\adjustbox{max width=\linewidth,max totalheight=.9\textheight}{"+s+"}" for s in formulae]
    (directory/"equations.tex").write_text(PREAMBLE+"\n\\newpage\n".join(blocks)+r"\end{document}", encoding="utf8")
    proc = subprocess.run(["xelatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                           "equations.tex"], cwd=directory, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return proc.returncode == 0


def render_batch(directory, items):
    """Read compiled pages only on the calling PDFium thread."""
    with pdfium.PdfDocument(directory/"equations.pdf") as document:
        if len(document) != len(items):
            return False
        for i, row in enumerate(items):
            with closing(document[i]) as page, closing(page.render(scale=2)) as bitmap:
                image = bitmap.to_pil().convert("RGB")
            bbox = ImageChops.invert(image.convert("L")).getbbox()
            if not bbox:
                continue
            with image.crop(bbox) as im:
                filename = f"eq-{row['page']}-{row['equation']}.png"
                im.save(directory.parent/filename)
                row["preview"] = "evidence/"+filename
                row["rendered_structure"] = structure(im)
    return True


def align_readings(rows, readings):
    """Use unique, mutually closest expressions as leads, never as corrections."""
    if not rows:
        return
    originals = [normalize(row["expression"]) for row in rows]
    known = set(originals)
    frames = [frame_key(row["expression"]) for row in rows]
    for reading in readings:
        alternatives = equations(reading["markdown"])
        tokens = [normalize(e) for e in alternatives]
        alt_frames = [frame_key(e) for e in alternatives]
        for idx, other in enumerate(tokens):
            if other in known or len(other) < 4 or len(other) > 160:
                continue
            # Compare only similar lengths, never quadratic on an entire document.
            scores = [(SequenceMatcher(None, orig, other, autojunk=False).ratio(), i)
                      for i, orig in enumerate(originals)
                      if 4 <= len(orig) <= 160 and .65 <= len(orig)/len(other) <= 1.5]
            scores.sort(reverse=True)
            weak = not scores or scores[0][0] < .75 or (len(scores)>1 and scores[0][0]-scores[1][0] < .08)
            if weak:
                key = alt_frames[idx]
                if (len(key)<8 or "=" not in key or frames.count(key)!=1 or alt_frames.count(key)!=1):
                    continue
                i=frames.index(key)
                if len(originals[i])>160 or "frame marks" not in differences(rows[i]["expression"], alternatives[idx]):
                    continue
                ratio=SequenceMatcher(None, originals[i],other,autojunk=False).ratio()
            else:
                ratio, i = scores[0]
            if any(j != idx and len(t) <= 160 and SequenceMatcher(
                    None, originals[i], t, autojunk=False).ratio() >= ratio for j, t in enumerate(tokens)):
                continue
            a = signature(rows[i]["expression"])
            b = signature(alternatives[idx])
            changed = [key for key in a if a[key] != b[key]]
            changed.extend(differences(rows[i]["expression"], alternatives[idx]))
            delta = []
            for tag, l, r, u, v in SequenceMatcher(None,originals[i],other,autojunk=False).get_opcodes():
                if tag != "equal":
                    a_tokens,b_tokens = originals[i][l:r],other[u:v]
                    if (len(a_tokens)==len(b_tokens) and "symbol case" not in changed
                            and any(x!=y and x.casefold()==y.casefold() for x,y in zip(a_tokens,b_tokens))):
                        changed.append("symbol case")
                    delta.append({"draft":list(a_tokens), "other":list(b_tokens)})
            rows[i].setdefault("alternatives", []).append(dict(
                bbox=reading["bbox"], expression=alternatives[idx], structural_changes=changed, token_changes=delta, review_only=weak))
            hint = "Check alternate reading: "+(", ".join(changed) if changed else "different symbols or signs")+"."
            if hint not in rows[i]["issues"]:
                rows[i]["issues"].append(hint)


def previews(folder, pages, doc):
    evidence = folder/"evidence"
    evidence.mkdir(exist_ok=True)
    pending = []
    for n, page in pages.items():
        inspection = page.get("inspection", {})
        rows = inspection.get("math_review", [])
        align_readings(rows, page.get("region_readings", []) + page.get("detail_readings", []))
        for row in rows:
            if row.get("alternatives"):
                row["status"] = "review"
                inspection["issues"].append(f"Equation {row['equation']}: compare alternate crop reading.")
            row["page"] = n
            row["notation"] = signature(row["expression"])
            if safe_formula(row["expression"]):
                pending.append(row)
        for reading in page.get("detail_readings", []):
            for expr in equations(reading.get("markdown", "")):
                candidates = [r for r in rows if normalize(r["expression"]) == normalize(expr)]
                if len(candidates) == 1 and len(equations(reading["markdown"])) == 1:
                    candidates[0].setdefault("source_boxes", []).append(reading["bbox"])
    # Independent XeLaTeX jobs use private directories. Keep at most one
    # wave on disk and collect results in document order, including failures.
    workers = min(3, max(1, (os.cpu_count() or 1)//2))
    for offset in range(0, len(pending), 32*workers):
        with ExitStack() as stack:
            jobs = []
            pool = ThreadPoolExecutor(max_workers=workers)
            try:
                for start in range(offset, min(len(pending), offset+32*workers), 32):
                    config.check_cancelled()
                    directory = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=evidence)))
                    batch = pending[start:start+32]
                    jobs.append((directory, batch, pool.submit(_compile_batch, directory, batch)))
                for directory, batch, compiled in jobs:
                    config.check_cancelled()
                    try:
                        if not compiled.result() or not render_batch(directory, batch):
                            for row in batch:
                                row["preview_error"] = "Batch did not compile. Compare against the source."
                    except (OSError, subprocess.TimeoutExpired, pdfium.PdfiumError) as exc:
                        for row in batch:
                            row["preview_error"] = str(exc)
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
    for row in pending:
        if doc is None or not row.get("preview") or len(row.get("source_boxes", [])) != 1:
            continue
        with closing(doc[row["page"]-1]) as page, crop_page(page, row["source_boxes"][0]) as crop:
            observed = structure(crop)
        row["source_structure"] = observed
        hints = []
        rendered = row["rendered_structure"]
        if len(observed["bars"]) != len(rendered["bars"]):
            hints.append("fraction bars")
        for part in ("raised_components", "lowered_components"):
            if bool(observed.get(part)) != bool(rendered.get(part)):
                hints.append(part.replace("_", " "))
        if hints:
            msg = "Possible visual difference in "+", ".join(hints)+". Check crop boundaries."
            row["status"] = "review"
            row["issues"].append(msg)
            pages[row["page"]]["inspection"]["issues"].append(f"Equation {row['equation']}: {msg}")
