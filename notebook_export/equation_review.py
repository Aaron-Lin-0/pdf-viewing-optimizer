"""Build a private, source-linked set of math previews and structural comparisons."""
from contextlib import closing
import re
import subprocess
import tempfile
from pathlib import Path

import pypdfium2 as pdfium
from PIL import ImageChops

from . import config
from .accuracy import equations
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


def render_batch(directory, items):
    """Compile validated expressions in bounded batches. Never splice raw OCR into commands."""
    formulae = [safe_formula(item["expression"]) for item in items]
    if not all(formulae):
        raise ValueError("Unsupported preview formula")
    blocks = [r"\noindent\adjustbox{max width=\linewidth,max totalheight=.9\textheight}{"+s+"}" for s in formulae]
    (directory/"equations.tex").write_text(PREAMBLE+"\n\\newpage\n".join(blocks)+r"\end{document}", encoding="utf8")
    proc = subprocess.run(["xelatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                           "equations.tex"], cwd=directory, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode:
        return False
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


def previews(folder, pages, doc):
    evidence = folder/"evidence"
    evidence.mkdir(exist_ok=True)
    pending = []
    for n, page in pages.items():
        inspection = page.get("inspection", {})
        rows = inspection.get("math_review", [])
        for row in rows:
            row["page"] = n
            row["notation"] = signature(row["expression"])
            if safe_formula(row["expression"]):
                pending.append(row)
        for reading in page.get("detail_readings", []):
            for expr in equations(reading.get("markdown", "")):
                candidates = [r for r in rows if normalize(r["expression"]) == normalize(expr)]
                if len(candidates) == 1 and len(equations(reading["markdown"])) == 1:
                    candidates[0].setdefault("source_boxes", []).append(reading["bbox"])
    with tempfile.TemporaryDirectory(dir=evidence) as temp:
        for start in range(0, len(pending), 32):
            config.check_cancelled()
            batch = pending[start:start+32]
            try:
                if not render_batch(Path(temp), batch):
                    for row in batch:
                        row["preview_error"] = "Batch did not compile. Compare against the source."
            except (OSError, subprocess.TimeoutExpired, pdfium.PdfiumError) as exc:
                for row in batch:
                    row["preview_error"] = str(exc)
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
            row["issues"].append(msg)
            pages[row["page"]]["inspection"]["issues"].append(f"Equation {row['equation']}: {msg}")
