"""Per-document checks and review decisions. No training data or remote services."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from .localvault_notebook_score import normalize

MODES = ("fast-unverified", "fast", "thorough", "fidelity-first")
ADVANCED_MODES = ("thorough", "fidelity-first")
FAST_MODES = ("fast-unverified", "fast")
ITEM_ACTIONS = ("accept_suggestion", "edit", "ignore_warning", "keep_source_clip", "source_confirm")


def fingerprint(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _parse_decisions_file(path, digest, pages):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Repeated review key: {key}")
            result[key] = value
        return result

    data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
    if (not isinstance(data, dict) or data.get("schema") not in (1, 2) or not digest
            or data.get("source_sha256") != digest or not isinstance(data.get("pages"), dict)):
        raise ValueError("Review decisions require the matching source PDF and schema 1 or 2.")
    return data


def _validate_item_decision(item_id, item, pages):
    if not isinstance(item_id, str) or not item_id or len(item_id) > 200:
        raise ValueError(f"Invalid review item ID: {item_id!r}")
    if not isinstance(item, dict):
        raise ValueError(f"Invalid review item entry for {item_id}.")
    page = item.get("page")
    if type(page) is not int or page not in pages:
        raise ValueError(f"Review item {item_id} page {page!r} is outside this selection.")
    raw = pages[page].get("raw_markdown")
    if not isinstance(raw, str) or item.get("raw_sha256") != fingerprint(raw):
        raise ValueError(f"Transcription changed on page {page} for item {item_id}. Review again.")
    expr = item.get("original_expr")
    if expr is not None and not isinstance(expr,str):
        raise ValueError(f"Invalid equation on item {item_id}.")
    action = item.get("action")
    if action not in ITEM_ACTIONS:
        raise ValueError(f"Unknown review item action {action!r} for {item_id}.")
    if item.get("verified") is True:
        raise ValueError(f"Review item {item_id} cannot self-assert verified=true.")
    if item.get("item_kind") == "equation" and item.get("anchor_sha256"):
        rows = pages[page].get("inspection", {}).get("math_review", [])
        matched = [row for row in rows if row.get("expression")==expr and
                   fingerprint(f"equation|{page}|{row.get('equation',0)}|{expr}") == item["anchor_sha256"]]
        if len(matched)!=1:
            raise ValueError(f"Equation anchor changed for {item_id}. Review again.")
        row = matched[0]
        alternatives = row.get("alternatives") or []
        if action == "accept_suggestion" and (len(alternatives)!=1 or alternatives[0].get("review_only") or
                item.get("suggestion") != alternatives[0].get("expression")):
            raise ValueError(f"Suggestion changed for {item_id}. Review again.")
        boxes = row.get("source_boxes") or []
        if not boxes and len(alternatives)==1 and alternatives[0].get("bbox"):
            boxes = [alternatives[0]["bbox"]]
        if item.get("source_bbox") is not None and (len(boxes)!=1 or item["source_bbox"]!=list(boxes[0])):
            raise ValueError(f"Source region changed for {item_id}. Review again.")
    if action == "edit":
        edited = item.get("replacement")
        if not isinstance(edited, str) or not edited.strip():
            raise ValueError(f"Missing replacement text for edited item {item_id}.")
    if action == "accept_suggestion":
        suggestion = item.get("suggestion")
        if not isinstance(suggestion, str) or not suggestion.strip():
            raise ValueError(f"Item {item_id} has no suggestion to accept.")
    box = item.get("source_bbox")
    if box is not None:
        if (not isinstance(box, list) or len(box) != 4
                or any(type(v) not in (int, float) for v in box)
                or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)):
            raise ValueError(f"Invalid source_bbox on review item {item_id}.")
    return item


def load_decisions(path, digest, pages):
    if not path:
        return {}

    data = _parse_decisions_file(path, digest, pages)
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
    if data["schema"] == 2 and "items" in data:
        if not isinstance(data["items"], dict):
            raise ValueError("Review items must be a JSON object.")
        for item_id, item in data["items"].items():
            _validate_item_decision(item_id, item, pages)
    return results


def load_item_decisions(path, digest, pages):
    """Load validated schema-2 item-level review decisions; empty dict for schema 1."""
    if not path:
        return {}
    data = _parse_decisions_file(path, digest, pages)
    if data["schema"] != 2:
        return {}
    raw_items = data.get("items", {})
    if not isinstance(raw_items, dict):
        raise ValueError("Review items must be a JSON object.")
    return {item_id: _validate_item_decision(item_id, item, pages)
            for item_id, item in raw_items.items()}


_METADATA_RE = re.compile(r"<!--.*?-->|!\[(?:\\.|[^\]\n])*\](?:\([^)\n]*\))?", re.S)
_SUBSTANTIVE_INLINE_RE = re.compile(
    r"\\(?:d|t)?frac\b|\\(?:d{1,3}ot|vec|overrightarrow|hat|widehat|bar|overline|"
    r"tilde|widetilde|sqrt|int|sum|prod|partial|nabla|approx|simeq|equiv|neq?|le[q]?|ge[q]?|pm|mp)\b"
    r"|[=<>^/]"
)
_NEGATION_WORD_RE = re.compile(
    r"\b(?:not|no|never|without|neither|nor|cannot|can't|don't|doesn't|didn't|"
    r"isn't|aren't|wasn't|weren't|won't|wouldn't|shouldn't|couldn't|non-[a-z]+)\b",
    re.I,
)


def _strip_metadata(text):
    return _METADATA_RE.sub(" ", text)


def _is_equation_or_expression(match, expr):
    from .localvault_ocria_benchmark import display_math
    return display_math(match) or "=" in expr or bool(_SUBSTANTIVE_INLINE_RE.search(expr))


def _unclosed_math_delims(text):
    from .localvault_ocria_benchmark import MATH
    body = _strip_metadata(text)
    remainder = MATH.sub(" ", body)
    if re.search(r"(?<!\\)\$\$", remainder):
        return True
    # Count unescaped single '$'
    dollars = 0
    i = 0
    while i < len(remainder):
        if remainder[i] == "\\":
            i += 2
            continue
        if remainder[i] == "$":
            dollars += 1
        i += 1
    if dollars % 2 == 1:
        return True
    if remainder.count(r"\[") != remainder.count(r"\]") or remainder.count(r"\(") != remainder.count(r"\)"):
        return True
    return False


def equations(text):
    from .localvault_ocria_benchmark import MATH, math_value
    body = _strip_metadata(text)
    return [
        math_value(m)
        for m in MATH.finditer(body)
        if _is_equation_or_expression(m, math_value(m))
    ]


def all_math_expressions(text):
    """Return every body math expression (including bare single-variable inline math)."""
    from .localvault_ocria_benchmark import MATH, math_value
    body = _strip_metadata(text)
    return [math_value(m) for m in MATH.finditer(body)]


def retry_omissions(selected, attempts):
    """Compare intact equations only (preserving multiplicity), without treating a failed draft as truth."""
    from .localvault_ocria_benchmark import MATH, math_value

    def formulas(raw):
        body = _strip_metadata(raw)
        for match in MATH.finditer(body):
            expr = math_value(match).strip()
            if expr:
                yield expr

    selected_counts = Counter(normalize(expr) for expr in formulas(selected))
    missing = []
    seen_missing = set()
    for attempt in attempts:
        attempt_counts = Counter()
        for expr in formulas(attempt):
            key = normalize(expr)
            attempt_counts[key] += 1
            if attempt_counts[key] > selected_counts[key] and (key, attempt_counts[key]) not in seen_missing:
                missing.append(expr)
                seen_missing.add((key, attempt_counts[key]))
    return missing


def source_caption(text, marker):
    # A numbered caption from the source is stronger evidence than a generated
    # alt description, though it too is OCR and may contain mistakes.
    tail = text[marker.source_span[1]:].lstrip()
    match = re.match(r"(?i)(?:\*\*|__)?(fig(?:ure)?\.?\s+\d+(?:[.-]\d+)*[a-z]?)\b", tail)
    return match[1] if match else None


def _radical_contains_equality(expr):
    """Recognize a top-level equality inside a braced square root, including nested fractions."""
    radicals = []
    for match in re.finditer(r"\\sqrt\s*(?:\[[^\]]*\]\s*)?\{|\\.|[{}=]", expr):
        token = match[0]
        if token.startswith(r"\sqrt"):
            radicals.append(True)
        elif token == "{":
            radicals.append(False)
        elif token == "}" and radicals:
            radicals.pop()
        elif token == "=" and radicals and radicals[-1]:
            return True
    return False


def _inconsistent_trig_cells(value):
    """Check placement, not orthogonality or sign conventions."""
    for matrix in re.finditer(r"\\begin\{([bp]?matrix)\}(.*?)\\end\{\1\}", value, re.S):
        rows = [line.split("&") for line in matrix[2].strip().split(r"\\") if line.strip()]
        if len(rows) != 3 or any(len(row) != 3 for row in rows):
            continue
        cells = {(i,j): re.sub(r"\s+", "", cell).lstrip("+-−")
                 for i,row in enumerate(rows) for j,cell in enumerate(row)}
        axes = [i for i in range(3) if cells[i,i] == "1"]
        if len(axes) != 1 or list(cells.values()).count("0") != 4:
            continue
        a,b = [i for i in range(3) if i != axes[0]]
        cosine = cells[a,a]
        if not cosine.startswith(r"\cos") or cosine != cells[b,b]:
            continue
        sine = r"\sin" + cosine[4:]
        sites = {pos for pos,content in cells.items() if content == sine}
        if len(sites) == 2 and sites != {(a,b),(b,a)}:
            return True
    return False


def notation_risks(text):
    """Review cues only. Never infer a replacement from a physical identity."""
    issues = []
    from .notation_evidence import inconsistent_scale
    expressions = equations(text)
    for i, value in enumerate(expressions, 1):
        if i>1 and inconsistent_scale(expressions[i-2],value):
            issues.append(f"Equations {i-1} and {i}: inconsistent factor across implication. Check cancellation marks against the original.")
        compact = re.sub(r"\s+|&", "", value)
        prefix = f"Equation {i}: "
        if _inconsistent_trig_cells(value):
            issues.append(prefix+"check matrix columns. Sine entries are not opposite each other across the diagonal.")
        lhs, sep, rhs = compact.partition("=")
        if sep and re.fullmatch(r"\\hat\{[A-Za-z]\}_[A-Za-z]", lhs) and lhs in rhs:
            if r"\sin" in rhs and r"\cos" in rhs and rhs.count(r"\hat") == 2:
                issues.append(prefix+"basis label repeated in a trigonometric expansion. Check both frames.")
        if _radical_contains_equality(value):
            issues.append(prefix+"equality inside a square root. Check the radical and its extent against the original.")
        for line in re.split(r"\\\\", compact):
            line = re.sub(r"^\\begin\{(?:aligned|gathered|align\*?)\}", "", line)
            lhs, sep, rhs = line.partition("=")
            if sep and len(lhs) >= 2 and rhs.startswith((lhs+"+", lhs+"-")):
                issues.append(prefix+"same expression appears on both sides with an extra term. Check the source variable and sign.")
        if re.search(r"\\sum\s*_\s*\{\s*[a-zA-Z]\s*=\s*([a-zA-Z])\s*\}\s*\^\s*(?:\{\s*\1\s*\}|\1)", value):
            issues.append(prefix+"sum starts and ends at the same symbol. Check the lower bound.")
        if re.search(r"\\int\b", value) and not re.search(
                r"(?<![a-zA-Z\\])d\s*(?:\\|[a-zA-Z])|\\(?:mathrm|text)\{d\}|\\partial", value):
            issues.append(prefix+"integral without a clear differential. Check for a mistaken symbol or missing term.")
        if re.search(r"\\sum\s*[\]\)]", value):
            issues.append(prefix+"sum symbol without an operand. Check for a missing vector or term.")
        if re.search(r"(?:^|=)([a-zA-Z]_(?:[a-zA-Z0-9]|\{[a-zA-Z0-9]+\}))=\1=",compact):
            issues.append(prefix+"repeated indexed symbol in an equality chain. Compare the labels.")
        point = re.search(r"\\vec\{[a-zA-Z]\}_\{?([A-Za-z])\}?=\\frac\{d\\vec\{[a-zA-Z]\}_\{?([A-Za-z])\}?\}\{dt\}",compact)
        if point and point[1] != point[2]:
            issues.append(prefix+"point label changes across a time derivative. Check subscripts and missing time derivatives.")
    return list(dict.fromkeys(issues))


def repeated_span(text):
    """Report repeated runs (including 2x consecutive equations) without deleting legitimate derivations."""
    blocks = [" ".join(b.split()) for b in re.split(r"\n\s*\n", text) if b.strip()]
    for i, block in enumerate(blocks[:-1]):
        is_math_block = ("$" in block or r"\[" in block or r"\(" in block) and bool(
            "=" in block or _SUBSTANTIVE_INLINE_RE.search(block)
        )
        if block == blocks[i + 1] and (len(block) >= 24 or is_math_block):
            return [i + 1, i + 2]
    for i, block in enumerate(blocks[:-2]):
        if len(block) >= 24 and block == blocks[i + 1] == blocks[i + 2]:
            return [i + 1, i + 2]
    first = {}
    for i in range(len(blocks) - 2):
        triple = tuple(blocks[i : i + 3])
        if len(set(triple)) < 2 or sum(map(len, triple)) < 45:
            continue
        prev = first.setdefault(triple, i)
        if i - prev >= 3:
            return [prev + 1, i + 1]
    return None


def chart_table(text):
    """Table hypotheses adjoining graph prose or a figure caption need source review."""
    for match in re.finditer(r"<table\b.*?</table>|(?:^[ \t]*\|[^\n]*\|[ \t]*\r?\n?){2,}", text, re.I | re.S | re.M):
        before = text[:match.start()].rstrip().splitlines()
        heading = before[-1] if before else ""
        following = text[match.end():].lstrip()
        if (re.search(r"(?i)\b(?:plots?|charts?|graph|diagram|axes|isotherms?)\b", heading)
                or re.match(r"(?i)^[*#_ \t]*(?:figure|fig\.)\s+\d", following)):
            return True
    return False


def numeric_table(text):
    text = re.sub(r"</?(?:strong|b|span|em|i|u)\b[^>]*>", "", text, flags=re.I)
    text = re.sub(r"(?<=[>|])\s*[$*]+", "", text)
    if re.search(r"\\begin\{(?:longtable|tabular)\}[^\\]*\d", text):
        return True
    for table in re.findall(r"<table\b[^>]*>.*?</table>", text, re.I | re.S):
        if re.search(r"<t[dh]\b[^>]*>\s*(?:\\\(\s*)?[-+−]?(?:\d|\.\d)", table, re.I):
            return True
    return len(re.findall(r"(?m)^[^\n]*\|[ \t]*[-+−]?\d[^\n]*\|", text)) >= 2


def math_checks(text):
    issues = []
    from .localvault_ocria_benchmark import MATH, math_value, display_math
    body = _strip_metadata(text)
    if _unclosed_math_delims(body):
        issues.append("Unclosed or unmatched math delimiter. Check for truncated output.")
    spans = (m for m in MATH.finditer(body) if _is_equation_or_expression(m, math_value(m)))
    for index, match in enumerate(spans, 1):
        expr = math_value(match)
        stripped = re.sub(r"\\(?:quad|qquad|,|;|!)", "", expr).strip()
        if re.search(r"(?:[=+*/−-]|\\(?:times|cdot|frac))$", stripped):
            # Inline formulas may continue directly in prose, e.g. "$x =$ length".
            prose_continues = (not display_math(match) and stripped.endswith(("+", "="))
                               and re.match(r"[ \t]+[^\W\d_]", body[match.end():]))
            if not prose_continues:
                issues.append(f"Equation {index} ends in an operator. Check for a missing term.")
        if re.search(r"(?<!\\)[_^]\s*(?:$|[}_^]|\{\s*\})", stripped):
            issues.append(f"Equation {index} has a bare or empty subscript/superscript. Check against the original.")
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
    """Compare complete normalized expressions. Overlapping regions cannot double-count,
    but repeated occurrences inside the same reading ARE preserved."""
    raw_items = [(normalize(e), e) for e in equations(raw)]
    raw_counts = Counter(k for k, _ in raw_items)
    raw_ex = {}
    for k, e in raw_items:
        raw_ex.setdefault(k, e)
    # Take the max multiplicity observed in any single region so overlapping crops
    # do not inflate counts, while a 2x duplicate inside a single crop IS detected.
    region_counts = Counter()
    region_ex = {}
    for region in regions:
        local = Counter()
        for e in equations(region["markdown"]):
            k = normalize(e)
            local[k] += 1
            region_ex.setdefault(k, e)
        for k, cnt in local.items():
            if cnt > region_counts[k]:
                region_counts[k] = cnt
    return {"full_only": [raw_ex[k] for k in (raw_counts - region_counts).elements()],
            "region_only": [region_ex[k] for k in (region_counts - raw_counts).elements()],
            "shared_distinct": len(raw_counts.keys() & region_counts.keys())}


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
        candidates.extend(embedded_regions(source, number))
    return candidates


def embedded_regions(source, number):
    """Ignore repeated paint of the same placement. Never deduplicate by image identity alone."""
    import pymupdf
    page = source[number-1]
    rect = page.rect
    seen = set()
    for item in page.get_image_info():
        box = (pymupdf.Rect(item["bbox"]) * page.rotation_matrix) & rect
        if box.is_empty or not .004 <= box.get_area()/rect.get_area() < .85:
            continue
        bbox = tuple(round(1000 * v / d, 2) for v, d in zip(box, (rect.width, rect.height)*2))
        if bbox not in seen:
            seen.add(bbox)
            yield {"bbox": list(bbox), "kind": "embedded image"}


def paired_placements(figures, markers, candidates):
    """Only an unambiguous pair of substantial, disjoint, horizontally aligned placements."""
    if len(figures) != 2 or len(markers) != 2 or any(
            m.has_explicit_box or m.is_mermaid for m in markers):
        return []
    if any(f.source not in ("deterministic", "fallback") or f.asset_type == "pdf_clip" for f in figures):
        return []
    # Ignore thin annotation rules and small decorations. The two image
    # placements must be comparable in size and share a display row.
    large = sorted({tuple(c["bbox"]) for c in candidates if c.get("kind") == "embedded image"
                    and c["bbox"][2]-c["bbox"][0] >= 100 and c["bbox"][3]-c["bbox"][1] >= 100})
    if len(large) != 2:
        return []
    (x,y,r,b), (l,t,u,v) = large
    if (r > l or min(b,v)-max(y,t) < .65*min(b-y,v-t)
            or not .25 <= ((r-x)*(b-y))/((u-l)*(v-t)) <= 4):
        return []
    # Do not replace crops which already cover both placements in order.
    if all(f.bbox and not f.uncertain and fraction_covered(box, f.bbox) >= .85
           for box, f in zip(large, figures)):
        return []
    return large


def fraction_covered(box, covering):
    x,y,r,b = box
    l,t,u,v = covering
    return max(0,min(r,u)-max(x,l))*max(0,min(b,v)-max(y,t))/max(1,(r-x)*(b-y))


def retain_placements(figures, placements, snapshot):
    """Retain displayed pixels including writing over photos. Do not assert semantic pairings."""
    from dataclasses import replace
    from PIL import Image
    from .localvault_figures import norm_to_pixel_box
    changes = []
    with Image.open(snapshot) as image:
        for index, (figure, box) in enumerate(zip(figures, placements)):
            dest = snapshot.parent/f"placement-p{figure.page}-{index+1}.png"
            with image.crop(norm_to_pixel_box(box,*image.size)) as crop, dest.open("xb") as stream:
                crop.save(stream, format="PNG")
            changes.append(dict(figure_id=figure.figure_id, initial_box=figure.bbox,
                                initial_asset=figure.asset_rel, context_box=list(box)))
            figures[index] = replace(figure, bbox=box, asset_rel="assets/"+dest.name,
                asset_type="png_crop", source="embedded placement", uncertain=True,
                fallback_rel="assets/"+snapshot.name, confidence=0.0, padding_norm=(0,0),
                display_caption="Original image. Check the label and reading order.")
    return changes


def shallow_crop(box):
    x, y, r, b = box
    return b-y < .24*(r-x)


def inspect(raw, assets, candidates, readings, digital=False, *, advanced=False, units=None):
    from . import engineering_math
    notation = notation_risks(raw)
    issues = math_checks(raw) + notation
    assumptions = engineering_math.declarations(raw, units) if advanced else {}
    rows = engineering_math.analyze(equations(raw), assumptions) if advanced else []
    for row in rows:
        issues.extend(f"Equation {row['equation']}: {issue}" for issue in row["issues"])
    repeated = repeated_span(raw)
    if repeated:
        issues.append(f"Repeated passage starting at blocks {repeated[0]} and {repeated[1]}.")
    chart = not digital and chart_table(raw)
    if chart:
        issues.append("A table adjoins a chart description or figure caption. Check the source before using its entries.")
    table = not digital and numeric_table(raw)
    if table:
        issues.append("Numeric table from OCR. Check for inferred chart values against the original.")
    regions = coverage(candidates, assets)
    uncovered = sum(not r["covered_by_crop"] for r in regions)
    if uncovered:
        issues.append(f"{uncovered} possible graphic region(s) outside the inline crops.")
    for f in assets:
        box = f.get("bbox")
        if not digital and f.get("source") not in ("manual", "digital"):
            description = f.get("caption", "")
            if re.search(r"(?i)\bequation\b|[=≈≠<>≤≥]|\\(?:frac|dot|vec|int|sum)\b", description):
                issues.append(f"{f['figure_id']}: formula in diagram description. Check symbols and vector notation against the original.")
            if re.search(
                r"(?i)\b(?:tangent|secant|minimum|maximum|local\s+min|local\s+max|intercept|slope|"
                r"concave|convex|inflection|asymptote|linear|quadratic|exponential|logarithmic|"
                r"sinusoidal|monotonic|increasing|decreasing|rising|falling|peak|valley|"
                r"zero\s+crossing|area\s+under|proportional|converges?|diverges?)\b|"
                r"\(\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*\)",
                description,
            ):
                issues.append(f"{f['figure_id']}: graph interpretation in description. Verify against the original.")
        if f.get("uncertain") or f["asset_type"] == "full_page_fallback":
            issues.append(f"Unresolved figure {f['figure_id']}.")
        elif box and f.get("kind") in ("image", "drawing"):
            if shallow_crop(box) or re.search(r"\b(?:two|both|pair of)\b", f["caption"], re.I):
                issues.append(f"Check the extent and caption of {f['figure_id']}.")
    comparison = compare_readings(raw, readings) if readings else None
    if comparison and (comparison["full_only"] or comparison["region_only"]):
        issues.append("Regional and full-page equations differ. Check signs, scripts and omitted lines.")
    return {"math_review": rows, "notation_risks": notation, "unit_assumptions": assumptions, "issues": issues, "graphic_regions": regions, "equation_comparison": comparison,
            "numeric_table": table, "chart_table": chart, "repeated_blocks": repeated}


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


def shared_placement_band(figures, snapshot):
    """Keep annotation tails that extend beyond embedded images into the gutter."""
    from PIL import Image
    from .source_evidence import ink_mask
    from .localvault_figures import norm_to_pixel_box
    first, second = figures
    with Image.open(snapshot) as image:
        _, y, r, b = norm_to_pixel_box(first.bbox, *image.size)
        l, t, _, v = norm_to_pixel_box(second.bbox, *image.size)
        if l-r < 10:
            return None
        mask = ink_mask(image)
        top, bottom = min(y,t), max(b,v)
        mid = mask[top:bottom, r+(l-r)//6:l-(l-r)//6]
        if mid.any(axis=0).mean() < .25 or mid.any(axis=1).mean() < .04:
            return None
        rows = mask.any(axis=1)
        gap = max(2, image.height//300)
        top = next((k for k in range(top,gap-1,-1) if not rows[k-gap:k].any()),0)
        bottom = next((k for k in range(bottom,image.height-gap) if not rows[k:k+gap].any()),image.height)
        if bottom-top > .6*image.height:
            return None
        box = (0,top,image.width,bottom)
        dest = snapshot.parent/f"placement-row-p{first.page}.png"
        with image.crop(box) as band, dest.open("xb") as stream:
            band.save(stream,format="PNG")
    first.context_rel = "assets/"+dest.name
    first.link_only = second.link_only = True
    return dict(context=first.context_rel, pixel_box=list(box))


def ambiguous_pair_context(figures, markers, cleaned, snapshot):
    """An automatic crop next to a failed marker may belong to either label.

    Show the whole horizontal source band bounded by whitespace instead of
    assigning the surviving crop to a caption. Keep both original records.
    """
    from PIL import Image
    from .source_evidence import ink_mask

    hints = []
    for i, (left, right) in enumerate(zip(figures, figures[1:])):
        between = cleaned[markers[i].source_span[1]:markers[i+1].source_span[0]].strip()
        # Consecutive drawing descriptions can be separated by short inline
        # labels. Preserve every intervening line in its original position.
        labels = (len(figures) == 2 and len(between) <= 200 and
                  len(re.findall(r"(?m)^\$[^$\n]+\$[ \t]*$", between)) >= 2 and
                  not re.search(r"(?m)^#|\$\$|<table|^[-*+] |\|", between))
        if (left.page != right.page or left.kind != right.kind
                or any(m.is_mermaid or m.has_explicit_box for m in markers[i:i+2])
                or (between and not labels)):
            continue
        pair = (left, right)
        good = [f for f in pair if f.source == "deterministic" and f.asset_type == "png_crop"
                and f.bbox and not f.uncertain and not shallow_crop(f.bbox)]
        if len(good) != 1 or not any(f.asset_type == "full_page_fallback" for f in pair):
            continue
        figure = good[0]
        if figure.link_only:
            continue
        figure.link_only = True
        hint = {"figures": [f.figure_id for f in pair], "context": None}
        hints.append(hint)
        with Image.open(snapshot) as image:
            ink = ink_mask(image).any(axis=1)
            h = image.height
            start, end = int(figure.bbox[1]*h/1000), int(figure.bbox[3]*h/1000)
            # Cut only across clear full-width whitespace. A long band is
            # already available in the appendix, so don't repeat it inline.
            gap = max(2, h//200)
            top = next((y for y in range(start, gap-1, -1) if not ink[y-gap:y].any()), 0)
            bottom = next((y for y in range(end, h-gap) if not ink[y:y+gap].any()), h)
            if bottom-top > .45*h or bottom <= top:
                continue
            path = snapshot.parent/f"band-p{figure.page}-{i+1}.png"
            with image.crop((0,top,image.width,bottom)) as band, path.open("xb") as stream:
                band.save(stream, format="PNG")
            figure.context_rel = f"assets/{path.name}"
            hint.update(context=figure.context_rel, pixel_box=[0, top, image.width, bottom])
    return hints


def structure_audit(raw, readings):
    """Compare explicit labels only, never generate a missing number or title."""
    def labels(text):
        found = []
        fenced = False
        for line in text.splitlines():
            if line.lstrip().startswith((chr(96)*3, "~~~")):
                fenced = not fenced
                continue
            if fenced:
                continue
            m = re.match(r"^#{1,6}\s+(.+)|^\s*((?:\d+\.)*\d+[.)])\s+", line)
            if m:
                found.append(" ".join((m[1] or m[2]).split()))
        return found

    draft = labels(raw)
    evidence = []
    missing = []
    reordered = False
    for reading in readings:
        items = labels(reading["markdown"])
        evidence.append({"bbox": reading["bbox"], "labels": items})
        cursor = 0
        for item in items:
            if item not in draft:
                missing.append(item)
            elif item in draft[cursor:]:
                cursor = draft.index(item, cursor)+1
            else:
                reordered = True
    return {"draft": draft, "regions": evidence, "region_only": list(dict.fromkeys(missing)),
            "order_or_count_disputed": reordered, "coverage": "unverified"}


def compare_prose(raw, readings):
    """Find unanchored word runs and short negated/altered clauses, excluding equations and markup."""
    from .localvault_ocria_benchmark import MATH

    def strip_to_prose(s):
        s = MATH.sub(" ", s)
        s = re.sub(r"<table\b.*?</table>|!\[[^\]]*\]|<!--.*?-->|<[^>]+>", " ", s, flags=re.I|re.S)
        return s

    def words(s):
        return re.findall(r"[^\W\d_]+", strip_to_prose(s).casefold())

    def short_clauses(s):
        out = []
        for chunk in re.split(r"[.!?\n;]+", strip_to_prose(s)):
            toks = re.findall(r"[^\W\d_']+", chunk.casefold())
            if toks and len(toks) < 6:
                out.append(" ".join(toks))
        return out

    def negation_flips(text_a, text_b):
        def polarity_map(s):
            mapping = {}
            for chunk in re.split(r"[.!?\n;]+", strip_to_prose(s)):
                toks = re.findall(r"[a-zA-Z']+", chunk.casefold())
                if not toks:
                    continue
                negs = len(_NEGATION_WORD_RE.findall(chunk))
                core = tuple(w for w in toks if not _NEGATION_WORD_RE.fullmatch(w) and w not in ("do", "does", "did"))
                if core:
                    mapping.setdefault(core, []).append((negs, " ".join(toks)))
            return mapping

        pa = polarity_map(text_a)
        pb = polarity_map(text_b)
        flips = []
        for core, items_b in pb.items():
            if core in pa:
                negs_a = {n for n, _ in pa[core]}
                for nb, phrase in items_b:
                    if nb not in negs_a:
                        flips.append(phrase)
        return flips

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
    draft_runs = runs(draft)
    region_only = [phrase for b in bands for phrase in missing(b, draft_runs)]
    draft_only = missing(draft, set().union(*(runs(b) for b in bands))) if bands else []

    # Catch short (<6 word) negation flips and altered short clauses.
    draft_short = set(short_clauses(raw))
    all_region_short = set()
    for r in readings:
        md = r["markdown"]
        region_only.extend(negation_flips(raw, md))
        draft_only.extend(negation_flips(md, raw))
        r_short = short_clauses(md)
        all_region_short.update(r_short)
        for clause in r_short:
            # Flag short clauses not contained in draft words
            ctoks = tuple(clause.split())
            if len(ctoks) >= 2 and clause not in draft_short and not any(
                draft[i : i + len(ctoks)] == list(ctoks) for i in range(max(0, len(draft) - len(ctoks) + 1))
            ):
                region_only.append(clause)
    return {
        "region_only": list(dict.fromkeys(region_only)),
        "draft_only": list(dict.fromkeys(draft_only)),
    }
