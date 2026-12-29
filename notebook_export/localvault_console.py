"""
localvault_console.py

Small, dependency-free console UX helpers shared by every script in the
pipeline: color-safe status symbols and a boxed run-summary printer.

Design constraints, since this runs unattended for hours in a Windows
PowerShell window as often as an interactive POSIX terminal (see
AGENTS.md -- Windows/PowerShell is the primary environment):

  - Color is opt-out, not opt-in, but degrades to plain ASCII automatically
    when it would do more harm than good: not a TTY (piped to a file/log
    viewer), NO_COLOR is set (https://no-color.org), or -- on Windows --
    virtual terminal processing can't be enabled (older cmd.exe/PowerShell
    hosts, some CI runners). FORCE_COLOR overrides all of the above for
    cases where isatty() lies (some Windows terminal emulators).
  - Every symbol has a plain-ASCII fallback (some Windows code pages don't
    render the unicode check/cross/warning glyphs cleanly) -- controlled
    by LOCALVAULT_PLAIN_SYMBOLS=true.
  - Nothing here is required for correctness. Every script must still
    print fully informative plain text even if color/symbols are stripped
    -- this module only ever adds decoration around existing text, never
    replaces the information content of a line.
"""

import os
import sys


def _supports_color() -> bool:
    if os.getenv("NO_COLOR") is not None:
        return False
    if os.getenv("FORCE_COLOR") is not None:
        return True
    if not hasattr(sys.stdout, "isatty") or not sys.stdout.isatty():
        return False
    if os.name == "nt":
        # Windows 10+ consoles support ANSI escapes once virtual terminal
        # processing is enabled; older cmd.exe hosts don't. Enable it
        # best-effort and fall back to no color if the call fails (older
        # Windows, or a non-console stdout handle).
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_uint32()
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                return False
            ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
            if not (mode.value & ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                if not kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                    return False
        except Exception:
            return False
    return True


_COLOR = _supports_color()
_PLAIN_SYMBOLS = os.getenv("LOCALVAULT_PLAIN_SYMBOLS", "").strip().lower() in ("1", "true", "yes")

try:
    "╭─✓⚠".encode(getattr(sys.stdout, "encoding", None) or "utf-8")
except UnicodeEncodeError:
    _PLAIN_SYMBOLS = True

_CODES = {
    "reset": "\033[0m", "bold": "\033[1m", "dim": "\033[2m",
    "red": "\033[31m", "green": "\033[32m", "yellow": "\033[33m",
    "blue": "\033[34m", "magenta": "\033[35m", "cyan": "\033[36m", "gray": "\033[90m",
}


def color(text: str, *styles: str) -> str:
    """Wraps `text` in the given ANSI style codes (e.g. color('x', 'red',
    'bold')), or returns it unchanged if color is disabled."""
    if not _COLOR or not styles:
        return text
    prefix = "".join(_CODES.get(s, "") for s in styles)
    return f"{prefix}{text}{_CODES['reset']}" if prefix else text


# Status symbols used consistently across localvault_converter.py, localvault_llm.py,
# localvault_analysis.py, localvault_linker.py, and repair_vault.py so a scrolling log
# is scannable at a glance regardless of which script produced it.
if _PLAIN_SYMBOLS:
    _SYM = {"ok": "[OK]", "warn": "[!]", "fail": "[X]", "info": "[i]", "skip": "[-]", "cache": "[C]"}
else:
    _SYM = {"ok": "\u2713", "warn": "\u26a0", "fail": "\u2717", "info": "\u2139", "skip": "\u2013", "cache": "\u25cb"}


def sym_ok() -> str:
    return color(_SYM["ok"], "green", "bold")


def sym_warn() -> str:
    return color(_SYM["warn"], "yellow", "bold")


def sym_fail() -> str:
    return color(_SYM["fail"], "red", "bold")


def sym_info() -> str:
    return color(_SYM["info"], "cyan")


def sym_skip() -> str:
    return color(_SYM["skip"], "gray")


def sym_cache() -> str:
    return color(_SYM["cache"], "blue")


def ok(text: str) -> str:
    return f"{sym_ok()} {text}"


def warn(text: str) -> str:
    return f"{sym_warn()} {text}"


def fail(text: str) -> str:
    return f"{sym_fail()} {text}"


def info(text: str) -> str:
    return f"{sym_info()} {text}"


def dim(text: str) -> str:
    return color(text, "dim")


# ==========================================
# BOXED RUN-SUMMARY PRINTER
# ==========================================

def print_summary_box(title: str, rows: list, width: int = 66, max_width: int = 110) -> None:
    """
    Prints a bordered box summarizing a run:

        +- localvault_converter.py -- Run Summary ------------------------+
        | Processed        42                                            |
        | Mangled           3   (!)                                      |
        | Failed            1   (X)                                      |
        | Skipped         120                                            |
        | Chunks          512 total, 8 mangled                           |
        | Duration        12m 34s                                        |
        | Log             .localvault_cache/logs/run_20260811T112500.jsonl     |
        +-----------------------------------------------------------------+

    `rows` is a list of (label, value) tuples, or (label, value, flag)
    triples where flag is one of "ok"/"warn"/"fail"/None to color-code the
    value. The box auto-sizes to fit its widest row (up to `max_width`,
    beyond which a value is truncated with an ellipsis) -- a fixed width
    would either clip a long file path or look absurdly wide for a
    two-column stats table, so `width` is only a floor, not a target.

    Falls back to a plain '+'/'-'/'|' box (no unicode box-drawing
    characters) when LOCALVAULT_PLAIN_SYMBOLS is set, for the same reason the
    status symbols do.
    """
    if _PLAIN_SYMBOLS:
        h, v, tl, tr, bl, br = "-", "|", "+", "+", "+", "+"
    else:
        h, v, tl, tr, bl, br = "\u2500", "\u2502", "\u256d", "\u256e", "\u2570", "\u256f"

    label_width = (max((len(str(r[0])) for r in rows), default=8) + 2) if rows else 10

    # INNER is the exact character count between the two vertical border
    # characters on every line (header, content, and footer) -- computing
    # every line to fit this SAME target, rather than each line computing
    # its own padding independently, is what keeps the right border
    # perfectly aligned regardless of row content length.
    row_widths = [1 + label_width + len(str(r[1])) for r in rows]
    INNER = min(max(width - 2, max(row_widths + [len(title) + 2], default=width - 2)), max_width - 2)
    value_budget = max(INNER - 1 - label_width, 8)

    header_text = f" {title} "
    right_len = max(INNER - 2 - len(header_text), 0)
    print(color(f"{tl}{h * 2}{header_text}{h * right_len}{tr}", "cyan"))

    for row in rows:
        label, value = row[0], row[1]
        flag = row[2] if len(row) > 2 else None
        value_str = str(value)
        if len(value_str) > value_budget:
            value_str = value_str[: max(value_budget - 1, 1)] + "\u2026"
        display_str = value_str
        if flag == "ok":
            display_str = color(value_str, "green")
        elif flag == "warn":
            display_str = color(value_str, "yellow")
        elif flag == "fail":
            display_str = color(value_str, "red")

        plain_line = f" {str(label):<{label_width}}{value_str}"
        pad = max(INNER - len(plain_line), 0)
        content = f" {str(label):<{label_width}}{display_str}" + " " * pad
        print(color(v, "cyan") + content + color(v, "cyan"))

    print(color(f"{bl}{h * INNER}{br}", "cyan"))


def print_rule(label: str = "", width: int = 66) -> None:
    """A plain horizontal rule, optionally labeled -- used to visually
    separate pipeline steps (Step 1/4, Step 2/4, ...) in a long-running
    console log."""
    ch = "-" if _PLAIN_SYMBOLS else "\u2500"
    if not label:
        print(color(ch * width, "gray"))
        return
    labeled = f" {label} "
    side = max((width - len(labeled)) // 2, 2)
    print(color(ch * side + labeled + ch * (width - side - len(labeled)), "gray"))
