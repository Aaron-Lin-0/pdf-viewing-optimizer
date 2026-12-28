"""Typeset OCRia and digital-PDF Markdown without altering original transcripts."""
import json
import re
import subprocess

from .localvault_latex import _run_pandoc, _sanitize_math_block, clamp_latex_tables, escape_latex_text, notebook_caption_tex
from .localvault_notebook_vision import latex
from . import localvault_ocria_benchmark as backend

FENCE = chr(96) * 3
DRAWING = re.compile(r"!\[([^\]\n]+)\](?:\([^)\n]*\))?")
TABLE = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.I | re.S)
_LV_FIGURE_RE = re.compile(r"<!--\s*lv-figure\s*:\s*\{.*?\}\s*-->", re.I | re.S)
_ARROW_LINE_RE = re.compile(
    r"^\s*(?:\$?\s*(?:\\(?:up|down|left|right|ne|se|nw|sw|Up|Down|Left|Right|Long|long)arrow|"
    r"\\(?:implies|impliedby|iff|therefore|because|to)|"
    r"\\overset\{[^{}]*\}\{\\[a-zA-Z]*arrow\})|[↑↓→←⇒⇐↗↘↖↙∴])"
)
_STANDALONE_ARROW_END_RE = re.compile(
    r"(?:\\(?:up|down|left|right|ne|se|nw|sw)arrow\s*\$|[↑↓→←⇒⇐↗↘])\s*$"
)
_PURE_INLINE_MATH_RE = re.compile(r"^\s*\$[^$\n]+\$\s*$")
_MATH_CONTINUATION_RE = re.compile(r"^\s*\$\s*(?:=|\\approx|\\simeq|\\equiv|\\implies|\\Rightarrow|\\to|\\therefore)")
_LABEL_START_RE = re.compile(r"^\s*(?:\*\*[^*\n]+:\*\*|<u>[^<\n]+</u>:|(?:Ex|Note|Case|Rule|where)\s*:|\([a-z0-9]+\))", re.I)
_TRAILING_CONT_WORD_RE = re.compile(
    r"(?:[,&+\-=/]|(?:\b(?:and|or|of|the|a|an|to|in|for|with|by|at|on|from|as|is|are|was|were|that|which|where|towards?)))\s*$",
    re.I,
)
_STRUCTURAL_LINE_RE = re.compile(r"^\s*(?:$|#{1,6}\s|[*+-]\s|\d+[.)]\s|>|\||<table\b|</table|<div\b|!\[|<!--|```|~~~|\$\$)")

EXTRA = r"""
\usepackage[normalem]{ulem}
\usepackage{booktabs,longtable,array,calc,multirow,needspace,adjustbox}
\providecommand{\tightlist}{\setlength{\itemsep}{0pt}\setlength{\parskip}{0pt}}
\providecommand{\pandocbounded}[1]{#1}
\providecommand{\passthrough}[1]{#1}
\providecommand{\real}[1]{#1}
"""


def clean(raw, titles, *, base_level=1):
    """Strip wrapper furniture and dedupe outline titles while preserving heading hierarchy."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.lower().startswith(FENCE + "markdown"):
        text = text[len(FENCE + "markdown"):].strip()
        if text.endswith(FENCE):
            text = text[:-3].rstrip()
    text = re.sub(r"</?(?:page_header|page_footer|page_number|watermark)\b[^>]*>", "", text, flags=re.I)

    def key(value):
        value = re.sub(r"<[^>]*>", "", value).casefold()
        if value.startswith("**") and value.endswith("**") and "$" not in value:
            value = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", value[2:-2])
        # Punctuation, signs and small words can distinguish mathematical titles.
        if re.fullmatch(r"[\w ]+:", value):
            value = value[:-1]
        return " ".join(value.split())

    known = {key(t) for t in titles}
    target_base = max(1, min(6, int(base_level)))
    lines = text.splitlines()

    # Pass 1: find kept headings outside fenced code blocks so relative hierarchy is preserved.
    in_fence = False
    kept_levels = []
    parsed_headings = {}
    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith(FENCE):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,6})[ \t]+(.+)$", line)
        if not m:
            continue
        heading_text = re.sub(r"</?u>", "", m[2]).strip()
        if key(heading_text) and key(heading_text) in known:
            known.remove(key(heading_text))
            parsed_headings[idx] = None
        else:
            lvl = len(m[1])
            parsed_headings[idx] = (lvl, heading_text)
            kept_levels.append(lvl)

    offset = (target_base - min(kept_levels)) if kept_levels else 0
    out_lines = []
    for idx, line in enumerate(lines):
        if idx in parsed_headings:
            info = parsed_headings[idx]
            if info is None:
                out_lines.append("")
            else:
                lvl, heading_text = info
                new_lvl = max(1, min(6, lvl + offset))
                out_lines.append(f"{'#' * new_lvl} {heading_text}")
        else:
            out_lines.append(line)

    text = "\n".join(out_lines)
    return re.sub(r"(?m)^([^\n]+:)\n(?=[*+-] )", r"\1\n\n", text).strip()


def _should_preserve_break(prev_line: str, curr_line: str) -> bool:
    """Return True when consecutive lines in a paragraph represent intentional line breaks."""
    prev = prev_line.rstrip()
    curr = curr_line.strip()
    if not prev or not curr:
        return False
    if prev.endswith(("  ", "\\", ":")):
        return True
    if _STRUCTURAL_LINE_RE.match(prev) or _STRUCTURAL_LINE_RE.match(curr):
        return False
    if _ARROW_LINE_RE.match(prev) or _ARROW_LINE_RE.match(curr) or _STANDALONE_ARROW_END_RE.search(prev):
        return True
    if _PURE_INLINE_MATH_RE.match(curr) or _MATH_CONTINUATION_RE.match(curr):
        return True
    if _PURE_INLINE_MATH_RE.match(prev) and (len(curr) < 55 or curr[0] in ("$", "(", "*") or curr.lower().startswith("where ")):
        return True
    if _LABEL_START_RE.match(curr) and not _TRAILING_CONT_WORD_RE.search(prev):
        return True
    # Keep short parallel callout/note lines separate while joining long/lowercase prose wraps.
    if len(prev) < 52 and not _TRAILING_CONT_WORD_RE.search(prev) and not prev.endswith((".", "!", "?")):
        first = curr.lstrip("([\"'*")
        if first and (first[0].isupper() or first[0].isdigit()):
            return True
    return False


def _preprocess_line_breaks(markdown_text: str) -> str:
    """Mark intentional breaks with Pandoc hard-break trailing spaces; let soft wraps join."""
    lines = markdown_text.split("\n")
    out = []
    in_fence = False
    in_display_math = False
    in_table = False

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(FENCE):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        if stripped.startswith("<table"):
            in_table = True
        if in_table:
            out.append(line)
            if "</table>" in stripped.lower():
                in_table = False
            continue
        if stripped.startswith("$$") and not (stripped.endswith("$$") and len(stripped) > 4):
            in_display_math = not in_display_math
            out.append(line)
            continue
        if in_display_math or stripped.startswith("$$"):
            out.append(line)
            continue

        if idx + 1 < len(lines):
            nxt = lines[idx + 1]
            if not _STRUCTURAL_LINE_RE.match(line) and not _STRUCTURAL_LINE_RE.match(nxt):
                if _should_preserve_break(line, nxt):
                    out.append(line.rstrip() + "  ")
                    continue
        out.append(line)
    return "\n".join(out)


def _escape_md_alt(text: str) -> str:
    return " ".join(text.split()).replace("[", r"\[").replace("]", r"\]")


def render_page_markdown(cleaned_md, *, figure_markers=None, resolved_figures=None):
    """Replace figure placeholders in cleaned Markdown with resolved relative asset links."""
    if not figure_markers or not resolved_figures or len(figure_markers) != len(resolved_figures):
        return cleaned_md
    out = []
    cursor = 0
    for marker, fig in zip(figure_markers, resolved_figures):
        start, end = marker.source_span
        out.append(cleaned_md[cursor:start])
        asset_rel = fig.asset_rel.replace("\\", "/")
        alt = _escape_md_alt(fig.display_caption or fig.caption)
        if marker.is_mermaid:
            out.append(marker.raw_text.rstrip() + f"\n\n![{alt}]({asset_rel})")
        elif fig.context_rel:
            out.append(f"![Original context, labels unconfirmed]({fig.context_rel})")
        elif fig.link_only:
            out.append(f"[Check diagram on original page {fig.page}](assets/source-p{fig.page}.png)")
        elif fig.uncertain:
            fb_rel = (fig.fallback_rel or fig.asset_rel).replace("\\", "/")
            out.append(f"![{alt}]({asset_rel})\n\n*Uncertain diagram boundary — see [source page {fig.page}]({fb_rel}).*")
        else:
            out.append(f"![{alt}]({asset_rel})")
        cursor = end
    out.append(cleaned_md[cursor:])
    return "".join(out)


def _figure_tex_block(marker, fig, width_fraction=None) -> str:
    asset_rel = fig.asset_rel.replace("\\", "/")
    if fig.source == "native-band":
        return rf"\lvnativeband{{{asset_rel}}}"
    if fig.context_rel:
        return rf"\lvfigure{{{fig.context_rel}}}{{Original context. Check both diagram labels.}}{{{fig.page}}}{{0}}"
    if fig.link_only and not marker.is_mermaid:
        return rf"\par\hyperlink{{appendix-p{fig.page}}}{{Check diagram on original page {fig.page}}}\par"
    caption = "" if fig.caption_label else notebook_caption_tex(fig.display_caption or fig.caption)
    if fig.appendix_caption:
        link = rf"\hyperlink{{appendix-p{fig.page}}}{{Check original diagram (Source p.~{fig.page})}}"
        return (r"\par\noindent\begin{minipage}{\linewidth}\centering " + link
                + (r"\captionof{figure}{Unverified description: " + caption + "}" if caption else "")
                + r"\end{minipage}\par")
    uncertain_flag = "1" if fig.uncertain else "0"
    lv_fig = rf"\lvfigure{{{asset_rel}}}{{{caption}}}{{{fig.page}}}{{{uncertain_flag}}}"
    if width_fraction is not None:
        lv_fig = rf"\lvfigurewidth{{{asset_rel}}}{{{caption}}}{{{fig.page}}}{{{uncertain_flag}}}{{{width_fraction:.4f}}}"
    if marker.is_mermaid:
        inner = re.sub(r"^```[^\n]*\n|\n```[ \t]*$", "", marker.raw_text.strip(), flags=re.S)
        code_lines = "\n".join(
            r"\noindent\texttt{" + escape_latex_text(line) + r"}\par"
            for line in inner.splitlines()
        )
        return r"{\small " + code_lines + "}\n\n" + lv_fig
    return lv_fig


def _bookmark_safe_heading_math(line: str) -> str:
    """Keep visible heading math verbatim but use inert text in PDF bookmarks.

    unicode-math commands (notably Delta) cannot always expand in a PDF string.
    Only the bookmark representation is simplified; printed equations stay intact.
    """
    if not re.match(r"\s*\\(?:chapter|section|subsection|subsubsection)\*?\{", line):
        return line
    def safe(match):
        plain = re.sub(r"\\([A-Za-z]+)", r"\1", match[1])
        plain = re.sub(r"[^A-Za-z0-9\s=+*/.,():<>-]", " ", plain)
        plain = " ".join(plain.split()) or "equation"
        return r"\texorpdfstring{" + match[0] + "}{" + escape_latex_text(plain) + "}"
    return re.sub(r"\\\((.*?)\\\)", safe, line)


def _guard_headings_and_annotations(tex: str) -> str:
    """Add \\Needspace orphan guards without flattening heading levels."""
    tex = re.sub(r"\\(?:paragraph|subparagraph)(\*?)\{", r"\\subsubsection*{", tex)
    lines = tex.splitlines()
    guarded = []
    for line in lines:
        s = line.lstrip()
        if s.startswith(r"\Needspace"):
            guarded.append(line)
            continue
        if re.match(r"\\section\*?\{", s):
            guarded.append(r"\Needspace{7\baselineskip}")
        elif re.match(r"\\subsection\*?\{", s):
            guarded.append(r"\Needspace{5\baselineskip}")
        elif re.match(r"\\subsubsection\*?\{", s):
            guarded.append(r"\Needspace{4\baselineskip}")
        guarded.append(line)
    return "\n".join(guarded)


_PAIR_LABEL = re.compile(r"(?m)^\$\$([A-Za-z])\s*=\s*((?:\\(?:theta|pi|alpha|beta)|[0-9./ -]){1,12})\$\$\s*\Z")


def _figure_pair(text, markers, figures, widths, cursor):
    """Only pair consecutive same-row crops with no prose between them."""
    a, b = figures
    left, right = markers
    if (left.is_mermaid or right.is_mermaid or a.kind != b.kind or a.page != b.page
            or a.asset_rel == b.asset_rel or a.kind not in ("drawing", "image")
            or any(f.link_only or f.uncertain or not f.bbox or f.asset_type == "full_page_fallback"
                   or not 0 < (widths.get(f.figure_id) or 0) <= .47 for f in figures)):
        return None
    x, y, r, bottom = a.bbox
    u, v, end, lower = b.bbox
    overlap = min(bottom, lower) - max(y, v)
    if not (0 <= u - r <= 85 and overlap >= .8 * max(bottom-y, lower-v)
            and .7 <= (r-x)/(end-u) <= 1.43):
        return None
    start = left.source_span[0]
    gap = text[left.source_span[1]:right.source_span[0]]
    labels = ["", ""]
    if gap.strip():
        # Two short, parallel display labels, e.g. T = theta/2 and T = 2 theta.
        first = _PAIR_LABEL.search(text, cursor, start)
        second = _PAIR_LABEL.fullmatch(gap.strip())
        if not first or not second or first[1] != second[1]:
            return None
        start = first.start()
        labels = [latex("math", m[0].strip()[2:-2]) for m in (first, second)]
        if not all(labels):
            return None
    blocks = []
    for marker, fig, label in zip(markers, figures, labels):
        block = _figure_tex_block(marker, fig, widths[fig.figure_id] / .48)
        blocks.append(r"\begin{minipage}[t]{.48\linewidth}\vspace{0pt}\centering "
                      + (label + r"\par " if label else "") + block + r"\end{minipage}")
    return start, r"\par\noindent " + r"\hfill".join(blocks) + r"\par"


def _layout_matrix_paragraphs(document, protected, matrices):
    """Promote standalone matrix tokens, never cell content, headings or prose."""
    for block in document["blocks"]:
        if block["t"] != "Para":
            continue
        items = block["c"]
        if not items or items[-1]["t"] != "Str":
            continue
        key = items[-1]["c"]
        if key not in matrices:
            continue
        label = items[:-1]
        if label:
            if (len(label) > 8 or label[-1]["t"] != "Space" or len(label) < 2
                    or not all(item["t"] in ("Str", "Space") for item in label)
                    or not label[-2].get("c", "").endswith(":")
                    or any(item.get("c") in protected for item in label)):
                continue
        display = r"\formula{" + matrices[key] + "}"
        if label and matrices[key].count(r"\\") <= 6 and len(matrices[key]) <= 600:
            # Keep short plain labels with their display. Escape label text as
            # data rather than inserting arbitrary Pandoc tokens into TeX.
            title = " ".join(item["c"] for item in label if item["t"] == "Str")
            if len(title) <= 48:
                display = (r"\par\noindent\begin{minipage}{\linewidth}" + escape_latex_text(title)
                           + display + r"\end{minipage}\par")
                block["c"] = [items[-1]]
        protected[key] = display


def _unbalanced_braces(value: str) -> bool:
    depth = 0
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return True
        i += 1
    return depth != 0


def _has_bare_script(value: str) -> bool:
    for m in re.finditer(r"[_^]\s*(?:$|[}_^]|\{\s*\})", value):
        bs = 0
        j = m.start() - 1
        while j >= 0 and value[j] == "\\":
            bs += 1
            j -= 1
        if bs % 2 == 0:
            return True
    return False


def convert(markdown, warnings, *, figure_markers=None, resolved_figures=None, figure_widths=None, layout=False, source_displays=None):
    """Let Pandoc handle prose and tables. Only insert TeX built by the local math guard."""
    protected = {}
    prefix = "LVNotebookFragment"
    while prefix in markdown:
        prefix += "Z"

    def protect(tex):
        token = f"{prefix}{len(protected)}X"
        protected[token] = tex
        return token

    text = markdown
    if figure_markers and resolved_figures and len(figure_markers) == len(resolved_figures):
        parts = []
        cursor = 0
        i = 0
        while i < len(figure_markers):
            marker, fig = figure_markers[i], resolved_figures[i]
            start, end = marker.source_span
            pair = None
            if figure_widths and i + 1 < len(figure_markers):
                pair = _figure_pair(text, figure_markers[i:i+2], resolved_figures[i:i+2], figure_widths, cursor)
            if pair:
                start, block = pair
                i += 1
                end = figure_markers[i].source_span[1]
            else:
                block = _figure_tex_block(marker, fig, (figure_widths or {}).get(fig.figure_id))
            parts.append(text[cursor:start])
            # Keep a short numbered source caption with the image. The caption
            # still passes through normal Markdown and math escaping.
            if not pair and fig.caption_label and not fig.link_only and not marker.is_mermaid:
                tail = text[end:]
                line = re.match(r"\s*([^\r\n]{1,420})(?:\r?\n[ \t]*\r?\n|\s*\Z)", tail)
                if (line and fig.caption_label in line[1] and "![" not in line[1]
                        and not re.search(r"<table\b|\$\$|^#", line[1], re.I)):
                    parts.extend(["\n\n", protect(r"\par\noindent\begin{minipage}{\linewidth}"+block),
                                  "\n\n", line[1], "\n\n", protect(r"\end{minipage}\par"), "\n\n"])
                    end += line.end()
                else:
                    parts.append("\n\n" + protect(block) + "\n\n")
            else:
                parts.append("\n\n" + protect(block) + "\n\n")
            cursor = end
            i += 1
        parts.append(text[cursor:])
        text = "".join(parts)

    text = _preprocess_line_breaks(text)

    matrices = {}

    def math_span(match):
        display = backend.display_math(match)
        value = backend.math_value(match).strip()
        if display and source_displays and value in source_displays:
            asset = source_displays[value]
            return "\n\n"+protect(r"\lvnativeband{1}{"+asset+"}")+"\n\n"
        # Repair only a complete, redundant display wrapper. Keep its inner
        # expression subject to exactly the same allowlist as direct input.
        if display and value.startswith(r"\[") and value.endswith(r"\]") and not re.search(
                r"\\[\[\]]", value[2:-2]):
            value = value[2:-2].strip()
        safe = latex("math", value)
        if not safe:
            # Do not silently regroup unbalanced braces/scripts (e.g. \frac{1}{a+b+c
            # -> \frac{1}{a+b+c}}). Fall back to escaped source with an explicit warning.
            has_structural_ambiguity = _has_bare_script(value) or _unbalanced_braces(value)
            if has_structural_ambiguity:
                warning = f"Unsupported or ambiguous math (check original grouping/scripts): {value[:100]}"
                if warning not in warnings:
                    warnings.append(warning)
                return protect(r"\checkline{" + escape_latex_text(" ".join(value.split())) + "}")
            repaired = _sanitize_math_block(value, display=False)
            safe = latex("math", repaired[1:-1])
            if safe:
                warning = f"Repaired malformed math (check original grouping/scripts): {value[:100]}"
                if warning not in warnings:
                    warnings.append(warning)
        if not safe:
            warning = f"Unsupported math: {value[:100]}"
            if warning not in warnings:
                warnings.append(warning)
            return protect(r"\checkline{" + escape_latex_text(" ".join(value.split())) + "}")
        body = safe[len(r"\(\displaystyle "):-2]
        if display:
            return "\n\n" + protect(r"\formula{" + body + "}") + "\n\n"
        key = protect(r"\(" + body + r"\)")
        if layout and re.search(r"\\begin\{(?:[bpv]?matrix|cases|aligned)\}", body):
            matrices[key] = body
        return key

    def code(match):
        # Preserve Mermaid/code source as inert, escaped code, never executable markup.
        content = "\n".join(r"\noindent\texttt{" + escape_latex_text(line) + r"}\par"
                            for line in match[2].splitlines())
        return "\n\n" + protect(r"{\small " + content + "}") + "\n\n"

    text = re.sub(r"^" + FENCE + r"([^\n]*)\n(.*?)^" + FENCE + r"[ \t]*$", code, text, flags=re.M | re.S)
    text = _LV_FIGURE_RE.sub("", text)
    text = DRAWING.sub(lambda m: protect(r"\emph{" + escape_latex_text(m[1]) + "}"), text)
    text = backend.MATH.sub(math_span, text)
    for tag, macro in [("u", "uline"), ("sup", "textsuperscript"), ("sub", "textsubscript"), ("mark", "colorbox{yellow!35}")]:
        text = re.sub(fr"<{tag}\b[^>]*>(.*?)</{tag}>",
                      lambda m: protect("\\" + macro + "{") + m[1] + protect("}"), text, flags=re.I | re.S)

    def table(m):
        source = re.sub(r"<img\b[^>]*>", "", m[0], flags=re.I)
        return "\n\n" + protect(clamp_latex_tables(_run_pandoc(source, reader="html"))) + "\n\n"

    text = TABLE.sub(table, text)
    reader = "markdown-raw_tex-raw_attribute-auto_identifiers-latex_macros-tex_math_dollars-yaml_metadata_block"
    if matrices:
        document = json.loads(_run_pandoc(text, reader=reader, writer="json"))
        _layout_matrix_paragraphs(document, protected, matrices)
        tex = _run_pandoc(json.dumps(document), reader="json")
    else:
        tex = _run_pandoc(text, reader=reader)
    tex = clamp_latex_tables(tex)
    tex = _guard_headings_and_annotations(tex)
    for token, value in reversed(protected.items()):
        if token not in tex:
            raise ValueError("Pandoc lost a protected fragment")
        tex = tex.replace(token, value)
    tex = "\n".join(_bookmark_safe_heading_math(line) for line in tex.split("\n"))
    if r"\includegraphics" in tex or r"\end{document}" in tex:
        raise ValueError("Unexpected external resource or document command")
    return tex


def render_page(raw, titles, warnings, *, base_level=1, figure_markers=None, resolved_figures=None, figure_widths=None,
                layout=False, source_displays=None):
    cleaned_md = clean(raw, titles, base_level=base_level)
    page_md = render_page_markdown(
        cleaned_md,
        figure_markers=figure_markers,
        resolved_figures=resolved_figures,
    )
    try:
        result = convert(
            cleaned_md,
            warnings,
            figure_markers=figure_markers,
            resolved_figures=resolved_figures,
            figure_widths=figure_widths,
            layout=layout,
            source_displays=source_displays,
        )
        if not result.strip() and cleaned_md.strip():
            raise ValueError("Empty Pandoc output")
    except (ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        warnings.append(f"Using escaped transcription: {exc}")
        result = literal(cleaned_md)
    if source_displays:
        def source_link(m):
            path = source_displays.get(backend.math_value(m).strip())
            if not path or not backend.display_math(m):
                return m[0]
            return f"![Original equation. Verify notation.]({path})"
        page_md = backend.MATH.sub(source_link, page_md)
    return page_md, result


def literal(md):
    return "\n".join(escape_latex_text(line) + r"\par" for line in md.splitlines() if line.strip())


def load_trial(folder, digest, numbers):
    """Import only the requested cached OCRia pages, with no server or model calls."""
    report = json.loads((folder / "review.json").read_text(encoding="utf-8"))
    if report.get("arm") != "ocria" or report.get("sha256") != digest:
        raise ValueError("Cached trial and source PDF do not match")
    spec = backend.ocria_spec()
    if any(report.get(k) != v for k, v in spec.items()):
        raise ValueError("Cached trial used different OCRia settings")
    pages = {}
    for n in numbers:
        if str(n) not in report["pages"]:
            raise ValueError(f"Trial does not contain requested page {n}. Select the cached range with --pages.")
        entry = report["pages"][str(n)]
        raw = (folder / f"source-{n}.md").read_bytes().decode("utf-8")
        if backend.rows_from_markdown(raw) != entry["rows"]:
            raise ValueError(f"Cached transcription mismatch on page {n}")
        pages[n] = dict(entry, raw_markdown=raw, warnings=[])
    return pages
