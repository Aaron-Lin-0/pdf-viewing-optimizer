"""Score complete, independently reviewed Markdown pages. Never load a model or change a bundle.

Schema v3 builds on v2 by:
- Keeping caption and comment math isolated from body equation recall while
  scoring source captions/comments against matching reference entries (so
  identical legitimate caption math is NOT flagged as leakage, and omitted,
  altered, duplicated, reordered, or hallucinated captions are evaluated).
- Separately parsing and evaluating HTML tables (structure, row/column order and
  multiplicity, cell text/numbers, and math inside cells) without letting table
  cells satisfy missing body equations.
- Treating unsupported or unscored structures (e.g., ``colspan``/``rowspan``,
  nested or unclosed tables, Markdown pipe tables, LaTeX ``tabular``/``longtable``,
  ``<img>`` tags, or matched Mermaid blocks) as ``unknown`` rather than ``exact_literal``.
- Using the existing sequence-alignment DP backtracking for per-equation
  diagnostic alignment after inserted/deleted equations.

Legacy keys (``totals.math_edits``, ``metrics.exact_equation_recall``,
``metrics.page_flag_recall``, ``metrics.page_flag_precision``, etc.) are kept
for backward compatibility; see ``compatibility`` in the output JSON for exact
differences from schema v1/v2.
"""
import argparse
from collections import Counter
from fractions import Fraction
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import unicodedata

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from notebook_export.localvault_notebook_score import (
    DOT_TOKENS,
    FRAME_CMDS,
    GROUPS,
    SIGN_TOKENS,
    UNARY_ACCENTS,
    normalize,
    tokenize_strict,
)
from notebook_export.localvault_ocria_benchmark import MATH, math_value

SCHEMA_VERSION = 3

_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.S)
_IMAGE_RE = re.compile(r"!\[((?:\\.|[^\]\n])*)\](?:\([^)\n]*\))?")
_MERMAID_RE = re.compile(r"```mermaid[ \t]*\r?\n(.*?)```", re.I | re.S)
_TABLE_RE = re.compile(r"<table\b.*?</table>", re.I | re.S)
_UNCLOSED_TABLE_RE = re.compile(r"</?table\b", re.I)
_MD_PIPE_TABLE_RE = re.compile(
    r"(?m)^[ \t]*\|?[^\n|]+\|[^\n]*\n"
    r"[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)+\|?[ \t]*"
    r"(?:\n[ \t]*\|?[^\n|]+\|[^\n]*)*"
)
_LATEX_TABULAR_RE = re.compile(r"\\begin\{(?:tabular\*?|tabularx|tabulary|longtable|supertabular)\}")
_LATEX_UNWRAPPED_ARRAY_RE = re.compile(r"\\begin\{array\}")
_HTML_IMG_RE = re.compile(r"<img\b", re.I)
_OUTER_MD_FENCE_RE = re.compile(r"^\s*\x60{3}markdown[ \t]*\n(.*?)\n\x60{3}\s*$", re.I | re.S)
_NUM_TOKEN_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_TABLE_BENIGN_TAGS = {"b", "strong", "i", "em", "u", "mark", "span", "sub", "sup", "code", "br", "small"}
_TABLE_SECTION_TAGS = {"thead", "tbody", "tfoot"}
_TABLE_ALL_SUPPORTED_TAGS = _TABLE_BENIGN_TAGS | _TABLE_SECTION_TAGS | {"table", "tr", "th", "td", "caption"}
_MULTILINE_ENV_RE = re.compile(
    r"^\\begin\{(aligned|gathered|align\*?|gather\*?|multline\*?|split)\}(.*)\\end\{\1\}$",
    re.S,
)
_AMBIGUOUS_DASHES = ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014")
_VECTOR_CMDS = {r"\vec", r"\overrightarrow", r"\hat", r"\widehat", r"\mathbf", r"\boldsymbol"}
_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|without|neither|nor|cannot|can't|don't|doesn't|didn't|"
    r"isn't|aren't|wasn't|weren't|won't|wouldn't|shouldn't|couldn't|non-[a-z]+)\b",
    re.I,
)
_DIAGRAM_CLAIM_PATTERNS = (
    ("equation_in_caption", re.compile(r"(?i)\bequation\b|[=≈≠<>≤≥]|\\frac|\\dot|\\vec|\\int|\\sum")),
    (
        "numeric_claim_in_caption",
        re.compile(
            r"(?i)(?:\(\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*\)|"
            r"(?:at|from|to|is|equals?|value|peak|max(?:imum)?|min(?:imum)?|slope|intercept|"
            r"area|angle|ratio|length|height|width|radius|force|temp(?:erature)?|pressure|"
            r"velocity|speed|time)\s*(?:of|is|=|≈|at|:)?\s*[-+]?\d+(?:\.\d+)?|"
            r"\d+(?:\.\d+)?\s*(?:°|deg|%|rad|m/s|N|Pa|J|W|kg|cm|mm|m\b|s\b|Hz|V|A))"
        ),
    ),
    (
        "qualitative_graph_claim",
        re.compile(
            r"(?i)\b(?:tangent|secant|minimum|maximum|local\s+min|local\s+max|intercept|slope|"
            r"concave|convex|inflection|asymptote|linear|quadratic|exponential|logarithmic|"
            r"sinusoidal|monotonic|increasing|decreasing|rising|falling|peak|valley|"
            r"zero\s+crossing|area\s+under|proportional|converges?|diverges?|clockwise|"
            r"counter-?clockwise|perpendicular|parallel|symmetric)\b"
        ),
    ),
)

_WARNING_CATEGORIES = {
    "sign": {"sign", "sign_mismatch", "omitted_intermediate_sign"},
    "dot": {"dot", "dot_derivative_mismatch", "derivative"},
    "accent": {"accent", "vector", "vector_or_accent_mismatch", "vector_or_frame_superscript_mismatch", "frame_superscript"},
    "boxed": {"boxed", "boxed_frame_mismatch", "frame"},
    "denominator": {"denominator", "denominator_grouping_error", "fraction", "grouping"},
    "order": {"order", "reordered", "reordered_equations"},
    "diagram": {"diagram", "figure", "caption", "mermaid", "unsupported_diagram_claim", "comment_or_caption_math_leak", "omitted_caption", "extra_caption", "caption_mismatch", "duplicated_caption", "reordered_captions"},
    "table": {"table", "omitted_table", "extra_table", "duplicated_table", "reordered_tables", "table_cell_mismatch", "table_numeric_mismatch", "table_math_mismatch", "table_structure_mismatch", "table_caption_mismatch", "omitted_table_row", "extra_table_row", "duplicated_table_row", "reordered_table_rows", "unsupported_table_structure"},
    "prose": {"prose", "negation", "short_negation_flip"},
    "incomplete": {"incomplete", "truncation", "truncated", "unbalanced_or_truncated_math", "unclosed", "incomplete_output"},
    "semantic": {"semantic", "silent_source_error_fix", "arithmetic"},
    "term": {"term", "missing_or_extra_term", "omission", "omitted", "extra", "duplicate", "duplicated"},
}
_KIND_TO_CATEGORY = {
    alias: cat for cat, aliases in _WARNING_CATEGORIES.items() for alias in aliases
}


def distance(a, b):
    """Exact edit distance by bit-parallel dynamic programming."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    # Exact common prefix and suffix trimming (safe because only the scalar distance is returned).
    start = 0
    limit = la if la < lb else lb
    while start < limit and a[start] == b[start]:
        start += 1
    end_a, end_b = la, lb
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a -= 1
        end_b -= 1
    if start or end_a != la or end_b != lb:
        a = a[start:end_a]
        b = b[start:end_b]
    if len(a) > len(b):
        a, b = b, a
    if not a:
        return len(b)
    masks = {}
    for i, char in enumerate(a):
        masks[char] = masks.get(char, 0) | (1 << i)
    pos, neg, score = ~0, 0, len(a)
    high = 1 << (score - 1)
    for char in b:
        eq = masks.get(char, 0)
        diagonal = (((eq & pos) + pos) ^ pos) | eq | neg
        up = neg | ~(diagonal | pos)
        down = diagonal & pos
        score += bool(up & high) - bool(down & high)
        up = (up << 1) | 1
        pos = (down << 1) | ~(diagonal | up)
        neg = up & diagonal
    return score


def lcs_length(a, b):
    """Exact longest common subsequence length for ordered multiplicity scoring."""
    if not a or not b:
        return 0
    if a == b:
        return len(a)
    la, lb = len(a), len(b)
    start = 0
    limit = la if la < lb else lb
    while start < limit and a[start] == b[start]:
        start += 1
    end_a, end_b = la, lb
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a -= 1
        end_b -= 1
    shared = start + (la - end_a)
    a = a[start:end_a]
    b = b[start:end_b]
    if not a or not b:
        return shared
    if len(a) < len(b):
        a, b = b, a
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b, 1):
            if x == y:
                cur.append(prev[j - 1] + 1)
            else:
                cur.append(cur[-1] if cur[-1] >= prev[j] else prev[j])
        prev = cur
    return shared + prev[-1]


def align_equation_sequences(ref_eqs, hyp_eqs):
    """Align equation token sequences with exact DP backtracking (no ``<end>`` token).

    Returns ``(total_edits, ops)`` where each op is a tuple
    ``(kind, ref_idx_or_None, hyp_idx_or_None)`` with ``kind`` in
    ``("match_or_sub", "delete", "insert")`` and 0-based indices.

    Optimizations preserve exact edit totals, alignment positions, and the
    original deterministic tie-break priority (``match_or_sub > delete > insert``):
    - Exact common suffix trimming (provably tie-break exact under the edit
      distance triangle inequality; common prefix trimming is intentionally NOT
      used because it alters tie-breaks on repeated/prefix-overlapping equations).
    - Exact equality fast path and per-call symmetric distance cache.
    - Exact cost-bounded sparse DP using a valid O(m + n) greedy upper bound and
      the admissible remaining-token-count lower bound ``abs(rem_ref - rem_hyp)``.
      Worst-case complexity remains O(m * n) when optimal edit distance is large.
    """
    m, n = len(ref_eqs), len(hyp_eqs)
    # Exact common suffix trimming preserves tie-break-exact backtracking.
    suffix = 0
    while m > 0 and n > 0 and ref_eqs[m - 1] == hyp_eqs[n - 1]:
        m -= 1
        n -= 1
        suffix += 1
    if m == 0 or n == 0:
        ops = []
        total = 0
        for i in range(m):
            total += len(ref_eqs[i])
            ops.append(("delete", i, None))
        for j in range(n):
            total += len(hyp_eqs[j])
            ops.append(("insert", None, j))
        for k in range(suffix):
            ops.append(("match_or_sub", m + k, n + k))
        return total, ops

    dist_cache = {}

    def cached_dist(a, b):
        if a == b:
            return 0
        if isinstance(a, tuple) and isinstance(b, tuple):
            key = (a, b) if a <= b else (b, a)
            cached = dist_cache.get(key)
            if cached is not None:
                return cached
            val = distance(a, b)
            dist_cache[key] = val
            return val
        return distance(a, b)

    # Precompute remaining token counts for the admissible lower bound
    # h(i, j) = abs(rem_ref[i] - rem_hyp[j]) <= OPT(ref[i:m], hyp[j:n]).
    rem_ref = [0] * (m + 1)
    for i in range(m - 1, -1, -1):
        rem_ref[i] = rem_ref[i + 1] + len(ref_eqs[i])
    rem_hyp = [0] * (n + 1)
    for j in range(n - 1, -1, -1):
        rem_hyp[j] = rem_hyp[j + 1] + len(hyp_eqs[j])

    # Compute a tight, valid upper bound U via a greedy O(m + n) walk with 1-step lookahead.
    upper = 0
    gi = 0
    gj = 0
    while gi < m and gj < n:
        r_cur = ref_eqs[gi]
        h_cur = hyp_eqs[gj]
        if r_cur == h_cur:
            gi += 1
            gj += 1
            continue
        rem_r = m - gi
        rem_h = n - gj
        if rem_r > rem_h and gi + 1 < m and ref_eqs[gi + 1] == h_cur:
            upper += len(r_cur)
            gi += 1
        elif rem_h > rem_r and gj + 1 < n and r_cur == hyp_eqs[gj + 1]:
            upper += len(h_cur)
            gj += 1
        elif gi + 1 < m and gj + 1 < n and ref_eqs[gi + 1] == hyp_eqs[gj + 1]:
            upper += cached_dist(r_cur, h_cur)
            gi += 1
            gj += 1
        elif gi + 1 < m and ref_eqs[gi + 1] == h_cur:
            upper += len(r_cur)
            gi += 1
        elif gj + 1 < n and r_cur == hyp_eqs[gj + 1]:
            upper += len(h_cur)
            gj += 1
        else:
            upper += cached_dist(r_cur, h_cur)
            gi += 1
            gj += 1
    if gi < m:
        upper += rem_ref[gi]
    if gj < n:
        upper += rem_hyp[gj]

    # Exact cost-bounded sparse DP (op codes: 0=match_or_sub, 1=delete, 2=insert).
    rr0 = rem_ref[0]
    prev_dp = {}
    cost = 0
    for j in range(n + 1):
        if cost > upper:
            break
        if cost + abs(rr0 - rem_hyp[j]) <= upper:
            prev_dp[j] = cost
        if j < n:
            cost += len(hyp_eqs[j])

    back = [None] * (m + 1)
    for i in range(1, m + 1):
        ref_row = ref_eqs[i - 1]
        rlen = len(ref_row)
        rri = rem_ref[i]
        cur_dp = {}
        row_back = {}
        p_keys = sorted(prev_dp)
        pn = len(p_keys)
        pi = 0
        j = -1
        while True:
            next_j = n + 1
            if j in cur_dp and j + 1 <= n:
                next_j = j + 1
            while pi < pn and p_keys[pi] < j:
                pi += 1
            if pi < pn:
                pk = p_keys[pi]
                if pk > j:
                    if pk < next_j:
                        next_j = pk
                else:
                    if pk + 1 <= n and pk + 1 < next_j:
                        next_j = pk + 1
                    if pi + 1 < pn and p_keys[pi + 1] < next_j:
                        next_j = p_keys[pi + 1]
            if next_j > n:
                break
            j = next_j
            limit = upper - abs(rri - rem_hyp[j])
            if limit < 0:
                continue
            best = None
            op = None
            if j > 0:
                p_sub = prev_dp.get(j - 1)
                if p_sub is not None and p_sub <= limit:
                    cand = p_sub + cached_dist(ref_row, hyp_eqs[j - 1])
                    if cand <= limit:
                        best = cand
                        op = 0
            p_del = prev_dp.get(j)
            if p_del is not None:
                cand = p_del + rlen
                if cand <= limit and (best is None or cand < best):
                    best = cand
                    op = 1
            if j > 0:
                p_ins = cur_dp.get(j - 1)
                if p_ins is not None:
                    cand = p_ins + len(hyp_eqs[j - 1])
                    if cand <= limit and (best is None or cand < best):
                        best = cand
                        op = 2
            if op is not None:
                cur_dp[j] = best
                row_back[j] = op
        prev_dp = cur_dp
        back[i] = row_back

    ops = []
    i, j = m, n
    while i > 0 or j > 0:
        if i == 0:
            ops.append(("insert", None, j - 1))
            j -= 1
            continue
        op = back[i][j]
        if op == 0:
            ops.append(("match_or_sub", i - 1, j - 1))
            i -= 1
            j -= 1
        elif op == 1:
            ops.append(("delete", i - 1, None))
            i -= 1
        else:
            ops.append(("insert", None, j - 1))
            j -= 1
    ops.reverse()
    for k in range(suffix):
        ops.append(("match_or_sub", m + k, n + k))
    return prev_dp[n], ops


def aligned_math_edits(ref_eqs, hyp_eqs):
    """Sequence-aligned total token edit distance across equations (no ``<end>`` token).

    Prevents both denominator dilution from separator markers and false merges
    across adjacent equation boundaries.
    """
    edits, _ = align_equation_sequences(ref_eqs, hyp_eqs)
    return edits


def _extract_brace_arg(tokens, start):
    """Read a single TeX argument starting at ``start``."""
    if start >= len(tokens):
        return None, start
    if tokens[start] != "{":
        return (tokens[start],), start + 1
    depth = 0
    for i in range(start, len(tokens)):
        if tokens[i] == "{":
            depth += 1
        elif tokens[i] == "}":
            depth -= 1
            if depth == 0:
                return tokens[start + 1 : i], i + 1
    return None, len(tokens)


def _has_balanced_delimiters(tokens):
    stack = []
    for tok in tokens:
        if tok in GROUPS:
            stack.append(GROUPS[tok])
        elif tok in GROUPS.values():
            if not stack or stack.pop() != tok:
                return False
    return not stack


def _strip_outer_delims(expr):
    t = expr.strip()
    for left, right in (("$$", "$$"), ("$", "$"), (r"\[", r"\]"), (r"\(", r"\)")):
        if t.startswith(left) and t.endswith(right) and len(t) >= len(left) + len(right):
            return t[len(left) : -len(right)].strip()
    return t


def _split_math_lines(expr):
    """Split multi-line display environments on top-level ``\\\\`` while keeping matrices intact."""
    inner = _strip_outer_delims(expr)
    m = _MULTILINE_ENV_RE.fullmatch(inner)
    body = m.group(2) if m else inner
    lines = []
    cur = []
    depth = 0
    i = 0
    n = len(body)
    while i < n:
        if body[i : i + 2] == r"\\" and depth == 0:
            line = "".join(cur).strip()
            if line:
                lines.append(line)
            cur = []
            i += 2
            continue
        if body.startswith(r"\begin{", i):
            depth += 1
            cur.append(body[i])
        elif body.startswith(r"\end{", i):
            depth = max(0, depth - 1)
            cur.append(body[i])
        elif body[i] == "{":
            depth += 1
            cur.append(body[i])
        elif body[i] == "}":
            depth = max(0, depth - 1)
            cur.append(body[i])
        elif body[i] == "&" and depth == 0 and m and (i == 0 or body[i-1] != "\\"):
            # Strip top-level alignment tabs only; preserve column separators inside matrices/cases/arrays.
            cur.append(" ")
        else:
            cur.append(body[i])
        i += 1
    tail = "".join(cur).strip()
    if tail:
        lines.append(tail)
    return lines


def _extract_math_from_text(text):
    exprs = []
    for m in MATH.finditer(text):
        val = math_value(m).strip()
        if val:
            exprs.append(val)
    return exprs


def _extract_comment_math(comments, captions):
    leaked = []
    for blob in (*comments, *captions):
        leaked.extend(_extract_math_from_text(blob))
    return leaked


def _has_unclosed_math_in_text(text):
    remainder = MATH.sub(" ", text)
    return bool(
        re.search(r"(?<!\\)\$\$", remainder)
        or _is_odd_unescaped_dollars(remainder)
        or remainder.count(r"\[") != remainder.count(r"\]")
        or remainder.count(r"\(") != remainder.count(r"\)")
        or _has_unclosed_math_env(remainder)
    )


class _SimpleHTMLTableParser(HTMLParser):
    """Conservative stdlib parser for flat HTML tables.

    Marks nested tables, colspan/rowspan != 1, unclosed/mismatched structural
    tags, or unknown tags as unsupported so they evaluate to ``unknown`` instead
    of being silently treated as exact.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.table_depth = 0
        self.current_row = None
        self.current_cell = None
        self.in_caption = False
        self.caption_parts = []
        self.rows = []
        self.unsupported_reasons = []
        self.saw_table = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if t == "table":
            if self.table_depth > 0:
                self.unsupported_reasons.append("nested_table")
            self.table_depth += 1
            self.saw_table = True
            return
        if self.table_depth != 1:
            return
        if t not in _TABLE_ALL_SUPPORTED_TAGS:
            self.unsupported_reasons.append(f"unsupported_tag:{t}")
            return
        if t == "caption":
            if self.in_caption:
                self.unsupported_reasons.append("nested_caption")
            self.in_caption = True
            return
        if t == "tr":
            if self.current_row is not None:
                self.unsupported_reasons.append("unclosed_row")
                self.rows.append(self.current_row)
            self.current_row = []
            return
        if t in ("td", "th"):
            if self.current_row is None:
                self.unsupported_reasons.append("cell_outside_row")
                self.current_row = []
            if self.current_cell is not None:
                self.unsupported_reasons.append("unclosed_cell")
                self.current_row.append(self.current_cell)
            for span_attr in ("colspan", "rowspan"):
                val = attr_map.get(span_attr, "").strip()
                if val and val != "1":
                    self.unsupported_reasons.append(f"{span_attr}:{val}")
            self.current_cell = {"tag": t, "parts": []}
            return
        if t == "br" and self.current_cell is not None:
            self.current_cell["parts"].append(" ")
        elif t == "br" and self.in_caption:
            self.caption_parts.append(" ")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "table":
            if self.current_cell is not None:
                self.unsupported_reasons.append("unclosed_cell")
                if self.current_row is not None:
                    self.current_row.append(self.current_cell)
                self.current_cell = None
            if self.current_row is not None:
                self.unsupported_reasons.append("unclosed_row")
                self.rows.append(self.current_row)
                self.current_row = None
            if self.in_caption:
                self.unsupported_reasons.append("unclosed_caption")
                self.in_caption = False
            self.table_depth = max(0, self.table_depth - 1)
            return
        if self.table_depth != 1:
            return
        if t == "caption":
            if not self.in_caption:
                self.unsupported_reasons.append("unexpected_caption_end")
            self.in_caption = False
        elif t in ("td", "th"):
            if self.current_cell is None or self.current_cell["tag"] != t:
                self.unsupported_reasons.append(f"mismatched_cell_end:{t}")
            else:
                self.current_row.append(self.current_cell)
                self.current_cell = None
        elif t == "tr":
            if self.current_cell is not None:
                self.unsupported_reasons.append("unclosed_cell")
                self.current_row.append(self.current_cell)
                self.current_cell = None
            if self.current_row is None:
                self.unsupported_reasons.append("unexpected_row_end")
            else:
                self.rows.append(self.current_row)
                self.current_row = None

    def handle_data(self, data):
        if self.table_depth != 1:
            return
        if self.current_cell is not None:
            self.current_cell["parts"].append(data)
        elif self.in_caption:
            self.caption_parts.append(data)


def _parse_html_table(html_str):
    parser = _SimpleHTMLTableParser()
    parser.feed(html_str)
    parser.close()
    if not parser.saw_table:
        parser.unsupported_reasons.append("missing_table_tag")
    if parser.table_depth != 0:
        parser.unsupported_reasons.append("unclosed_table")
    caption_raw = " ".join("".join(parser.caption_parts).split())
    rows = []
    for raw_row in parser.rows:
        cells = []
        for raw_cell in raw_row:
            text = " ".join("".join(raw_cell["parts"]).split())
            math_raw = _extract_math_from_text(text)
            prose = " ".join(MATH.sub(" ", text).split())
            cells.append(
                {
                    "tag": raw_cell["tag"],
                    "raw_text": text,
                    "prose_text": prose,
                    "math_raw": math_raw,
                    "math_norm": tuple(normalize(e) for e in math_raw),
                    "math_strict": tuple(tokenize_strict(e) for e in math_raw),
                    "has_unclosed_math": _has_unclosed_math_in_text(text),
                }
            )
        rows.append(cells)
    row_strict_keys = tuple(
        tuple((c["tag"], c["raw_text"]) for c in row) for row in rows
    )
    row_norm_keys = tuple(
        tuple((c["tag"], c["prose_text"], c["math_norm"]) for c in row) for row in rows
    )
    return {
        "raw_html": html_str,
        "supported": not parser.unsupported_reasons,
        "unsupported_reasons": list(dict.fromkeys(parser.unsupported_reasons)),
        "caption": caption_raw,
        "rows": rows,
        "shape": (len(rows), tuple(len(r) for r in rows)),
        "row_strict_keys": row_strict_keys,
        "row_norm_keys": row_norm_keys,
        "strict_key": (caption_raw, row_strict_keys),
        "norm_key": (caption_raw, row_norm_keys),
        "has_unclosed_math": any(c["has_unclosed_math"] for row in rows for c in row),
    }


def _parse_caption_entry(raw_caption):
    text = " ".join(raw_caption.split())
    math_raw = _extract_math_from_text(text)
    prose = " ".join(MATH.sub(" ", text).split())
    return {
        "raw_text": text,
        "prose_text": prose,
        "math_raw": math_raw,
        "math_norm": tuple(normalize(e) for e in math_raw),
        "math_strict": tuple(tokenize_strict(e) for e in math_raw),
        "strict_key": text,
        "norm_key": (prose, tuple(normalize(e) for e in math_raw)),
    }


def _is_odd_unescaped_dollars(text):
    count = 0
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "$":
            count += 1
        i += 1
    return (count % 2) == 1


def _has_unclosed_math_env(text):
    begins = Counter()
    ends = Counter()
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            if i + 1 < n and text[i + 1] == "\\":
                i += 2
                continue
            m = re.match(r"\\(begin|end)\{([A-Za-z*]+)\}", text[i:])
            if m:
                if m.group(1) == "begin":
                    begins[m.group(2)] += 1
                else:
                    ends[m.group(2)] += 1
                i += m.end()
                continue
        i += 1
    return begins != ends


def parse_page(raw):
    """Parse Markdown strictly, separating body equations from metadata surfaces."""
    text = unicodedata.normalize("NFC", raw.replace("\r\n", "\n").replace("\r", "\n"))
    m = _OUTER_MD_FENCE_RE.match(text)
    if m:
        text = m.group(1)

    figure_comments = [c.strip() for c in _COMMENT_RE.findall(text)]
    figure_captions = [cap.strip() for cap in _IMAGE_RE.findall(text)]
    comment_math = [expr for c in figure_comments for expr in _extract_math_from_text(c)]
    caption_math = [expr for cap in figure_captions for expr in _extract_math_from_text(cap)]
    comment_or_caption_math = [*comment_math, *caption_math]
    caption_entries = [_parse_caption_entry(cap) for cap in figure_captions]

    # Strip metadata surfaces BEFORE extracting body math so comment/caption/table math
    # can NEVER satisfy body equations.
    body = _COMMENT_RE.sub(" ", text)
    body = _IMAGE_RE.sub(" ", body)
    mermaid_blocks = [b.strip() for b in _MERMAID_RE.findall(body)]
    body = _MERMAID_RE.sub(" ", body)
    table_blocks = [t.strip() for t in _TABLE_RE.findall(body)]
    parsed_tables = [_parse_html_table(t) for t in table_blocks]
    body = _TABLE_RE.sub(" ", body)

    raw_math = []
    eq_strings = []
    for match in MATH.finditer(body):
        val = math_value(match).strip()
        raw_math.append(val)
        eq_strings.extend(_split_math_lines(val))

    remainder = MATH.sub(" ", body)

    # Detect unsupported/unscored structures left in the remaining body text
    unsupported_structures = []
    if _UNCLOSED_TABLE_RE.search(body):
        unsupported_structures.append("unclosed_html_table")
    if _MD_PIPE_TABLE_RE.search(body):
        unsupported_structures.append("markdown_pipe_table")
    if _LATEX_TABULAR_RE.search(body) or _LATEX_UNWRAPPED_ARRAY_RE.search(remainder):
        unsupported_structures.append("latex_tabular")
    if _HTML_IMG_RE.search(body):
        unsupported_structures.append("html_img_tag")
    unclosed_math = _has_unclosed_math_in_text(body)
    ambiguous_dashes = [ch for ch in _AMBIGUOUS_DASHES if ch in body]
    incomplete_sentinel = bool(re.search(r"\bNO_CONTENT_HERE\b", remainder))

    prose_clean = re.sub(r"<[^>]*>", " ", remainder, flags=re.S)
    prose_clean = re.sub(r"(?m)^(?:\x60{3}(?:markdown)?|#{1,6}\s+)", "", prose_clean)
    prose_lines = [" ".join(line.split()) for line in prose_clean.splitlines() if line.strip()]
    prose_text = " ".join(prose_clean.split())

    return {
        "prose_text": prose_text,
        "prose_lines": prose_lines,
        "raw_equations": eq_strings,
        "equations": [normalize(e) for e in eq_strings],
        "strict_equations": [tokenize_strict(e) for e in eq_strings],
        "raw_math_blocks": raw_math,
        "figure_comments": figure_comments,
        "figure_captions": figure_captions,
        "caption_entries": caption_entries,
        "comment_math": comment_math,
        "caption_math": caption_math,
        "mermaid_blocks": mermaid_blocks,
        "table_blocks": table_blocks,
        "tables": parsed_tables,
        "unsupported_structures": unsupported_structures,
        "comment_or_caption_math": comment_or_caption_math,
        "unclosed_math": unclosed_math,
        "ambiguous_dashes": ambiguous_dashes,
        "incomplete_sentinel": incomplete_sentinel,
    }


def parts(raw):
    """Return ``(prose_text, normalized_body_equations)`` with metadata stripped first."""
    parsed = parse_page(raw)
    return parsed["prose_text"], parsed["equations"]


def symbols(rows):
    """Flatten equation token rows WITHOUT ``<end>`` separator markers."""
    return [s for row in rows for s in row]


def _legacy_symbols_with_end(rows):
    """Deprecated v1 flattening with ``<end>`` separator tokens (kept for audit diff only)."""
    return [s for row in rows for s in (*row, "<end>")]


# ---------------------------------------------------------------------------
# Structural math feature extractors (signs, dots, accents, boxed frames,
# coordinate-frame superscripts, denominator grouping)
# ---------------------------------------------------------------------------

def _extract_boxed_frames(tokens):
    frames = []
    out = []
    i = 0
    n = len(tokens)
    while i < n:
        if tokens[i] in FRAME_CMDS:
            cmd = tokens[i]
            arg, nxt = _extract_brace_arg(tokens, i + 1)
            if arg is None:
                out.append(cmd)
                i += 1
                continue
            frames.append((cmd, arg))
            sub_frames, sub_clean = _extract_boxed_frames(arg)
            frames.extend(sub_frames)
            out.extend(sub_clean)
            i = nxt
        else:
            out.append(tokens[i])
            i += 1
    return frames, tuple(out)


def _extract_dot_derivatives(tokens):
    found = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in (r"\dot", r"\ddot", r"\dddot"):
            arg, nxt = _extract_brace_arg(tokens, i + 1)
            if arg is not None:
                found.append((tok, arg))
                i = nxt
                continue
        if tok in ("'", r"\prime"):
            base = (tokens[i - 1],) if i > 0 else ()
            primes = 1
            j = i + 1
            while j < n and tokens[j] in ("'", r"\prime"):
                primes += 1
                j += 1
            found.append((f"prime*{primes}", base))
            i = j
            continue
        i += 1
    return found


def _extract_accents(tokens):
    found = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in UNARY_ACCENTS and tok not in (r"\dot", r"\ddot", r"\dddot"):
            arg, nxt = _extract_brace_arg(tokens, i + 1)
            if arg is not None:
                found.append((tok, arg))
                i = nxt
                continue
        i += 1
    return found


def _is_frame_label(arg):
    """Return True if a superscript argument looks like a coordinate frame label (not a numeric power)."""
    if not arg:
        return False
    joined = "".join(arg)
    # Exclude pure numeric powers like 2, 3, -1, 1/2
    if re.fullmatch(r"-?\d+(?:\.\d+)?(?:/\d+)?", joined):
        return False
    # Accept uppercase frame letters (A, B, N, E, I, ...), relative frames (B/N),
    # parenthesized frame tags ((B), (I)), or calligraphic/roman frame symbols.
    if re.fullmatch(r"\(?[A-Z](?:/[A-Z0-9]+)?\)?", joined):
        return True
    if any(t in (r"\mathcal", r"\mathrm", r"\mathbf", r"\mathfrak", r"\prime") for t in arg):
        return True
    if re.fullmatch(r"[A-Za-z]'?", joined) and joined[0].isupper():
        return True
    if "/" in arg and all(re.fullmatch(r"[A-Za-z0-9'()]+", t) for t in arg if t != "/"):
        return True
    return False


def _extract_vector_frame_superscripts(tokens):
    r"""Extract coordinate-frame superscripts (pre- and post-superscripts on vectors/tensors).

    Captures forms such as ``^{B}\vec{r}``, ``{}^N\mathbf{v}``, ``\vec{r}^{B}``,
    ``\vec{\omega}^{B/N}``, ``\mathbf{F}^{\mathcal{B}}``, ``R_B^A``, ``v^{(I)}``.
    Plain numeric exponents (``v^2``, ``x^{-1}``) are excluded so algebraic powers
    are never mislabeled as coordinate frames.
    """
    frames = []
    i = 0
    n = len(tokens)
    while i < n:
        if tokens[i] == "^":
            arg, nxt = _extract_brace_arg(tokens, i + 1)
            if arg is not None and _is_frame_label(arg):
                # Check if pre-superscript (attached to following symbol/vector)
                if i == 0 or tokens[i - 1] in ("=", "+", "-", "*", "/", "(", "[", "{", ",", ";", r"\times", r"\cdot") or (
                    i >= 2 and tokens[i - 2] == "{" and tokens[i - 1] == "}"
                ):
                    target = tokens[nxt : min(n, nxt + 3)]
                    frames.append(("pre", arg, target))
                else:
                    # Post-superscript: locate base symbol (skipping optional subscript _X)
                    b = i - 1
                    if b >= 0 and tokens[b] == "}":
                        depth = 0
                        while b >= 0:
                            if tokens[b] == "}":
                                depth += 1
                            elif tokens[b] == "{":
                                depth -= 1
                                if depth == 0:
                                    b -= 1
                                    break
                            b -= 1
                    if b >= 0 and tokens[b] == "_":
                        b -= 1
                    elif b >= 1 and tokens[b - 1] == "_":
                        b -= 2
                    start_base = max(0, b - 1) if b >= 1 and tokens[b - 1] in _VECTOR_CMDS else max(0, b)
                    target = tokens[start_base : max(start_base, b + 1)]
                    frames.append(("post", arg, target))
                i = nxt
                continue
        i += 1
    return frames


def _extract_fractions_and_slashes(tokens):
    fracs = []
    slashes = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == r"\frac":
            num, nxt = _extract_brace_arg(tokens, i + 1)
            den, nxt2 = _extract_brace_arg(tokens, nxt) if num is not None else (None, nxt)
            if num is not None and den is not None:
                fracs.append((num, den))
                i = nxt2
                continue
        elif tok == "/":
            prev = tokens[i - 1 : i] if i > 0 else ()
            after = tokens[i + 1 : min(n, i + 6)]
            slashes.append((prev, after))
        i += 1
    return {"fracs": fracs, "slashes": slashes}


def _split_top_level_additive(tokens):
    terms = []
    depth = 0
    sign = "+"
    cur = []
    for tok in tokens:
        if tok in GROUPS:
            depth += 1
            cur.append(tok)
        elif tok in GROUPS.values():
            depth -= 1
            if depth < 0:
                return None
            cur.append(tok)
        elif depth == 0 and tok in ("+", "-"):
            if cur:
                terms.append((sign, tuple(cur)))
                cur = []
            elif terms or sign == "-":
                return None
            sign = tok
        else:
            cur.append(tok)
    if depth != 0:
        return None
    if not cur:
        return None
    terms.append((sign, tuple(cur)))
    return terms


def _bounded_algebraic_equiv(ref_toks, hyp_toks):
    """Bounded, safe equivalence check (never uses eval/CAS or hides dropped signs)."""
    def side_equiv(a, b):
        if a == b:
            return True
        if len(a) >= 5 and a[0] == "-" and a[1] == r"\frac" and len(b) >= 5 and b[0] == r"\frac":
            an, ai = _extract_brace_arg(a, 2)
            ad, end_a = _extract_brace_arg(a, ai)
            bn, bi = _extract_brace_arg(b, 1)
            bd, end_b = _extract_brace_arg(b, bi)
            # Moving a minus into a sum changes only its first term. Restrict
            # this shortcut to a single atom and consume both entire sides,
            # including the absence of trailing powers or additional terms.
            return bool(an and len(an) == 1 and an[0].isalnum() and ad and ad == bd
                        and ("-",) + an == bn and end_a == len(a) and end_b == len(b))
        if len(b) >= 5 and b[0] == "-" and b[1] == r"\frac" and len(a) >= 5 and a[0] == r"\frac":
            return side_equiv(b, a)
        ta = _split_top_level_additive(a)
        tb = _split_top_level_additive(b)
        if ta is not None and tb is not None and len(ta) >= 2 and Counter(ta) == Counter(tb):
            return True
        return False

    def split_eq(toks):
        sides = []
        depth = 0
        start = 0
        for i, t in enumerate(toks):
            if t in GROUPS:
                depth += 1
            elif t in GROUPS.values():
                depth -= 1
            elif t == "=" and depth == 0:
                sides.append(toks[start:i])
                start = i + 1
        sides.append(toks[start:])
        return sides if depth == 0 else None

    ra = split_eq(ref_toks)
    ha = split_eq(hyp_toks)
    if ra is None or ha is None or len(ra) != len(ha):
        return False
    if all(side_equiv(x, y) for x, y in zip(ra, ha)):
        return True
    if len(ra) == 2 and side_equiv(ra[0], ha[1]) and side_equiv(ra[1], ha[0]):
        return True
    return False


_SAFE_SLASH_LEFT = {"=", "+", "-", "*", "(", "[", "{", ",", ";", r"\times", r"\cdot"}
_SAFE_SLASH_RIGHT = {"=", "+", "-", "*", ")", "]", "}", ",", ";", r"\times", r"\cdot"}


def _canonicalize_numeric_fractions(tokens):
    """Replace pure bounded integer fractions with canonical Fraction tokens.

    Used strictly to avoid falsely emitting ``denominator_grouping_error`` (and
    thus ``math_equivalence='not_equiv'``) on equal rational numbers such as
    ``\\frac{2}{4}`` vs ``\\frac{1}{2}`` or ``2/4`` vs ``1/2``. Never used to
    grant ``exact_literal`` or ``presentation_variant`` status.
    """
    out = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == r"\frac":
            num, nxt = _extract_brace_arg(tokens, i + 1)
            den, nxt2 = _extract_brace_arg(tokens, nxt) if num is not None else (None, nxt)
            if num is not None and den is not None:
                ns = "".join(num)
                ds = "".join(den)
                if re.fullmatch(r"-?\d{1,12}", ns) and re.fullmatch(r"\d{1,12}", ds) and int(ds) != 0:
                    out.append(("__NUM_FRAC__", Fraction(int(ns), int(ds))))
                    i = nxt2
                    continue
        if tok == "/" and i > 0 and i + 1 < n:
            left_ok = (i - 1 == 0) or (tokens[i - 2] in _SAFE_SLASH_LEFT)
            right_ok = (i + 2 == n) or (tokens[i + 2] in _SAFE_SLASH_RIGHT)
            ls = tokens[i - 1]
            rs = tokens[i + 1]
            if (
                left_ok
                and right_ok
                and out
                and out[-1] == ls
                and re.fullmatch(r"\d{1,12}", ls)
                and re.fullmatch(r"\d{1,12}", rs)
                and int(rs) != 0
            ):
                out[-1] = ("__NUM_FRAC__", Fraction(int(ls), int(rs)))
                i += 2
                continue
        out.append(tok)
        i += 1
    return tuple(out)


def _is_simple_atom_token(tok):
    # Argument-taking macros are not standalone numerator/denominator atoms.
    if tok.startswith("\\"):
        return tok[1:] in (
            "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu "
            "xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega "
            "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega"
        ).split()
    return bool(re.fullmatch(r"[A-Za-z]|[1-9][0-9]*|0", tok))


def _canonicalize_simple_atom_fractions(tokens):
    """Canonicalize unambiguous single-atom ``\\frac{a}{b}`` and ``a/b`` forms.

    Used strictly to avoid falsely emitting ``denominator_grouping_error`` /
    ``not_equiv`` when a single-atom fraction is rendered with a slash. Compound
    numerators/denominators (e.g. ``R/a+b``) are never rewritten.
    """
    out = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == r"\frac":
            num, nxt = _extract_brace_arg(tokens, i + 1)
            den, nxt2 = _extract_brace_arg(tokens, nxt) if num is not None else (None, nxt)
            if (
                num is not None
                and den is not None
                and len(num) == 1
                and len(den) == 1
                and _is_simple_atom_token(num[0])
                and _is_simple_atom_token(den[0])
                and den[0] != "0"
            ):
                out.append(("__ATOM_FRAC__", num[0], den[0]))
                i = nxt2
                continue
        if tok == "/" and i > 0 and i + 1 < n:
            left_ok = (i - 1 == 0) or (tokens[i - 2] in _SAFE_SLASH_LEFT)
            right_ok = (i + 2 == n) or (tokens[i + 2] in _SAFE_SLASH_RIGHT)
            ls = tokens[i - 1]
            rs = tokens[i + 1]
            if (
                left_ok
                and right_ok
                and out
                and out[-1] == ls
                and _is_simple_atom_token(ls)
                and _is_simple_atom_token(rs)
                and rs != "0"
            ):
                out[-1] = ("__ATOM_FRAC__", ls, rs)
                i += 2
                continue
        out.append(tok)
        i += 1
    return tuple(out)


def _is_integer_arithmetic_false(tokens):
    expr = "".join(tokens)
    m = re.fullmatch(r"(-?\d{1,12})(\+|-|\\times|\\cdot|\*)(-?\d{1,12})=(-?\d{1,24})", expr)
    if not m:
        return None
    a, op, b, c = m.groups()
    ai, bi, ci = int(a), int(b), int(c)
    if op == "+":
        return (ai + bi) != ci
    if op == "-":
        return (ai - bi) != ci
    return (ai * bi) != ci


def _is_clearly_non_equiv(ref_toks, hyp_toks):
    """Conservative check returning True only for demonstrably non-equivalent pairs."""
    ref_val = _is_integer_arithmetic_false(ref_toks)
    hyp_val = _is_integer_arithmetic_false(hyp_toks)
    if ref_val is not None and hyp_val is not None and ref_val != hyp_val:
        return True
    # Pure numeric assignment lhs=c1 vs lhs=c2
    num_re = re.compile(r"^(.+?)=(-?\d+(?:\.\d+)?)$")
    rm = num_re.fullmatch("".join(ref_toks))
    hm = num_re.fullmatch("".join(hyp_toks))
    if rm and hm and rm.group(1) == hm.group(1) and float(rm.group(2)) != float(hm.group(2)):
        return True
    # Exact sign flip/omission on otherwise identical operands (e.g. a+b vs a-b)
    ref_nosign = [t for t in ref_toks if t not in SIGN_TOKENS]
    hyp_nosign = [t for t in hyp_toks if t not in SIGN_TOKENS]
    if ref_nosign == hyp_nosign and ref_toks != hyp_toks:
        return True
    return False


def _integral_limits(tokens):
    """Compare explicit attachments without interpreting variable names or evaluating limits."""
    found = []
    for index,token in enumerate(tokens):
        if token not in (r"\int",r"\iint",r"\iiint",r"\oint"):
            continue
        pos=index+1
        if pos<len(tokens) and tokens[pos] in (r"\limits",r"\nolimits"):
            pos+=1
        bounds=[]
        while pos<len(tokens) and tokens[pos] in ("_","^"):
            marker=tokens[pos]
            arg,pos=_extract_brace_arg(tokens,pos+1)
            bounds.append((marker,arg))
        found.append(tuple(sorted(bounds,key=lambda x:x[0])))
    return found


def classify_equation_pair(ref_raw, hyp_raw, *, source_is_wrong=None):
    """Classify one reference/hypothesis equation pair across Axes A, B, and C."""
    ref_strict = tokenize_strict(_strip_outer_delims(ref_raw))
    hyp_strict = tokenize_strict(_strip_outer_delims(hyp_raw))
    ref_pres = normalize(_strip_outer_delims(ref_raw))
    hyp_pres = normalize(_strip_outer_delims(hyp_raw))

    if ref_strict == hyp_strict:
        _, ref_unboxed = _extract_boxed_frames(ref_pres)
        auto_wrong = _is_integer_arithmetic_false(ref_unboxed)
        if source_is_wrong is True or auto_wrong is True:
            axis_c = "source_error_preserved"
        elif source_is_wrong is False or auto_wrong is False:
            axis_c = "not_applicable"
        else:
            axis_c = "unknown"
        return {
            "source_fidelity": "exact_literal",
            "math_equivalence": "exact",
            "semantic_correctness": axis_c,
            "faults": [],
            "token_edits": 0,
            "ref_tokens": len(ref_pres),
        }

    faults = []
    if not _has_balanced_delimiters(hyp_pres) or (
        hyp_pres and hyp_pres[-1] in ("+", "-", "=", "^", "_", r"\frac")
    ):
        faults.append("unbalanced_or_truncated_math")

    ref_boxes, ref_unboxed = _extract_boxed_frames(ref_pres)
    hyp_boxes, hyp_unboxed = _extract_boxed_frames(hyp_pres)
    if ref_boxes != hyp_boxes:
        faults.append("boxed_frame_mismatch")

    if ref_pres == hyp_pres and not faults:
        auto_wrong = _is_integer_arithmetic_false(ref_unboxed)
        if source_is_wrong is True or auto_wrong is True:
            axis_c = "source_error_preserved"
        elif source_is_wrong is False or auto_wrong is False:
            axis_c = "not_applicable"
        else:
            axis_c = "unknown"
        return {
            "source_fidelity": "presentation_variant",
            "math_equivalence": "presentation_equiv",
            "semantic_correctness": axis_c,
            "faults": ["presentation_variant"],
            "token_edits": 0,
            "ref_tokens": len(ref_pres),
        }

    # Only label case-only differences when the complete token sequence
    # agrees otherwise. Never use the folded sequence as an equivalence key.
    if (ref_unboxed != hyp_unboxed and
            tuple(t.casefold() for t in ref_unboxed) == tuple(t.casefold() for t in hyp_unboxed)):
        faults.append("symbol_case_mismatch")
    if _integral_limits(ref_unboxed) != _integral_limits(hyp_unboxed):
        faults.append("integral_bounds_mismatch")

    # Coordinate frame superscripts on vectors/tensors (distinct from \boxed frames)
    ref_frame_sups = _extract_vector_frame_superscripts(ref_unboxed)
    hyp_frame_sups = _extract_vector_frame_superscripts(hyp_unboxed)
    if ref_frame_sups != hyp_frame_sups:
        faults.append("vector_or_frame_superscript_mismatch")

    # Dot / prime derivatives
    if _extract_dot_derivatives(ref_unboxed) != _extract_dot_derivatives(hyp_unboxed):
        faults.append("dot_derivative_mismatch")

    # Vector / other accent marks
    if _extract_accents(ref_unboxed) != _extract_accents(hyp_unboxed):
        faults.append("vector_or_accent_mismatch")

    # Denominator / fraction / slash grouping
    ref_struct = _extract_fractions_and_slashes(ref_unboxed)
    hyp_struct = _extract_fractions_and_slashes(hyp_unboxed)
    equal_by_numeric_fraction = (
        (ref_struct["fracs"] or hyp_struct["fracs"] or ref_struct["slashes"] or hyp_struct["slashes"])
        and (
            _canonicalize_numeric_fractions(ref_unboxed) == _canonicalize_numeric_fractions(hyp_unboxed)
            or _canonicalize_simple_atom_fractions(ref_unboxed) == _canonicalize_simple_atom_fractions(hyp_unboxed)
        )
    )
    if not equal_by_numeric_fraction:
        if ref_struct["fracs"] != hyp_struct["fracs"]:
            ref_dens = [d for _, d in ref_struct["fracs"]]
            hyp_dens = [d for _, d in hyp_struct["fracs"]]
            ref_nums = [n for n, _ in ref_struct["fracs"]]
            hyp_nums = [n for n, _ in hyp_struct["fracs"]]
            if ref_dens != hyp_dens:
                faults.append("denominator_grouping_error")
            elif ref_nums != hyp_nums:
                ref_flat = [t for t in ref_unboxed if t not in (r"\frac", "{", "}")]
                hyp_flat = [t for t in hyp_unboxed if t not in (r"\frac", "{", "}")]
                if ref_flat == hyp_flat and not _bounded_algebraic_equiv(ref_unboxed, hyp_unboxed):
                    faults.append("denominator_grouping_error")
        elif ref_struct["slashes"] != hyp_struct["slashes"]:
            faults.append("denominator_grouping_error")
        if ref_struct["slashes"] and hyp_struct["slashes"]:
            if [a for _, a in ref_struct["slashes"]] != [a for _, a in hyp_struct["slashes"]]:
                if "denominator_grouping_error" not in faults:
                    faults.append("denominator_grouping_error")

    # Signs: classify pure sign flip/omission ONLY when operands match (ignoring signs)
    # so distinct algebraic forms like (x+1)(x-1) vs x^2-1 remain Axis B "unknown".
    ref_ops = [t for t in ref_unboxed if t in SIGN_TOKENS]
    hyp_ops = [t for t in hyp_unboxed if t in SIGN_TOKENS]
    ref_nosign = [t for t in ref_unboxed if t not in SIGN_TOKENS]
    hyp_nosign = [t for t in hyp_unboxed if t not in SIGN_TOKENS]
    if ref_ops != hyp_ops and ref_nosign == hyp_nosign:
        if len(hyp_ops) < len(ref_ops):
            faults.append("omitted_intermediate_sign")
        else:
            faults.append("sign_mismatch")

    # Missing or extra terms (avoid double-counting pure sign/dot/accent/frame mutations)
    if ref_unboxed != hyp_unboxed:
        ignored = SIGN_TOKENS | DOT_TOKENS | UNARY_ACCENTS | {"{", "}"}
        if Counter(t for t in ref_unboxed if t not in ignored) != Counter(
            t for t in hyp_unboxed if t not in ignored
        ):
            if "vector_or_frame_superscript_mismatch" not in faults or Counter(
                t for t in ref_unboxed if t not in ignored | {"^"}
            ) != Counter(t for t in hyp_unboxed if t not in ignored | {"^"}):
                faults.append("missing_or_extra_term")

    # Axis B: bounded equivalence vs clearly non-equivalent vs explicit unknown
    if _bounded_algebraic_equiv(ref_unboxed, hyp_unboxed) and ref_boxes == hyp_boxes and not (
        set(faults) & {"vector_or_frame_superscript_mismatch", "dot_derivative_mismatch", "vector_or_accent_mismatch", "denominator_grouping_error", "unbalanced_or_truncated_math"}
    ):
        axis_b = "bounded_algebraic_equiv"
    elif _is_clearly_non_equiv(ref_unboxed, hyp_unboxed) or (
        set(faults) & {"dot_derivative_mismatch", "vector_or_frame_superscript_mismatch", "denominator_grouping_error", "sign_mismatch", "omitted_intermediate_sign"}
    ):
        axis_b = "not_equiv"
    else:
        axis_b = "unknown"

    # Axis C: semantic correctness (never reward silently fixing wrong source!)
    ref_false = _is_integer_arithmetic_false(ref_unboxed)
    hyp_false = _is_integer_arithmetic_false(hyp_unboxed)
    src_wrong = True if (source_is_wrong is True or ref_false is True) else (
        False if (source_is_wrong is False or ref_false is False) else None
    )
    if src_wrong is True:
        if hyp_false is False:
            axis_c = "silent_source_error_fix"
            faults.append("silent_source_error_fix")
        elif source_is_wrong is True and ref_unboxed != hyp_unboxed and axis_b != "bounded_algebraic_equiv":
            axis_c = "silent_source_error_fix"
            faults.append("silent_source_error_fix")
        elif ref_unboxed == hyp_unboxed:
            axis_c = "source_error_preserved"
        else:
            axis_c = "source_error_altered"
    elif src_wrong is False:
        axis_c = "not_applicable"
    else:
        axis_c = "unknown"

    # Axis A: source fidelity
    if (
        axis_b == "bounded_algebraic_equiv"
        and axis_c != "silent_source_error_fix"
        and not (
            set(faults)
            & {
                "boxed_frame_mismatch",
                "vector_or_frame_superscript_mismatch",
                "dot_derivative_mismatch",
                "vector_or_accent_mismatch",
                "denominator_grouping_error",
                "unbalanced_or_truncated_math",
            }
        )
    ):
        axis_a = "math_rewrite"
    else:
        axis_a = "error"
        if not faults and "_" in ref_unboxed:
            def indexed_symbols(tokens):
                return Counter((tokens[i-1], _extract_brace_arg(tokens,i+1)[0])
                               for i,t in enumerate(tokens) if i and t == "_")
            if indexed_symbols(ref_unboxed) != indexed_symbols(hyp_unboxed):
                faults.append("subscript_attachment_mismatch")
        if not faults and ("^" in ref_unboxed or "^" in hyp_unboxed):
            def exponent_symbols(tokens):
                return Counter((tokens[i-1], _extract_brace_arg(tokens,i+1)[0])
                               for i,t in enumerate(tokens) if i and t == "^")
            if exponent_symbols(ref_unboxed) != exponent_symbols(hyp_unboxed):
                faults.append("exponent_attachment_mismatch")
        if not faults and Counter(ref_unboxed) == Counter(hyp_unboxed) and ref_unboxed != hyp_unboxed:
            faults.append("term_order_mismatch")

    return {
        "source_fidelity": axis_a,
        "math_equivalence": axis_b,
        "semantic_correctness": axis_c,
        "faults": list(dict.fromkeys(faults)),
        "token_edits": distance(ref_pres, hyp_pres),
        "ref_tokens": len(ref_pres),
    }


def _short_negation_flips(ref_lines, hyp_lines):
    """Detect added/dropped/flipped negations even on short (<6 word) prose lines."""
    flips = []
    # Compare polarity per matching word-stem line or overall polarity counts when lines shift
    def strip_neg(line):
        words = re.findall(r"[a-zA-Z']+", line.casefold())
        neg_count = len(_NEGATION_RE.findall(line))
        # Also normalize 'do not' / 'does not' / 'did not' helper verb
        core = [w for w in words if not _NEGATION_RE.fullmatch(w) and w not in ("do", "does", "did")]
        return tuple(core), neg_count

    ref_by_core = {}
    for idx, line in enumerate(ref_lines, 1):
        core, neg = strip_neg(line)
        if core:
            ref_by_core.setdefault(core, []).append((idx, neg, line))
    for idx, line in enumerate(hyp_lines, 1):
        core, neg = strip_neg(line)
        if core in ref_by_core:
            ref_matches = ref_by_core[core]
            if all(r_neg != neg for _, r_neg, _ in ref_matches):
                flips.append(
                    {
                        "target": f"prose:{idx}",
                        "ref": ref_matches[0][2],
                        "hyp": line,
                        "ref_negations": ref_matches[0][1],
                        "hyp_negations": neg,
                    }
                )
    return flips


def _align_sequence_dp(
    ref_items,
    hyp_items,
    pair_cost_fn,
    del_cost_fn,
    ins_cost_fn,
    *,
    exact_eq_fn=None,
    triangle_safe=False,
):
    """Generic sequence alignment DP with backtracking (shared by tables & captions).

    When ``triangle_safe=True`` and ``exact_eq_fn`` is provided, uses exact
    suffix trimming plus admissible cost-bounded sparse DP
    (``h(i, j) = abs(rem_del[i] - rem_ins[j])`` with a small float tolerance
    ``eps = 1e-9`` only on pruning comparisons). Preserves exact costs and
    deterministic tie-break priority (``match_or_sub > delete > insert``).
    Worst-case complexity remains O(m * n) when optimal cost is large.
    """
    m, n = len(ref_items), len(hyp_items)
    if not triangle_safe:
        dp = [[0.0] * (n + 1) for _ in range(m + 1)]
        back = [[None] * (n + 1) for _ in range(m + 1)]
        for i in range(1, m + 1):
            dp[i][0] = dp[i - 1][0] + del_cost_fn(ref_items[i - 1])
            back[i][0] = "delete"
        for j in range(1, n + 1):
            dp[0][j] = dp[0][j - 1] + ins_cost_fn(hyp_items[j - 1])
            back[0][j] = "insert"
        for i in range(1, m + 1):
            ri = ref_items[i - 1]
            dc = del_cost_fn(ri)
            for j in range(1, n + 1):
                hj = hyp_items[j - 1]
                sub_cost = dp[i - 1][j - 1] + pair_cost_fn(ri, hj)
                del_cost = dp[i - 1][j] + dc
                ins_cost = dp[i][j - 1] + ins_cost_fn(hj)
                best = sub_cost
                op = "match_or_sub"
                if del_cost < best:
                    best = del_cost
                    op = "delete"
                if ins_cost < best:
                    best = ins_cost
                    op = "insert"
                dp[i][j] = best
                back[i][j] = op
        ops = []
        i, j = m, n
        while i > 0 or j > 0:
            op = back[i][j]
            if op == "match_or_sub":
                ops.append((op, i - 1, j - 1))
                i -= 1
                j -= 1
            elif op == "delete":
                ops.append((op, i - 1, None))
                i -= 1
            else:
                ops.append((op, None, j - 1))
                j -= 1
        ops.reverse()
        return dp[m][n], ops

    def _is_eq(a, b):
        return exact_eq_fn(a, b) if exact_eq_fn is not None else (a == b)

    suffix = 0
    while m > 0 and n > 0 and _is_eq(ref_items[m - 1], hyp_items[n - 1]):
        m -= 1
        n -= 1
        suffix += 1
    if m == 0 or n == 0:
        ops = []
        total = 0.0
        for i in range(m):
            total += del_cost_fn(ref_items[i])
            ops.append(("delete", i, None))
        for j in range(n):
            total += ins_cost_fn(hyp_items[j])
            ops.append(("insert", None, j))
        for k in range(suffix):
            ops.append(("match_or_sub", m + k, n + k))
        return total, ops

    del_costs = [del_cost_fn(ref_items[i]) for i in range(m)]
    ins_costs = [ins_cost_fn(hyp_items[j]) for j in range(n)]
    rem_del = [0.0] * (m + 1)
    for i in range(m - 1, -1, -1):
        rem_del[i] = rem_del[i + 1] + del_costs[i]
    rem_ins = [0.0] * (n + 1)
    for j in range(n - 1, -1, -1):
        rem_ins[j] = rem_ins[j + 1] + ins_costs[j]

    # Greedy upper bound with 1-step lookahead.
    upper = 0.0
    gi = 0
    gj = 0
    while gi < m and gj < n:
        r_cur = ref_items[gi]
        h_cur = hyp_items[gj]
        if _is_eq(r_cur, h_cur):
            gi += 1
            gj += 1
            continue
        rem_r = m - gi
        rem_h = n - gj
        if rem_r > rem_h and gi + 1 < m and _is_eq(ref_items[gi + 1], h_cur):
            upper += del_costs[gi]
            gi += 1
        elif rem_h > rem_r and gj + 1 < n and _is_eq(r_cur, hyp_items[gj + 1]):
            upper += ins_costs[gj]
            gj += 1
        elif gi + 1 < m and gj + 1 < n and _is_eq(ref_items[gi + 1], hyp_items[gj + 1]):
            upper += pair_cost_fn(r_cur, h_cur)
            gi += 1
            gj += 1
        elif gi + 1 < m and _is_eq(ref_items[gi + 1], h_cur):
            upper += del_costs[gi]
            gi += 1
        elif gj + 1 < n and _is_eq(r_cur, hyp_items[gj + 1]):
            upper += ins_costs[gj]
            gj += 1
        else:
            upper += pair_cost_fn(r_cur, h_cur)
            gi += 1
            gj += 1
    if gi < m:
        upper += rem_del[gi]
    if gj < n:
        upper += rem_ins[gj]

    eps = 1e-9
    rd0 = rem_del[0]
    prev_dp = {}
    cost = 0.0
    for j in range(n + 1):
        if cost > upper + eps:
            break
        if cost + abs(rd0 - rem_ins[j]) <= upper + eps:
            prev_dp[j] = cost
        if j < n:
            cost += ins_costs[j]

    back = [None] * (m + 1)
    for i in range(1, m + 1):
        ri = ref_items[i - 1]
        dc = del_costs[i - 1]
        rdi = rem_del[i]
        cur_dp = {}
        row_back = {}
        p_keys = sorted(prev_dp)
        pn = len(p_keys)
        pi = 0
        j = -1
        while True:
            next_j = n + 1
            if j in cur_dp and j + 1 <= n:
                next_j = j + 1
            while pi < pn and p_keys[pi] < j:
                pi += 1
            if pi < pn:
                pk = p_keys[pi]
                if pk > j:
                    if pk < next_j:
                        next_j = pk
                else:
                    if pk + 1 <= n and pk + 1 < next_j:
                        next_j = pk + 1
                    if pi + 1 < pn and p_keys[pi + 1] < next_j:
                        next_j = p_keys[pi + 1]
            if next_j > n:
                break
            j = next_j
            limit = upper - abs(rdi - rem_ins[j]) + eps
            if limit < 0.0:
                continue
            best = None
            op = None
            if j > 0:
                p_sub = prev_dp.get(j - 1)
                if p_sub is not None and p_sub <= limit:
                    cand = p_sub + pair_cost_fn(ri, hyp_items[j - 1])
                    if cand <= limit:
                        best = cand
                        op = 0
            p_del = prev_dp.get(j)
            if p_del is not None:
                cand = p_del + dc
                if cand <= limit and (best is None or cand < best):
                    best = cand
                    op = 1
            if j > 0:
                p_ins = cur_dp.get(j - 1)
                if p_ins is not None:
                    cand = p_ins + ins_costs[j - 1]
                    if cand <= limit and (best is None or cand < best):
                        best = cand
                        op = 2
            if op is not None:
                cur_dp[j] = best
                row_back[j] = op
        prev_dp = cur_dp
        back[i] = row_back

    ops = []
    i, j = m, n
    while i > 0 or j > 0:
        if i == 0:
            ops.append(("insert", None, j - 1))
            j -= 1
            continue
        op = back[i][j]
        if op == 0:
            ops.append(("match_or_sub", i - 1, j - 1))
            i -= 1
            j -= 1
        elif op == 1:
            ops.append(("delete", i - 1, None))
            i -= 1
        else:
            ops.append(("insert", None, j - 1))
            j -= 1
    ops.reverse()
    for k in range(suffix):
        ops.append(("match_or_sub", m + k, n + k))
    return prev_dp[n], ops


def _cell_pair_cost(rc, hc):
    if (rc["tag"], rc["raw_text"]) == (hc["tag"], hc["raw_text"]):
        return 0.0
    if (rc["tag"], rc["prose_text"], rc["math_norm"]) == (hc["tag"], hc["prose_text"], hc["math_norm"]):
        return 0.1
    cost = 0.0
    if rc["tag"] != hc["tag"]:
        cost += 0.5
    if rc["prose_text"] != hc["prose_text"]:
        cost += 1.0
    if rc["math_norm"] != hc["math_norm"]:
        cost += 1.0
    return cost


def _row_pair_cost(rr, hr):
    if len(rr) == len(hr):
        return sum(_cell_pair_cost(rc, hc) for rc, hc in zip(rr, hr))
    return abs(len(rr) - len(hr)) * 2.0 + sum(
        _cell_pair_cost(rc, hc) for rc, hc in zip(rr, hr)
    )


def _table_pair_cost(rt, ht):
    if rt["strict_key"] == ht["strict_key"]:
        return 0.0
    if rt["norm_key"] == ht["norm_key"]:
        return 0.1
    cap_cost = 0.0 if rt["caption"] == ht["caption"] else 1.0
    row_cost, _ = _align_sequence_dp(
        rt["rows"],
        ht["rows"],
        _row_pair_cost,
        lambda r: max(1.0, float(len(r))),
        lambda r: max(1.0, float(len(r))),
        exact_eq_fn=lambda a, b: a == b,
        triangle_safe=True,
    )
    return cap_cost + row_cost


def _evaluate_tables(ref_parsed, hyp_parsed):
    """Evaluate HTML tables separately for text, structure/order/multiplicity, and cell math."""
    ref_tables = ref_parsed["tables"]
    hyp_tables = hyp_parsed["tables"]
    unsupported_reasons = []
    for s in (*ref_parsed["unsupported_structures"], *hyp_parsed["unsupported_structures"]):
        if s in ("unclosed_html_table", "markdown_pipe_table", "latex_tabular"):
            unsupported_reasons.append(s)
    for t in (*ref_tables, *hyp_tables):
        unsupported_reasons.extend(t["unsupported_reasons"])
    unsupported_reasons = list(dict.fromkeys(unsupported_reasons))

    if not ref_tables and not hyp_tables:
        status = "unknown" if unsupported_reasons else "not_applicable"
        faults = ["unsupported_table_structure"] if unsupported_reasons else []
        return {
            "status": status,
            "faults": faults,
            "unsupported_reasons": unsupported_reasons,
            "ref_tables": 0,
            "hyp_tables": 0,
            "exact_tables": 0,
            "strict_exact_tables": 0,
            "ordered_exact_tables": 0,
            "scorable_ref_tables": 0,
            "scorable_hyp_tables": 0,
            "unscorable_ref_tables": 0,
            "unscorable_hyp_tables": 0,
            "scorable_exact_tables": 0,
            "scorable_ordered_exact_tables": 0,
            "table_has_unscorable_structure": bool(unsupported_reasons),
            "omitted_tables": 0,
            "extra_tables": 0,
            "duplicated_tables": 0,
            "reordered_tables": 0,
            "ref_rows": 0,
            "hyp_rows": 0,
            "exact_rows": 0,
            "ordered_exact_rows": 0,
            "omitted_rows": 0,
            "extra_rows": 0,
            "duplicated_rows": 0,
            "reordered_rows": 0,
            "numeric_mismatches": 0,
            "math_mismatches": 0,
            "cell_mismatches": 0,
            "structure_mismatches": 0,
            "caption_mismatches": 0,
            "details": [],
        }

    ref_norm_keys = [t["norm_key"] for t in ref_tables]
    hyp_norm_keys = [t["norm_key"] for t in hyp_tables]
    ref_strict_keys = [t["strict_key"] for t in ref_tables]
    hyp_strict_keys = [t["strict_key"] for t in hyp_tables]

    ref_nc = Counter(ref_norm_keys)
    hyp_nc = Counter(hyp_norm_keys)
    exact_tables = (ref_nc & hyp_nc).total()
    ordered_exact_tables = lcs_length(ref_norm_keys, hyp_norm_keys)
    strict_exact_tables = (Counter(ref_strict_keys) & Counter(hyp_strict_keys)).total()

    scorable_ref_keys = [t["norm_key"] for t in ref_tables if t["supported"]]
    scorable_hyp_keys = [t["norm_key"] for t in hyp_tables if t["supported"]]
    unscorable_ref_tables = len(ref_tables) - len(scorable_ref_keys)
    unscorable_hyp_tables = len(hyp_tables) - len(scorable_hyp_keys)
    scorable_exact_tables = (Counter(scorable_ref_keys) & Counter(scorable_hyp_keys)).total()
    scorable_ordered_exact_tables = lcs_length(scorable_ref_keys, scorable_hyp_keys)

    duplicated_tables = sum(
        v - ref_nc.get(k, 0) for k, v in hyp_nc.items() if v > ref_nc.get(k, 0) and ref_nc.get(k, 0) >= 1
    )
    omitted_tables = sum(v - hyp_nc.get(k, 0) for k, v in ref_nc.items() if v > hyp_nc.get(k, 0))
    extra_tables = sum(v for k, v in hyp_nc.items() if k not in ref_nc)
    reordered_tables = max(0, exact_tables - ordered_exact_tables)

    faults = []
    if len(hyp_tables) < len(ref_tables) and omitted_tables:
        faults.append("omitted_table")
    if len(hyp_tables) > len(ref_tables) and extra_tables:
        faults.append("extra_table")
    if duplicated_tables:
        faults.append("duplicated_table")
    if reordered_tables:
        faults.append("reordered_tables")
    if unsupported_reasons:
        faults.append("unsupported_table_structure")

    _, table_ops = _align_sequence_dp(
        ref_tables,
        hyp_tables,
        _table_pair_cost,
        lambda t: max(2.0, float(sum(len(r) for r in t["rows"]) or 1)),
        lambda t: max(2.0, float(sum(len(r) for r in t["rows"]) or 1)),
        exact_eq_fn=lambda a, b: a["strict_key"] == b["strict_key"],
        triangle_safe=True,
    )

    ref_rows_total = sum(len(t["rows"]) for t in ref_tables)
    hyp_rows_total = sum(len(t["rows"]) for t in hyp_tables)
    exact_rows_total = 0
    ordered_exact_rows_total = 0
    omitted_rows_total = 0
    extra_rows_total = 0
    duplicated_rows_total = 0
    reordered_rows_total = 0
    numeric_mismatches = 0
    math_mismatches = 0
    cell_mismatches = 0
    structure_mismatches = 0
    caption_mismatches = 0
    has_presentation_variant = False
    has_error = False
    details = []

    if duplicated_tables or reordered_tables or (len(hyp_tables) != len(ref_tables)):
        has_error = True

    pure_table_reorder = (
        reordered_tables > 0
        and omitted_tables == 0
        and extra_tables == 0
        and duplicated_tables == 0
    )

    for op, ri, hi in table_ops:
        if pure_table_reorder and op == "match_or_sub":
            details.append(
                {
                    "alignment": "reordered",
                    "ref_table": ri + 1,
                    "hyp_table": hi + 1,
                    "faults": ["reordered_tables"],
                    "cell_issues": [],
                    "math_issues": [],
                    "unsupported_reasons": list(
                        dict.fromkeys([*ref_tables[ri]["unsupported_reasons"], *hyp_tables[hi]["unsupported_reasons"]])
                    ),
                }
            )
            exact_rows_total += len(ref_tables[ri]["rows"])
            if ref_tables[ri]["norm_key"] == hyp_tables[hi]["norm_key"]:
                ordered_exact_rows_total += len(ref_tables[ri]["rows"])
            continue
        if op == "delete":
            rt = ref_tables[ri]
            omitted_rows_total += len(rt["rows"])
            faults.append("omitted_table")
            has_error = True
            details.append({"alignment": "deleted", "ref_table": ri + 1, "hyp_table": None, "faults": ["omitted_table"]})
            continue
        if op == "insert":
            ht = hyp_tables[hi]
            extra_rows_total += len(ht["rows"])
            faults.append("extra_table")
            has_error = True
            details.append({"alignment": "inserted", "ref_table": None, "hyp_table": hi + 1, "faults": ["extra_table"]})
            continue

        rt = ref_tables[ri]
        ht = hyp_tables[hi]
        t_faults = []
        cell_issues = []
        math_issues = []

        if ht["has_unclosed_math"]:
            t_faults.append("unbalanced_or_truncated_math")
            has_error = True
        if rt["caption"] != ht["caption"]:
            t_faults.append("table_caption_mismatch")
            caption_mismatches += 1
            has_error = True

        r_rc = Counter(rt["row_norm_keys"])
        h_rc = Counter(ht["row_norm_keys"])
        row_exact = (r_rc & h_rc).total()
        row_ordered = lcs_length(rt["row_norm_keys"], ht["row_norm_keys"])
        row_dup = sum(v - r_rc.get(k, 0) for k, v in h_rc.items() if v > r_rc.get(k, 0) and r_rc.get(k, 0) >= 1)
        row_omit = sum(v - h_rc.get(k, 0) for k, v in r_rc.items() if v > h_rc.get(k, 0))
        row_extra = sum(v for k, v in h_rc.items() if k not in r_rc)
        row_reorder = max(0, row_exact - row_ordered)

        exact_rows_total += row_exact
        ordered_exact_rows_total += row_ordered
        duplicated_rows_total += row_dup
        reordered_rows_total += row_reorder

        if row_dup:
            t_faults.append("duplicated_table_row")
            has_error = True
        if row_reorder:
            t_faults.append("reordered_table_rows")
            has_error = True
        if len(ht["rows"]) < len(rt["rows"]):
            omitted_rows_total += len(rt["rows"]) - len(ht["rows"])
            t_faults.append("omitted_table_row")
            has_error = True
        elif len(ht["rows"]) > len(rt["rows"]):
            extra_rows_total += len(ht["rows"]) - len(rt["rows"])
            t_faults.append("extra_table_row")
            has_error = True

        if rt["strict_key"] != ht["strict_key"] and rt["norm_key"] == ht["norm_key"]:
            has_presentation_variant = True

        pure_row_reorder = (
            row_reorder > 0 and row_omit == 0 and row_extra == 0 and row_dup == 0
        )
        row_ops = []
        if not pure_row_reorder:
            _, row_ops = _align_sequence_dp(
                rt["rows"],
                ht["rows"],
                _row_pair_cost,
                lambda r: max(1.0, float(len(r))),
                lambda r: max(1.0, float(len(r))),
                exact_eq_fn=lambda a, b: a == b,
                triangle_safe=True,
            )
        for rop, r_idx, h_idx in row_ops:
            if rop == "delete":
                if "omitted_table_row" not in t_faults:
                    t_faults.append("omitted_table_row")
                has_error = True
                continue
            if rop == "insert":
                if "extra_table_row" not in t_faults:
                    t_faults.append("extra_table_row")
                has_error = True
                continue
            rr = rt["rows"][r_idx]
            hr = ht["rows"][h_idx]
            if len(rr) != len(hr):
                t_faults.append("table_structure_mismatch")
                structure_mismatches += 1
                has_error = True
                cell_issues.append(
                    {"ref_row": r_idx + 1, "hyp_row": h_idx + 1, "issue": "column_count_mismatch", "ref_cols": len(rr), "hyp_cols": len(hr)}
                )
                continue
            for c_idx, (rc, hc) in enumerate(zip(rr, hr), 1):
                if rc["tag"] != hc["tag"]:
                    t_faults.append("table_structure_mismatch")
                    structure_mismatches += 1
                    has_error = True
                    cell_issues.append(
                        {"ref_row": r_idx + 1, "hyp_row": h_idx + 1, "col": c_idx, "issue": "cell_tag_mismatch", "ref_tag": rc["tag"], "hyp_tag": hc["tag"]}
                    )
                if rc["prose_text"] != hc["prose_text"]:
                    t_faults.append("table_cell_mismatch")
                    cell_mismatches += 1
                    has_error = True
                    is_num = _NUM_TOKEN_RE.findall(rc["prose_text"]) != _NUM_TOKEN_RE.findall(hc["prose_text"])
                    if is_num:
                        t_faults.append("table_numeric_mismatch")
                        numeric_mismatches += 1
                    cell_issues.append(
                        {
                            "ref_row": r_idx + 1,
                            "hyp_row": h_idx + 1,
                            "col": c_idx,
                            "issue": "numeric_mismatch" if is_num else "cell_text_mismatch",
                            "ref": rc["raw_text"],
                            "hyp": hc["raw_text"],
                        }
                    )
                if rc["math_raw"] or hc["math_raw"]:
                    if len(rc["math_raw"]) != len(hc["math_raw"]):
                        t_faults.append("table_math_mismatch")
                        math_mismatches += 1
                        has_error = True
                        math_issues.append(
                            {
                                "ref_row": r_idx + 1,
                                "hyp_row": h_idx + 1,
                                "col": c_idx,
                                "issue": "cell_math_count_mismatch",
                                "ref_count": len(rc["math_raw"]),
                                "hyp_count": len(hc["math_raw"]),
                            }
                        )
                    else:
                        _, m_ops = align_equation_sequences(list(rc["math_norm"]), list(hc["math_norm"]))
                        for mop, m_ri, m_hi in m_ops:
                            if mop != "match_or_sub":
                                t_faults.append("table_math_mismatch")
                                math_mismatches += 1
                                has_error = True
                                continue
                            md = classify_equation_pair(rc["math_raw"][m_ri], hc["math_raw"][m_hi])
                            if md["source_fidelity"] == "presentation_variant":
                                has_presentation_variant = True
                            elif md["source_fidelity"] != "exact_literal":
                                t_faults.append("table_math_mismatch")
                                math_mismatches += 1
                                has_error = True
                                math_issues.append(
                                    {
                                        "ref_row": r_idx + 1,
                                        "hyp_row": h_idx + 1,
                                        "col": c_idx,
                                        "ref": rc["math_raw"][m_ri],
                                        "hyp": hc["math_raw"][m_hi],
                                        **md,
                                    }
                                )

        if not t_faults and rt["strict_key"] != ht["strict_key"]:
            has_presentation_variant = True
        faults.extend(t_faults)
        details.append(
            {
                "alignment": "matched" if not t_faults else "mismatched",
                "ref_table": ri + 1,
                "hyp_table": hi + 1,
                "faults": list(dict.fromkeys(t_faults)),
                "cell_issues": cell_issues,
                "math_issues": math_issues,
                "unsupported_reasons": list(dict.fromkeys([*rt["unsupported_reasons"], *ht["unsupported_reasons"]])),
            }
        )

    dedup_faults = list(dict.fromkeys(faults))
    if has_error:
        status = "error"
    elif unsupported_reasons:
        status = "unknown"
    elif has_presentation_variant:
        status = "presentation_variant"
    else:
        status = "exact_literal"

    return {
        "status": status,
        "faults": dedup_faults,
        "unsupported_reasons": unsupported_reasons,
        "ref_tables": len(ref_tables),
        "hyp_tables": len(hyp_tables),
        "exact_tables": exact_tables,
        "strict_exact_tables": strict_exact_tables,
        "ordered_exact_tables": ordered_exact_tables,
        "scorable_ref_tables": len(scorable_ref_keys),
        "scorable_hyp_tables": len(scorable_hyp_keys),
        "unscorable_ref_tables": unscorable_ref_tables,
        "unscorable_hyp_tables": unscorable_hyp_tables,
        "scorable_exact_tables": scorable_exact_tables,
        "scorable_ordered_exact_tables": scorable_ordered_exact_tables,
        "table_has_unscorable_structure": bool(unsupported_reasons),
        "omitted_tables": omitted_tables,
        "extra_tables": extra_tables,
        "duplicated_tables": duplicated_tables,
        "reordered_tables": reordered_tables,
        "ref_rows": ref_rows_total,
        "hyp_rows": hyp_rows_total,
        "exact_rows": exact_rows_total,
        "ordered_exact_rows": ordered_exact_rows_total,
        "omitted_rows": omitted_rows_total,
        "extra_rows": extra_rows_total,
        "duplicated_rows": duplicated_rows_total,
        "reordered_rows": reordered_rows_total,
        "numeric_mismatches": numeric_mismatches,
        "math_mismatches": math_mismatches,
        "cell_mismatches": cell_mismatches,
        "structure_mismatches": structure_mismatches,
        "caption_mismatches": caption_mismatches,
        "details": details,
    }


def _caption_pair_cost(rc, hc):
    if rc["strict_key"] == hc["strict_key"]:
        return 0.0
    if rc["norm_key"] == hc["norm_key"]:
        return 0.1
    cost = 0.0
    if rc["prose_text"] != hc["prose_text"]:
        cost += 1.0
    if rc["math_norm"] != hc["math_norm"]:
        cost += 1.0
    return cost


def _evaluate_captions_and_comments(ref_parsed, hyp_parsed, allowed_claims=None):
    """Evaluate captions and comments against reference WITHOUT mixing into body equations.

    Identical legitimate caption/comment math is NOT flagged as leakage.
    Omitted, altered, duplicated, reordered, or hallucinated captions ARE flagged.
    """
    ref_caps = ref_parsed["caption_entries"]
    hyp_caps = hyp_parsed["caption_entries"]
    ref_norm_keys = [c["norm_key"] for c in ref_caps]
    hyp_norm_keys = [c["norm_key"] for c in hyp_caps]
    ref_strict_keys = [c["strict_key"] for c in ref_caps]
    hyp_strict_keys = [c["strict_key"] for c in hyp_caps]

    ref_nc = Counter(ref_norm_keys)
    hyp_nc = Counter(hyp_norm_keys)
    exact_caps = (ref_nc & hyp_nc).total()
    ordered_exact_caps = lcs_length(ref_norm_keys, hyp_norm_keys)
    strict_exact_caps = (Counter(ref_strict_keys) & Counter(hyp_strict_keys)).total()

    duplicated_caps = sum(
        v - ref_nc.get(k, 0) for k, v in hyp_nc.items() if v > ref_nc.get(k, 0) and ref_nc.get(k, 0) >= 1
    )
    omitted_caps = sum(v - hyp_nc.get(k, 0) for k, v in ref_nc.items() if v > hyp_nc.get(k, 0))
    extra_caps = sum(v for k, v in hyp_nc.items() if k not in ref_nc)
    reordered_caps = max(0, exact_caps - ordered_exact_caps)

    # Multiplicity-aware math leak count (ONLY unmatched math in hyp captions/comments!)
    allowed_math = Counter()
    if allowed_claims is not None:
        for claim in allowed_claims:
            for expr in _extract_math_from_text(str(claim)):
                allowed_math[normalize(expr)] += 1

    ref_cap_math = Counter(normalize(e) for e in ref_parsed["caption_math"])
    hyp_cap_math = Counter(normalize(e) for e in hyp_parsed["caption_math"])
    ref_com_math = Counter(normalize(e) for e in ref_parsed["comment_math"])
    hyp_com_math = Counter(normalize(e) for e in hyp_parsed["comment_math"])

    unmatched_cap_math = (hyp_cap_math - (ref_cap_math + allowed_math)).total()
    unmatched_com_math = (hyp_com_math - (ref_com_math + allowed_math)).total()
    omitted_com_math = (ref_com_math - hyp_com_math).total()
    total_math_leaks = unmatched_cap_math + unmatched_com_math

    faults = []
    has_error = False
    has_presentation_variant = False
    mismatched_caps = 0
    details = []

    if total_math_leaks:
        faults.append("comment_or_caption_math_leak")
        has_error = True
    if omitted_com_math:
        faults.append("omitted_comment_math")
        has_error = True
    if duplicated_caps:
        faults.append("duplicated_caption")
        has_error = True
    if reordered_caps:
        faults.append("reordered_captions")
        has_error = True

    if ref_caps or hyp_caps:
        _, cap_ops = _align_sequence_dp(
            ref_caps,
            hyp_caps,
            _caption_pair_cost,
            lambda c: 2.0,
            lambda c: 2.0,
            exact_eq_fn=lambda a, b: a["strict_key"] == b["strict_key"],
            triangle_safe=True,
        )
        for op, ri, hi in cap_ops:
            if op == "delete":
                faults.append("omitted_caption")
                has_error = True
                details.append({"alignment": "deleted", "ref_caption": ri + 1, "hyp_caption": None, "ref": ref_caps[ri]["raw_text"]})
            elif op == "insert":
                faults.append("extra_caption")
                has_error = True
                details.append({"alignment": "inserted", "ref_caption": None, "hyp_caption": hi + 1, "hyp": hyp_caps[hi]["raw_text"]})
            else:
                rc = ref_caps[ri]
                hc = hyp_caps[hi]
                if rc["strict_key"] == hc["strict_key"]:
                    details.append({"alignment": "matched", "ref_caption": ri + 1, "hyp_caption": hi + 1, "status": "exact_literal"})
                elif rc["norm_key"] == hc["norm_key"]:
                    has_presentation_variant = True
                    details.append({"alignment": "matched", "ref_caption": ri + 1, "hyp_caption": hi + 1, "status": "presentation_variant"})
                else:
                    mismatched_caps += 1
                    faults.append("caption_mismatch")
                    has_error = True
                    math_diff = None
                    if len(rc["math_raw"]) == len(hc["math_raw"]) and rc["math_raw"]:
                        math_diff = [
                            classify_equation_pair(r_e, h_e)
                            for r_e, h_e in zip(rc["math_raw"], hc["math_raw"])
                        ]
                    details.append(
                        {
                            "alignment": "mismatched",
                            "ref_caption": ri + 1,
                            "hyp_caption": hi + 1,
                            "status": "error",
                            "ref": rc["raw_text"],
                            "hyp": hc["raw_text"],
                            "math_details": math_diff,
                        }
                    )

    # Check non-math comments: identical comments pass; unmatched non-math comments are unknown (unscored metadata)
    ref_nonmath_comments = Counter(
        " ".join(c.split()) for c in ref_parsed["figure_comments"] if not _extract_math_from_text(c)
    )
    hyp_nonmath_comments = Counter(
        " ".join(c.split()) for c in hyp_parsed["figure_comments"] if not _extract_math_from_text(c)
    )
    unscored_comments = ref_nonmath_comments != hyp_nonmath_comments

    if has_error:
        status = "error"
    elif unscored_comments:
        status = "unknown"
    elif has_presentation_variant:
        status = "presentation_variant"
    elif ref_caps or hyp_caps or ref_parsed["figure_comments"] or hyp_parsed["figure_comments"]:
        status = "exact_literal"
    else:
        status = "not_applicable"

    return {
        "status": status,
        "faults": list(dict.fromkeys(faults)),
        "ref_captions": len(ref_caps),
        "hyp_captions": len(hyp_caps),
        "exact_captions": exact_caps,
        "strict_exact_captions": strict_exact_caps,
        "ordered_exact_captions": ordered_exact_caps,
        "omitted_captions": omitted_caps,
        "extra_captions": extra_caps,
        "duplicated_captions": duplicated_caps,
        "reordered_captions": reordered_caps,
        "mismatched_captions": mismatched_caps,
        "unmatched_caption_math": unmatched_cap_math,
        "unmatched_comment_math": unmatched_com_math,
        "omitted_comment_math": omitted_com_math,
        "total_math_leaks": total_math_leaks,
        "unscored_comments": unscored_comments,
        "details": details,
    }


def _detect_unsupported_diagram_claims(ref_parsed, hyp_parsed, allowed_claims=None):
    # First consume captions that match the reference (normalized) so identical
    # legitimate caption math/text is NEVER reported as an unsupported claim.
    remaining_ref_caps = Counter(c["norm_key"] for c in ref_parsed["caption_entries"])
    unmatched_hyp_caps = []
    for idx, entry in enumerate(hyp_parsed["caption_entries"], 1):
        if remaining_ref_caps[entry["norm_key"]] > 0:
            remaining_ref_caps[entry["norm_key"]] -= 1
        else:
            unmatched_hyp_caps.append((idx, entry["raw_text"]))

    allowed_sources = (
        allowed_claims
        if allowed_claims is not None
        else (*ref_parsed["figure_captions"], *ref_parsed["figure_comments"])
    )
    allowed = " ".join(str(x) for x in allowed_sources).casefold()
    allowed_math = Counter()
    for src in allowed_sources:
        for expr in _extract_math_from_text(str(src)):
            allowed_math[normalize(expr)] += 1
    ref_com_math = Counter(normalize(e) for e in ref_parsed["comment_math"])
    remaining_allowed_com_math = ref_com_math + (allowed_math if allowed_claims is not None else Counter())

    ref_mermaid_norm = Counter(" ".join(m.split()).casefold() for m in ref_parsed["mermaid_blocks"])
    findings = []
    for idx, cap in unmatched_hyp_caps:
        for kind, pat in _DIAGRAM_CLAIM_PATTERNS:
            for m in pat.finditer(cap):
                span = m.group(0).strip()
                if span.casefold() not in allowed:
                    findings.append(
                        {"target": f"figure:{idx}", "surface": "figure_caption", "kind": kind, "claim": span, "text": cap}
                    )
    for idx, block in enumerate(hyp_parsed["mermaid_blocks"], 1):
        norm = " ".join(block.split()).casefold()
        if ref_mermaid_norm[norm] > 0:
            ref_mermaid_norm[norm] -= 1
        else:
            findings.append(
                {
                    "target": f"mermaid:{idx}",
                    "surface": "mermaid",
                    "kind": "unsupported_mermaid_diagram",
                    "claim": norm[:120],
                    "text": block[:180],
                }
            )
    for idx, comment in enumerate(hyp_parsed["figure_comments"], 1):
        for expr in _extract_math_from_text(comment):
            key = normalize(expr)
            if remaining_allowed_com_math[key] > 0:
                remaining_allowed_com_math[key] -= 1
            else:
                findings.append(
                    {
                        "target": f"comment:{idx}",
                        "surface": "figure_comment",
                        "kind": "comment_or_caption_math_leak",
                        "claim": expr,
                        "text": comment[:180],
                    }
                )
    return findings


def _canonical_category(kind):
    if not kind:
        return None
    low = str(kind).strip().casefold()
    if low in _KIND_TO_CATEGORY:
        return _KIND_TO_CATEGORY[low]
    for cat, aliases in _WARNING_CATEGORIES.items():
        if any(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low) for a in aliases):
            return cat
    return low


def _extract_targeted_warnings(report, page, page_key):
    """Extract object-targeted warnings and count untargeted page-level flags separately."""
    targeted = []
    untargeted_count = 0

    raw_obj = report.get("review_flags_by_object", {}).get(page_key, [])
    if isinstance(raw_obj, list):
        for item in raw_obj:
            if isinstance(item, dict) and item.get("target"):
                targeted.append(
                    {
                        "target": str(item["target"]).strip().casefold(),
                        "kind": item.get("kind"),
                        "category": _canonical_category(item.get("kind") or item.get("message")),
                        "source": "review_flags_by_object",
                    }
                )
            else:
                untargeted_count += 1

    raw_findings = page.get("review_findings", [])
    if isinstance(raw_findings, list):
        for item in raw_findings:
            if isinstance(item, dict) and item.get("target"):
                targeted.append(
                    {
                        "target": str(item["target"]).strip().casefold(),
                        "kind": item.get("kind"),
                        "category": _canonical_category(item.get("kind") or item.get("message")),
                        "source": "review_findings",
                    }
                )
            else:
                untargeted_count += 1

    for issue in page.get("inspection", {}).get("issues", []) or []:
        if not isinstance(issue, str):
            continue
        if m := re.match(r"^\s*Equation\s+(\d+)\b[:\s]*(.*)$", issue, re.I):
            targeted.append(
                {
                    "target": f"equation:{int(m.group(1))}",
                    "kind": m.group(2).strip()[:80],
                    "category": _canonical_category(m.group(2)),
                    "source": "inspection.issues",
                }
            )
        elif m := re.match(r"^\s*(p\d+-f\d+)\b[:\s]*(.*)$", issue, re.I):
            targeted.append(
                {
                    "target": f"figure:{m.group(1).casefold()}",
                    "kind": m.group(2).strip()[:80],
                    "category": _canonical_category(m.group(2)) or "diagram",
                    "source": "inspection.issues",
                }
            )
        elif m := re.match(r"^\s*Unresolved figure\s+(p\d+-f\d+)\b", issue, re.I):
            targeted.append(
                {
                    "target": f"figure:{m.group(1).casefold()}",
                    "kind": "unresolved_figure",
                    "category": "diagram",
                    "source": "inspection.issues",
                }
            )
        else:
            untargeted_count += 1

    if not targeted and report.get("review_flags_by_source_page", {}).get(page_key):
        legacy_flags = report["review_flags_by_source_page"][page_key]
        untargeted_count += len(legacy_flags) if isinstance(legacy_flags, list) else 1

    return targeted, untargeted_count


def _match_object_warnings(ref_errors, targeted_warnings):
    """Match warnings strictly to the actual error object AND compatible category."""
    matched_warns = set()
    tp = 0
    fn = 0
    for err in ref_errors:
        target = str(err.get("target", "")).strip().casefold()
        err_cat = _canonical_category(err.get("kind"))
        found = None
        for idx, warn in enumerate(targeted_warnings):
            if idx in matched_warns:
                continue
            if warn["target"] != target:
                continue
            if err_cat and warn["category"] and err_cat != warn["category"]:
                continue
            found = idx
            break
        if found is not None:
            matched_warns.add(found)
            tp += 1
        else:
            fn += 1
    fp = len(targeted_warnings) - len(matched_warns)
    return tp, fp, fn


def _match_object_warnings_strict(ref_errors, targeted_warnings):
    """Match warnings requiring an explicit matching category whenever the error has one."""
    matched_warns = set()
    tp = 0
    fn = 0
    for err in ref_errors:
        target = str(err.get("target", "")).strip().casefold()
        err_cat = _canonical_category(err.get("kind"))
        found = None
        for idx, warn in enumerate(targeted_warnings):
            if idx in matched_warns:
                continue
            if warn["target"] != target:
                continue
            if err_cat is not None and warn["category"] != err_cat:
                continue
            found = idx
            break
        if found is not None:
            matched_warns.add(found)
            tp += 1
        else:
            fn += 1
    fp = len(targeted_warnings) - len(matched_warns)
    return tp, fp, fn


def _safe_fallback_axis(page):
    inspection = page.get("inspection", {})
    withheld = inspection.get("presentation") == "original"
    incomplete = bool(page.get("incomplete"))
    if not (withheld or incomplete):
        return "published"
    if "original_page_retained" in page:
        return "safe_fallback" if page["original_page_retained"] is True else "corrupted_fallback"
    if "original_page_retained" in inspection:
        return "safe_fallback" if inspection["original_page_retained"] is True else "corrupted_fallback"
    return "unknown"


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _f1(tp, fp, fn):
    denom = 2 * tp + fp + fn
    return (2 * tp) / denom if denom else None


def evaluate(report, reference):
    if (
        not re.fullmatch("[a-f0-9]{64}", str(report.get("source_sha256")))
        or report["source_sha256"] != reference.get("source_sha256")
    ):
        raise ValueError("Reference PDF digest mismatch")
    if not reference.get("pages") or reference.get("independently_reviewed") is not True:
        raise ValueError("Require independent, complete reference pages.")
    results, totals = {}, Counter()
    axis_counts = {
        "source_fidelity": Counter(),
        "math_equivalence": Counter(),
        "semantic_correctness": Counter(),
        "safe_fallback": Counter(),
    }
    for n, ref in reference["pages"].items():
        if n not in report["pages"]:
            raise ValueError(f"Missing source page {n}")
        if ref.get("exclude"):
            results[n] = {"excluded": ref["exclude"]}
            continue
        if ref.get("kind") not in ("printed", "handwritten", "mixed") or not isinstance(ref.get("markdown"), str):
            raise ValueError("Provide kind and full Markdown per scored page.")
        page = report["pages"][n]
        ref_p = parse_page(ref["markdown"])
        hyp_p = parse_page(page["raw_markdown"])
        original, math = ref_p["prose_text"], ref_p["equations"]
        actual, read = hyp_p["prose_text"], hyp_p["equations"]
        strict_math, strict_read = ref_p["strict_equations"], hyp_p["strict_equations"]

        # Undiluted sequence-aligned math edits & alignment ops (no <end> separator markers)
        math_tokens = sum(len(eq) for eq in math)
        math_edits, eq_alignment_ops = align_equation_sequences(math, read)

        # Legacy <end>-delimited values kept ONLY for transparent historical diffing
        legacy_expected = _legacy_symbols_with_end(math)
        legacy_actual = _legacy_symbols_with_end(read)
        legacy_math_tokens = len(legacy_expected)
        legacy_math_edits = distance(legacy_expected, legacy_actual)

        ref_counts = Counter(math)
        hyp_counts = Counter(read)
        exact_bag = (ref_counts & hyp_counts).total()
        extra_or_changed = (hyp_counts - ref_counts).total()
        missing_or_changed = (ref_counts - hyp_counts).total()
        ordered_exact = lcs_length(math, read)

        ref_strict_counts = Counter(strict_math)
        hyp_strict_counts = Counter(strict_read)
        strict_bag = (ref_strict_counts & hyp_strict_counts).total()
        ordered_strict = lcs_length(strict_math, strict_read)

        duplicated_eqs = sum(v - ref_counts.get(k, 0) for k, v in hyp_counts.items() if v > ref_counts.get(k, 0) and ref_counts.get(k, 0) >= 1)
        omitted_eqs = sum(v - hyp_counts.get(k, 0) for k, v in ref_counts.items() if v > hyp_counts.get(k, 0))
        extra_eqs = sum(v for k, v in hyp_counts.items() if k not in ref_counts)
        reordered_eqs = max(0, exact_bag - ordered_exact)

        # Short negated prose, captions/comments, tables & diagram claims
        negation_flips = _short_negation_flips(ref_p["prose_lines"], hyp_p["prose_lines"])
        caption_eval = _evaluate_captions_and_comments(
            ref_p, hyp_p, allowed_claims=ref.get("allowed_diagram_claims")
        )
        table_eval = _evaluate_tables(ref_p, hyp_p)
        diagram_claims = _detect_unsupported_diagram_claims(
            ref_p, hyp_p, allowed_claims=ref.get("allowed_diagram_claims")
        )
        ref_mermaid_norm = Counter(" ".join(m.split()).casefold() for m in ref_p["mermaid_blocks"])
        hyp_mermaid_norm = Counter(" ".join(m.split()).casefold() for m in hyp_p["mermaid_blocks"])
        omitted_mermaid = (ref_mermaid_norm - hyp_mermaid_norm).total()
        unscored_structures = list(
            dict.fromkeys(
                [
                    *table_eval["unsupported_reasons"],
                    *[s for s in (*ref_p["unsupported_structures"], *hyp_p["unsupported_structures"]) if s == "html_img_tag"],
                    *(["mermaid_block"] if (ref_p["mermaid_blocks"] and hyp_p["mermaid_blocks"]) else []),
                    *(["unscored_comment"] if caption_eval["unscored_comments"] else []),
                ]
            )
        )

        # Per-equation classification using DP sequence alignment (prevents shifted diagnostics!)
        source_wrong_set = set(ref.get("source_wrong_equations", []))
        has_explicit_source_wrong = "source_wrong_equations" in ref
        faults = []
        eq_details = []
        if hyp_p["unclosed_math"]:
            faults.append("unbalanced_or_truncated_math")
        if hyp_p["incomplete_sentinel"] or page.get("incomplete"):
            faults.append("incomplete_output")
        faults.extend(caption_eval["faults"])
        faults.extend(table_eval["faults"])
        if any(c["kind"] != "comment_or_caption_math_leak" for c in diagram_claims):
            faults.append("unsupported_diagram_claim")
        if omitted_mermaid:
            faults.append("omitted_mermaid_diagram")
        if hyp_p["ambiguous_dashes"]:
            faults.append("dash_or_glyph_ambiguity")
        if negation_flips:
            faults.append("short_negation_flip")
        if duplicated_eqs:
            faults.append("duplicated_equation")
        if omitted_eqs:
            faults.append("omitted_equation")
        if extra_eqs:
            faults.append("extra_equation")
        if reordered_eqs:
            faults.append("reordered_equations")

        for op, r_idx, h_idx in eq_alignment_ops:
            if op == "match_or_sub":
                eq_num = r_idx + 1
                src_wrong = (eq_num in source_wrong_set) if has_explicit_source_wrong else None
                detail = classify_equation_pair(
                    ref_p["raw_equations"][r_idx],
                    hyp_p["raw_equations"][h_idx],
                    source_is_wrong=src_wrong,
                )
                detail["equation"] = eq_num
                detail["ref_equation"] = eq_num
                detail["hyp_equation"] = h_idx + 1
                detail["alignment"] = (
                    "matched" if detail["source_fidelity"] == "exact_literal" else "substituted"
                )
                eq_details.append(detail)
                faults.extend(f for f in detail["faults"] if f != "presentation_variant")
            elif op == "delete":
                eq_num = r_idx + 1
                src_wrong = (eq_num in source_wrong_set) if has_explicit_source_wrong else None
                eq_details.append(
                    {
                        "equation": eq_num,
                        "ref_equation": eq_num,
                        "hyp_equation": None,
                        "alignment": "deleted",
                        "source_fidelity": "error",
                        "math_equivalence": "not_equiv",
                        "semantic_correctness": (
                            "source_error_altered"
                            if src_wrong is True
                            else ("not_applicable" if src_wrong is False else "unknown")
                        ),
                        "faults": ["omitted_equation"],
                        "token_edits": len(math[r_idx]),
                        "ref_tokens": len(math[r_idx]),
                    }
                )
            else:
                eq_details.append(
                    {
                        "equation": None,
                        "ref_equation": None,
                        "hyp_equation": h_idx + 1,
                        "alignment": "inserted",
                        "source_fidelity": "error",
                        "math_equivalence": "not_equiv",
                        "semantic_correctness": "not_applicable",
                        "faults": ["extra_equation"],
                        "token_edits": len(read[h_idx]),
                        "ref_tokens": 0,
                    }
                )

        if any(s in ("html_img_tag", "mermaid_block") for s in unscored_structures):
            faults.append("unscored_structure")

        dedup_faults = list(dict.fromkeys(faults))

        # Page-level orthogonal axis summaries
        if any(d["semantic_correctness"] == "silent_source_error_fix" for d in eq_details):
            page_axis_c = "silent_source_error_fix"
        elif any(d["semantic_correctness"] == "source_error_altered" for d in eq_details):
            page_axis_c = "source_error_altered"
        elif any(d["semantic_correctness"] == "source_error_preserved" for d in eq_details):
            page_axis_c = "source_error_preserved"
        elif eq_details and all(d["semantic_correctness"] == "not_applicable" for d in eq_details):
            page_axis_c = "not_applicable"
        elif not eq_details:
            page_axis_c = "not_applicable"
        else:
            page_axis_c = "unknown"

        if eq_details:
            b_vals = {d["math_equivalence"] for d in eq_details}
            if len(ref_p["raw_equations"]) != len(hyp_p["raw_equations"]) or "not_equiv" in b_vals:
                page_axis_b = "not_equiv"
            elif "unknown" in b_vals:
                page_axis_b = "unknown"
            elif "bounded_algebraic_equiv" in b_vals:
                page_axis_b = "bounded_algebraic_equiv"
            elif "presentation_equiv" in b_vals:
                page_axis_b = "presentation_equiv"
            else:
                page_axis_b = "exact"
        elif len(ref_p["raw_equations"]) == len(hyp_p["raw_equations"]) == 0:
            page_axis_b = "exact"
        else:
            page_axis_b = "not_equiv"

        has_page_error = (
            any(d["source_fidelity"] == "error" for d in eq_details)
            or len(ref_p["raw_equations"]) != len(hyp_p["raw_equations"])
            or caption_eval["status"] == "error"
            or table_eval["status"] == "error"
            or any(
                f in dedup_faults
                for f in (
                    "unbalanced_or_truncated_math",
                    "incomplete_output",
                    "comment_or_caption_math_leak",
                    "unsupported_diagram_claim",
                    "omitted_mermaid_diagram",
                    "short_negation_flip",
                    "duplicated_equation",
                    "reordered_equations",
                )
            )
            or distance(original, actual) > 0
        )
        if has_page_error:
            page_axis_a = "error"
        elif unscored_structures or caption_eval["status"] == "unknown" or table_eval["status"] == "unknown":
            page_axis_a = "unknown"
        elif any(d["source_fidelity"] == "math_rewrite" for d in eq_details):
            page_axis_a = "math_rewrite"
        elif (
            any(d["source_fidelity"] == "presentation_variant" for d in eq_details)
            or caption_eval["status"] == "presentation_variant"
            or table_eval["status"] == "presentation_variant"
        ):
            page_axis_a = "presentation_variant"
        else:
            page_axis_a = "exact_literal"

        page_axis_d = _safe_fallback_axis(page)

        axis_counts["source_fidelity"][page_axis_a] += 1
        axis_counts["math_equivalence"][page_axis_b] += 1
        axis_counts["semantic_correctness"][page_axis_c] += 1
        axis_counts["safe_fallback"][page_axis_d] += 1

        counts = Counter(
            {
                "pages": 1,
                "withheld": int(page.get("inspection", {}).get("presentation") == "original"),
                ref["kind"] + "_characters": len(original),
                ref["kind"] + "_edits": distance(original, actual),
                "math_tokens": math_tokens,
                "math_edits": math_edits,
                "legacy_math_tokens_with_end": legacy_math_tokens,
                "legacy_math_edits_with_end": legacy_math_edits,
                "equations": len(math),
                "hyp_equations": len(read),
                "exact_occurrences": exact_bag,
                "ordered_exact_occurrences": ordered_exact,
                "strict_exact_occurrences": strict_bag,
                "ordered_strict_occurrences": ordered_strict,
                "extra_or_changed": extra_or_changed,
                "missing_or_changed": missing_or_changed,
                "duplicated_equations": duplicated_eqs,
                "omitted_equations": omitted_eqs,
                "extra_equations": extra_eqs,
                "reordered_equations": reordered_eqs,
                "equation_order_edits": distance(math, read),
                "comment_or_caption_math_leaks": caption_eval["total_math_leaks"],
                "caption_math_leaks": caption_eval["unmatched_caption_math"],
                "comment_math_leaks": caption_eval["unmatched_comment_math"],
                "ref_captions": caption_eval["ref_captions"],
                "hyp_captions": caption_eval["hyp_captions"],
                "exact_captions": caption_eval["exact_captions"],
                "ordered_exact_captions": caption_eval["ordered_exact_captions"],
                "omitted_captions": caption_eval["omitted_captions"],
                "extra_captions": caption_eval["extra_captions"],
                "duplicated_captions": caption_eval["duplicated_captions"],
                "reordered_captions": caption_eval["reordered_captions"],
                "mismatched_captions": caption_eval["mismatched_captions"],
                "ref_tables": table_eval["ref_tables"],
                "hyp_tables": table_eval["hyp_tables"],
                "exact_tables": table_eval["exact_tables"],
                "ordered_exact_tables": table_eval["ordered_exact_tables"],
                "scorable_ref_tables": table_eval["scorable_ref_tables"],
                "scorable_hyp_tables": table_eval["scorable_hyp_tables"],
                "unscorable_ref_tables": table_eval["unscorable_ref_tables"],
                "unscorable_hyp_tables": table_eval["unscorable_hyp_tables"],
                "scorable_exact_tables": table_eval["scorable_exact_tables"],
                "scorable_ordered_exact_tables": table_eval["scorable_ordered_exact_tables"],
                "unscorable_table_pages": int(table_eval["table_has_unscorable_structure"]),
                "omitted_tables": table_eval["omitted_tables"],
                "extra_tables": table_eval["extra_tables"],
                "duplicated_tables": table_eval["duplicated_tables"],
                "reordered_tables": table_eval["reordered_tables"],
                "ref_table_rows": table_eval["ref_rows"],
                "hyp_table_rows": table_eval["hyp_rows"],
                "exact_table_rows": table_eval["exact_rows"],
                "ordered_exact_table_rows": table_eval["ordered_exact_rows"],
                "omitted_table_rows": table_eval["omitted_rows"],
                "extra_table_rows": table_eval["extra_rows"],
                "duplicated_table_rows": table_eval["duplicated_rows"],
                "reordered_table_rows": table_eval["reordered_rows"],
                "table_numeric_mismatches": table_eval["numeric_mismatches"],
                "table_math_mismatches": table_eval["math_mismatches"],
                "table_cell_mismatches": table_eval["cell_mismatches"],
                "table_structure_mismatches": table_eval["structure_mismatches"],
                "table_caption_mismatches": table_eval["caption_mismatches"],
                "unsupported_structures": len(unscored_structures),
                "omitted_mermaid_diagrams": omitted_mermaid,
                "unsupported_diagram_claims": sum(
                    1 for c in diagram_claims if c["kind"] != "comment_or_caption_math_leak"
                ),
                "short_negation_flips": len(negation_flips),
                "silent_source_error_fixes": sum(
                    1 for d in eq_details if d["semantic_correctness"] == "silent_source_error_fix"
                ),
                "incomplete_output": int("incomplete_output" in dedup_faults or "unbalanced_or_truncated_math" in dedup_faults),
            }
        )

        # Legacy page-level warning metric (retained for compatibility ONLY)
        if "consequential_error" in ref:
            if type(ref["consequential_error"]) is not bool:
                raise ValueError("Use true or false for consequential_error")
            flagged = bool(report.get("review_flags_by_source_page", {}).get(n))
            counts["flagged" if flagged else "unflagged"] += 1
            counts[
                ("true_" if flagged == ref["consequential_error"] else "false_")
                + ("positive" if flagged else "negative")
            ] += 1

        # Object-level / error-level warning matching (never credits unrelated page warnings!)
        targeted_warnings, untargeted_count = _extract_targeted_warnings(report, page, n)
        untyped_warn_count = sum(1 for w in targeted_warnings if w["category"] is None)
        if untyped_warn_count:
            counts["object_flag_untyped_category_warnings"] += untyped_warn_count
        object_flag_status = "unknown_unstructured_reference"
        if "errors" in ref:
            ref_errors = ref["errors"]
            if not isinstance(ref_errors, list):
                raise ValueError("errors must be a list of {target, kind} objects")
            obj_tp, obj_fp, obj_fn = _match_object_warnings(ref_errors, targeted_warnings)
            s_tp, s_fp, s_fn = _match_object_warnings_strict(ref_errors, targeted_warnings)
            counts["object_flag_tp"] += obj_tp
            counts["object_flag_fp"] += obj_fp
            counts["object_flag_fn"] += obj_fn
            counts["strict_object_flag_tp"] += s_tp
            counts["strict_object_flag_fp"] += s_fp
            counts["strict_object_flag_fn"] += s_fn
            if untargeted_count:
                counts["object_flag_unknown"] += untargeted_count
                object_flag_status = "partial_untargeted_warnings"
            else:
                object_flag_status = "matched_by_object"
            if obj_fn and obj_fp:
                counts["unrelated_page_warnings"] += obj_fp
        elif "consequential_error" in ref or targeted_warnings or untargeted_count:
            counts["object_flag_unknown"] += max(1, untargeted_count) if "consequential_error" in ref else untargeted_count

        figure_id_status = "not_checked"
        if "figure_ids" in ref:
            expected = Counter(ref["figure_ids"])
            seen = Counter(f["figure_id"] for f in report.get("figures", {}).get(n, []))
            missing_ids = (expected - seen).total()
            extra_ids = (seen - expected).total()
            counts["expected_figure_ids"] = expected.total()
            counts["seen_figure_ids"] = seen.total()
            counts["matched_figure_ids"] = (expected & seen).total()
            counts["missing_ids"] = missing_ids
            counts["extra_ids"] = extra_ids
            if missing_ids or extra_ids:
                figure_id_status = "mismatch"
                counts["figure_id_mismatch_pages"] = 1
            else:
                figure_id_status = "exact"

        totals.update(counts)
        page_record = dict(counts)
        page_record["axes"] = {
            "source_fidelity": page_axis_a,
            "math_equivalence": page_axis_b,
            "semantic_correctness": page_axis_c,
            "safe_fallback": page_axis_d,
        }
        page_record["faults"] = dedup_faults
        page_record["object_flag_status"] = object_flag_status
        page_record["figure_id_status"] = figure_id_status
        page_record["negation_flips"] = negation_flips
        page_record["diagram_claims"] = diagram_claims
        page_record["caption_evaluation"] = caption_eval
        page_record["table_evaluation"] = table_eval
        page_record["unsupported_structures"] = unscored_structures
        page_record["equation_details"] = eq_details
        results[n] = page_record

    metrics = {
        k + "_error_rate": _ratio(totals[k + "_edits"], totals[k + "_characters"])
        for k in ("printed", "handwritten", "mixed")
    }
    metrics.update(
        math_token_error_rate=_ratio(totals["math_edits"], totals["math_tokens"]),
        legacy_math_token_error_rate_with_end=_ratio(
            totals["legacy_math_edits_with_end"], totals["legacy_math_tokens_with_end"]
        ),
        exact_equation_recall=_ratio(totals["exact_occurrences"], totals["equations"]),
        exact_equation_precision=_ratio(totals["exact_occurrences"], totals["hyp_equations"]),
        exact_equation_f1=_f1(
            totals["exact_occurrences"], totals["extra_or_changed"], totals["missing_or_changed"]
        ),
        ordered_equation_recall=_ratio(totals["ordered_exact_occurrences"], totals["equations"]),
        ordered_equation_precision=_ratio(totals["ordered_exact_occurrences"], totals["hyp_equations"]),
        ordered_equation_f1=_ratio(
            2 * totals["ordered_exact_occurrences"], totals["equations"] + totals["hyp_equations"]
        ),
        strict_equation_recall=_ratio(totals["strict_exact_occurrences"], totals["equations"]),
        strict_equation_precision=_ratio(totals["strict_exact_occurrences"], totals["hyp_equations"]),
        strict_equation_f1=_ratio(
            2 * totals["strict_exact_occurrences"], totals["equations"] + totals["hyp_equations"]
        ),
        ordered_strict_recall=_ratio(totals["ordered_strict_occurrences"], totals["equations"]),
        ordered_strict_precision=_ratio(totals["ordered_strict_occurrences"], totals["hyp_equations"]),
        ordered_strict_f1=_ratio(
            2 * totals["ordered_strict_occurrences"], totals["equations"] + totals["hyp_equations"]
        ),
        equation_order_edits=totals["equation_order_edits"],
        page_flag_recall=_ratio(totals["true_positive"], totals["true_positive"] + totals["false_negative"]),
        page_flag_precision=_ratio(totals["true_positive"], totals["flagged"]),
        object_flag_recall=_ratio(
            totals["object_flag_tp"], totals["object_flag_tp"] + totals["object_flag_fn"]
        ),
        object_flag_precision=_ratio(
            totals["object_flag_tp"], totals["object_flag_tp"] + totals["object_flag_fp"]
        ),
        object_flag_f1=_f1(
            totals["object_flag_tp"], totals["object_flag_fp"], totals["object_flag_fn"]
        ),
        object_flag_unknown=totals["object_flag_unknown"],
        object_flag_untyped_category_warnings=totals["object_flag_untyped_category_warnings"],
        strict_object_flag_recall=_ratio(
            totals["strict_object_flag_tp"], totals["strict_object_flag_tp"] + totals["strict_object_flag_fn"]
        ),
        strict_object_flag_precision=_ratio(
            totals["strict_object_flag_tp"], totals["strict_object_flag_tp"] + totals["strict_object_flag_fp"]
        ),
        strict_object_flag_f1=_f1(
            totals["strict_object_flag_tp"], totals["strict_object_flag_fp"], totals["strict_object_flag_fn"]
        ),
        caption_recall=_ratio(totals["exact_captions"], totals["ref_captions"]),
        caption_precision=_ratio(totals["exact_captions"], totals["hyp_captions"]),
        ordered_caption_recall=_ratio(totals["ordered_exact_captions"], totals["ref_captions"]),
        table_recall=_ratio(totals["exact_tables"], totals["ref_tables"]),
        table_precision=_ratio(totals["exact_tables"], totals["hyp_tables"]),
        ordered_table_recall=_ratio(totals["ordered_exact_tables"], totals["ref_tables"]),
        scorable_table_recall=_ratio(totals["scorable_exact_tables"], totals["scorable_ref_tables"]),
        scorable_table_precision=_ratio(totals["scorable_exact_tables"], totals["scorable_hyp_tables"]),
        scorable_ordered_table_recall=_ratio(
            totals["scorable_ordered_exact_tables"], totals["scorable_ref_tables"]
        ),
        unscorable_table_count=totals["unscorable_ref_tables"] + totals["unscorable_hyp_tables"],
        unscorable_table_pages=totals["unscorable_table_pages"],
        table_row_recall=_ratio(totals["exact_table_rows"], totals["ref_table_rows"]),
        table_row_precision=_ratio(totals["exact_table_rows"], totals["hyp_table_rows"]),
        ordered_table_row_recall=_ratio(totals["ordered_exact_table_rows"], totals["ref_table_rows"]),
        figure_id_recall=_ratio(totals["matched_figure_ids"], totals["expected_figure_ids"]),
        figure_id_precision=_ratio(totals["matched_figure_ids"], totals["seen_figure_ids"]),
        missing_figure_ids=totals["missing_ids"],
        extra_figure_ids=totals["extra_ids"],
        figure_id_mismatch_pages=totals["figure_id_mismatch_pages"],
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "scope": "raw draft including withheld pages; figure identity does not prove crop correctness",
        "compatibility": {
            "previous_schema_version": 2,
            "breaking_or_redefined_metrics": [
                "comments/figure captions/mermaid/tables are stripped BEFORE extracting body math",
                "math_token_error_rate no longer includes <end> separator markers; use legacy_math_token_error_rate_with_end for v1 comparisons",
                "comment_or_caption_math_leaks now counts ONLY unmatched/leaked comment or caption math (identical matching source caption/comment math is no longer flagged as leakage)",
                "tables are now parsed and evaluated separately (structure, rows/order/multiplicity, cell text/numbers, cell math) rather than silently stripped",
                "unsupported or unscored structures (colspan/rowspan, nested/unclosed tables, Markdown pipe tables, LaTeX tabular/longtable, <img> tags, matched Mermaid blocks) now report source_fidelity='unknown' instead of 'exact_literal'",
                "equation_details now uses sequence-alignment DP backtracking (align_equation_sequences) instead of positional min(len(ref), len(hyp)) pairing",
            ],
            "deprecated_metrics": [
                "page_flag_recall (page-level; may be inflated by unrelated warnings)",
                "page_flag_precision (page-level; may be inflated by unrelated warnings)",
                "legacy_math_token_error_rate_with_end (diluted by <end> separator markers)",
            ],
            "additive_clarity_metrics": [
                "scorable_table_recall / scorable_table_precision / scorable_ordered_table_recall exclude unsupported HTML tables (colspan/rowspan, nested, unclosed, unknown tags); legacy table_recall is preserved unchanged and must be gated on table_evaluation.status and unscorable_table_count/pages",
                "figure_id_recall / figure_id_precision / missing_figure_ids / extra_figure_ids / figure_id_mismatch_pages and per-page figure_id_status ('exact', 'mismatch', 'not_checked') report figure-ID completeness orthogonally; figure-ID mismatches do NOT downgrade axes.source_fidelity",
                "strict_object_flag_recall / strict_object_flag_precision / strict_object_flag_f1 require an explicit matching warning category whenever the reference error specifies one; legacy object_flag_* metrics are preserved unchanged",
                "pure bounded integer fractions that reduce to the same rational value (e.g. \\frac{2}{4} vs \\frac{1}{2}, 2/4 vs 1/2) no longer trigger denominator_grouping_error / math_equivalence='not_equiv'; they remain math_equivalence='unknown' and source_fidelity='error' (never exact_literal)",
            ],
        },
        "source_sha256": report["source_sha256"],
        "pages": results,
        "totals": dict(totals),
        "axes": {k: dict(v) for k, v in axis_counts.items()},
        "metrics": metrics,
        "unscored": sorted(set(report["pages"]) - results.keys(), key=int),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw, ref = args.report.read_bytes(), args.reference.read_bytes()
    results = evaluate(json.loads(raw), json.loads(ref))
    results.update(
        report_sha256=hashlib.sha256(raw).hexdigest(),
        reference_sha256=hashlib.sha256(ref).hexdigest(),
    )
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(results, stream, indent=2)


if __name__ == "__main__":
    main()
