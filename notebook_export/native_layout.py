"""Native PDF text is not a mathematical reading order. Retain ambiguous rows visually."""

from contextlib import closing
import math
import re

import numpy as np

from .localvault_latex import clean_pua_and_control


def mixed_regions(page, pl_page):
    """Admit only separate image placements with independently matched visible text."""
    import pymupdf

    if page.rotation or pl_page.bbox[:2] != (0, 0) or next(page.annots(), None) is not None:
        return None
    width, height = page.rect.width, page.rect.height
    if abs(pl_page.width - width) > 0.1 or abs(pl_page.height - height) > 0.1:
        return None
    regions = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"]) & page.rect
        if rect.is_empty or rect.get_area() > 0.75 * page.rect.get_area():
            return None
        if any(rect.intersects(box) for box in regions):
            return None
        regions.append(rect)
    if not regions:
        return None
    # No pen paths, table rules or diagram labels can be silently discarded.
    if any(
        not any(box.contains(pymupdf.Rect(obj["rect"])) for box in regions)
        for obj in page.get_cdrawings()
        if obj["type"] in ("s", "fs", "f")
    ):
        return None
    visible = []
    for span in page.get_texttrace():
        hidden = span["type"] == 3 or span.get("opacity", 1) <= 0
        for code, _, _, bounds in span["chars"]:
            if code < 0 or code > 0x10FFFF:
                return None
            if chr(code).isspace():
                continue
            rect = pymupdf.Rect(bounds)
            if hidden:
                if not any(box.contains(rect) for box in regions):
                    return None
            elif any(rect.intersects(box) for box in regions):
                return None
            else:
                visible.append(chr(code))
    if not visible:
        return None

    def outside(obj):
        if obj["object_type"] != "char":
            return True
        center = pymupdf.Point((obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2)
        return not any(box.contains(center) for box in regions)

    clean = pl_page.filter(outside)
    if "".join(c["text"] for c in clean.chars if not c["text"].isspace()) != "".join(visible):
        return None
    # Flatten just these placements. A PDF clip would retain its invisible text.
    boxes = []
    for r in sorted(regions, key=lambda rect: (rect.y0, rect.x0)):
        box = [
            int(1000 * r.x0 / width),
            int(1000 * r.y0 / height),
            min(1000, math.ceil(1000 * r.x1 / width)),
            min(1000, math.ceil(1000 * r.y1 / height)),
        ]
        if min(box[2] - box[0], box[3] - box[1]) < 5:
            return None
        boxes.append({"bbox": box, "raster": True, "reasons": ["separate image placement"]})
    return clean, boxes


def _family(word):
    return re.sub(r"-(Roman|Italic|Bold|BoldItalic)$", "", word["fontname"])


def join_scripts(words):
    """Join only contiguous, same-family scripts on horizontal Latin text."""
    out = []
    for word in words:
        word = dict(word)
        if not out:
            out.append(word)
            continue
        base = out[-1]
        size = base["size"]
        if (
            size <= 0
            or _family(word) != _family(base)
            or not word["upright"]
            or not base["upright"]
            or abs(word["x0"] - base["x1"]) > size * 0.10
        ):
            out.append(word)
            continue
        dy = (word["chars"][0]["matrix"][5] - base["chars"][0]["matrix"][5]) / size
        if (
            re.search(r"[a-zA-Zα-ωΑ-Ω]$", base["text"])
            and (
                re.fullmatch("[0-9]+", word["text"])
                or (len(base["text"]) == 1 and re.fullmatch("[a-zA-Z]{1,2}", word["text"]))
            )
            and 0.45 <= word["size"] / size <= 0.82
            and 0.065 <= abs(dy) <= 0.6
        ):
            tag = "sup" if dy > 0 else "sub"
            base["text"] += f"<{tag}>{word['text']}</{tag}>"
        elif (
            base["text"].endswith(("</sup>", "</sub>"))
            and abs(dy) < 0.04
            and abs(word["size"] - size) < 0.05
            and re.match(r"[a-zA-Z.,)]", word["text"])
        ):
            base["text"] += word["text"]
        else:
            out.append(word)
            continue
        base["x1"] = word["x1"]
    return out


def column_span(words, width, height):
    """Avoid interleaving rows across a persistent central gutter."""
    body = [w for w in words if height * 0.07 < w["top"] < height * 0.93]
    for split in (0.4, 0.45, 0.5, 0.55, 0.6):
        left = [w for w in body if w["x1"] <= split * width]
        right = [w for w in body if w["x0"] >= split * width]
        if not left or not right or len(left) + len(right) != len(body):
            continue
        if min(w["x0"] for w in right) - max(w["x1"] for w in left) < 0.045 * width:
            continue
        # Require several separate lines of prose on each side.
        rows = [{round(w["top"] / 10) for w in side if len(w["text"]) >= 4} for side in (left, right)]
        if len(rows[0] & rows[1]) >= 4:
            return min(w["top"] for w in body), max(w["bottom"] for w in body), "parallel columns"
    return None


def bands(page, words, width, height, diagrams, tables, rules):
    """Find source strips bounded by horizontal whitespace in displayed space."""
    columns = column_span(words, width, height) if not (diagrams or tables) else None
    seeds = [columns] if columns else []
    # A short horizontal rule with text directly above and below can be a
    # fraction even without an equals sign. Never synthesize a numerator.
    for rule in rules:
        x, r, y = rule["x0"], rule["x1"], rule["top"]
        if rule["bottom"] - y > 1.5 or not 3 < r - x < width * 0.12:
            continue
        near = [
            w
            for w in words
            if x <= (w["x0"] + w["x1"]) / 2 <= r
            and abs((w["top"] + w["bottom"]) / 2 - y) < 1.6 * w["size"]
        ]
        if any(w["bottom"] <= y + 1 for w in near) and any(w["top"] >= y - 1 for w in near):
            seeds.append(
                (min(w["top"] for w in near), max(w["bottom"] for w in near), "stacked notation")
            )
    for base, small in zip(words, words[1:]):
        size = base["size"]
        if (size > 0 and .45 <= small["size"]/size <= .82
                and abs(base["x1"]-small["x0"]) <= size*.10
                and .065*size <= abs(base["chars"][0]["matrix"][5]-small["chars"][0]["matrix"][5]) <= .6*size):
            # Scripts left unresolved by join_scripts (e.g. a font change).
            seeds.append((min(base["top"], small["top"]), max(base["bottom"],small["bottom"]),
                          "unconfirmed script"))
    for word in words:
        text = word["text"]
        # Do not infer a missing glyph from a font name or neighboring prose.
        if (
            re.search(r"[=∫∑√∆∂′ʹ≈≤≥]|[(]cid:\d+[)]", text)
            or "Symbol" in word["fontname"]
            or clean_pua_and_control(text) != text
        ):
            seeds.append((word["top"], word["bottom"], "math or uncertain glyphs"))
    # Preserve chart labels together, including labels outside a detector box.
    # A chart's tick marks can otherwise pass pdfplumber's ruled-table test.
    captions = [
        w
        for w, number in zip(words, words[1:])
        if w["text"].lower() in ("figure", "fig.") and re.match(r"\d", number["text"].strip())
    ]
    for fig in diagrams:
        _, y, _, b = fig["bbox"]
        end = b * height / 1000
        nearby = [c for c in captions if 0 <= c["top"] - end <= max(6 * c["size"], 0.07 * height)]
        if nearby:
            cap = min(nearby, key=lambda c: c["top"])
            seeds.append(
                (y * height / 1000, max(end, cap["top"] - cap["size"] * 0.7), "captioned diagram")
            )
    if not seeds:
        return []
    pw, ph = page.get_size()
    if page.get_rotation() or abs(pw - width) > 0.1 or abs(ph - height) > 0.1:
        return [{"bbox": [0, 0, 1000, 1000], "reasons": ["transformed page geometry"]}]
    scale = min(2, 2200 / max(width, height))
    with closing(page.render(scale=scale, draw_annots=True)) as bmp:
        pixels = np.asarray(bmp.to_pil().convert("L"))
    ink = pixels < 248
    rows = ink.any(axis=1)
    h, w = ink.shape
    cols = np.flatnonzero(ink.any(axis=0))
    if not len(cols):
        return [{"bbox": [0, 0, 1000, 1000], "reasons": ["unresolved ink extent"]}]
    left = max(0, min(150, int(cols[0] * 1000 / w) - 8))
    right = min(1000, max(850, int(cols[-1] * 1000 / w) + 8))
    # Cuts are integer normalized coordinates, like figure markers. Ensure
    # enough clearance on both sides after rounding.
    pad = max(1, round(scale * 0.65))
    gaps = [
        i
        for i in range(1, 1000)
        if not rows[max(0, int(h * i / 1000) - pad) : int(h * i / 1000) + pad + 1].any()
    ]
    spans = []
    for top, bottom, reason in sorted(seeds):
        lo, hi = top * 1000 / height, bottom * 1000 / height
        a = next((i for i in reversed(gaps) if i <= lo), 0)
        b = next((i for i in gaps if i >= hi), 1000)
        if b - a < 5:
            continue
        spans.append((a, b, {reason}))
    # Never remove a partial table or illustration. Include its entire
    # vertical extent whenever a strip intersects one of these objects.
    for _, y, _, bottom in [*tables, *(d["bbox"] for d in diagrams)]:
        spans.append(
            (
                next((i for i in reversed(gaps) if i <= y), 0),
                next((i for i in gaps if i >= bottom), 1000),
                set(),
            )
        )
    merged = []
    for a, b, reasons in sorted(spans, key=lambda v: v[0]):
        if merged and a <= merged[-1][1] + 5:
            merged[-1][1] = max(b, merged[-1][1])
            merged[-1][2].update(reasons)
        else:
            merged.append([a, b, reasons])
    return [
        {"bbox": [left, a, right, b], "reasons": sorted(reasons)} for a, b, reasons in merged if reasons
    ]
