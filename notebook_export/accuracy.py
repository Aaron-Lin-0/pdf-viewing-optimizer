"""Per-document checks and review decisions. No training data or remote services."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from .localvault_notebook_score import normalize

MODES = ("fast", "thorough", "fidelity-first")


def fingerprint(text):
    return sha256(text.encode("utf-8")).hexdigest()


def load_decisions(path, digest, pages):
    if not path:
        return {}

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Repeated review key: {key}")
            result[key] = value
        return result

    data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
    if (not isinstance(data, dict) or data.get("schema") != 1 or not digest
            or data.get("source_sha256") != digest or not isinstance(data.get("pages"), dict)):
        raise ValueError("Review decisions require the matching source PDF and schema 1.")
    results = {}
    for key, decision in data["pages"].items():
        if not re.fullmatch("[1-9][0-9]{0,7}", key) or int(key) not in pages:
            raise ValueError(f"Review page {key} is outside this selection.")
        raw = pages[int(key)].get("raw_markdown")
        if (not isinstance(raw, str) or not isinstance(decision, dict)
                or decision.get("raw_sha256") != fingerprint(raw)):
            raise ValueError(f"Transcription changed on page {key}. Review again.")
        action = decision.get("action")
        if action not in ("original", "accept", "edit"):
            raise ValueError(f"Unknown review action on page {key}.")
        if action == "edit" and (not isinstance(decision.get("markdown"), str)
                                 or not decision["markdown"].strip()):
            raise ValueError(f"Missing corrected Markdown on page {key}.")
        if set(decision) != ({"action", "raw_sha256", "markdown"} if action == "edit"
                             else {"action", "raw_sha256"}):
            raise ValueError(f"Unexpected review fields on page {key}.")
        results[int(key)] = decision
    return results


def equations(text):
    from .localvault_ocria_benchmark import MATH
    return [m[1] or m[2] for m in MATH.finditer(text) if m[1] or "=" in m[2]]


def repeated_span(text):
    """Report repeated runs without deleting legitimate repeated derivations."""
    blocks = [" ".join(b.split()) for b in re.split(r"\n\s*\n", text) if b.strip()]
    first = {}
    for i in range(len(blocks) - 2):
        triple = tuple(blocks[i:i+3])
        if len(set(triple)) < 2 or sum(map(len, triple)) < 45:
            continue
        prev = first.setdefault(triple, i)
        if i - prev >= 3:
            return [prev + 1, i + 1]
    return None


def numeric_table(text):
    text = re.sub(r"</?(?:strong|b|span|em|i|u)\b[^>]*>", "", text, flags=re.I)
    text = re.sub(r"(?<=[>|])\s*[$*]+", "", text)
    if re.search(r"\\begin\{(?:longtable|tabular)\}[^\\]*\d", text):
        return True
    for table in re.findall(r"<table\b[^>]*>.*?</table>", text, re.I | re.S):
        if re.search(r"<td\b[^>]*>\s*[-+−]?(?:\d|\.\d)", table, re.I):
            return True
    return len(re.findall(r"(?m)^[^\n]*\|[ \t]*[-+−]?\d[^\n]*\|", text)) >= 2


def math_checks(text):
    issues = []
    for index, expr in enumerate(equations(text), 1):
        stripped = re.sub(r"\\(?:quad|qquad|,|;|!)", "", expr).strip()
        if re.search(r"(?:[=+*/−-]|\\(?:times|cdot|frac))$", stripped):
            issues.append(f"Equation {index} ends in an operator. Check for a missing term.")
        if re.search(r"\\(?:d|t)?frac\s*\{\s*\}|\\(?:d|t)?frac\s*\{[^{}]*\}\s*\{\s*\}", expr):
            issues.append(f"Equation {index} has an empty fraction operand.")
        # Only check complete literal integer equalities. Never evaluate TeX.
        match = re.fullmatch(r"(-?\d{1,12})\s*(\+|-|\\times|\\cdot)\s*(-?\d{1,12})\s*=\s*(-?\d{1,24})", stripped)
        if match:
            a, op, b, result = match.groups()
            value = int(a)+int(b) if op == "+" else int(a)-int(b) if op == "-" else int(a)*int(b)
            if value != int(result):
                issues.append(f"Equation {index} has inconsistent arithmetic. Compare the original.")
    return issues


def compare_readings(raw, regions):
    """Compare complete normalized expressions. Overlap cannot count twice."""
    full = {normalize(e): e for e in equations(raw)}
    other = {normalize(e): e for region in regions for e in equations(region["markdown"])}
    return {"full_only": [v for k, v in full.items() if k not in other],
            "region_only": [v for k, v in other.items() if k not in full],
            "shared_distinct": len(full.keys() & other.keys())}


def verifier_notes(raw, entry):
    """A verifier judges a crop candidate, never the entire draft or the correctness of the math."""
    candidates = entry.get("detail_readings", []) + entry.get("region_readings", [])
    notes = []
    for verdict in entry.get("verifier", {}).get("readings", []):
        box = verdict.get("bbox")
        digest = verdict.get("candidate_sha256")
        matches = [item for item in candidates if item.get("bbox") == box
                   and (not digest or fingerprint(item["markdown"]) == digest)]
        if len(matches) != 1:
            notes.append(f"Independent verdict at {box} cannot be bound to a unique crop. Review manually.")
            continue
        if verdict["verdict"] != "match":
            notes.append(f"Independent crop reading at {box}: {verdict['verdict']}. {verdict['reason'][:240]}")
            continue
        # A match can still be wrong. Surface the contrary evidence even if the
        # second model confidently approved the crop, including on old bundles.
        differences = compare_readings(raw, matches)["region_only"]
        changed_words = compare_prose(raw, matches)["region_only"]
        if differences or changed_words:
            first = (differences or changed_words)[0]
            notes.append(f"Conflicting readings at {box}. The second model agreed with a crop "
                         f"that differs from the draft. Check the original near {first[:140]}.")
    return notes


def compare_reference(draft, reviewed):
    """Count matching equation occurrences, preserving signs, scripts and multiplicity."""
    original = Counter(map(normalize, equations(draft)))
    reference = Counter(map(normalize, equations(reviewed)))
    matches = (original & reference).total()
    return {"draft": original.total(), "reviewed": reference.total(), "matched": matches,
            "draft_only": original.total()-matches, "reviewed_only": reference.total()-matches}


def coverage(candidates, assets):
    """Compare graphic candidates with actual inline crops, never infer text coverage."""
    boxes = [f["bbox"] for f in assets if f.get("bbox") and not f.get("uncertain")
             and not f.get("link_only") and f["asset_type"] != "full_page_fallback"]
    regions = []
    for item in candidates:
        x, y, r, b = item["bbox"]
        area = (r-x)*(b-y)
        if area <= 0:
            continue
        overlap = max((max(0, min(r, u)-max(x, l))*max(0, min(b, v)-max(y, t))
                       for l, t, u, v in boxes), default=0)
        regions.append({"bbox": list(item["bbox"]), "kind": item.get("kind", "graphic candidate"),
                        "covered_by_crop": overlap >= .85*area})
    return regions


def image_candidates(source, number, snapshot):
    from PIL import Image
    from . import localvault_figures as figures
    with Image.open(snapshot) as image:
        image.thumbnail((1500, 1500))
        candidates = figures._detect_graphic_candidates_raster(image)
    if source is not None:
        # PyMuPDF reports the placement matrix of nested images in unrotated
        # coordinates. Project to the displayed CropBox before comparing crops.
        import pymupdf
        page = source[number-1]
        rect = page.rect
        for item in page.get_image_info():
            box = (pymupdf.Rect(item["bbox"]) * page.rotation_matrix) & rect
            if box.is_empty or not .004 <= box.get_area()/rect.get_area() < .85:
                continue
            bbox = [round(1000 * v / d, 2) for v, d in zip(box, (rect.width, rect.height)*2)]
            candidates.append({"bbox": bbox, "kind": "embedded image"})
    return candidates


def shallow_crop(box):
    x, y, r, b = box
    return b-y < .24*(r-x)


def inspect(raw, assets, candidates, readings, digital=False, *, advanced=False, units=None):
    from . import engineering_math
    issues = math_checks(raw)
    assumptions = engineering_math.declarations(raw, units) if advanced else {}
    rows = engineering_math.analyze(equations(raw), assumptions) if advanced else []
    for row in rows:
        issues.extend(f"Equation {row['equation']}: {issue}" for issue in row["issues"])
    repeated = repeated_span(raw)
    if repeated:
        issues.append(f"Repeated passage starting at blocks {repeated[0]} and {repeated[1]}.")
    table = not digital and numeric_table(raw)
    if table:
        issues.append("Numeric table from OCR. Check for inferred chart values against the original.")
    regions = coverage(candidates, assets)
    uncovered = sum(not r["covered_by_crop"] for r in regions)
    if uncovered:
        issues.append(f"{uncovered} possible graphic region(s) outside the inline crops.")
    for f in assets:
        box = f.get("bbox")
        if f.get("uncertain") or f["asset_type"] == "full_page_fallback":
            issues.append(f"Unresolved figure {f['figure_id']}.")
        elif box and f.get("kind") in ("image", "drawing"):
            if shallow_crop(box) or re.search(r"\b(?:two|both|pair of)\b", f["caption"], re.I):
                issues.append(f"Check the extent and caption of {f['figure_id']}.")
    comparison = compare_readings(raw, readings) if readings else None
    if comparison and (comparison["full_only"] or comparison["region_only"]):
        issues.append("Regional and full-page equations differ. Check signs, scripts and omitted lines.")
    return {"math_review": rows, "unit_assumptions": assumptions, "issues": issues, "graphic_regions": regions, "equation_comparison": comparison,
            "numeric_table": table, "repeated_blocks": repeated}


def expand_embedded_crops(figures, regions, snapshot):
    """Restore the whole embedded illustration for a partial automatic raster crop.

    Require an unambiguous, substantially larger context and retain the union,
    including any annotations outside the embedded image. Never touch manual
    boxes or vector clips. The raw crop remains in the evidence directory.
    """
    from dataclasses import replace
    from PIL import Image
    from .localvault_figures import norm_to_pixel_box

    expanded = []
    for index, figure in enumerate(figures, 1):
        if (not figure.bbox or figure.uncertain or figure.asset_type != "png_crop"
                or figure.source != "deterministic"):
            continue
        x, y, r, b = figure.bbox
        area = (r-x)*(b-y)
        matches = []
        for region in regions:
            if region.get("kind") != "embedded image":
                continue
            l, t, u, v = region["bbox"]
            overlap = max(0, min(r, u)-max(x, l))*max(0, min(b, v)-max(y, t))
            # A crop can include generous padding on one axis and still
            # cut off a substantial part of the source along the other.
            # A partial strip sometimes includes handwritten labels outside the
            # slide on both sides of the short axis. Require the entire short
            # axis of the slide plus a majority of the crop on the long axis.
            cx, cy = (x+r)/2, (y+b)/2
            strip = (l <= cx <= u and t <= cy <= v and overlap >= .5*area and (
                (y <= t and v <= b and u-l >= 2*(r-x)) or
                (x <= l and u <= r and v-t >= 2*(b-y))))
            if strip or (overlap >= .85*area and (u-l > 1.25*(r-x) or v-t > 1.25*(b-y))):
                matches.append((min(x, l), min(y, t), max(r, u), max(b, v)))
        if len(matches) != 1:
            continue
        box = matches[0]
        target = snapshot.parent / f"context-p{figure.page}-{index}.png"
        with Image.open(snapshot) as original, original.crop(norm_to_pixel_box(box, *original.size)) as crop:
            with target.open("xb") as stream:
                crop.save(stream, format="PNG")
        expanded.append({"figure_id": figure.figure_id, "initial_box": list(figure.bbox),
                         "initial_asset": figure.asset_rel, "context_box": list(box)})
        figures[index-1] = replace(figure, bbox=box, source="embedded context",
                                   asset_rel=f"assets/{target.name}")
    return expanded


def preserve_intervening_ink(figures, markers, cleaned, snapshot):
    """Keep visible marks between two same-row crops with adjacent source markers.

    Widen only the left automatic raster crop. Neither guess a caption nor
    treat the rescued image content as an equation transcription.
    """
    from dataclasses import replace
    from PIL import Image
    from .localvault_figures import norm_to_pixel_box
    from .source_evidence import ink_mask

    kept = []
    for i, (a, b) in enumerate(zip(figures, figures[1:])):
        if any(f.source != "deterministic" or f.asset_type != "png_crop" or f.uncertain
               or not f.bbox or shallow_crop(f.bbox) for f in (a, b)):
            continue
        if a.page != b.page or cleaned[markers[i].source_span[1]:markers[i+1].source_span[0]].strip():
            continue
        x, y, r, bottom = a.bbox
        l, t, u, v = b.bbox
        gap = l-r
        overlap = min(bottom, v)-max(y, t)
        if .7*gap < 1 or gap > min(r-x, u-l) or overlap < max(1, .7*max(bottom-y, v-t)):
            continue
        gutter = (r+.15*gap, max(y,t), l-.15*gap, min(bottom,v))
        with Image.open(snapshot) as image:
            with image.crop(norm_to_pixel_box(gutter, *image.size)) as strip:
                mask = ink_mask(strip)
                # Ignore isolated speckles and a single rule crossing the gap.
                if (mask > 0).mean() < .003 or (mask.any(axis=1)).mean() < .08:
                    continue
            box = (x, min(y,t), l, max(bottom,v))
            target = snapshot.parent/f"joined-p{a.page}-{i+1}.png"
            with image.crop(norm_to_pixel_box(box, *image.size)) as crop:
                with target.open("xb") as stream:
                    crop.save(stream, format="PNG")
        figures[i] = replace(a, source="intervening ink", bbox=box, asset_rel=f"assets/{target.name}")
        kept.append({"figure_id": a.figure_id, "initial_box": list(a.bbox), "initial_asset":a.asset_rel,
                     "context_box":list(box), "gap":[r, max(y,t), l, min(bottom,v)]})
    return kept


def compare_prose(raw, readings):
    """Find unanchored word runs, excluding equations, markup, diagrams and numeric tables."""
    from .localvault_ocria_benchmark import MATH

    def words(s):
        s = MATH.sub(" ", s)
        s = re.sub(r"<table\b.*?</table>|!\[[^\]]*\]|<!--.*?-->|<[^>]+>", " ", s, flags=re.I|re.S)
        return re.findall(r"[^\W\d_]+", s.casefold())

    def missing(tokens, other):
        spans = []
        cursor = 0
        for i in range(len(tokens)-5):
            if tuple(tokens[i:i+6]) not in other:
                if spans and cursor == i:
                    spans[-1] += " "+tokens[i+5]
                else:
                    spans.append(" ".join(tokens[i:i+6]))
                cursor = i+1
        return spans

    def runs(seq):
        return set(zip(*(seq[i:] for i in range(6))))
    draft = words(raw)
    bands = [words(r["markdown"]) for r in readings]
    return {"region_only": [phrase for b in bands for phrase in missing(b, runs(draft))],
            "draft_only": missing(draft, set().union(*(runs(b) for b in bands))) if bands else []}
