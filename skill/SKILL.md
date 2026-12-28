---
name: optimize-pdfs
description: "Optimize user-specified vector, bitmap/scanned and mixed PDFs, including BOOX notes, for measured viewing cost or lossless storage while preserving handwriting and navigation."
---

# Optimize PDFs

Run the packaged `scripts/optimize_pdf.py` helper locally on attached or
user-specified PDFs. Use **Direct** for a quick viewing copy.
Viewing copies and BOOX notes skip output verification by default. Report
these results as unverified. Add `--verify` for requested preservation checks
or measured comparisons. Use
**Thorough** when the user asks to measure rendering gains and select a candidate.
For storage-only requests, use the legacy default mode.

## Inputs and outputs

The separate opt-in `--viewing-copy --viewing-profile bitmap` creates experimental
raster study copies. The default is Letter at 300 DPI. Use it only when the user
explicitly accepts finite-resolution images and flattened visible layers and
supported handwriting annotations. Paper choices are `letter`, `source`, `a3`,
`a4`, `a5`, `a6`, `b5`, `legal` and `tabloid`. DPI is 300, 450 or 600.
Add `--study-flatten-text` only when the
user accepts losing text search, selection, copying and OCR in the study copy.
Standard Ink and recognized BOOX handwriting become pixels and lose individual
stroke editing in the copy. Forms, links, comments, hidden layers and positional
bookmarks are unsupported.
Flat and nested Fit bookmarks, labels, attachments and metadata are retained. Reports establish
saved-image integrity, not mathematical meaning or viewing speed. Human review
remains necessary. Exact-mode preservation and benchmark descriptions below do
not apply to bitmap mode; never use it as an automatic fallback.

- Accept local paths, available PDF attachments, and local `file:///` URLs. Decode URL escapes such as `%20`; on Windows, a file URL's `System.Uri.LocalPath` gives the filesystem path. Quote paths containing spaces.
- Process the files the user names, or the PDF files in a folder they explicitly select for batch processing. If the intended files are unclear, ask for the missing paths.
- Use the user's requested output folder, or the current task's designated deliverables folder. Pass an explicit output path to the optimizer. Viewing copies use `NAME.viewing.pdf` plus `.json`/`.md` reports. Legacy default filenames are `NAME.optimized.pdf`; use a new numbered name if that path already exists, including collisions between inputs with the same basename.
- Preserve originals and existing outputs. The script refuses overwrites, encrypted PDFs, and PDFs containing signatures or signature fields.

## Run

1. Locate Python 3.10+ and the dependencies for the selected mode. In Codex desktop, use the workspace runtime if available. The legacy modes need pypdf, pypdfium2 and Pillow. Follow the pinned Direct and Thorough requirements below for viewing copies. If dependencies are missing, use a task-local virtual environment.
2. Resolve the helper relative to this skill directory, not a previous chat's output folder. Run one file at a time to limit memory use:

   ```powershell
   & $pdfPython (Join-Path $skillFolder 'scripts\optimize_pdf.py') $sourcePdf $outputPdf --viewing-copy --viewing-profile quick
   ```

   `$skillFolder` is the directory containing this `SKILL.md`. The three path variables should contain actual filesystem paths, not file URLs. The Windows drag-and-drop launcher is unnecessary when invoking the helper directly.

3. When enabled, allow verification to finish. Default, OCR-removal and inlining modes require matching page counts, rendered dimensions, and pixel hashes for every page at 144 DPI in PDFium, including annotations and form appearances. Fast handwriting permits its documented edge-shading guard. Viewing-copy profiles use the checks below. Except in opt-in Bitmap mode, page rendering is used for verification and the copy retains vector and image content.
4. In legacy modes, treat a file as successful only after exit code zero and an existing output file. Viewing-copy mode may exit successfully with reports only and status `no improvement`; retain the original in that case. If a file fails, report its error and continue with other requested files. Resolve ordinary path or dependency errors, but do not bypass a visual mismatch, signature restriction, or encryption restriction to force a result.

## Report

Link each successful optimized copy and report its original/output sizes, percentage change, page count, and verification result. For several files, use a compact table and identify any failures. If a file did not shrink, say so.

For optional offline evaluation of notebook drafts against independently prepared human references (without running OCR), `scripts/tools/score_notebook_fidelity.py` is bundled; see `docs/testing.md` in the release/repo for schema v3 metrics and limitations.

Describe the check as identical rendering at 144 DPI in PDFium, not a guarantee for every renderer, zoom level, or interactive state. Do not promise faster Firefox scrolling: unique handwriting strokes remain, and speed must be measured separately.

## Direct viewing copies with verification

Direct needs pypdf 6.10.0, pypdfium2 5.14.0, Pillow 12.3.0, Node.js 22.13+,
PDF.js 6.4.299, `@napi-rs/canvas` and the bundled qpdf 12.4.2. It runs one
lossless transformation chain and checks navigation, geometry, all pages in
PDFium and PDF.js, plus high-resolution, print and detail samples. A smaller
verified copy preserves live annotations and searchable text. Reports record
size and verification coverage. Rendering speed is unmeasured.

Direct can verify a temporary snapshot for supported Fast Web View and
incremental saves. The original keeps its save history. The report records the
snapshot proof and hashes, and final checks compare against the original.

## Thorough viewing copies

Use an explicit output path in the current deliverables folder and run one document
at a time. Add `--viewing-copy --verify` for measured selection. `--parallel-candidates`
may build independent built-in candidates concurrently when extra RAM and disk
bandwidth are available; it does not parallelize documents, benchmarks or publication. Keep all bundled helper
Python files, `pdfjs_benchmark.mjs` and `browser_harness.html` beside the optimizer.
This mode adds PyMuPDF 1.28.2 and an installed Firefox or Zen to the Direct
requirements. The Windows skill includes qpdf 12.4.2
under `scripts/vendor/qpdf`; `PDF_QPDF` may select another executable. Locate available runtimes; use a task-local
dependency folder/environment when a dependency is missing. Set PDF_NODE,
PDF_NODE_MODULES or PDF_BROWSER only when selecting alternative installed tools.
Never substitute an unchecked PDF when a dependency or renderer fails.
Keep pdfjs-dist's cmaps, standard_fonts, iccs and wasm folders alongside its code;
these are required for complete font and image decoding. Do not disable parsing
errors to obtain a passing render. Bitmap data remains unchanged; no resampling
or lossy image recompression is used.

Static eligible BOOX annotations may become ordinary vector page content. Explain
that those strokes lose annotation editing in the viewing copy. OCR/search text
remains. No stroke simplification, rasterization or automatic OCR removal is used.
Unsupported appearances/flags/transparency and interactive annotations remain.
Known BOOX broken layer references are normalized only with verification and a
recorded report; other unresolved references block processing.

The program checks ordered drawing geometry, raw navigation/actions, shared-resource
safety, retained annotations, layers and private metadata. Unsafe object merging
falls back without merging. Appearance preflight restores original annotation pages
that fail PDFium/PDF.js checks. Final publication requires all-page checks in both
renderers, high-resolution/print samples and isolated-browser navigation/layer checks.
Exact passes require identical tested pixels; edge-changing passes additionally require unchanged geometry, a one-pixel original-ink edge band, peak <=96/255 and page mean <=1.5/255. Never weaken a failed guard. Browser checks use a disposable profile; do not alter
the user's live Zen profile. In sandboxed environments, a native browser may require
the platform's normal permission mechanism because it cannot launch in the sandbox.
Ordinary form controls, read-only/hidden flags, comments and internal links are
exercised; layer on/off checks cover every page. XFA and scripted interaction
cannot be accepted by this harness, so retain the original. External website/file
targets are compared without opening them. The harness uses the installed PDF.js
package in Firefox or Zen. State which browser was actually tested.

Benchmarks separate load, operator preparation, cold rendering and cached drawing;
never add overlapping phases. Use fresh sequential processes, alternating order,
three runs (five if noisy), including the densest page. A faster classification
requires at least 10% aggregate median cold-render CPU reduction and no sampled
cold/cached latency regression beyond max(10%,50ms). Smaller exact candidates may
qualify without a faster claim when CPU stays within 5% of the original.

Read the JSON/readable report before claiming success or speed. Link successful PDFs
and reports; when no candidate qualifies, report `no improvement` and leave the
original as the viewing file. State the tested renderers/resolutions, actual
navigation coverage, regressions and variability. Never describe tested equivalence
as a guarantee for all renderers, zoom levels or browser extensions.
