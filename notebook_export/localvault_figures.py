"""Coordinate transforms, diagram localization, crop validation, and asset export.

Canonical coordinate system (`LV_COORD_SYSTEM`):
    `[x0, y0, x1, y1]` in normalized `0..1000` units with a top-left origin on
    the *displayed* PDF page (CropBox after applying clockwise page rotation
    in `{0, 90, 180, 270}`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import ctypes
import hashlib
import json
from math import ceil, floor, isfinite
from pathlib import Path
import re
from typing import Any, Callable, Iterable, Optional, Sequence

import numpy as np
from PIL import Image
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

try:
    import cv2
except ImportError:  # pragma: no cover - repo .venv fallback when cv2 absent
    cv2 = None

try:
    from scipy.ndimage import binary_dilation, label as nd_label
except ImportError:  # pragma: no cover
    binary_dilation = None
    nd_label = None


COORD_SYSTEM = "normalized_1000_top_left_displayed"
NormBox = tuple[float, float, float, float]

_FIGURE_COMMENT_RE = re.compile(
    r"<!--\s*lv-figure\s*:\s*(\{.*?\})\s*-->",
    re.DOTALL | re.IGNORECASE,
)
_FIGURE_URI_RE = re.compile(
    r"!\[([^\]\n]*)\]\(lv-fig://(\d+)/([^)?\n]+)(?:\?([^)\n]*))?\)"
)
_DRAWING_RE = re.compile(r"!\[([^\]\n]+)\](?:\(([^)\n]*)\))?")
_DRAWING_LABEL_RE = re.compile(
    r"^(logo|icon|photo|illustration|screenshot|map|signature|seal|code|drawing|image|"
    r"diagram|graph|plot|chart|figure|sketch|schematic|circuit|fbd)\s*:\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_MERMAID_RE = re.compile(r"^```mermaid[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)
_CAPTION_PREFIX_RE = re.compile(r"^(?:fig(?:ure)?\.?\s*\d+[a-z0-9.\-]*|table\s+\d+)", re.IGNORECASE)


@dataclass(frozen=True)
class FigureMarker:
    """Structured inline diagram request parsed from OCR or digital extraction."""

    page: int
    caption: str
    kind: str = "drawing"
    bbox: Optional[NormBox] = None
    y_hint: float = 500.0
    source_span: tuple[int, int] = (0, 0)
    marker_id: str = ""
    confidence: float = 0.0
    uncertain: bool = False
    has_explicit_box: bool = False
    raw_text: str = ""
    is_mermaid: bool = False
    confidence_status: str = "valid"  # "valid" | "defaulted" | "unknown"
    warnings: tuple[str, ...] = ()


@dataclass
class ResolvedFigure:
    """Validated figure asset (inline crop, vector PDF clip, or full-page fallback)."""

    figure_id: str
    page: int
    caption: str
    kind: str
    bbox: Optional[NormBox]
    asset_rel: str
    asset_type: str  # "pdf_clip" | "png_crop" | "full_page_fallback"
    confidence: float
    uncertain: bool
    coord_system: str = COORD_SYSTEM
    page_rotation: int = 0
    padding_norm: tuple[float, float] = (0.0, 0.0)
    fallback_rel: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    source: str = "deterministic"  # "marker" | "digital" | "deterministic" | "vision_fallback" | "fallback"

    link_only: bool = False
    context_rel: Optional[str] = None
    display_caption: Optional[str] = None
    caption_label: Optional[str] = None
    appendix_caption: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if data["bbox"] is not None:
            data["bbox"] = [round(float(v), 2) for v in data["bbox"]]
        return data


def validate_norm_box(box: Sequence[Any], *, min_span: float = 4.0) -> NormBox:
    """Validate `[x0, y0, x1, y1]` in top-left `0..1000` displayed coordinates."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ValueError(f"Expected 4 coordinates, got {box!r}")
    coords = []
    for val in box:
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not isfinite(float(val)):
            raise ValueError(f"Invalid coordinate value: {val!r}")
        coords.append(float(val))
    x0, y0, x1, y1 = coords
    if not (0.0 <= x0 < x1 <= 1000.0 and 0.0 <= y0 < y1 <= 1000.0):
        raise ValueError(f"Bounding box outside [0, 1000] page bounds: {coords}")
    if (x1 - x0) < min_span or (y1 - y0) < min_span:
        raise ValueError(f"Bounding box smaller than minimum span {min_span}: {coords}")
    return (x0, y0, x1, y1)


def pad_norm_box(box: NormBox, pad_x: float = 12.0, pad_y: float = 12.0) -> NormBox:
    """Clamp padding strictly inside `[0, 1000]` displayed coordinates."""
    x0, y0, x1, y1 = validate_norm_box(box, min_span=1.0)
    return (
        max(0.0, x0 - max(0.0, float(pad_x))),
        max(0.0, y0 - max(0.0, float(pad_y))),
        min(1000.0, x1 + max(0.0, float(pad_x))),
        min(1000.0, y1 + max(0.0, float(pad_y))),
    )


def norm_to_pixel_box(
    box: NormBox,
    width_px: int,
    height_px: int,
    padding_norm: tuple[float, float] = (0.0, 0.0),
) -> tuple[int, int, int, int]:
    """Convert normalized `0..1000` box to clamped integer pixel coordinates."""
    if width_px <= 0 or height_px <= 0:
        raise ValueError(f"Invalid image dimensions: {(width_px, height_px)}")
    x0, y0, x1, y1 = pad_norm_box(box, padding_norm[0], padding_norm[1])
    px0 = max(0, min(width_px - 1, floor(x0 * width_px / 1000.0)))
    py0 = max(0, min(height_px - 1, floor(y0 * height_px / 1000.0)))
    px1 = max(px0 + 1, min(width_px, ceil(x1 * width_px / 1000.0)))
    py1 = max(py0 + 1, min(height_px, ceil(y1 * height_px / 1000.0)))
    return (px0, py0, px1, py1)


def pixel_to_norm_box(px_box: Sequence[float], width_px: int, height_px: int) -> NormBox:
    """Convert pixel `(x0, y0, x1, y1)` box to normalized `0..1000` coordinates."""
    if width_px <= 0 or height_px <= 0:
        raise ValueError(f"Invalid image dimensions: {(width_px, height_px)}")
    x0, y0, x1, y1 = px_box
    norm = (
        max(0.0, min(1000.0, float(x0) * 1000.0 / width_px)),
        max(0.0, min(1000.0, float(y0) * 1000.0 / height_px)),
        max(0.0, min(1000.0, float(x1) * 1000.0 / width_px)),
        max(0.0, min(1000.0, float(y1) * 1000.0 / height_px)),
    )
    return validate_norm_box(norm, min_span=0.5)


def page_cropbox(page: pdfium.PdfPage) -> tuple[float, float, float, float]:
    """Return unrotated PDF CropBox `(left, bottom, right, top)` with MediaBox fallback."""
    box = page.get_cropbox()
    if not box or box[0] >= box[2] or box[1] >= box[3]:
        box = page.get_mediabox()
    if not box or box[0] >= box[2] or box[1] >= box[3]:
        w, h = page.get_size()
        return (0.0, 0.0, float(w), float(h))
    return tuple(float(v) for v in box)  # type: ignore[return-value]


def pdf_rect_to_norm(
    rect_lbrt: Sequence[float],
    cropbox_lbrt: Sequence[float],
    rotation: int = 0,
) -> Optional[NormBox]:
    """Map unrotated bottom-left PDF points `(l, b, r, t)` to displayed `0..1000` top-left."""
    l, b, r, t = (float(v) for v in rect_lbrt)
    cb_l, cb_b, cb_r, cb_t = (float(v) for v in cropbox_lbrt)
    cb_w = cb_r - cb_l
    cb_h = cb_t - cb_b
    if cb_w <= 0 or cb_h <= 0 or l >= r or b >= t:
        return None
    # Clamp to visible CropBox first so off-page graphics don't distort figure bounds.
    cl = max(cb_l, min(cb_r, l))
    cr = max(cb_l, min(cb_r, r))
    cb = max(cb_b, min(cb_t, b))
    ct = max(cb_b, min(cb_t, t))
    if cl >= cr or cb >= ct:
        return None
    u0, u1 = (cl - cb_l) / cb_w, (cr - cb_l) / cb_w
    v0, v1 = (cb - cb_b) / cb_h, (ct - cb_b) / cb_h
    rot = int(rotation) % 360
    if rot == 0:
        dx0, dx1, dy0, dy1 = u0, u1, 1.0 - v1, 1.0 - v0
    elif rot == 90:
        dx0, dx1, dy0, dy1 = v0, v1, u0, u1
    elif rot == 180:
        dx0, dx1, dy0, dy1 = 1.0 - u1, 1.0 - u0, v0, v1
    elif rot == 270:
        dx0, dx1, dy0, dy1 = 1.0 - v1, 1.0 - v0, 1.0 - u1, 1.0 - u0
    else:
        raise ValueError(f"Unsupported PDF page rotation: {rotation}")
    return (
        max(0.0, min(1000.0, dx0 * 1000.0)),
        max(0.0, min(1000.0, dy0 * 1000.0)),
        max(0.0, min(1000.0, dx1 * 1000.0)),
        max(0.0, min(1000.0, dy1 * 1000.0)),
    )


def norm_to_pdf_rect(
    box: NormBox,
    cropbox_lbrt: Sequence[float],
    rotation: int = 0,
    padding_norm: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float, float, float]:
    """Map displayed `0..1000` top-left coords to unrotated PDF CropBox `(l, b, r, t)`."""
    x0, y0, x1, y1 = pad_norm_box(box, padding_norm[0], padding_norm[1])
    dx0, dy0, dx1, dy1 = x0 / 1000.0, y0 / 1000.0, x1 / 1000.0, y1 / 1000.0
    cb_l, cb_b, cb_r, cb_t = (float(v) for v in cropbox_lbrt)
    cb_w = cb_r - cb_l
    cb_h = cb_t - cb_b
    rot = int(rotation) % 360
    if rot == 0:
        u0, u1, v0, v1 = dx0, dx1, 1.0 - dy1, 1.0 - dy0
    elif rot == 90:
        u0, u1, v0, v1 = dy0, dy1, dx0, dx1
    elif rot == 180:
        u0, u1, v0, v1 = 1.0 - dx1, 1.0 - dx0, dy0, dy1
    elif rot == 270:
        u0, u1, v0, v1 = 1.0 - dy1, 1.0 - dy0, 1.0 - dx1, 1.0 - dx0
    else:
        raise ValueError(f"Unsupported PDF page rotation: {rotation}")
    return (
        cb_l + u0 * cb_w,
        cb_b + v0 * cb_h,
        cb_l + u1 * cb_w,
        cb_b + v1 * cb_h,
    )


def format_figure_marker(
    page: int,
    bbox: NormBox,
    caption: str,
    *,
    kind: str = "drawing",
    figure_id: Optional[str] = None,
    confidence: Optional[float] = None,
    uncertain: bool = False,
) -> str:
    """Serialize a canonical structured inline figure marker + compatible image line."""
    x0, y0, x1, y1 = validate_norm_box(bbox, min_span=1.0)
    payload: dict[str, Any] = {
        "page": int(page),
        "bbox": [round(x0), round(y0), round(x1), round(y1)],
        "kind": kind,
        "caption": caption,
        "coords": COORD_SYSTEM,
    }
    if figure_id:
        payload["id"] = figure_id
    if confidence is not None:
        if type(confidence) not in (int, float) or not isfinite(confidence) or not (0.0 <= float(confidence) <= 1.0):
            raise ValueError(f"Invalid optional figure confidence: {confidence!r}")
        payload["confidence"] = round(float(confidence), 3)
    if uncertain:
        payload["uncertain"] = True
    clean_cap = " ".join(caption.split())
    return (
        f"<!-- lv-figure: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))} -->\n"
        f"![{kind}: {clean_cap}]"
    )


def _line_y_hint(text: str, char_pos: int) -> float:
    total = max(1, len(text.splitlines()))
    line_idx = text[:char_pos].count("\n")
    return max(25.0, min(975.0, (line_idx + 0.5) * 1000.0 / total))


def extract_figure_markers(markdown: str, default_page: int) -> list[FigureMarker]:
    """Parse structured figure markers, URI markers, drawings, and Mermaid blocks in order."""
    candidates: list[FigureMarker] = []
    consumed_spans: list[tuple[int, int]] = []

    def overlaps_consumed(start: int, end: int) -> bool:
        return any(a <= start < b or a < end <= b for a, b in consumed_spans)

    for m in _FIGURE_COMMENT_RE.finditer(markdown):
        raw_json = m.group(1)
        span_start, span_end = m.start(), m.end()
        marker_warnings: list[str] = []
        uncertain = False
        json_ok = True
        try:
            data = json.loads(raw_json)
            if not isinstance(data, dict):
                raise ValueError("expected JSON object")
        except ValueError as exc:
            data = {}
            json_ok = False
            uncertain = True
            marker_warnings.append(f"Malformed lv-figure metadata JSON ({exc}); treating marker as uncertain.")
        bbox = None
        has_box = False
        if json_ok and "bbox" in data:
            try:
                bbox = validate_norm_box(data["bbox"])
                has_box = True
            except ValueError:
                bbox = None
                uncertain = True
                marker_warnings.append("Invalid explicit bounding box; treating marker as uncertain.")
        if json_ok and "confidence" in data:
            raw_conf = data["confidence"]
            if type(raw_conf) in (float, int) and isfinite(raw_conf) and 0 <= raw_conf <= 1:
                confidence = float(raw_conf)
                confidence_status = "valid"
            else:
                confidence, has_box, bbox = 0.0, True, None
                confidence_status = "unknown"
                uncertain = True
                marker_warnings.append(
                    f"Malformed optional figure confidence ({raw_conf!r}); treating as unknown and uncertain."
                )
        elif json_ok:
            confidence = 0.9 if has_box else 0.0
            confidence_status = "defaulted"
        else:
            confidence = 0.0
            confidence_status = "unknown"
            uncertain = True
        page_num = data.get("page", default_page) if isinstance(data, dict) else default_page
        if type(page_num) is not int or page_num < 1:
            page_num = default_page
        kind = str(data.get("kind") or "drawing") if isinstance(data, dict) else "drawing"
        caption = str(data.get("caption") or "") if isinstance(data, dict) else ""
        # Consume an immediately following ![label: ...] line if it belongs to this marker.
        tail = markdown[span_end:]
        img_m = re.match(r"[ \t]*\r?\n?[ \t]*!\[([^\]\n]+)\](?:\([^)\n]*\))?", tail)
        if img_m:
            span_end += img_m.end()
            if not caption:
                lm = _DRAWING_LABEL_RE.match(img_m.group(1).strip())
                caption = (lm.group(2) if lm else img_m.group(1)).strip()
                if lm:
                    kind = lm.group(1).lower()
        consumed_spans.append((span_start, span_end))
        candidates.append(
            FigureMarker(
                page=page_num,
                caption=caption or f"Diagram on source page {page_num}",
                kind=kind,
                bbox=bbox,
                y_hint=_line_y_hint(markdown, span_start),
                source_span=(span_start, span_end),
                marker_id=str(data.get("id") or "") if isinstance(data, dict) else "",
                confidence=float(confidence),
                uncertain=uncertain or (bool(data.get("uncertain", False)) if isinstance(data, dict) else False),
                has_explicit_box=has_box or (isinstance(data, dict) and "bbox" in data),
                raw_text=markdown[span_start:span_end],
                confidence_status=confidence_status,
                warnings=tuple(marker_warnings),
            )
        )

    for m in _FIGURE_URI_RE.finditer(markdown):
        if overlaps_consumed(m.start(), m.end()):
            continue
        page_num = int(m.group(2))
        parts = [p.strip() for p in m.group(3).split(",")]
        bbox = None
        try:
            bbox = validate_norm_box([float(p) for p in parts])
        except ValueError:
            bbox = None
        raw_cap = m.group(1).strip()
        lm = _DRAWING_LABEL_RE.match(raw_cap)
        kind = lm.group(1).lower() if lm else "drawing"
        caption = (lm.group(2) if lm else raw_cap).strip()
        consumed_spans.append((m.start(), m.end()))
        candidates.append(
            FigureMarker(
                page=page_num,
                caption=caption or f"Diagram on source page {page_num}",
                kind=kind,
                bbox=bbox,
                y_hint=_line_y_hint(markdown, m.start()),
                source_span=(m.start(), m.end()),
                confidence=0.9 if bbox is not None else 0.0,
                uncertain=(bbox is None),
                has_explicit_box=True,
                raw_text=m.group(0),
            )
        )

    for m in _DRAWING_RE.finditer(markdown):
        if overlaps_consumed(m.start(), m.end()):
            continue
        target = (m.group(2) or "").strip()
        if target and not target.startswith("lv-fig://"):
            # Skip already-resolved local image links unless plain description.
            continue
        raw_cap = m.group(1).strip()
        lm = _DRAWING_LABEL_RE.match(raw_cap)
        if not lm:
            continue
        kind = lm.group(1).lower()
        caption = lm.group(2).strip() or raw_cap
        # Small inline icons (e.g. Video icon in textbook margins) do not need full figures.
        if kind == "icon" and len(caption) <= 20:
            continue
        consumed_spans.append((m.start(), m.end()))
        candidates.append(
            FigureMarker(
                page=default_page,
                caption=caption,
                kind=kind,
                bbox=None,
                y_hint=_line_y_hint(markdown, m.start()),
                source_span=(m.start(), m.end()),
                raw_text=m.group(0),
            )
        )

    for m in _MERMAID_RE.finditer(markdown):
        if overlaps_consumed(m.start(), m.end()):
            continue
        consumed_spans.append((m.start(), m.end()))
        candidates.append(
            FigureMarker(
                page=default_page,
                caption=f"Diagram on source page {default_page}",
                kind="diagram",
                bbox=None,
                y_hint=_line_y_hint(markdown, m.start()),
                source_span=(m.start(), m.end()),
                raw_text=m.group(0),
                is_mermaid=True,
            )
        )

    candidates.sort(key=lambda item: item.source_span[0])
    return candidates


def _ink_mask(image: Image.Image, *, suppress_grid: bool = True) -> np.ndarray:
    """Return boolean ink foreground mask `(H, W)` with faint ruled/grid lines suppressed."""
    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    h, w = gray.shape
    if cv2 is not None:
        # Local adaptive threshold handles scanned shadows and pencil strokes evenly.
        block = max(15, (min(h, w) // 40) | 1)
        mask = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, 14
        ) > 0
        # Also include genuinely dark absolute pixels (filled regions / thick bars).
        mask |= gray < 150
    else:
        mask = gray < 185

    if suppress_grid and min(h, w) >= 120:
        # Suppress faint periodic page-grid or ruled notebook lines without erasing dark ink.
        # Medians are needed only for rows and columns passing the coverage
        # threshold. Evaluate both against the unmodified mask.
        faint_rows = mask.mean(axis=1) > .55
        faint_cols = mask.mean(axis=0) > .55
        if faint_rows.any():
            faint_rows[faint_rows] = np.median(gray[faint_rows], axis=1) > 155
        if faint_cols.any():
            faint_cols[faint_cols] = np.median(gray[:, faint_cols], axis=0) > 155
        if faint_rows.any():
            mask[faint_rows, :] &= gray[faint_rows, :] < 115
        if faint_cols.any():
            mask[:, faint_cols] &= gray[:, faint_cols] < 115
    return mask


def validate_and_refine_crop(
    image: Image.Image,
    bbox: Sequence[Any],
    *,
    base_pad_norm: float = 12.0,
    max_pad_norm: float = 28.0,
    min_ink_ratio: float = 0.002,
    max_area_ratio: float = 0.90,
    _mask=None,
) -> tuple[Optional[NormBox], tuple[float, float], bool, list[str]]:
    """Validate crop coordinates against source pixels, safely expanding clipped edges."""
    warnings: list[str] = []
    try:
        clean = validate_norm_box(bbox, min_span=12.0)
    except ValueError as exc:
        return None, (0.0, 0.0), True, [f"Invalid figure bounds: {exc}"]

    area_ratio = ((clean[2] - clean[0]) * (clean[3] - clean[1])) / 1_000_000.0
    if area_ratio > max_area_ratio:
        warnings.append("Figure crop covers almost the entire page; flagged for review.")
        return clean, (0.0, 0.0), True, warnings

    mask = _ink_mask(image, suppress_grid=True) if _mask is None else _mask
    h, w = mask.shape
    cx0, cy0, cx1, cy1 = clean

    def _border_means(box_n: NormBox) -> tuple[float, float, float, float, float, float, float, float]:
        px0, py0, px1, py1 = norm_to_pixel_box(box_n, w, h)
        sub = mask[py0:py1, px0:px1]
        if sub.size == 0:
            return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        band = max(2, min(5, min(sub.shape) // 12))

        def _strip_stats(strip: np.ndarray, axis_proj: int) -> tuple[float, float]:
            mean_v = float(strip.mean())
            prof = strip.mean(axis=axis_proj).astype(np.float32)
            win = min(len(prof), max(24, len(prof) // 6))
            if win <= 1:
                return mean_v, mean_v
            csum = np.cumsum(np.insert(prof, 0, 0.0))
            peak_v = float(((csum[win:] - csum[:-win]) / win).max())
            return mean_v, peak_v

        ml, pl = _strip_stats(sub[:, :band], 1) if box_n[0] > 1.0 else (0.0, 0.0)
        mr, pr = _strip_stats(sub[:, -band:], 1) if box_n[2] < 999.0 else (0.0, 0.0)
        mt, pt = _strip_stats(sub[:band, :], 0) if box_n[1] > 1.0 else (0.0, 0.0)
        mb, pb = _strip_stats(sub[-band:, :], 0) if box_n[3] < 999.0 else (0.0, 0.0)
        return ml, mr, mt, mb, pl, pr, pt, pb

    u_l, u_r, u_t, u_b, _, _, _, _ = _border_means(clean)
    step = 4.0

    def _tune_edge(val: float, u_mean: float, is_min: bool, edge_idx: int, make_box: Callable[[float], NormBox]) -> tuple[float, float, bool]:
        if u_mean > 0.035:
            # Unpadded edge clips ink: cautiously expand outward until whitespace clears.
            pad = 0.0
            cur = val
            while pad < max_pad_norm:
                pad += step
                cand = max(0.0, val - pad) if is_min else min(1000.0, val + pad)
                b = make_box(cand)
                stats = _border_means(b)
                cur = cand
                if stats[edge_idx] <= 0.025:
                    return cur, pad, False
            return cur, pad, True
        # Unpadded edge is clean: apply whitespace padding, backing off if it touches nearby prose/math.
        for cand_pad in (base_pad_norm, min(6.0, base_pad_norm), min(3.0, base_pad_norm), 0.0):
            cand = max(0.0, val - cand_pad) if is_min else min(1000.0, val + cand_pad)
            b = make_box(cand)
            stats = _border_means(b)
            if cand_pad == 0.0 or (stats[edge_idx] <= 0.014 and stats[edge_idx + 4] <= 0.048):
                return cand, cand_pad, False
        return val, 0.0, False

    x0, pad_l, clip_l = _tune_edge(cx0, u_l, True, 0, lambda v: (v, cy0, cx1, cy1))
    x1, pad_r, clip_r = _tune_edge(cx1, u_r, False, 1, lambda v: (x0, cy0, v, cy1))
    y0, pad_t, clip_t = _tune_edge(cy0, u_t, True, 2, lambda v: (x0, v, x1, cy1))
    y1, pad_b, clip_b = _tune_edge(cy1, u_b, False, 3, lambda v: (x0, y0, x1, v))

    px0, py0, px1, py1 = norm_to_pixel_box((x0, y0, x1, y1), w, h)
    sub = mask[py0:py1, px0:px1]
    ink_ratio = float(sub.mean()) if sub.size else 0.0
    if ink_ratio < min_ink_ratio:
        return None, (0.0, 0.0), True, ["Cropped region is nearly blank; preserved full page."]

    b_l, b_r, b_t, b_b, _, _, _, _ = _border_means((x0, y0, x1, y1))
    border_hits = sum([b_l > 0.04, b_r > 0.04, b_t > 0.04, b_b > 0.04])
    unrecovered_clip = any([clip_l and b_l > 0.045, clip_r and b_r > 0.045, clip_t and b_t > 0.045, clip_b and b_b > 0.045])
    uncertain = border_hits >= 2 or unrecovered_clip
    if uncertain:
        warnings.append("Figure crop touches adjacent strokes on border; review recommended.")
    pad_used = (round(max(pad_l, pad_r), 2), round(max(pad_t, pad_b), 2))
    return (x0, y0, x1, y1), pad_used, uncertain, warnings


def _boxes_overlap_or_close(a: NormBox, b: NormBox, gap_x: float, gap_y: float) -> bool:
    return (
        a[0] - gap_x <= b[2]
        and b[0] - gap_x <= a[2]
        and a[1] - gap_y <= b[3]
        and b[1] - gap_y <= a[3]
    )


def _merge_norm_boxes(boxes: Sequence[NormBox]) -> NormBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _cluster_boxes(boxes: Sequence[NormBox], gap_x: float, gap_y: float) -> list[NormBox]:
    if not boxes:
        return []
    n = len(boxes)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        ri = find(i)
        for j in range(i + 1, n):
            rj = find(j)
            if ri != rj and _boxes_overlap_or_close(boxes[i], boxes[j], gap_x, gap_y):
                parent[rj] = ri
                ri = find(i)

    groups: dict[int, list[NormBox]] = {}
    for i, box in enumerate(boxes):
        groups.setdefault(find(i), []).append(box)
    return [_merge_norm_boxes(g) for g in groups.values()]


def _iter_pdf_objects_recursive(
    container: Any,
    crop: Optional[tuple[float, float, float, float]] = None,
    rot: int = 0,
    depth: int = 0,
) -> Iterable[Any]:
    """Yield primitive IMAGE/PATH objects from a PDFium page or giant Form XObjects."""
    if depth > 4:
        return
    for obj in container.get_objects():
        if obj.type in (pdfium_c.FPDF_PAGEOBJ_IMAGE, pdfium_c.FPDF_PAGEOBJ_PATH):
            yield obj
        elif obj.type == pdfium_c.FPDF_PAGEOBJ_FORM:
            # Descend into large/page-spanning Form XObjects so nested figures or full-page
            # scan bitmaps are inspected accurately; keep small self-contained Form diagrams intact.
            descend = depth < 3
            if descend and crop is not None:
                try:
                    norm = pdf_rect_to_norm(obj.get_bounds(), crop, rot)
                except Exception:
                    norm = None
                if norm is not None and (norm[2] - norm[0]) < 780.0 and (norm[3] - norm[1]) < 780.0:
                    yield obj
                    continue
            try:
                has_sub = any(True for _ in obj.get_objects())
            except Exception:
                has_sub = False
            if has_sub and depth < 4:
                yield from _iter_pdf_objects_recursive(obj, crop=crop, rot=rot, depth=depth + 1)
            else:
                yield obj


def _path_draw_info(obj: Any) -> tuple[bool, tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Return `(is_visible, fill_rgba, stroke_rgba)` for a PDFium PATH object."""
    fill_mode = ctypes.c_int(0)
    stroke = ctypes.c_int(0)
    r, g, b, a = ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(255)
    sr, sg, sb, sa = ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(255)
    try:
        pdfium_c.FPDFPath_GetDrawMode(obj, ctypes.byref(fill_mode), ctypes.byref(stroke))
        pdfium_c.FPDFPageObj_GetFillColor(obj, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a))
        pdfium_c.FPDFPageObj_GetStrokeColor(obj, ctypes.byref(sr), ctypes.byref(sg), ctypes.byref(sb), ctypes.byref(sa))
    except Exception:
        return True, (0, 0, 0, 255), (0, 0, 0, 255)

    has_fill = fill_mode.value != 0 and a.value > 0
    has_stroke = bool(stroke.value) and sa.value > 0
    if not has_fill and not has_stroke:
        return False, (r.value, g.value, b.value, a.value), (sr.value, sg.value, sb.value, sa.value)
    # Ignore unstroked white/near-white background cover boxes that glue adjacent figures together.
    is_white_fill = r.value >= 245 and g.value >= 245 and b.value >= 245
    if not has_stroke and is_white_fill:
        return False, (r.value, g.value, b.value, a.value), (sr.value, sg.value, sb.value, sa.value)
    return True, (r.value, g.value, b.value, a.value), (sr.value, sg.value, sb.value, sa.value)


def is_digital_page(page: pdfium.PdfPage) -> bool:
    """Return True when a PDF page is born-digital (selectable text, not a scan/handwriting)."""
    textpage = page.get_textpage()
    try:
        text = (textpage.get_text_bounded() or "").strip()
    finally:
        textpage.close()
    if len(text) < 12:
        return False

    crop = page_cropbox(page)
    rot = page.get_rotation()
    path_count = 0
    full_page_image = False
    visible_text_objs = 0
    invisible_text_objs = 0
    for obj in _iter_pdf_objects_recursive(page, crop=crop, rot=rot):
        if obj.type == pdfium_c.FPDF_PAGEOBJ_PATH:
            path_count += 1
            if path_count > 2500 or (len(text) < 120 and path_count > 800):
                return False
        elif obj.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            try:
                norm = pdf_rect_to_norm(obj.get_bounds(), crop, rot)
            except Exception:
                norm = None
            if norm and (norm[2] - norm[0]) >= 820.0 and (norm[3] - norm[1]) >= 820.0:
                full_page_image = True

    if full_page_image:
        return False

    # Check whether page text is purely invisible OCR overlay (render mode 3 = invisible).
    try:
        for obj in page.get_objects():
            if obj.type == pdfium_c.FPDF_PAGEOBJ_TEXT:
                if pdfium_c.FPDFTextObj_GetTextRenderMode(obj) == 3:
                    invisible_text_objs += 1
                else:
                    visible_text_objs += 1
        if invisible_text_objs > 0 and visible_text_objs == 0:
            return False
    except Exception:
        pass
    return True


def auto_ocr_reason(page, source_page, *, doc=None):
    """Check native-text sufficiency separately from vector figure eligibility."""
    if not is_digital_page(page):
        return "no reliable native text layer"
    import pymupdf

    try:
        if any(True for _ in source_page.annots(types=[pymupdf.PDF_ANNOT_INK, pymupdf.PDF_ANNOT_STAMP, pymupdf.PDF_ANNOT_FREE_TEXT])):
            return "ink, stamp or free-text annotations alongside text"
        visible = 0
        for span in source_page.get_texttrace():
            chars = span.get("chars", ())
            if not chars:
                continue
            if span["type"] == 3 or span.get("opacity", 1) <= 0:
                return "hidden text mixed with selectable material"
            visible += sum(code > 32 for code, *_ in chars)
        if not visible:
            return "no visible text confirmed"

        # A header or footer over a scan, including tiled bitmap pages.
        # Count placements rather than unique image resource identifiers.
        area = source_page.rect.get_area()
        if not area:
            return "unresolved page bounds"
        coverage = 0
        for image in source_page.get_image_info():
            box = pymupdf.Rect(image["bbox"]) * source_page.rotation_matrix & source_page.rect
            coverage += box.get_area()/area
            if coverage >= .20:
                return "substantial raster content alongside text"

        # Pen exporters can use one complex path or many tiny segments.
        # Exclude ordinary straight table rules. A complex plot can also
        # trigger review, so do not infer that these paths are handwriting.
        marks = 0
        ink_bounds = []
        scale = min(source_page.rect.width, source_page.rect.height)
        for path in source_page.get_cdrawings():
            if path["type"] not in ("s", "fs") or not path.get("stroke_opacity", 1):
                continue
            previous = marks
            for segment in path["items"]:
                if segment[0] == "c":
                    marks += 1
                elif segment[0] == "l":
                    a, b = segment[1:3]
                    dx, dy = abs(a[0]-b[0]), abs(a[1]-b[1])
                    if min(dx,dy) > 0 and max(dx,dy) < .025*scale:
                        marks += 1
            if marks != previous:
                ink_bounds.append(pymupdf.Rect(path["rect"]) * source_page.rotation_matrix)
        if marks >= 12:
            # Do not send a book through OCR for a native, numbered plot.
            # Require the existing figure detector to cover every suspect
            # stroke and a selectable caption immediately below that box.
            targets = []
            if doc is not None:
                words = source_page.get_text("words")
                captions = [pymupdf.Rect(word[:4]) * source_page.rotation_matrix
                            for word, number in zip(words, words[1:])
                            if word[4].strip().lower() in ("figure","fig.")
                            and re.match(r"\d", number[4].strip())]
                for figure in detect_digital_figures(doc, source_page.number+1):
                    rect = pymupdf.Rect(figure["bbox"]) * pymupdf.Matrix(
                        source_page.rect.width/1000, source_page.rect.height/1000)
                    if any(0 <= c.y0-rect.y1 <= 4*c.height for c in captions):
                        targets.append(rect)
            if any(not any(box.contains(ink) for box in targets) for ink in ink_bounds):
                return "possible vector ink alongside text"
    except (RuntimeError, ValueError, KeyError, TypeError, IndexError):
        return "unresolved source geometry"
    return None


def _pdfium_word_boxes(page: pdfium.PdfPage, crop: tuple[float, float, float, float], rot: int) -> list[tuple[NormBox, str]]:
    """Extract word boxes in displayed `0..1000` coordinates via PDFium char-exact Unicode."""
    textpage = page.get_textpage()
    try:
        n_chars = textpage.count_chars()
        if n_chars <= 0:
            return []
        words: list[tuple[NormBox, str]] = []
        buf: list[str] = []
        boxes: list[NormBox] = []
        prev_norm: Optional[NormBox] = None
        for idx in range(n_chars):
            code = pdfium_c.FPDFText_GetUnicode(textpage, idx)
            ch = chr(code) if 0 < code < 0xFFFE else " "
            if ch.isspace():
                if buf and boxes:
                    words.append((_merge_norm_boxes(boxes), "".join(buf)))
                buf.clear()
                boxes.clear()
                prev_norm = None
                continue
            try:
                rect = textpage.get_charbox(idx, loose=False)
            except Exception:
                continue
            norm = pdf_rect_to_norm(rect, crop, rot)
            if norm is None:
                continue
            # Split words if PDFium joins non-adjacent glyphs without an explicit space char.
            if prev_norm is not None:
                same_y = abs(0.5 * (norm[1] + norm[3]) - 0.5 * (prev_norm[1] + prev_norm[3])) <= 12.0
                same_x = abs(0.5 * (norm[0] + norm[2]) - 0.5 * (prev_norm[0] + prev_norm[2])) <= 12.0
                gap_h = max(norm[0] - prev_norm[2], prev_norm[0] - norm[2])
                gap_v = max(norm[1] - prev_norm[3], prev_norm[1] - norm[3])
                if not ((same_y and gap_h <= 14.0) or (same_x and gap_v <= 14.0)):
                    if buf and boxes:
                        words.append((_merge_norm_boxes(boxes), "".join(buf)))
                    buf.clear()
                    boxes.clear()
            buf.append(ch)
            boxes.append(norm)
            prev_norm = norm
        if buf and boxes:
            words.append((_merge_norm_boxes(boxes), "".join(buf)))
        return words
    finally:
        textpage.close()


def _group_words_to_lines(words: Sequence[tuple[NormBox, str]]) -> list[tuple[NormBox, str]]:
    """Group word boxes into single-column horizontal or vertical text lines without gutter bridging."""
    if not words:
        return []

    horiz_words: list[tuple[NormBox, str]] = []
    vert_words: list[tuple[NormBox, str]] = []
    for box, word in words:
        w = box[2] - box[0]
        h = box[3] - box[1]
        if h > 1.8 * max(1.0, w) and len(word) >= 2:
            vert_words.append((box, word))
        else:
            horiz_words.append((box, word))

    result: list[tuple[NormBox, str]] = []

    # Group horizontal words into y-bands first, then sort x0 and split at column gutters.
    horiz_words.sort(key=lambda item: (0.5 * (item[0][1] + item[0][3]), item[0][0]))
    y_bands: list[list[tuple[NormBox, str]]] = []
    band_cys: list[float] = []
    band_hs: list[float] = []
    for box, word in horiz_words:
        cy = 0.5 * (box[1] + box[3])
        wh = box[3] - box[1]
        placed = False
        for bi in range(len(y_bands) - 1, -1, -1):
            tol = max(6.0, 0.55 * max(band_hs[bi], wh))
            if abs(cy - band_cys[bi]) <= tol:
                y_bands[bi].append((box, word))
                n = len(y_bands[bi])
                band_cys[bi] = (band_cys[bi] * (n - 1) + cy) / n
                band_hs[bi] = max(band_hs[bi], wh)
                placed = True
                break
            if cy - band_cys[bi] > 28.0:
                break
        if not placed:
            y_bands.append([(box, word)])
            band_cys.append(cy)
            band_hs.append(wh)

    for band in y_bands:
        band.sort(key=lambda item: item[0][0])
        seg: list[tuple[NormBox, str]] = [band[0]]
        for box, word in band[1:]:
            prev_box = seg[-1][0]
            avg_h = max(6.0, 0.5 * ((prev_box[3] - prev_box[1]) + (box[3] - box[1])))
            gap_x = box[0] - prev_box[2]
            if -12.0 <= gap_x <= max(18.0, 1.5 * avg_h):
                seg.append((box, word))
            else:
                result.append((_merge_norm_boxes([b for b, _ in seg]), " ".join(w for _, w in seg)))
                seg = [(box, word)]
        result.append((_merge_norm_boxes([b for b, _ in seg]), " ".join(w for _, w in seg)))

    # Group vertical/rotated words along shared x-center.
    if vert_words:
        vert_words.sort(key=lambda item: (0.5 * (item[0][0] + item[0][2]), item[0][1]))
        x_bands: list[list[tuple[NormBox, str]]] = []
        for box, word in vert_words:
            cx = 0.5 * (box[0] + box[2])
            if x_bands:
                prev = _merge_norm_boxes([b for b, _ in x_bands[-1]])
                prev_cx = 0.5 * (prev[0] + prev[2])
                gap_y = box[1] - prev[3]
                if abs(cx - prev_cx) <= 12.0 and -10.0 <= gap_y <= 32.0:
                    x_bands[-1].append((box, word))
                    continue
            x_bands.append([(box, word)])
        for grp in x_bands:
            # Reading bottom-to-top rotated labels puts top-most word last in text order; keep readable order.
            grp_sorted = sorted(grp, key=lambda item: -item[0][1]) if len(grp) > 1 else grp
            result.append((_merge_norm_boxes([b for b, _ in grp]), " ".join(w for _, w in grp_sorted)))

    return result


def _rotate_norm_box(box: NormBox, rotation: int) -> NormBox:
    """Rotate an unrotated `0..1000` top-left box clockwise by `{0, 90, 180, 270}`."""
    x0, y0, x1, y1 = box
    rot = int(rotation) % 360
    if rot == 0:
        return (x0, y0, x1, y1)
    if rot == 90:
        return (1000.0 - y1, x0, 1000.0 - y0, x1)
    if rot == 180:
        return (1000.0 - x1, 1000.0 - y1, 1000.0 - x0, 1000.0 - y0)
    if rot == 270:
        return (y0, 1000.0 - x1, y1, 1000.0 - x0)
    raise ValueError(f"Unsupported PDF page rotation: {rotation}")


def _caption_near_cluster(lbox: NormBox, ref: NormBox, rot: int) -> bool:
    """Check whether `lbox` sits directly below a figure in the page's reading orientation."""
    r = int(rot) % 360
    horiz_ov = min(lbox[2], ref[2]) - max(lbox[0], ref[0])
    vert_ov = min(lbox[3], ref[3]) - max(lbox[1], ref[1])
    if r == 0:
        return horiz_ov >= 30.0 and -10.0 <= lbox[1] - ref[3] <= 55.0
    if r == 90:
        return vert_ov >= 30.0 and -10.0 <= ref[0] - lbox[2] <= 55.0
    if r == 180:
        return horiz_ov >= 30.0 and -10.0 <= ref[1] - lbox[3] <= 55.0
    if r == 270:
        return vert_ov >= 30.0 and -10.0 <= lbox[0] - ref[2] <= 55.0
    return False


def _cluster_digital_primitives(
    prims: Sequence[tuple[NormBox, str]],
    frame_boxes: Sequence[NormBox],
) -> list[NormBox]:
    """Cluster digital graphic primitives without merging across distinct outer figure frames."""
    if not prims:
        return []
    boxes = [b for b, _ in prims]
    n = len(boxes)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def enclosing_frame(box: NormBox) -> int:
        for fi, fb in enumerate(frame_boxes):
            if fb[0] - 2.0 <= box[0] and box[2] <= fb[2] + 2.0 and fb[1] - 2.0 <= box[1] and box[3] <= fb[3] + 2.0:
                return fi
        return -1

    frame_ids = [enclosing_frame(b) for b in boxes]
    for i in range(n):
        ri = find(i)
        for j in range(i + 1, n):
            rj = find(j)
            if ri == rj:
                continue
            # Never merge primitives belonging to two distinct enclosing figure frame borders.
            if frame_ids[i] != -1 and frame_ids[j] != -1 and frame_ids[i] != frame_ids[j]:
                continue
            if _boxes_overlap_or_close(boxes[i], boxes[j], gap_x=14.0, gap_y=9.0):
                parent[rj] = ri
                ri = find(i)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    clusters: list[NormBox] = []
    for idxs in groups.values():
        mboxes = [boxes[i] for i in idxs]
        mkinds = [prims[i][1] for i in idxs]
        merged = _merge_norm_boxes(mboxes)
        has_image = "image" in mkinds
        # Reject clusters composed purely of thin horizontal rules (underlines, sqrt vinculum bars).
        if not has_image:
            has_2d_shape = any(
                (b[2] - b[0]) >= 6.0 and (b[3] - b[1]) >= 6.0
                for b in mboxes
            )
            has_vertical = any(
                (b[3] - b[1]) >= 22.0 and (b[2] - b[0]) < 15.0
                for b in mboxes
            )
            if not has_2d_shape and not has_vertical:
                continue
        clusters.append(merged)
    return clusters


def detect_digital_figures(
    pdf_doc: pdfium.PdfDocument,
    page_num: int,
    *,
    table_boxes_norm: Sequence[NormBox] = (),
) -> list[dict[str, Any]]:
    """Cluster digital PDF images, vector drawings, and attached axis/caption labels."""
    page = pdf_doc[page_num - 1]
    try:
        crop = page_cropbox(page)
        rot = page.get_rotation()
        raw_prims: list[tuple[NormBox, str]] = []
        frame_boxes: list[NormBox] = []
        for obj in _iter_pdf_objects_recursive(page, crop=crop, rot=rot):
            if obj.type == pdfium_c.FPDF_PAGEOBJ_PATH:
                visible, _, _ = _path_draw_info(obj)
                if not visible:
                    continue
            try:
                norm = pdf_rect_to_norm(obj.get_bounds(), crop, rot)
            except Exception:
                continue
            if norm is None:
                continue
            w = norm[2] - norm[0]
            h = norm[3] - norm[1]
            # Ignore page-spanning frames, full-width slide header/footer banners, and tiny specks.
            if w > 820.0 and h > 820.0:
                continue
            if w > 800.0 and h < 95.0 and (norm[1] < 95.0 or norm[3] > 905.0):
                continue
            if h < 4.5 and w > 580.0 and (norm[1] < 95.0 or norm[3] > 905.0):
                continue
            if w < 4.5 and h > 580.0 and (norm[0] < 95.0 or norm[2] > 905.0):
                continue
            if w < 4.0 and h < 4.0:
                continue
            # Skip primitives inside known table grids.
            if any(
                tb[0] - 4 <= norm[0] and norm[2] <= tb[2] + 4 and tb[1] - 4 <= norm[1] and norm[3] <= tb[3] + 4
                for tb in table_boxes_norm
            ):
                continue
            kind = "image" if obj.type == pdfium_c.FPDF_PAGEOBJ_IMAGE else "vector"
            raw_prims.append((norm, kind))
            if kind == "vector" and 140.0 <= w <= 780.0 and 120.0 <= h <= 780.0:
                frame_boxes.append(norm)

        if not raw_prims:
            return []

        # Deduplicate nearly identical nested frame rectangles so frame IDs stay stable.
        unique_frames: list[NormBox] = []
        for fb in sorted(frame_boxes, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1])):
            if not any(
                abs(fb[0] - u[0]) <= 8.0 and abs(fb[1] - u[1]) <= 8.0
                and abs(fb[2] - u[2]) <= 8.0 and abs(fb[3] - u[3]) <= 8.0
                for u in unique_frames
            ):
                # Only treat as enclosing figure frame if it actually encloses >= 1 other primitive.
                enclosed = sum(
                    1 for b, _ in raw_prims
                    if b != fb and fb[0] - 2.0 <= b[0] and b[2] <= fb[2] + 2.0
                    and fb[1] - 2.0 <= b[1] and b[3] <= fb[3] + 2.0
                )
                if enclosed >= 1:
                    unique_frames.append(fb)

        clusters = _cluster_digital_primitives(raw_prims, unique_frames)
        if not clusters:
            return []

        # Group text lines in unrotated reading orientation first, then rotate line boxes to display space.
        words_unrot = _pdfium_word_boxes(page, crop, 0)
        text_lines_unrot = _group_words_to_lines(words_unrot)
        text_lines = [(_rotate_norm_box(lb, rot), lt) for lb, lt in text_lines_unrot]

        figures: list[dict[str, Any]] = []
        for cluster in clusters:
            cw, ch = cluster[2] - cluster[0], cluster[3] - cluster[1]
            member_kinds = [
                k for b, k in raw_prims
                if b[0] >= cluster[0] - 1 and b[2] <= cluster[2] + 1 and b[1] >= cluster[1] - 1 and b[3] <= cluster[3] + 1
            ]
            has_image = "image" in member_kinds
            has_vector = "vector" in member_kinds
            if not has_image and (cw < 48.0 or ch < 38.0 or cw * ch < 3200.0):
                continue
            if has_image and (cw < 28.0 or ch < 24.0):
                continue

            # Attach nearby axis labels / tick values / vertical titles in ONE pass from the core
            # graphic cluster so prose lines in adjacent columns can never chain-expand the box.
            # If the cluster already matches a self-contained framed border box, keep its borders tight.
            is_framed = any(
                abs(cluster[0] - fb[0]) <= 8.0 and abs(cluster[2] - fb[2]) <= 8.0
                and abs(cluster[1] - fb[1]) <= 8.0 and abs(cluster[3] - fb[3]) <= 8.0
                for fb in unique_frames
            )
            expanded = cluster
            caption = ""
            inside_captions: list[str] = []
            for lbox, ltext in text_lines:
                lw = lbox[2] - lbox[0]
                lh = lbox[3] - lbox[1]
                is_caption = bool(_CAPTION_PREFIX_RE.match(ltext))
                is_vertical_label = lw <= 38.0 and lh >= 30.0 and len(ltext) <= 45
                is_short_label = (
                    not is_caption
                    and len(ltext) <= 40
                    and len(ltext.split()) <= 5
                    and max(lw, lh) <= 260.0
                    and min(lw, lh) <= 38.0
                )
                inside_core = (
                    lbox[0] >= cluster[0] - 6.0 and lbox[2] <= cluster[2] + 6.0
                    and lbox[1] >= cluster[1] - 6.0 and lbox[3] <= cluster[3] + 6.0
                )
                if inside_core and is_caption:
                    inside_captions.append(ltext)
                if not is_framed:
                    # Axis/tick labels sit tight to the graphic core without spanning prose lines.
                    near_horizontal = (
                        _boxes_overlap_or_close(cluster, lbox, gap_x=36.0, gap_y=12.0)
                        and (lbox[1] >= cluster[1] - 12.0 and lbox[3] <= cluster[3] + 12.0)
                    )
                    near_vertical = (
                        _boxes_overlap_or_close(cluster, lbox, gap_x=15.0, gap_y=26.0)
                        and (lbox[0] >= cluster[0] - 25.0 and lbox[2] <= cluster[2] + 25.0)
                    )
                    if (is_vertical_label or is_short_label) and (near_horizontal or near_vertical or inside_core):
                        expanded = _merge_norm_boxes([expanded, lbox])
            if inside_captions:
                caption = inside_captions[0]

            # Also check just below the cluster (relative to page rotation) for a Figure N caption.
            if not caption:
                for lbox, ltext in text_lines:
                    if _CAPTION_PREFIX_RE.match(ltext) and _caption_near_cluster(lbox, expanded, rot):
                        caption = ltext
                        break

            figures.append({
                "page": page_num,
                "bbox": expanded,
                "caption": caption,
                "has_vector": has_vector,
                "has_image": has_image,
                "rotation": rot,
                "confidence": 0.92,
            })

        figures.sort(key=lambda item: (round(item["bbox"][1] / 50.0), item["bbox"][0]))
        return figures
    finally:
        page.close()


def export_pdf_clip(
    src_doc: pdfium.PdfDocument,
    page_num: int,
    bbox: NormBox,
    dest_path: Path,
    *,
    padding_norm: tuple[float, float] = (8.0, 8.0),
) -> bool:
    """Export a vector-preserving single-page cropped PDF asset via PDFium `set_cropbox`."""
    page = src_doc[page_num - 1]
    try:
        # TeX imports page contents, not the annotation appearances seen
        # by a PDF viewer. Let the caller use its annotation-inclusive RGB.
        if pdfium_c.FPDFPage_GetAnnotCount(page) != 0:
            return False
        crop = page_cropbox(page)
        rot = page.get_rotation()
        l, b, r, t = norm_to_pdf_rect(bbox, crop, rot, padding_norm=padding_norm)
    finally:
        page.close()

    if l >= r or b >= t:
        return False

    clip_doc = pdfium.PdfDocument.new()
    try:
        clip_doc.import_pages(src_doc, [page_num - 1])
        clip_page = clip_doc[0]
        clip_page.set_cropbox(l, b, r, t)
        clip_page.set_mediabox(l, b, r, t)
        clip_page.close()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest_path.with_suffix(".pdf.tmp")
        clip_doc.save(tmp)
        tmp.replace(dest_path)
    finally:
        clip_doc.close()

    # Render a small verification thumbnail to confirm non-blank clipped content.
    with pdfium.PdfDocument(dest_path) as check_doc:
        chk_page = check_doc[0]
        try:
            w_pt, h_pt = chk_page.get_size()
            valid = w_pt > 2 and h_pt > 2
            if valid:
                scale = min(2.0, 480.0 / max(w_pt, h_pt))
                bmp = chk_page.render(scale=scale, draw_annots=False)
                try:
                    pil = bmp.to_pil().convert("L")
                    valid = float((np.asarray(pil) < 220).mean()) >= 0.001
                finally:
                    bmp.close()
        finally:
            chk_page.close()
    if not valid:
        dest_path.unlink(missing_ok=True)
    return valid


def _is_boxed_equation(
    sub_raw: np.ndarray,
    dw: int,
    dh: int,
    *,
    has_h: bool,
    has_v: bool,
) -> bool:
    """Return True when a component contains a closed 4-sided rectangle enclosing math/text lines."""
    bh, bw = sub_raw.shape
    wn = bw * 1000.0 / dw
    hn = bh * 1000.0 / dh
    if not (has_h and has_v) or wn < 95.0 or hn < 28.0 or hn > 210.0:
        return False

    # Locate the innermost/outermost rectangular frame lines inside the component using 3-px bands
    # so slightly slanted hand-drawn boxes are still detected.
    row_band = np.array([sub_raw[max(0, r - 1):min(bh, r + 2), :].any(axis=0).mean() for r in range(bh)])
    col_band = np.array([sub_raw[:, max(0, c - 1):min(bw, c + 2)].any(axis=1).mean() for c in range(bw)])
    h_rows = np.where(row_band >= 0.42)[0]
    v_cols = np.where(col_band >= 0.36)[0]
    if h_rows.size < 2 or v_cols.size < 2:
        return False
    r_top, r_bot = int(h_rows[0]), int(h_rows[-1])
    c_left, c_right = int(v_cols[0]), int(v_cols[-1])
    rect_h = r_bot - r_top + 1
    rect_w = c_right - c_left + 1
    if rect_h * 1000.0 / dh < 26.0 or rect_w * 1000.0 / dw < 95.0:
        return False

    box_sub = sub_raw[r_top:r_bot + 1, c_left:c_right + 1]
    band = max(3, min(9, min(rect_h, rect_w) // 8))
    if rect_h <= 2 * band + 4 or rect_w <= 2 * band + 4:
        return False

    top_cov = float(box_sub[:band, :].any(axis=0).mean())
    bot_cov = float(box_sub[-band:, :].any(axis=0).mean())
    left_cov = float(box_sub[:, :band].any(axis=1).mean())
    right_cov = float(box_sub[:, -band:].any(axis=1).mean())
    if min(top_cov, bot_cov, left_cov, right_cov) < 0.68:
        return False

    # Inspect the interior (excluding the border rectangle) for plot axes or large curves.
    inner = box_sub[band:-band, band:-band]
    ih, iw = inner.shape
    if ih < 8 or iw < 8:
        return True
    if cv2 is not None:
        inner_u8 = (inner.astype(np.uint8) * 255)
        n_in, _, stats_in, _ = cv2.connectedComponentsWithStats(inner_u8, connectivity=8)
        if n_in <= 1:
            return True
        rect_hn = rect_h * 1000.0 / dh
        rect_wn = rect_w * 1000.0 / dw
        max_in_h = max(stats_in[k, cv2.CC_STAT_HEIGHT] for k in range(1, n_in)) * 1000.0 / dh
        max_in_w = max(stats_in[k, cv2.CC_STAT_WIDTH] for k in range(1, n_in)) * 1000.0 / dw
        # Boxed plots contain tall curves/bars/axes spanning most of the interior; boxed equations do not.
        if max_in_h >= 0.65 * rect_hn and max_in_w >= 0.45 * rect_wn:
            return False
    return True


def _is_underlined_text_or_math(sub_raw: np.ndarray, dw: int, dh: int, *, has_h: bool, has_v: bool) -> bool:
    """Return True when a horizontal line is an underline or fraction bar amidst handwritten text."""
    bh, bw = sub_raw.shape
    wn = bw * 1000.0 / dw
    hn = bh * 1000.0 / dh
    if not has_h or hn > 125.0 or wn < 45.0:
        return False

    # Short-height horizontal-line blocks without vertical axes are underlined headings/fraction bars.
    if not has_v and hn <= 44.0:
        return True

    # Check 3-row sliding density so slightly slanted underlines still register strongly.
    band_cov = np.array([sub_raw[max(0, r - 1):min(bh, r + 2), :].any(axis=0).mean() for r in range(bh)])
    max_row = int(np.argmax(band_cov))
    peak_cov = float(band_cov[max_row])
    if peak_cov < 0.38:
        return False

    # Keep genuine plots that have a tall vertical axis spanning >= 60% of component height.
    col_cov = np.array([sub_raw[:, max(0, c - 1):min(bw, c + 2)].any(axis=1).mean() for c in range(bw)])
    if float(col_cov.max()) >= 0.60:
        return False

    # Mask out the horizontal underline/bar strip and inspect remaining text/math tokens.
    stripped = sub_raw.copy()
    stripped[max(0, max_row - 3):min(bh, max_row + 4), :] = False
    if not stripped.any():
        return True
    if cv2 is not None:
        n_up, _, stats_up, _ = cv2.connectedComponentsWithStats((stripped.astype(np.uint8) * 255), connectivity=8)
        if n_up > 1:
            n_cc = n_up - 1
            max_up_w = max(stats_up[k, cv2.CC_STAT_WIDTH] for k in range(1, n_up)) * 1000.0 / dw
            max_up_h = max(stats_up[k, cv2.CC_STAT_HEIGHT] for k in range(1, n_up)) * 1000.0 / dh
            if max_up_w <= 68.0 and max_up_h <= 36.0:
                return True
            if wn >= 260.0 and n_cc >= 16 and max_up_h <= 0.58 * hn:
                return True
    return False


def _attach_raster_axis_labels(
    core_box: NormBox,
    satellites: Sequence[NormBox],
    small_raw: np.ndarray,
    dw: int,
    dh: int,
) -> NormBox:
    """Attach adjacent y-axis labels, x-axis ticks, and tight panel tags without crossing gaps."""
    bx0, by0, bx1, by1 = core_box
    box_h = by1 - by0
    box_w = bx1 - bx0
    if box_h < 32.0:
        return core_box

    expanded = core_box

    # Determine the first clean horizontal whitespace gap below the core + tick row so equations
    # below a plot are never swallowed.
    px0 = max(0, min(dw - 1, floor(bx0 * dw / 1000.0)))
    px1 = max(px0 + 1, min(dw, ceil(bx1 * dw / 1000.0)))
    py1 = max(0, min(dh, ceil(by1 * dh / 1000.0)))
    max_y_below = min(1000.0, by1 + 30.0)
    if py1 < dh:
        proj_below = small_raw[py1:min(dh, py1 + round(34.0 * dh / 1000.0)), px0:px1].mean(axis=1)
        blank_run = 0
        seen_tick_ink = False
        min_blank = max(3, round(6.5 * dh / 1000.0))
        for dy, val in enumerate(proj_below):
            if val > 0.008:
                seen_tick_ink = True
                blank_run = 0
            elif seen_tick_ink:
                blank_run += 1
                if blank_run >= min_blank:
                    max_y_below = min(max_y_below, (py1 + dy - blank_run + 1) * 1000.0 / dh)
                    break

    for sat in satellites:
        sw = sat[2] - sat[0]
        sh = sat[3] - sat[1]
        if sw > 130.0 or sh > 45.0:
            continue

        # Left y-axis labels / tick values aligned vertically with the plot core.
        is_left_ylabel = (
            sat[2] <= bx0 + 18.0
            and (bx0 - sat[2]) <= 46.0
            and sat[1] >= by0 - 10.0
            and sat[3] <= by1 + 12.0
            and sw <= 95.0
        )
        # Bottom x-axis tick values & variable names inside the tick band above whitespace stop.
        is_bottom_xtick = (
            sat[1] >= by1 - 10.0
            and (sat[1] - by1) <= 22.0
            and sat[3] <= max_y_below + 4.0
            and sat[0] >= bx0 - 20.0
            and sat[2] <= bx1 + 35.0
            and sh <= 28.0
        )
        # Small top/right corner tags (e.g. 3N, Einstein) tightly attached/overlapping the plot.
        is_tight_tag = (
            _boxes_overlap_or_close(core_box, sat, gap_x=26.0, gap_y=6.0)
            and sat[3] >= by0 - 3.0
            and sat[1] <= by1 + 10.0
            and sw <= 85.0
            and sh <= 32.0
        )
        if is_left_ylabel or is_bottom_xtick or is_tight_tag:
            merged = _merge_norm_boxes([expanded, sat])
            if (merged[2] - merged[0]) - box_w <= 115.0 and (merged[3] - merged[1]) - box_h <= 55.0:
                expanded = merged

    return expanded


def _detect_graphic_candidates_raster(image: Image.Image, *, _mask=None) -> list[dict[str, Any]]:
    """Deterministically detect graphic/plot/diagram clusters on a scanned or handwritten page."""
    mask = _ink_mask(image, suppress_grid=True) if _mask is None else _mask
    h, w = mask.shape
    if h < 80 or w < 80 or mask.mean() < 0.001:
        return []

    # Work at bounded detection resolution (~1100 px long edge) for speed & uniform kernels.
    scale = min(1.0, 1100.0 / max(h, w))
    if scale < 1.0:
        dh, dw = max(64, round(h * scale)), max(64, round(w * scale))
        small = np.asarray(
            Image.fromarray((mask.astype(np.uint8) * 255)).resize((dw, dh), Image.Resampling.BILINEAR)
        ) > 64
    else:
        dw, dh = w, h
        small = mask

    u8 = (small.astype(np.uint8) * 255)
    raw_cc_boxes: list[tuple[int, int, int, int, float, int]] = []

    if cv2 is not None:
        horiz_len = max(18, round(dw * 0.032))
        vert_len = max(16, round(dh * 0.024))
        horiz_lines = cv2.morphologyEx(u8, cv2.MORPH_OPEN, np.ones((1, horiz_len), np.uint8)) > 0
        vert_lines = cv2.morphologyEx(u8, cv2.MORPH_OPEN, np.ones((vert_len, 1), np.uint8)) > 0

        # Raw connected components capture individual strokes and connected plot skeletons cleanly.
        n_raw, labels_raw, stats_raw, _ = cv2.connectedComponentsWithStats(u8, connectivity=8)
        for lbl in range(1, n_raw):
            x, y, bw, bh, area = stats_raw[lbl]
            sub = (labels_raw[y:y + bh, x:x + bw] == lbl).astype(np.uint8)
            _, hier = cv2.findContours(sub, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
            holes = sum(1 for row in hier[0] if row[3] != -1) if hier is not None else 0
            raw_cc_boxes.append((x, y, x + bw, y + bh, float(area), holes))

        # Tight morphological closing merges slightly broken axis ticks, springs (O=O), and bars
        # WITHOUT bridging whitespace gaps between diagrams and adjacent equations/headings.
        kx = max(3, round(dw * 0.005)) | 1
        ky = max(3, round(dh * 0.004)) | 1
        grouped = cv2.dilate(u8, np.ones((ky, kx), np.uint8), iterations=1) > 0
        num_labels, _, stats, _ = cv2.connectedComponentsWithStats(grouped.astype(np.uint8), connectivity=8)
        tight_components = [
            (int(stats[lbl, 0]), int(stats[lbl, 1]),
             int(stats[lbl, 0] + stats[lbl, 2]), int(stats[lbl, 1] + stats[lbl, 3]),
             float(stats[lbl, 4]))
            for lbl in range(1, num_labels)
        ]
    elif binary_dilation is not None and nd_label is not None:
        kx = max(3, round(dw * 0.005))
        ky = max(3, round(dh * 0.004))
        horiz_lines = np.zeros_like(small, dtype=bool)
        vert_lines = np.zeros_like(small, dtype=bool)
        grouped = binary_dilation(small, structure=np.ones((ky, kx), dtype=bool))
        labels, num_labels = nd_label(grouped)
        tight_components = []
        for lbl in range(1, num_labels + 1):
            ys, xs = np.where(labels == lbl)
            if xs.size == 0:
                continue
            tight_components.append((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1, float(xs.size)))
    else:
        return []

    scored: list[dict[str, Any]] = []
    satellites: list[NormBox] = []
    long_strokes: list[tuple[NormBox, bool, bool]] = []

    for x0, y0, x1, y1, _ in tight_components:
        bw = x1 - x0
        bh = y1 - y0
        wn = bw * 1000.0 / dw
        hn = bh * 1000.0 / dh

        norm_box: NormBox = (
            max(0.0, x0 * 1000.0 / dw),
            max(0.0, y0 * 1000.0 / dh),
            min(1000.0, x1 * 1000.0 / dw),
            min(1000.0, y1 * 1000.0 / dh),
        )

        # Collect small handwriting words/labels/ticks as axis-label candidates.
        if 4.0 <= wn <= 130.0 and 4.0 <= hn <= 45.0:
            satellites.append(norm_box)

        # Skip tiny specks and whole-page scans/margins.
        if wn < 35.0 or hn < 18.0 or (wn > 880.0 and hn > 880.0):
            continue
        if wn > 760.0 and hn > 240.0:
            continue

        sub_raw = small[y0:y1, x0:x1]
        ink_density = float(sub_raw.mean())
        if ink_density < 0.015:
            continue

        has_h = bool(horiz_lines[y0:y1, x0:x1].any())
        has_v = bool(vert_lines[y0:y1, x0:x1].any())

        if _is_boxed_equation(sub_raw, dw, dh, has_h=has_h, has_v=has_v):
            continue
        if _is_underlined_text_or_math(sub_raw, dw, dh, has_h=has_h, has_v=has_v):
            continue

        # Inspect constituent raw connected components inside this tight cluster.
        inside_raw = [
            (rx0, ry0, rx1, ry1, rarea, rholes)
            for rx0, ry0, rx1, ry1, rarea, rholes in raw_cc_boxes
            if rx0 >= x0 - 1 and rx1 <= x1 + 1 and ry0 >= y0 - 1 and ry1 <= y1 + 1
        ]
        max_raw_wn = max(((rx1 - rx0) * 1000.0 / dw for rx0, ry0, rx1, ry1, _, _ in inside_raw), default=wn)
        max_raw_hn = max(((ry1 - ry0) * 1000.0 / dh for rx0, ry0, rx1, ry1, _, _ in inside_raw), default=hn)
        total_holes = sum(rh for _, _, _, _, _, rh in inside_raw)

        # Detect non-underlined long strokes (for multi-stroke schematic clusters like Pitot tubes).
        if max_raw_wn >= 70.0 and hn <= 55.0 and not has_v:
            long_strokes.append((norm_box, has_h, has_v))

        # Score genuine graphic structures:
        # 1) Plots/diagrams with orthogonal axes or tall sparse skeleton (L-axes, curves, circles)
        # 2) Compact molecular/spring bond sketches (long continuous centered stroke + loops)
        # 3) Embedded high-density figure photos / charts
        score = 0.0
        has_axes = has_h and has_v
        is_sparse_skeleton = (
            max_raw_wn >= 55.0 and max_raw_hn >= 42.0 and ink_density <= 0.24
        )
        is_compact_sketch = (
            50.0 <= wn <= 320.0
            and 18.0 <= hn <= 46.0
            and max_raw_wn >= 65.0
            and total_holes >= 1
            and ink_density <= 0.24
        )
        is_photo_block = wn >= 120.0 and hn >= 90.0 and ink_density >= 0.22

        if has_axes:
            score += 0.56
        elif is_sparse_skeleton:
            score += 0.50
        elif has_v and hn >= 42.0:
            score += 0.30
        elif is_compact_sketch:
            score += 0.48
        elif is_photo_block:
            score += 0.52

        if 50.0 <= wn <= 520.0 and 35.0 <= hn <= 340.0 and (has_axes or is_sparse_skeleton or has_v):
            score += 0.24
        if total_holes >= 1 and (has_axes or is_sparse_skeleton or is_compact_sketch):
            score += 0.10
        if wn > 520.0 and not has_axes and not is_sparse_skeleton and not is_photo_block:
            score -= 0.25

        if score < 0.42:
            continue

        scored.append({
            "bbox": norm_box,
            "score": round(min(0.98, max(0.0, score)), 3),
            "has_axes": has_axes or is_sparse_skeleton,
            "core_only": True,
        })

    # Cluster multi-stroke streamline / schematic drawings (e.g., Pitot tube flow diagrams) when
    # >= 3 parallel long non-text strokes stack vertically within narrow horizontal bounds.
    if len(long_strokes) >= 3:
        stroke_boxes = [b for b, _, _ in long_strokes]
        for grp in _cluster_boxes(stroke_boxes, gap_x=35.0, gap_y=28.0):
            gw = grp[2] - grp[0]
            gh = grp[3] - grp[1]
            members = sum(1 for b in stroke_boxes if _boxes_overlap_or_close(grp, b, gap_x=1.0, gap_y=1.0))
            if members >= 3 and 120.0 <= gw <= 620.0 and 65.0 <= gh <= 320.0:
                if not any(_boxes_overlap_or_close(grp, c["bbox"], gap_x=-10.0, gap_y=-10.0) for c in scored):
                    scored.append({"bbox": grp, "score": 0.72, "has_axes": False, "core_only": True})

    if not scored:
        return []

    refined: list[dict[str, Any]] = []
    for cand in scored:
        box = _attach_raster_axis_labels(cand["bbox"], satellites, small, dw, dh)
        refined.append({"bbox": box, "score": cand["score"], "has_axes": cand["has_axes"]})

    # Deduplicate overlapping candidates keeping strongest score.
    refined.sort(key=lambda item: (-item["score"], item["bbox"][1], item["bbox"][0]))
    kept: list[dict[str, Any]] = []
    for cand in refined:
        if any(_boxes_overlap_or_close(cand["bbox"], k["bbox"], gap_x=-4.0, gap_y=-4.0) for k in kept):
            continue
        kept.append(cand)
    kept.sort(key=lambda item: (round(item["bbox"][1] / 60.0), item["bbox"][0]))
    return kept


def _pair_markers_with_candidates(
    markers: Sequence[FigureMarker],
    candidates: Sequence[dict[str, Any]],
) -> list[tuple[FigureMarker, Optional[NormBox], float, bool]]:
    """Assign ordered figure markers to detected boxes via monotonic reading-order matching."""
    if not markers:
        return []
    if not candidates:
        return [(m, None, 0.0, True) for m in markers]

    # Sort candidates in reading order (horizontal bands top->bottom, left->right within band).
    ordered_cands = sorted(
        candidates,
        key=lambda item: (round(0.5 * (item["bbox"][1] + item["bbox"][3]) / 75.0), item["bbox"][0]),
    )
    k = len(markers)
    m = len(ordered_cands)

    # Dynamic programming over monotonic subsequence of candidates allowing marker skip.
    skip_cost = 460.0
    inf = 1e9
    dp = [[inf] * (m + 1) for _ in range(k + 1)]
    choice: list[list[Optional[int]]] = [[None] * (m + 1) for _ in range(k + 1)]
    for j in range(m + 1):
        dp[k][j] = 0.0

    for i in range(k - 1, -1, -1):
        marker = markers[i]
        for j in range(m, -1, -1):
            # Option 1: skip candidate j if not at end.
            best = inf
            best_act: Optional[int] = None
            if j < m and dp[i][j + 1] < best:
                best = dp[i][j + 1]
                best_act = -1  # advance candidate only
            # Option 2: leave marker i unmatched.
            if skip_cost + dp[i + 1][j] < best:
                best = skip_cost + dp[i + 1][j]
                best_act = None
            # Option 3: pair marker i with candidate j (and advance both).
            if j < m:
                cand = ordered_cands[j]
                cy = 0.5 * (cand["bbox"][1] + cand["bbox"][3])
                dist_y = abs(cy - marker.y_hint)
                if dist_y <= 360.0:
                    pair_cost = (
                        dist_y
                        - cand["score"] * 180.0
                        - (55.0 if cand.get("has_axes") else 0.0)
                    )
                    total = pair_cost + dp[i + 1][j + 1]
                    if total <= best:
                        best = total
                        best_act = j
            dp[i][j] = best
            choice[i][j] = best_act

    assigned: list[Optional[int]] = [None] * k
    used = [False] * m
    i, j = 0, 0
    while i < k:
        act = choice[i][j]
        if act == -1:
            j += 1
        elif act is None:
            i += 1
        else:
            assigned[i] = act
            used[act] = True
            i += 1
            j += 1

    results: list[tuple[FigureMarker, Optional[NormBox], float, bool]] = []
    for idx, marker in enumerate(markers):
        best_i = assigned[idx]
        if best_i is None:
            results.append((marker, None, 0.0, True))
            continue

        chosen_box = ordered_cands[best_i]["bbox"]
        conf = ordered_cands[best_i]["score"]

        # Merge a side-by-side companion panel in the exact same y-band when no adjacent
        # marker targets the same vertical band.
        cy_main = 0.5 * (chosen_box[1] + chosen_box[3])
        remaining_same_band = sum(
            1 for idx_other, m_rem in enumerate(markers)
            if idx_other != idx
            and (abs(m_rem.y_hint - marker.y_hint) <= 180.0 or abs(m_rem.y_hint - cy_main) <= 220.0)
        )
        main_h = chosen_box[3] - chosen_box[1]
        if remaining_same_band == 0 and main_h >= 40.0:
            for ci, cand in enumerate(ordered_cands):
                if used[ci]:
                    continue
                other_box = cand["bbox"]
                other_h = other_box[3] - other_box[1]
                cy_other = 0.5 * (other_box[1] + other_box[3])
                gap_x = max(other_box[0] - chosen_box[2], chosen_box[0] - other_box[2])
                height_ratio = min(main_h, other_h) / max(1.0, max(main_h, other_h))
                if abs(cy_other - cy_main) <= 55.0 and 0.0 <= gap_x <= 185.0 and height_ratio >= 0.6:
                    chosen_box = _merge_norm_boxes([chosen_box, other_box])
                    used[ci] = True
                    conf = min(conf, cand["score"])

        uncertain = conf < 0.45
        results.append((marker, chosen_box, conf, uncertain))

    return results


def _render_pdf_page_image(pdf_doc: pdfium.PdfDocument, page_num: int, dpi: int = 200,
                           *, classify=False) -> Image.Image:
    page = pdf_doc[page_num - 1]
    try:
        if classify:
            info = (int(page.get_rotation()) % 360, is_digital_page(page))
        w_pt, h_pt = page.get_size()
        scale = max(0.25, min(dpi / 72.0, (4_200_000 / max(1.0, w_pt * h_pt)) ** 0.5))
        bmp = page.render(scale=scale, draw_annots=True)
        try:
            image = bmp.to_pil().convert("RGB")
            if classify:
                image.info["notebook_page"] = info
            return image
        finally:
            bmp.close()
    finally:
        page.close()


def _save_deduplicated_png(image: Image.Image, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        return
    tmp = dest.with_suffix(".png.tmp")
    image.save(tmp, format="PNG")
    tmp.replace(dest)


def load_figure_overrides(path: Path, digest: str) -> dict:
    """Read only source-bound, displayed-page edits. Reject ambiguous JSON."""
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate figure override key: {key}")
            result[key] = value
        return result

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if (not isinstance(data, dict) or set(data) != {"source_sha256", "coord_system", "figures"}
            or not re.fullmatch("[0-9a-f]{64}", digest or "")
            or data["source_sha256"] != digest or data["coord_system"] != COORD_SYSTEM
            or not isinstance(data["figures"], dict)):
        raise ValueError("Invalid figure overrides or mismatched source_sha256/coord_system")
    for key, edit in data["figures"].items():
        if not key or not isinstance(edit, dict) or not edit or set(edit) - {"bbox", "caption"}:
            raise ValueError(f"Invalid figure override: {key}")
        if "bbox" in edit:
            edit["bbox"] = validate_norm_box(edit["bbox"])
        if "caption" in edit:
            cap = edit["caption"]
            if not isinstance(cap, str) or not cap.isprintable() or len(cap) > 500:
                raise ValueError(f"Expected short single-line caption: {key}")
    return data["figures"]


def resolve_page_figures(
    page_num: int,
    markers: Sequence[FigureMarker],
    assets_dir: Path,
    *,
    pdf_doc: Optional[pdfium.PdfDocument] = None,
    page_image: Optional[Image.Image] = None,
    mode: str = "auto",
    _page_info=None,
    native_bands=(),
    overrides: Optional[dict] = None,
    vision_fallback: Optional[Callable[[int, Image.Image, FigureMarker], Optional[NormBox]]] = None,
) -> tuple[list[ResolvedFigure], list[str]]:
    """Resolve inline figure markers on a source page into validated assets or safe fallbacks.

    Returns `(resolved_figures, warnings)`. Never discards a diagram or fabricates content.
    """
    if not markers:
        return [], []

    warnings: list[str] = []
    assets_dir.mkdir(parents=True, exist_ok=True)
    resolved: list[ResolvedFigure] = []

    if mode == "appendix":
        # Legacy mode: preserve single deduplicated source page for all diagrams on this page.
        owned_img = None
        if page_image is None and pdf_doc is not None:
            owned_img = _render_pdf_page_image(pdf_doc, page_num, dpi=200)
            page_image = owned_img
        try:
            fallback_rel = f"assets/source-p{page_num}.png"
            if page_image is not None:
                _save_deduplicated_png(page_image, assets_dir / f"source-p{page_num}.png")
            for idx, m in enumerate(markers, 1):
                resolved.append(
                    ResolvedFigure(
                        figure_id=m.marker_id or f"p{page_num}-f{idx}",
                        page=page_num,
                        caption=m.caption,
                        kind=m.kind,
                        bbox=None,
                        asset_rel=fallback_rel,
                        asset_type="full_page_fallback",
                        confidence=0.0,
                        uncertain=True,
                        fallback_rel=fallback_rel,
                        warnings=["Appendix mode: full source page linked."],
                        source="fallback",
                    )
                )
        finally:
            if owned_img is not None:
                owned_img.close()
        return resolved, warnings

    owned_img: Optional[Image.Image] = None
    rot = 0
    digital = False
    if _page_info is not None:
        rot, digital = _page_info
    elif pdf_doc is not None:
        p = pdf_doc[page_num - 1]
        try:
            rot = int(p.get_rotation()) % 360
            digital = is_digital_page(p)
        finally:
            p.close()

    def get_page_image() -> Optional[Image.Image]:
        nonlocal page_image, owned_img
        if page_image is None and pdf_doc is not None:
            owned_img = _render_pdf_page_image(pdf_doc, page_num, dpi=200)
            page_image = owned_img
        return page_image

    mask = None
    digital_candidates: Optional[list[dict[str, Any]]] = None
    raster_candidates: Optional[list[dict[str, Any]]] = None

    def ensure_fallback_page() -> str:
        rel = f"assets/source-p{page_num}.png"
        img = get_page_image()
        if img is not None:
            _save_deduplicated_png(img, assets_dir / f"source-p{page_num}.png")
        return rel

    try:
        # Pair any markers lacking explicit boxes in one pass so side-by-side figures align cleanly.
        unboxed_indices = [
            i for i, m in enumerate(markers)
            if not m.has_explicit_box and m.bbox is None and mode != "markers"
        ]
        paired_boxes: dict[int, tuple[Optional[NormBox], float, bool, str]] = {}
        if unboxed_indices:
            unboxed = [markers[i] for i in unboxed_indices]
            if (digital or mode == "digital") and pdf_doc is not None and mode != "deterministic":
                digital_candidates = detect_digital_figures(pdf_doc, page_num)
                if digital_candidates:
                    pseudo = [{"bbox": c["bbox"], "score": c["confidence"]} for c in digital_candidates]
                    for ui, (_, box, conf, unc) in zip(unboxed_indices, _pair_markers_with_candidates(unboxed, pseudo)):
                        paired_boxes[ui] = (box, conf, unc, "digital")
            if len(paired_boxes) < len(unboxed_indices) and mode in ("auto", "deterministic"):
                img = get_page_image()
                if img is not None:
                    mask = _ink_mask(img)
                    raster_candidates = _detect_graphic_candidates_raster(img, _mask=mask)
                    remaining_idx = [i for i in unboxed_indices if i not in paired_boxes or paired_boxes[i][0] is None]
                    remaining = [markers[i] for i in remaining_idx]
                    for ui, (_, box, conf, unc) in zip(remaining_idx, _pair_markers_with_candidates(remaining, raster_candidates)):
                        paired_boxes[ui] = (box, conf, unc, "deterministic")

        seen_hashes: dict[str, str] = {}
        for idx, m in enumerate(markers, 1):
            fig_id = m.marker_id or f"p{page_num}-f{idx}"
            if (m.kind == "native" and pdf_doc is not None and m.bbox and fig_id not in (overrides or {})
                    and any(s["id"]==fig_id and tuple(s["bbox"])==m.bbox for s in native_bands)):
                if any(s["id"] == fig_id and s.get("raster") for s in native_bands):
                    from contextlib import closing
                    from .source_evidence import crop_page
                    name = f"native-p{page_num}-{idx}.png"
                    with closing(pdf_doc[page_num-1]) as page, crop_page(page,m.bbox) as crop:
                        # Retain the placement's physical size, not the pixel
                        # dimensions interpreted by the TeX driver as points.
                        w,h = page.get_size()
                        x,y,r,b = m.bbox
                        dpi = (72000*crop.width/(w*(r-x)), 72000*crop.height/(h*(b-y)))
                        crop.save(assets_dir/name, dpi=dpi)
                    resolved.append(ResolvedFigure(fig_id,page_num,m.caption,"native",m.bbox,
                                                    "assets/"+name,"png_crop",1,False,
                                                    source="native-band",page_rotation=rot))
                    continue
                name = f"fig-p{page_num}-band{idx}.pdf"
                if export_pdf_clip(pdf_doc,page_num,m.bbox,assets_dir/name,padding_norm=(0,0)):
                    resolved.append(ResolvedFigure(fig_id,page_num,m.caption,"native",m.bbox,
                                                    "assets/"+name,"pdf_clip",1,False,
                                                    source="native-band",page_rotation=rot))
                    continue
                warnings.append(f"Page {page_num}: original strip unavailable. Check the full source.")
            raw_box: Optional[NormBox] = m.bbox
            conf = m.confidence
            uncertain = m.uncertain
            source_kind = "marker" if m.has_explicit_box else "deterministic"
            fig_warnings: list[str] = []
            for mw in m.warnings:
                msg = f"Page {page_num} figure {idx}: {mw}"
                fig_warnings.append(msg)
                if msg not in warnings:
                    warnings.append(msg)

            if not m.has_explicit_box and (idx - 1) in paired_boxes:
                raw_box, conf, pair_unc, source_kind = paired_boxes[idx - 1]
                uncertain = uncertain or pair_unc
            elif m.has_explicit_box and m.bbox is None:
                uncertain = True
                if not m.warnings:
                    warnings.append(f"Page {page_num} figure {idx}: invalid explicit bounding box.")

            edit = (overrides or {}).get(fig_id, {})
            if "caption" in edit:
                m = replace(m, caption=edit["caption"])
            manual = "bbox" in edit
            if manual:
                raw_box, conf, uncertain, source_kind = edit["bbox"], 0.0, False, "manual"

            img = get_page_image()
            # Optional targeted single-page vision fallback ONLY if uncertain and explicitly provided.
            if (raw_box is None or uncertain) and vision_fallback is not None and img is not None:
                try:
                    fb_box = vision_fallback(page_num, img, m)
                    if fb_box is not None:
                        raw_box = validate_norm_box(fb_box)
                        conf = 0.78
                        uncertain = False
                        source_kind = "vision_fallback"
                except Exception as exc:
                    warnings.append(f"Page {page_num} figure {idx}: targeted vision fallback failed ({exc}).")

            refined_box: Optional[NormBox] = None
            pad_used = (0.0, 0.0)
            if raw_box is not None and img is not None:
                pad_base = 0.0 if manual else 6.0 if source_kind == "digital" else 12.0
                pad_max = 0.0 if manual else 12.0 if source_kind == "digital" else 28.0
                if mask is None or vision_fallback is not None:
                    mask = _ink_mask(img)
                refined_box, pad_used, crop_unc, crop_warn = validate_and_refine_crop(
                    img, raw_box, base_pad_norm=pad_base, max_pad_norm=pad_max, _mask=mask
                )
                fig_warnings.extend(crop_warn)
                uncertain = uncertain or crop_unc
            elif raw_box is not None:
                try:
                    refined_box = pad_norm_box(raw_box, 10.0, 10.0)
                    pad_used = (10.0, 10.0)
                except ValueError as exc:
                    fig_warnings.append(str(exc))
                    refined_box = None
                    uncertain = True

            # Try vector PDF clip first for born-digital figures when PDF doc is available.
            if refined_box is not None and digital and pdf_doc is not None and source_kind in ("digital", "marker", "manual"):
                pdf_name = f"fig-p{page_num}-{idx}.pdf"
                pdf_path = assets_dir / pdf_name
                if export_pdf_clip(pdf_doc, page_num, refined_box, pdf_path, padding_norm=(0.0, 0.0)):
                    fallback_rel = ensure_fallback_page() if uncertain else None
                    resolved.append(
                        ResolvedFigure(
                            figure_id=fig_id,
                            page=page_num,
                            caption=m.caption,
                            kind=m.kind,
                            bbox=refined_box,
                            asset_rel=f"assets/{pdf_name}",
                            asset_type="pdf_clip",
                            confidence=conf,
                            uncertain=uncertain,
                            page_rotation=rot,
                            padding_norm=pad_used,
                            fallback_rel=fallback_rel,
                            warnings=fig_warnings,
                            source=source_kind,
                        )
                    )
                    warnings.extend(fig_warnings)
                    continue

                fig_warnings.append(f"{fig_id}: vector clip unavailable. Check the annotation-inclusive source rendering.")
                warnings.extend(fig_warnings)
            if refined_box is not None and img is not None and not uncertain:
                px_box = norm_to_pixel_box(refined_box, img.width, img.height)
                with img.crop(px_box) as crop_img:
                    import io
                    buf = io.BytesIO()
                    crop_img.save(buf, format="PNG")
                    raw_bytes = buf.getvalue()
                digest = hashlib.sha256(raw_bytes).hexdigest()
                if digest in seen_hashes:
                    asset_rel = seen_hashes[digest]
                else:
                    png_name = f"fig-p{page_num}-{idx}.png"
                    png_path = assets_dir / png_name
                    tmp = png_path.with_suffix(".png.tmp")
                    tmp.write_bytes(raw_bytes)
                    tmp.replace(png_path)
                    asset_rel = f"assets/{png_name}"
                    seen_hashes[digest] = asset_rel
                resolved.append(
                    ResolvedFigure(
                        figure_id=fig_id,
                        page=page_num,
                        caption=m.caption,
                        kind=m.kind,
                        bbox=refined_box,
                        asset_rel=asset_rel,
                        asset_type="png_crop",
                        confidence=conf,
                        uncertain=False,
                        page_rotation=rot,
                        padding_norm=pad_used,
                        warnings=fig_warnings,
                        source=source_kind,
                    )
                )
                warnings.extend(fig_warnings)
                continue

            # Uncertain or invalid crop -> preserve deduplicated full original page + flag for review.
            fallback_rel = ensure_fallback_page()
            if not fig_warnings:
                fig_warnings.append(f"Uncertain diagram boundary on source page {page_num}; full page preserved.")
            warnings.extend(fig_warnings)
            resolved.append(
                ResolvedFigure(
                    figure_id=fig_id,
                    page=page_num,
                    caption=m.caption,
                    kind=m.kind,
                    bbox=refined_box,
                    asset_rel=fallback_rel,
                    asset_type="full_page_fallback",
                    confidence=conf,
                    uncertain=True,
                    page_rotation=rot,
                    padding_norm=pad_used,
                    fallback_rel=fallback_rel,
                    warnings=fig_warnings,
                    source="fallback",
                )
            )
    finally:
        if owned_img is not None:
            owned_img.close()

    return resolved, warnings
