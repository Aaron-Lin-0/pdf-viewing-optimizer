"""Conservative source comparison for isolated, linear displays with selectable glyphs."""

from collections import defaultdict
import re

from .localvault_ocria_benchmark import MATH, display_math, math_value


# Only compare baselines whose full sequence can be read without solving a
# layout problem. Scripted operands are excluded from the baseline, not graded.
_GREEK = dict(
    zip(
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi chi psi omega".split(),
        "αβγδεζηθικλμνξπρστυφχψω",
    )
)
_SYMBOLS = {**_GREEK, "int": "∫", "partial": "∂", "Delta": "Δ", "times": "×", "cdot": "·", "prime": "'"}
_TRANSLATE = str.maketrans({"µ": "μ", "−": "-", "′": "'", "ʹ": "'", "∆": "Δ"})
_STYLE = re.compile(r"\\(mathbf|boldsymbol|vec|mathcal|mathrm|mathit)\s*\{([A-Za-z])\}")
_SCRIPT = re.compile(r"[_^]\s*(?:\{[A-Za-z0-9]+\}|[A-Za-z0-9])")


def baseline(expr):
    expr = expr.translate(_TRANSLATE)
    # Integral bounds can themselves have scripts. Never fold a bound
    # into the neighboring variable or claim to have verified its value.
    expr = re.sub(r"(\\int)\s*[_^]\{[a-zA-Z]_[0-9]\}\s*[_^]\{[a-zA-Z]_[0-9]\}", r"\1 ", expr)
    scripts = {}
    tokens = []
    bold = set()
    i = 0
    while i < len(expr):
        c = expr[i]
        if c in "_^":
            match = _SCRIPT.match(expr, i)
            if not match or not tokens or len(tokens) - 1 in scripts:
                return None
            scripts[len(tokens) - 1] = c + match[0][1:].strip().strip("{}")
            i = match.end()
            continue
        if c == "\\":
            style = _STYLE.match(expr, i)
            if style:
                if style[1] in ("mathbf", "boldsymbol", "vec"):
                    bold.add(len(tokens))
                tokens.append(style[2])
                i = style.end()
                continue
            command = re.compile(r"\\([a-zA-Z]+|.)").match(expr, i)
            if not command:
                return None
            if command[1] in _SYMBOLS:
                tokens.append(_SYMBOLS[command[1]])
            elif command[1] not in (",", ";", "!", "quad", "qquad", " "):
                return None
            i = command.end()
            continue
        if not c.isspace():
            if not (c.isalnum() or c in "=-+()'·×./"):
                return None
            tokens.append(c)
        i += 1
    return "".join(tokens), bold, scripts


def key(text):
    return text.casefold().replace("'", "").replace("-", "+").replace("−", "+")


def compare(page, raw):
    """Return review leads only for unique full-line matches on one page."""
    if page.rotation or not raw:
        return []
    candidates = defaultdict(list)
    for index, m in enumerate((m for m in MATH.finditer(raw) if display_math(m)), 1):
        expr = math_value(m).strip()
        if expr.count("=") != 1:
            continue
        parsed = baseline(expr)
        if parsed:
            candidates[key(parsed[0])].append((index, expr, *parsed))
    if not candidates or not page.get_fonts():
        return []
    import pymupdf

    glyphs = []
    for s in page.get_texttrace():
        if s.get("type") == 3 or s.get("opacity", 1) <= 0:
            return []
        if s.get("type") != 0 or s.get("opacity", 1) < 0.95 or s.get("dir") != (1.0, 0.0):
            continue
        for code, gid, (x, y), box in s["chars"]:
            if 32 < code < 0x110000 and gid > 0 and not chr(code).isspace():
                glyphs.append(
                    (
                        x,
                        y,
                        chr(code).translate(_TRANSLATE),
                        s["size"],
                        s["font"],
                        bool(s["flags"] & 16),
                        box,
                    )
                )
    lines = defaultdict(list)
    for _, y, ch, size, *_ in glyphs:
        if ch != "=" or size <= 0:
            continue
        row = sorted(
            [
                g
                for g in glyphs
                if (abs(g[1] - y) <= size * 0.12 and 0.85 * size <= g[3] <= 1.15 * size)
                or (g[2] == "∫" and abs(g[1] - y) < size * 0.7)
            ]
        )
        text = "".join(g[2] for g in row)
        if len(text) < 4 or key(text) not in candidates or text.count("=") != 1:
            continue
        scripts = {}
        for x, sy, char, sz, *_ in glyphs:
            if not (0.4 * size <= sz < 0.85 * size and 0.06 * size <= abs(sy - y) <= 0.72 * size):
                continue
            owners = [i for i, g in enumerate(row) if -0.22 * size <= x - g[6][2] <= 0.25 * size]
            if len(owners) == 1:
                j = owners[0]
                scripts[j] = scripts.get(j, "") + ("_" if sy > y else "^") + char
        lines[key(text)].append((text, row, y, size, scripts))
    results = []
    for k, options in lines.items():
        for src, row, y, size, scripts in options:
            choices = [c for c in candidates[k] if c[-1] == scripts]
            if len(choices) != 1 or sum(other[-1] == scripts for other in options) != 1:
                continue
            index, expr, draft, bold, _ = choices[0]
            risks = []
            if (
                src.count("'") != draft.count("'")
                or src.replace("'", "").casefold() != draft.replace("'", "").casefold()
            ):
                if src.count("'") != draft.count("'"):
                    risks.append("prime count")
                if src.replace("'", "").casefold() != draft.replace("'", "").casefold():
                    risks.append("sign")
            if len(src) == len(draft):
                for i, g in enumerate(row):
                    if g[2] != draft[i] and g[2].lower() == draft[i].lower():
                        risks.append(f"case {g[2]} versus {draft[i]}")
                    if (
                        g[5]
                        and g[2].isalpha()
                        and i not in bold
                        and not all(x[5] for x in row if x[2].isalpha())
                    ):
                        risks.append(f"bold {g[2]} missing")
            if not risks:
                continue
            # Include raised/lowered glyphs and integral limits. Reject neighbors
            # that share the line, or uncertainty about the displayed coordinates.
            w, h = page.rect.width, page.rect.height
            if row[0][0] < 0.08 * w or row[-1][6][2] > 0.92 * w:
                continue
            nearby = [g for g in glyphs if abs(g[1] - y) < size * (1.25 if "∫" in src else 0.78)]
            top = min(g[6][1] for g in nearby) - 1
            bottom = max(g[6][3] for g in nearby) + 1
            if any(g not in nearby and top < g[1] < bottom for g in glyphs):
                continue
            bbox = [0, max(0, int(1000 * top / h)), 1000, min(1000, int(1000 * bottom / h) + 1)]
            if top < 0 or bottom > h or raw.count(expr) != 1:
                continue
            # A line box may clip an accent or a limit even if its baseline fits.
            band = pymupdf.Rect(0, h * bbox[1] / 1000, w, h * bbox[3] / 1000)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=band, colorspace=pymupdf.csGRAY)
            pixels = pix.samples
            if not pixels or min(pixels[: pix.width] + pixels[-pix.width :]) < 245:
                continue
            results.append(
                dict(
                    display=index,
                    expression=expr,
                    bbox=bbox,
                    source_baseline=src,
                    draft_baseline=draft,
                    scripts=scripts,
                    risks=list(dict.fromkeys(risks)),
                    glyphs=[
                        dict(symbol=g[2], x=g[0], baseline=g[1], size=g[3], font=g[4], bold=g[5])
                        for g in row
                    ],
                )
            )
    return sorted(results, key=lambda r: r["display"])
