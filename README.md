# PDF viewing optimizer

Create a separate PDF viewing copy. **Output verification is off by default** for Direct, Thorough, Bitmap and BOOX note conversion. Compare the saved copy with the original before using it. Clear **Skip verification** in the app or pass `--verify` on the command line to check the output. Thorough compares rendering speed only with verification enabled.

Supports vector, bitmap/scanned and mixed PDFs. BOOX handwriting has dedicated optimizations; unfamiliar drawing structures receive conservative storage optimizations. Smaller files are not necessarily faster to render.

Original files and existing output/report files are never overwritten. No personal PDFs are included in this repository; tests generate their own fixtures.

For editable study notes, choose **LaTeX notebook…** (Alt+N), check **Plan only**, then **Export notebook**. For the CLI run `Create LaTeX Notebook.cmd` with a PDF and options. This separate [optional notebook workflow](docs/notebooks.md) reflows text and figures. Check every transcription against the original. Viewing-copy verification does not apply. Use **Compare…** to review against the original. [Fidelity-first](docs/notebooks.md#accuracy-and-review) keeps original page images until you explicitly approve or correct a draft. No handwriting database is required. Preview optional dense-page review windows with `--accuracy thorough --adaptive-regions --plan` in the notebook CLI. For equation, units and crop checks, select **thorough** and open [Compare → Equations](docs/notebooks.md#engineering-checks). For offline comparison against separately prepared human references (no OCR), run `tools/score_notebook_fidelity.py` as documented in [docs/testing.md](docs/testing.md#grader-schema-v3-and-additive-clarity-metrics).

## Start here on Windows

1. Download the Windows ZIP from [GitHub Releases](https://github.com/Aaron-Lin-0/pdf-viewing-optimizer/releases) and choose **Extract All**. Use the README in the extracted ZIP for that release's controls and options.
2. Install Python 3.10 or newer and Node.js 22.13 or newer. Run **Setup Dependencies.cmd** in the extracted folder. Wait for **Setup complete**.
3. Open **Create Viewing Copies.cmd**. Drop PDFs into the window or choose files. Select **Bitmap study copy (pages as images)** for supported notes you read at normal zoom. Choose **Direct lossless cleanup** when you need searchable text, sharp zoom or editable annotations.
4. Select **Review and run…**. Check the planned destinations, then select **Start batch**. Open **Show details** for setup checks, inspection, the activity log and Thorough settings.
5. Use **Open PDF** for a saved copy or **Open report** for a reports-only result. If the app couldn't make a copy, keep using the original.

| Mode | When to choose it |
| --- | --- |
| **Direct lossless cleanup** | Default. Try to make a smaller copy while keeping searchable text and sharp handwriting. |
| **Thorough optimization (compare viewing speed)** | Runs once by default. Enable verification to compare rendering speed using Firefox or Zen. |
| **Bitmap study copy (pages as images)** | Experimental reading copy for supported notes. Start with US Letter at 300 DPI. Zoom and print detail are limited, and the copy can be larger. |

## Experimental bitmap study copies

Choose **Bitmap study copy (pages as images)** in the GUI, then choose paper size
and resolution. Use **Preview quality…** to compare a page and its close-up at
the same scale before choosing **Review and run…** for the eligibility checks.
Or run:

```powershell
.\.venv\Scripts\python.exe optimize_pdf.py input.pdf study.pdf --viewing-copy --viewing-profile bitmap --study-paper letter --study-dpi 300
```

Pages fit the selected paper. Choose US Letter, A3, A4, A5, A6, ISO B5, US Legal,
US Tabloid or **Original size** (`--study-paper source`). Start at 300 DPI. Higher
DPI helps with fine detail and can make larger files. If review flags a page as
too large, choose a smaller paper size or a lower DPI.

Bitmap can render several pages of the same PDF at once. It selects up to six
processes based on the page count, available RAM and logical CPUs. Small jobs
and machines with limited or unknown memory use one process. The Rust-assisted
build converts and compresses supported pixel formats directly from PDFium.
Idle workers take the next group as soon as another group finishes. Pages
are written in order. Verified jobs can reuse the drawing checks from Review
when the original and prepared snapshot match exactly.

Bitmap rasterizes visible standard Ink and recognized BOOX handwriting
annotations. The copy loses individual stroke editing, layer switching and
vector detail at high zoom. Compare equations and small marks with the original.
For text or fonts in use, explicitly select **Flatten text** or add
`--study-flatten-text`. The copy then loses search, selection, copying and OCR.
Unused simple Type 1 font declarations, empty field lists and direct whole-page
opening destinations are supported. Links, comments, live forms, hidden layers
and positional bookmarks are unsupported.
Flat and nested whole-page bookmarks, labels, attachments and metadata are
retained. [Bitmap contract](docs/design.md#experimental-bitmap-study-contract-bitmap-study-2)

## Documentation and main improvement plan

The [current work queue](docs/roadmap.md#current-work-queue) prioritizes Bitmap
for reading and Direct for exact copies in the Windows beta. Thorough measures
candidate rendering cost. Vector study advances when measurements identify a
safe change with enough potential to clear its speed gate.

| Document | Purpose |
|---|---|
| [v0.2.0 release notes](docs/release-v0.2.0.md) | Safer large-page verification, reviewed Windows workflow and upgrade notes |
| [Roadmap](docs/roadmap.md) | Current work queue, decision gates and milestone history |
| [Batch workflow ADR](docs/adr-batch-workflow.md) | Implemented GUI/controller boundary and safety invariants |
| [Design](docs/design.md) | Current production transformations and acceptance rules |
| [Comparison guide](docs/comparison.md) | Existing research runner, setup, measurements and limitations |
| [Rust probes](docs/roadmap.md#windows-probe-executable) | Experimental Windows GUI and CLI for navigation and token checks |
| [Rust-backed optimizer](docs/roadmap.md#rust-backed-direct-optimizer) | Full Windows application with experimental Rust acceleration in Direct mode |
| [Optional Rust packing and Bitmap acceleration](docs/roadmap.md#optional-flpdf-packing) | Native snapshot parsing, drawing checks, pixel conversion and compression, saved-pixel checks and qpdf fallback |
| [Testing](docs/testing.md) | Current verification commands and generated fixtures |
| [Validation](docs/validation.md) | Dated historical production audit; not live run status |
| [Original comparison contract](docs/optimizer-comparison-handoff.md) | Historical requirements reference; not the active work queue |
| [Mode reference](README.txt) | Packaged CLI usage |

Local run reports and in-progress results stay in ignored `audit-output/`. A
partial assessment is evidence for a plan, not a completed optimization verdict.

## Install

Use Python 3.10+ and Node.js 22.13+. Thorough mode also requires Firefox or Zen. Firefox is the default; Zen remains supported through `PDF_BROWSER`.

For the packaged Windows version, extract the ZIP and open **Setup Dependencies.cmd**
once. It creates a private `.venv`, installs the pinned Python packages, and runs
`npm ci` for the pinned PDF.js packages. It does not silently install Python,
Node.js, or a browser; if one is missing, it shows the official download location
and leaves PDFs untouched. The release includes qpdf 12.4.2 and its license; setup
checks those bundled files. The launchers automatically use the private environment.

When running from a Git checkout, **Update PDF Viewing Optimizer.cmd** performs only
a clean fast-forward pull, then reruns setup. It refuses to update a checkout with
local tracked or untracked changes. Extracted release copies do not self-update;
install a newer release into a separate folder.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci
$env:PDF_BROWSER = 'C:\Program Files\Mozilla Firefox\firefox.exe'
```

Keep the complete `pdfjs-dist` package, including its font, CMap, ICC and WASM resources. The renderer needs these to decode some PDFs correctly. `PDF_NODE`, `PDF_NODE_MODULES` and `PDF_BROWSER` can select alternate installed runtimes. Without local Node dependencies, the scripts can reuse Codex's bundled runtime. The Windows release uses its bundled qpdf 12.4.2 for a lossless Flate/object-stream candidate; set `PDF_QPDF` to select another executable.

## Experimental BOOX notebook conversion

The optional CLI converts supported modern `.note` archives to static vector PDFs
with configurable stroke widths and hierarchical bookmarks. The GUI accepts mixed PDF and BOOX note batches; BOOX settings apply only to notes. Follow [BOOX setup and limits](docs/boox-note-handoff.md)
and [build the pinned renderer](vendor/boox-renderer/README.md). The executable is
not included in Git or the optimizer package; ordinary PDF users do not need it.
Independent all-page fidelity to BOOX tablet exports remains open.

## Create a viewing copy

On Windows, open **Create Viewing Copies.cmd** and drop files into the window or
choose files. Dropping PDFs onto the launcher in File Explorer also opens them.
Choose files again to add more from another folder. In the file list, press
**Delete** to remove highlighted rows or **Ctrl+C** to copy their full paths.
Canceling the picker keeps the current list. Adjust the mode and copy settings
with the PDFs selected, then choose **Review and run…**. Review each source-to-output
mapping before starting, or choose **Back to settings** to make changes without
selecting the PDFs again. Leave the window open while they are processed sequentially. Duplicate selections collapse
to one job. The **PDF mode** selector defaults to **Direct lossless cleanup**.
It uses exact supported handwriting inlining, safe deduplication, current-document
cleanup and one lossless packing step. It retains useful transformations without a candidate
tournament or rendering-speed benchmarks. A smaller copy must pass geometry,
navigation, exact all-page PDFium/PDF.js and high-resolution/print/detail checks.
Live annotations remain editable; unreachable editor/recovery data may be omitted
from the separate viewing copy. For supported NeoPdf exports, verified Fast Web
View layouts, and verifiable appended saves, Direct verifies a
temporary snapshot of the current revision before optimizing. Review discloses
this step, and the original keeps its save history. Batch review shows other
preflight rejections before processing. Those rejections produce no report. Jobs that reach
verification write reports for unresolved checks, and verification failures count
as failures in the batch summary.
Choose **Thorough optimization (compare viewing speed)** for candidate comparison, rendering
benchmarks and visual/browser acceptance. Its **Optimizer** selector supports the
adaptive pipeline, qpdf or PyMuPDF, all under the original thorough gates. Use **Stop
after current** to keep the active result and skip the queue.
**Skip verification (save an unverified PDF)** starts selected in every GUI
mode. In Thorough, the selected optimizer runs once without candidate comparisons
or benchmarks. Direct and Bitmap omit optional packing where the selected engine
does not require it. BOOX conversion keeps its input checks and skips verification
in the optional Direct pass. Copies and reports are marked unverified. Open the
copy and compare it with the original before use.
Each run normally keeps its copy, reports and checkpoint together in an adjacent
`NAME.unverified-YYYY-MM-DD[-N]` folder. If Windows path limits require shorter
names, the copy, reports and checkpoint share a compact name beside the source.
Review flags paths that still need a shorter source folder. A failed or unchanged
file does not stop the remaining files.
With verification enabled, PDF output names use `optimized` instead.
Verified Thorough jobs resume only exact completed candidate-generation, preservation and
timing stages from the run folder's `.checkpoint` directory. Final browser acceptance
and publication always run again. Quick interrupted jobs restart their single pass;
completed results are recovered only after report, context and hash validation.
When you replace an export with a revised PDF at the same path, Direct starts a
new output and looks for recent checkpoints beside the source. It can reuse the
144-DPI PDFium comparison for an unchanged, self-contained page, even if the
page moved. The report counts the comparisons reused. Keep the prior run folder
to enable this on the next revision. Earlier runs without page evidence start
with a fresh verification pass.
Profiles never reuse each other's results. The window shows the current stage and its age;
each file has a six-hour and 10-GiB working-data limit in the GUI.
The app checks the selected profile's local components before selection; quick mode
requires pypdf 6.10.0, pypdfium2 5.14.0, Pillow 12.3.0, Node/PDF.js 6.4.299
and bundled qpdf 12.4.2. It does not require PyMuPDF or a browser.
For Direct and Bitmap without Thorough's dependencies, run
`& '.\Setup Dependencies.cmd' --quick` in PowerShell from the program folder.
Running setup without that argument installs the Thorough dependencies as well.
Open **Show details** for **Check setup**, **Inspect PDF…**, and the activity
log. In Thorough mode this area also contains the optimizer and verification
worker controls. Keyboard shortcuts are Alt+M for mode, Alt+S for setup, Alt+O for the optimizer, Alt+P to choose files, Alt+R to review the batch, Alt+I to inspect drawing opportunities, Alt+G to
toggle parallel generation, Alt+T to stop after the current file, and Ctrl+L to open and focus the activity log. Long mappings are
shown in a resizable, scrollable review window offset from the main window's current position.
**Inspect PDF** reads drawing opportunities without creating a copy. It shows
elapsed time and overall progress, with the current page shown in the status line.
When inspection finishes, **Review inspected PDF** opens the copy review for that
file with the inspection summary and the currently selected mode.
In thorough mode, choose **Verification workers** before review (default: two, or one on a one-CPU
system). The main window shows available RAM and an estimate. Review shows logical
CPUs, total and available RAM, and the estimate of 4 GiB plus 0.5 GiB per worker. This is not a
measured peak or limit, and renderer workers may use multiple CPU threads.
Enable **Parallel candidate generation** to build independent built-in candidates
concurrently, capped by the reviewed worker count. It can reduce generation time on
large files but raises simultaneous RAM and disk traffic; dependent packing,
verification, timing, documents and publication remain ordered.
The progress bar shows the whole batch and advances through stages and reported
page checks. The bar estimates work within each file.
The completed-file count is exact. The status line shows the active filename and
stage. The activity log follows new entries when you are at the bottom and
stays put while you read or select earlier text.
The final summary explains each file’s outcome. **Open folder** opens a saved PDF’s
folder in Windows File Explorer. **Open report** opens the readable report for a
reports-only result. **Copy path** lets you find either file manually.

For the command line:

```powershell
.\.venv\Scripts\python.exe optimize_pdf.py 'notes.pdf' --viewing-copy
```

The CLI and Python API default to the Thorough profile with verification off.
Use `--verify` with `optimize_pdf.py --viewing-copy` or `note_to_pdf.py` to enable
output checks. Python callers can pass `skip_verification=False`. The explicit
`--skip-verification` flag still works. Legacy modes keep their existing checks.
To select Direct:

```powershell
.\.venv\Scripts\python.exe optimize_pdf.py 'notes.pdf' --viewing-copy --viewing-profile quick
```

Thirty seconds for a short PDF is an aspirational target, not a publication gate
or a reason to remove useful transformations. Direct mode aims to retain comparable
storage savings while removing exhaustive comparisons and benchmarks. Processing
time still depends on document complexity and preservation checks; it does not
measure or guarantee faster viewing. Direct jobs do not launch a browser. See the
[Windows package handoff](docs/roadmap.md#windows-package-handoff) for the scope of
the separate interaction checks and the remaining Windows release checks.

Adaptive Direct can prepare verified Fast Web View PDFs with two classic tables
or two cross-reference streams and no appended updates. A supported two-stream
layout may have recognized hint warnings. It can also prepare supported NeoPdf exports with
incremental saves or the recognized index warning. Encryption, signatures, XFA, other parser/tool warnings
and unresolved preservation prevent publication. Direct mode checks the current
document. Unreachable editor/recovery objects may be omitted. To retain all
unreferenced objects too, explicitly use `--viewing-optimizer qpdf` with the quick
profile. That narrower compression-only lane uses strict graph/stream equivalence
and no page rendering, so it may save substantially less space. It rejects
incremental histories. Its input/output
limit is 512 MiB, with bounded object/decoder work. Both lanes retain originals
and produce reports only when preservation is unresolved or no smaller copy results.

The default run folder is `notes.unverified-YYYY-MM-DD`, containing
`notes.unverified.pdf`, `.md`/`.json` reports and the checkpoint. A same-day repeat
uses `-2`, `-3`, and so on without overwriting. You can provide an explicit output
path as the second argument to retain caller-controlled placement. If no candidate
qualifies, the run folder contains the reports and checkpoint but no replacement PDF.
With `--verify`, CLI callers may set `--verification-workers N`, `--parallel-candidates`,
`--time-budget-seconds`, `--disk-budget-bytes`, and a same-folder
`--checkpoint` directory. Omitting the budget options retains the existing unlimited
single-file behavior.
Use `--viewing-optimizer adaptive|qpdf|pymupdf` to make the same choice from the
command line. Parallel candidate generation applies only to `adaptive`.
These worker controls apply to thorough mode. Direct mode uses its single adaptive
chain with up to two verification workers and rejects parallel candidates, explicit
worker counts or PyMuPDF. An explicit qpdf choice selects compression-only mode.

For a Direct copy, drop one PDF onto **Optimize Viewing PDF.cmd**. The launcher
uses the setup environment by default. Set `PDF_PYTHON` to select another
installed interpreter with the required packages.

Thorough viewing-copy mode:

- Preserves stroke coordinates, widths, curves, dots and loops. It does not simplify or rasterize handwriting.
- Retains visible text, OCR/search text, image data, bookmarks, named destinations, links, attachments and protected interactive objects.
- May convert eligible static BOOX handwriting annotations to ordinary vector content. Those strokes are no longer individually editable as annotations in the viewing copy.
- Rejects encrypted or signed inputs, including empty signature fields.
- Uses a disposable browser profile. It does not change your browser preferences.

Run one document at a time. Large BOOX documents can take substantial time and memory because every candidate is checked before publication.

## Other modes

```powershell
python optimize_pdf.py input.pdf output.optimized.pdf
python optimize_pdf.py input.pdf output.inlined.pdf --inline-handwriting
python optimize_pdf.py input.pdf output.fast-vector.pdf --fast-handwriting
python optimize_pdf.py input.pdf output.no-ocr.pdf --remove-invisible-text
python optimize_pdf.py input.pdf output.compact.pdf --compact-structure
```

Default and inlining modes require identical tested pixels. `--fast-handwriting` permits its legacy edge-shading tolerance and has weaker acceptance checks than viewing-copy mode. `--remove-invisible-text` explicitly discards verified invisible OCR blocks, losing their search/copy text. It is never enabled automatically. Existing Python callers can continue to use `optimize_pdf.optimize(...)`.

The batch controller snapshots each reviewed source hash and passes it through the
additive `--expected-source-sha256` viewing-copy option. The optimizer checks that
identity at startup and again before publishing any copy or report. Existing CLI
and Python callers that omit the constraint keep their current behavior.
Checkpoint entries bind the source, candidate bytes, maintained code, tool and
renderer versions, and stage context. Incomplete or corrupt entries are ignored.

## Thorough viewing-copy verification with `--verify`

Viewing-copy candidates are checked against raw navigation structures and drawing/resource signatures, then rendered at 144 DPI in PDFium. Source signatures and lossless source renders are reused within the invocation; page comparisons use the selected spawned workers and remain fail-closed. Final candidates also undergo all-page PDF.js comparison with persistent verification-only workers, high-resolution and print samples, and browser interaction checks. All verification workers stop before fresh sequential benchmarks, browser checks, and publication. Exact transformations require identical tested pixels. Edge-changing transformations must preserve geometry and meet a strict one-pixel edge-band limit. The legacy modes have the different checks described above and in the mode reference.

The benchmark measures preparation, cold rendering and cached drawing separately in fresh processes. Operator preparation is recorded once per page/version; the selection-driving render pass retains three alternating runs and extends to five when noisy. A **faster** classification requires at least 10% less aggregate median cold-render CPU and no significant sampled latency regression. A smaller exact copy can qualify without any speedup, provided CPU stays within 5% of the original and sampled latency checks pass. It is published as a **storage-only** optimized PDF after all preservation and final acceptance checks pass. Reports include individual runs, variability and rejected candidates.

These production selection measurements use the installed PDF.js harness. The
separate comparison runner measures Firefox's bundled viewer; its findings do
not replace production acceptance rules.

See [design and acceptance rules](docs/design.md), [test instructions](docs/testing.md), [validation results and limitations](docs/validation.md), and the [complete mode reference](README.txt).

## Develop and package

For local comparisons with other optimizers, see [comparison setup and limitations](docs/comparison.md).
For an unattended local experiment comparing optimizer runtime, PDF drawing cost
and bounded point-reduction candidates, see [the overnight benchmark](docs/overnight-benchmark.md).
It records a hypothesis for each treatment and keeps altered handwriting pending
review; it does not change ordinary viewing-copy acceptance.
The research runner also offers explicit `joined-rdp` recipes for supported
BOOX segment chains; use `--recipes` for a focused experiment. These are separate
from the exact Direct/Thorough modes.
The separate comparison CLI records preservation, foreground changes and native
Firefox timings (or explicit instrumentation failure), without changing production
acceptance rules. Start with `comparison-tools.example.json` and a fresh ignored output folder.

For Codex, open the Git checkout as a local project. Its root `AGENTS.md` contains
the preservation requirements and source map. See the
[Codex project guide](https://learn.chatgpt.com/docs/projects?surface=app) for the
folder controls.

Run the development, test and packaging commands from a Git checkout. The
extracted ZIP contains the runtime and user guides. Set up a private environment
from the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
npm ci
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
.\.venv\Scripts\python.exe tools/build_release.py --output dist/RELEASE_NAME
```

Install `requirements-comparison.txt` in the same environment to include the calibration tests.

Choose a release directory that does not already exist. The repository root is the maintained implementation. The packaging script copies those same files into a ZIP and a Codex skill, then compares their bytes. Generated releases go under `dist/` and are not committed. No duplicate implementation is maintained inside the skill source directory. `.venv/`, `node_modules/` and local test results are also excluded from Git. Codex uses your existing model and permission settings; this project does not override them.

Tests cannot guarantee identical behavior in every viewer, zoom level or interactive state. Scripted/XFA forms are outside the viewing-copy acceptance harness, and external action targets are compared without opening them. Keep originals as the reference and editable copies.
