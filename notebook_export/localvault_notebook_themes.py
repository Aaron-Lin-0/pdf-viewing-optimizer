"""Theme configuration, built-in presets, and TeX-safe Jinja2 document rendering."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
import re
from typing import Any, Mapping, Optional, Union

import jinja2
import yaml

from .localvault_latex import escape_latex_text, notebook_visible_symbols
from .localvault_utils import atomic_write_text

BUILTIN_THEMES = ("textbook", "compact", "modern-engineering", "compact-reference", "classic-monograph", "latex-default", "times-academic", "none")

PACKAGE_ROOT = Path(__file__).resolve().parent
DEFAULT_TEMPLATES_DIR = PACKAGE_ROOT / "templates" / "notebook"
DEFAULT_TEMPLATE_PATH = DEFAULT_TEMPLATES_DIR / "book.tex.j2"
NATIVE_TEMPLATE_PATH = DEFAULT_TEMPLATES_DIR / "native.tex.j2"
BUILTIN_THEMES_DIR = DEFAULT_TEMPLATES_DIR / "themes"

_HEX_COLOR_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")
_UNSAFE_TEX_VALUE_RE = re.compile(r"[\r\n%$#]")
_ALLOWED_PAPERS = {
    "letter": "letterpaper",
    "letterpaper": "letterpaper",
    "a4": "a4paper",
    "a4paper": "a4paper",
    "legal": "legalpaper",
    "legalpaper": "legalpaper",
    "executive": "executivepaper",
    "executivepaper": "executivepaper",
    "b5": "b5paper",
    "b5paper": "b5paper",
}


# TeX Live filenames need explicit style companions for reliable fontspec selection.
_FONT_VARIANTS = {
    'lmroman10-regular.otf': ('lmroman10-bold.otf', 'lmroman10-italic.otf', 'lmroman10-bolditalic.otf'),
    'lmsans10-regular.otf': ('lmsans10-bold.otf', 'lmsans10-oblique.otf', 'lmsans10-boldoblique.otf'),
    'STIXTwoText-Regular.otf': ('STIXTwoText-Bold.otf', 'STIXTwoText-Italic.otf', 'STIXTwoText-BoldItalic.otf'),
    'IBMPlexSans-Regular.otf': ('IBMPlexSans-Bold.otf', 'IBMPlexSans-Italic.otf', 'IBMPlexSans-BoldItalic.otf'),
    'IBMPlexMono-Regular.otf': ('IBMPlexMono-Bold.otf', 'IBMPlexMono-Italic.otf', 'IBMPlexMono-BoldItalic.otf'),
    'texgyretermes-regular.otf': ('texgyretermes-bold.otf', 'texgyretermes-italic.otf', 'texgyretermes-bolditalic.otf'),
    'SourceSans3-Regular.otf': ('SourceSans3-Bold.otf', 'SourceSans3-RegularIt.otf', 'SourceSans3-BoldIt.otf'),
    'JetBrainsMono-Regular.otf': ('JetBrainsMono-Bold.otf', 'JetBrainsMono-Italic.otf', 'JetBrainsMono-BoldItalic.otf'),
    'NewCM10-Book.otf': ('NewCM10-Bold.otf', 'NewCM10-BookItalic.otf', 'NewCM10-BoldItalic.otf'),
    'NewCMSans10-Book.otf': ('NewCMSans10-Bold.otf', 'NewCMSans10-BookOblique.otf', 'NewCMSans10-BoldOblique.otf'),
    'NewCMMono10-Book.otf': ('NewCMMono10-Bold.otf', 'NewCMMono10-BookItalic.otf', 'NewCMMono10-BoldOblique.otf'),
}

def _font_options(font: str) -> str:
    variants = _FONT_VARIANTS.get(font)
    if variants is None:
        return ""
    return "[" + ",".join(f"{key}={value}" for key, value in zip(
        ("BoldFont", "ItalicFont", "BoldItalicFont"), variants)) + "]"

def _clean_hex_color(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a 6-digit hex color string, got {value!r}")
    match = _HEX_COLOR_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"{field_name} must be a 6-digit hex color (e.g. 006D71), got {value!r}")
    return match.group(1).upper()


def _clean_tex_expr(value: Any, field_name: str) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raise ValueError(f"{field_name} requires a TeX unit (e.g. '0.8in' or '10pt'), got {value!r}")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty TeX length/expression, got {value!r}")
    cleaned = value.strip()
    if _UNSAFE_TEX_VALUE_RE.search(cleaned) or cleaned.count("{") != cleaned.count("}"):
        raise ValueError(f"Unsafe TeX characters in {field_name}: {value!r}")
    return cleaned


def _clean_font_name(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty font name, got {value!r}")
    cleaned = value.strip()
    if any(ch in cleaned for ch in "\r\n%$#{}"):
        raise ValueError(f"Invalid font name for {field_name}: {value!r}")
    return cleaned


def _parse_font_size(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError(f"Invalid font_size: {value!r}")
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw.endswith("pt"):
            raw = raw[:-2].strip()
        try:
            num = float(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid font_size: {value!r}") from exc
    elif isinstance(value, (int, float)):
        num = float(value)
    else:
        raise ValueError(f"Invalid font_size: {value!r}")
    if not (8.5 <= num <= 16.0):
        raise ValueError(f"font_size must be between 8.5pt and 16.0pt for legibility, got {num}")
    return round(num, 2)


def _parse_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("true", "1", "yes", "on"):
            return True
        if norm in ("false", "0", "no", "off"):
            return False
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError(f"{field_name} must be a boolean, got {value!r}")


@dataclass(frozen=True)
class ThemeConfig:
    """Validated typography, layout, and styling configuration for notebook PDFs."""

    name: str = "textbook"
    description: str = "Balanced academic textbook layout with clean spacing and readable figures."
    native_defaults: bool = False
    native_options: tuple[str, ...] = ()
    paper: str = "letterpaper"
    margin: str = "0.8in"
    margin_top: Optional[str] = None
    margin_bottom: Optional[str] = None
    margin_left: Optional[str] = None
    margin_right: Optional[str] = None
    headheight: str = "22pt"
    headsep: str = "14pt"
    footskip: str = "26pt"
    font_size: float = 10.5
    line_spread: float = 1.12
    main_font: str = "Cambria"
    sans_font: str = "Calibri"
    mono_font: str = "Consolas"
    math_font: Optional[str] = None
    math_style: str = "TeX"
    heading_family: str = "sans"
    ragged_right: bool = False
    parindent: str = "0pt"
    parskip: str = "4.5pt"
    abovedisplayskip: str = "7pt"
    belowdisplayskip: str = "7pt"
    formula_vspace: str = "5pt"
    list_tight: bool = False
    list_itemsep: str = "2.5pt"
    list_topsep: str = "4pt"
    columns: int = 1
    column_sep: str = "18pt"
    chapter_clearpage: bool = True
    chapter_style: str = "display"
    section_needspace: str = r"7\baselineskip"
    subsection_needspace: str = r"5\baselineskip"
    subsubsection_needspace: str = r"4\baselineskip"
    section_before_skip: str = "14pt plus 4pt minus 2pt"
    section_after_skip: str = "5pt plus 2pt"
    subsection_before_skip: str = "10pt plus 3pt minus 1pt"
    subsection_after_skip: str = "3.5pt plus 1pt"
    toc: bool = True
    toc_clearpage: bool = True
    toc_depth: int = 2
    secnum_depth: int = 2
    running_headers: bool = True
    header_rule_width: str = "0.4pt"
    figure_max_width: str = r"0.82\linewidth"
    figure_max_height: str = r"0.42\textheight"
    figure_vspace: str = "6pt"
    figure_frame: bool = True
    figure_sizing: str = "bounded"
    figure_min_fraction: float = 0.28
    figure_source_content_fraction: float = 0.90
    figure_width_overrides: dict[str, float] = field(default_factory=dict)
    table_vspace: str = "6pt"
    table_array_stretch: float = 1.15
    source_marker_style: str = "pill"
    accent_color: str = "006D71"
    ink_color: str = "1A242F"
    muted_color: str = "5A6B7C"
    rule_color: str = "D0DCE3"
    badge_bg_color: str = "F1F6F8"
    warn_bg_color: str = "FFF8E7"
    warn_border_color: str = "C27803"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"Theme name must be non-empty, got {self.name!r}")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "description", str(self.description or "").strip())

        object.__setattr__(self, "native_defaults", _parse_bool(self.native_defaults, "native_defaults"))
        if not isinstance(self.native_options, (tuple, list)):
            raise ValueError("native_options must be a sequence of explicitly overridden fields")
        opts = tuple(sorted(set(self.native_options)))
        unsupported = set(opts) - _NATIVE_OPTIONS
        if unsupported:
            raise ValueError("Unsupported native theme option(s): " + ", ".join(sorted(unsupported)))
        object.__setattr__(self, "native_options", opts)

        paper_key = str(self.paper or "").strip().lower()
        if paper_key not in _ALLOWED_PAPERS:
            raise ValueError(f"Unsupported paper size {self.paper!r}; choose from {sorted(set(_ALLOWED_PAPERS.values()))}")
        object.__setattr__(self, "paper", _ALLOWED_PAPERS[paper_key])

        object.__setattr__(self, "margin", _clean_tex_expr(self.margin, "margin"))
        for side in ("margin_top", "margin_bottom", "margin_left", "margin_right"):
            val = getattr(self, side)
            if val is not None:
                val_str = str(val).strip()
                object.__setattr__(self, side, _clean_tex_expr(val_str, side) if val_str else None)

        for dim_field in (
            "headheight", "headsep", "footskip", "parindent", "parskip",
            "abovedisplayskip", "belowdisplayskip", "formula_vspace",
            "list_itemsep", "list_topsep", "column_sep",
            "section_needspace", "subsection_needspace", "subsubsection_needspace",
            "section_before_skip", "section_after_skip",
            "subsection_before_skip", "subsection_after_skip",
            "header_rule_width", "figure_max_width", "figure_max_height",
            "figure_vspace", "table_vspace",
        ):
            object.__setattr__(self, dim_field, _clean_tex_expr(getattr(self, dim_field), dim_field))

        object.__setattr__(self, "font_size", _parse_font_size(self.font_size))

        if isinstance(self.line_spread, bool) or not isinstance(self.line_spread, (int, float)):
            try:
                ls = float(self.line_spread)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid line_spread: {self.line_spread!r}") from exc
        else:
            ls = float(self.line_spread)
        if not (0.95 <= ls <= 2.0):
            raise ValueError(f"line_spread must be between 0.95 and 2.0, got {ls}")
        object.__setattr__(self, "line_spread", round(ls, 3))

        for font_field in ("main_font", "sans_font", "mono_font"):
            object.__setattr__(self, font_field, _clean_font_name(getattr(self, font_field), font_field))

        if self.math_font is not None:
            object.__setattr__(self, "math_font", _clean_font_name(self.math_font, "math_font"))
        style = str(self.math_style).strip().lower()
        if style not in ("tex", "iso"):
            raise ValueError("math_style must be TeX or ISO")
        object.__setattr__(self, "math_style", "TeX" if style == "tex" else "ISO")

        heading_family = str(self.heading_family).strip().lower()
        if heading_family not in ("serif", "sans"):
            raise ValueError("heading_family must be serif or sans")
        object.__setattr__(self, "heading_family", heading_family)

        figure_sizing = str(self.figure_sizing).strip().lower()
        if figure_sizing not in ("bounded", "proportional"):
            raise ValueError("figure_sizing must be bounded or proportional")
        object.__setattr__(self, "figure_sizing", figure_sizing)
        for name in ("figure_min_fraction", "figure_source_content_fraction"):
            value = getattr(self, name)
            if isinstance(value, bool) or not 0.05 <= float(value) <= 1.0:
                raise ValueError(f"{name} must be in [0.05, 1]")
            object.__setattr__(self, name, float(value))
        if not isinstance(self.figure_width_overrides, Mapping):
            raise ValueError("figure_width_overrides must be a mapping of figure IDs to width fractions")
        widths = {}
        for key, value in self.figure_width_overrides.items():
            if not isinstance(key, str) or not key or isinstance(value, bool) or not 0.05 <= float(value) <= 1.0:
                raise ValueError(f"Invalid figure width override: {key!r}: {value!r}")
            widths[key] = float(value)
        object.__setattr__(self, "figure_width_overrides", widths)

        for bool_field in (
            "ragged_right", "list_tight", "chapter_clearpage",
            "toc", "toc_clearpage", "running_headers", "figure_frame",
        ):
            object.__setattr__(self, bool_field, _parse_bool(getattr(self, bool_field), bool_field))

        if isinstance(self.columns, bool):
            raise ValueError(f"columns must be 1 or 2, got {self.columns!r}")
        cols = int(self.columns)
        if cols not in (1, 2):
            raise ValueError(f"columns must be 1 or 2, got {cols}")
        object.__setattr__(self, "columns", cols)

        ch_style = str(self.chapter_style).strip().lower()
        if ch_style not in ("display", "banner"):
            raise ValueError(f"chapter_style must be 'display' or 'banner', got {self.chapter_style!r}")
        object.__setattr__(self, "chapter_style", ch_style)

        marker_style = str(self.source_marker_style).strip().lower()
        if marker_style not in ("pill", "inline"):
            raise ValueError(f"source_marker_style must be 'pill' or 'inline', got {self.source_marker_style!r}")
        object.__setattr__(self, "source_marker_style", marker_style)

        for depth_field in ("toc_depth", "secnum_depth"):
            raw_depth = getattr(self, depth_field)
            if isinstance(raw_depth, bool):
                raise ValueError(f"{depth_field} must be an integer 0..4, got {raw_depth!r}")
            depth = int(raw_depth)
            if not (0 <= depth <= 4):
                raise ValueError(f"{depth_field} must be between 0 and 4, got {depth}")
            object.__setattr__(self, depth_field, depth)

        if isinstance(self.table_array_stretch, bool):
            raise ValueError(f"Invalid table_array_stretch: {self.table_array_stretch!r}")
        stretch = float(self.table_array_stretch)
        if not (0.8 <= stretch <= 2.5):
            raise ValueError(f"table_array_stretch must be between 0.8 and 2.5, got {stretch}")
        object.__setattr__(self, "table_array_stretch", round(stretch, 3))

        for color_field in (
            "accent_color", "ink_color", "muted_color", "rule_color",
            "badge_bg_color", "warn_bg_color", "warn_border_color",
        ):
            object.__setattr__(self, color_field, _clean_hex_color(getattr(self, color_field), color_field))

    def figure_width_fraction(self, figure_id, bbox, *, uncertain=False):
        """Return an optional width cap relative to the output line.

        The source content width is a configurable estimate as a fraction of
        the displayed source page; original box coordinates are normalized.
        Uncertain/full-page fallbacks retain their normal global size cap.
        """
        if uncertain or bbox is None:
            return None
        if figure_id in self.figure_width_overrides:
            return self.figure_width_overrides[figure_id]
        if self.figure_sizing != "proportional":
            return None
        fraction = (float(bbox[2])-float(bbox[0])) / (1000*self.figure_source_content_fraction)
        return min(1.0, max(self.figure_min_fraction, fraction))

    @property
    def base_doc_pt(self) -> str:
        return "11pt" if self.font_size >= 10.75 else "10pt"

    @property
    def font_size_str(self) -> str:
        return f"{self.font_size:g}"

    @property
    def margin_top_eff(self) -> str:
        return self.margin_top or self.margin

    @property
    def margin_bottom_eff(self) -> str:
        return self.margin_bottom or self.margin

    @property
    def margin_left_eff(self) -> str:
        return self.margin_left or self.margin

    @property
    def margin_right_eff(self) -> str:
        return self.margin_right or self.margin

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Only explicit overrides affect native rendering.
_NATIVE_OPTIONS = frozenset("""
paper font_size margin margin_top margin_bottom margin_left margin_right
columns main_font sans_font mono_font math_font math_style heading_family
figure_sizing figure_max_width figure_max_height figure_width_overrides
figure_min_fraction figure_source_content_fraction toc toc_depth secnum_depth
""".split())

_THEME_FIELD_NAMES = frozenset(f.name for f in fields(ThemeConfig))


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"Theme file {path} must define a YAML mapping, got {type(raw).__name__}")
    return dict(raw)


def load_theme(
    name_or_path: Union[str, Path] = "textbook",
    *,
    overrides: Optional[Mapping[str, Any]] = None,
) -> ThemeConfig:
    """Load a built-in preset or custom YAML/JSON file with optional overrides."""
    target = "textbook" if name_or_path is None else name_or_path
    merged: dict[str, Any] = {}

    if isinstance(target, str) and target.strip().lower() in BUILTIN_THEMES:
        preset_name = target.strip().lower()
        preset_path = BUILTIN_THEMES_DIR / f"{preset_name}.yaml"
        if not preset_path.is_file():
            raise FileNotFoundError(f"Built-in theme preset not found: {preset_path}")
        merged = _load_yaml_mapping(preset_path)
    else:
        custom_path = Path(target)
        if not custom_path.is_file():
            raise FileNotFoundError(
                f"Theme {target!r} is not a built-in theme ({', '.join(BUILTIN_THEMES)}) "
                f"and file does not exist: {custom_path}"
            )
        custom_data = _load_yaml_mapping(custom_path)
        base_name = custom_data.pop("base", custom_data.pop("extends", None))
        if base_name is None:
            candidate = str(custom_data.get("name", "")).strip().lower()
            base_name = candidate if candidate in BUILTIN_THEMES else "textbook"
        base_theme = load_theme(base_name)
        merged = base_theme.to_dict()

        unknown_file_keys = sorted(set(custom_data) - _THEME_FIELD_NAMES)
        if unknown_file_keys:
            raise ValueError(f"Unknown theme option(s) in {custom_path}: {', '.join(unknown_file_keys)}")
        merged.update(custom_data)
        if merged.get("native_defaults") and "native_options" not in custom_data:
            requested = set(custom_data) - {"name", "description", "native_defaults"}
            merged["native_options"] = sorted(set(base_theme.native_options) | requested)
        if "name" not in custom_data:
            merged["name"] = custom_path.stem

    unknown_merged = sorted(set(merged) - _THEME_FIELD_NAMES)
    if unknown_merged:
        raise ValueError(f"Unknown theme option(s): {', '.join(unknown_merged)}")

    if overrides is not None:
        if not isinstance(overrides, Mapping):
            raise ValueError(f"overrides must be a mapping, got {type(overrides).__name__}")
        unknown_overrides = sorted(set(overrides) - _THEME_FIELD_NAMES)
        if unknown_overrides:
            raise ValueError(f"Unknown theme override(s): {', '.join(unknown_overrides)}")
        for key, value in overrides.items():
            # Skipping None makes CLI passthrough ergonomic without clobbering preset defaults.
            if value is not None:
                merged[key] = value
        if merged.get("native_defaults"):
            merged["native_options"] = sorted(set(merged.get("native_options", ())) |
                                               {key for key, value in overrides.items() if value is not None})

    return ThemeConfig(**merged)


def save_theme(theme: ThemeConfig, dest_path: Union[str, Path]) -> Path:
    """Atomically write a ThemeConfig to YAML for inspection or editing."""
    if not isinstance(theme, ThemeConfig):
        raise TypeError(f"Expected ThemeConfig, got {type(theme).__name__}")
    dest = Path(dest_path)
    data = theme.to_dict()
    if theme.native_defaults:
        data = {"base": "none", "name": theme.name, "description": theme.description,
                **{key: data[key] for key in theme.native_options}}
    content = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    atomic_write_text(dest, content)
    return dest


def _build_jinja_env(template_dir: Path) -> jinja2.Environment:
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(template_dir), encoding="utf-8"),
        block_start_string="<%",
        block_end_string="%>",
        variable_start_string="<<",
        variable_end_string=">>",
        comment_start_string="<#",
        comment_end_string="#>",
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        undefined=jinja2.StrictUndefined,
    )


def render_document_tex(
    theme: Union[ThemeConfig, str, Path],
    *,
    title: str,
    body_tex: str,
    template_path: Optional[Union[str, Path]] = None,
    extra_preamble: str = "",
    layout_aware: bool = False,
) -> str:
    """Render a complete XeLaTeX document using the TeX-safe Jinja2 template and theme config."""
    resolved_theme = load_theme(theme) if isinstance(theme, (str, Path)) else theme
    if not isinstance(resolved_theme, ThemeConfig):
        raise TypeError(f"Expected ThemeConfig or theme name/path, got {type(theme).__name__}")

    tpl_path = Path(template_path) if template_path is not None else (NATIVE_TEMPLATE_PATH if resolved_theme.native_defaults else DEFAULT_TEMPLATE_PATH)
    if not tpl_path.is_file():
        raise FileNotFoundError(f"Notebook LaTeX template not found: {tpl_path}")

    raw_title = " ".join(str(title or "Lecture notes").split()) or "Lecture notes"
    escaped_title = notebook_visible_symbols(escape_latex_text(raw_title))
    short_raw = raw_title[:42].strip()
    if len(raw_title) > 42:
        short_raw = short_raw.rstrip() + "..."
    escaped_short_title = notebook_visible_symbols(escape_latex_text(short_raw))

    env = _build_jinja_env(tpl_path.parent)
    template = env.get_template(tpl_path.name)
    rendered = template.render(
        theme=resolved_theme,
        title=escaped_title,
        short_title=escaped_short_title,
        raw_title=raw_title,
        font_options=_font_options,
        body_tex=notebook_visible_symbols((body_tex or "").strip()),
        extra_preamble=(extra_preamble or "").strip(),
        layout_aware=bool(layout_aware),
        use_outer_multicol=bool(resolved_theme.columns > 1 and not layout_aware),
    )
    return rendered if rendered.endswith("\n") else rendered + "\n"


def export_editable_template(
    dest_dir: Union[str, Path],
    theme: Union[ThemeConfig, str, Path],
    *,
    template_path: Optional[Union[str, Path]] = None,
) -> tuple[Path, Path]:
    """Copy the editable book.tex.j2 template and resolved theme.yaml into dest_dir."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    resolved_theme = load_theme(theme) if isinstance(theme, (str, Path)) else theme
    if not isinstance(resolved_theme, ThemeConfig):
        raise TypeError(f"Expected ThemeConfig or theme name/path, got {type(theme).__name__}")

    src_tpl = Path(template_path) if template_path is not None else (NATIVE_TEMPLATE_PATH if resolved_theme.native_defaults else DEFAULT_TEMPLATE_PATH)
    if not src_tpl.is_file():
        raise FileNotFoundError(f"Notebook LaTeX template not found: {src_tpl}")

    dest_tpl = dest / "book.tex.j2"
    tpl_text = src_tpl.read_text(encoding="utf-8")
    atomic_write_text(dest_tpl, tpl_text, newline="")

    dest_theme = dest / "theme.yaml"
    save_theme(resolved_theme, dest_theme)
    return (dest_tpl, dest_theme)
