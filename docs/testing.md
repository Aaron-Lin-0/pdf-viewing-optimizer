# Testing

This is the current verification guide. Development priorities and milestone
exit criteria live in the [roadmap](roadmap.md#current-work-queue).
Comparison-specific dependencies, calibration and native-viewer smoke coverage
are documented in [comparison.md](comparison.md#validation).

Run these commands from a Git checkout. Create the project environment with the
[development setup](../README.md#develop-and-package) before running tests. The
tests generate their own PDFs and include separate opt-in private-input checks.
Install `requirements-comparison.txt` to run the calibration tests. Discovery
skips them when NumPy, SciPy or scikit-image is unavailable.

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
```

`ruff.toml` limits linting to definite errors and likely bugs; it does not enforce a code style.

The unit/regression suite covers geometry, navigation mutations, annotation conversion, shared resources, transparency, malformed references, output collisions, interrupted writes, signatures, dependency failures, memory ownership and candidate selection. One test decodes a JPEG2000 image and checks its colored pixels, preventing two blank renderings from passing as equivalent.

`test_bitmap_study.py` separately covers the opt-in bitmap contract: fitted/rotated
pages, fractional physical page sizes, image payloads, retained attachments and
local bookmarks, rejected bookmark chains, search, annotations, encryption and
signature fields, source identity, output collisions, interrupted publication,
per-page and cumulative image limits, reported progress and recovery settings.
The CLI regression requires qpdf-clean input with a missing XObject on the page
and in a nested Form to fail before publication. Exact compatibility runners do not qualify this lossy mode.
Generated malformed-xref controls require a complete graph proof before repair;
unrecognized warnings and failed graph proofs cannot publish. A Letter/300-DPI
control checks tiny dots, minus/fraction bars, superscripts and loops, with a
deliberately deleted-dot counterpart that must differ.
Human small-mark review and matched-scale viewing measurements remain separate
local evidence; image checks cannot certify handwritten mathematical meaning.

`test_bitmap_render.py` compares native row conversion with Pillow on padded
gray and color data, checks process limits and exercises rejection and cleanup
in parallel jobs. Set `PDF_RUST_NAV_LIBRARY` to the library built with
`flpdf-pack` to include the native tests. The generated nine-page control
compares decoded pixels, page order, placement, metadata, text flattening
and handwriting between a verified serial copy and a parallel Rust-assisted
copy.

For the optional research-only GPU conversion check, set `PDF_TEST_CUDA=1`
and run unittest discovery on `test_cuda_pixels.py` using Windows, an NVIDIA
driver and a CUDA toolkit with NVRTC in `CUDA_PATH/bin/x64`. The test checks
padded rows, one changed color sample, subsequent grayscale output, launch
bounds and cleanup. The app does not import CUDA or require an NVIDIA GPU.

## Bitmap study copy release acceptance

Complete the hardening checks in the [current work queue](roadmap.md#current-work-queue)
before qualifying the isolated bitmap package. Run the release checks against the
proposed shipping source. The [bitmap contract](design.md#experimental-bitmap-study-contract-bitmap-study-2)
defines the supported subset. For the native Windows pass, extract to a short
path and launch `Create Viewing Copies.cmd`. Use two fresh supported generated
PDFs, including a BOOX handwriting appearance, and one with an interactive
annotation that preflight must reject. Confirm the progress bar animates during
setup and file checks. On Bitmap review it should also show the number of
drawing pages checked once processing reaches the page walk.

1. Review **Source** paper at **450 DPI**. Check the paths, settings, declared
   feature losses and rejected input. Cancel and confirm zero output artifacts.
2. Review again and run. Confirm the settings stay locked during planning and
   processing and the two supported jobs finish sequentially. Check each PDF,
   JSON and Markdown set, declared paper dimensions, DPI and source/output hashes.
3. Repeat with **Letter** and **A5** at **300 DPI** and verify the previous outputs remain
   intact. Keep the source revisions and local evidence under ignored
   `audit-output/`.
4. Review the saved equation-sheet pair at study and print scale, including
   decimals, signs, superscripts and fraction bars. Run the all-page and detail
   checks on an independently authorized supported holdout. If claiming a viewing
   gain for the release build, time that build at matched content scale.
5. Run CI on the isolated shipping changes and verify the package and extracted
   runtime against the same source. Record deferred native or holdout checks as
   pending until completed.

For **Flatten text**, confirm that a font-bearing generated PDF is rejected with
the box clear and that review discloses loss of search, selection, copying and
OCR when checked. Verify glyph pixels at the requested resolution, absent output
text and unchanged source hashes. Check that flat and nested whole-page bookmarks
retain their hierarchy and page targets on PDFs from different exporters.
Unresolved fonts, positional bookmarks and active annotations must still fail review.

## General batch and release checks

The first-run smoke launches the Windows package with Python but without its
packages, and expects setup instructions. After setup, switch to Thorough with
an unavailable browser and verify the setup status and Direct fallback. Review
an oversized Original size / 600 DPI bitmap and confirm the dialog offers only
Back to settings when every job is blocked. Run a Direct batch that produces
a PDF and a reports-only result. Check both filenames and reasons. Use Open PDF
to open the saved copy, and exercise Open folder and Open report.

The Windows batch tests additionally cover duplicate/reordered selections, complete
output-set collisions, preflight and launch rejection, source mutation, output races,
zero-launch cancellation, process-start failure, sequential failure isolation,
report/hash validation, reports-only results and stop/close boundaries. Before a
release, select at least two fresh generated fixtures with the picker and repeat
by dropping files into the window. Exercise the Explorer-to-launcher selection
path as well. For each flow,
confirm the displayed source-to-output mappings and verify both terminal
results and adjacent report sets.

For release acceptance, extract the ZIP into a clean folder and run
`Setup Dependencies.cmd`. Verify that it creates `.venv`, installs `requirements.txt`
and the lockfile packages, that every launcher prefers `.venv`, and that missing or
old Python/Node versions stop with an actionable message. Simulate npm returning
success without installing packages and confirm that setup reports a failure.
Browser installation stays
explicit; setup must not download or change a browser profile.

The P12 native smoke uses keyboard shortcuts to open the setup report and system
picker, selects the fresh matrix and interaction fixtures together, uses Alt+R to
review every long source/output mapping in the scrollable dialog, and starts them
sequentially.
Repeat the picker from a second folder and confirm both folders remain in the single
review; canceling a later picker must retain the earlier selection.
With files selected, change to Thorough, change the worker count, and use Alt+G to
toggle parallel candidate generation. Confirm the review shows both settings.
Use Back to settings, change them again, and confirm the same files and updated
settings appear in the next review. Move the main window and confirm the review
opens offset from its new position.
Verify one terminal result before the next launch, report/output hashes, an honest
reports-only result when appropriate, and isolated-browser acceptance for any
published copy. Resize the main and review windows to their minimum sizes and confirm
that paths wrap or scroll without hiding controls.
For progress, assert that a reviewed two-file batch begins at 0/2, advances the bar
on stage and verification events, and advances the exact count to 1/2 after the
first terminal result (including failure or skip). The approximate bar reaches
100% and the count reaches 2/2 after the second terminal result.

For **Inspect PDF**, verify that opening the file animates the bar and that a
multi-page scan advances the overall percentage with the current page and elapsed
time shown separately. The bar reaches 100% when the report appears. Check that
the report matches the drawing summary from full characterization and that the
source and its folder contents remain intact. For a large line-width inventory,
check that the log shows a short preview with the full distinct count and that
the report completes. Close the window during an
inspection and confirm its worker exits and the source stays intact. For
Thorough, verify that final acceptance identifies the PDF.js pages, print and
detail, and browser navigation checks as they start.

Select **Review inspected PDF** and confirm that review shows the inspection
summary and only the inspected file. Back to settings should leave pending batch
selections intact. A changed source requires a fresh inspection to use its report.

Checkpoint tests run the same generated source twice through one explicit checkpoint
and assert that completed generation, preservation and timing do not execute again.
The evidence-cache tests change every identity field, corrupt and remove completion
markers, and verify one immutable entry per exact context. Batch tests reconstruct a
terminal job only from hash-validated reports, resume an incomplete job at the same
reviewed output, and keep timeout and disk-budget results distinct. Final browser
acceptance and publication remain uncached by construction and by interrupted-write
tests.

P15 follow-up regressions additionally cover newest-first incremental xref-stream
trailer precedence (including mixed classic/stream revisions), direct signature
widgets and signed parent dictionaries, stop/close preservation of timeout and
disk-budget retry records, and Alt+S during blocked batch planning. The signature
fixture must be direct inside `/Annots`; making it an indirect writer object exercises
the separate inventory scan instead. Retry tests must confirm the saved status and
the exact output/checkpoint paths after reselection, not only the displayed skipped
state. The GUI shortcut test must invoke the root binding while setup is disabled
and then prove the original review callback occurs exactly once.

Browser destination waits may correct delayed post-navigation reflow only after the
requested target has already been observed. `/XYZ` correction uses PDF.js's viewport
conversion and is bounded to two attempts; final acceptance still requires rendered
canvas/text/annotation layers, a visible target, 100 ms stable viewport and exact
source/candidate navigation evidence. The generated interaction fixture exercises
this path with a page-2 link that changes zoom to 150%.

Verification-worker tests compare identical acceptance evidence with one and two
spawned PDFium workers, assert one source render/signature per setting across
candidates, exercise ordered persistent PDF.js results and missing-result failure,
and cover worker-count propagation plus unavailable resource detection. The generated
matrix and interaction fixtures remain the cross-renderer check. Before timing or
browser acceptance, assert the verification pools have shut down; never overlap
these phases when collecting performance evidence.
Parallel-generation tests must prove every independent base candidate is submitted
before results are collected, the reviewed worker cap reaches the child command, and
sequential mode remains the default. Packing and all acceptance phases stay ordered.

## Generated compatibility matrix

Direct optimization has a separate qualification runner. Runtime direct jobs
verify preservation in PDFium/PDF.js, without speed benchmarks. These additional
development checks cover all generated high-resolution/print pages and browser
interactions (the browser step requires normal native browser startup):

```powershell
.\.venv\Scripts\python.exe tests/run_quick_compatibility.py fixtures --output audit-output/QUICK_NEW_NAME
.\.venv\Scripts\python.exe tests/run_quick_compatibility.py render --output audit-output/QUICK_NEW_NAME
.\.venv\Scripts\python.exe tests/run_quick_compatibility.py browser --output audit-output/QUICK_NEW_NAME
```

Fixture creation requires a fresh directory; later steps refuse to replace their
reports. The quick regression suite also mutates exact stream/image/font/text
data, hit areas, annotations, bookmarks, metadata, layers, attachments, private
entries, decimal precision and shared identities. It checks all PNG row filters,
unreferenced payload preservation, warning/incremental/signature rejection,
decoder limits, source races, exclusive publication/rollback and profile recovery.
The direct regression cases prove useful inlining/cleanup survives, no benchmark
or tournament runs, packing failure retains a verified intermediate, transform
errors prevent publication and thirty seconds is not a gate. Direct dependency
tests require renderer probes but no browser or PyMuPDF. The explicit qpdf-only
lane still runs without renderers. The GUI defaults to Direct optimization,
disables thorough-only controls and rechecks setup when changing mode.
The metadata regression checks that indirect Info values and aliases shared
with the catalog survive the published Direct copy, including distinct objects
that carry identical values.
The NeoPdf regression verifies review disclosure, strict compression-only
rejection, current-revision graph proof, all-page checks against the original,
and recovery bound to the preparation proof. Unfamiliar warnings and signatures
block processing, and the source hash stays unchanged.
The Fast Web View regression runs a clean linearized PDF through Direct review,
publication and batch recovery. A stale file length or mismatched qpdf/pypdf
active index blocks preparation. Compression-only and Bitmap keep their
existing review policies for these inputs.
The two-stream Fast Web View fixture also runs with a deliberately incorrect
first-page extent hint. It verifies the complete graph and original-source
appearance through publication. A stale file length and unrelated source
warning both block preparation.
The appended-save regressions cover a replaced stream, a freed object, an empty
update table, a corrupt chain and a mixed table/stream index. They check active
binding agreement, retained orphan carrier payloads, a missing BOOX ink layer
alongside a valid hidden layer, and an unresolved tagged link during review.
The layer fixture checks qpdf's object-specific warning counts for absent
bindings at −1 and 0. An extra missing reference in the same annotation still
blocks the snapshot. The zero-offset fixture checks the single-byte index edit,
tag-tree preservation, all-page acceptance and hash-bound recovery. A live tagged
reference, a reference from an orphan object, or an alternate object definition
blocks the repair during review.
The appended zero-offset fixture verifies the latest of three classic revisions
and refuses a hidden alternate definition from the base revision. The object
line-offset fixture accepts a single leading line ending at an immediate
matching header and refuses an offset that requires searching. Both successful
fixtures compare the final copy against the original.
The Direct layer fixtures cover both a packed snapshot selected without a
redundant rebuild and a document with supported Form calls that keeps exact
inlining. Both compare the saved copy with the original.
The writer-allocation regression verifies the source binding independently by
rechecking the original index and exercising the full candidate path. An
independent index disagreement blocks publication.
The Direct revision regression replaces the source at its original path,
inserts a page, and edits another page. Only the shifted unchanged page reuses
its 144-DPI PDFium comparison. Altering prior reports disables reuse, and every
page still receives fresh PDF.js verification.

Use the same fresh fixture directory for both Thorough qualification steps.

```powershell
$thoroughFixtures = 'audit-output/THOROUGH_NEW_NAME'
.\.venv\Scripts\python.exe tests/run_compatibility.py fixtures --output $thoroughFixtures
$env:PDF_BROWSER = 'C:\Program Files\Mozilla Firefox\firefox.exe'
.\.venv\Scripts\python.exe tests/run_compatibility.py browser --output $thoroughFixtures
```

Results go into ignored `audit-output/`. Fixture generation refuses to overwrite an existing matrix. Use `--output` with another folder to repeat it. The browser step reads the fixtures in that folder and starts only disposable browser profiles.

The 27-page matrix includes RGB/grayscale/CMYK JPEG, JPEG2000, Flate RGB/grayscale/1-bit, CCITT Group 4, indexed color, ICC color, soft/stencil/color-key masks, predictors, inline images, mixed vector/raster/OCR, rotation/cropping/UserUnit, transparency, shading, tiling patterns, transformed/clipped Forms, standard/Type3/embedded TrueType/CID fonts, shared resources and a blank page. Every page has a bookmark; named targets, labels and an attachment are also present.

The thorough fixture runner also generates a four-page mixed-transparency PDF
with opaque handwriting, an unrelated transparency group, and a Form shared by
safe and inherited-alpha callers. Its batching report records changed/skipped
Forms and segment counts. All-page PDFium/PDF.js, high-resolution, print, detail
and browser checks preserve the same gates. Browser qualification probes the
source once and compares a fresh candidate trace with that invocation-local trace.

A separate three-page fixture covers internal-link zoom, comments, editable/read-only/hidden fields, checkboxes, radio buttons, choices and a layer that changes only page three. Browser assertions check actual state changes, including opening a comment and switching the layer on/off.

To exercise the complete selection and publication pipeline on the generated matrix:

```powershell
.\.venv\Scripts\python.exe optimize_pdf.py (Join-Path $thoroughFixtures 'matrix.pdf') (Join-Path $thoroughFixtures 'matrix.viewing.pdf') --viewing-copy --verify
```

A reports-only **no improvement** outcome is valid. Never force publication when the checks reject all candidates.

Selective static-ink research tests use a generated multi-page file with
passing groups, a PDFium rejection and a PDF.js rejection. They reopen the
assembled copy to verify the restored annotation arrays, retained group order
and rendered equality. Additional tests cover all-page rejection, renderer
errors and trial-file cleanup. The research runner and final gate are in the
[Direct plan](quick-lossless-plan.md#existing-boox-pdf-storage-qualification-p19).

`test_vector_study_placement.py` checks the separate research placement bound
using an exact rational calculation over all four transformed child Form corners.
The generated operands cover rotation, shear, off-origin fractional coordinates,
page units and bounds that collapse in binary32. The verifier measures movement
in physical PDF points. Appearance, clips, paint order and retained content still
need their own checks on the saved candidate.

Bounded static-ink research also tests a generated fractional placement through
the saved and packed candidate. The test keeps a selected stroke native and checks
that it and the image and missing-appearance barriers split the remaining runs.
A changed outer clip fails the source-derived envelope check. The exact verifier
rejects the bounded manifest. Whole-document appearance and timing are separate
research checks described in the [roadmap](roadmap.md#vector-study-research-protocol).

## Planned approximate-handwriting procedure

The ordered implementation and testing procedure is maintained in
[roadmap P16](roadmap.md#p16-approximate-handwriting-research-and-conditional-product-option),
including the legacy transparency repair, experiment/baseline manifest, tiny-writing
and deliberately damaged controls, independently bounded point reduction, local
review, native-viewer performance gates and conditional curve/product work.
It is planned research, not an implemented option or a change to exact acceptance.
The compatibility commands above test today's exact/direct behavior; they do not
qualify a future simplifier. P16 requires its own calibrated generated fixtures and
versioned quality policy while reusing the existing function/resource checks.

Generate calibration controls in a fresh or empty directory with
`python tools/calibration_controls.py --generate-fixtures audit-output/NEW_CALIBRATION`.
The damaged controls share the reference layout. The tests check the expected
defect for each pair and require identical pixels for the zero-tolerance control.

Research chain tests in `test_overnight.py` additionally cover packed-object
storage staging, exact decimal metadata cloning, logical orphan retention,
source-run partitions, same-width endpoint continuity, gaps, dots, repeated
loop vertices and inherited transparency. `joined-rdp-0` is a separate chaining
control with possible raster edge changes; it is not the unchanged-path
zero-tolerance control. None of these tests certifies arbitrary handwriting
meaning or replaces review of changed pages and protected detail crops.
When running `tools/experiment_manifest.py`, an optional `--exact-baseline` PDF
must have its adjacent production JSON report. The manifest checks exact
preservation evidence and both PDF hashes before accepting it as the comparator.

For recognition/retypesetting research, use
[roadmap P17](roadmap.md#p17-notes-to-latex-study-copy-research). Its generated
prose/math/diagram references, compile-success-but-wrong-content controls,
source-region review and portable `.tex` rebuild checks are separate from P16's
bounded geometry tests. Exact pixel comparisons and equal page numbers cannot
certify a reflowed study copy. No handwriting recognizer or LaTeX mode is currently
qualified by the existing compatibility commands.

## Real documents and timing

The separate [overnight research runner](overnight-benchmark.md) has generated
saved-PDF regression coverage in `tests/test_overnight.py` and a small end-to-end
check via `tools/benchmark_overnight.py --smoke --skip-native --output audit-output/NEW_OVERNIGHT_SMOKE`.
These check prototype operation and independent path bounds, not actual-note
quality or P16-D/E qualification. Run the full suite after executable changes.

Run one document at a time. For direct mode add `--viewing-profile quick`; keep its reports with transformation counts, preservation coverage, hashes and descriptive stage elapsed times. Compare size savings against prior selected outputs. Thirty seconds is not a pass/fail criterion. The source is never rewritten.

The remaining timing guidance applies to thorough mode, whose reports also include candidate decisions and raw rendering-speed measurements.

Confirm that bundled qpdf appears as `qpdf-flate`, either measured or explicitly
rejected in the report. `PDF_QPDF` may select another executable. It receives the same
all-page and final renderer/browser checks as repository-generated candidates.

Compare medians and variability using the same machine, dependency versions, annotation settings and page samples. Do not benchmark alongside other renderers or heavy tests. Operator preparation, cold rendering, cached drawing and browser page sequences are different measurements. Avoid adding their timings or describing a smaller file as faster without a measured result.

The private corpus results are summarized in [validation.md](validation.md). Personal PDFs and raw local paths are deliberately excluded from the repository. The original corpus cannot be reconstructed from this checkout.


### Optional BOOX notebook preflight

Adapter regressions use generated fixtures. Set `PDF_NOTE_TEST_INPUT` to an explicitly
selected local `.note` file to enable the private preflight smoke test; unset means
an explicit skip, and an invalid supplied path fails. Keep private paths out of commits.
The archive limits remain 50,000 entries and 500 MiB cumulative expanded data;
larger notebooks are unsupported under these bounds. These are inspection limits,
not target PDF sizes. The optional disk budget controls temporary working storage.


### Pinned renderer for generated adapter tests

The full Python suite includes real generated `.note` conversions. Build the
pinned renderer using `tools/build_boox_renderer.py` and set `BOOX_NOTES_RENDERER`
to its output before running those tests. GitHub Actions performs the same build.
The public source pin, patch, source hashes and MIT notice are under
`vendor/boox-renderer/`. Prebuilt executables and build workspaces stay local.

## Notebook regression checks

Use the development environment plus requirements-notebook.txt, Pandoc, XeLaTeX and the theme fonts. Run these commands from the repository root with a Windows desktop available.

~~~powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_viewing_copy_gui.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*notebook*.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_ocria_benchmark.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
~~~

The Windows polish pass ran 50 picker tests (49 passed, one skipped). Full discovery after the cancellation change ran 548 tests (515 passed, 33 skipped). The final glyph, segmentation and GPU-wait changes were covered separately by the focused rerun of 55 notebook tests and 13 OCRia benchmark-module tests, all passing. The dialog test uses a synthetic bundle, mocked file selection and file associations, real worker processes, Pandoc and XeLaTeX. OCRia tests simulate inference. No private PDFs or live inference are required.

The offline boundary fixture used a single generated scan, two tall diagrams, a wide plot and long captions. For the before/after comparison the same input SHA-256 and figure IDs p1-f1 through p1-f3 were retained. The counts below include front matter. There were zero overfull warnings in each run.

| Theme and layout | Display equations | Before | After |
| --- | ---: | ---: | ---: |
| times-academic, bounded | 9 | 4 | 4 |
| times-academic, proportional | 12 | 3 | 3 |
| times-academic, proportional, two columns | 12 | 2 | 2 |
| none, proportional | 12 | 5 | 5 |

The bounded case left a heading on page 2 before the fix. Visual inspection confirmed it moved to page 3 with the first figure. Zero warnings alone missed the defect. The styled template now respects the no-break state after headings and source markers and avoids page reservations inside a minipage. Native typography is unchanged. This does not establish OCR accuracy or guarantee that arbitrarily long captions fit a page.

A Windows active-export smoke requested cancellation while staging assets. The original asynchronous interrupt could leave a locked temporary PNG. Cooperative checks between operations returned 130 and left no staged files or published bundle. The regression simulates cancellation during a file write. A separate Digital smoke re-extracted the equation page of the synthetic times-academic output. Rendering mathematical italic Latin through TeX reduced missing-glyph warnings from 36 to zero. The raw extraction still split equations into headings. The affected source page now carries a review flag. Do not infer correct mathematical layout from glyph coverage.

For a later authorized GPU smoke, select one representative PDF. Use the [OCRia plan and export commands](notebooks.md#run-examples) with a short range. Check one-page and multi-page automatic slots, cancel after a checkpoint, wait for the owned server to exit, then rerun with the same range and profile. Confirm checkpoint reuse, compare the original hash and review each transcription, equation, crop and caption against the source. Keep private evidence out of Git.

### Accuracy and review tests

Run the generated checks without a model or handwritten training samples.

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_notebook_accuracy.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_notebook_score.py'
~~~

The fixture injects a sign reversal, a missing exponent, a subscript change and a duplicate expression. The expected reference counts distinguish each mutation. The native review test edits a synthetic draft, writes an exclusive decision file and checks the source report is unchanged. The separate render test withholds a numeric table and verifies the reviewed correction in a new bundle. The regional test substitutes a deterministic reader for OCRia, checks which end of the page each band saw, repeats the run without more requests and invalidates the readings on a changed draft. These are software tests. They do not measure performance on real handwriting.

For an independent benchmark, select representative pages before looking at OCR output. Have a human transcribe the source regions in isolation. Mark genuinely ambiguous regions separately, record the number excluded and freeze the reference file before comparing runs. A local file can contain exact checks like these, replacing the placeholder with the SHA-256 of that reference PDF.

~~~json
{
  "_source_sha256": "<source digest>",
  "1": [
    {"label": "energy", "expected": ["E=mc^2"], "wrong": ["E=mc"]},
    {"label": "speed", "expected": ["v_1=x-y"], "wrong": ["v_1=x+y", "v_2=x-y"]}
  ]
}
~~~

~~~powershell
.\.venv\Scripts\python.exe -m notebook_export.localvault_notebook_score exports/draft/review.json --checks references.json --output scores-draft.json
~~~

Compare strict hits, allowed variants, known wrong and missed expressions on the same held-out references. Report separately how many pages were withheld, how many corrections were human edits and how many diagrams were missing or mislabeled. The scorer identifies withheld draft rows as such. An accepted draft is not independent evidence. For reviewer calibration, label injected errors and untouched controls independently, then count missed defects and false alarms. Do not report an accuracy percentage for a handful of selected examples or assume a regional disagreement identifies which version is correct.

### Engineering checks and full-page references

Run the focused geometry, symbolic and UI checks in a configured notebook environment. The tests build synthetic inputs and use simulated server responses.

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_engineering_math.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_notebook_evidence.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_notebook_accuracy.py'
~~~

For character and formula comparisons, make a reference file independently of the model. Include complete Markdown for each scored page, including dollar-delimited equations, and classify the prose as printed, handwritten or mixed. Consequential-error labels must be independently adjudicated for that draft. Exclude ambiguous pages explicitly.

~~~json
{
  "source_sha256": "<digest of reference PDF>",
  "independently_reviewed": true,
  "pages": {
    "1": {"kind": "handwritten", "markdown": "Speed $v_1=x-y$", "consequential_error": true},
    "2": {"exclude": "unreadable"}
  }
}
~~~

~~~powershell
.\.venv\Scripts\python.exe tools/score_notebook_fidelity.py exports/draft/review.json references.json --output fidelity.json
~~~

This scores raw drafts including withheld pages. Character rates use normalized prose with math, image markers and tables removed. Equation recall counts exact normalized occurrences, with order edits reported separately. Math edit rates count tokens and expression separators. Page-level flag recall is a coarse detection measure. A flag about a different problem on the same page can still count as a hit. Missing denominators yield null metrics. Human assessment is still required for captions, table data, clipped diagrams, ambiguity, cancellations and reading order. The development targets are not measured accuracy claims.

#### Grader schema v3 and additive clarity metrics

`tools/score_notebook_fidelity.py` emits `"schema_version": 3` (with `compatibility.previous_schema_version: 2` and `compatibility.additive_clarity_metrics`). Existing legacy fields remain unchanged for backward compatibility, while the additive fields prevent ambiguous interpretation when inputs contain unsupported tables, missing figure IDs, untyped warnings or reduced rational fractions:

| Metric group | Keys | Meaning |
| --- | --- | --- |
| Scorable tables | `scorable_table_recall`, `scorable_table_precision`, `scorable_ordered_table_recall`, `unscorable_table_count`, `unscorable_table_pages` | Excludes HTML tables with unsupported structure (`colspan`/`rowspan`, nested, unclosed or unknown tags). Legacy `table_recall` is retained unchanged and must be gated on `table_evaluation.status` and `unscorable_table_count`. |
| Figure IDs | `figure_id_recall`, `figure_id_precision`, `missing_figure_ids`, `extra_figure_ids`, `figure_id_mismatch_pages`, per-page `figure_id_status` (`"exact"`, `"mismatch"`, `"not_checked"`) | Reports figure-ID completeness orthogonally; figure-ID mismatches do not downgrade `axes.source_fidelity`. |
| Strict object flags | `strict_object_flag_recall`, `strict_object_flag_precision`, `strict_object_flag_f1`, `object_flag_untyped_category_warnings` | Requires an explicit matching warning category whenever the reference error specifies one. Legacy `object_flag_*` metrics remain unchanged. |
| Reduced rational fractions | Per-expression `source_fidelity`, `math_equivalence` | Pure bounded integer fractions that reduce to the same rational value (for example, `\frac{2}{4}` vs `\frac{1}{2}`, or `2/4` vs `1/2`) do not trigger `denominator_grouping_error` or `math_equivalence: "not_equiv"`; they remain `math_equivalence: "unknown"` and `source_fidelity: "error"` (never `exact_literal`). |

Illustrative excerpt (synthetic output shape, not a measured accuracy result):

~~~json
{
  "schema_version": 3,
  "compatibility": { "previous_schema_version": 2 },
  "scorable_table_recall": 0.0,
  "unscorable_table_count": 1,
  "unscorable_table_pages": 1,
  "missing_figure_ids": 1,
  "strict_object_flag_recall": 0.0,
  "object_flag_untyped_category_warnings": 1
}
~~~

`tools/score_notebook_fidelity.py` refuses to overwrite an existing `--output` path. These deterministic scoring rules are software evaluation checks, not accuracy claims for real handwriting.

### Repeating the notebook timing experiment

Use frozen builds, the same runtime, GPU guards, source bytes, page order, model/profile, typography and review rules. The benchmark tools need psutil. Allow one live process tree at a time. Use fresh private destinations. Do not benchmark during an unrelated comparison.

~~~powershell
.\.venv\Scripts\python.exe tools/benchmark_notebook.py $source --pages $selection --build $baselineBuild --output $baseline --pairs 2
.\.venv\Scripts\python.exe tools/benchmark_notebook.py $source --pages $selection --build $candidateBuild --output $candidate --pairs 2
.\.venv\Scripts\python.exe tools/compare_notebook_trials.py $baseline $candidate $comparison
.\.venv\Scripts\python.exe tools/replay_notebook_trials.py $source $baseline $candidate $candidateBuild $replays
~~~

Cold means a new notebook cache and a new process. It does not mean a reboot or flushed filesystem cache. Warm starts a new process, retains model identity checks and requires zero new model requests. The paired replay additionally freezes the exact baseline OCR readings. The driver records durable stage events, model timings, process I/O, memory samples and GPU observations. The wall timer includes process startup, model and source checks, inference or reuse, all notebook generation and publication. The independent evidence comparison after the process exits is outside the timer. Stage durations are inclusive. Concurrent decode and prefill durations must not be added to wall time. Process I/O and page faults are sampled proxies, not physical SSD writes or hard page faults. Checkpoint data are private. Place a file named cancel in a run root to request a cooperative stop.

Two Windows five-page trials per arm showed that repeated image embedding during contents convergence was avoidable. With the matching TeX driver the implementation emits XDV until contents and references converge, then invokes the lossless PDF driver once. The competing builds used the same checker for timing. Source layers can be reused after verifying the source and snapshot digests, generator version, geometry inputs and stored file hashes. A missing or invalid entry is regenerated. Cached output PDFs are never substituted for an export.

| Measurement | Original | Updated |
| --- | ---: | ---: |
| Fresh OCR, seconds | 241.24 / 238.38 | 192.09 / 189.03 |
| Own warm cache, seconds | 78.66 / 78.89 | 25.90 / 25.95 |
| Identical OCR replay, seconds | 78.66 / 78.89 | 25.77 / 26.32 |
| Mean cold compilation, seconds | 44.71 | 7.57 |
| Mean cold regional pass, seconds | 84.61 | 81.21 |
| Mean cold focused pass, seconds | 25.80 | 20.78 |

The live drafts varied across runs even before optimization. Report the observed 1.26× cold wall ratio as a timing observation only. Both fixed-reading comparisons matched raw transcripts, formula records, coverage, figures and captions, TeX, Markdown, all output page renders at 108 DPI, and the contents of 113 and 112 evidence files respectively. The corresponding median ratio was 3.02×. These are two pairs on one difficult sample. The later UI and reporting changes were checked separately. No general throughput bound or accuracy percentage follows from them.

Model work still dominates cold runs. The candidate's two-slot whole-page pass averaged 49.8 seconds. Further concurrency can alter decoding, consume more memory and complicate retry behavior. Avoid dropping crop passes, reducing resolution, relaxing checks or presenting a cached run as a fresh speedup. More representative independent references are needed before changing recognition behavior. Keep test results and trial logs private.

### Release gate for unseen source pages

Before viewing any draft, freeze the input digest, source positions and reference crops, expected complete expressions, any known ambiguities and a separate inventory of material content. Identify prior exposure, including pages in pre-existing caches. Report previously processed pages as regression evidence separately. Freeze the scorer and avoid adding variants after reading the draft. A complete-expression miss can include casing, boxing or multiple equations grouped into one display. Inspect material errors separately.

Test one live local run through the GUI, interrupt after a completed page, and verify server cleanup and reuse of every valid checkpoint. Rebuild the same readings offline before and after any fixes. Check raw hashes, identifiers and captions, displayed coordinates, output anchors and original-page fallbacks. Compare widened raster crops against the original displayed pixels. Synthetic tests cover manual, vector and ambiguous exclusions, narrow and blank gaps, intervening prose, and scalar first and second partial derivative order and sign. A successful render with no compiler warnings does not clear the fidelity gate. Require independent adjudication on new pages before unattended use.

For offline figure validation, compare the paired crops against the displayed source pixels, check intermediate handwriting on the shared view, and inspect the numbered caption with its image. Check the page source target and appendix return link in the rendered PDF. Report generated descriptions separately from OCR-transcribed source captions. For a stratified audit, freeze the random seed, prior exclusion set, sample membership, review targets and source hashes before reading raw OCR. Report materially wrong unflagged pages separately from warning burden. Do not extrapolate a document-level error rate or report a post-fix check on the same pages as a new holdout.
