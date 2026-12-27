"""Source-space evidence for review. Derived layers are never the publication source."""
from contextlib import closing
from collections import Counter
import gzip
import json
import re

import cv2
import numpy as np
from PIL import Image, ImageDraw

from . import config
from .accuracy import equations
from .localvault_notebook_score import normalize


def crop_page(page, box, *, limit=4_100_000, dpi=450):
    """Crop directly from PDFium, retaining annotations and the displayed orientation."""
    w, h = page.get_size()
    x, y, r, b = box
    if not (0 <= x < r <= 1000 and 0 <= y < b <= 1000):
        raise ValueError("Invalid review region")
    width, height = w*(r-x)/1000, h*(b-y)/1000
    scale = min(dpi/72, (limit/(width*height))**.5, 5200/max(width, height))
    with closing(page.render(scale=scale, crop=(x*w/1000, (1000-b)*h/1000, (1000-r)*w/1000, y*h/1000),
                             draw_annots=True)) as bitmap:
        return bitmap.to_pil().convert("RGB")


def ink_mask(image):
    gray = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                 cv2.THRESH_BINARY_INV, 35, 14)


def line_regions(image):
    """First group nearby ink, then form candidate lines around aligned components."""
    sample = image.copy()
    sample.thumbnail((1200, 1200))
    mask = ink_mask(sample)
    h, w = mask.shape
    kernel = np.ones((max(3, h//160), max(6, w//55)), np.uint8)
    merged = cv2.dilate(mask, kernel)
    _, _, stats, _ = cv2.connectedComponentsWithStats(merged)
    rows = []
    for x, y, width, height, area in stats[1:]:
        if area < 24:
            continue
        x, y, width, height = map(int, (x, y, width, height))
        box = [round(1000*x/w), round(1000*y/h), round(1000*(x+width)/w), round(1000*(y+height)/h)]
        line = mask[y:y+height, x:x+width]
        density = float(np.mean(line > 0))
        if density < .002:
            continue
        likely = .10*w < width and 8 <= height < .18*h and width > 1.6*height
        bars = cv2.morphologyEx(line, cv2.MORPH_OPEN, np.ones((1, max(10, w//40)), np.uint8))
        score = int(np.count_nonzero(line)) + 2*int(np.count_nonzero(bars))
        rows.append(dict(bbox=box, pixels=int(np.count_nonzero(line)), candidate=likely, score=score))
    return sorted(rows, key=lambda v: (v["bbox"][1], v["bbox"][0]))


def adaptive_plan(image, protected=()):
    """Choose review windows only. Never splice text or guess across occupied seams."""
    rgb = np.asarray(image.convert("RGB"))
    ink = (ink_mask(image) > 0) | (np.ptp(rgb, axis=2) > 40)
    h, w = ink.shape

    def runs(mask):
        return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)

    # Local projections tolerate staggered lines across columns.
    estimates = []
    for strip in np.array_split(ink, 5, axis=1):
        bands = runs(strip.any(axis=1))
        centers = [float((a+b)/2) for a, b in bands if b-a >= 2]
        if len(centers) >= 8:
            estimates.append(float(np.median(np.diff(centers))))
    pitch = float(np.median(estimates)) if estimates else 0
    plan = dict(pitch_px=pitch, preview=[w, h], boxes=[], reason="sparse or unresolved pitch")
    if not pitch or h/pitch < 24 or len(estimates) < 2:
        return plan
    safe = ink.copy()
    for x, y, r, b in protected:
        safe[int(y*h/1000):int(np.ceil(b*h/1000)), int(x*w/1000):int(np.ceil(r*w/1000))] = True
    # Require an actual empty gutter and substantial ink in both columns.
    for a, b in runs(~safe.any(axis=0)):
        if b-a >= max(pitch, w*.045) and .3*w < a < b < .7*w:
            if min(ink[:, :a].any(axis=1).sum(), ink[:, b:].any(axis=1).sum()) > h*.18:
                plan.update(reason="columns", boxes=[[0,0,int(1000*b/w),1000],
                                                     [int(np.ceil(1000*a/w)),0,1000,1000]])
                return plan
    # Share only whitespace. A table, trajectory or connected equation must
    # never be cut just to meet a target number of lines.
    gaps = [(int(np.ceil(1000*a/h)), int(1000*b/h)) for a, b in runs(~safe.any(axis=1))
            if b-a >= max(4, pitch*.32) and 0 < a < b < h]
    count = min(4, int(np.ceil(h/(18*pitch))))
    seams = []
    for i in range(1, count):
        target = 1000*i/count
        choices = [(a,b) for a,b in gaps if target-350/count < a < b < target+350/count]
        if choices:
            seams.append(min(choices, key=lambda pair: abs(sum(pair)/2-target)))
    plan["reason"] = "no safe seam"
    if seams:
        boxes = [[0, start, 1000, end] for start, end in
                 zip([0]+[a for a,b in seams], [b for a,b in seams]+[1000])]
        if all(ink[int(a*h/1000):int(b*h/1000)].any() for _,a,_,b in boxes):
            plan.update(reason="strips", boxes=boxes)
    return plan


def targets(image, limit):
    ranked = sorted((row for row in line_regions(image) if row["candidate"]),
                    key=lambda r: -r["score"])
    boxes = []
    for row in ranked[:limit]:
        x, y, r, b = row["bbox"]
        pad = max(8, (b-y)//4)
        boxes.append([max(0, x-14), max(0, y-pad), min(1000, r+14), min(1000, b+pad)])
    return boxes


def fraction_inside(box, outer):
    x, y, r, b = box
    l, t, u, v = outer
    return max(0, min(r, u)-max(x, l))*max(0, min(b, v)-max(y, t))/max(1, (r-x)*(b-y))


def coverage_map(image, raw, figures, readings, bands, native=()):
    """Report geometric associations only. Gray canvas provides the unclassified context."""
    rows = line_regions(image)
    matched = {normalize(e) for e in equations(raw)}
    confirmed = [a["bbox"] for a in readings if equations(a["markdown"])
                 and all(normalize(e) in matched for e in equations(a["markdown"]))]
    recognized = [a["bbox"] for a in native if a["text"] in raw]
    crops = [a["bbox"] for a in figures if a.get("bbox") and not a.get("uncertain")
             and not a.get("link_only") and a["asset_type"] != "full_page_fallback"]
    disputed = [a["bbox"] for a in readings if a["bbox"] not in confirmed]
    for row in rows:
        box = row["bbox"]
        if any(fraction_inside(box, b) >= .85 for b in crops):
            tag = "figure"
        elif any(fraction_inside(box, b) >= .8 for b in disputed):
            tag = "uncertain"
        elif any(fraction_inside(box, b) >= .8 for b in confirmed + recognized):
            tag = "associated"
        elif any(fraction_inside(box, a["bbox"]) >= .85 and a["markdown"].strip() for a in bands):
            tag = "uncertain"
        else:
            tag = "unmapped"
        row["state"] = tag
    return {"regions": rows, "counts": dict(Counter(row["state"] for row in rows)),
            "meaning": "Candidate ink associations, not transcription accuracy or proof of complete coverage."}


def retain_unverified(image, audit, folder, number):
    """Keep original pixels for isolated side notes, grids and uncovered graphics."""
    rows = audit["coverage"]["regions"]
    pending = [(g["bbox"], "graphic") for g in audit["graphic_regions"] if not g["covered_by_crop"]]
    sample = image.copy()
    sample.thumbnail((1200, 1200))
    mask = ink_mask(sample)
    h, w = mask.shape
    for row in rows:
        if row["state"] in ("associated", "figure") or row["pixels"] < 50:
            continue
        x,y,r,b = row["bbox"]
        if (r <= 200 or x >= 800) and r-x >= 22 and b-y >= 12:
            # The nearest substantial ink must be separated, not just some
            # distant word on the same line. Reject fragments of a column.
            neighbors = [p for p in rows if p is not row and p["pixels"] >= 30
                         and min(b+6, p["bbox"][3]) > max(y-6, p["bbox"][1])]
            if (any(p["candidate"] for p in neighbors) and
                    all(max(p["bbox"][0]-r, x-p["bbox"][2]) >= 45 for p in neighbors)):
                pending.append((row["bbox"], "margin"))
        elif r-x >= 150 and b-y >= 75:
            part = mask[int(y*h/1000):int(b*h/1000), int(x*w/1000):int(r*w/1000)]
            def rules(arr):
                kernel = np.ones((1, max(2, arr.shape[1]//2)), np.uint8)
                lines = cv2.morphologyEx(arr, cv2.MORPH_OPEN, kernel).any(axis=1)
                return int(np.count_nonzero(np.diff(np.r_[False, lines, False])))//2
            if rules(part) >= 3 and rules(part.T) >= 2:
                pending.append((row["bbox"], "possible grid"))
    retained = []
    for box, kind in sorted(pending, key=lambda item: (item[0][1], item[0][0])):
        if any(fraction_inside(box, p["bbox"]) >= .95 for p in retained):
            continue
        x,y,r,b = box
        bounds = [max(0,x-6), max(0,y-6), min(1000,r+6), min(1000,b+6)]
        coords = tuple(round(v*d/1000) for v,d in zip(bounds, image.size*2))
        if coords[0] >= coords[2] or coords[1] >= coords[3]:
            continue
        item = {"kind": kind, "bbox": list(box), "crop_bbox": bounds}
        # Bound duplicate assets on noisy scans. The complete snapshot always remains.
        if len(retained) < 12:
            folder.mkdir(parents=True, exist_ok=True)
            name = f"unverified-{number}-{len(retained)+1}.png"
            with image.crop(coords) as crop:
                crop.save(folder/name)
                item["asset"] = "evidence/"+name
                rgb = np.asarray(crop.convert("RGB"))
                item["colored_pixels"] = int(np.count_nonzero(np.ptp(rgb, axis=2) > 40))
        retained.append(item)
    audit["unverified_regions"] = retained
    if any(p["kind"] != "graphic" for p in retained):
        audit["issues"].append("Possible side note or grid outside verified crops. Check the original.")


def native_lines(page):
    import pymupdf
    records = []
    for span in page.get_texttrace():
        if span.get("type") not in (0, 1) or span.get("opacity", 1) <= 0:
            continue
        text = "".join(chr(c[0]) for c in span["chars"] if 0 <= c[0] <= 0x10ffff).strip()
        if len(text) < 3:
            continue
        rect = pymupdf.Rect(span["bbox"])*page.rotation_matrix & page.rect
        if not rect.is_empty:
            records.append({"text": text, "bbox": [round(1000*x/d) for x,d in zip(
                rect, (page.rect.width, page.rect.height)*2)]})
    return records


def layers(page, image, regions, folder, n):
    """Preserve vector commands and widths separately from approximate display masks."""
    import pymupdf
    folder.mkdir(exist_ok=True, parents=True)
    size = image.size
    sx, sy = size[0]/page.rect.width, size[1]/page.rect.height
    rot = page.rotation_matrix
    ink = Image.new("L", size)
    color = Image.new("L", size)
    gray = Image.new("RGB", size, "white")
    pens = (ImageDraw.Draw(ink), ImageDraw.Draw(color))

    identity = tuple(rot) == (1, 0, 0, 1, 0, 0)

    def point(xy):
        # get_cdrawings supplies PDF coordinates already at MuPDF precision.
        if identity:
            return round(xy[0]*sx), round(xy[1]*sy)
        p = pymupdf.Point(xy)*rot
        return round(p.x*sx), round(p.y*sy)

    def stroke(part):
        if part[0] == "l":
            return [point(part[1]), point(part[2])]
        if part[0] == "c":
            a, b, c, d = map(point, part[1:])
            return [tuple(round((1-t)**3*a[j]+3*(1-t)**2*t*b[j]+3*(1-t)*t*t*c[j]+t**3*d[j])
                          for j in (0, 1)) for t in (i/10 for i in range(11))]
        if part[0] == "re":
            r = pymupdf.Rect(part[1])
            return [point(p) for p in (r.tl, r.tr, r.br, r.bl, r.tl)]
        return []

    path = folder/f"paths-{n}.jsonl.gz"
    count = chromatic = 0
    encode = json.JSONEncoder(separators=(",", ":"), default=list).encode
    with gzip.open(path, "xt", encoding="utf8", compresslevel=2) as stream:
        for obj in page.get_cdrawings():
            if count % 2048 == 0:
                config.check_cancelled()
            rgb = obj.get("color") or obj.get("fill") or ()
            if not rgb or min(rgb) > .94:
                continue
            width = obj.get("width") or 1
            colored = len(rgb) == 3 and max(rgb)-min(rgb) > .16
            stream.write(encode({k: obj.get(k) for k in ("seqno", "items", "color", "fill", "width", "layer")})+"\n")
            count += 1
            chromatic += int(colored)
            for part in obj["items"]:
                points = stroke(part)
                if points:
                    for pen in pens[:1+int(colored)]:
                        pen.line(points, fill=255, width=max(2, min(100, round(width*sx)+2)))
    views = {}
    for key, mask in (("paths", ink), ("colored", color)):
        if mask.getbbox():
            name = f"{key}-{n}.png"
            with Image.composite(image, gray, mask) as layer:
                layer.save(folder/name)
            views[key] = "evidence/"+name
    # Original embedded pixels without the PDF pen overlays, when resolvable.
    slides = Image.new("RGB", size, "white")
    images = 0
    stamps = {}
    for annot in page.annots(types=[pymupdf.PDF_ANNOT_STAMP]):
        if annot.rect.get_area() >= page.rect.get_area()*.004:
            stamps[tuple(round(v) for v in annot.rect)] = annot.xref
    for info in page.get_image_info(xrefs=True):
        rect = (pymupdf.Rect(info["bbox"])*rot)
        ratio = rect.get_area()/page.rect.get_area()
        ref = info.get("xref")
        if not .004 <= ratio < .85 or info["width"]*info["height"] > 16_000_000:
            continue
        a, b, c, d, *_ = info["transform"]
        if b or c or a <= 0 or d <= 0 or page.rotation or not page.rect.intersects(rect):
            continue
        x, y, r, v = point((rect.x0, rect.y0))+point((rect.x1, rect.y1))
        if not (0 < r-x <= 2*size[0] and 0 < v-y <= 2*size[1]):
            continue
        try:
            if ref:
                pix = pymupdf.Pixmap(page.parent, ref)
            else:
                stamp = stamps.get(tuple(round(v) for v in info["bbox"]))
                if not stamp:
                    continue
                pix = page.load_annot(stamp).get_pixmap(matrix=pymupdf.Matrix(sx, sy), alpha=False)
            if not pix.colorspace:
                continue
            if pix.colorspace.n != 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            with Image.frombytes("RGBA" if pix.alpha else "RGB", (pix.width,pix.height), pix.samples) as im:
                slides.paste(im.resize((r-x, v-y)), (x,y))
            images += 1
        except (ValueError, RuntimeError):
            continue
    if images:
        name = f"images-{n}.png"
        slides.save(folder/name)
        views["images"] = "evidence/"+name
    return {"path_count": count, "colored_paths": chromatic, "views": views, "images": images,
            "commands": "evidence/"+path.name, "order": "PDF draw sequence, not capture timestamps",
            "rotation": page.rotation, "cropbox": list(page.cropbox),
            "embedded_regions": [item["bbox"] for item in regions if item.get("kind") == "embedded image"]}


def structure(image):
    """Scale-independent visual hints, including bars with ink on both sides."""
    im = image.copy()
    im.thumbnail((1000, 350))
    mask = ink_mask(im)
    h, w = mask.shape
    lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, max(12, w//18)), np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(lines)
    bars = []
    for x, y, width, height, _ in components[1:]:
        margin = max(3, h//12)
        if height*5 > width or y < margin or y+height+margin > h:
            continue
        above = mask[max(0, y-h//2):y-1, x:x+width]
        below = mask[y+height+1:y+height+h//2, x:x+width]
        if np.any(above) and np.any(below):
            bars.append([round(float((x+width/2)/w), 2), round(float(y/h), 2)])
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return {"bars": [], "ink": False}
    _, _, boxes, _ = cv2.connectedComponentsWithStats(mask)
    letters = [(x,y,a,b) for x,y,a,b,area in boxes[1:] if area >= 5 and a < .4*w]
    base = float(np.median([y+b for _,y,_,b in letters])) if letters else h/2
    typical = float(np.median([b for _,_,_,b in letters])) if letters else h/2
    upper = sum(int(y+b < base-.5*typical and b < typical) for _,y,_,b in letters)
    lower = sum(int(y > base-.25*typical and b < typical) for _,y,_,b in letters)
    return {"bars": bars, "ink": True, "raised_components": upper, "lowered_components": lower,
            "baseline": round(base/h, 2), "components": len(letters)}


def signature(expr):
    return dict(fractions=len(re.findall(r"\\(?:d|t)?frac\b", expr)), superscripts=expr.count("^"),
                subscripts=expr.count("_"), integrals=sum(len(s)-3 for s in re.findall(r"\\i+nt", expr)),
                parentheses=[expr.count("("), expr.count(")")], equalities=expr.count("="))


def cached_layers(page, image, regions, folder, n, root, source_hash, snapshot):
    """Reuse only verified auxiliary visualizations, never the source or publication PDF."""
    import hashlib
    import shutil
    import tempfile
    import pymupdf
    import PIL
    from pathlib import Path
    from .localvault_utils import compute_content_hash

    snapshot_hash = compute_content_hash(snapshot)
    code_hash = compute_content_hash(Path(__file__))
    if not source_hash or not code_hash or not snapshot_hash:
        return layers(page, image, regions, folder, n)
    key = hashlib.sha256(json.dumps([source_hash, n, snapshot_hash, code_hash, PIL.__version__,
                                     pymupdf.VersionBind, [r["bbox"] for r in regions
                                     if r.get("kind") == "embedded image"]], sort_keys=True).encode()).hexdigest()
    cache = root / "review-layers" / key
    folder.mkdir(exist_ok=True, parents=True)
    names = {f"{kind}-{n}.png" for kind in ("paths", "colored", "images")} | {f"paths-{n}.jsonl.gz"}
    if cache.is_dir():
        try:
            data = json.loads((cache/"manifest.json").read_text("utf8"))
            info, files = data["info"], data["files"]
            paths = [info["commands"], *info["views"].values()]
            valid = (data["key"] == key and isinstance(files, dict) and set(files) <= names
                     and set(paths) == {"evidence/"+name for name in files}
                     and info["commands"] == f"evidence/paths-{n}.jsonl.gz")
            if valid and all(compute_content_hash(cache/name)==digest and digest for name,digest in files.items()):
                for name, digest in files.items():
                    with (cache/name).open("rb") as source, (folder/name).open("xb") as dest:
                        shutil.copyfileobj(source, dest)
                    if compute_content_hash(folder/name) != digest:
                        raise RuntimeError("Evidence cache changed during copy. Retry export.")
                return info
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Regenerate into this private staging area only if no copy started.
            if any((folder/name).exists() for name in names):
                raise
    info = layers(page, image, regions, folder, n)
    if not cache.exists():
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=cache.parent) as temp:
                target = Path(temp)/"layers"
                target.mkdir()
                files = {}
                for name in sorted(names):
                    if (folder/name).is_file():
                        shutil.copyfile(folder/name,target/name)
                        files[name] = compute_content_hash(folder/name)
                (target/"manifest.json").write_text(json.dumps(dict(key=key, info=info, files=files)),encoding="utf8")
                if not cache.exists():
                    target.rename(cache)
        except OSError as exc:
            print(f"Layer cache unavailable. Export retained its evidence: {exc}", flush=True)
    return info
