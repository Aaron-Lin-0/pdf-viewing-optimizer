# Roadmap for verified PDF viewing copies

Make PDFs easier to read while preserving the content required by the selected
profile. Reduce rendering work where evidence shows a gain. Measure storage
savings separately.

- **Direct** is the default Windows workflow for verified exact viewing copies.
  It preserves supported content in a single optimization chain without timing
  routine jobs. See the [Direct plan](quick-lossless-plan.md).
- **Thorough** compares candidates and measures their rendering cost before
  selecting an output. Actual input structure guides candidate selection.
  See the [production acceptance rules](design.md).
- **Study copies** require explicit opt-in to their declared appearance and
  feature tradeoffs. The experimental bitmap profile fits eligible PDFs with
  finite-resolution pages. Vector study is research for cases where zoom detail
  or searchable text matters. See the [bitmap contract](design.md#experimental-bitmap-study-contract-bitmap-study-2).

## Current work queue

Follow this order for general improvement work. Record any blocked check and
continue with independent work in queue order. Update this section when evidence
or a user decision changes the next action. The numbered milestones below hold
the implementation plans and history. The [design](design.md) governs
production acceptance, and the [comparison guide](comparison.md) governs the
separate research runner.

**Independent opt-in notebook work.** [Study transcription](notebooks.md#engineering-checks) stays outside viewing-copy acceptance and beta counts. The local workflow includes bounded engineering checks, high-resolution regional and focused passes, graphic and ink coverage, separate evidence layers, equation previews, per-page decisions and optional local examples. Never enable personalization by default. The opt-in second model can agree with a wrong reading. Keep human review and source fallbacks. [Validation](testing.md#notebook-regression-checks) separates reference-based quality from rendering time. The [unseen-page release gate](testing.md#release-gate-for-unseen-source-pages) remains open. Partial derivative checks and context preservation caught real issues, but missing relations, grouping, unsupported notation and ambiguous crops still require human review. Prioritize independently adjudicated references and new held-out pages before expanding automated acceptance. Validate candidate performance changes against fixed readings before treating output differences as optimizations.

1. **Qualify the Windows beta.** Bitmap is the first choice for supported PDFs
   primarily read at normal zoom. Direct is the default when fidelity and
   interactive features must survive. Exercise setup, review, cancel, run and
   opening results from the exact package. Aim for a verified, usable copy on at
   least 90% of a representative sample of intended workloads, using one result
   per document and reporting safe refusals and no-benefit outcomes separately.
   Generated fixtures provide regression evidence. Record the actual sample and
   outcome counts before making a coverage claim.
   The [paired Windows beta sample](#paired-windows-beta-sample) records the
   current coverage result. Direct supports proven two-stream Fast Web View
   layouts, including a narrow set of hint warnings, and supported classic,
   stream-based and mixed appended saves. A separate index proof covers the
   writer-allocation warning on clean sources. The classic-table repairs added
   two verified Direct copies in the latest retest. Use Thorough as a baseline
   for applicable referrals.
   The [Windows package handoff](#windows-package-handoff) verified fresh setup,
   Unicode selection, cancellation, Direct completion, and the Explorer and
   Notepad actions. Complete the physical desktop drop and default PDF handler
   checks. The Windows drop-message regression covers Unicode paths and review.
   The frozen initial routing verified 19 of 24 course PDFs. Alternate routes
   produced verified copies for three more on those same inputs. A separate
   12-file holdout with Direct first and Thorough on eligible referrals
   verified every file. These samples clear the numerical screen with
   fallbacks. Keep the full corpus replay and native release checks open.
   Work through the [course-note compatibility repairs](#course-note-compatibility-repairs)
   to recover additional cases and show safe refusals earlier.
2. **Qualify bitmap savings and reading quality.** The generated
   hardening regressions cover missing drawing resources, compact Windows output
   paths, cumulative image limits and completed-page progress. Bitmap now accepts
   supported BOOX handwriting and standard Ink. Keep the generated appearance,
   missing-layer, interactive-annotation refusal and additional paper-size cases
   in qualification. The [BOOX Bitmap screen](#boox-bitmap-qualification) verifies
   A5 at 300 DPI on the dense holdout. The [paired Bitmap runs](#bitmap-drawing-and-snapshot-checks)
   identified snapshot preparation as the next bottleneck. The [flat classic
   snapshot](#flat-classic-bitmap-snapshots) and [Bitmap input
   checks](#bitmap-input-checks) reduced total time on that workload.
   The [Rust snapshot reader](#rust-bitmap-snapshot-reader) cut snapshot time
   roughly in half on the same workload. Confirm the gains and peak memory on
   an independent notebook before broadening the supported index layouts.
   [Parallel Bitmap rendering](#parallel-bitmap-rendering) reduced export
   time in three pairs on that notebook. [Reader memory and worker selection](#reader-memory-and-worker-selection)
   improved two additional pairs under memory pressure. [Native Bitmap input checks](#native-bitmap-input-checks)
   reduced source and snapshot time in three further pairs. [Rust index checks](#rust-index-checks)
   cut snapshot preparation time another 10.5% in the paired experiment.
   [Reader allocation costs](#reader-allocation-costs) now overlap the
   longer qpdf checks. [Snapshot scheduling](#snapshot-scheduling)
   reduced the remaining wait by starting syntax checks earlier and
   hashing independent files concurrently.
   [Completion scheduling and review reuse](#completion-scheduling-and-review-reuse)
   improved rendering and verified drawing checks. The next comparisons
   should include mixed-density color pages and a second independent
   notebook. Keep the three-page default for small parallel canvases.
   Repeat on an independent export
   with color and visible ink. Record power and available memory alongside
   actual worker counts. Keep the snapshot proof and compare saved pixels.
   Screen Hayro on a narrow set of BOOX pages with verified appearance streams.
   Qualify physical sizing and unsupported ink fallback before a Bitmap trial.
   Verify visible checking progress in the
   Windows release. Include the opt-in
   text rasterization path and preservation of whole-page bookmark hierarchies in
   qualification. The native package completed the Original size/450 DPI and
   Letter/300 DPI generated runs with their prior outputs intact. Continue
   qualification of first-run setup, early size feedback and result actions. Verify
   the release package bytes and extracted runtime, complete native Windows
   acceptance, and run fresh CI against the shipping source. Packaged Bitmap
   image checks passed on three selected
   course PDFs. Two copies used 84–91% less cold-render CPU at matched content
   scale in standalone PDF.js. Their creation times were about 7 and 62 seconds.
   The third copy was larger than its source. The latest package repeated the
   four-page Bitmap holdout and preserved the earlier image payloads. Its 5.02 MB
   source produced a 0.64 MB copy. At matched scale, median cold PDF.js CPU
   fell 88% across all four pages and median first-page Firefox redraw fell
   from 140 to 18 ms over three alternating pairs. The all-page 96-DPI views and
   300-DPI print detail retained the inspected decimal marks, arrows, fractions
   and subscripts. Ink edges were softer on the copy. The results qualify the
   tested holdout and preset. Native release checks and CI remain open. See the
   [release checklist](testing.md#bitmap-study-copy-release-acceptance).
3. **Advance the Direct speedup in the same beta.** Qualify paired PDFium strips
   and the PDF.js equality shortcut with complete exact jobs. Generated
   matrix and interaction fixtures passed the independent render and disposable
   Zen browser checks. The packaged Direct retry completed the 65-page BOOX
   timeout case with every acceptance check. Use the
   [performance plan](#performance-plan) and [processing experiments](#direct-processing)
   to qualify wall time and memory across more dense inputs.
   The [Rust migration screen](#gradual-rust-migration) found a navigation
   hotspot on the dense export and negligible cost on the independent 19-page
   input. A focused Python change reduced dense navigation time by about 11%.
   The [Rust navigation pilot](#gradual-rust-migration) also matched Python on
   the authorized dense and independent real-PDF pairs. The dense navigation
   gain varied across rounds. The [Direct review and snapshot
   profile](#direct-review-and-snapshot-profile) found that resolving the source
   and candidate object inventories took about 145 seconds on the dense input.
   Reusing both verified readers matched fresh structural signatures. The
   opt-in Direct path releases both readers before PDFium verification. The
   [batched Rust token decoder](#batched-rust-token-decoder) matched pypdf byte
   payloads on the generated fixtures and the independent holdout. The
   [Windows probe executable](#windows-probe-executable) now runs both native
   components. The [Rust-backed Direct optimizer](#rust-backed-direct-optimizer)
   runs native Form analysis and signatures in the full viewing-copy workflow.
   The [flpdf screen](#flpdf-library-screen) identifies strict read-only object
   inventory as the next library integration candidate. The [optional Rust pack](#optional-flpdf-packing)
   has a verified fallback in Direct and Bitmap, with a measured Bitmap
   compression gain on a generated fixture.
   Keep the Rust build experimental until a dense full-job comparison clears
   the Direct gate.
   Continue compatibility and routing work in the current queue.
   Increasing PDFium workers
   from four to eight gave smaller additional full-job savings, and the dense
   holdout remained below the end-to-end target. Six full Direct jobs on a
   17-page course PDF moved from 11.30 to 10.75 seconds median with three PDF.js
   workers instead of two. The PDF.js stage went from 2.49 to 2.08 seconds.
   The opt-in [PDF.js worker tuning](#pdfjs-worker-tuning) reproduced all 65
   page comparisons on the dense replay. Keep the defaults and measure each
   setting in paired full jobs with process-tree memory before combining them.
4. **Park vector study.** The appearance-screened Form-call and inline treatments
   missed the 10% standalone cold CPU gate against Direct. Inlining reduced
   preparation CPU but retained the same drawing-operator count as the Form-call
   treatment, and the saved drawing times showed little additional gain. Resume
   grouping, point reduction, curve fitting or a strength slider only when new
   evidence identifies a safely removable cost with a plausible gain. Use the
   [research protocol](#vector-study-research-protocol) when work advances.
5. **Keep deferred tracks in the backlog.** P13 native qualification and P14's
   real-document holdout remain open. [P18](#p18-boox-note-to-vector-pdf-pipeline)
   still needs independent all-page tablet fidelity checks. [P19](#p19-exact-boox-pdf-compaction)
   advances only on its own exact preservation and added storage savings gates.
   [P17](#p17-notes-to-latex-study-copy-research) remains separate transcription
   research. The [PDF-to-LaTeX branch plan](pdf-to-latex-plan.md) specifies
   the first local pilot and its review gates.

Record detailed evidence, source identities and run progress under ignored
`audit-output/`. Check completed records, artifact hashes and applicable
acceptance results before advancing a milestone. An earlier package or a
generated fixture can support a decision within its tested scope. Keep real-PDF
work and timings sequential.

### Windows package handoff

The November 26 extracted-package check started from an empty setup. The launcher
showed setup guidance. An empty npm install returning success was detected by the
local PDF.js load check. A fresh real install passed. The native launcher accepted a
Unicode file argument. The picker added a second file from a separate folder and
preserved both selections when a later picker was canceled. An unavailable test
browser produced Thorough setup guidance and the two files remained selected when
switching back to Direct.

Canceling Direct review created zero output folders. A fresh run produced one
verified copy and one reports-only result in sequence. Open folder launched the
expected Explorer directory, and Open report opened the expected Markdown in
Notepad. The saved three-page Direct copy passed its interaction checks in a
disposable Zen profile. The physical cross-window drop and the Open PDF command
through the default viewer remain separate checks.

Bitmap review disclosed the study-copy tradeoffs and rejected the interactive PDF.
Canceling kept the selected files and created zero Bitmap artifacts. The two
supported Letter-sized sources ran at Original size/450 DPI and again at
Letter/300 DPI. Each saved PDF matched its receipt. The second run used fresh
filenames and retained the previous hashes. Both generated study copies retained
the inspected dots, signs, small strokes and fraction bars at matched study and
print scales. Broader readability and coverage across additional workloads
remain open. The next section records measured coverage on the paired inputs.

### Paired Windows beta sample

The November 26 comparison froze 24 unique course PDFs before running either
build. It took two plain text PDFs, two text PDFs with document features, and
five graphics or mixed PDFs from each of four size bands. Both builds checked
the same files one at a time. Text stayed on Direct. Eligible graphics used the
Letter/300-DPI Bitmap profile with Flatten text off, with Direct available after
a Bitmap refusal. The five targeted layout controls were outside this sample.

| Build | Verified Direct | Bitmap awaiting qualification | Safe refusal |
| --- | ---: | ---: | ---: |
| Published Windows beta | 6 | 2 | 16 |
| Candidate before the hint repair | 11 | 2 | 11 |
| Candidate with the two-stream hint repair | 14 | 2 | 8 |
| Candidate with both hint and writer-allocation repairs | 17 | 2 | 5 |
| Candidate with both classic-table repairs | 19 | 2 | 3 |

The hint repair added three Direct passes in the sample and one targeted pass.
The writer-allocation repair added three more after verifying clean source
syntax and matching independent active indexes. The latest ZIP added two more
after proving the classic-table repairs, and kept the four targeted Direct
passes. On the remaining targeted name/number-tree warning, Thorough published a
verified faster copy after disposable browser acceptance in the earlier retest.
The initial routing refused an encrypted input and two files with stream
diagnostics. A follow-up used Direct on the two Bitmap outputs that were larger
than their originals. Both produced smaller verified copies. Thorough then
made an exact storage-only copy of one stream-diagnostic PDF in about four
minutes, reducing it from 7.6 MB to 5.7 MB. The other had an unresolved reference
and produced reports only. With these follow-ups, 22 of the 24 original inputs
had a verified copy. The originals kept their hashes. The fallback sequence
was chosen after the first sample.

A separate holdout froze 12 different course PDFs before running any of them.
It used two files per text category and graphics size band, with Direct first
and Thorough for eligible referrals. The exact same ZIP produced nine verified
Direct copies and three verified Thorough copies. Two Thorough results were
storage-only. One exact result saved 5.8% in storage and used 17% less median
cold PDF.js rendering CPU without crossing the latency regression limit. That
Thorough job took about 14 seconds. All 12 originals retained their hashes.
This closes the independent sample check for exact routes. The full corpus
replay and Bitmap release acceptance remain open.

One three-page Bitmap copy kept the inspected equations, signs and fine strokes
readable at matched study and print scale. Standalone PDF.js cold-render CPU
fell from 0.782 to 0.547 seconds across its three pages. Native Firefox redraw
on the first page went from 23 to 19 ms in three alternating pairs. The Bitmap
PDF used 8.4 times the original storage and did not meet the native timing gate.
The other Bitmap copy still needs readability and viewing qualification.

### Incremental-save preprocessing for Direct

The Fast Web View retest recorded 157 incremental-revision refusals. Use those
files to find authorized candidates and confirm their layouts before counting
them as incremental saves. A generated fixture also showed pypdf reporting an
older object binding after the newest revision freed it, while qpdf excluded it.

1. **Resolve the latest revision.** Start with clean appended saves using classic
   cross-reference tables. Walk the chain from the final `startxref` and apply
   entries newest first, including free entries that suppress older bindings.
   Compare the active object numbers, generations and offsets independently
   against pinned qpdf. Decline ambiguous chains, unresolved references,
   unaccounted warnings and index disagreements before rewriting.
2. **Verify a temporary snapshot.** Extend the preparation path in
   `tools/normalize_boox.py`. Bind the snapshot to the reviewed source hash and
   prove the active object graph and streams survive the rewrite. Check that
   replaced content stays replaced and freed objects do not reappear. Retain
   the original and its revision history. Compare the final Direct copy against
   the original with the existing rendering, geometry and navigation checks.
3. **Integrate review and recovery.** Use the same eligibility checks for the
   Windows picker, drag-and-drop, CLI and API. Show the preparation or refusal
   reason during review and record the proof policy and hashes in the batch
   result. Apply existing cancellation and publication safeguards.
4. **Qualify before expanding.** Generated regressions cover single and multiple
   saves, replaced and freed objects, a corrupt chain, mixed indices and Fast
   Web View and NeoPdf controls. Clean stream-based and mixed saves require
   agreement on compressed object bindings and proof of retained index and
   carrier streams in the snapshot. The extracted sample exercised both routes.
   Qualify broader coverage, an independent holdout, linearized bases with
   appended edits and eligible Bitmap saves through their own gates.
   [Implementation details and release gates](quick-lossless-plan.md#compatibility-plan-for-pdf-saves)

### Course-note compatibility repairs

1. **Indirect document metadata repair verified.** Direct clones the Info
   dictionary into the candidate writer and retains the unmerged candidate
   when deduplication would change metadata identities. The regression covers
   shared references across Info and the catalog and distinct references with
   equal values. The original 34-page course-note refusal now produces a copy
   that passes every Direct check. The packaged retest verified the same
   11,327-byte reduction and retained the source hash. Keep this case in the
   coverage retest.
2. **BOOX optional-layer recovery verified on a 65-page export.** Clean
   current-revision preparation can omit an absent binding on recognized BOOX
   annotations. The regression keeps a valid hidden layer, accounts for pinned
   qpdf warnings at known missing references and verifies the entire graph
   outside the approved omission. An unrelated field on the same annotation
   blocks preparation. The generated Direct copy and the packaged 65-page
   retry passed navigation, ordered geometry, all-page PDFium and PDF.js, and
   the high-resolution, print and detail checks. The original and published
   copy matched their recorded hashes. See the [completed timing](#direct-processing).
3. **Direct recovers proven unused classic index entries.** A generated tagged
   PDF with an unused zero-offset slot passed snapshot, all-page verification,
   and batch recovery while retaining its tag tree. Direct refuses live references
   to missing objects, including references from unreferenced objects or the tag
   tree. The same proof now covers descending classic save chains. A seven-page
   course PDF with 45 revisions passed packaged Direct in about 69 seconds and
   shrank from 24.0 MB to 10.8 MB. Five alternating standalone PDF.js runs on
   all seven pages used 1.8% less cold rendering CPU without crossing the
   latency regression limit. This is below the 10% rendering-speed gate.
   An alternate object definition still blocks repair,
   including when it appears in an earlier revision. The extracted package
   refused the authorized 14-page tagged PDF during review with re-export
   guidance.
4. **Direct handles a line ending at a proven classic object offset.** Clean
   qpdf validation and independent agreement on recorded offsets are required.
   A generated fixture verifies the exact prefix and rejects a more distant
   offset. A one-page course PDF with 41 such offsets passed packaged Direct,
   including both renderers, in about three seconds.
5. **Bitmap review detects definite document-limit failures.** It adds the
   minimum decoded bytes across pages at the selected paper size and DPI.
   Review rejects when even grayscale images exceed the document budget and
   offers a smaller preset or Direct. Runtime checks actual color and encoded size.

Keep originals intact and record evidence for each repair. Use generated
fixtures to establish general behavior, then repeat the approved notes corpus
under the same scoring rules and audit the published copies. Missing source
data stays a safe refusal when it cannot be independently recovered.

### Performance plan

Seven completed historical Direct jobs took 39–185 seconds. In the six longer
jobs, all-page PDF.js and the PDFium high-resolution, print and detail stage
together accounted for 61–75% of elapsed time. A two-page bitmap study trial
reduced standalone PDF.js cold-render CPU from 2.750 to 0.204 seconds at matched
content scale. That result covers one supported input and leaves native viewer
speed and general coverage open. Use the historical evidence to choose where to
measure first, then establish a fresh baseline on the current build.

#### Baseline and targets

1. Start with generated short, dense-vector, scanned and mixed controls. Add an
   explicitly authorized example of the slow workflow and reserve an independent
   untuned holdout. Freeze source/output hashes, code and tool identities, machine,
   viewer settings and representative pages before comparing. Sample the first,
   densest and representative lighter pages. Use at least three alternating,
   fresh-process runs, extending to five for noisy or close results. Run the
   optimizer and viewer measurements sequentially, with an idle machine.
2. Time **Inspect PDF** separately, from file selection to the drawing report.
   Distinguish opening and input checks from the page scan, including time to the
   first page count. Compare process counts when page scanning dominates
   opening and validation. Include startup, repeated parsing and total memory.
   Measure **copy creation** from batch review through the
   final usable result. Record review, job startup, transformation, each
   verifier, publication and total job time. Distinguish a verified copy from
   a reports-only result.
   In a disposable native viewer profile, time opening to the first visible
   page, moving through dense pages, cached revisits and actual 100% and 200%
   redraws. Use request-to-visible time for page turns and record prefetched
   draws separately. Freeze the slow operation as the primary viewing metric.
   Record standalone cold-render CPU, preparation, memory and bytes separately.
   Preserve raw samples, ranges and the slowest pages. See the
   [native timing protocol](comparison.md#read-the-evidence).
3. Set initial improvement targets of **25% less median end-to-end Direct job
   time** on the dense workload and **30% and 100 ms less median native latency**
   on the selected slow viewing operation. Compare Direct against the unchanged
   Direct build. Compare a viewing treatment with the original and with the best
   accepted exact copy when available. Use the existing sampled latency
   no-regression limit of the greater of 10% or 50 ms and retain the applicable
   cold CPU and preservation gates. Keep the short-PDF 30-second aspiration.
   These targets guide development and leave [production acceptance](design.md)
   in force.

#### Inspection speed

Two-page chunks scheduled across persistent readers reduced median inspection
time on a generated 24-page vector document from 2.67 seconds with one process
to 1.70 with two and 1.13 with four. On a generated 12-page annotation-heavy
notebook, fixed page groups took 2.01 seconds with one process, 2.73 with two
and 2.51 with four. All runs on a given input produced the same drawing report.

Keep one inspection worker by default. Qualify chunk scheduling on longer PDFs
whose page scan dominates startup and validation. Use one reader per worker,
validate the source once, and recheck its hash after all pages. Restore page
order and verify complete coverage before reporting success. Measure total
memory and test worker failure and cancellation before enabling parallel scans.

#### Viewing speed

Start with the existing Letter 300 DPI bitmap preset on a supported, slow input.
Compare at matched content scale and inspect every page on the holdout, including
small marks at study and print scale. Check zoom, navigation and saved image
integrity under the bitmap contract. Record which slow inputs were eligible and
why the others were declined. If a frequently encountered unsupported feature
blocks the users' slowest documents, investigate one narrowly scoped treatment
after identifying the actual rendering cost. Require a separate opt-in contract
and proof for retained features before any eligibility change. Resume vector
work only after a profile identifies removable work with a plausible gain.

#### Direct processing

Profile a frozen release first. Screen PDFium worker count, PDF.js worker count
and PDF.js chunk size independently on hash-verified original/copy pairs.
Repeat the best setting in full Direct jobs against the unchanged default.
Use paired runs and measure sampled process-tree memory as well as elapsed time.
On annotation-heavy exports, independently omit optional inlining, deduplication
or packing in research runs to measure each step's time and size contribution.
Keep all source, candidate and publication checks for every full-job treatment.
Apply the 25% median end-to-end target to the dense workload before promoting
a performance change. Save raw results and incomplete rows in ignored run records.

The 65-page BOOX export that timed out during candidate construction now
completes with the smaller, verified packed snapshot. Direct reused the strict
source inventory and found zero supported inlining opportunities. The extracted
package finished in 12 minutes 23 seconds, reduced bytes by 12.6%, and used
5.81 GiB of peak sampled process-tree working set. All 65 pages received fresh
PDFium and PDF.js comparisons. The original and copy hashes matched the receipt.
An earlier successful full rebuild took 19 minutes 37 seconds and saved another
143,843 bytes. That build ran on Python 3.13.5. The snapshot retry ran on isolated
Python 3.12.14 after the original interpreter became unavailable. These are
observed results for one dense input. The broader same-runtime 25% median
target remains open.

Three alternating pairs on a separate 17-page PDF screened the build with
buffered writes at medians of 16.44 seconds for the baseline and 15.19 seconds
for the treatment. Every run passed Direct acceptance. On the 65-page retry,
navigation, geometry and all-page PDFium checks were the largest remaining stage
at about 350 seconds. Separate structural validation time from rendering before
tuning workers for this workload.

1. Split PDF.js timings into document loads, draws, pixel comparison, cleanup and
   process restarts. Test a byte-equality fast path for identical pixel buffers
   if comparison is material, with the current comparator handling differences.
   Test bounded worker or chunk adjustments only if repeated loading, cleanup
   or memory recovery dominates. Measure memory and retry cost with dense pages.
2. Split PDFium timings by display, print and detail settings. Measure repeated
   drawing across strips and, for Direct's single candidate, the temporary PNG
   write/read round trip. Test in-memory paired comparisons or a whole-page
   render under a measured memory cap only where the profile justifies it.
   If independent print and detail renders dominate, compare one, two and four
   workers against the same workload. Preserve strip fallback and
   pixel-for-pixel equivalence at each setting.
3. Land the smallest change that moves total time and passes the generated
   regression matrix, current all-page and detail checks, and the holdout.
   Verify exact page coverage, mismatch rejection, cancellation, cleanup, memory
   bounds and exclusive publication. Reprofile after each accepted change.
   Investigate transformation, packing or review only when the new breakdown
   makes one of them a priority. Keep routine jobs free of viewer benchmarks.

##### PDF.js worker tuning

On six pages of the verified 65-page BOOX Direct pair, two trials per setting
measured about 10.59 seconds for the existing worker and 9.18 seconds with
fewer forced garbage collections and a copy-free input view when Node provides
a full backing buffer. Loading both documents went from about 205 to 133 ms.
Drawing accounted for about nine seconds in the baseline. Pixel comparison
took under 10 ms. The tuned worker reproduced every comparison result in the
full 65-page replay, which took 46.5 seconds.

`PDF_PDFJS_BATCHED_GC=1` enables this experiment for Direct. It keeps document
cleanup and pixel verification on every page. The worker forces garbage
collection every four pages or sooner when V8 heap usage reaches half its limit.
The opt-in result measures verification. The same-runtime end-to-end Direct
promotion gate remains open.

`PDF_PDFJS_PAGE_CACHE=1` is a separate Direct experiment. It clears each
finished page's resources and clears shared resources every four page pairs.
If the worker grows by 256 MiB above its post-load resident memory or reaches
half the V8 heap limit, it switches to per-page document cleanup. Generated
compatibility and interactive fixtures reproduced the default comparison rows,
and a changed form remained a rejection after the cleanup boundary. Paired
real-document timing, memory and retry costs remain open.

#### Gradual Rust migration

The project chat *Rust Porting Comparison* recommends keeping the Python
application and gradually moving measured CPU-bound work into Rust. Its
illustrative 60-second job spends 10 seconds in Python code. Making that portion
ten times faster brings the job to 51 seconds, a modeled 15% reduction. The
potential gain depends on how much time the ported work actually consumes. In
the measured 65-page Direct run above, navigation, geometry and PDFium together
took about 350 seconds. Separate Python structure checks from PDFium drawing
before prioritizing that stage for a port.

A fresh verification replay on the same hash-checked pair passed all 65 pages
in both renderers. Opening, inventory and structural checks took about 65 seconds,
including 33 seconds for navigation and retained annotations. PDFium worker
comparison took 27 seconds and PDF.js took 36 seconds. The separate 19-page
graphics input was frozen before the replay finished. Its fresh packaged Direct
run finished in about 20 seconds, saved about 31 kB, and passed both renderers on
every page, along with geometry, navigation, print and detail. Navigation took
16 ms and PDF.js took 11 seconds on that input.

A Python call profile of the same dense original and copy found about 2.6
million navigation value visits per side. Repeated Python type checks accounted
for much of the profiled cost. The profiler adds overhead to those wall times.
A focused Python change skips redundant type checks and uses the exact integer
ratio for plain PDF integers. Three alternating runs with freshly opened readers
reduced the dense pair's median navigation time from 58.6 to 52.5 seconds.
Both builds produced the same signatures on the dense pair and the independent
pair. The latter took about a millisecond in this isolated test. The 11% applies
only to navigation. Even removing the entire 33-second navigation stage from
the earlier verification replay would save less than 25% there. A Rust pilot
still needs a component with a plausible gain in a complete Direct job, including
data transfer.

The first pilot targets flat numeric arrays, which cover ink coordinates and
other navigation operands. `rust/navigation.rs` reduces decimal values to exact
integer ratios and produces the same ordered SHA-256 digest as `Graph` in Python.
The Python probe calls the library once per eligible array. Mixed arrays,
references and values outside the bounded native range use the Python traversal.
The pilot runs through a separate read-only command with explicit library
selection. Production CLI, GUI and release packaging continue to use Python.

```powershell
cargo test --locked
cargo build --release --locked
$env:PDF_RUST_NAV_LIBRARY = (Resolve-Path target/release/pdf_navigation_pilot.dll).Path
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_rust_navigation.py'
.\.venv\Scripts\python.exe tools/probe_rust_navigation.py INPUT.pdf --library $env:PDF_RUST_NAV_LIBRARY
```

Each probe alternates fresh-reader Python and hybrid passes and checks the full
fingerprint and input hash. Its timings include the Python-to-Rust input transfer.
Three alternating passes per generated input matched fingerprints on the
compatibility matrix, interaction fixture and a 20-page ink fixture with 6,000
annotations. On the ink fixture, the pilot sent 726,080 values in 12,020 arrays
to Rust. Median fingerprint time after opening fell from 4.69 to 1.64 seconds.
The two small fixtures differed by less than 0.1 ms. These are component
measurements on generated inputs.

Three alternating fresh-process rounds on the hash-verified 65-page BOOX pair
and independent 19-page graphics pair preserved the full fingerprint in every
pass. The median of the combined original and copy fingerprint times on the
65-page pair fell from 71.98 to 63.44 seconds (11.9%). Rust was faster in two of
three rounds. Each dense file used 147,606 native array calls for 688,778 numeric
values, averaging fewer than five values per call. The 19-page pair took about a
millisecond per round in both engines. Timing covers fingerprinting after open,
including data transfer and any PDF objects resolved during fingerprinting.

Keep this implementation in the read-only probe. The dense screen measured a
navigation gain but leaves the full-job speed gate open.

##### Direct review and snapshot profile

On Python 3.13.18, pypdf 6.10.0 and qpdf 12.4.2, a fresh pass on the frozen
65-page source spent 74.9 seconds in strict review and 179.9 seconds preparing
the current-revision snapshot. Resolving and validating the source and candidate
object inventories took 144.8 seconds wall time and 96.7 seconds of Python CPU.
The graph proof took another 23.6 seconds outside the candidate reader and
inlining screen. qpdf subprocesses took 79.0 seconds across both stages, mostly
syntax checks and the rewrite. Tracked file reads, hashing and snapshot copying
took about 3.2 seconds. Launch and preflight took about 1.6 seconds. Peak sampled
process-tree working set was 2.97 GiB at 100 ms intervals.

The snapshot passed the strict graph and stream proof for all 65 pages. Its
recorded hash matched the saved file. Only the trailer update identifier differed
from the earlier accepted copy. This replay measured preparation and did not run
renderers. On the separate 19-page input, three fresh review passes took 29 ms
median and required no snapshot. The two observed launch and preflight samples
for that input were about 0.51 seconds each.

A separate call profile attributed the dense review to pypdf's token dispatch,
literal-string and name decoding, delimiter scans and buffer operations. The
array reader accounted for 23.2 of the 130.8 profiled seconds, including its
child calls. These timings include profiling overhead. A numeric-array lexer
would accelerate only part of that parser work.

Removing the entire measured inventory cost would save under 20% against the
earlier 740-second full-job reference. That reference used a different Python
runtime.

A structural replay compared the reader retained after Direct review with the
reader currently opened for final verification. Their active bindings,
optional-layer handling, navigation and all 65 page-geometry signatures matched.
The review open took 35.4 seconds and the fresh final open took 72.5 seconds in
that pass. The replay closed each reader before opening the next and sampled
2.45 GiB of peak process-tree working set. This single source-only pass isolates
the extra open. It does not measure the time or memory of a full Direct job.

Fresh and retained reader pairs matched navigation and all 65 geometry and
resource signatures on the same hash-verified source and snapshot. Host CPU
contention invalidated this replay for comparative timing.

The Direct implementation now supports `optimize_quick(...,
_reuse_snapshot_readers=True)` for experiments on eligible classic incremental
snapshots. It binds both readers to the reviewed source and verified snapshot
hashes, checks navigation and geometry, then releases the readers before PDFium.
Normal CLI, GUI and recovery jobs continue with the default path. A matched,
idle full-job comparison still needs to establish the 25% speed target and
measure process-tree memory before adoption.

##### Batched Rust token decoder

The Rust DLL also decodes complete PDF names and literal strings in bounded
batches. The probe sends token spans observed by the strict reader and compares
each decoded byte payload with pypdf 6.10.0. pypdf still handles character
encoding, object construction and document validation. The probe records tokens
that exceed the limits or use unsupported syntax as Python-only. It binds both
the input PDF and the DLL to the parity report by SHA-256.

The compatibility matrix, the interactive fixture, a qpdf-packed matrix with
compressed objects and the authorized independent 19-page holdout produced
6,867 matching token payloads. Separate regressions cover malformed frames,
escaped characters, nested literals, octal bytes and declined tokens in the
same batch. These are correctness checks. Before using native payloads in the
strict reader, prove that a batched handoff preserves parser warnings, stream
positions and fallback behavior on the supported inputs.

```powershell
cargo test --locked
cargo build --release --locked
$env:PDF_RUST_NAV_LIBRARY = (Resolve-Path target/release/pdf_navigation_pilot.dll).Path
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_rust*.py'
.\.venv\Scripts\python.exe tools/probe_rust_tokens.py INPUT.pdf --library $env:PDF_RUST_NAV_LIBRARY
```

##### Windows probe executable

`pdf-rust-probe.exe` runs the two read-only probes from a repository checkout.
The executable contains the native code and starts a persistent Rust worker
for each probe. Python provides the PDF reader, parity checks and JSON reports.
Double-click `target/release/pdf-rust-probe-gui.exe` to choose a PDF, run either
probe, view its results or copy the JSON report. The GUI uses Python with Tkinter.
Set `PDF_PYTHON` to a working project interpreter when the default `.venv`
interpreter is unavailable. A sibling `pdf-rust-probe-gui.python-path` file can
also select the local interpreter, with relative paths based on the executable's
directory.

```powershell
cargo build --release --locked
.\target\release\pdf-rust-probe-gui.exe
.\target\release\pdf-rust-probe.exe navigation INPUT.pdf --repeats 3
.\target\release\pdf-rust-probe.exe tokens INPUT.pdf
```

Six balanced rounds on generated inputs matched every navigation and token
payload fingerprint. The timings include the transfer into and out of Rust.

| Component | Python | Rust DLL | Rust EXE |
| --- | ---: | ---: | ---: |
| Navigation fingerprint after opening the 20-page ink PDF | 2.083 s | 0.726 s | 0.925 s |
| Decode 37,908 captured name and literal-string tokens in 11 batches | 38.49 ms | 24.23 ms | 13.12 ms |

Each native navigation pass processed 12,020 arrays. The token test started
with captured byte spans from three generated PDFs. The table excludes PDF
opening and worker startup. The two observed worker startups took 15–35 ms.
These component results leave the end-to-end Direct speed and memory gates open.

##### Rust-backed Direct optimizer

The Windows GUI `pdf-viewing-optimizer-rust.exe` runs the full viewing-copy
application. Choose **Direct lossless cleanup** with the adaptive optimizer to use
the Rust backend. The CLI defaults to the same profile. The launchers enable
the sibling Rust library for the existing reviewed workflow and record its
SHA-256 and ABI in the Direct acceptance context. Reports count the Form calls,
ink bodies and numeric arrays processed by Rust. The regular release launchers
keep their existing defaults.

```powershell
cargo build --release --locked --lib --bin pdf-viewing-optimizer-rust --bin pdf-viewing-optimizer-rust-cli
.\target\release\pdf-viewing-optimizer-rust.exe
.\target\release\pdf-viewing-optimizer-rust-cli.exe INPUT.pdf OUTPUT.pdf
```

Keep `pdf_navigation_pilot.dll` alongside the executables. Use the project
Python environment for the GUI, PDF object parsing and writing, and the original
validation and publication stages. `PDF_PYTHON` or a sibling `.python-path`
file selects a different interpreter. Rust handles complete supported Form
call streams and ink body signatures, plus numeric array hashing during
construction and verification. The existing Python paths handle other content.
Direct still requires qpdf, all-page PDFium and PDF.js, print and detail checks.

Two alternating pairs of complete jobs on a generated two-page ink fixture
produced identical output sizes and passed every exact check. Median elapsed
time was 14.46 seconds for standard Direct and 11.52 seconds for Rust-backed
Direct. Individual standard runs took 16.67 and 12.25 seconds. Rust runs took
11.56 and 11.48 seconds. The authorized 19-page holdout also produced a smaller
copy and passed all existing gates with the Rust backend. These workloads
establish integration and a measured speed gain on the generated fixture.
The dense end-to-end speed and memory qualification remains open.

##### flpdf library screen

An isolated flpdf 0.10.0 build with repair disabled matched qpdf's active
cross-reference bindings and pypdf's object identities and types on six generated
inputs, including object streams and a classic incremental save. Six alternating
passes on the generated ink fixture put the median inventory time at 97 ms for
flpdf, including process startup, and 1.27 seconds for pypdf. The workload
resolves active objects and checks their identities and types. It leaves graph
value parity, signature and warning policy, and end-to-end Direct performance
open. Target read-only graph inventory and verification before replacing any
production writer.

The strict native probe declined the authorized dense BOOX export on an
unresolved layer reference covered by the existing verified snapshot policy.
On the verified snapshot, the full-value report hit its output budget. A
compact per-object digest probe matched all 148,172 active bindings against
qpdf and pypdf, all typed local values against pypdf, and the selected logical
trailer entries. Both source forms passed Bitmap review with 49,009 ink
annotations. Start a native inventory trial after existing source preparation.
An integration needs bounded decoding, an independent holdout and a measured
reduction in the work done by Python.

In the separate packing screen, flpdf retained exact decimal values and packed
the ink fixture in 188 ms median versus 321 ms for the pinned qpdf, with an
output about 1.3% larger. With ordinary stream compression enabled, the library
gave an empty uncompressed stream a Flate filter and wrote no zlib payload.
Direct's strict stream proof rejected it. Stream-preserve mode passed the
precision, interactive and original compatibility fixtures. The interactive
copy also passed every page in PDFium and PDF.js and the print and detail checks.
Rewriting the previously packed matrix hit the same unreferenced-object refusal
as the qpdf control. Keep the pinned writer for production and retain the
independent preservation checks in future trials.

##### Optional flpdf packing

The Rust Bitmap build also scans simple path programs for drawing resources.
The worker report records the number of streams handled by Rust and by the
Python parser. A classic incremental input can reuse the verified snapshot
reader in the same job. Reports identify this with `snapshot_reader_reused`.

The `flpdf-pack` feature builds `pdf-rust-packer.exe` and enables it in the
Rust optimizer launchers for adaptive Direct and Bitmap. It also enables
`zlib-rs` for Bitmap image compression. Keep the packer and
`pdf_navigation_pilot.dll` next to the full optimizer EXE. A developer can also
set `PDF_RUST_PACKER` to the packer's absolute path when running the Python
optimizer and set `PDF_RUST_BITMAP_DEFLATE` to the library's absolute path to
select the compressor. The regular qpdf launchers retain their existing defaults.

```powershell
cargo build --release --locked --features flpdf-pack
.\target\release\pdf-viewing-optimizer-rust.exe
```

The packer disables filtering for empty streams and streams its output to an
exclusive file. Both modes require a smaller intermediate and independent
verification before selecting it. They fall back to qpdf on a declined native
candidate and record the selected packer, rejected attempts and tool identity.
Bitmap retains its PDFium rasterization and existing image and placement checks.
The lossless compressor uses the existing level 6 and must pass the independent
decoded-image hash check. Its input is the RGB or grayscale bytes from the same
rasterization step.

Preserving the empty streams fixed the original compatibility-matrix failure.
For the generated two-page ink Direct fixture, flpdf-produced outputs passed all
checks and were 3.2% larger than the qpdf-packed control. A speed gain in the
packing step did not repeat consistently across whole-job comparisons. Keep the
packer experimental while the dense Direct qualification remains open.

In ten alternating compression passes on each of two generated raster buffers,
the median time fell from 48 to 24 ms for 8.4 MB of grayscale data and from 108
to 53 ms for 25.3 MB of RGB data. Every stream decoded to the original bytes.
On a two-page Letter 300-DPI control, Bitmap creation medians were 1.43 seconds
with the regular path and 1.39 seconds with both Rust components. The Rust copy
was 2.6% smaller, with identical decoded image bytes and exact PDFium and PDF.js
comparisons between the copies.

In the same two-page control at PDF.js width 1404, the sum of the per-page
median cold-render CPU times was 516 ms for the original vector PDF, 328 ms for
standard Bitmap and 281 ms for the Rust-compressed Bitmap. Three render passes
per page were alternated. Earlier pack-only tests with identical encoded images
showed order and run variance. Together these checks support the Bitmap rendering
benefit on the generated vector-heavy input. They leave a reproducible
compressor-specific viewer speedup open. Both versions use the same format and
viewing engine.

##### Bitmap drawing and snapshot checks

Three alternating pairs on a 71-page non-editable BOOX export measured the
current and updated Bitmap paths at A5 and 300 DPI. Both used Flatten text
and Skip verification. Median time from Review through the PDF and reports
fell from 973.19 to 449.57 seconds. Median drawing checks fell from 454.90
to 9.09 seconds and median snapshot processing from 319.26 to 237.87 seconds.
Peak sampled process-tree memory was about 3.18 GiB for each build.

Every updated run used the checked snapshot reader, scanned 41,533 drawing
streams in Rust and delegated 36 to Python. Outside the timed jobs, the six
saved PDFs passed qpdf syntax checks and matched across builds on decoded
images, page placement and retained navigation. This compares implementations
of the same study-copy settings. Search text was flattened. Viewing speed and
human reading quality need their own measurements.

Both sides of the first pair ran much faster than in the last two pairs.
Power settings were unrecorded. The updated path took less time in all three
pairs. The last two pairs saved 53.8% and 54.3%. Use a fixed charger and
power profile for future comparisons. A separate, previously untuned notebook
is needed for a broader performance claim.

##### Flat classic Bitmap snapshots

The old snapshot profile spent about 26.5 seconds in qpdf checks and rewriting,
20.5 seconds opening the strict candidate reader and 12.7 seconds comparing
the graph after opening. An eligible Bitmap job now writes a consolidated
classic index over the original object area and overlaps the external qpdf
checks with strict graph comparison. Direct and inputs requiring layer repair
keep the established rewrite.

On the same non-editable 71-page BOOX export, three fresh alternating pairs
compared the previous Rust drawing build and the updated snapshot path at
A5 and 300 DPI with Flatten text and Skip verification enabled. The median
snapshot stage fell from 63.19 to 34.76 seconds. Review through results fell
from 121.33 to 92.70 seconds, a 23.6% reduction. Median peak sampled process-tree
memory rose from 3.18 to 3.61 GiB. Windows reported AC and High performance
at each job boundary. This comparison uses its own baseline because the earlier
power conditions differed or were unrecorded.

Each snapshot proof covered 135,996 logical objects, including 82,996
unreferenced objects. After the timed jobs the six saved files passed qpdf
checks, matched the reference page images and placement, and agreed on
retained navigation. The result measures creation time on this one export.

##### Bitmap input checks

The previous and updated builds used the same Rust library and flat snapshot
path on the 71-page non-editable BOOX export. Three alternating pairs at A5,
300 DPI with Flatten text and Skip verification gave the following medians.
Each worker started fresh. Windows reported AC and High performance at each
job boundary. File caches could be warm.

| Measurement | Previous | Updated |
| --- | ---: | ---: |
| Source input checks | 45.46 s | 27.97 s |
| Current-revision snapshot | 61.12 s | 60.66 s |
| Drawing checks | 4.58 s | 4.61 s |
| Rasterization and encoding | 54.76 s | 56.14 s |
| Review through publication | 169.12 s | 151.83 s |
| Sampled peak process-tree memory | 3.59 GiB | 3.59 GiB |

The new reader preloaded 129,979 of 135,996 objects. Input time fell 38.5%
and total time fell 10.2%. All three pairs favored the new reader. The first
pair also showed a large change in snapshot time. The last two pairs saved
14.21 and 17.29 seconds overall. Compare builds within this run because the
absolute times differed substantially from the prior snapshot experiment.

The graph checks still covered 82,996 unreferenced objects. All six saved
files were byte-identical and passed the separate syntax, decoded image,
placement and navigation comparisons. This measures export speed on one
document. Viewer performance and reading quality remain separate questions.

##### Rust Bitmap snapshot reader

On the same non-editable 71-page export, the independent Rust parser handled
129,979 of 135,996 snapshot objects. The standard strict reader handled 6,017.
The graph comparison still visited the unreferenced objects and checked exact
decimal values. Reading the candidate index before the graph walk avoided
competition between the Python subprocess pipe reader and the graph walk.
Two concurrent qpdf syntax checks ran on this machine.

Three alternating pairs compared the previous input-check build with this
combination of changes. Each job used a fresh worker, A5 at 300 DPI, Flatten
text and Skip verification. Windows reported AC and High performance at the
job boundaries. File caches could be warm.

| Pair | Snapshot before | Snapshot after | Full job before | Full job after |
| --- | ---: | ---: | ---: | ---: |
| 1 | 32.49 s | 16.75 s | 81.38 s | 66.00 s |
| 2 | 60.83 s | 30.11 s | 150.26 s | 104.08 s |
| 3 | 60.80 s | 30.70 s | 150.48 s | 121.35 s |

The median reduction within pairs was **49.5% for the snapshot** and **19.4%
for the full job**. Comparing the two groups' median job times gives 30.7%.
That comparison includes a large change in machine speed during pair 2, when
the unchanged input checks took 12.53 s and 27.94 s. Median sampled peak
process-tree memory increased from 3.60 to 4.14 GiB.

The updated build's median independent read took 18.68 s and the graph
comparison took 6.96 s. Both qpdf checks overlapped this work. The median
wall time for the combined checks was 26.35 s. All six snapshots shared one
hash. The six exported PDFs were byte-identical to the previous reference
and passed the separate syntax, all-page pixel, placement and navigation
checks. These results cover creation time on one document.

##### Parallel Bitmap rendering

On the 71-page BOOX export the original isolated pass spent 17.42 seconds
drawing pages and 9.27 seconds opening and closing documents and pages.
The updated path opens short groups of pages in isolated PDFium processes.
Rust converts, hashes and compresses their pixels. Six processes took
6.22–6.35 seconds in the isolated screen, compared with 6.58–6.70 seconds
for eight. The default ceiling is six and adjusts downward for smaller jobs,
CPU count and available memory.

Three paired comparisons with the previous Rust snapshot build used A5 at
300 DPI, Flatten text and Skip verification. Median within-pair wall time
fell 73.5% for rasterization and 37.1% for review through publication.
The updated jobs used six, six and five workers respectively. Median sampled
peak process-tree memory was 4.12 GiB before and 4.13 GiB after.
The first two pairs used USB-C power. Both jobs in the interrupted third
pair were rerun together in a later session. All starts reported external
power and Windows High performance. End readings were unavailable for the
first four jobs. All six output files were byte-identical to the reference
and passed separate syntax, decoded pixel, placement and navigation checks.
This comparison measures creation time for one export.

##### Reader memory and worker selection

Bitmap reuses dictionary keys within a reader and defers cyclic collection
while populating the two reader caches. After cloning, the app closes the
readers before choosing the render pool and budgets less scratch memory for
bounded small pages. On the same 71-page export, two alternating pairs timed
the Bitmap optimizer call at A5 and 300 DPI with Flatten text and Skip
verification. The existing Rust DLL was identical across builds.

| Order | Previous | Updated | Previous workers | Updated workers |
| --- | ---: | ---: | ---: | ---: |
| Previous first | 45.51 s | 38.41 s | 3 | 6 |
| Updated first | 52.04 s | 41.11 s | 3 | 6 |

All four copies matched the earlier output hash. Peak working set in the
parent fell by about 152 MiB. These measurements exclude child process
memory and GUI review. The collector spent only 0.09 to 0.21 seconds less
in each pair. The largest measured saving came from parallel page work.
Repeat on machines already using six workers and on large original-size pages.

##### Native Bitmap input checks

The Bitmap source reader now sends bounded classic objects to the existing
Rust scanner. The snapshot gets a fresh read with its own index and caches.
Windows can move the checked temporary snapshot to its working path without
copying the file again. Publication still checks both hashes.

Three alternating pairs compared the previous memory-optimized build with
this change on the 71-page non-editable BOOX export. Both used the same
Rust DLL, six rendering workers, A5 at 300 DPI, Flatten text and Skip
verification. Windows reported external power and High performance at every
boundary. Median paired time fell 22.1% for input checks, 5.6% for snapshot
preparation and 7.8% overall. Median full jobs took 39.83 and 36.72 seconds.
Rasterization increased slightly from 6.60 to 6.70 seconds. Median sampled
peak process-tree memory remained about 4.00 GiB. All six PDFs matched the
prior reference byte for byte and passed separate syntax, all-page image,
placement and navigation checks. These are creation times on one document.

##### Rust index checks

On a dense classic index, Rust now formats the snapshot rows and compares
the ordered qpdf listing with every expected offset. The Python graph walk
checks equal direct scalar values before allocating diagnostic paths.
In three alternating pairs against the native input build, the median
within-pair reduction was 10.5% for snapshot preparation and 3.7% for
the full job. The snapshot index check fell from 0.43 to 0.20 seconds and
graph comparison from 4.11 to 3.28 seconds at the median. The independent
read still took 8.06 seconds and overlapped the two qpdf syntax checks.

All six jobs used six rendering workers on external power with Windows High
performance, A5 at 300 DPI, Flatten text and Skip verification. The 71-page
outputs matched the prior reference byte for byte and passed separate
syntax, image, placement and navigation comparisons. Median sampled peak
process-tree memory remained 4.01 GiB. This measures one export workload.

##### Reader allocation costs

The next three alternating pairs used the same Rust library and six workers
on the 71-page export at A5 and 300 DPI with Flatten text and Skip verification.
Deferring cyclic collection until the readers close, constructing validated
scalars directly and avoiding redundant inventory sets reduced input time
from 8.41 to 5.80 seconds at the median. The independent snapshot read fell
from 8.30 to 4.82 seconds. Both syntax checks now outlast the read plus
graph comparison, so snapshot preparation fell from 14.22 to 12.43 seconds.
Median total time fell from 34.64 to 29.89 seconds. Sampled peak process-tree
memory rose from 4.00 to 4.05 GiB. All six PDFs matched the previous reference
byte for byte. Windows reported external power and High performance at each
boundary. These timings concern export speed on one document.

##### Snapshot scheduling

An initial three-pair experiment with earlier syntax checks reduced the
snapshot stage but was inconclusive overall as the machine's pace changed.
A second comparison also hashed independent files concurrently. Against the
same original build, on the 71-page export at A5 and 300 DPI with Flatten text
and Skip verification, median snapshot time fell from 12.11 to 10.75 seconds.
Median review through publication fell from 30.25 to 28.65 seconds. The three
within-pair reductions had medians of 11.6% and 5.3%, respectively. All six
copies matched the prior reference byte for byte. Both builds used six
render workers and about 4.05 GiB peak sampled process-tree memory. The
qpdf checks still took roughly nine seconds each, with most of that work
running in parallel with the graph proof.

##### Completion scheduling and review reuse

A shadow comparison with generated controls recovered five cases. The
previous build rejected orphan fonts, unused simple page fonts, orphan
membership dictionaries, empty field lists and direct whole-page opening
destinations. The recovered cases yielded the same image as the control.
Live text and orphan signature fields continued to block unconsented output.
Missing handwriting appearances remain unsupported.

With the same native library and six render processes, refilling on completion
raised median observed worker occupancy from 87.5% to 94.4% on the prepared
71-page input. The median paired render-time reduction was 8.3%. Median
sampled peak memory in this isolated test increased by about 125 MiB.
Three paired full jobs with output verification skipped reduced render time
by 7.6% within pairs. End-to-end results were mixed, with a slower first input
check and a 3.4% increase in group median time. Two separate verified pairs
reduced full time from 57.39 to 54.33 seconds at the median. Reusing the
inventory after proving the predicted snapshot reduced the repeated drawing
stage from 2.65 to 0.20 seconds. All jobs matched the reference images,
geometry and retained navigation.

##### Indexed page sizes and next profiling targets

The verified Bitmap review was loading each page to obtain its dimensions
even with Flatten text enabled. On the 71-page A5/300 DPI export, indexed
PDFium queries gave the same dimensions in 0.020 s versus 8.22 s in a
separate loaded-page pass. Two paired, fully verified comparisons against
the completion-scheduled build reduced review from 18.98 to 11.18 seconds
and the whole job from 48.53 to 40.76 seconds at the median. Sampled peak
process-tree memory was 4.48 GiB for both builds. All four copies passed
the saved-file and independent reference comparisons. The fast size query
is limited to explicit text flattening. Skip verification already bypasses
full review and does not get this improvement.

Next, profile duplicate parsing across Review and Start in a bounded
single-session worker. Compare retaining the validated reader against its
memory and cancellation costs. Separately evaluate earlier independent
syntax work and bounded concurrent saved-image checks. Preserve source
identity checks, qpdf syntax, ordered graph and saved-pixel proofs.

##### GPU pixel experiment

An optional CUDA prototype ran the pixel conversion and exact grayscale
decision on an RTX 4070 Laptop GPU. On 71 pages, 100 blocks of 256 threads
spent 0.10 s executing the kernels and 0.93 s uploading and downloading,
including host copies. With CPU hashing and compression this took 3.19 s,
compared with 2.54 s for the fused native CPU path. In two six-worker trials
per route, the render pipeline averaged 6.63 s with CUDA and 5.99 s with
Rust. Keep the CPU default. This experiment leaves PDFium drawing on the CPU.
A future GPU renderer needs an independent pixel comparison and a design
that keeps more of the process on the device.

##### BOOX Bitmap qualification

The Rust-enabled Bitmap build rasterized 49,009 visible handwriting annotations
on the authorized 65-page BOOX snapshot. A5 at 300 DPI produced a verified
13.7 MB copy from 213.9 MB. After the resource-check and cloning changes, the
same input produced identical decoded pixels and placement on all 65 pages.
Recorded creation time fell from 657 to 127 seconds across these two runs.

Bitmap reports include elapsed time for source checks, drawing inspection,
writer preparation, rasterization, packing and saved-file verification. The
65-page replay completed in 121 seconds with identical decoded pixels and
placement. Source checks took 49.5 seconds and drawing eligibility and retained
feature checks took 40.2 seconds. Rasterization and image encoding took 25.2
seconds, packing took 1.5 seconds and saved-file verification took 3.0 seconds.
Profile strict parsing, qpdf validation and drawing inventory separately before
choosing the next Rust change. A 12-page PDFium probe reproduced all reference
image hashes while sharing an open document for groups of four pages. This
saved about 0.25 seconds of opening and closing time. Bitmap continues to open
PDFium per page.

Three alternating PDF.js pairs at matched content scale measured the two pages
with the most ink annotations. Summed median cold-render CPU fell from 2.265
seconds on the Direct input to 0.141 seconds on the study copy. Summed median
cached-draw wall time fell from 264 to 30 ms. This qualifies the measured pages
and preset. Native-viewer timing and human reading review remain separate.

The pure-Rust renderer screen covered 37 generated pages and six pages from the
same authorized BOOX export at 144 DPI. Hayro 0.9.0 and PDF Oxide 0.3.78 rendered
all six BOOX pages at 2,808 by 3,744 pixels. Across the six pages, Hayro missed
zero of the 1,793,348 annotation foreground pixels shared by PDFium and PDF.js
after allowing a one-pixel neighborhood. PDF Oxide missed 19. Both omitted the
standard Ink drawing without a stored appearance. Both returned 320 by 320
pixels for the rotated `/UserUnit 2` fixture, where the references returned 640
by 640. Hayro matched all four known color probes on the color-key fixture.

Four balanced fresh-process runs on the six real pages measured median PDF open
and raw rendering at 0.77 seconds for Hayro, 1.50 for PDFium, 3.41 for PDF.js
and 3.45 for PDF Oxide. Median sampled peak process-tree working sets were 298,
285, 995 and 623 MiB respectively. The runs used a warm file cache and excluded
PNG encoding and viewing-copy creation. Raw rendering alone took 0.68 seconds
for Hayro and 1.48 for PDFium. The result supports a limited Hayro
trial after source eligibility, with the existing PDFium route for unsupported
cases. Qualify an independent holdout and the full Bitmap pipeline before
considering deployment.

1. **Profile the current build.** Keep Windows beta qualification, incremental
   save coverage and routing in the existing queue. On frozen short and dense
   inputs, time Python parsing, object-graph walks, stream analysis and candidate
   construction separately from qpdf, PDFium, PDF.js and browser work. Include
   startup, data transfer and peak sampled process-tree memory. Pick one
   Python-owned hotspot with enough measured cost to move a whole job.
2. **Prototype one read-only component.** Start with the measured candidate
   among structure inventory, ordered geometry signatures or stream eligibility.
   Define its inputs, results and refusal behavior against the current Python
   implementation. Run the Rust component behind an optional interface on an
   experimental branch. Batch the work across the interface and measure the cost
   of crossing it. Exercise parity on the generated matrix and an authorized
   untuned holdout before using the component to select any viewing copy.
3. **Qualify a hybrid build.** Run fresh alternating full Python and hybrid jobs
   on matching source hashes and pinned runtime versions. Record stage and
   end-to-end time, startup, process-tree memory, output bytes, refusals and
   supported coverage. Require the existing 25% median end-to-end Direct target
   on the dense workload before changing the default for speed. Preserve storage
   savings and supported coverage on the qualification set. Apply the existing
   viewing-latency gate separately at matched content scale. Require the
   [production acceptance rules](design.md), including
   exact geometry, navigation and rendering, source protection, cancellation,
   cleanup, budgets and exclusive publication. Keep the Python path for rollback
   and use it for unsupported Rust inputs or component failures when the existing
   input and budget rules permit. Bind the selected implementation and version to
   the verification receipt.
4. **Expand one proven component at a time.** Consider stream manipulation,
   resource deduplication or revision-aware preprocessing only after profiling
   shows material remaining cost. Each slice earns its own paired results,
   regression checks and package qualification. Reuse the existing Rust BOOX
   converter work through [P18](#p18-boox-note-to-vector-pdf-pipeline) and its
   tablet-fidelity gate. Keep Python orchestration, the Windows GUI, reporting and
   the existing PDF engines during these pilots. Revisit orchestration, packaging
   or the GUI when measured startup, deployment or maintenance costs justify a
   separate change.

### Vector study research protocol

Use this protocol after the [current queue](#current-work-queue) identifies a
specific cost worth pursuing. Use the annotation-heavy notebook and verified
Direct control already selected for the trials. Use dense, middle-ranked and
light pages to screen feasibility. Keep the first page as a regression for the
known placement discrepancy. Vector study must preserve required search and
navigation. The bitmap contract covers a separate input subset.

Use the document-independent `--selective-pages` research recipe for exact
selection. It derives groups from each input and restores a failed page before
packing. [Direct qualification](quick-lossless-plan.md#existing-boox-pdf-storage-qualification-p19)
documents the exact checks and verified fallback. Use the earlier dense-page
experiments as regression cases. Any bounded-appearance treatment still needs a
general transformation and independent qualification.

The first bounded-appearance follow-up uses a single retry. Attribute failing
pixels to conservative original stroke bounds, keep every possible contributor
as an individual annotation, and group the remaining consecutive spans. Leave
the page in its original form if the reassembled candidate fails. Freeze the
rule before evaluating untouched pages selected from the input by eligible stroke
count. Use dense, middle-ranked and light pages. A pass on a page used to locate
the failures demonstrates repair feasibility. It does not qualify the selector.

Before building a full bounded-appearance candidate, use the independent check
in `tools/vector_study_placement.py` on the saved placement operands and measure
eligibility across the input. The research bound is at most 1/1024 of a pixel at
576 DPI, expressed in physical PDF points. Keep source paths, clips, drawing
order and retained content under their own structural checks. A geometric pass
only qualifies a placement for rendering tests. It cannot replace the frozen
appearance screen, protected-detail review or speed measurements.

Build the structurally verified research candidate with
`tools/vector_study_candidate.py`. It uses a distinct placement manifest, keeps
native annotations at the explicit fallback positions, and verifies the packed
file's saved operands, clips, drawing and retained navigation. Run a document
screen against the original. Screen converted pages first, attribute failing
pixels where possible, then allow one rebuilt candidate. Check the selected
artifact on every page and include detail and layer checks on changed pages.
Use Direct while research verification or performance evidence is open.

The bounded-inline recipe may inline independently eligible source Form bodies.
Verify the literal path, pen state, original clip, layer, order and the same
bounded placement. Both grouping variants use the same appearance and timing gates.

1. **Freeze inputs and scope.** Verify the source, normalized snapshot, accepted
   Direct control and existing failed-exact Form-call candidate against their saved
   hashes and code/tool identities. Reuse the completed control. Before rendering,
   select a few dense pages and representative protected marks, and record the
   quality and performance rules in a fresh ignored run directory. An earlier
   exact failure remains recorded under its original policy.
2. **Validate the study-copy quality gate on generated fixtures.** Reuse P16
   [small-writing controls](#p16-c--calibrate-preservation-of-small-writing-before-simplifying-it)
   and the static-ink structural proof. Use aligned local ink comparisons to accept
   bounded edge changes and reject missing dots, thin image bars, changed clips,
   reordered overlap, altered opacity, hidden-layer changes and lost links or OCR.
   Calibrate and freeze the tolerances before judging the notebook. A whole-page
   average cannot substitute for checks of the changed runs and smallest marks.
3. **Screen the existing vector candidate before rebuilding.** Reuse the Form-call
   candidate when its hashes and matching verifier evidence are available. Compare
   the selected pages against the original, using PDFium and PDF.js, print mode
   and detail crops. Independently check original path bodies, placement, clip,
   compositing, layer membership, paint order and retained annotation positions.
   Investigate differences outside the approved ink edges. Keep the accepted
   Direct result if these screens fail. Sampled pages establish feasibility only.
4. **Change the recipe only if the screen identifies a fixable gap.** Reuse
   `annotation_ink.py` and the saved-run verifier. Group eligible consecutive
   opaque appearances in place, preserving unsafe annotations as barriers. Move
   eligible leading ink into page content only where the existing prefix proof
   applies. Preserve image-backed marks and missing-appearance stamps in their
   original positions. Use zero point removal. Preserve layer membership in the
   first treatment. Evaluate an explicit freeze-visible-layers variant separately
   only if active layer handling is shown to matter and visibility can be proved.
5. **Qualify the benefit.** Once the screen passes, run whole-document structural,
   appearance and detail checks under the frozen study policy. Review the changed
   writing and protected marks. Compare against the accepted Direct control at
   matched content scale. Preregister first visible page readiness for this
   annotation-heavy workload, with cold drawing, cached revisits and detail redraw
   as separate measurements. Use the P16-E starting gates of at least 10% lower
   cold CPU and a first-visible gain of at least 10% and 50 ms, with its sampled
   no-regression limits. Record size separately. If either quality or performance
   fails, retain Direct and record the reason. Reserve full native timing for a
   candidate that clears the cheaper structural, quality and standalone screens.
6. **Integrate after qualification.** Define a distinct opt-in vector study
   contract and recipe in `design.md`. Disclose loss of individual stroke editing
   for converted ink at review. Bind the choice, source, normalization evidence,
   output, renderer and policy to reports and recovery. Then wire the CLI, batch
   review, GUI, help and package. Require an independent holdout for general
   release qualification. Leave the slider for a later treatment whose range has
   passed calibration.

## P19: exact BOOX PDF compaction

Qualify a PDF-only baseline before adding static annotation compaction; `.note`
exports are optional references. The initial storage target is 110 MB for the
selected notebook, never an acceptance override. Current production behavior
remains defined by [design.md](design.md).

1. Inventory unique streams, annotations (including image appearances), fonts,
   OCR, metadata and unreachable objects, distinguishing encoded bytes from
   estimated object overhead. Bind original/snapshot/output hashes and tool/code
   identities in ignored private evidence. Qualify normalization and existing
   Direct against the original first. Adaptive Direct uses the verified
   current-revision normalizer for supported NeoPdf index warnings and
   incremental saves. It preserves the original history, requires a full graph
   and stream proof for the temporary snapshot, and compares the final copy
   against the original. The separate index-warning-only helper still rejects
   incremental history. Independent real-document holdout and general release
   qualification remain open.
2. Only if needed, compact consecutive eligible opaque annotation runs at their
   original array positions. Retain missing-appearance stamps, image annotations,
   highlights, comments and protected objects as ordering barriers. Reuse existing
   eligibility, placement, clipping, layers and original Form calls. Flatten only
   under the existing leading-prefix safeguards. Prove resources unreachable before
   removal. Require at least 10% additional storage reduction over normalized Direct
   before introducing this treatment into the product.
3. Extend saved-file manifest checks for explicitly proved run containers; verify
   every original body, state, placement, clip, layer, order and retained annotation
   identity independently. Add negative controls for dots, image fraction bars,
   overlap, clips, layers, OCR, links and shared resources. Require exact all-page
   PDFium/PDF.js plus high-resolution, print and detail checks. Qualify the selected
   notebook; another explicitly selected real-document holdout is required for
   general release qualification.
4. Expose only the qualified path. If compaction is needed, add default-off
   `static_ink=False` through API/CLI and a GUI option explaining loss of individual
   stroke editing in the copy. Restrict it to Direct/adaptive PDF inputs, with a
   distinct acceptance/recovery identity and counts/reasons/coverage in reports.
   Preserve existing modes. Normalization alone meeting the goal takes precedence
   over building this extra treatment.
5. Align Direct plan, preservation contract, GUI help and packaging; run focused
   and full regressions, generated interaction checks, package-byte verification
   and fresh GitHub CI before release. No rasterization, point reduction, rounding,
   brush reconstruction, OCR removal or image downsampling is included.

This is an ordered implementation plan, not a qualification claim. Private run
status and source paths remain under ignored `audit-output/`.

The internal `direct-static` research recipe and
`tools/qualify_static_ink.py` implement the generated-fixture stage of P19.
They retain annotation-array barriers and reconstruct saved run programs from
original appearances, with controls for altered clips, dots/images, OCR, links,
layers, pen states and protected references. The runner qualifies ordinary Direct
first, then measures extra static-run savings against the same original. This
does not expose the conditional public option or complete real-document acceptance.
The second real-document holdout is deferred at the user's request; general-release
qualification remains open. See the [Direct plan](quick-lossless-plan.md#existing-boox-pdf-storage-qualification-p19).

## Fresh-agent handoff for P16/P17

Start with [the current queue](#current-work-queue) and the requested milestone.
Read [design.md](design.md), [testing.md](testing.md), and
[comparison.md](comparison.md#read-the-evidence) before changing transformations
or collecting research measurements. For P16, check the recorded opacity and
small-writing controls before resuming. For P17, the source inspection and
compiler probes establish setup feasibility only.

### Locate inputs and establish the current checkout

1. Read the actual working-tree diff and check for active optimizer/comparison
   processes before touching executable files. Preserve pre-existing edits;
   historical test counts and roadmap notes do not establish this checkout's
   status. Identify a running job's owned source/code context rather than assuming
   that a readable PDF or an old `running` note proves current activity.
2. On the original machine, optional local resource locations are in
   `audit-output/research-handoff.local.json`. It records the caller-selected
   `pdf-text-extractor` directory, local generated reproduction evidence and source
   hashes. Read it as a locator, recheck files/hashes, and keep it ignored. It is
   not portable authorization or a current run verdict. Do not copy its machine
   paths or detailed reports into tracked documentation.
3. If that index or the companion checkout is absent, use the portable P16-A recipe
   below and the pinned P17-B upstream links. Request the companion location only
   when work actually needs it; independent generated tests and upstream inspection
   can proceed. Follow the companion's applicable instructions and filesystem
   permissions before editing it. No change to that other repository is implied
   by this optimizer roadmap.
4. Use the repository virtual environment and pinned dependencies described in
   README. Resolve browser/Node/qpdf/TeX tools in the current environment; do not
   copy paths or assume that a previous compiler version probe tested packages,
   model hardware, safe execution or a working notebook conversion.

### First bounded deliverable by requested track

| Request being continued | First deliverable | Stop/advance condition |
| --- | --- | --- |
| Existing optimizer and Direct work | Start from the [current queue](#current-work-queue) and the [Direct plan](quick-lossless-plan.md) | Use the relevant milestone exit criteria for explicitly requested P13/P14 work |
| Approximate coordinate or point reduction | Apply the vector decision in the [current queue](#current-work-queue), then check the relevant P16 controls | Advance only with a measurable target and the required opacity, quality and speed evidence |
| Notes-to-LaTeX research | Follow the [PDF-to-LaTeX branch plan](pdf-to-latex-plan.md). Start with the generated-fixture exporter, then qualify one local image recognizer. | Check source coverage, rebuild the exported project, and assess transcription independently of compilation. |
| BOOX `.note` conversion | P18-A through P18-E: strict vector fork, bounded archive preflight, note_to_pdf adapter, Direct optimization, and reference qualification | P18-A through P18-C complete; P18-D in progress (sampled comparison complete; independent all-page fidelity acceptance gate remains open); separate conversion contract documented in design.md |
| Public experimental option | Implement the relevant qualified research treatment first | P16-G or P17-F is conditional; no new public mode or automatic default is needed to start research |

For P16-A, the existing focused tests can be run from the root with
`.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*handwriting.py'`;
extend these with the new regression, then use the full-suite and compatibility
commands under [P16 execution](#p16-execution-commands-and-evidence-basis).

### Decisions deliberately left open

- The exact simplifier/parser implementation, its independently checked bound,
  protected-feature detector and calibrated safe tolerance remain P16 research.
  The numerical ladder in P16-C is experimental input, not a released preset.
- P17 has no selected or benchmark-qualified model. An agent may choose one pilot
  backend after inspecting available hardware and its model/code terms, testing
  generated/reference inputs and recording requirements. Do not infer cloud or
  paid-service authorization from an upstream example or from this roadmap.
- Public option names, final manifest/report schemas and companion-versus-adapter
  ownership are settled at their implementation gates. Keep one maintained
  implementation; a backend choice does not require adopting its whole UI/stack.
- Personal holdouts and review decisions need explicit input identity and applicable
  task authorization; an old dated holdout reference is not a new input selection.
  The plans do not promise that private corpus files exist in this checkout.
- Unavailable native measurements and deferred native GUI qualification remain
  pending. Continue independent code/generated work without treating them as passes
  or requesting Computer Use that the current instructions exclude.

At minimum, a research record must identify its track/phase, source/baseline/output
hashes, treatment, code/tool/model/prompt/policy identities, settings/units,
page/region coverage, completed checks and raw timing references, review state,
terminal outcome and unresolved limitations. P17 adds block-to-source anchors and
`.tex`/asset/build identities. A completion marker comes after its payload; a partial
record, missing metric or absent review cannot become an accepted result.

The existing comparison runner has a closed `PROFILES` registry and validates
tool/profile imports. An agent cannot enable a new simplifier or retypesetter by
inventing a profile in local configuration. Implement and test the research adapter
and its supported configuration, or use a deliberately scoped research harness,
before documenting its commands. Reflowed P17 content needs its own mapping-based
evaluation; do not substitute it into the runner's current page-equality checks.

## P15: repair the six confirmed audit findings

**Status: completed and release-qualified 2026-11-04.** The
[implementation walkthrough](audit-repair-walkthrough.md) covers
incremental trailer precedence, inline signature widgets, skipped retry recovery
and the setup keyboard race. Its four finding numbers are from the second audit.
The numbers below retain the original audit finding
numbers; execution order is 1, 2, 4, 3, 5, 6. Keep private reproduction files and
document-specific results in ignored `audit-output/`. Use generated fixtures for
committed regressions. Before executable changes, check for an active comparison
and preserve the current uncommitted work. No new dependencies or optimizer modes
are needed.

### P15-A — Preserve custom trailer data (finding 1)

- Extend the shared preservation check in `navigation.py` to include non-storage
  trailer entries, including entries in cross-reference streams that pypdf omits
  from its public trailer. Reuse the storage exceptions in `lossless_verify.py`;
  do not mistake file-layout changes for document-data changes.
- Trace `navigation_fingerprint` callers in legacy, direct, thorough and companion
  paths. If writer cloning drops an unsupported entry, reject that candidate;
  do not add speculative reconstruction logic or accept the loss to obtain savings.
- Add generated classic-trailer and cross-reference-stream cases with direct and
  indirect custom values. An unchanged value must pass; deletion/mutation must
  fail. Exercise the direct publication path and retain ordinary bookmark, link,
  layer and attachment coverage. Update affected verification/cache identities.
- **Done when:** no output can be published with missing custom trailer data,
  while supported storage-only changes and ordinary inputs still pass.

### P15-B — Reject all signature objects before cleanup (finding 2)

- Reuse one signature predicate across input validation and the strict comparator.
  Inspect the bounded current object inventory, including unreferenced objects and
  objects inside object streams, before transformations can remove them. Do not
  decode unrelated image/content streams just to inspect dictionary keys.
- Cover the shared `validate_input` callers and `validate_quick_input`, retaining
  encryption, field/widget, parser-warning and unresolved-reference safeguards.
  Fail closed when the inventory cannot be inspected within its limits.
- Add orphan `/Sig`, orphan signature-field and `/ByteRange` plus `/Contents`
  cases, including compressed-object storage. Assert that direct, compression-only
  and shared legacy/thorough entry points reject them before generating a copy;
  ordinary unsigned input must remain accepted.
- **Done when:** cleanup cannot conceal a signature from validation, originals
  remain intact, and no candidate is published for these inputs.

### P15-C — Bind timing reuse to the actual renderer (finding 4)

- Retain the PDF.js preflight result in `viewing_copy.py` and include its version
  and module hashes in the existing timing context. Keep Node, source/candidate,
  settings and code identities; entries lacking the new identity must miss.
- Extend resume tests: identical context reuses timing; changing the actual
  renderer through `PDF_NODE_MODULES` invalidates timing even with the same Node
  executable and repository lockfile. Final acceptance/publication must still run.
- **Done when:** a resumed speed classification cannot use another renderer's
  measurements. Direct mode remains explicit that viewing speed is not measured.

### P15-D — Recover retryable batch jobs (finding 3)

- Update `_recover_job` and cancellation handling in `batch_workflow.py` so a
  timeout or disk-budget interruption can recover the same reviewed output and
  checkpoint. Canceling review of an interrupted job must not erase recoverability.
  Define eligible states explicitly; do not indiscriminately retry every failure.
- Retain source/profile/optimizer identity checks, owned-process claims, report
  validation and output collision refusal. Thorough mode reuses only validated
  completed stages; interrupted direct mode restarts its pass as currently designed.
- Test timeout and budget exhaustion followed by reselection, interrupted-job
  review cancellation followed by reselection, and refusal after source/profile
  changes or output collisions. Align user messages with what can actually resume.
- **Done when:** eligible retries reuse their original run folder without replacing
  existing artifacts or reusing invalid evidence.

### P15-E — Validate completed companion results on resume (finding 5)

- Remove the unchecked completed-result return in `tools/run_optimization_plan.py`.
  Before returning success, validate the saved source and retained candidate files
  against recorded hashes, reusing the existing checks for incomplete resumes.
- Reject missing/changed artifacts with a clear reason; do not silently replace
  them or claim integrity from a saved boolean. Keep reports-only candidate states
  valid where no output was expected.
- Add completed-resume cases for unchanged files, deleted/changed source snapshots,
  deleted/changed candidates and missing hash evidence.
- **Done when:** a completed result is returned only for artifacts whose existence
  and identity have just been verified.

### P15-F — Keep setup and selection responsive (finding 6)

- Move dependency diagnostics and batch planning out of Tk callbacks in
  `viewing_copy_gui.py`, using its existing worker/event-queue pattern. Keep file
  pickers, review dialogs and every widget update on the UI thread. Add only the
  minimal optional planning progress callback needed to identify the current file.
- Snapshot selected settings, disable conflicting controls, restore them after
  failures, and ignore late worker results after closing the window. Never start
  an optimizer before review approval; keep active-job stop/close semantics.
- Test with deliberately blocked diagnostics/planning: UI event polling must
  continue, close must remain safe, exceptions must restore controls, and stale
  results must not enable processing under the wrong profile. Check keyboard
  operation and the two-file review flow in the native Windows UI.
- **Done when:** slow setup or file inspection leaves the window responsive and
  cannot bypass review or launch duplicate jobs.

### P15 integration and release gate

After each repair, run its focused regression tests. After integration, run Ruff
and the full unittest suite with writable local temporary storage. Follow
[testing.md](testing.md) for fresh generated direct/thorough compatibility fixtures,
all-page rendering and browser interaction checks affected by preservation changes.
Record browser checks as pending if native startup is unavailable.

Keep geometry, text, image, navigation, appearance and performance thresholds
unchanged. Invalidate saved evidence when its acceptance rules change. Verify that
unsigned supported fixtures still produce useful smaller copies where applicable;
reports-only rejection is the correct outcome when preservation is unresolved.
Do not infer rendering gains from storage savings or overlap timing with heavy work.

Align README/setup messages, tests and packaging only where behavior changes. Build
into a fresh release destination and verify packaged runtime bytes and a generated
fixture smoke run. Keep private PDFs out of fixtures and commits; additional real
document optimization requires authorization beyond the earlier read-only inspection.
Close P15 only after all six exit criteria and required release checks have evidence.

### P15 implementation notes — 2026-11-03

- `navigation.py` now retains custom classic/xref-stream trailer entries in the
  shared fingerprint and inventories up to 500,000 current objects before any
  cleanup. One signature predicate rejects orphan `/Sig`, signature fields and
  `/ByteRange` plus `/Contents`, including objects stored in object streams.
- Thorough timing cache identity now contains the PDF.js version and loaded module
  hashes returned by preflight. Direct mode remains benchmark-free. Timeout and
  disk-budget batch records are explicitly retryable at the same reviewed output;
  canceling their review no longer overwrites the recoverable record.
- Completed companion results re-hash `source.pdf` and every retained candidate
  before returning. Missing, changed or hashless artifacts fail closed. GUI setup
  diagnostics and batch planning now run off the Tk thread with snapshotted settings,
  progress events, stale-result rejection and safe close handling.
- Ruff passes. All 210 regression tests pass; one directory-symlink test is skipped
  where Windows denies creating that fixture. Fresh 27-page and interaction fixtures
  passed direct PDFium/PDF.js render checks and isolated Firefox/Zen browser checks.
  The fresh release verified 54 ZIP members and 31 installed-skill files byte-for-byte;
  its packaged optimizer published a smaller verified interaction-fixture copy.
- Native startup, background setup completion and Alt+P system-picker opening/cancel
  passed. The automation helper could not reliably target the multi-select filename
  control, so the required two-file review-dialog smoke was not completed. Keep P15
  open until that generated-fixture UI check is observed; no real/private PDF was used.

### P15 follow-up audit repair notes — 2026-11-03

- `_PreservingReader` now merges permitted xref-stream trailer entries into the
  public trailer as each revision is parsed, so newest stream values survive older
  stream and classic revisions. `test_newest_incremental_xref_stream_trailer_wins`
  covers two appended revisions, mixed classic/stream precedence, qpdf validity and
  rejection when writer cloning would drop the custom entry.
- Shared input validation again walks direct page widgets and bounded parent chains
  while retaining the current-object inventory. The direct widget, direct signed
  parent, legacy optimizer and direct-profile rejection paths are covered by
  `test_direct_signature_widgets_and_parents_are_rejected`; the separate cycle test
  proves malformed parents terminate.
- Skipping a queued recovered retry no longer replaces its saved timeout or
  disk-budget record. `test_stop_and_close_preserve_retry_checkpoint` covers both
  statuses and both stop/close paths with zero child launches and stable output and
  checkpoint paths.
- Setup now returns before changing state when the window is closed, optimization is
  running or the setup control is disabled; root Alt+S invokes only the enabled
  button. The blocked-planning GUI regression proves the original review callback
  still runs exactly once and no optimizer launches after review cancellation.
- Focused navigation, GUI/batch and direct-profile suites passed 9, 29 and 31 tests;
  the GUI suite had one Windows symlink-permission skip. Ruff and all 213 regression
  tests passed with the same single skip. Fresh direct fixtures passed 27-page and
  interaction PDFium/PDF.js rendering plus isolated-browser checks. Fresh thorough
  fixtures passed renderer checks, but the interaction browser check timed out after
  a page-2 annotation navigation landed on page 3; no gate was relaxed or bypassed.
- Windows automation was not approved to attach to the launched GUI, so the native
  two-file picker/review/start/stop smoke remains pending. No release package was
  built because P15 is not release-ready. Only generated PDFs under ignored
  `audit-output/` were exercised; no original/private PDF or existing output changed.

### P15 completion notes — 2026-11-04

- The thorough-browser timeout reproduced as delayed PDF.js `/XYZ` destination
  reflow after the target had first become visible. `settled()` now permits at most
  two measured corrections only after observing the requested target, normalizes
  `/XYZ` position with PDF.js's own viewport conversion and still requires complete
  rendering, text/annotation layers, 100 ms stability and exact source/candidate
  viewport equality. Fresh direct and thorough 27-page matrix and three-page
  interaction fixtures passed PDFium/PDF.js rendering and isolated-browser checks.
- The native Windows GUI selected two generated PDFs in one system picker, displayed
  both source/output mappings, ran them sequentially and reached 2/2 with one
  hash-valid optimized result and one honest no-improvement result. A second two-file
  run used the review Alt+S binding and main-window Alt+T while file 1 was active;
  the terminal summary was exactly one optimized and one skipped, with no second
  child launch.
- Ruff and all 213 regression tests pass; one directory-symlink test is skipped where
  Windows denies creating that fixture. Three GUI-produced reports matched their
  published output hashes or reports-only state. The final release builder verified
  55 ZIP members and 31 installed-skill runtime files byte-for-byte.
- A clean extracted ZIP created its private environment, installed pinned Python and
  PDF.js dependencies, reported zero npm vulnerabilities and published a smaller
  generated interaction-fixture copy with matching report/output SHA-256 and complete
  all-page PDFium/PDF.js verification. No private PDF was used, no original was
  modified, and no acceptance threshold or public interface was relaxed.

## P16: approximate handwriting research and conditional product option

**Status: planned; procedure adopted 2026-11-04.** No point simplifier, curve fitter
or approximate public option is implemented by this roadmap update. The hypothesis
is that removing redundant path segments can improve first rendering and redraws
beyond exact inlining/packing. Point-count reduction, smaller bytes and fewer PDF
commands are explanatory measurements, not evidence of a rendering speedup.

Execute P16-A through P16-E in order. P16-F is conditional on the measured limits
of point reduction; P16-G requires a useful, qualified treatment from P16-E or
P16-F. P16-H lists later extensions with explicit entry conditions. P13/P14's
applicable state/resource and automated acceptance checks are prerequisites for
reuse; deferred native qualification remains deferred, never an inferred pass.
Do not add these features to routine direct jobs while research is incomplete.

### P16 scope, ownership and evidence

The resource scan's protection budget counts structural resource nodes rather
than terminal numeric/name/string values, with a separate total visit bound.
This addresses false preflight exhaustion on large metadata without removing
Form protection or opacity checks. Focused research can require actual changed,
checked recipes through `--require-recipes`; a blocked lossy preflight then
prevents unrelated exact-only viewing timings. Failed candidate generation is
not a completed lossy experiment.

The research runner now includes `joined-rdp` controls and bounded reductions
for adjacent opaque round-capped segments with literal shared endpoints and
identical widths. It preserves gaps, width changes and dots, and independently
checks saved source-run partitions and path bounds. Exact decimal cloning,
binary ID preservation and strictly verified storage-neutral staging address
baseline-copy failures without relaxing the graph comparator. Intermediate
proof PDFs use owned temporary storage. See the focused recipe command in
[the overnight guide](overnight-benchmark.md#hypotheses-registered-before-trials).
This remains exploratory: raster edge shading, neighboring topology, clipping,
small-writing review and native/holdout qualification are not certified by a
path-distance bound. P16-D/E are not marked complete; cubic fitting remains
conditional under P16-F and production modes stay exact.

The overnight research runner can preprocess NeoPdf incremental exports into
verified current-revision snapshots. This preserves the complete current logical
graph and streams, not historical revision layout; the actual original remains
the viewing-time reference. See [the overnight guide](overnight-benchmark.md).
Production input acceptance is unchanged.

**Exploratory overnight harness (2026-11-11):**
[overnight-benchmark.md](overnight-benchmark.md) documents the runnable local
experiment in `tools/benchmark_overnight.py`: processing/packing variants,
source-relative viewing measurements, preregistered trial hypotheses, saved-PDF
path bounds and all-page visual evidence. Its research-only polyline reducer
does not complete P16-D/E: local gap/topology protection, calibrated protected
crops/print checks, semantic review and actual-document holdout qualification
remain open. Approximate candidates remain unreviewed; production rules are
unchanged. Curve fitting remains conditional under P16-F.

- Preserve the current CLI/API, exact/default modes and their acceptance rules.
  Approximate research gets a distinct transformation and quality-policy identity;
  a future supported option requires the separate design change in P16-G.
- No handwriting rasterization, OCR removal, image resampling, text rewriting or
  general PDF regeneration. Navigation, hit areas, labels, attachments, images,
  fonts, retained interactive identities, layers and non-target drawing data keep
  their existing preservation requirements. Never overwrite originals or reports.
- Research artifacts stay in fresh ignored `audit-output/` directories. Record
  source/baseline/candidate SHA-256, recipe and code hashes, versions, tolerances,
  renderer settings, hardware, coverage, raw observations and terminal status.
  Review decisions bind those identities; changing any candidate invalidates them.
- Do generated work first. Real PDFs require authorization for the specific input
  and run one document at a time. Use disposable browser profiles and owned-process
  cleanup; no Computer Use is required by this procedure. Check for active
  comparisons before changing executable code and preserve unrelated dirty work.
  Use a suitable existing checkout; a separate development branch may be named
  `codex/approximate-handwriting`, without copying the maintained implementation.
- Benchmarks, image analysis and other heavy checks run in separate phases.
  Missing dependencies, unresolved content, zero-resolution timers, failed checks
  and interrupted work retain explicit unavailable/unproven states.

| Maintained area | Planned responsibility; existing mechanisms to reuse |
| --- | --- |
| `handwriting.py`, `annotation_ink.py` | Shared opacity/eligibility proof, supported path parsing, explicit experimental transform; retain annotation safeguards |
| `geometry.py`, `navigation.py`, `lossless_verify.py` | Existing exact checks remain intact; independently check declared approximate edits and exact unaffected structures |
| `tools/pdf_characterize.py`, `tools/plan_optimization.py` | Count eligible geometry and explain skip reasons; do not automatically recommend a new family before qualification |
| `tools/compare_optimizers.py`, `tools/firefox_measure.py`, `pdfjs_benchmark.mjs` | Research-only candidate adapter, sequential measurements, true native redraw evidence and versioned records |
| `tools/comparison_metrics.py`, `tools/feature_loss.py` | Local displacement, width, topology, color and feature findings; no aggregate semantic-safety score |
| `tests/`, compatibility runners | Generated geometry, small-writing, negative-control and integration fixtures; all-page renderer checks |
| `optimize_pdf.py`, `viewing_copy.py`, `quick_lossless.py` | Public integration only at P16-G; never route approximate output through an exact manifest or relax an existing comparator |
| `batch_workflow.py`, `viewing_copy_gui.py`, release builder and documentation | Explicit future mode/review, recovery isolation, packaging and accurate user-facing claims |

Prefer existing helpers and dependencies. A separate root transformation module
is justified only if the prototype cannot remain clear beside the supported
handwriting code. The table names affected areas, not a requirement to edit every
file or build a new framework.

### P16-A — Close the legacy opacity gap

1. Trace all callers of `rewrite_handwriting`. Viewing-copy batching supplies the
   scoped `batching_contexts` eligibility set; legacy `--fast-handwriting` currently
   calls it without that proof. Reuse the shared proof for the legacy route, with
   conservative handling of duplicate-layer removal and unsupported Forms.
2. Commit a generated regression with crossing strokes under an inherited soft
   mask. It must establish that the legacy whole-page peak/mean guard can miss an
   interior compositing change, and that the repaired route leaves unsafe strokes
   unchanged or rejects the job before publication. Exercise both CLI/API callers.
3. Cover shared safe/unsafe Forms, groups, blend modes, both alpha values,
   overprint, state resets and mask/annotation/font/pattern resource references.
   Unrelated proven opaque Forms must remain eligible. Keep exact inlining
   distinct from stroke merging; do not disable it merely because batching skips.

**Exit:** focused tests and the full suite pass; the counterexample cannot publish
the altered transparency; originals, shared resources, existing callers and
output cleanup remain intact. Repairing this gate is independent of whether P16's
approximate experiment succeeds.

**Portable reconstruction recipe:** reuse `make_boox` from
`tests/test_handwriting.py` to obtain a 200-by-200-point page and its `/FFT0` Form.
Retain that Form's recognized opaque local `/GS` state and `HEADER`, but replace
its body with these two separately painted round-capped strokes:

```text
10 w 20 20 m 80 80 l S
10 w 20 80 m 80 20 l S
```

Add a separate mask Form with `/BBox [0 0 200 200]`, an empty resource dictionary,
`/Group << /S /Transparency /CS /DeviceGray /I true >>`, and body
`0.5 g 0 0 200 200 re f`. Reference it through a page ExtGState named `/Masked`
whose `/SMask` is `<< /S /Luminosity /G MASK_FORM_REFERENCE >>`. Set page content
to `q /Masked gs /FFT0 Do Q`; do not retain `make_boox`'s duplicate-layer page
commands or add a local `/SMask /None` reset to the pen Form. Write/reload the PDF.

Before repair, legacy `optimize(..., fast_handwriting=True)` batches the crossing
and can publish a lighter interior intersection; its whole-page peak/mean guard
does not check the edge band. The scoped proof must report inherited `/SMask`,
and viewing-copy batching must leave it unchanged or reject it. Check PDFium and
PDF.js for interior differences, then assert the repaired legacy route cannot
publish them. Avoid fixed pixel-count assertions tied to one renderer version.
This fixture is generated and needs no original personal PDF or chat attachment.

### P16-B — Freeze the experiment and identify real opportunities

1. Inventory generated sources with the existing characterizer. Separate
   multi-vertex stroked paths, separately painted two-point segments, curves,
   variable-width runs, filled outlines, image stamps, annotations and raster
   content. Record reachable invocation counts, decoded path bytes, point/segment
   counts, paint calls, local widths, transforms and opacity skip reasons.
2. Define the first supported subset: recognized opaque positive constant-width drawing
   runs with resolvable resources, transforms, clipping and paint order. Keep
   device-dependent hairlines, variable widths, filled outlines, live annotation
   rewriting and unresolved structures unchanged. A document with no supported opportunity reports that
   result before expensive candidate rendering.
3. For each document, freeze its immutable original and best fully verified exact
   baseline; use the original if no exact candidate qualifies. Verify the baseline
   under its own existing policy. Record all eligible exact baselines and selection
   rules so choosing a weak comparator cannot manufacture an improvement.
4. Freeze the treatment table below, quality policy, target viewing operation,
   renderer versions, viewport/device scale, sample pages, tolerance ladder and
   run budget before inspecting candidate timings. Characterize every page; timing
   samples include page 1, source-only slow/dense pages and representative small
   writing. Do not choose pages from candidate results.

| Treatment | Purpose |
| --- | --- |
| Original | Source reference and absolute behavior |
| Best accepted exact copy | Primary incremental-benefit comparator |
| Existing opacity-qualified batching | Distinguish paint-call savings from point reduction |
| Zero-tolerance experimental control | Prove the new path is a no-op when no reduction is requested |
| Point reduction alone | Isolate fewer vertices from other transformations |
| Point reduction plus qualified batching | Measure the combination, with the same packing settings |
| Curve fitting, only after P16-F opens | Determine whether fewer curve commands actually beat line reduction |

Generate each treatment from the immutable source using its declared recipe; do
not repeatedly simplify a previous approximate output. Record packing separately
and hold it constant across comparable treatments. Existing experimental/legacy
output is a comparator, never an assumed quality-approved baseline.

**Exit:** a versioned experiment manifest and an opportunity report explain every
planned treatment, page, bound and skip. No-op, already-efficient, raster-only and
unsupported inputs are represented, not silently removed from the denominator.

### P16-C — Calibrate preservation of small writing before simplifying it

1. Generate deterministic paths with known dimensions and expected topology:
   straight oversampled lines; smooth arcs; cusps; open/closed loops; self-crossings;
   narrow gaps; touching strokes; short pen lifts; zero-length dots; repeated points;
   and widths spanning the supported range. Include dense and already-minimal cases.
2. Add text-like and mathematical groups at several physical sizes: `e/c`, `o/c`,
   `1/l`, `rn/m`, decimals, primes, accents, subscripts, exponents, minus/equality
   signs, fraction bars, arrows and small looped letters. Treat these as labelled
   shape controls, not an OCR-based guarantee about arbitrary handwriting.
3. Exercise translation/scaling, rotation, shear, page boxes, `UserUnit`, clipped
   extents, optional layers, shared calls and mixed image/text/OCR pages. Unsupported
   transforms must skip explicitly rather than misapply a tolerance. Add resource
   cycles, malformed paths, signatures, encrypted inputs and publication races.
4. Build deliberately damaged controls: delete a decimal or short bar, open/close a
   loop, join letters, break a stroke, move a superscript, thin/thicken ink, fade a
   color and alter mask overlap. The checker must detect the labelled failures.
   Exact structural rewrites and zero-tolerance controls must remain accepted.
5. Reuse the existing local foreground metrics at all supported thresholds. Record
   physical-unit displacement, width changes, matched coverage, missing/added
   components, loops and joins, color/contrast and raster quantization. Foreground
   is not automatically handwriting-only. The existing 0.1 mm skeleton matching
   radius is a measurement parameter, not an acceptance tolerance.
6. Select a small research ladder, initially zero, 0.01, 0.025 and 0.05 mm maximum
   path deviation, further capped at 10% of the local minimum stroke width and
   relevant gap. These are proposed calibration inputs, not validated safe presets.
   Convert through page units and every invocation transform. If width, gap,
   visibility or a conservative bound cannot be established, preserve that run.
   Freeze the resulting policy before held-out testing; do not tune on failures.

**Exit:** known harmful controls are rejected, exact controls pass and unresolved
cases are exposed. Every supported tolerance has documented limits. Whole-page
similarity, OCR agreement, average displacement and point counts cannot certify
that small letters or mathematical meaning stayed the same.

### P16-D — Implement bounded point reduction as a research treatment

1. Start with redundant-point removal on supported constant-width line paths using
   an error-bounded polyline algorithm. Preserve endpoints, closure/winding,
   protected corners/cusps, dots, tiny components, crossings, narrow loop necks,
   width changes and disjoint subpaths. Skip ambiguous regions instead of inventing
   a pen-up, pressure or stroke identity from matching endpoints alone.
2. Distinguish paths already painted as one connected stroke from BOOX exports
   composed of separately capped/painted segments. First implement the former.
   Reconstruct the latter only as a separately labelled treatment after proving
   its supported grammar/continuity and bounding its actual stroked envelope,
   including caps and joins. If no safe reconstruction is established, report no
   opportunity for those exports; do not silently join segments to force a gain.
3. Keep literal retained coordinates and widths; do not add global coordinate
   rounding or pressure averaging. Copy resources before editing, retain external
   drawing/layer order and preserve clipping. A Form shared with any unsafe context
   stays unchanged in this first version; cloning is deferred to P16-H.
4. Write a manifest for each changed run: source/output body hashes, resource and
   invocation identities, original/result point and paint counts, protected indices,
   tolerance/units, algorithm version and claimed error bound. Record skipped runs
   and reasons. Read the saved PDF back; in-memory counts are insufficient.
5. Verify independently from saved source/output paths. Bound deviation in both
   directions, check stroke envelopes/caps/joins and preserved topology, and
   compare unaffected drawing/resource graphs and PDF functions exactly. Do not
   reuse the simplifier's own decision as its proof, blanket-ignore changed Forms,
   normalize approximate geometry as exact, or call dense sampling a certified
   continuous-path bound. Unproved bounds make a treatment ineligible.
6. Test deterministic output, tolerance boundaries, transformed/shared invocations,
   bounded work, no-op behavior, parser errors, interrupted writes and changed-source
   rejection. The zero-tolerance control leaves target path bytes unchanged. Keep
   the new treatment in the research adapter; no public flag is required yet.

**Exit:** generated positive cases remove points within the independent bound;
negative cases retain protected features or fail closed. Existing exact-mode tests
still pass without altered thresholds. Fewer vertices are not yet a speed claim.

### P16-E — Run the quality/performance experiment and decide whether to proceed

1. Run focused regressions, then the full suite and existing exact/direct generated
   compatibility checks. Produce fresh experimental fixtures and completion records.
   New experimental runner stages must be implemented and documented before their
   commands are presented as runnable; existing runners do not test simplification.
2. Do a structural/syntax screen and coarse all-page appearance/feature check before
   timing. Then release all readers/workers. Measure qualified treatments sequentially
   before expensive crop/metric analysis, avoiding concurrent heavy work. Finish
   full quality evaluation before issuing any recommendation.
3. Measure standalone PDF.js operator preparation, cold-render CPU/wall time and
   cached drawing separately. Use fresh processes and alternating/rotating treatment
   order; three repetitions extend to five for noisy or close results. Never add
   preparation and cold-render timings or include optimization/verification time as
   viewing latency. Retain startup/load and optimization costs separately.
4. Use the native Firefox protocol in [comparison.md](comparison.md#read-the-evidence)
   for first visible render, cached page revisits and real page-width/100%/200%
   canvas/detail redraws. Freeze hardware, browser/viewer identity and preferences.
   CSS-scaled previews, no-op zooms and readiness polling are not completed redraw
   timings. Native unavailability stays unavailable; standalone PDF.js cannot
   establish a native-viewer result. Record sampled process-tree RSS as sampled
   memory, not peak memory.
5. On every changed page, compare PDFium at 144/288 DPI and PDF.js at width 1404.
   Add print checks and true 576-DPI crops for every flagged/protected small-writing
   region, plus predetermined unflagged controls. Compare in source coordinates
   without alignment/warping, across the normal zoom range; record background and
   alpha settings. Keep current exact gates for unchanged pages/structures. The
   approximate policy is distinct from today's one-pixel edge-shading guard.
6. Index all changed pages and flagged regions with source/candidate views, overlays,
   local metrics and review status. A reviewer checks every changed page at readable
   zoom, all small/protected marks and flagged crops. Missing coverage or ambiguous
   writing stays unproven. Human review of changed writing is required for research
   acceptance; no language model, OCR score or aggregate metric replaces it.
7. After generated calibration, freeze the implementation/policy and test authorized
   whole-document holdouts not used for tuning. Include dense notes with small math,
   mixed/raster-heavy pages, shared resources and a low-opportunity control where
   available. Report unavailable categories rather than fabricating corpus coverage.
   A failed holdout returns to implementation and requires a new untuned holdout;
   it must not be turned into a successful run by loosening its limits.

**Planned go/no-go criteria:** quality and independent non-target preservation must
pass before performance matters. Require at least 10% lower aggregate median
cold-render CPU than the best accepted exact baseline, plus at least 10% and 50 ms
lower median latency for the preregistered slow native viewing operation. Retain
the existing no-regression limit (the greater of 10% or 50 ms) on each sampled
cold/cached/zoom latency against both source and exact baseline. Show raw runs and
uncertainty; unresolved timer/noise or missing native evidence cannot qualify.
These are proposed P16 experiment gates, not changes to production selection.

**Exit:** a completed, hash-bound report labels each treatment useful, no worthwhile
gain, quality failure or unproven/unavailable. Report worst pages, eligible/changed/
skipped coverage, point/paint changes, bytes, CPU, each latency operation, sampled
memory and reviewer findings separately. An approximate copy that only saves bytes
does not justify a rendering feature. If no treatment qualifies, close the experiment
with that result and retain the exact path; do not build a public option by default.

### P16-F — Conditional curve fitting

Open this work only if P16-E shows that supported path processing remains material
and an opportunity remains after line reduction. Fit bounded curves to eligible
opaque runs, preserve the same protected features and independently verify the
continuous geometry/stroked envelope. Curves are subdivided by renderers, so fewer
PDF commands alone do not establish reduced rasterization work. Repeat the full
P16-C/E controls, measuring against point reduction as well as the exact baseline.
Do not add curve fitting if it offers no repeatable incremental viewing benefit.

**Exit:** an independently checked curve treatment clears the same quality and
performance gates, or is explicitly deferred/rejected with its limiting evidence.

### P16-G — Conditional opt-in product integration and delivery

1. Before changing product behavior, specify the separate approximate contract in
   [design.md](design.md): supported content, calibrated limits, required human
   review, unavailable/unproven states, performance gates and publication policy.
   The initial contract requires hash-bound review of changed writing before
   publication; automate approval only after a separately justified future policy.
2. Add one explicit experimental selection through the existing CLI/API and reviewed
   batch plan. Preserve defaults and old caller signatures; reject incompatible
   combinations. Keep tolerance presets limited to qualified values. Distinguish
   generation of private research artifacts from publishing a reviewed viewing copy;
   unresolved quality produces reports only and retains the original/exact baseline.
3. Version recipe/checkpoint/report contexts with algorithm, tolerance, baseline,
   quality-policy, reviewer decision and renderer identities. Prove that approximate
   artifacts cannot satisfy exact-mode recovery or reuse another tolerance's review.
   Final source/output hashes, browser/function checks and exclusive publication
   remain mandatory. Browser appearance evidence must explicitly use the new policy
   while navigation/interactions retain exact checks; do not weaken shared checks.
4. Exercise API/CLI compatibility, batch failure isolation, cancellation, recovery,
   missing dependencies, source mutations, collisions, cleanup and reports-only
   outcomes. Align the new mode's scope in AGENTS.md and README, relevant launchers/
   GUI labels, tests, fixture runners and release packaging together while retaining
   the exact-mode rules. Disclose modified geometry and reviewed coverage;
   do not describe approximate output as lossless or universally word-preserving.
5. Run the full suite, new calibrated fixture matrix, all-page/print/detail/function
   and code-driven browser checks, then a fresh authorized holdout. Package to a new
   destination with the existing builder, verify maintained-source/ZIP/skill bytes,
   and test a clean extracted install. Honor any still-deferred native GUI work;
   list it as pending rather than substituting generated render success.

**Exit:** a supported, explicit option has a documented preservation/review contract,
repeatable measured benefit, isolated recovery, verified packaging and honest limits.
Do not promote it to a default as part of P16.

### P16-H — Additional features, only when evidence identifies a remaining cost

| Deferred feature | Entry condition and required additional tests |
| --- | --- |
| Per-invocation Form cloning | Shared safe/unsafe Forms exclude material opportunities; prove copy-on-write resource identity, unchanged unsafe invocations, clipping/layers and bounded size growth |
| Variable-width / pressure-aware reduction | Constant-width treatment leaves a measured bottleneck; independently bound the full width envelope, pressure extrema, dots and joins without averaging away features |
| Filled-outline simplification | Outline-heavy supported files remain slow; preserve winding, holes, self-intersections, narrow counters and fill rules, with a separate calibrated geometry proof |
| Transparent-stroke simplification | A separate compositing-preservation method is demonstrated; add overlapping highlights, masks, isolated/knockout groups, blend/color spaces and multiple backgrounds; fixing P16-A does not authorize this |
| Automatic adaptive selection or approval | Held-out evidence supports routing and the explicit review/publication policy; prove no false-safe decision on known harmful controls, budgeted selection, honest uncertainty and exact fallback |

These are conditional backlog items, not bundled commitments. Each receives its
own implementation scope, calibration controls and measured exit before activation.
Do not add rasterization, semantic rewriting or a broad optimizer tournament to
make a point-reduction experiment appear successful.

### P16 execution commands and evidence basis

The commands below exist today and verify existing behavior; choose fresh
`P16_EXACT_NEW_NAME` and `P16_DIRECT_NEW_NAME` directories. They do not implement or
qualify the planned approximate treatment. After each executable change, run the
new behavior's focused regressions before these broader checks:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
.\.venv\Scripts\python.exe tests/run_compatibility.py fixtures --output audit-output/P16_EXACT_NEW_NAME
.\.venv\Scripts\python.exe tests/run_compatibility.py browser --output audit-output/P16_EXACT_NEW_NAME
.\.venv\Scripts\python.exe tests/run_quick_compatibility.py fixtures --output audit-output/P16_DIRECT_NEW_NAME
.\.venv\Scripts\python.exe tests/run_quick_compatibility.py render --output audit-output/P16_DIRECT_NEW_NAME
.\.venv\Scripts\python.exe tests/run_quick_compatibility.py browser --output audit-output/P16_DIRECT_NEW_NAME
```

Before P16-E, add the research adapter, generated approximate fixtures, calibrated
verifier and documented commands beside the existing maintained runners. Store a
completion checklist for each experiment: manifest/hashes; calibration and negative
controls; saved-geometry/non-target checks; renderer coverage; raw timings; local
review; terminal decision. Run summaries enter this roadmap only after completion,
with portable generated evidence and explicit limits; private details stay ignored.

Evidence behind the plan:

- [Current handwriting transformations](../handwriting.py) retain segments and
  separate opacity proof from exact inlining; [candidate generation](../viewing_copy.py)
  supplies scoped eligibility. These are the implementation baseline, not a point
  simplifier. [Historical measurements](validation.md#refreshed-rendering-measurements)
  show why storage savings cannot establish viewing gains.
- [PDF.js path construction/painting](https://github.com/mozilla/pdf.js/blob/master/src/display/canvas.js)
  and [MuPDF curve subdivision](https://github.com/ArtifexSoftware/mupdf/blob/master/source/fitz/draw-path.c)
  support the mechanism hypothesis: fewer path commands may remove work, while
  curve rasterization and unchanged compositing still require measurement.
- [BOOX Note Optimizer's decimation algorithm](https://github.com/nrontsis/boox-note-optimizer#decimation-optimization-algorithm)
  demonstrates attribute-aware point reduction with protected corners/endpoints
  for `.note` files. It does not establish a PDF speedup, compatible pressure data
  in arbitrary PDFs or semantic preservation for this project.
- [Comparison evidence limits](comparison.md#read-the-evidence) distinguish local
  foreground findings from handwriting-only/semantic proof and standalone PDF.js
  from native viewer timing. P16 must preserve those distinctions.

## P17: notes to LaTeX study-copy research

**Status: researched/planned 2026-11-04; no converter implemented or notes sent to
a recognition service.** The local companion and selected upstream implementation
files were inspected read-only. Compiler version probes establish tool availability,
not successful compilation of a notebook. Project claims and upstream sample
results below are not independently established accuracy or performance results.

The proposed output is an editable LaTeX project and a newly typeset study PDF.
Its purpose is readable/searchable notes with potentially less handwriting drawing
work. The rendering benefit is a hypothesis until equivalent content is reviewed
and measured. Original page layout, page count, handwriting, editing identity and
interactive features are not automatically reproduced by retypesetting. Preserve
the original separately and explicitly report what the derivative carries forward.

The [PDF-to-LaTeX branch plan](pdf-to-latex-plan.md) applies these research gates
to a first local pilot and records the patterns to borrow from localVault.

### P17-A — Define the contract and reuse the local companion selectively

The inspected `pdf-text-extractor` currently has:

- `pdf_extract.py`: `read_pages` uses pypdf text extraction; `extract` sends only
  pages classified as text-poor to Tesseract; `ocr_pages` renders with PDFium and
  adds an invisible text layer; `save_outputs` writes plain text and HTML.
- `pdf_app.py`: sequential document work on a background thread with a queue to
  the Tk UI. These are useful orchestration patterns, not math transcription.
- A 20-alphanumeric-character page heuristic and prose cleanup including joining
  line-end hyphens. A printed page with substantial extracted text can still have
  unrecognized handwritten equations. Do not reuse this heuristic to skip math
  recognition or apply prose cleanup to raw LaTeX/symbols.

Keep the companion's existing search/extraction behavior intact. Start with a
research adapter or a separately selected output path, not a replacement for the
original extractor or the optimizer's exact CLI. Do not copy its whole application
into this repository, hard-code a personal checkout path, or assume its ordinary
write/error behavior meets this repository's exclusive-publication requirements.
Record local source hashes and caller-selected paths only in ignored provenance.
The companion is not vendored or changed by this research update.

For the first pilot, choose one recognition backend and a small trusted template.
Output must include `notes.tex`, `notes.pdf` when compilation succeeds, an `assets/`
directory for retained figures, source-page/region mapping, compiler logs and a
content-review report. Include exact compiler/package/font identities and a build
command with portable relative asset paths. Unreviewed artifacts are drafts; do
not label them verified viewing copies or silently replace a user's original.

**Exit:** document the supported input/output contract and source-to-output coverage
rules. Preserve original wording, notation, corrections, color meaning and figure
content unless the user explicitly chooses a disclosed editorial transformation.
Unknown symbols remain marked/unresolved; the system must not solve equations,
complete proofs or silently guess missing words.

### P17-B — Implementation lessons from existing projects

| Project and inspected evidence | Reusable idea | Limit or adaptation required |
| --- | --- | --- |
| [notes2latex pipeline](https://github.com/advaypakhale/notes2latex/blob/6bbc18067e79341f7e665e2ec4e50caedc94f998/src/agent/graph.py) and [compiler](https://github.com/advaypakhale/notes2latex/blob/6bbc18067e79341f7e665e2ec4e50caedc94f998/src/compiler/compiler.py) | Sequential page recognition, rolling context/open environments, bounded generate-compile-repair loop and structured compiler errors | Compile success checks syntax, not transcription; restrict repairs to logged syntax changes and keep content review separate |
| [notes2latex-hybrid context](https://github.com/Tools-sammeng5232/notes2latex-hybrid/blob/b0a5d8537620e0cae82bd0cce8e2ba10a6b980a6/n2lh/pipeline/context.py), [strips](https://github.com/Tools-sammeng5232/notes2latex-hybrid/blob/b0a5d8537620e0cae82bd0cce8e2ba10a6b980a6/n2lh/pipeline/tiles.py) and [figures](https://github.com/Tools-sammeng5232/notes2latex-hybrid/blob/b0a5d8537620e0cae82bd0cce8e2ba10a6b980a6/n2lh/pipeline/figures.py) | Separate context, dense-page crops and source-figure placement from recognition | Measure whole-page versus crop quality per backend; preserve small marks at crop edges and independently review figure bounds; upstream thresholds are not calibrated for our notes |
| [mathocr](https://github.com/huy209vn/mathocr) | Uses Xournal++ source strokes for region extraction and tests content errors separately from compilation; detects empty/repetitive output | Its `.xopp` input and author-reported model/crop results do not establish arbitrary PDF accuracy; reliable source-stroke separation may be unavailable in exported PDFs |
| [Marker](https://github.com/datalab-to/marker#json) | Page/block JSON with structure, equations and extracted images suggests a reviewable intermediate representation | Markdown/JSON extraction is not a complete `.tex` compilation path; independently qualify handwritten math and retain source-region evidence |
| [pix2tex / LaTeX-OCR](https://github.com/lukas-blecher/LaTeX-OCR) | A formula-image-to-LaTeX component with a Python interface | It is not a whole-notebook layout/prose/figure converter; the README leaves handwriting support qualified and asks users to check predictions |

Two concrete upstream behaviors must not become our defaults:

- The [notes2latex transcription prompt](https://github.com/advaypakhale/notes2latex/blob/6bbc18067e79341f7e665e2ec4e50caedc94f998/src/agent/prompts/transcribe.md)
  deliberately reflows meaning, omits crossed-out material and does not reproduce
  color visually. Our contract must explicitly choose how these marks are retained;
  do not import that prompt as if it were a literal archival transcription.
- The hybrid project's [engine table](https://github.com/Tools-sammeng5232/notes2latex-hybrid/blob/b0a5d8537620e0cae82bd0cce8e2ba10a6b980a6/README.md#engines)
  identifies its heuristic mode as a compiling structure skeleton, not recognition;
  hybrid mode needs a real checkpoint or VLM for content. Compilation failure alone
  cannot decide which pages need escalation: empty or incorrect math may compile.

Tesseract itself [documents](https://tesseract-ocr.github.io/tessdoc/FAQ.html#can-i-use-tesseract-for-handwriting-recognition)
that it is designed for printed text and handwriting works poorly. Existing
plain-text output wrapped in a LaTeX template is a useful typed-text control, not a
handwritten-math recognizer. [Nougat](https://github.com/facebookresearch/nougat#faq)
was trained on arXiv/PMC scientific papers; do not infer handwritten-note quality
from that domain. Pin code, model weights and their separate license requirements
before selecting or redistributing a backend; keep ML dependencies out of routine
exact optimization. A small sequential controller can reuse these ideas without
adopting an upstream web app, database or agent framework.

**Exit:** select one backend for a controlled pilot with documented local/cloud
requirements, model/prompt/preprocessing identities and known missing capabilities.
Do not choose from published benchmark scores or compiler pass rates alone.

### P17-C — Build a traceable recognition-to-source pipeline

1. Snapshot and hash the authorized source; reject unsupported protected inputs
   consistently with repository policy. Inventory extracted text, handwriting,
   formulas, tables, diagrams, marginalia and layers on every page. Existing PDF
   text is evidence, not proof that handwriting recognition can be skipped.
2. Render source pages/crops with declared resolution, color and geometry mapping.
   Store source page, region bounds, reading order and crop hash for each block.
   Compare full-page and region treatments on held-out samples; neither strategy
   is universally superior. Handle overlap without dropping/duplicating boundary
   words, integral limits, fraction bars or table rows.
3. Use a small intermediate record for prose, inline/display math, table, figure
   and unresolved content. Keep raw recognition alongside corrected LaTeX and
   source anchors. Escape prose as text; retain equations in a validated math block
   instead of feeding them through the extractor's prose normalization.
4. Carry bounded previous-page context and environment state to improve continuity,
   but require new content to have source evidence. Detect missing/duplicated pages,
   empty outputs, repetitive tokens and invented continuation before compilation
   can report success. Confidence/agreement flags prioritize review, not approval.
5. Preserve source diagrams as reviewed crops/assets in the first version rather
   than inventing TikZ replacements. Verify coverage, arrows, labels, color and crop
   edges. Prefer independently verified vector crops when supported; otherwise
   disclose raster resolution. This derivative policy is separate from the exact
   viewing-copy prohibition on rasterizing handwriting.
6. Generate a minimal document with stable source anchors, editable math and a
   source-page index. Report changed pagination/layout and any source bookmarks,
   links, attachments, comments/forms or layers not reproduced in the derivative.
   Do not apply source/destination page-number equality to a reflowed document.

**Exit:** every source region has a transcribed, retained-as-asset or unresolved
record; there are no silently missing blocks. Revisions invalidate review of the
changed block and any affected context-dependent downstream output.

### P17-D — Compile code-generated LaTeX reproducibly

Use an installed TeX toolchain through an argument-array subprocess with a timeout,
owned-process cleanup and a fresh work directory. [latexmk](https://ctan.org/pkg/latexmk)
automates the required compile sequence; the inspected upstream compiler writes
UTF-8 `.tex`, runs it and parses the log. XeLaTeX is an initial candidate when
Unicode text is required; package/font support still needs a real compile test.
Keep logs and both generated/repaired sources rather than copying the hybrid
wrapper's automatic log deletion. Bound repair attempts and expose each content
diff; a repair that deletes equations or substitutes a summary is a failure.

[Tectonic](https://tectonic-typesetting.github.io/book/latest/v2cli/compile.html)
is an alternative standalone compiler with `--keep-logs`, `--only-cached` and
`--untrusted` controls. Evaluate it only if the chosen template/deployment needs it;
there is no need to install a second engine to establish the pilot.

Compiler success is independent of content correctness. Model-generated TeX is
untrusted code: disable shell escape and automatic project/user compiler configs,
restrict file access to the job and pinned TeX resources, and use bounded processes.
A temporary folder, regex cleanup or disabled shell escape alone is not complete
isolation. Provision packages separately; do not allow recognition output to trigger
unreviewed package installs or arbitrary network access. Local recognition and cloud
recognition are separate choices; remote uploads/cost require explicit authorization.
Do not import credentials or provider settings from another application's files.

**Exit:** generated known-good prose/math/figure and cross-page fixtures compile;
missing packages/fonts, invalid TeX, timeout, harmful commands, malformed paths and
failed repair have explicit outcomes. A clean rebuild from the exported `.tex` and
assets works with the recorded toolchain without developer-specific paths. Check
final-pass status, nonempty PDF, readable pages, missing glyphs, unresolved refs and
clipped/overflowing equations; an old PDF left behind is never a fresh success.

### P17-E — Qualify transcription, figures and reading performance separately

1. Start with generated known-source prose, formulas and diagrams, then authorized
   real handwriting with manually checked transcription. Include tiny subscripts,
   signs, decimal points, Greek/Latin confusions, matrices, integral bounds, units,
   crossed-out corrections, arrows/margins, colored annotations, mixed printed/ink
   pages, tables and multi-page equations. Printed controls alone cannot qualify
   a handwriting model. Freeze tuning and hold-out sets before model selection.
2. Compare page/region coverage and actual words/symbols against references. Report
   prose character/word errors, exact or carefully normalized formula matches,
   symbol/sign/subscript errors, omissions, added content, order and diagram/label
   coverage separately. Keep both per-region and document-weighted results;
   cosmetic LaTeX normalization must not hide a changed mathematical expression.
3. Add negative controls that compile: blank output, placeholders, missing equation,
   wrong inequality/sign/exponent, duplicated proof, invented sentence, missing
   diagram or shifted arrow label. Every such labelled content failure must remain
   rejected/unresolved even if the compiler and PDF renderer succeed.
4. Require side-by-side review of every changed content block and figure against
   its source crop, with explicit unresolved markers. Whole-page image similarity
   cannot validate reflowed typesetting. Reviewer acceptance binds source/model/
   prompt/`.tex`/asset/PDF hashes; later repair/reflow invalidates affected decisions.
5. Only after content/coverage qualification, measure first render, cached revisit
   and real zoom redraw in the existing standalone and native viewer protocols.
   Compare original, best exact copy and typed copy using matched source-content
   spans, not nominal page numbers when reflow changes pagination. Include retained
   diagram assets. Report conversion/compilation time, model runtime/API cost,
   review effort, bytes and viewing latency independently; a content-empty or
   simplified-summary PDF cannot qualify as faster notes.

**Exit:** a completed hash-bound report distinguishes compile success, content
acceptance, asset coverage and measured viewing benefit. Unavailable native timing
stays unavailable. The pilot may conclude that transcription/review costs outweigh
viewing benefits; no speed or semantic-preservation promise is made in advance.

### P17-F — Conditional companion/product integration

Only after P17-C/E demonstrate useful reviewed outputs, define a separate explicit
study-copy contract in `design.md`, then add one reviewed CLI/API/GUI selection.
Decide whether the maintained entry point belongs in the companion or an optimizer
adapter; keep one implementation and preserve existing text/HTML/searchable-PDF
outputs. ML/TeX dependencies are optional and isolated from exact mode. Add source
mapping/review, cancellation, progress, budget/cost, resume invalidation, exclusive
bundle publication and fresh-install/rebuild tests. Templates and assets ship with
their source; no personal checkout paths, credentials or notes enter releases.

Do not run the existing exact/geometry publication gates with weakened thresholds
or put typeset output in an exact candidate manifest. Any future automatic selection
must distinguish verified viewing copy, approximate geometry and reviewed typeset
study copy, including content-review effort and unpreserved PDF functions.

**Exit:** the user can deliberately export/rebuild `.tex` plus assets and PDF with
accurate status, review coverage and limits. Drafts and accepted study copies remain
distinct; the immutable original is always available.

## P18: BOOX `.note` to vector PDF pipeline

**Status: P18-A through P18-C completed; P18-D in progress (sampled comparison complete; independent all-page fidelity acceptance gate remains open); P18-E conversion contract documented 2026-11-14.**
The earlier chat, **Convert Note Files To PDF**, identified the starting projects.
Upstream README, license, container/model, stroke/PDF renderer, CLI and conversion
tests were inspected at [`niw/boox-notes-renderer` commit `e3964ace870c6fc2aab65996665b004705ef23dc`](https://github.com/niw/boox-notes-renderer/tree/e3964ace870c6fc2aab65996665b004705ef23dc).
The pinned fork implements `--strict` mode (raw point preservation, zero decimation,
and fail-closed rejection of raster pens, active templates, and hidden layers).
`note_to_pdf.py` provides an isolated two-stage pipeline linking strict conversion
to Direct viewing copy optimization (`quick_lossless`). Real-file qualification
against a 91-page college notebook (`ME 505.note`) confirms that Stage 2 Direct
viewing copy optimization preserves the converter's vector output stream without
regression while achieving 73–75% storage savings. Empirical tablet export comparison
(`ME 505.pdf`) was sampled across 7 representative pages without an all-page gate.
The tablet export contains 60,575 vector stamp annotations with vector appearance
streams (`/Annots` -> `/Stamp` -> `/AP` -> `/N`), not raster handwriting (the 91
embedded page images occupy only ~698 KB combined and serve as background templates);
its 440 MB size stems from isolated annotation dictionary and appearance stream
overhead, making structural optimization (inlining/flattening annotations, resource
deduplication, stream packing) a valuable target. An independent all-page tablet
fidelity acceptance gate remains open. The finalized conversion contract is documented in
[design.md](design.md#boox-note-conversion-contract-milestone-p18).

### Starting solution and boundaries

Use a small fork of **BOOX Notes Renderer**, retaining its Rust parser and PDF
backend behind one Python command adapter. Its
[MIT license](https://github.com/niw/boox-notes-renderer/blob/e3964ace870c6fc2aab65996665b004705ef23dc/LICENSE)
permits modification/distribution with its notice retained; dependency and font
redistribution terms still need an inventory before packaging. Keep Rust build
tools out of normal Python/PDF setup. Build an executable for the tested Windows
target; choose its installation path at setup, never hard-code a personal path.
Do not port the parser to Python or import an entire upstream application.

The [README](https://github.com/niw/boox-notes-renderer/blob/e3964ace870c6fc2aab65996665b004705ef23dc/README.md)
describes modern `geo_layout` notes, regular/infinite pages, pressure strokes,
images, typed text and geometric shapes. These are capabilities to qualify,
not this project's supported-input promise. Important inspected gaps:

- [Stroke rendering](https://github.com/niw/boox-notes-renderer/blob/e3964ace870c6fc2aab65996665b004705ef23dc/crates/boox-notes-renderer/src/render/stroke.rs)
  automatically decimates several pen types, infers/smooths widths and rasterizes
  charcoal. A default export is not a no-point-loss, wholly vector baseline.
- [Model assembly](https://github.com/niw/boox-notes-renderer/blob/e3964ace870c6fc2aab65996665b004705ef23dc/crates/boox-notes-renderer/src/model/mod.rs)
  omits hidden-layer items, orders translucent strokes before opaque strokes and
  has skip/default paths for unresolved content. The README explicitly omits
  template backgrounds and rejects older SQLite containers.
- [Archive loading](https://github.com/niw/boox-notes-renderer/blob/e3964ace870c6fc2aab65996665b004705ef23dc/crates/boox-notes-renderer/src/container.rs)
  eagerly loads entries without application work budgets; duplicate names replace
  earlier entries. The CLI writes outputs with ordinary overwriting writes.
- [Upstream integration tests](https://github.com/niw/boox-notes-renderer/blob/e3964ace870c6fc2aab65996665b004705ef23dc/crates/boox-notes-renderer/tests/convert.rs)
  check parsing/output basics; matching BOOX PDFs are manual references, not
  asserted appearance equivalence.

[`nrontsis/boox-note-optimizer`](https://github.com/nrontsis/boox-note-optimizer)
is a secondary format/pen-semantics reference and possible diagnostic control.
It now advertises PDF/SVG export as well as `.note` optimization, but its point
decimation is outside this baseline. The existing `boox-note/default-export`
comparison slot describes that distinct upstream workflow; do not relabel it as
our new converter or reuse its identity. Older SQLite support is a later,
sample-driven decision, not an automatic fallback to a second renderer.

### P18-A — Pin the fork and define the first supported input

1. Check the current diff and active jobs before implementation; preserve unrelated
   work and do not change executing comparison code. Start the converter work on
   an isolated `codex/` branch when implementing, reusing a suitable checkout.
2. Fork the pinned renderer, retain upstream history/notices and make only the
   strict-conversion changes below. Keep Rust changes/tests in that fork and the
   Python adapter in this repository. Record fork revision, `Cargo.lock`, Rust
   toolchain/target, build flags and executable hash; build/test with `--locked`.
   The first deliverable is a Windows build plus a generated-fixture smoke result,
   not a GUI or a release.
3. When supplied, inventory each authorized sample read-only: content hash, device
   model/firmware/export method when known, container type, notebook/page IDs,
   order/dimensions, pen types, transforms, visible/hidden layers, backgrounds,
   text/fonts, images, links/attachments and recognition/search data. Detect
   signatures/encryption/protection and unsupported variants before conversion.
4. Start with one notebook per archive and native per-page layout. Support only
   the pen/features actually qualified by samples; reject unknown ones with a
   reason. Preserve intentionally blank pages. Infinite-canvas stitching,
   multi-notebook splitting and older containers wait for demonstrated need.

**Exit:** pinned build, source inventory and explicit support/rejection matrix.
No inference that a `.note` filename identifies one stable BOOX format.

### P18-B — Make conversion strict before optimizing its output

1. Bound top-level and nested ZIP work: entry counts, individual/total decompressed
   bytes, actual bytes read, nesting and image/point/page allocations. Validate
   paths, duplicate names, offsets/lengths, IDs and finite numeric values. Do not
   extract archive-selected paths, follow external references or read arbitrary
   host paths from note metadata. Enforce bounds in the parser as well as preflight.
2. Add strict diagnostics and object accounting to the fork. Every active source
   object must map to an output item or an explicit rejection; distinguish proven
   superseded/erased history from missing live data. Turn warning-and-skip,
   silent image/font failures and unsupported pen fallbacks into blocking errors.
   Missing tile/page/layer metadata must not become a successful blank/default
   result. An empty-looking PDF and exit code zero do not establish coverage.
3. Disable geometric decimation in the baseline, including paired point/width
   reduction. Retain raw point sequences and pressure/tilt/time data for audit;
   qualify inferred pen-width models separately against device references.
   Preserve dots, loops, caps, joins, transforms, clipping and paint order. Do not
   assume translucent-before-opaque ordering is correct for every notebook.
4. Keep vector pens as vector content without per-segment annotation objects.
   Reject charcoal/textured pens until an applicable preservation contract exists;
   no silent raster fallback. Preserve source images without unreviewed resampling
   or lossy re-encoding. Reuse the backend's state coalescing/font subsetting before
   adding new storage machinery; no batching across order/alpha/clip boundaries.
5. Resolve required templates/backgrounds from verified embedded or explicitly
   supplied local assets; otherwise reject. Disable automatic CDN/font downloads.
   Pin local font identities and report substitution/missing glyphs. Preserve
   text/search content, links and other required data when present, or reject that
   input until supported. Do not imply that handwriting conversion creates OCR.
6. Preserve layer membership and visibility in PDF optional content when needed,
   including hidden content; until qualified, reject those layered inputs rather
   than treating a flattened visible snapshot as preserved. Keep the `.note`
   immutable and disclose that the generated PDF is not an editable BOOX notebook.

**Exit:** generated positive/negative fixtures prove that supported content is
accounted for and unsupported/unresolved content cannot publish. Retaining every
point alone does not prove equivalence of BOOX's proprietary pen rendering.

### P18 preservation repairs - 2026-11-15

Bookmark failures block publication unless --no-toc is explicit. Per-notebook
page mapping follows renderer order, normalizes IDs and enforces a 64-level TOC
limit. Saved outlines are reopened and verified. Custom single-canvas widths
recompute configured visual bounds; upstream and per-page bounds stay unchanged.
Density-scaled is canonical with device-native retained as an alias. P18-D
independent tablet fidelity qualification remains open.

### P18-C — Add one sequential local conversion command

Implement a separate experimental Python adapter/CLI (proposed root file
`note_to_pdf.py`) that runs the trusted fork executable with argument arrays,
timeout, owned-process cleanup and a fresh private work directory. The child
writes only there; reuse exclusive publication/hash helpers to publish checked
PDF/report bytes. Never give the upstream writer a final user destination.
Snapshot/hash the input and recheck it before publication; preserve original and
existing outputs/reports, clean partial artifacts and separate draft/rejected/
qualified outcomes. Do not open signed/encrypted inputs through another route.

Bind evidence to `.note`, optional matching device PDF, template/font hashes,
fork/build/settings, converter diagnostics, page/object mapping and output hash.
The conversion verdict and later PDF-optimization verdict are separate fields.
Keep logs and private reports under a fresh ignored `audit-output/` run folder.

First emit the direct conversion for inspection. An optional second stage may
pass it through existing Direct optimization unchanged; verify that stage against
the generated PDF using current gates. If it provides no improvement, retain the
qualified converted PDF. Passing generated-PDF-to-optimized-PDF checks cannot
prove fidelity to `.note`. Do not put a conversion in an exact-PDF candidate
manifest or fabricate a geometry signature for the different source format.

**Exit:** one command produces a traceable diagnostic PDF/report or a clear
failure, with collision, mutation, timeout, malformed-output and cleanup tests.
No default change to `optimize_pdf.optimize(...)` or existing PDF CLI modes.

### P18-D — Qualify against independent references, then measure benefit

Ask for a small plain handwriting note, a dense multi-page notebook, and a note
with the features actually used (pressure, highlighter, erased/moved strokes,
templates, layers, text/images/shapes). Matching BOOX-exported vector PDFs from
the same saved revisions are the preferred independent references; record the
user-declared pairing plus both hashes. Device screenshots or a manual tablet
comparison can resolve ambiguity but do not replace all-page reference coverage.
Without matching references, parsing/conversion smoke work can proceed, while
fidelity qualification remains open. Private samples stay ignored and out of
forks, fixtures and packages; use generated equivalents for regression tests.

1. Compare inventory/page order/boxes and independent source-object coverage.
   Check every page in PDFium and PDF.js at matched size, then high-resolution,
   print and detail views following `testing.md`. Check local missing/added ink,
   displacement, thickness and topology, especially tiny signs, dots, fraction
   bars and subscripts. Verify text, assets, navigation and layers separately.
2. Use known-source generated cases and negative controls: missing dot/stroke,
   dropped blank page, wrong width/transform, wrong highlight order, missing
   template/glyph/image/layer and unknown pen. Shared-parser agreement, whole-page
   average error or two blank renderings must not approve missing content.
   Freeze feature-specific calibration and held-out cases before qualification.
3. Treat unexplained differences as unresolved. Existing exact PDF thresholds
   remain unchanged; source-format conversion needs its own documented contract
   before product integration. Human review records residual differences without
   turning an inferred brush model into a claim of exact rendering.
4. After fidelity checks, compare matching device PDF, device PDF through Direct,
   direct conversion, and conversion through Direct (if useful). Measure conversion
   and optimization time, bytes, object/operator counts, first draw, revisit and
   zoom separately. Reuse sequential fresh-process/native measurement protocols;
   release renderers between passes and avoid competing heavy work. Smaller output
   does not establish faster viewing. Record unavailable checks honestly.

**Status / Exit:** Open / in progress ('sampled comparison complete; independent all-page fidelity acceptance gate remains open').
Completed hash-bound fidelity and measurement report, explicit supported
device/format/features and limits, and an evidence-based go/no-go. Full-notebook
Stage 2 Direct optimizer lossless verification memory bounded with 30-page PDF.js
appearance chunks; empirical comparison against tablet export (`ME 505.pdf`) was
sampled across 7 representative pages without an all-page gate. Independent all-page
fidelity qualification against tablet hardware rendering remains open.

### P18 mixed GUI integration - 2026-11-15

The GUI accepts mixed PDF/note batches with an existing converter selected via
Browse. Note options, source/renderer hashes and the conversion contract are
reviewed and validated independently of PDF jobs. Notes use strict conversion,
optional Direct optimization, distinct converted results and schema-3 restart
records without cross-run conversion reuse. Binary distribution and P18-D
independent tablet fidelity qualification remain open.

### P18-E — Conditional app integration and release

The separate conversion contract is documented in [design.md](design.md#boox-note-conversion-contract-milestone-p18),
defining input validation, strict vector pen support matrix (pens 2, 5, 15, 21, 60,
61, 2000–2999), fail-closed rejection of active templates and charcoal raster pens,
and two-stage integration with Direct viewing copy optimization.

Review distinguishes conversion from PDF optimization and reports preflight
unsupported features before launch. Recovery identity binds input kind, converter
build hash, assets, and conversion contract.

Implementation reach: root adapter `note_to_pdf.py` and fork Rust tests;
`batch_workflow.py` planning, dispatch, result/recovery validation; `viewing_copy_gui.py`
picker, dependency diagnostics, stages and review; focused adapter/batch/GUI fixtures;
README, `docs/design.md`, `docs/testing.md`, and launchers; `tools/build_release.py`
runtime/notices/hash inventory. End users do not require Cargo.

**Exit:** explicit tested `.note` conversion with honest coverage, stable PDF
callers, and documented conversion contract in `design.md`.

### P18 completion notes — 2026-11-14

- **Fork and strict vector mode (P18-A/B):** The pinned Rust fork (`boox-notes-renderer`)
  implements `--strict` mode. All geometric decimation (Douglas-Peucker point
  filtering and paired point dropping) is completely bypassed. Raw recorded points,
  pressure, tilt, and timestamps are preserved 100%. Supported vector pens:
  pens 2/2000..2999 (ballpoint/history copies), 5 (fountain), 15 (marker/highlighter),
  21 (nBrush), 60/61 (calligraphy), plus text boxes (6/16), images (19), and
  shape-tool geometry (40). Fail-closed rejection is enforced for charcoal raster
  pen 22 (`Error::UnsupportedPen`), active/unbundled templates (`Error::UnsupportedFeature`),
  hidden layers (`check_hidden_layers`), missing stroke points (`Error::MissingContent`),
  and malformed tiles. Exclusive file creation (`xb`) with atomic rollback on failure
  prevents file collisions and partial artifacts.
- **Python bridge adapter (P18-C):** `note_to_pdf.py` performs in-memory preflight
  inspection (`inspect_note`) without host extraction, verifying ZIP structure,
  page lists, shape/layer counts, and template descriptors. Subprocess execution
  runs inside an isolated temporary directory (`tempfile.TemporaryDirectory`)
  guarded by `RunBudget` timeouts and disk limits. Dual-format reports
  (`<name>.json` and `<name>.md`) and audit runs under `audit-output/` record
  complete SHA-256 provenance for source, intermediate, and published files.
- **Tablet reference comparison & optimizer preservation (P18-D in progress):**
  - *Optimizer stream preservation (91 pages)*: The 91-page PDF.js / PDFium lossless
    verification verified that the Stage 2 Direct viewing copy preserves the Rust converter's
    vector output stream without regression (e.g. Page 1: 2.24 MB -> 588 KB / 73.7%
    reduction; Page 58 pen 2000 copy: 5.44 MB -> 1.34 MB / 75.4% reduction, both passing
    all 11 lossless verification stages; all 91 pages convert in 12.99s to a 340 MB vector PDF).
    To prevent Node.js worker heap exhaustion during full-note PDF.js appearance checks,
    verification chunking breaks documents exceeding 50 pages into sequential batches of
    at most 30 pages. This strictly establishes that Direct optimization does not regress
    the converter's output stream; it does NOT establish that the converter matches the
    BOOX tablet's hardware rasterizer.
  - *Tablet fidelity qualification status*: The visual comparison against matching BOOX
    tablet export (`ME 505.pdf`) was an empirical sample across 7 representative pages,
    not an exhaustive all-page acceptance gate. The tablet export contains 60,575 vector
    stamp annotations with vector appearance streams (`/Annots` -> `/Stamp` -> `/AP` -> `/N`),
    not raster handwriting. The 91 embedded page images occupy only ~698 KB combined and
    serve as page background templates. The 440 MB size of the tablet export results from
    per-stroke annotation dictionary and appearance stream bloat (60,575 objects), making
    structural optimization of the tablet PDF (inlining/flattening annotations into page
    contents, resource deduplication, stream cleanup) a viable and valuable optimization
    target. Unsupported claims of 100% tablet hardware fidelity qualification are removed;
    the independent all-page fidelity acceptance gate remains open.
- **Conversion contract documented (P18-E):** Finalized separate conversion contract
  in `docs/design.md`. Defined input preflight, source immutability, vector pen
  support matrix, rejection policies, two-stage Direct optimization integration,
  and lossless fallback guarantees. Focused tests in `tests/test_note_to_pdf.py`
  and Rust unit/integration tests in `crates/boox-notes-renderer` pass.

## Scope and fixed boundaries

Build the first version as a companion planner/runner using the maintained tools.
Keep `optimize_pdf.optimize(...)`, existing CLI modes, production transformations
and acceptance thresholds unchanged. Automatic publication of external outputs
needs its own supported preservation proof; never fabricate an internal
transformation manifest for an external optimizer.

Retain the original on failed or unproven preservation. Reject encrypted/signed
inputs consistently with repository policy. Use source snapshots, exclusive
outputs, trusted command-prefix arrays, pinned tool interfaces, sequential tools
and documents, owned-process cleanup, and separate competitor environments.
No private uploads, cloud integrations, purchases or LLM service are required.

Lossy processing, OCR and matching `.note` workflows need their applicable user
intent and prerequisites. Evaluating lossy output does not authorize automatic
semantic approval of altered handwriting. Annotation editability loss may be
allowed for viewing copies; loss of required text/navigation/attachments is not.

## Decision flow

The input categories are non-exclusive; mixed pages may match several branches.
A risky page constrains any whole-document transformation. Each candidate is
compared directly with the immutable source, including candidates produced by a
deliberately tested chain.

```mermaid
flowchart TD
    A[PDF, objective and preservation requirements] --> B{Valid, unsigned and unencrypted?}
    B -->|No| X[Reject with reason]
    B -->|Yes| C[Snapshot and inspect every page and required feature]
    C --> D[Measure original and freeze performance samples]
    D --> E[Build a small list from applicable signals]
    E --> V[Recognized vector overhead: repository exact mode]
    E --> S[Structural waste: qpdf or MuPDF]
    E --> I[Image-heavy content: qualified image or OCR workflow]
    E --> U[Unknown or already efficient: conservative trial or original]
    V --> R[Run candidates sequentially within budget]
    S --> R
    I --> R
    U --> R
    R --> F{Required PDF functions preserved?}
    F -->|Confirmed loss| Q[Exclude and retain diagnostic evidence]
    F -->|Unproven or failed check| H[Keep unresolved and retain original automatically]
    F -->|Supported checks pass| G[All-page appearance and local stroke checks]
    G --> J{Appearance verdict}
    J -->|Confirmed damage| Q
    J -->|Changed or uncertain| K[Human review with no automatic approval]
    J -->|Eligible under preservation rules| T[Repeated timings for each operation]
    K -->|Explicitly accepted tradeoff| T
    T --> P{Useful measured benefit without disqualifying regression?}
    P -->|No| O[Keep original or try another eligible candidate]
    P -->|Yes| Y[Report qualifying choices and evidence]
    Y --> Z[Publish only through an established acceptance policy]
```

When native instrumentation is unavailable, mark viewing performance unavailable;
do not relabel standalone PDF.js measurements as native Firefox. A storage result
may still be evaluated under the applicable existing rules. The human-review
branch does not bypass production publication gates.

## Candidate-selection policy

Keep the exhaustive comparison matrix as research mode. Normal optimization
should try a bounded, explained shortlist: initially at most two applicable
conservative candidates and one explicitly allowed experimental candidate.
This proposed scheduling limit is not a quality threshold.

| Candidate family | Eligibility signal and expected benefit | Restriction |
|---|---|---|
| Repository exact inlining/conversion | Recognized Form-call or eligible annotation overhead; possible drawing and storage reduction | Preserve widths, paths, transforms, clipping and paint order; unsupported representations are ineligible |
| Repository fast-handwriting | Recognized consecutive same-width runs; fewer painting operations may help | Separate appearance-sensitive candidate; legacy shading guards are not semantic approval |
| qpdf Flate/object streams | Compression or object-packing waste; primarily storage reduction | Do not expect simplification of handwriting or infer render gains from smaller bytes |
| qpdf linearized | Progressive network delivery is the objective | Ordinary local-file rendering is a different objective; skip this branch unless relevant |
| MuPDF clean | Duplicate objects/streams and structural overhead | Retain metadata/structure and independently verify features, appearance and interactions |
| mattdesl image optimizer | Oversampled photographs or inefficient raster encoding dominate | JPEG quality 95 is still lossy; downsampling/off-page blanking require explicit review |
| OCRmyPDF | Scanned/image PDFs, with OCR only when requested | Pin/verify a no-OCR interface for optimization-only work; O1 does not make every pipeline setting lossless |
| pdfsizeopt | TeX/LaTeX or font/image-heavy storage cases | Qualify the pinned implementation; no untested viewing benefit claim |
| Ghostscript pdfwrite | Explicitly permitted broad conversion/rewrite tradeoff | Experimental; presets are not preservation guarantees |
| Acrobat Optimizer | Licensed local workflow with recorded settings | Imported, source-hash-matched outputs; verify discard/flatten settings through independent checks |
| BOOX PDF vector | Supported annotation-heavy exports | Quarantine automatic recommendation until image-stamp/fraction-bar loss regressions are resolved; do not select from filename alone |
| BOOX PDF raster | Explicit visual tradeoff or diagnostic rendering comparison | Fixed resolution may lose width detail and PDF functions; never auto-approve mathematical handwriting |
| BOOX Note Optimizer | Supplied matching `.note` and an upstream export workflow | Separate workflow; pressure, width, point reduction and export fidelity need review |

Use [comparison.md](comparison.md#adapter-references) for upstream references and
the configured/pinned interfaces. These roles are planning rules, not universal
rankings or a substitute for testing the actual tool version.

Run alternatives from the source. Chain tools only for a detected remaining
opportunity, record every step, and verify the final output against the original.
Do not repeatedly lossy-encode a candidate. Missing tools and ineligible profiles
remain visible with reasons.

## P1: read-only characterization

Implemented helper: `tools/pdf_characterize.py` (schema 2). It reuses existing
parsers and navigation helpers and inventories every page with multiple labels and
explicit coverage/confidence:

- Stroke/fill and segment/curve counts; nested/repeated Forms; transforms,
  clipping, transparency and paint order.
- Constant/varying widths, exact same-width run opportunities, dots and filled
  outlines. A filled pressure stroke may have no meaningful PDF line-width value.
  Zero annotations does not mean zero handwriting.
- Eligible annotation appearances, image stamps and protected comments, forms,
  actions and layers.
- Unique/repeated images, compressed/decoded sizes, effective placement resolution,
  bit depth, color spaces and masks. Image count alone is not a bottleneck measure.
- Existing Unicode/math/search text, bookmark hierarchy/destinations/zoom, link
  targets/hit areas, labels, attachment hashes, forms, layers and structural tags.
- Escaped resource names, inherited/nested resources and unresolved content, with
  cycle/depth guards. The known density-sampler blind spot must not decide routes.

Use original-page timings to identify performance samples. Do not infer the slow
pages, stroke representation or best optimizer solely from an application label,
pen name, first page or dominant page type.

## P2-P3: explainable planning and bounded execution

Implemented planner: `tools/plan_optimization.py` (schema 1). Its plan JSON
contains source/tool hashes and versions, profile, eligibility evidence, expected
storage effect, target viewing operation, confidence, preservation risks, cost
estimate, prerequisites and a run/skip/unavailable decision with a reason.

Implemented runner: `tools/run_optimization_plan.py` (schema 1). It verifies the
source and planned tool hashes, rechecks pinned interfaces, executes only selected
candidates sequentially under time/output-size limits, isolates failures and keeps
the original snapshot as the final fallback. Generated external outputs remain
evidence only; independent function checks cannot approve publication.

Start with deterministic mechanism-based rules. Use “uncalibrated” when no
defensible range exists. Future empirical calibration must keep whole documents
separate between calibration and evaluation, including failures and no-benefit
results. Do not build a numeric predictor from a small private sample.

Reuse the current command construction, process execution, hashing, independent
checks and reporting. No general plugin framework or rule language is needed.
For normal optimization:

1. Generate in a fresh directory within time/disk limits.
2. Check validity, page geometry and required function data.
3. Use risk-region samples to reject obvious failures early; samples cannot approve
   all-page preservation.
4. Complete required all-page and high-resolution checks and local width evidence.
5. Finish heavy analysis before timed browser passes. Use consistent settings,
   balanced order and three repetitions, extending to five under the established
   variability/close-result rule.
6. Report first open, first draw, revisits and zoom separately, including regressions.
   A smaller file or a faster first draw cannot cancel missing content or a
   disqualifying zoom regression.

Research mode still measures diagnostic/lossy profiles when requested. It must not
silently prune the full matrix. Keep production CPU-selection rules distinct from
native-browser comparison evidence; changing those rules is a separate decision.

## P4: width and feature-loss evidence

The comparison-only metrics now provide the evidence below. They remain
descriptive and do not create an automatic acceptance score:

- Source/output width distributions; signed p05/median/p95 and absolute p95 changes.
- Both-side matched skeleton coverage, unmatched strokes and matching radius.
  Small changes among surviving matches cannot excuse deleted strokes.
- Source-derived local regions and width bins, including thin strokes, dots,
  fraction bars, crossings, endpoints, joins, loops and filled outlines. Never
  discard small components as noise.
- Worst-region evidence, contrast/color changes, all three luminance thresholds
  and threshold sensitivity, alongside page/document summaries.
- General source-feature coverage beyond recognized ONYX image-stamp rectangles.
- Function inventories with item counts/hashes and “absent in source” distinct
  from preserved. Category pass counts are not percentages of content retained.

Nominal pixel pitches at 144/288/576 DPI are about 0.1764/0.0882/0.0441 mm.
Use actual rendered geometry. The 0.025/0.05/0.1-mm tolerances are below one pixel
at 144 DPI; those masks do not resolve separate subpixel shifts. Even 576 DPI does
not directly resolve 0.025 mm. Report quantization and matched coverage rather
than implying physical accuracy from decimal places.

Topology differences are potential defects until corroborated. Keep PDF-function
loss and visible-content loss separate; do not produce a combined quality score
or automatically certify mathematical meaning.

## P5-P6: efficiency, recovery and qualification

The implemented evidence cache keys original renders/metrics by source hash, page/crop,
renderer/version, geometry, resolution, background, thresholds and metric version.
Reuse candidate timing only for exact verified byte identity and matching context;
equal sizes or one matching page are insufficient.

Keep append-only operation records. Add versioned completion markers and tested
resume/invalidation later. Never reuse incomplete verification. Log stage costs
and distinguish timeout, budget exhaustion, unavailability, unproven preservation
and no improvement. Index every flagged region and reuse crop work without silently
reducing required coverage.

Verify actual cache hits versus evicted/re-rendered pages, including delayed detail
rendering after scroll on long documents. Keep zero-resolution timings unresolved.
Do not run other heavy checks alongside browser measurements.

## Ordered delivery checklist

This checklist records milestone status and exit criteria. Follow the
[current work queue](#current-work-queue) for priority. An open item closes
when its required evidence is recorded.

- [x] **P0 — Review complete comparison evidence (completed 2026-10-21).** Repeated per-operation results,
  independent functions/appearance and local width review; timeouts and unfinished
  checks remain explicit. Do not promote partial-run rankings to a routing policy.
- [x] **P1 — Characterization (completed 2026-10-21).** Fixtures distinguish annotation/page vectors,
  varying widths/filled outlines, escaped/shared/inherited resources, clipping,
  transparency and mixed pages.
- [x] **P2 — Planner (completed 2026-10-21).** Explain selected, skipped and unavailable candidates;
  identify expected mechanism and uncertainty without invented gain percentages.
- [x] **P3 — Companion execution (completed 2026-10-21).** Source integrity, exclusive outputs, pinned
  prefixes, budgets, cleanup, failure isolation and original fallback all pass.
- [x] **P4 — Metric coverage (completed 2026-10-21).** Calibrate thinning/thickening, blank/missing masks,
  tiny symbol/fraction-bar loss, color/fading, translation and resolution effects;
  equivalent structural rewrites remain unproven rather than falsely lost.
- [x] **P5 — Cache/resume (completed 2026-10-21).** Prove dependency/hash invalidation, interruption recovery,
  bounded checkpoint growth and refusal to reuse incomplete operations.
- [x] **P6 — Qualification (completed 2026-10-23).** Compared shortlist results with
  exhaustive generated and authorized whole-document holdouts. Recorded missed
  useful candidates and zero false-safe recommendations without broadening routing.
- [x] **P7 — Qualification breadth (completed 2026-10-23).** Reused the hash-matched
  targeted P0 review to verify both planner selections on 44 authorized handwritten
  pages without rerunning the document or treating unresolved candidates as safe.
- [x] **P8 — Decision quality (completed 2026-10-24).** Compare the selected shortlist's best verified
  outcome with the exhaustive Pareto set per objective. Distinguish material regret
  from redundant safe alternatives and objective-mismatched profiles.
- [x] **P9 — Opt-in product integration and release (completed 2026-10-25).** After P8, design an
  additive public CLI/API path, preserve all current modes and fallback behavior,
  then align documentation, launchers, packaging and release verification.
- [x] **P10 — Safe Windows batch foundation (completed 2026-10-25).** Review and confirm an
  immutable source/output job plan, run one production optimizer child at a time,
  expose explicit lifecycle states and prove failure isolation and safe stop behavior.
- [x] **P11 — Recovery and production efficiency (completed 2026-10-25).** Reuse only exact, completed
  P5-style evidence across retries/restarts; invalidate on source, tool, code,
  renderer or acceptance-context changes and never reuse incomplete publication.
- [x] **P12 — Windows product hardening and release (completed 2026-10-26).** Complete accessibility,
  dependency diagnostics, generated-fixture UI acceptance, clean install/package
  validation and supportable failure reporting before calling the GUI released.
- [x] **P15 — Audit repairs (completed 2026-11-04; see detailed evidence above).** Complete
  trailer/signature preservation, renderer-bound timing, batch recovery,
  completed-result validation and responsive planning before further P13/P14 work.
- [ ] **P13 — Faster verification through reuse and bounded page workers.** Reuse
  invocation-local source signatures/renders, keep renderer handles inside owned
  workers, expose reviewed worker/RAM information, preserve sequential documents
  and fresh benchmark/browser/publication gates, and validate fail-closed cleanup.
- [ ] **P14 — Contain transparency and reject impossible browser runs early.** Let
  unrelated transparency stop only the handwriting forms whose effective paint
  context cannot be proved opaque, not the whole batching candidate. Probe source
  browser behavior once before timing, reuse that fresh source-side evidence only
  within the invocation, and report qualified candidates that fail final acceptance
  separately from a genuine no-improvement result.
- [ ] **P16 — Approximate handwriting research and conditional product option.**
  Follow [P16-A through P16-H](#p16-approximate-handwriting-research-and-conditional-product-option):
  P16-A (opacity repair & regression), P16-B (manifest & opportunity), and P16-C
  (calibration controls & small-writing verifier) completed and verified 2026-11-05;
  P16-D bounded point reduction in research and subsequent quality/performance
  experiments remain queued. Existing exact modes and their gates stay unchanged;
  no meaningful gain is a valid exit.
- [ ] **P17 — Notes to LaTeX study-copy research.** Follow
  the [branch plan](pdf-to-latex-plan.md) and
  [P17-A through P17-F](#p17-notes-to-latex-study-copy-research). Build the
  generated-fixture exporter, then qualify local image recognition and review
  mathematical content independently of compiler success. Compare viewing
  benefit after content acceptance.

- [-] **P18 — BOOX `.note` to vector PDF pipeline.** Follow
  [P18-A through P18-E](#p18-boox-note-to-vector-pdf-pipeline): pinned Rust fork
  with strict raw-point vector preservation, implemented isolated `note_to_pdf.py`
  adapter, verified Stage 2 Direct optimizer lossless stream preservation across all
  91 pages of `ME 505.note` with 30-page PDF.js chunking, and documented the conversion
  contract in `docs/design.md`. P18-A through P18-C completed; P18-D in progress
  (sampled comparison complete across 7 representative pages; independent all-page
  tablet fidelity acceptance gate remains open).

### P0 progress notes — 2026-10-18

- **Started:** Read the production acceptance rules, then inspected the newest
  comparison checkpoint, progress log and existing cutoff assessment before
  considering implementation work.
- **Analysis:** The comparison is still active and remains in repeated native-viewer
  timing. Its latest checkpoint is `running`; the prior cutoff assessment records
  one timeout and explicit untested profiles. Independent preservation and local
  width/thickness analysis have not started, so there is no supported winner or
  routing rule yet.
- **Stopped:** P0 remains in progress. No executable file was changed during the
  active comparison. Resume after the run has a final status, completed records
  and hashes; then review first draw, revisit and zoom separately and complete the
  independent preservation and local-width checks before closing P0.
- **Follow-up, 11:59 EDT:** The last checkpoint is still marked `running`, but no
  record or progress entry has been written since 06:11 EDT, the recorded execution
  session no longer exists, and no final results or report was produced. Treat this
  run as interrupted or stalled, not active and not complete.

### P0 completion notes — 2026-10-21

- **Started:** Reused only hash-matched source/candidate files and complete
  append-only Firefox records from the interrupted run. Added a focused reviewer
  with immutable per-candidate, per-page and per-detail completion files so an
  interrupted review can resume without reusing incomplete work.
- **Analysis:** Three complete repetitions were reviewed separately for first
  visits, revisits, fresh sessions and zoom. Zero-duration revisit observations
  remain unresolved, and the earlier production viewing-copy timeout remains
  explicit. Independent PDF-function checks, all-page 144-DPI comparisons and
  source-selected 576-DPI local-width evidence were completed for exact inline,
  fast handwriting, qpdf Flate and packed MuPDF.
- **Findings:** Exact inline and qpdf passed all 14 independent function checks and
  were pixel-exact on 44/44 pages plus their 576-DPI details. Fast handwriting had
  two unproven function signatures, only 3/44 exact pages and severe change in its
  selected worst detail; it is excluded from automatic routing. Packed MuPDF was
  pixel-exact but retained two unproven function signatures, so it also remains
  ineligible for automatic publication.
- **Stopped:** P0 is complete as an evidence review, not a universal optimizer
  ranking. The private report and hashes remain under ignored `audit-output/`.
  All 110 repository tests passed using a writable repository-local temporary
  directory. P1 may now continue without promoting unresolved revisit data or the
  rejected width-sensitive candidate into routing policy.

### P1 progress notes — 2026-10-18

- **Started:** Mapped existing parsing and preservation helpers, their callers and
  the generated compatibility fixtures while the comparison continued running.
- **Analysis:** The smallest first implementation slice is a standalone read-only
  `tools/pdf_characterize.py` plus one focused generated-fixture test. It can reuse
  `reader_for`, `validate_input`, `Graph` and `ContentStream`; no production API,
  optimizer mode, comparison-runner path, configuration or export needs to change.
  The initial report should cover every page, label unresolved structures explicitly
  and distinguish page vectors, Form calls, annotations, images and mixed content
  before adding finer routing signals.
- **Stopped:** Implementation remains paused because P0 has no completed comparison
  result. The comparison is no longer advancing, but its stale `running` checkpoint
  is not completion evidence; executable files remain unchanged meanwhile.

### P1 implementation notes — 2026-10-20

- **Started:** Confirmed the comparison was no longer running, kept production
  interfaces out of scope and implemented the standalone read-only first slice.
- **Analysis:** `tools/pdf_characterize.py` now validates the source with existing
  policy, checks its hash before and after inspection, inventories every page and
  labels page vectors, Form XObjects, annotations, images, text and mixed content.
  It records repeated Forms, transforms and clipping, guards Form cycles/depth and
  reports partial coverage, low confidence and explicit issues instead of silently
  treating unresolved content as characterized.
- **Completed:** The focused generated fixture covers page vectors, nested image
  resources, repeated and cyclic Forms, annotations and mixed content. The existing
  27-page generated compatibility PDF completed with 27/27 pages covered. The
  focused test and all 108 repository tests passed; the full suite used a writable
  repository-local temporary directory because the sandbox blocks the system temp.
- **Stopped:** P1 remains open for width/run opportunities, filled outlines,
  detailed image properties, inherited/escaped resources and full navigation and
  interactive-feature inventories. The first slice is not connected to routing,
  optimization, publication or packaging.

### P1 completion notes — 2026-10-21

- **Started:** Extended the read-only helper to schema 2 without changing any
  production transformation, acceptance threshold, CLI mode or Python API.
- **Analysis:** The characterizer now counts actual nested/repeated Form
  invocations under an explicit operation limit; paths, strokes, fills, curves,
  dots, filled outlines, transforms, clipping, transparency, paint order, declared
  widths and exact same-width batching opportunities. It distinguishes individual
  eligible annotations from the ordered convertible prefix and inventories image
  storage/decoding, masks, color spaces and placement DPI. Document-level evidence
  covers text, bookmarks, destinations, links, labels, attachments, forms, actions,
  layers, structural tags and a navigation signature. Absent, partial and failed
  categories remain distinct.
- **Completed:** Generated tests cover page and annotation vectors, varying widths,
  filled outlines, escaped/shared/inherited resources, clipping, transparency,
  repeated and cyclic Forms, images and mixed pages. The 27-page compatibility
  matrix and three-page interaction fixture reported complete coverage. The
  authorized 41-page ME303 source also completed with no partial pages. All 111
  repository tests passed using a writable repository-local temporary directory.
- **Stopped:** P1 is complete as descriptive evidence. Declared PDF widths are not
  physical thickness for filled pressure strokes; image placement can remain
  unavailable for zero-area transforms; and pages exceeding the expansion limit
  remain explicitly partial. Candidate selection and gain estimates begin in P2.

### P2 completion notes — 2026-10-21

- **Started:** Added a standalone deterministic planner that consumes schema-2
  characterization without executing an optimizer or changing production APIs.
- **Analysis:** Every candidate records its source/tool provenance, declared or
  imported version, eligibility evidence, mechanism, target operation, confidence,
  preservation risks, prerequisites and uncalibrated cost/storage estimates. Normal
  plans select at most two conservative candidates and one explicitly permitted
  experimental candidate. Partial characterization and XFA retain the original.
  P0 holds remain enforced for fast handwriting, MuPDF and BOOX rewriting; lossy,
  OCR, raster and external-note workflows require their missing intent or evidence.
- **Completed:** Focused tests prove bounded selection, experimental gating,
  unavailable-tool reporting, provenance hashes/versions and conservative fallback.
  A viewing plan for the authorized ME303 source selected repository viewing-copy
  and qpdf Flate. Its transparency evidence blocked fast handwriting despite many
  same-width opportunities. All 113 repository tests passed using a writable
  repository-local temporary directory.
- **Stopped:** P2 produces an explainable plan only. It predicts no numeric gain,
  approves no output and never bypasses preservation gates. P3 will execute the
  selected plan sequentially with exclusive outputs, budgets and original fallback.

### P3 completion notes — 2026-10-21

- **Started:** Added a companion runner that consumes the immutable P2 plan and
  creates a fresh exclusive run directory and source snapshot.
- **Analysis:** Before execution, the runner verifies source hash/size, selected
  candidate limits, maintained repository bytes or configured command-prefix hashes,
  declared versions and help interfaces. Each candidate receives a disposable input
  and separate logs. Optimization and independent function checks run in bounded
  subprocesses; output-size excess, timeouts, changed inputs and failed checks are
  isolated without aborting later candidates.
- **Completed:** Focused execution tests prove source/tool tamper refusal, exclusive
  destinations, time and size budgets, failure isolation, partial-output/disposable-
  input cleanup and original fallback. A real generated interaction-fixture plan
  executed pinned qpdf successfully and passed all independent function checks;
  its candidate remained unpublished evidence. All 114 repository tests passed
  using a writable repository-local temporary directory.
- **Stopped:** P3 never promotes external output. Successful candidates remain in
  their private run directories with `publication: not approved`; the report always
  selects the original snapshot. P4 must improve general feature and width evidence
  before P6 can qualify any broader publication policy.

### P4 completion notes — 2026-10-21

- **Started:** Extended only comparison evidence and reports; production rendering,
  transformations, publication gates and performance thresholds were unchanged.
- **Analysis:** Width evidence now includes separate source/output distributions,
  signed p05/median/p95 changes, absolute changes, a disclosed 0.1-mm matching
  radius and matched skeleton coverage in both directions. Every source component
  remains indexed with width bins, endpoints, joins/crossings, loops and geometric
  dot/fraction-bar candidates; missing and added components remain separate.
  PDF operator inventory adds filled outlines and zero-length segments without
  pretending raster foreground can identify their semantics.
- **Completed:** Page, region and document summaries retain all three luminance
  thresholds, threshold sensitivity, contrast/color changes and worst-region IDs.
  General rendered-source coverage is separate from recognized BOOX image stamps.
  Function checks now publish before/after item counts and hashes and distinguish
  absent-in-source categories from preserved categories. Calibration tests cover
  loss, additions, translation, thickness, topology, dots, bars, fading, color and
  quantization. All 115 repository tests passed.
- **Stopped:** P4 supplies evidence, not semantic certification or a combined
  quality score. Geometric dot/bar labels remain candidates, physical precision is
  bounded by the recorded pixel pitch and unresolved function representations stay
  unproven. P5 may cache only exact dependency-bound completed operations.

### P5 completion notes — 2026-10-21

- **Started:** Added one shared immutable evidence-cache primitive and reused it for
  PDFium renders, comparison metrics, native Firefox measurements and companion
  candidate completion records.
- **Analysis:** Cache keys bind source/candidate hashes, page/crop, renderer and
  version, geometry, resolution/viewport, background, thresholds, metric code and
  operation-specific context. Firefox entries additionally bind sample pages,
  repetition, order and position. Versioned completion markers are written last;
  missing, corrupt, evicted or incomplete payloads are misses and must rerender.
  Zero-duration unresolved timing observations remain unresolved after reuse.
- **Completed:** Tests prove dependency/hash invalidation, real PDFium hits,
  eviction-triggered rerender, exact-identity/order timing reuse, incomplete/corrupt
  refusal and one-entry-per-context growth. Companion execution now resumes only
  under an identical source/plan/tool/budget/runner context, cleans incomplete work,
  records stage costs and distinguishes timeout, budget exhaustion, unavailability,
  unproven preservation and no improvement. A real generated interaction run
  completed and resumed without growing its completion ledger. All 118 repository
  tests passed, including delayed detail readiness and cached-page browser checks.
- **Stopped:** Cache reuse never reduces required page, threshold, crop or browser
  coverage and never approves publication. The exhaustive research runner still
  starts a fresh output directory; a shared `--cache` may reuse only completed
  exact-context evidence. P6 must compare shortlist outcomes against the full matrix.

### P6 completion notes — 2026-10-23

- **Started:** Added a standalone qualification reader that requires one completed
  generated and one completed authorized whole-document comparison, verifies each
  plan against the exhaustive source hash and leaves private paths and reports under
  ignored `audit-output/`.
- **Analysis:** A useful exhaustive candidate is narrowly defined as independently
  strict-preserving on that document and either smaller than the source or
  nondominated for a measured operation. Repository profile aliases are compared as
  one transformation family. Missing, failed, unresolved and feature-loss results
  remain separate; there is no combined quality score or inferred universal rank.
- **Findings:** The bounded viewing planner selected qpdf Flate on both holdouts and
  both selections were strict-preservation candidates. It made zero false-safe
  recommendations. The generated holdout had six missed useful profiles: repository
  default, two held MuPDF profiles and three held image-optimizer profiles. The
  authorized handwritten holdout had three: two repository profiles and qpdf
  linearized. Both exhaustive runs classified all seven tested BOOX profiles as
  feature-loss diagnostics rather than safe recommendations.
- **Completed:** Qualification finished as `complete-with-findings`; the focused
  qualification test and all 119 repository tests passed using a writable
  repository-local temporary directory.
- **Stopped:** P6 closes the ordered implementation plan but does not approve a new
  production route or external output. The misses are per-document observations;
  held/lossy tools and progressive-delivery profiles stay gated until repeatable
  evidence and matching user intent justify a future roadmap change.

### P7 completion notes — 2026-10-23

- **Started:** Generated a fresh plan for the exact 44-page authorized source and
  matched its SHA-256 to the completed targeted P0 review before reusing evidence.
- **Analysis:** Added a minimal targeted-review input path to the qualifier. A
  selection is verified only when all recorded function checks pass, all reviewed
  pages are pixel-exact at 144 DPI and the 576-DPI detail is exact. Explicit failure,
  unresolved evidence and absent candidates remain false-safe, unresolved and
  unassessed respectively.
- **Findings:** The planner selected repository viewing-copy and qpdf Flate. The
  reviewed repository inline profile is the canonical viewing-copy family; both it
  and qpdf passed all 14 function checks, 44/44 exact page checks and the exact detail
  check. The P7 case completed with two verified selections, zero false-safe
  recommendations, zero missed useful candidates and zero unresolved selections.
- **Stopped:** This adds safety breadth, not an optimizer ranking. The combined
  qualification remains `complete-with-findings` because the earlier exhaustive
  holdouts still contain safe alternatives the viewing shortlist did not select.
  P8 must determine whether those alternatives represent material decision regret.

### P8 completion notes — 2026-10-24

- **Started:** Extended the qualification report with per-operation decision quality
  using only strict-preservation candidates and the original fallback. The comparison
  remains separate for navigation, first visit, fresh session and each zoom operation.
- **Analysis:** Material regret requires the best shortlist median to exceed the best
  exhaustive strict median by more than `max(10%, 50 ms)`, matching the existing
  sampled-latency tolerance. Zero-duration revisits and unresolved measurements are
  excluded. No combined timing or quality score is produced.
- **Findings:** The authorized two-page holdout had zero material regret across 11
  resolved Firefox operations. Its two repository misses were redundant safe
  alternatives within tolerance; qpdf linearization was objective-mismatched for
  local viewing. The 44-page review had zero regret across six aggregate operations
  and no missed safe candidate. The six generated-fixture alternatives remain
  unassessed because that comparison intentionally omitted Firefox measurement.
- **Completed:** Decision quality is `complete-with-coverage-gaps`, with zero material
  regret operations. Two focused qualification tests and all 120 repository tests
  passed using a writable repository-local temporary directory.
- **Stopped:** P8 supports bounded opt-in integration, not a universal best-tool
  claim. P9 must retain original fallback and measure each document before publishing
  a faster result; generated and broader real-document timing coverage remains open.

### P9 progress notes — 2026-10-24

- **Started:** Traced the public CLI, production viewing-copy candidate pipeline,
  planner/executor boundaries, launchers and release builder before changing product
  behavior. Existing CLI modes and `optimize_pdf.optimize(...)` remain compatible.
- **Analysis:** The research executor performs provenance and function checks but
  deliberately cannot publish. The production viewing-copy path already owns the
  required all-page appearance, PDF.js, high-resolution, Firefox interaction and
  measured performance gates, so external candidates must enter through that path.
- **In progress:** Added optional qpdf discovery through PATH or `PDF_QPDF` and its
  lossless Flate/object-stream profile as a production viewing-copy candidate. It is
  measured beside repository candidates and can publish only after the existing
  preservation, regression and final browser gates. Missing or failed qpdf remains
  an explicit rejected candidate and does not stop other candidates.
- **Checked:** The first qpdf-enabled run on the authorized 46-page ME303 document
  produced three pixel-exact candidates. Dedup reduced 246,747,401 bytes to
  114,518,340, inline to 104,850,457 and qpdf Flate to 178,017,594. Inline and qpdf
  each reduced sampled cold-render CPU by about 3%; all candidates passed the sampled
  latency gate, but final bookmark traversal timed out for source or candidate, so
  the run correctly published reports only.
- **Finding and fix, 2026-10-25:** The source has 27 `/Fit` bookmarks across dense
  pages whose isolated rendering completes in seconds, while the browser failures
  appeared progressively after many destinations. The PDF.js viewer retains a
  ten-page buffer and sampled RSS reached roughly 1.5–1.7 GiB on the densest page.
  The acceptance harness now resets completed page views and invokes PDF.js cleanup
  between bookmark destinations while retaining every bookmark check. The fresh
  three-page interaction fixture and 27-page matrix passed source/candidate browser
  checks, including all 27 matrix bookmarks; all 121 repository tests also pass.
- **Second-run finding:** The next authorized run reached the new cleanup step but
  exposed a cancellation race: PDF.js can still report an adjacent page as rendering
  briefly after every page view is reset. All three exact candidates were again
  retained through performance selection, then correctly rejected when cleanup
  refused to discard an active page. Cleanup now retries that specific condition for
  at most 30 seconds and fails closed on any other error or exhausted retry budget.
  A second fresh generated browser run passed all interaction and 27-bookmark checks,
  and all 121 repository tests pass after the retry change.
- **Remaining efficiency work:** Production viewing-copy runs still discard temporary
  candidates and repeat generation, verification and benchmarks after a late failure.
  Before the GUI release, reuse P5's exact source/candidate/context-bound completion
  records for those stages. Never reuse incomplete browser acceptance or publication;
  a first run still performs every required check.
- **Completed:** The third authorized run reached a normal, non-timeout decision.
  Dedup, inline and qpdf Flate remained pixel-exact, but this repetition measured
  cold-render CPU regressions of roughly 6%, 4% and 15% respectively and sampled
  latency regressions, so all three were ineligible and the original was retained.
  This variability confirms why each document is measured instead of promoting a
  prior run's ranking. The source hash matched and no unchecked PDF was published.
- **Release:** All 121 repository tests and both fresh generated browser fixtures
  pass. The release builder verified 27 ZIP members and 10 installed-skill program
  files from the maintained sources in a fresh P9 release directory.
- **Stopped:** P9 is complete with an honest `no improvement` result on the large
  authorized document. Production checkpoint reuse remains efficiency work for the
  GUI workflow; P10 may begin without changing any preservation or performance gate.

### P10-P12 delivery plan — revised 2026-10-25

| Horizon | Milestone | Outcome | Dependency | Status |
|---|---|---|---|---|
| Done | P10.1 Intake and review | Deduplicate and preflight selections; show exact source-to-output pairs; start only after explicit confirmation | Existing input policy and collision rules | Complete |
| Done | P10.2 Headless lifecycle | Move planning, sequential execution, terminal-state validation and structured events into the small controller defined by ADR-001 | P10.1 job shape | Complete |
| Done | P10.3 Safe stop | Stop queued work after the current file; block window close through launch, execution and terminal-result handling; closing between jobs stops queued launches | P10.2 state machine | Complete |
| Done | P10.4 Foundation acceptance | Unit/integration tests plus a manual native-picker smoke on two fresh generated PDFs; verify no child starts before confirmation | P10.1-P10.3 | Complete |
| Done | P11.1 Exact checkpoint reuse | Reuse completed generation, preservation and timing stages only under matching source/tool/code/renderer/context hashes | P5 cache, P10.2 identities | Complete |
| Done | P11.2 Restart recovery | Reconstruct terminal jobs and resume only incomplete eligible stages; never infer success from stdout or partial reports | P11.1 | Complete |
| Done | P11.3 Cost controls | Per-file time/disk budgets, visible stage age and honest timeout/budget statuses without parallel execution | P10.2 | Complete |
| Done | P11.4 Checkpoint and diagnostic hardening | Normalize budget outcomes, bind timing to the exact Node runtime, reject redirected/concurrent checkpoints and explain safe recovery in plain language | P11.1-P11.3 | Complete |
| Done | P12.1 Usability/accessibility | Keyboard-complete review and controls, readable long paths, scaling, clear status/error copy and screen-reader labels | Stable P10 UI | Complete |
| Done | P12.2 Dependency diagnostics | Preflight Python/Node/PDF.js/browser/qpdf availability once and show actionable local fixes before a batch | Stable runtime discovery | Complete |
| Done | P12.3 Release acceptance | Clean Windows extraction, launcher, two-fixture end-to-end run, cancellation/close behavior, packaging hashes and docs | P10-P12.2 | Complete |

#### P10 structural requirements

- **One engine:** The GUI remains a thin adapter over
  `optimize_pdf.py --viewing-copy`; `viewing_copy.py` alone owns candidate acceptance
  and publication. No GUI-only optimization or relaxed gate is allowed.
- **Immutable plan:** Normalize paths, collapse duplicate selections, record source
  SHA256 identity and allocate a complete adjacent output/report set before confirmation.
  Recheck identity and targets immediately before each launch. Carry the confirmed
  hash into the production optimizer as an optional expected-source constraint;
  check it at initialization and again before any output/report publication. Never
  replace it with a newly observed hash. A mismatch fails without publication;
  checking the final report alone is too late. Existing callers without the
  constraint retain current behavior. Exclusive publication remains the final
  output-collision defense. Document and test this additive interface when implemented.
- **Explicit lifecycle:** Use `planned`, `ready`, `running`, `optimized`,
  `no improvement`, `failed`, `rejected` and `skipped` as data, not strings inferred
  from console output. Validated per-file JSON reports establish only `optimized`
  and `no improvement`, after successful child exit and source/output identity checks.
  The controller records `failed`, `rejected` and `skipped` with reasons without
  requiring an optimizer report. Launch-time source/target rejection moves `ready`
  to `rejected`; process-start failure moves `ready` to `failed`. Confirmation cancel
  marks ready jobs `skipped` with zero launches; rejected jobs retain their reasons.
- **Sequential ownership:** Exactly one child document runs at a time. The
  controller owns its process handle and emits structured state/progress events;
  later failures never rewrite earlier results.
- **Safe stopping:** First ship stop-after-current. Do not add hard cancellation
  until owned process-tree termination and exact temporary-path cleanup have focused
  tests on Windows. Never search broadly for processes or temporary folders to kill.
  Block window close from launch initiation through execution, publication and
  terminal-result recording. Between jobs, closing first disables further launches
  and marks queued ready jobs `skipped`, then closes. Serialize stop/close handling
  with launch decisions so a close request cannot race the next child start.
  Stop-after-current leaves completed results intact and skips queued ready jobs.
- **Local privacy:** Do not persist a global recent-file list or batch history.
  Machine-specific paths may appear only in the active UI and existing per-file
  reports/checkpoints needed for the run; they never enter committed artifacts.

#### Exit evidence by milestone

- **P10:** Tests cover duplicate and reordered selections, preflight rejection,
  confirmation/cancel with zero child launches, source mutation after confirmation
  (including between controller recheck and child initialization, with no publication),
  launch-time source/target rejection, process-start failure, output races, strict
  sequentiality, failure isolation, reports-only results, report/source/output hash
  mismatches and malformed/missing reports. Stop/close tests cover launch, generation,
  benchmarking, publication, terminal-result handling and the between-job boundary;
  verify queued jobs are skipped, no next child starts and completed results survive.
  A human-visible
  Windows smoke selects two fresh generated PDFs, confirms the displayed mappings
  and verifies both terminal results and adjacent report sets.
- **P11:** Interrupted generated-fixture runs demonstrate exact cache hits, required
  invalidations, bounded checkpoint growth and refusal to reuse incomplete browser
  acceptance or publication. First runs still execute every required check.
- **P12:** A clean packaged install passes keyboard/accessibility review, dependency
  failure diagnostics, two-document execution, safe stop/close, hash verification
  and documentation review without private paths or PDFs in the release.

#### Explicit non-goals through P12

Parallel document processing, folder recursion, drag-and-drop, cloud upload,
notifications, optimizer/plugin configuration, lossy/OCR presets and a general
scheduler remain out of scope. Add one only after evidence identifies a user need
that the sequential reviewed workflow cannot meet.

### P10 progress notes — 2026-10-25

- **Started:** Added the packaged native multi-file picker as a standard-library
  wrapper around one production CLI child process at a time. It streams stages,
  reserves an unused adjacent output/report basename for each input and reports
  optimized, no-improvement and failed files independently.
- **Safety correction:** Native picker smoke showed that the file-dialog Open action
  was not a sufficient authorization boundary. The GUI now displays every selected
  path in a separate confirmation dialog and launches no child when it is cancelled.
  The smoke attempts published no output and left no temporary candidates behind.
- **Checked:** Four focused GUI tests and all 125 repository tests pass. A hidden Tk
  startup smoke and fresh release-byte verification pass.
- **Completed, 2026-10-25:** `batch_workflow.py` now owns immutable reviewed job
  plans, duplicate collapse, complete target reservation, source SHA256 identity,
  typed lifecycle results, one child at a time, strict report/hash validation,
  failure isolation and stop/close serialization. The GUI is a thin picker/status
  adapter. The additive expected-source constraint is checked by the child at
  initialization and before each publication without changing existing callers.
- **Acceptance:** All 131 repository tests pass, including source mutation between
  controller recheck and child initialization, target races, malformed/missing or
  mismatched reports, start failure, sequentiality, reports-only results and stop/
  close boundaries. A native Windows picker smoke displayed both exact mappings
  before launch and completed two fresh generated PDFs as optimized; both adjacent
  report sets and source/output hashes were verified. The release builder verified
  31 ZIP members and 12 installed-skill program files in a fresh P10 directory.

### P11 completion notes — 2026-10-25

- **Exact reuse:** Production viewing-copy checkpoints use the P5 immutable cache.
  Candidate bytes and completion metadata are separate hash-checked records;
  preservation results bind the exact candidate and manifest; timing binds the
  ordered candidate hashes, page set, code, Node path and package lock. Source,
  maintained-code, Python-library, qpdf executable/version and renderer changes
  select a different context. Corrupt or incomplete entries miss closed.
- **Recovery:** The batch controller writes one local per-output job record. A
  restarted selection resumes only a `ready`/`running` job whose source, reviewed
  output and hash still match. It reconstructs `optimized` or `no improvement`
  only through the same report/source/output hash validation used after a live
  child; stdout and partial reports establish no terminal state.
- **Uncached gates:** All-page final PDF.js, high-resolution/print/detail checks,
  isolated-browser interaction acceptance and exclusive publication still execute
  on every resumed run. An interrupted publication removes only newly created final
  files and leaves completed checkpoint evidence available.
- **Cost controls:** The GUI passes a six-hour and 10-GiB limit to each sequential
  child, displays the current stage age and distinguishes timeout, disk-budget and
  ordinary failure results. CLI/Python callers may set or omit both limits.
- **Acceptance:** All 135 repository tests pass, including exact production cache
  hits, dependency-field invalidation/corruption, incomplete-record refusal,
  restart reconstruction, typed cost outcomes and interrupted publication. The
  focused production, batch, compatibility and cache set (59 tests) also passes.
  A fresh P11 release verified 32 ZIP members and 13 installed-skill program files
  byte-for-byte against the maintained sources.

### P11.4 hardening plan — 2026-10-25

**Goal:** Keep every preservation/publication gate unchanged while making checkpoint
reuse exact under runtime changes and every recoverable failure understandable to a
non-technical Windows user.

1. **Normalize budget outcomes.** Convert a subprocess timeout caused by the remaining
   run budget into `TimeBudgetExceeded` in renderer preflight, balanced timing, qpdf
   and final PDF.js/browser checks. Retain ordinary `failed` for a tool's independent
   timeout or crash. Check the budget before and after non-interruptible Python render,
   hashing and copy operations; describe the configured limit as a boundary checked
   between those operations, not a hard kill deadline.
2. **Bind timing to the exact runtime.** Add Node's reported version and executable
   SHA256 to the timing context. Keep the package-lock hash, candidate order, page set
   and maintained-code hash. A changed or unavailable fingerprint must miss closed and
   rerun timing; it must never reuse old measurements or block preservation checks.
3. **Harden checkpoint ownership.** Reject checkpoint paths and discovered batch-job
   folders that are symlinks/reparse redirects or resolve outside the reviewed output
   directory. Claim one reviewed output/checkpoint atomically before launch so a second
   GUI reports “already running” instead of duplicating work. Continue to rely on
   exclusive final publication as the last collision defense.
4. **Finish split-record recovery.** When candidate bytes were completed but metadata
   was interrupted, use the immutable stored payload as the source of truth, recreate
   matching metadata and verify its hash before continuing. Do not create a general
   migration system or accept a candidate without its full preservation check.
5. **Add actionable messages at the existing GUI/CLI boundary.** Keep short summaries
   in the GUI and retain technical detail in the log/report:

   | Condition | User-facing explanation | Safe action |
   |---|---|---|
   | Time budget | “This PDF took longer than the per-file limit during {stage}. Your original is unchanged and completed checks were saved.” | “Select the PDF again to resume, or use the shown command to raise the limit.” |
   | Disk budget | “This PDF needs more working space than the per-file limit. Nothing unchecked was published.” | “Use a drive with more free space, remove an old `.checkpoint` after confirming its final report, or use the shown command to raise the limit.” |
   | Runtime changed | “The PDF renderer changed, so old speed measurements were not reused.” | “No action is needed; timing will run again.” |
   | Unsafe checkpoint | “The saved-progress folder is a shortcut or points outside this PDF’s folder.” | “Rename or remove that `.checkpoint` item, then try again.” |
   | Concurrent run | “This PDF is already being optimized in another window.” | “Wait for that run to finish, then select the PDF again.” |
   | Incomplete/corrupt progress | “Saved progress could not be verified, so this stage will run again.” | “No action is needed. The original remains unchanged.” |
   | Missing dependency | “A required local component is missing: {component}.” | Show the exact local install/configuration step; never suggest bypassing the check. |

**Acceptance:** Add focused tests for preflight/timing budget expiry and ordinary tool
timeouts; Node binary/version/package-lock invalidation; checkpoint symlink/reparse
rejection; two-process output claims; interruption between candidate payload and
metadata; every user-facing message; and continued refusal to cache browser acceptance
or publication. Then run all repository tests, the generated compatibility fixtures,
a two-file native-picker smoke, a deliberate timeout/resume smoke and fresh release-byte
verification. No private PDF or path enters committed evidence.

**Non-goals:** No hard cancellation, parallel processing, general scheduler, automatic
deletion of unverified checkpoints, relaxed preservation/performance thresholds or
new optimizer settings. P12 retains broader accessibility and dependency-preflight UX.

### P11.4 completion notes — 2026-10-26

- Budget-limited subprocess expirations now become typed timeouts; independent tool
  timeouts remain ordinary failures. Existing before/after checks cover local Python
  work that cannot be interrupted safely.
- Timing cache identity now includes the resolved Node executable path, reported
  version and executable SHA256 in addition to the package lock, candidate order,
  page set and maintained code.
- Checkpoint/cache symlinks and payload traversal are rejected. A per-output
  `running.json` exclusive claim prevents two GUI processes from optimizing the same
  reviewed output concurrently and safely reclaims a dead process marker.
- Interrupted candidate payload/metadata pairs recover from the completed immutable
  payload and still rerun full preservation verification. GUI failures retain the
  child's actionable error, stage and safe next step.
- The release ZIP includes `Setup Dependencies.cmd`. It creates `.venv`, installs
  pinned Python packages and runs `npm ci`; all launchers prefer that private Python.
  Python, Node and browser installation remain explicit and show official next steps.
- Setup smoke exposed a high-severity advisory in the earlier pinned PDF.js. The
  shipped runtime now uses PDF.js 6.4.299 and `@napi-rs/canvas` 1.0.13; the loading-task
  cleanup API was updated, all 27 generated compatibility pages and JPEG2000 decoding
  pass, and `npm audit --omit=dev` reports zero vulnerabilities.
- All 140 repository tests pass; one Windows directory-symlink test is skipped on
  this machine because symlink creation is unavailable. Focused timeout, Node identity,
  concurrent claim, cache recovery and message tests pass without weakening any
  preservation or publication gate.
- A clean extracted setup smoke created its private environment, installed every
  pinned dependency, completed `npm audit --omit=dev` with zero vulnerabilities and
  rendered the generated JPEG2000 page with PDF.js 6.4.299. Release packaging verified
  33 ZIP members and 13 installed-skill program files against maintained-source bytes.

### P12 completion notes — 2026-10-26

- **Usability/accessibility:** The native window scales down to 680×460 and expands
  without clipping, wraps long live paths, uses system fonts/colors/focus indicators,
  labels its activity log and progress state, and moves the changing status into the
  window title for assistive technology. Setup, choose and stop have Alt-key access;
  Ctrl+L focuses the log. The review step is now a resizable, scrollable modal with
  explicit source/output mappings, focused Start, Escape cancel and keyboard access.
  The progress bar is determinate and counts terminal reviewed files, while the live
  status retains the active file, stage and age; no speculative within-file percentage
  is shown for variable candidate/browser work.
- **Diagnostics:** One startup check validates exact Python package versions,
  Node/PDF.js/canvas readiness and the configured Zen/Firefox path before file
  selection. qpdf is clearly optional. “Check setup” reruns the check and every
  blocker includes the local corrective action.
- **Windows path correction:** The first real P12 run exposed legacy path-length
  failure in nested checkpoint hashes. Internal directory hashes are now bounded to
  128 bits while completion markers still verify the full canonical context and
  payload SHA256. Repeated fresh runs contain no path-related candidate rejection.
- **Native acceptance:** Keyboard-only Alt+S and Alt+P opened the accessible setup
  report and system picker. Two fresh generated PDFs were selected together; the
  scrollable review displayed every long mapping and started sequentially. The
  interaction fixture published an `optimized` copy whose report/output SHA256 match
  and whose isolated Zen/Firefox acceptance passed. The 27-page matrix returned an
  honest `no improvement` report. Later-file execution and terminal summaries passed.
- **Verification:** All 141 repository tests pass; one directory-symlink creation
  test is skipped where Windows denies creating the fixture. The Impeccable detector
  reports no mechanical UI findings, PDF.js 6.4.299 compatibility/JPEG2000 checks pass,
  and `npm audit --omit=dev` reports zero vulnerabilities.
- **Clean release:** A fresh extracted P12 ZIP created `.venv`, installed every
  pinned Python/Node dependency, reported all required runtime/browser checks ready
  and kept qpdf optional. The builder verified 33 ZIP members and 13 installed-skill
  program files byte-for-byte. System picker/setup dialogs exposed names, roles and
  values through Windows UI Automation; the Tk main surface relies on visible labels,
  access keys, focus indicators and the dynamic window title. A separate manual
  Narrator session remains outside this automated acceptance.

### Post-P12 progress refinement — 2026-10-26

- Replaced the indeterminate animation with an exact reviewed-file counter. Terminal
  optimized, no-improvement, failed, rejected and skipped results each advance the
  bar once; the separate status line continues to show within-file stage and age.
- Focused GUI tests cover empty, 0/2, 1/2 and 2/2 copy, and the native window smoke
  confirmed an empty determinate bar with “No batch running.” Full render-heavy
  regression was deferred while an authorized real-document optimization was active
  so its timing measurements would not be contaminated.

### P13 implementation progress — 2026-10-26

- Added invocation-local source signature and lossless render reuse, owned spawned
  PDFium page workers, and persistent verification-only PDF.js workers. Worker
  failures, timeouts and missing/malformed results fail closed; pools are reaped
  before the unchanged sequential timing, browser and publication phases.
- Added the viewing-copy-only CLI/Python argument, reviewed Windows selector,
  logical-CPU and Windows RAM display, advisory 2 GiB + 3 GiB/worker estimate,
  batch propagation, report fields, stage outcomes/times and release packaging.
- All 150 unit/regression tests passed with the repository-local temporary folder.
  A fresh 27-page matrix passed all-page PDFium/PDF.js checks, its interaction and
  matrix fixtures passed isolated Zen checks, and the builder verified 34 ZIP
  members plus 14 installed-skill program files byte-for-byte.
- P13 remains open until the native selector/two-file/timeout-resume smoke and three
  sequential before/after runtime runs are completed. No speedup is claimed; no
  private PDF was used.

### P13 direct verification follow-up — 2026-11-04

- Direct high-resolution, print and cropped-detail comparisons now reuse one owned
  PDFium document pair, rather than reopening both files for each sampled check.
  Renderer settings, strip memory bounds and exact appearance gates stay unchanged;
  this adds no persistent evidence cache or command-line option.
- A generated regression compares reused and fresh-document evidence at 288 DPI,
  print mode and cropped 576 DPI, counts two document opens and verifies closure
  after success and appearance failure. End-to-end speed improvement remains
  unmeasured; P13 and P14 remain open.
- Validation: Ruff and all 214 regression tests pass (one Windows symlink
  permission skip). Fresh 27-page matrix and three-page interaction fixtures
  produce verified direct copies and pass all-page PDFium/PDF.js, high-resolution,
  print and cropped-detail comparisons. Native-browser qualification is pending:
  headless Zen exited with code 1 at startup. No private corpus or release package
  was exercised for this follow-up.

### P13 qualification follow-up — 2026-11-04

- Three sequential before/after pairs on the generated three-page interaction
  fixture all published verified copies. Only the direct document-reuse change
  was toggled. Median high-resolution/print/detail time was 0.924 s before and
  0.848 s after; full-job median was 3.689 s before and 3.812 s after. This small
  fixture establishes no overall speed gain and does not qualify P13's broader
  worker/reuse performance claim.
- A live generated thorough/qpdf job hit a deliberately tiny time budget, then
  reselection recovered the same output/checkpoint and completed a fresh source
  browser probe, balanced timing and honest reports-only no-improvement result.
  Six timing-run outputs and the extracted-package output match report hashes.
- Native selector/two-file/timeout-resume qualification remains open: attaching
  the Computer Use helper to the optimizer's pythonw window was not approved.
  P15's historical two-file native acceptance remains recorded separately.

### Bundled qpdf refinement — 2026-10-27

- The Windows ZIP and installed skill now include the qpdf 12.4.2 runtime and license.
  Runtime discovery prefers that maintained copy while retaining `PDF_QPDF` as an
  explicit override. Setup and GUI preflight fail closed when qpdf is missing or
  damaged; its candidate still passes the existing preservation, rendering,
  performance and browser gates before publication.

### Selection and runtime refinement — 2026-10-27

- The native picker can accumulate PDFs from multiple folders before one reviewed
  batch. Duplicate collapse, adjacent output reservation, hashes and sequential
  execution remain controller-owned.
- The RAM warning now uses a 4 GiB baseline plus 0.5 GiB per verification worker,
  replacing the uncalibrated 3 GiB/worker allowance. It remains advisory rather than
  a measured peak.
- Verification workers retain the shared source but release the previous candidate
  document when advancing. Render timing keeps its three/five alternating samples;
  descriptive operator preparation runs once. Sampling uses page 1 plus the three
  highest-density non-first pages instead of fixed page numbers. All-page PDFium and
  final PDF.js acceptance are unchanged.
- An opt-in reviewed toggle and `--parallel-candidates` generate independent built-in
  base candidates in separate processes, capped by the verification-worker count.
  Dependent packing, preservation, timing, document order and publication remain
  sequential so acceptance and performance evidence are unchanged.
- Default viewing-copy and reviewed batch runs now group the output, reports and
  checkpoint in a dated per-source folder. Explicit CLI/API destinations retain
  caller-controlled placement; existing files and interrupted legacy checkpoints
  are not overwritten.
- The reviewed GUI/CLI optimizer selector defaults to the repository adaptive
  pipeline and can restrict execution to qpdf or PyMuPDF. The choice is bound to
  restart metadata and reports; all three paths retain the same acceptance gates.

### P14 plan — transparency containment and early viability — 2026-10-27

**Triggering evidence:** A completed authorized 46-page holdout produced three
pixel-exact, smaller candidates without sampled timing regressions. The best reduced
aggregate cold-render CPU by 6.9%, so it qualified under the existing smaller-exact
rule even though it did not meet the 10% faster classification. No PDF was published:
the batching candidate was skipped by the document-wide transparency scan, then all
three qualifying candidates failed the same source-side bookmark wait during fresh
browser acceptance. The report records about 42 minutes across stages, including
about 29 minutes repeating final acceptance. This is an acceptance/diagnostic and
scheduling failure, not evidence that the performance threshold is too strict.

**Fixed boundaries:** Keep the original on any unresolved paint context or failed
acceptance check. Do not remove transparency, flatten it, rasterize handwriting,
clone a shared Form in the first implementation, or relax geometry, appearance,
navigation, timing or publication thresholds. Preserve the public CLI modes and
`optimize_pdf.optimize(...)` callers. A valid reports-only result remains allowed.

1. **Replace presence-based blocking with effective-context proof.** In
   `handwriting.py`, walk reachable page/Form invocations with cycle guards and the
   active graphics-state stack. A handwriting Form may be batched only when every
   reachable invocation is proven free of transparency groups, soft masks,
   non-normal blend modes, non-unit stroke/fill alpha and overprint. Continue to
   require the existing recognized opaque local pen state. If one shared Form is
   invoked from both safe and unsafe contexts, skip that Form in this milestone;
   leave unrelated safe Forms eligible. `viewing_copy.py` should remove only its
   current whole-document transparency veto and record changed/skipped Form and
   segment counts with stable reasons in the candidate manifest/report.
2. **Skip work when the scoped proof finds no opportunity.** Complete the cheap
   reachability/opacity inventory before writing and fully verifying a batched
   candidate. If no Form is eligible, report the actual counts and reason immediately.
   Do not add a user option, confidence score or alternate unsafe path.
3. **Separate source browser viability from candidate comparison.** Split
   `browser_check.py`/`browser_harness.html` into a fresh single-document probe and a
   comparison of source/candidate traces. After at least one candidate passes full
   preservation, probe the source once before balanced performance timing. Reuse
   that result only for candidate checks in the same invocation; never checkpoint
   browser acceptance. If the source cannot complete the harness, stop before timing
   and candidate browser retries with an explicit source-browser incompatibility.
4. **Diagnose the bookmark wait without weakening it.** On timeout, retain the
   destination array, expected page, current page, target rendering state, visible
   page range, scale and scroll position. Reproduce the holdout's nominal-target vs.
   current-page mismatch. Accept a corrected wait only if the target page is rendered
   and the destination viewport behavior is stable and equivalent between source and
   candidate; the existing structural navigation fingerprint must still match exactly.
   A source navigation failure remains a failed viability probe, not a candidate pass.
5. **Make terminal reporting truthful.** Preserve `no improvement` for a run with no
   qualifying candidate. When candidates qualify but all fail final acceptance,
   report `no publishable candidate` (or an equivalent explicit classification), list
   the acceptance blocker once where it is source-wide, and retain the per-candidate
   evidence. The GUI may keep the same safe reports-only lifecycle result, but its
   summary must not say that no candidate was good enough.

**Required tests and delivery:** Extend `test_handwriting.py` and
`test_pdf_compatibility.py` with an unrelated transparent page plus opaque handwriting,
an inherited soft mask, a transparency group, a non-normal blend/alpha state, and one
Form shared by safe and unsafe callers. Prove safe Forms change, unsafe Forms remain
byte/geometry equivalent, and an all-unsafe document exits before candidate rendering.
Extend `test_viewing_copy.py` with one source browser probe per invocation, source
failure before timing, sequential candidate fallback, uncached browser acceptance and
the distinct terminal classification. Add a generated mixed-transparency/navigation
fixture and exercise all-page PDFium/PDF.js plus isolated Zen checks under
`testing.md`. Then run the full suite, package to a fresh destination, and rerun the
authorized holdout once with no competing heavy work. The holdout must either publish
a fully accepted copy or finish earlier with a precise blocker; it does not promise
that a safe batching opportunity or qualifying output exists.

Follow [testing.md](testing.md) and the comparison-specific checks in
[comparison.md](comparison.md#validation). A future product-mode/API or external
publication-policy change needs explicit design documentation and its own tests.
Do not weaken existing guards to make a candidate qualify.

### P13/P14 code-only continuation — 2026-11-04

- Computer Use is excluded by user instruction. Native qualification remains
  unverified and is not a blocker for independent implementation or automated tests.
- Source-only browser probes now place disposable profiles in system temporary
  storage, so readable originals do not also require writable parent folders.
- The opacity walk carries enclosing groups/appearance protection into children,
  while evaluating resettable transparency state at each actual invocation.
  A parent's alpha can be reset before a child call; an inherited mask that is not
  reset and an enclosing transparency group still prevent batching.
- Batched candidates retain a successful rewrite when exact inlining finds no
  supported container, matching direct mode's existing optional-inlining behavior.
  Unexpected inlining errors still reject the candidate. Regression coverage
  exercises this nested reset through saved geometry and both renderers, and
  asserts unsafe pages remain exact.
- Validation: Ruff and all 224 regression tests pass (one Windows symlink
  permission skip). Fresh generated matrix, interaction and mixed-transparency
  fixtures pass PDFium/PDF.js verification and code-driven isolated-browser
  checks. The nested reset regression also passes all-page high-resolution/print
  and cropped-detail checks. No Computer Use or private PDFs were used.

### P14 implementation follow-up — 2026-11-04

- Scoped batching now walks reachable page/Form invocations with graphics-state
  stacks, cycle/work bounds and effective mask/blend/alpha/overprint checks. A
  shared safe/unsafe Form remains unchanged. Annotation appearances and Forms
  referenced through fonts, patterns or graphics-state resources are conservatively
  protected. The scoped pass retains duplicate-layer draws. Counts and stable skip
  reasons appear in candidate evidence; no opportunity exits before rendering.
- Thorough runs probe source browser viability once after preservation and before
  balanced timing. Source failure produces an explicit reports-only blocker and
  skips timing/candidate browser retries. Successful source traces remain local to
  the invocation; candidate traces are fresh and compared under unchanged gates.
  Checkpoint resumes repeat the source probe. Direct mode is unaffected.
- Regression coverage includes unrelated groups, inherited masks/blends/alpha/
  overprint, shared safe/unsafe invocations, state restoration, mask/annotation
  references, cycles, exact trace mutations, source failure before timing and
  uncached probes on resume. Ruff and 221 tests pass (one Windows symlink skip).
- Fresh 27-page matrix, three-page interaction and four-page mixed-transparency
  fixtures pass PDFium/PDF.js verification and isolated-browser checks. The mixed
  fixture additionally passes all-page high-resolution/print and cropped-detail
  checks, preserves unsafe stream bytes and records one changed safe Form.
- Release packaging verifies 55 ZIP members and 31 skill runtime files against
  maintained sources. The extracted package publishes a hash-valid smaller direct
  interaction-fixture copy with all required renderer checks.
- P14 remains open for the authorized holdout's full acceptance run; no private
  PDF was exercised in this follow-up. Generated-fixture success is not a claim
  about a real document's preservation or performance.

### P16-A through P16-C implementation notes — 2026-11-05

- **P16-A legacy opacity repair and duplicate layer safety:** Reused the shared
  scoped opacity proof (`batching_contexts`) for legacy `rewrite_handwriting`
  callers when `eligible_forms is None`. Conservative duplicate layer removal
  now verifies the target page has no `/Group` and the referenced layer Form
  belongs to `eligible_forms`. Added generated crossing-stroke regression with
  inherited `/SMask` demonstrating that the legacy peak/mean check (`peak <= 96`,
  `mean <= 1.5`) misses interior compositing changes, while PDFium and PDF.js
  detect differences outside the edge band. Verified the repaired legacy route
  rejects unsafe jobs before publication for both API (`optimize(..., fast_handwriting=True)`)
  and CLI (`optimize_pdf.py ... --fast-handwriting`), preserving original bytes
  without output. Unrelated safe Forms in mixed documents remain eligible and are
  batched into single stroke calls, while exact inlining remains operational and
  distinct from stroke merging under transparency.
- **P16-B experiment manifest & opportunity reporting:** Implemented
  `tools/experiment_manifest.py` (schema `p16-b-v1`) and enhanced
  `tools/pdf_characterize.py`. Analyzes drawing geometry by separating
  multi-vertex stroked paths, separately painted two-point segments, curves,
  variable-width runs, filled outlines, image stamps, annotations, raster
  content, decoded path bytes, point counts, paint calls, local widths and skip
  reasons. Defines the first supported subset (recognized opaque positive
  constant-width drawing runs with resolvable resources, transforms, clipping
  and paint order). Reports `no supported opportunity` before candidate rendering
  for raster-only, text-only or unsupported inputs. Freezes the immutable baseline
  comparator and the 7-treatment table (Original, Best accepted exact copy,
  Existing opacity-qualified batching, Zero-tolerance experimental control,
  Point reduction alone, Point reduction plus qualified batching, Curve fitting)
  with complete denominator tracking.
- **P16-C small-writing preservation calibration:** Implemented
  `tools/calibration_controls.py`. Generates deterministic geometric topology
  controls (oversampled/minimal lines, arcs, cusps, open/closed loops,
  self-crossings, narrow gaps, touching strokes, short pen lifts, zero-length
  dots, repeated points, width ladder) and symbolic text/math shapes at physical
  sizes (`e/c`, `o/c`, `1/l`, `rn/m`, decimals, primes, accents, sub/superscripts,
  minus/equals, fraction bars, arrows, small loops). Calibrated verifier reuses
  `tools/comparison_metrics.py` local foreground metrics, enforcing the calibration
  ladder (0, 0.01, 0.025, 0.05 mm) dynamically capped at 10% of local minimum
  stroke width and relevant gap. Proves detection and rejection of all 10 labeled
  damaged controls (`deleted_decimal`, `deleted_fraction_bar`, `opened_loop`,
  `closed_loop`, `joined_letters`, `broken_stroke`, `moved_superscript`,
  `thinned_ink`, `thickened_ink`, `faded_color`) while exact and zero-tolerance
  controls pass. Unsupported shear and non-uniform transforms skip explicitly.
- **Validation:** 236 regression tests pass (one Windows symlink skip). Full
  generated matrix and interactive compatibility checks pass all 27 matrix pages,
  3 interactive pages and 4 mixed-transparency pages through PDFium and PDF.js.
  Ruff passes with 0 errors across the repository.
- **Pending gates:** P13/P14 native viewer and real-holdout qualification stay
  open. Headless Zen browser checks exit with code 1 in headless sandbox mode;
  human review and real input gates remain pending. P16-D bounded point reduction
  remains research-only and is not enabled as a public mode.

### P16-A through P16-C review repairs — 2026-11-09

- P16-A now protects Forms available to Type 3 glyphs that use caller or page
  resources. The masked-glyph regression exercises both legacy and thorough
  candidate generation.
- P16-B uses the graphics state at each paint to count eligible runs, points and
  paint calls. Hairlines and unsupported transforms remain in the inventory.
  An exact-copy comparator requires its adjacent production verification report
  and matching source and output hashes.
- P16-C writes fixtures exclusively in an empty directory. Each damaged control
  shares the reference layout and the test asserts its expected diagnosis.
  Zero tolerance requires exact pixels. Color checks use RGB differences, and
  shear checks use normalized axes. Approximate preservation on held-out inputs
  remains open.
- Release builds include the inspection modules and a fixed list of public
  documents. The extracted ZIP has a code-driven inspection smoke test.

### P11 follow-up — page reuse for revised Direct exports

Replacing a PDF at its original path starts a new run. Direct can reuse a
completed 144-DPI PDFium comparison for a self-contained page only when the
source and candidate render inputs both match prior evidence. Page positions
may change. Navigation, geometry, PDF.js and sampled higher-resolution checks
run on the revised copy. This is separate from whole-document checkpoint
recovery. See [design.md](design.md#direct-profile-cli-token-quick).

## Documentation maintenance

### Follow-up — PDF.js verification memory recovery — 2026-10-28

Persistent verification workers can retain enough page data to exhaust the Node
heap. Workers now release rendering caches between pages and raise their heap
allowance when detected available RAM permits, capped at 8 GiB each and half the
available RAM across workers. Last-resort recovery releases workers and retries every page in a fresh,
sequential process, retaining all appearance gates and the remaining time budget.
Reports distinguish final-acceptance failure from lack of a qualifying candidate;
the GUI directs users to the report without claiming there was no improvement.
The subsequent bookmark correction waits for a rendered, visible destination and
settled text/annotation layers, records a stable viewport, and compares it exactly
between source and candidate. P14's source browser probe and scoped transparency
proof remain pending. Private
run findings belong in `audit-output/`; successful publication on those documents
is not established by the recovery change alone.

Validation: 166 regression tests completed successfully (one skipped); the
27-page generated matrix passed all-page PDFium/PDF.js and forced fresh-process
recovery checks. The interactive browser fixture passed. The matrix's source
bookmark wait reproduced P14's target/current-page mismatch (target 27, current
26, target rendered), so full browser compatibility remains blocked pending P14.
The cache-cleanup/heap follow-up passed 168 regression tests (one skipped) and
fresh all-page generated-matrix checks. A hash-verified real-document smoke test
also passed six repeated dense-page comparisons within one persistent worker;
this is not full-document acceptance or a measured end-to-end speed improvement.
After the bookmark correction, fresh matrix and interactive browser checks both
passed, including the previously failing final-page bookmark. All 168 regression
tests completed successfully (one skipped). This supersedes the generated-matrix
browser blocker above; real-document publication still requires its own full run.

The 2026-10-29 follow-up also addresses reset pages left unrendered by repeated
same-viewport bookmarks. A conditional rendering-queue request preserves normal
navigation scheduling and all acceptance conditions. The repeated-Fit regression
stalled at rendering state 0 without this fix and passed with it; the interaction
fixture, full generated matrix and 168 regression tests (one skipped) passed.
Targeted browser comparison on an authorized real document also completed with
matching source/candidate results. Its private evidence stays in `audit-output/`;
browser-only validation is not publication or a replacement for a full run.

Use the [README document map](../README.md#documentation-and-main-improvement-plan)
to distinguish current behavior, future work, usage and historical evidence.
The [original comparison contract](optimizer-comparison-handoff.md) retains its
requirements as historical context, not a second active roadmap.

When finishing a milestone, update its status and link portable test evidence.
Keep volatile run progress and private reports under ignored `audit-output/`.
Record completed limitations with dates; preserve “pending” and “unproven” until
their required evidence exists. Keep this roadmap as the one maintained priority
list rather than copying it into other documents.
