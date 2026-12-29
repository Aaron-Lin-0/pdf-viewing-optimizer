PDF Viewing Optimizer

Start here on Windows

1. Download the Windows ZIP from GitHub Releases and choose Extract All.
2. Install Python 3.10 or newer and Node.js 22.13 or newer. Run
   Setup Dependencies.cmd in the extracted folder and wait for Setup complete.
3. Open Create Viewing Copies.cmd. Drop PDFs into the window or choose files.
   Select Bitmap study copy (pages as images) for
   supported notes you primarily read at normal zoom. Leave Direct lossless cleanup
   selected when you need searchable text, sharp zoom or editable annotations.
4. Select Review and run… Check the planned destinations, then select Start batch.
5. Use Open PDF for a saved copy or Open report for a reports-only result.
   If no copy was saved for a file, keep using the original.

Choose a mode

  Direct lossless cleanup is the default. It tries to reduce file size.
  Thorough compares viewing speed only when verification is enabled.
  Speed comparisons require Firefox or Zen.
  Bitmap study copy (pages as images) is experimental. It turns supported handwriting
  or scans into images. Zoom and print detail are limited, and the copy can be larger.

  Skip verification starts selected for all PDF modes and BOOX notes.
  Clear it to verify output. For viewing copies and notes, use --verify on the
  command line or skip_verification=False in Python to turn checks on.
  Thorough runs the selected optimizer once and skips its benchmarks. Open the
  unverified PDF and compare it with the original before use.

Original PDFs and existing results are protected from overwrites. Keep the
extracted scripts and launchers together.

Experimental bitmap study copies

Start with US Letter and 300 DPI. A3, A4, A5, A6, ISO B5, US Legal and US Tabloid
are also available. Original size keeps the source page dimensions. Higher DPI
shows finer detail and can make larger files. If review says a page is too large,
choose a smaller paper size or a lower DPI.
Use Preview quality… to compare a page and its close-up before starting a conversion.

Compare equations and small marks with the original before using the copy.
For fonts or searchable text, explicitly select Flatten text in the copy or add
--study-flatten-text. Visible text becomes pixels and the copy loses text search,
selection, copying and OCR. Visible standard Ink and recognized BOOX handwriting
become pixels, with individual stroke editing and layer switching lost in the copy.
Links, comments, forms, hidden layers and positional bookmarks are unsupported.
Flat and nested whole-page bookmarks, labels, attachments and metadata are retained.

  .\.venv\Scripts\python.exe optimize_pdf.py input.pdf study.pdf --viewing-copy --viewing-profile bitmap --study-paper letter --study-dpi 300

Direct lossless cleanup

Choose Direct lossless cleanup in Create Viewing Copies.cmd, or run:
  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" --viewing-copy --viewing-profile quick

Runs one chain of exact supported handwriting inlining, safe deduplication,
current-document cleanup and lossless qpdf packing. Retains useful transformations
without exhaustive optimizer comparisons or rendering-speed benchmarks. A smaller
copy must pass geometry/navigation, exact all-page PDFium/PDF.js and
high-resolution/print/detail checks. Live annotations remain editable. Unreachable
editor/recovery objects may be omitted from the separate copy; originals stay intact.
For verified Fast Web View PDFs with classic tables or cross-reference streams, verifiable appended saves
and supported NeoPdf exports, Direct verifies a temporary snapshot first. The original
keeps its save history. Final checks compare the copy against the original PDF.
Thirty seconds is aspirational, not an acceptance gate or reason to remove useful
transformations. Processing time varies; faster viewing is not measured or promised.
Input review can reject unsupported files before processing. If preservation
checks cannot pass, the run can produce reports only. Direct does not launch a
browser. See docs/roadmap.md for the separate browser and Windows release checks.

Direct setup needs pypdf 6.10.0, pypdfium2 5.14.0, Pillow 12.3.0, Node/PDF.js 6.4.299
and bundled qpdf 12.4.2. Run & '.\Setup Dependencies.cmd' --quick in PowerShell
for this subset. Without the argument setup installs Thorough dependencies too.
Direct mode needs neither PyMuPDF nor a browser. In the GUI Alt+M focuses the mode
selector. Engine/worker/parallel
controls apply to thorough mode; direct verification uses up to two workers.

For compression only, add --viewing-optimizer qpdf with the quick profile. That
narrower lane preserves and compares all objects, including unreachable payloads,
and performs no page rendering. It may save considerably less space than inlining.
Direct jobs restart after interruption. Completed recovery validates profile,
policy/code/tool/renderer identities and source/output hashes. Profiles stay isolated.

Thorough viewing copy (default when CLI/API viewing-copy mode is enabled)

After extracting the ZIP, open Setup Dependencies.cmd once. It creates a private
.venv and installs the pinned Python and PDF.js packages. Python 3.10+ and Node.js 22.13+ must already be installed. Firefox or Zen is
needed only for Thorough optimization. All launchers prefer the private environment afterward.
In a Git checkout, Update PDF Viewing Optimizer.cmd performs a clean fast-forward
pull and reruns setup. It stops when local changes exist. Extracted releases must be
updated by installing a newer release into a separate folder.

On Windows, open Create Viewing Copies.cmd and select one or more PDFs.
Use Choose files again to add files from another folder. In the file list,
Delete removes highlighted rows and Ctrl+C copies their full paths.
Canceling the picker keeps the current list. Files run one at a time after you review and confirm
each source-to-output mapping. Duplicate
selections collapse to one job. The Optimizer selector defaults to the repository's
PDF Viewing Optimizer (recommended). qpdf-only and PyMuPDF-only runs remain available
and use the same preservation, timing and publication gates. Stop after current preserves the active result and
skips queued files. Each run keeps its accepted copy, reports and checkpoint in one
adjacent NAME.unverified-YYYY-MM-DD folder. Same-day repeats use -2 and higher rather
than overwriting, so loose artifacts do not accumulate beside the original.
Failures and reports-only results do not stop later files. The final summary
shows what happened to each file and how to find its copy or report.
The reviewed source hash is rechecked at child startup and before publication.
Interrupted jobs reuse only exact completed generation, preservation and timing
stages from the checkpoint inside that run folder. Final browser acceptance and publication
always run again. The GUI shows stage age and applies a six-hour/10-GiB limit per file.
When an updated export replaces the PDF at the same path, Direct can reuse the
144-DPI PDFium comparison for unchanged pages from recent adjacent checkpoints.
Each revision gets a separate output. Keep the prior run folder for reuse.
Bitmap automatically renders up to six pages in parallel when CPU and RAM
allow. The Rust-assisted build can also convert and compress PDFium pixels.
Open Show details for Check setup, Inspect PDF, the activity log and Thorough
tuning. Ctrl+L opens and focuses the activity log. Use Alt+S for setup,
Alt+O optimizer, Alt+P choose files, Alt+R review, Alt+I inspect drawing
opportunities, Alt+G parallel generation and Alt+T stop after current. Long paths remain
available in a resizable, scrollable review window.
The progress bar combines the completed-file count with an approximate percentage
for the active file. The status line shows the active file, stage and stage age.
Inspect PDF shows elapsed time, overall progress and the current page. It does not create a copy.
Select Review inspected PDF when it finishes to review a copy for that file in the selected mode.
Choose 1 through the detected logical CPU count for verification before review.
The default is two (or one on a one-CPU system). Startup and review show total and
available RAM plus a conservative 4 GiB + 0.5 GiB/worker planning estimate. Workers
may use multiple CPU threads; the selection neither reserves nor caps CPU cores.
Parallel candidate generation is optional and off by default. When enabled, independent
built-in candidates use at most the reviewed worker count; packing, verification,
benchmarks, documents and publication remain ordered.

Choose Thorough optimization (compare viewing speed) in Create Viewing Copies.cmd, or run:
  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" --viewing-copy

Optimize Viewing PDF.cmd is a single-file drag-and-drop launcher for Direct.

The default creates NAME.unverified-YYYY-MM-DD\NAME.unverified.pdf plus reports and
checkpoint data. Supplying an explicit output path retains caller-controlled placement.

With --verify, use --verification-workers N to select page-verification processes and
--parallel-candidates to concurrently build independent built-in candidates. CLI-only limits
are available as --time-budget-seconds and --disk-budget-bytes;
--checkpoint selects a checkpoint directory beside the chosen output.
Use --viewing-optimizer adaptive, qpdf or pymupdf to select the engine; parallel
candidate generation applies only to adaptive.

Creates readable .md and machine-readable .json reports beside the chosen output.
If no candidate meets the preservation/performance rules, only reports are saved.
OCR/search text, navigation, attachments, comments and form fields are retained.
Static BOOX ink annotations may become vector page drawings; those strokes lose
individual annotation editing in the viewing copy. Keep the original for editing.
No rasterization, stroke simplification or automatic OCR removal is performed.

The program recognizes each page's structure, rather than the filename. It tests
static BOOX appearances, shared drawing containers and same-width segment batching.
It preserves literal paths, stroke coordinates, clipping, transforms, pen states,
layer membership and paint order. Transformed and unfamiliar static appearance bodies keep their original Form calls.
Viewing-copy batching conservatively skips documents with transparency because
inherited masks can make separate paint operations significant; exact inlining
and storage candidates remain available.
Unsupported appearances, transparency groups,
state-dependent appearances, special display flags and protected annotations stay
unchanged. Conversion stops at a retained painted annotation to preserve overlaps.
Pages that fail the PDFium or PDF.js appearance preflight keep original annotations.
Only verified known BOOX dangling layer references may normalize to absent layers;
other unresolved references block processing. Normalizations are recorded.

Raw navigation comparisons include bookmark hierarchy, destinations/zoom/styles,
named destinations, page labels, link hit areas and chained URI/file actions,
opening actions, viewer preferences, embedded attachments, retained annotations,
layers and catalog/private metadata. Comparisons tolerate renumbered PDF objects,
but reject merges of independently interactive identities. Unsafe deduplication
falls back to the unmerged candidate. Shared resources are copied before editing.

Every candidate must pass PDFium on every page at 144 DPI. Final candidates must
also pass PDF.js on every page at a 1404-pixel viewing width, sampled 288 DPI and
576 DPI crops, sampled print rendering, and navigation/layer checks in an isolated
headless Zen/Firefox profile. Your browser profile/preferences are never changed.
Browser checks exercise ordinary text fields, read-only/hidden fields, checkboxes,
radio buttons, choices, comments, links, and each layer on every page.
Scripted/XFA form behavior is unsupported by the viewing-copy acceptance harness;
those documents retain their originals. External links/file actions are compared
without opening their destinations.
Exact transformations require identical pixels. Edge-changing passes require
unchanged geometry, differences only in a one-pixel band around the original ink
mask (gray threshold 250), peak channel difference <=96 and page mean <=1.5/255.
These strict bounds can reject copies that look indistinguishable to a person.
Within one run, lossless source renders and source geometry are reused across
candidates. Selected spawned workers compare PDFium pages; verification-only
PDF.js workers retain both documents across assigned pages. Workers stop before
the unchanged sequential fresh-process benchmarks, browser checks and publication.

Benchmarks use sequential fresh processes and alternating file order. Render timing
uses three runs per page/version, extended to five for noisy CPU results; operator
preparation is recorded once because it does not select the winner. Samples include
page 1 plus the three highest-density non-first pages. Operator preparation, cold rendering (without prior operator preparation), and
cached drawing on a fresh canvas are separate measurements. Do not sum them.
Reports include wall/CPU time, variability, sampled RSS, operations, annotations
and sizes; browser forward/back rendering and layer construction are separate.
A faster result requires >=10% aggregate median cold-render CPU reduction and no
sampled cold/cached latency regression beyond max(10%,50ms). Within 5% CPU, prefer
exact appearance then smaller size. A smaller exact candidate may qualify without
a faster classification, provided CPU does not regress >5%. Size growth requires
measured speed improvement. Failed final checks fall back to verified candidates.

Other modes (preserved for existing callers)

  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" "output.optimized.pdf"
  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" "output.fast-vector.pdf" --fast-handwriting
  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" "output.inlined.pdf" --inline-handwriting
  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" "output.no-ocr.pdf" --remove-invisible-text
  .\.venv\Scripts\python.exe optimize_pdf.py "input.pdf" "output.compact.pdf" --compact-structure

Matching drag-and-drop launchers are included. Default deduplication, inlining and
OCR-removal modes require pixel-identical PDFium 144 DPI page renders. Fast mode
retains exact segments but permits edge shading differences with its legacy
peak/mean guard; it does not have viewing-copy mode's cross-renderer/performance
gates. OCR removal is explicit and loses search/copy from verified invisible text
blocks. Visible or unrecognized text remains. Structure packing is optional with
legacy modes; viewing-copy mode selects its own passes and cannot combine flags.

Dependencies (Python 3.10+, Node.js 22.13+, PDF.js 6.4.299)

  python -m pip install -r requirements.txt
  npm ci

Legacy non-packing modes do not need PyMuPDF/Node/browser. Thorough viewing-copy
mode needs all dependencies and installed Zen/Firefox. Direct mode needs the
subset listed above. Create Viewing Copies uses the private environment built by
Setup Dependencies. Set PDF_PYTHON to select another installed interpreter with
the required packages. Legacy drag-and-drop launchers can also try the bundled
Codex runtime or Python on PATH.
Use PDF_NODE, PDF_NODE_MODULES or PDF_BROWSER to select other installed runtimes.
The Windows package includes qpdf 12.4.2 and uses it for a lossless
Flate/object-stream candidate. Set PDF_QPDF to select another qpdf executable.
Missing dependencies produce an error and never publish an unchecked PDF.
Keep the complete pdfjs-dist package: its cmaps, standard_fonts, iccs and wasm
directories are needed for image/font decoding. The harness stops on parsing
errors instead of accepting a comparison of two incomplete/blank renderings.

See docs/validation.md for the dated compatibility audit and measurements.
See docs/testing.md for generated fixtures and test commands in a Git checkout
(including the offline reference grader tools/score_notebook_fidelity.py, which
does not run OCR or certify real-world accuracy).
Historical benchmark files used different
measurement/cache behavior; do not compare their drawing timings to the new harness.
No tested sample proves behavior in every renderer, zoom, print setting or browser
extension. Originals remain the reference copies.
