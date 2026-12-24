# PDF notebooks and LaTeX

This opt-in study derivative can omit, reorder or misread content and loses original geometry and interactive features. Keep the original. Review every page. No viewing-copy verification applies. Use trusted PDFs, caches and templates only. XeLaTeX runs with shell escape disabled, but TeX is not sandboxed.

In **Create Viewing Copies**, select **LaTeX notebook…**. Pick one PDF or choose **render-only** and browse to a completed bundle. Name a fresh folder. **Plan only** checks selection and required executables without inference. Use the console for progress. The controls and cache are independent of viewing-copy settings.

## Choose the exporter

| Desired output | CLI | Inference |
| --- | --- | --- |
| Reflow a born-digital PDF, preserving original charts | notebook_pdf.py --engine digital | None |
| Typeset scanned or handwritten notes | notebook_pdf.py --engine ocria | OCRia only |
| Complex equation/layout handling, optional model review | notebook_pdf.py --engine qwen | Qwen Vision |
| Change typography or fix figures in a completed notebook | notebook_pdf.py --from-cache DIR --render-only | None |

The default CLI engine auto selects digital if all selected pages pass the native-page heuristic. Otherwise Qwen-specific view, preset, layout or verification options (or an injected client) select Qwen; otherwise it selects OCRia. Explicit selection is preferable for comparisons. A digital PDF can still contain raster photos or scans, and its reading order may be incorrect.

## Prerequisites

After normal Python setup, run `.\.venv\Scripts\python.exe -m pip install -r requirements-notebook.txt`. Install Pandoc and XeLaTeX, with fontspec, unicode-math (if choosing a custom math font), geometry, amsmath/amssymb, adjustbox, titlesec, fancyhdr, hyperref, needspace, multicol, longtable, booktabs, ulem, multirow and related TeX packages. Install the selected theme fonts. Check pandoc --version and xelatex --version.

OCRia requires OCRia-1.Q6_K.gguf and OCRia-1.mmproj-bf16.gguf from the [GGUF conversion](https://huggingface.co/prithivMLmods/OCRia-1-GGUF), the exact [provider prompt](https://huggingface.co/llamaindex/OCRia-1/raw/main/prompt.txt), and a compatible llama.cpp build (b12969 CUDA 13.5 used in testing). The code verifies pinned hashes; plan first.

Set process environment variables before launching the app. The default output root is `~/Notebooks`. Checkpoints live in `NOTEBOOK_OUTPUT/.localvault_cache/<source SHA-256>`. Keep caches and reports private. The app does not load a vault or read its .env.

~~~powershell
$env:NOTEBOOK_OUTPUT = "$HOME/Notebooks"
$env:OCRIA_MODEL_DIR = "$HOME/models"
$env:OCRIA_SERVER = "$HOME/models/llama-server.exe"
$env:OCRIA_PROMPT = "$HOME/models/ocria-prompt.txt"
$env:POLYSTRATA_HOME = "$HOME/PolyStrata"
$env:NOTEBOOK_PORT = "18087"
~~~

Qwen requires a local PolyStrata Vision endpoint; managed startup is Windows-specific and expects configured local profiles. Existing endpoints must be vision-capable and use the correct image-token budget. Explicit digital mode doesn't need any model server. Do not overlap inference servers on an 8 GB GPU.

## Run examples

~~~powershell
& ".\Create LaTeX Notebook.cmd" "./slides.pdf" --engine digital --pages 1-3 --plan
& ".\Create LaTeX Notebook.cmd" "./slides.pdf" --engine digital --pages 1-3 --output "./exports/slides"
& ".\Create LaTeX Notebook.cmd" "./notes.pdf" --engine ocria --pages 22-26 --plan
& ".\Create LaTeX Notebook.cmd" "./notes.pdf" --engine ocria --pages 22-26 --theme times-academic --output "./exports/notes"
& ".\Create LaTeX Notebook.cmd" "./equations.pdf" --engine qwen --layout-aware --verify-fast --start-server --pages 1-2 --output "./exports/equations"
~~~

Page numbers are one-based PDF positions; 5- means page 5 onward. Plan mode does not start inference. Use a fresh destination. Interrupted runs can reuse valid page checkpoints.

OCRia uses a single page rendered at 300 DPI initially and downsampled to the provider pixel budget; with provider prompt, greedy first pass and thinking off. It guards against loops/truncation, retains raw Markdown, and uses Pandoc/XeLaTeX with source outline/bookmarks. No second model reviews the transcription. The notebook defaults to native MTP4, automatically two slots when multiple source pages are selected and one slot for one page. Each page is still a separate image/prompt. Use --ocria-slots auto/1/2 and --ocria-mtp 0–8 (0 disables MTP). The two-slot server allocates 49,152 total context and caps each first attempt at 16,384 output tokens; single-slot uses 32,768 context and 24,576 output tokens. Truncated, incomplete or transport-failed parallel pages retry with a single slot and full first-attempt budget; successful pages are kept. Per-page review records actual slot count and MTP. Different inference profiles get separate checkpoint directories. For offline retypesetting choose the completed notebook bundle, particularly when multiple cached profiles exist. Qwen uses structured rows, target overview/detail or whole-page view, neighboring selected pages and an outline stage. Its verification flags are optional and incompatible with explicit OCRia. Digital uses text/geometry without inference; native math/read order still needs review.

## Long-run progress, failures and recovery

The console prints model-file validation, cached versus pending page counts, the active slot/MTP profile, server log location, GPU readiness and each successful checkpoint. While a request is still running it prints a heartbeat roughly every 20 seconds. A dense page may take much longer than an ordinary slide; elapsed time alone does not mean the model is stuck.

The initial GPU check retains the existing 6,400 MiB free-VRAM floor and rejects competing inference/simulation processes. It is not a reservation or a runtime cap, and there are no new hard RAM or temperature cutoffs. The floor can be set lower or higher for a particular machine using the process environment (OCRIA_MIN_FREE_VRAM_MIB); for example, in PowerShell, $env:OCRIA_MIN_FREE_VRAM_MIB = "6200". A lower threshold is not proof that the model fits without spill; check actual GPU and RAM/paging behavior. Keep competing model/simulation jobs closed.

If the two-slot model fails to start or a page fails/truncates, the runner closes that server and retries unfinished pages with one slot and its larger output budget. If the single-slot server dies, it restarts once and resumes only unfinished pages. If a live server rejects an individual page, the original page is retained as an explicitly incomplete result and subsequent pages continue. Incomplete pages are not marked as successful cache hits. A repeated server failure stops with the reason, log/cache directory and recovery suggestion.

If interrupted before final export, rerun the same command. If a PDF was already created with incomplete pages, rerun using a fresh --output directory; valid OCR checkpoints are reused. To diagnose failures, inspect review.json, server.log and command.json in the printed cache folder and its parallel-server/sequential-server/sequential-restart subfolders. Avoid deleting the cache unless intentionally starting from scratch. A different MTP/slot profile produces a different checkpoint cache.

## Offline compatibility

Use `--from-cache DIR --render-only` with a LocalVault review bundle, an export-report folder, a Qwen pages directory or a single OCRia profile. Supply the PDF as a positional argument if it moved. A recorded hash must match. Old bundles without a digest cannot establish provenance. Verify those manually before reusing them. Pass a fresh output directory even after a partial export. For legacy trial folders use `--from-trial DIR`. Offline runs reject vision fallback.

## Outputs and review

| Artifact | Purpose |
| --- | --- |
| notebook.pdf | Typeset output with source markers and bookmarks |
| notebook.tex, notebook.md | Editable typeset source and flowed Markdown |
| source-N.md | Original OCRia per-page Markdown |
| assets/ | Original raster or clipped PDF figure assets |
| review.json | Source identity, page/figure records, warnings, outline and output page count |
| notebook.log / diagnostics | Compile evidence, including failed build diagnostics |
| theme.yaml, book.tex.j2 | Editable configuration/template if exported |
| preview/ | Output page PNGs when requested |

Compare signs, subscripts, exponents, units, tables, reading order, captions, diagrams, missing/duplicated content and source labels against the original. Blank or unusable material can fall back to a source snapshot. No compile warnings does not mean no OCR errors.

## Customizing the output

See the seven [theme examples](../examples/notebook-themes/comparison.png). textbook is default; compact is condensed; modern-engineering uses STIX; compact-reference uses Times-like Termes; classic-monograph uses New Computer Modern; latex-default resembles standard LaTeX; times-academic is full-size Times-like typography.

~~~powershell
& ".\Create LaTeX Notebook.cmd" --from-cache "./exports/notes" --render-only --theme times-academic --figure-sizing proportional --font-size 11 --margin 0.75in --preview-pages 1-3 --export-template --output "./exports/notes-times"
~~~

This reuses the cached transcription with no OCR. Use a new destination. Edit the exported theme.yaml, or create a small override:

~~~yaml
base: times-academic
font_size: 10.5
paper: letter
margin_top: 0.75in
margin_bottom: 0.75in
margin_left: 0.7in
margin_right: 0.7in
columns: 1
heading_family: serif
line_spread: 1.08
figure_sizing: proportional
figure_min_fraction: 0.28
figure_source_content_fraction: 0.90
figure_max_width: '0.95\linewidth'
figure_max_height: '0.45\textheight'
figure_width_overrides:
  p23-f1: 0.45
~~~

Pass --theme-config PATH and optionally --template PATH. CLI overrides win; --margin applies to all sides. The heading_family setting applies consistently to structural headings, running headers, contents entries, footers, generated figure/table captions and source-page labels. Body paragraphs keep the selected main font. Original figures retain their embedded text/appearance; raw OCR captions remain untouched while the generated TeX safely renders Greek labels and simple sub/superscripts. Common math symbols and circled numeric labels are rendered through TeX when text fonts lack their glyphs, including in headings, captions and tables. This is typography only, not recognition correction. Font size is 8.5–16 pt. Independent text/math fonts, columns, spacing, colors, headers, figures and tables are available in [theme definitions](../notebook_export/templates/notebook/themes/) and the [ThemeConfig schema](../notebook_export/localvault_notebook_themes.py).

### Original figure crops and sizing

Scans use original raster regions instead of generated diagrams. Digital uses original PDF geometry and clipped PDF assets, retaining vector paths/text wherever the source contains them. Embedded raster imagery remains raster. **PDF clipping is not redaction**: hidden objects beyond the crop can still exist and may be extractable.

Default sizing is bounded by global width/height. Opt-in proportional sizing for OCRia/digital uses source figure width relative to estimated usable source width and applies minimum/global constraints; aspect ratio is preserved. Compatible adjacent crops can be paired with matching short display labels, but intervening prose or uncertainty prevents pairing. Qwen structured figure rows don't yet use the same proportional pairing path. The result is reflow, not exact source layout.

Figure modes: auto (default), deterministic, markers and appendix. Appendix retains original-page context rather than inline resolved crops. The opt-in OCRia localization prompt is experimental and did not yield valid model boxes in the matched test. Vision fallback is an explicit extra model-assisted step, not offline rendering.

For precise correction, copy the source SHA-256 and current figure IDs from review.json into an edits.json file:

~~~json
{
  "source_sha256": "<source SHA-256 from review.json>",
  "coord_system": "normalized_1000_top_left_displayed",
  "figures": {
    "p23-f1": {"bbox": [98.3, 79.45, 369.58, 216.55]},
    "p23-f2": {"caption": "Corrected caption"}
  }
}
~~~

Pass --figure-overrides edits.json on the OCRia/digital rerender. Bounds are left, top, right, bottom on the displayed page scaled 0–1000; manual boxes get no extra padding. Blank/uncertain crops retain fallback context. Unknown IDs, hash mismatches and invalid values are rejected. Raw OCR is unchanged; applied corrections are reported. Appendix-only mode does not accept edits. Use theme figure_width_overrides for size only.


## Public theme samples

- [classic-monograph](../examples/notebook-themes/classic-monograph.pdf)
- [compact](../examples/notebook-themes/compact.pdf)
- [compact-reference](../examples/notebook-themes/compact-reference.pdf)
- [latex-default](../examples/notebook-themes/latex-default.pdf)
- [modern-engineering](../examples/notebook-themes/modern-engineering.pdf)
- [textbook](../examples/notebook-themes/textbook.pdf)
- [times-academic](../examples/notebook-themes/times-academic.pdf)
