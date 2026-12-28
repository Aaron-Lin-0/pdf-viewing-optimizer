"""Shared notebook symbol, math, table and Pandoc helpers."""
import html
import re
import subprocess
from typing import Optional

# Windows Symbol/Wingdings PUA codepoints produced by pdfplumber when a PDF
# font lacks a ToUnicode CMap. Unmapped PUA glyphs are stripped so XeLaTeX does
# not emit missing-character errors or tofu boxes.
_PUA_MAP = {
    "\uf020": " ",
    "\uf02d": "−",
    "\uf044": "Δ",
    "\uf046": "Φ",
    "\uf047": "Γ",
    "\uf04c": "Λ",
    "\uf050": "Π",
    "\uf051": "Θ",
    "\uf053": "Σ",
    "\uf057": "Ω",
    "\uf058": "Ξ",
    "\uf059": "Ψ",
    "\uf061": "α",
    "\uf062": "β",
    "\uf063": "χ",
    "\uf064": "δ",
    "\uf065": "ε",
    "\uf066": "φ",
    "\uf067": "γ",
    "\uf068": "η",
    "\uf069": "ι",
    "\uf06b": "κ",
    "\uf06c": "λ",
    "\uf06d": "μ",
    "\uf06e": "ν",
    "\uf06f": "ο",
    "\uf070": "π",
    "\uf071": "θ",
    "\uf072": "ρ",
    "\uf073": "σ",
    "\uf074": "τ",
    "\uf075": "υ",
    "\uf076": "•",
    "\uf077": "ω",
    "\uf078": "ξ",
    "\uf079": "ψ",
    "\uf07a": "ζ",
    "\uf0a3": "≤",
    "\uf0a5": "∞",
    "\uf0a7": "•",
    "\uf0a8": "•",
    "\uf0ae": "→",
    "\uf0b0": "°",
    "\uf0b1": "±",
    "\uf0b3": "≥",
    "\uf0b4": "×",
    "\uf0b5": "∝",
    "\uf0b6": "∂",
    "\uf0b7": "•",
    "\uf0b8": "÷",
    "\uf0b9": "≠",
    "\uf0ba": "≡",
    "\uf0bb": "≈",
    "\uf0bc": "…",
    "\uf0be": "−",
    "\uf0d0": "∠",
    "\uf0d6": "√",
    "\uf0d7": "⋅",
    "\uf0d8": "•",
    "\uf0de": "⇒",
    "\uf0e0": "→",
    "\uf0e5": "∑",
    "\uf0f2": "∫",
    "\uf0fc": "•",
}

# Traditional TeX math fonts (cmmi10/cmsy10) drop non-ASCII Greek/operators in
# math mode; map them to TeX commands outside \text{...}.
_MATH_UNICODE_MAP = {
    "α": r"\alpha ", "β": r"\beta ", "γ": r"\gamma ", "δ": r"\delta ",
    "ε": r"\epsilon ", "ζ": r"\zeta ", "η": r"\eta ", "θ": r"\theta ",
    "ι": r"\iota ", "κ": r"\kappa ", "λ": r"\lambda ", "μ": r"\mu ",
    "ν": r"\nu ", "ξ": r"\xi ", "π": r"\pi ", "ρ": r"\rho ",
    "σ": r"\sigma ", "τ": r"\tau ", "υ": r"\upsilon ", "φ": r"\phi ",
    "χ": r"\chi ", "ψ": r"\psi ", "ω": r"\omega ",
    "Γ": r"\Gamma ", "Δ": r"\Delta ", "Θ": r"\Theta ", "Λ": r"\Lambda ",
    "Ξ": r"\Xi ", "Π": r"\Pi ", "Σ": r"\Sigma ", "Φ": r"\Phi ",
    "Ψ": r"\Psi ", "Ω": r"\Omega ",
    "°": r"^{\circ}", "−": "-", "×": r"\times ", "÷": r"\div ",
    "±": r"\pm ", "∓": r"\mp ", "≤": r"\le ", "≥": r"\ge ",
    "≠": r"\ne ", "≈": r"\approx ", "≡": r"\equiv ", "∝": r"\propto ",
    "∞": r"\infty ", "∂": r"\partial ", "∇": r"\nabla ",
    "∑": r"\sum ", "∫": r"\int ", "·": r"\cdot ", "⋅": r"\cdot ",
    "→": r"\to ", "⇒": r"\Rightarrow ", "ℓ": r"\ell ",
    "⁰": "^{0}", "¹": "^{1}", "²": "^{2}", "³": "^{3}",
}

_MATH_ONLY_ENVS = frozenset({
    "aligned", "alignedat", "gathered", "split", "cases", "dcases", "rcases",
    "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix",
    "smallmatrix", "array",
})
_DISPLAY_MATH_ENV_TO_INNER = {
    "align": "aligned",
    "align*": "aligned",
    "gather": "gathered",
    "gather*": "gathered",
    "multline": "gathered",
    "multline*": "gathered",
    "equation": None,
    "equation*": None,
}
_ALIGNMENT_ENVS = frozenset({
    "aligned", "alignedat", "align", "align*", "alignat", "alignat*",
    "flalign", "flalign*", "split", "cases", "dcases", "rcases",
    "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix",
    "smallmatrix", "array", "tabular", "eqnarray", "eqnarray*",
})
_TEXT_MODE_CMDS = ("text", "textrm", "textbf", "textit", "mbox", "hbox", "emph")

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufeff\u200b]")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_PENDING_REGIONS_RE = re.compile(r"(?i)\[\s*\d+\s+source\s+regions?(?:\(s\))?\s+pending\s+ocr\s+review\s*\]")
_PENDING_FORMULA_RE = re.compile(r"(?i)\[\s*formula\s+pending\s+ocr\s+review\s*\]")
_HTML_ENTITY_RE = re.compile(r"^&(?:[a-zA-Z][a-zA-Z0-9]+|#\d+|#x[0-9a-fA-F]+);")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\n]+)\)")
_MD_LINK_RE = re.compile(r"(?<!!)\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]\(((?:[^()\n]|\([^()\n]*\))*)\)")
_AUTOLINK_RE = re.compile(r"<(?:https?://|mailto:)[^>\s]+>")
_TEXT_CMD_RE = re.compile(r"\\(?:" + "|".join(_TEXT_MODE_CMDS) + r")\s*\{")
_BEGIN_END_RE = re.compile(r"\\(begin|end)\{([A-Za-z*]+)\}")

_LATEX_TEXT_ESCAPE = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "_": r"\_",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
    "<": r"\textless{}",
    ">": r"\textgreater{}",
}
_LATEX_TEXT_ESCAPE_RE = re.compile(r"([\\{}$&%#_^~<>])")
def clean_pua_and_control(text: str) -> str:
    """Normalize line endings, drop invalid control bytes, and map pdfplumber PUA glyphs."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub("", text).replace("\ufffd", "")
    out = []
    for ch in text:
        code = ord(ch)
        if ch in _PUA_MAP:
            out.append(_PUA_MAP[ch])
        elif 0xE000 <= code <= 0xF8FF or 0xF0000 <= code <= 0x10FFFD:
            continue
        else:
            out.append(ch)
    return "".join(out)


def escape_latex_text(text: str) -> str:
    """Escape all LaTeX special characters in plain prose."""
    return _LATEX_TEXT_ESCAPE_RE.sub(lambda m: _LATEX_TEXT_ESCAPE[m.group(1)], text)


_NOTEBOOK_MATH_GLYPHS = {
    ch: cmd.strip() for ch, cmd in _MATH_UNICODE_MAP.items()
    if 0x0370 <= ord(ch) <= 0x03FF or ch in "\u2202\u2207\u221e\u2192\u21d2\u2264\u2265\u2260\u00b1\u2248\u2211\u222b\u00d7\u00f7"
}


# Mathematical italic Latin letters from PDF text extraction. Lowercase
# italic h is encoded as Planck's constant rather than at U+1D455.
_NOTEBOOK_MATH_GLYPHS.update({
    chr(start + index): chr(ord(letter) + index)
    for start, letter in ((0x1D434, "A"), (0x1D44E, "a"))
    for index in range(26) if start + index != 0x1D455
})
_NOTEBOOK_MATH_GLYPHS["ℎ"] = "h"


def notebook_visible_symbols(tex: str) -> str:
    """Render common source symbols using fonts guaranteed by the TeX math setup.

    Apply to already-escaped notebook body/heading text, preserving the
    printed symbol and providing a simple PDF bookmark representation.
    This is deliberately not a general Unicode rewrite or OCR correction.
    """
    def symbol(ch):
        # Keep word boundaries when the selected font lacks Unicode en/hair spaces.
        if ch in ("\u2002", "\u200a"):
            return " "
        if ch in _NOTEBOOK_MATH_GLYPHS:
            cmd = _NOTEBOOK_MATH_GLYPHS[ch]
            label = cmd.lstrip("\\")
            return r"\texorpdfstring{\ensuremath{" + cmd + "}}{" + label + "}"
        if "\u2460" <= ch <= "\u2473":
            digit = str(ord(ch) - 0x2460 + 1)
            return r"\texorpdfstring{\textcircled{\scriptsize " + digit + "}}{(" + digit + ")}"
        if ch == "\u25a0":
            return r"\texorpdfstring{\ensuremath{\blacksquare}}{square}"
        if ch == "\u2713":
            return r"\texorpdfstring{\ensuremath{\checkmark}}{check}"
        return ch
    return "".join(symbol(ch) for ch in tex)


def notebook_caption_tex(text: str) -> str:
    """Render caption text with safe sub/superscripts and Greek math glyphs.

    The input is untrusted OCR, not a TeX or HTML program. Only explicitly
    recognized simple sub/sup tags receive markup; all other text is escaped.
    Greek symbols use the configured math font so Latin Modern text fonts
    cannot silently omit them. The raw transcription is untouched.
    """
    text = " ".join(html.unescape(text).split())

    def plain(value: str) -> str:
        parts = []
        for ch in value:
            parts.append(escape_latex_text(ch).replace("[", "{[}").replace("]", "{]}"))
        return "".join(parts)

    parts = []
    cursor = 0
    for m in re.finditer(r"<(sub|sup)>\s*([^<>]*?)\s*</\1>", text, flags=re.I):
        parts.append(plain(text[cursor:m.start()]))
        macro = "textsubscript" if m[1].lower() == "sub" else "textsuperscript"
        parts.append("\\" + macro + "{" + plain(m[2]) + "}")
        cursor = m.end()
    parts.append(plain(text[cursor:]))
    return notebook_visible_symbols("".join(parts))


def _is_escaped(text: str, idx: int) -> bool:
    bs = 0
    j = idx - 1
    while j >= 0 and text[j] == "\\":
        bs += 1
        j -= 1
    return (bs % 2) == 1


def _find_matching_brace(text: str, open_idx: int) -> int:
    depth = 0
    i = open_idx
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _escape_text_cmd_args(text: str) -> str:
    """Escape raw LaTeX specials inside \\text{...}/\\textbf{...}/etc. arguments."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        m = _TEXT_CMD_RE.search(text, i)
        if not m:
            out.append(text[i:])
            break
        out.append(text[i:m.end()])
        open_brace = m.end() - 1
        close_brace = _find_matching_brace(text, open_brace)
        if close_brace == -1:
            out.append(text[m.end():])
            break
        inner = text[m.end():close_brace]
        escaped_inner = re.sub(r"(?<!\\)([&%#_])", lambda x: "\\" + x.group(1), inner)
        out.append(escaped_inner + "}")
        i = close_brace + 1
    return "".join(out)


def _split_top_level_rows(body: str) -> list[str]:
    rows: list[str] = []
    buf: list[str] = []
    brace = 0
    env_depth = 0
    i = 0
    n = len(body)
    while i < n:
        if body.startswith("\\\\", i) and brace == 0 and env_depth == 0:
            rows.append("".join(buf))
            buf.clear()
            i += 2
            continue
        m = _BEGIN_END_RE.match(body, i)
        if m and not _is_escaped(body, i):
            env_depth += 1 if m.group(1) == "begin" else -1
            buf.append(m.group(0))
            i = m.end()
            continue
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            buf.append(body[i:i + 2])
            i += 2
            continue
        if ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)
        buf.append(ch)
        i += 1
    rows.append("".join(buf))
    return rows


def _count_top_level_amps(row: str) -> int:
    count = 0
    brace = 0
    env_depth = 0
    i = 0
    n = len(row)
    while i < n:
        m = _BEGIN_END_RE.match(row, i)
        if m and not _is_escaped(row, i):
            env_depth += 1 if m.group(1) == "begin" else -1
            i = m.end()
            continue
        ch = row[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)
        elif ch == "&" and brace == 0 and env_depth == 0:
            count += 1
        i += 1
    return count


def _fix_wide_cases(math_text: str) -> str:
    """Convert \\begin{cases} blocks with >2 columns into \\begin{bmatrix}."""
    out: list[str] = []
    i = 0
    n = len(math_text)
    cases_open = re.compile(r"\\begin\{(cases|dcases|rcases)\}")
    while i < n:
        m = cases_open.search(math_text, i)
        if not m:
            out.append(math_text[i:])
            break
        if _is_escaped(math_text, m.start()):
            out.append(math_text[i:m.end()])
            i = m.end()
            continue
        env = m.group(1)
        out.append(math_text[i:m.start()])
        depth = 1
        j = m.end()
        end_start = -1
        end_stop = -1
        while j < n:
            bm = _BEGIN_END_RE.search(math_text, j)
            if not bm:
                break
            if bm.group(2) == env and not _is_escaped(math_text, bm.start()):
                depth += 1 if bm.group(1) == "begin" else -1
                if depth == 0:
                    end_start, end_stop = bm.start(), bm.end()
                    break
            j = bm.end()
        if end_start == -1:
            out.append(math_text[m.start():])
            break
        inner = math_text[m.end():end_start]
        fixed_inner = _fix_wide_cases(inner)
        if any(_count_top_level_amps(row) >= 2 for row in _split_top_level_rows(fixed_inner)):
            out.append(r"\begin{bmatrix}" + fixed_inner + r"\end{bmatrix}")
        else:
            out.append(f"\\begin{{{env}}}" + fixed_inner + f"\\end{{{env}}}")
        i = end_stop
    return "".join(out)


def _balance_envs_in_math(math_text: str, *, display: bool) -> str:
    """Normalize display-only envs inside $$...$$ and repair unclosed/mismatched envs."""
    stack: list[str] = []
    out: list[str] = []
    i = 0
    for m in _BEGIN_END_RE.finditer(math_text):
        if _is_escaped(math_text, m.start()):
            continue
        out.append(math_text[i:m.start()])
        kind, env = m.group(1), m.group(2)
        if display and env in _DISPLAY_MATH_ENV_TO_INNER:
            mapped = _DISPLAY_MATH_ENV_TO_INNER[env]
            if mapped is None:
                i = m.end()
                continue
            env = mapped
        if kind == "begin":
            stack.append(env)
            out.append(f"\\begin{{{env}}}")
        else:
            if stack and stack[-1] == env:
                stack.pop()
                out.append(f"\\end{{{env}}}")
            elif env in stack:
                while stack and stack[-1] != env:
                    out.append(f"\\end{{{stack.pop()}}}")
                if stack:
                    stack.pop()
                out.append(f"\\end{{{env}}}")
            elif stack:
                # OCR occasionally closes bmatrix with \end{cases} etc.
                out.append(f"\\end{{{stack.pop()}}}")
            # Drop orphan \end{...} when stack is empty.
        i = m.end()
    out.append(math_text[i:])
    while stack:
        out.append(f"\\end{{{stack.pop()}}}")
    return "".join(out)


def _balance_left_right(math_text: str) -> str:
    """Balance \\left / \\right delimiters inside a math span."""
    # Match `\\` (row break) FIRST so `\\left(` is tokenized as row break + `left(`
    # rather than triggering an escaped-token skip that orphans `\right)`.
    tokens = re.compile(
        r"(\\\\|\\left(?![A-Za-z])\s*(?:\\[A-Za-z]+|\\.|.)|\\right(?![A-Za-z])\s*(?:\\[A-Za-z]+|\\.|.)|"
        r"\\begin\{[A-Za-z*]+\}|\\end\{[A-Za-z*]+\}|&|[{}])"
    )
    out: list[str] = []
    left_stack: list[int] = []
    brace_depth = 0
    pos = 0
    for m in tokens.finditer(math_text):
        tok = m.group(0)
        if tok != r"\\" and _is_escaped(math_text, m.start()):
            continue
        out.append(math_text[pos:m.start()])
        if tok == "{":
            brace_depth += 1
            out.append(tok)
        elif tok == "}":
            while left_stack and left_stack[-1] == brace_depth:
                left_stack.pop()
                out.append(r"\right.")
            brace_depth = max(0, brace_depth - 1)
            out.append(tok)
        elif tok.startswith(r"\left"):
            left_stack.append(brace_depth)
            out.append(tok)
        elif tok.startswith(r"\right"):
            if left_stack and left_stack[-1] == brace_depth:
                left_stack.pop()
                out.append(tok)
            else:
                delim = tok[6:].strip()
                out.append("" if delim == "." else delim)
        else:
            # Alignment tabs / row breaks / env boundaries cannot span an open \left.
            while left_stack and left_stack[-1] >= brace_depth:
                left_stack.pop()
                out.append(r"\right.")
            out.append(tok)
        pos = m.end()
    out.append(math_text[pos:])
    while left_stack:
        left_stack.pop()
        out.append(r"\right.")
    return "".join(out)


def _balance_braces_in_math(math_text: str) -> str:
    out: list[str] = []
    depth = 0
    i = 0
    n = len(math_text)
    while i < n:
        ch = math_text[i]
        if ch == "\\" and i + 1 < n:
            out.append(math_text[i:i + 2])
            i += 2
            continue
        if ch == "{":
            depth += 1
            out.append(ch)
        elif ch == "}":
            if depth > 0:
                depth -= 1
                out.append(ch)
            else:
                out.append(r"\}")
        else:
            out.append(ch)
        i += 1
    if depth > 0:
        out.append("}" * depth)
    result = "".join(out)
    # Guard trailing bare ^ or _ right before end of math or closing brace.
    result = re.sub(r"([_^])\s*(?=(?:\}|\\end\{|\Z))", r"\1{}", result)
    return result


def _sanitize_math_tokens(math_text: str) -> str:
    """Translate non-ASCII math symbols and escape illegal &/%/# inside a math span."""
    out: list[str] = []
    env_stack: list[str] = []
    text_depths: list[int] = []
    brace_depth = 0
    i = 0
    n = len(math_text)

    while i < n:
        bm = _BEGIN_END_RE.match(math_text, i)
        if bm and not _is_escaped(math_text, i):
            kind, env = bm.group(1), bm.group(2)
            if kind == "begin":
                env_stack.append(env)
            elif env_stack and env_stack[-1] == env:
                env_stack.pop()
            out.append(bm.group(0))
            i = bm.end()
            continue

        tm = _TEXT_CMD_RE.match(math_text, i)
        if tm and not _is_escaped(math_text, i):
            out.append(tm.group(0))
            brace_depth += 1
            text_depths.append(brace_depth)
            i = tm.end()
            continue

        ch = math_text[i]
        in_text = bool(text_depths)

        if ch == "\\" and i + 1 < n:
            out.append(math_text[i:i + 2])
            i += 2
            continue
        if ch == "{":
            brace_depth += 1
            out.append(ch)
        elif ch == "}":
            if text_depths and brace_depth == text_depths[-1]:
                text_depths.pop()
            brace_depth = max(0, brace_depth - 1)
            out.append(ch)
        elif ch in ("%", "#"):
            out.append("\\" + ch)
        elif ch == "&":
            if in_text or not any(e in _ALIGNMENT_ENVS for e in env_stack):
                out.append(r"\&")
            else:
                out.append("&")
        elif ch == "_" and in_text:
            out.append(r"\_")
        elif not in_text and ch in _MATH_UNICODE_MAP:
            out.append(_MATH_UNICODE_MAP[ch])
        else:
            out.append(ch)
        i += 1

    return "".join(out)


def _split_trailing_aligned(math_text: str) -> list[str]:
    """Split \\begin{aligned}...\\end{aligned}\\delta p=... inside $$...$$ into separate blocks."""
    blocks: list[str] = []
    rest = math_text
    pattern = re.compile(
        r"^\s*(\\begin\{(?:aligned|gathered)\}.*?\\end\{(?:aligned|gathered)\})\s*(\S.*?)\s*$",
        re.DOTALL,
    )
    while True:
        m = pattern.match(rest)
        if not m:
            blocks.append(rest)
            break
        head, tail = m.group(1), m.group(2)
        if re.match(r"^(?:[.,;:]|\\(?:tag|label)\{)", tail):
            blocks.append(rest)
            break
        blocks.append(head)
        rest = tail
    return blocks


def _sanitize_math_block(inner: str, *, display: bool) -> str:
    cleaned = _balance_envs_in_math(inner, display=display)
    cleaned = _fix_wide_cases(cleaned)
    cleaned = _sanitize_math_tokens(cleaned)
    cleaned = _balance_braces_in_math(cleaned)
    cleaned = _balance_left_right(cleaned)
    if display:
        parts = _split_trailing_aligned(cleaned)
        if len(parts) > 1:
            return "\n\n".join(f"$${p.strip()}$$" for p in parts if p.strip())
        return f"$${cleaned}$$"
    return f"${cleaned}$"


def _extract_col_letters(col_spec: str) -> list[str]:
    """Return column alignment letters (l/c/r) outside @{...}, >{...}, etc."""
    letters: list[str] = []
    i = 0
    n = len(col_spec)
    while i < n:
        ch = col_spec[i]
        if ch in ("@", "!", ">", "<") and i + 1 < n:
            j = i + 1
            while j < n and col_spec[j].isspace():
                j += 1
            if j < n and col_spec[j] == "{":
                end = _find_matching_brace(col_spec, j)
                i = n if end == -1 else end + 1
                continue
        if ch in ("l", "c", "r"):
            letters.append(ch)
        elif ch in ("p", "m", "b") and i + 1 < n and col_spec[i + 1] == "{":
            end = _find_matching_brace(col_spec, i + 1)
            i = n if end == -1 else end + 1
            continue
        i += 1
    return letters


def _estimate_table_col_widths(body: str, ncols: int) -> list[int]:
    """Estimate visible character lengths per column from longtable rows."""
    max_lens = [8] * ncols
    for raw_row in re.split(r"\\\\", body):
        row = re.sub(
            r"\\(?:toprule|midrule|bottomrule|endfirsthead|endhead|endfoot|endlastfoot|hline|noalign\s*\{\})",
            "",
            raw_row,
        ).strip()
        if not row or r"\multicolumn" in row or "&" not in row:
            continue
        cells = row.split("&")
        if len(cells) != ncols:
            continue
        for idx, cell in enumerate(cells):
            visible = re.sub(r"\\[A-Za-z]+\*?|\{|\}", " ", cell)
            visible = " ".join(visible.split())
            max_lens[idx] = max(max_lens[idx], len(visible))
    return max_lens


def _clamp_longtable_block(block: str) -> str:
    """Bound longtable fractional column widths, set LTleft/LTright=0pt, and ensure \\endhead."""
    prefix = r"\begin{longtable}"
    idx = len(prefix)
    n = len(block)
    while idx < n and block[idx].isspace():
        idx += 1
    if idx < n and block[idx] == "[":
        close_br = block.find("]", idx + 1)
        if close_br != -1:
            idx = close_br + 1
            while idx < n and block[idx].isspace():
                idx += 1
    if idx >= n or block[idx] != "{":
        return "\\setlength{\\LTleft}{0pt}\\setlength{\\LTright}{0pt}\n" + block

    spec_end = _find_matching_brace(block, idx)
    if spec_end == -1:
        return "\\setlength{\\LTleft}{0pt}\\setlength{\\LTright}{0pt}\n" + block

    col_spec = block[idx + 1:spec_end]
    body = block[spec_end + 1:]

    new_spec = col_spec
    real_matches = list(re.finditer(r"\\real\{([0-9]+(?:\.[0-9]+)?)\}", col_spec))
    if real_matches:
        weights = [float(m.group(1)) for m in real_matches]
        total = sum(weights)
        if total > 0.96:
            scale = 0.96 / total
            new_spec = re.sub(
                r"\\real\{([0-9]+(?:\.[0-9]+)?)\}",
                lambda m: rf"\real{{{float(m.group(1)) * scale:.4f}}}",
                col_spec,
            )
    elif not re.search(r"(?:^|[^A-Za-z])[pmb]\{|[XY]", col_spec):
        cols = _extract_col_letters(col_spec)
        ncols = len(cols)
        if ncols >= 2:
            col_lens = _estimate_table_col_widths(body, ncols)
            if ncols >= 3 or sum(col_lens) > 60:
                clipped = [max(8, min(60, length)) for length in col_lens]
                raw_sum = float(sum(clipped))
                floor_w = 0.08 if ncols <= 10 else 0.96 / ncols
                weights = [max(floor_w, 0.96 * length / raw_sum) for length in clipped]
                w_sum = sum(weights)
                if w_sum > 0.96:
                    weights = [w * 0.96 / w_sum for w in weights]
                align_cmd = {"l": r"\raggedright", "c": r"\centering", "r": r"\raggedleft"}
                sep = 2 * max(0, ncols - 1)
                col_defs = [
                    f"  >{{{align_cmd[c]}\\arraybackslash}}p{{(\\linewidth - {sep}\\tabcolsep) * \\real{{{w:.4f}}}}}"
                    for c, w in zip(cols, weights)
                ]
                new_spec = "@{}\n" + "\n".join(col_defs) + "@{}"

    if r"\endhead" not in body:
        mid_m = re.search(r"\\midrule(?:\s*\\noalign\{\})?", body)
        if mid_m:
            body = body[:mid_m.end()] + "\n\\endhead" + body[mid_m.end():]
        else:
            top_m = re.search(r"\\toprule(?:\s*\\noalign\{\})?", body)
            if top_m:
                body = body[:top_m.end()] + "\n\\endhead" + body[top_m.end():]

    updated = block[:idx + 1] + new_spec + "}" + body
    return "\\setlength{\\LTleft}{0pt}\\setlength{\\LTright}{0pt}\n" + updated


def _find_env_span(text: str, env: str, start_idx: int) -> Optional[tuple[int, int]]:
    """Find balanced (begin_idx, end_idx) for `env` starting at or after `start_idx`."""
    begin_tok = f"\\begin{{{env}}}"
    end_tok = f"\\end{{{env}}}"
    pos = text.find(begin_tok, start_idx)
    if pos == -1:
        return None
    depth = 1
    cursor = pos + len(begin_tok)
    while depth > 0:
        nxt_b = text.find(begin_tok, cursor)
        nxt_e = text.find(end_tok, cursor)
        if nxt_e == -1:
            return None
        if nxt_b != -1 and nxt_b < nxt_e:
            depth += 1
            cursor = nxt_b + len(begin_tok)
        else:
            depth -= 1
            cursor = nxt_e + len(end_tok)
    return pos, cursor


def clamp_latex_tables(tex: str) -> str:
    """Protect Pandoc longtable and tabular blocks from horizontal margin clipping."""
    # Step 1: clamp longtable blocks and record their spans so nested tabulars stay untouched.
    out: list[str] = []
    protected_spans: list[tuple[int, int]] = []
    cursor = 0
    while True:
        span = _find_env_span(tex, "longtable", cursor)
        if span is None:
            out.append(tex[cursor:])
            break
        start, end = span
        # Avoid duplicating LTleft/LTright if already placed directly before.
        prior = tex[max(0, start - 90):start]
        out.append(tex[cursor:start])
        clamped = _clamp_longtable_block(tex[start:end])
        if r"\LTleft" in prior:
            clamped = clamped.split("\n", 1)[1] if clamped.startswith(r"\setlength{\LTleft}") else clamped
        res_start = sum(len(s) for s in out)
        out.append(clamped)
        protected_spans.append((res_start, res_start + len(clamped)))
        cursor = end
    stage1 = "".join(out)

    # Step 2: wrap standalone tabular blocks outside longtable in \adjustbox{max width=\linewidth}.
    out2: list[str] = []
    cursor = 0
    while True:
        span = _find_env_span(stage1, "tabular", cursor)
        if span is None:
            out2.append(stage1[cursor:])
            break
        start, end = span
        if any(a <= start < b for a, b in protected_spans):
            out2.append(stage1[cursor:end])
            cursor = end
            continue
        prior = stage1[max(0, start - 80):start]
        out2.append(stage1[cursor:start])
        if re.search(r"\\(?:adjustbox|resizebox)\b", prior):
            out2.append(stage1[start:end])
        else:
            out2.append("\\noindent\\adjustbox{max width=\\linewidth}{%\n" + stage1[start:end] + "}")
        cursor = end
    return "".join(out2)


def _run_pandoc(markdown_text: str, *, reader: str = "markdown", writer: str = "latex") -> str:
    res = subprocess.run(
        ["pandoc", "-f", reader, "-t", writer, "--no-highlight", "--wrap=none"],
        input=markdown_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or f"pandoc exited with code {res.returncode}")
    return res.stdout


def select_page_numbers(numbers, spec: str) -> set[int]:
    """Validate one-based ranges against the available source pages."""
    selected = set()
    for part in spec.split(","):
        match = re.fullmatch(r"\s*([0-9]{1,8})(?:\s*-\s*([0-9]{0,8}))?\s*", part)
        if not match:
            raise ValueError("Use page ranges such as 1-3,5 or 7-.")
        first = int(match[1])
        last = first if match[2] is None else int(match[2] or numbers[-1])
        if not 1 <= first <= last <= numbers[-1] or last - first >= len(numbers):
            raise ValueError(f"Invalid or unavailable page range {part!r}.")
        selected.update(range(first, last + 1))
    missing = selected.difference(numbers)
    if missing:
        raise ValueError(f"Page {min(missing)} is missing from the extraction.")
    return selected
