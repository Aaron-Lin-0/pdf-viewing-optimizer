# Direct viewing copies: implementation plan

Status: implemented. Separate generated interaction checks have passed, and the
[Windows package handoff](roadmap.md#windows-package-handoff) records the
remaining release checks. The [roadmap](roadmap.md) is the project index and
[design.md](design.md) defines the acceptance policies.

## Goal

Keep the useful transformations and comparable storage savings while removing
exhaustive optimizer comparisons and rendering-speed benchmarks from routine jobs.
Thirty seconds for a short PDF is an aspirational direction, not a timeout,
publication gate or reason to remove useful transformations. Page count alone
does not predict processing cost. Record actual elapsed time without claiming a
viewing-speed improvement.

The earlier compression-only implementation did not satisfy this objective. It
remains available through an explicit qpdf engine selection, but is not the GUI's
default direct recipe.

## One transformation chain

1. Validate input, snapshot its hash and reserve unused output/report paths.
   Reject encryption, signatures/fields, XFA, unresolved parser/tool warnings
   and unsupported structures. For a supported NeoPdf index warning or
   incremental export, verify a temporary snapshot of the current revision.
2. Inline supported handwriting Form calls exactly. Preserve drawing order,
   coordinates, widths, transforms and resources. If no eligible calls exist,
   continue with deduplication and cleanup; unexpected transformation errors fail.
3. Reuse safe resource deduplication and current-document cleanup. Preserve
   navigation, interactive identities and protected structures. Unreachable
   editor/recovery objects may be omitted from this separate viewing copy.
4. Pack that transformed copy once with bundled qpdf 12.4.2. Preserve existing
   stream encodings. Require strict graph/stream equivalence between transformed
   and packed copies. If packing fails or does not shrink it, retain the verified
   transformed copy. Do not generate a tournament of alternative optimizers.
5. For a smaller result, check syntax, ordered geometry/resources and navigation.
   Require exact all-page PDFium and PDF.js appearance, plus high-resolution,
   print and detail checks against the original. Verification uses up to two bounded workers; this is
   preservation checking, not a speed benchmark. An unresolved check prevents
   publication. Browser interaction qualification remains a development gate.
6. Recheck source/output hashes, publish exclusively and write honest reports.
   Roll back owned partial outputs when publication/reporting fails.

Do not flatten live annotations, simplify/batch strokes, rasterize handwriting,
remove OCR, downsample images or introduce lossy codecs. No candidate-selection
benchmark, rendering CPU race, native-browser timing or automatic thorough retry
runs in this path. Originals and existing outputs remain untouched.

## Interfaces and recovery

The GUI label is **Direct lossless cleanup**. The existing
`--viewing-profile quick` token selects this path with the default adaptive engine;
`--viewing-optimizer qpdf` explicitly selects compression-only preservation of all
objects, including unreferenced payloads. Existing CLI/API callers retain thorough
defaults. The drag-and-drop launcher selects the direct profile.

Direct setup needs pypdf, PDFium, Pillow, Node/PDF.js and bundled qpdf. It does not
require PyMuPDF or a browser. `Setup Dependencies.cmd --quick` installs this subset.
The thorough path and its performance/browser gates remain unchanged.

Reports distinguish smaller-lossless, no size benefit, unsupported verification
and failed verification. They record transformation counts, packing choice,
verification coverage, elapsed stages and source/output hashes. Viewing performance
is explicitly not measured. Interrupted direct jobs restart; completed recovery
binds profile, recipe, code/tool/renderer identities and source/output hashes.

## Delivery and evidence

- [x] Restore exact inlining, deduplication, cleanup and packing in one chain.
- [x] Keep the strict compression comparator for the packing step and explicit
  qpdf-only lane, including exact numeric/stream/alias/orphan mutation coverage.
- [x] Add regression cases proving transformations remain, no benchmark or
  tournament runs, errors fail closed, packing has a safe fallback and elapsed
  time above thirty seconds does not reject an otherwise qualifying result.
- [x] Align GUI defaults, scoped setup, CLI validation and recovery identity.
- [x] Run focused/full regression tests and regenerated mixed/interactive fixtures.
- [x] Compare one complete direct run per authorized real input with its previous
  selected output. Compare savings first and report elapsed stages descriptively.
  Do not run an exhaustive optimizer comparison or require repeated thirty-second
  benchmark trials. Keep private paths and detailed results in ignored audit output.
- Package fresh previews after validation; keep byte-verification and extracted
  ZIP/installed-skill runtime smoke-test evidence with the ignored run records.
- [x] Exercise independent browser interaction on the generated fixtures and
  the saved Direct interaction copy. See the Windows package handoff for scope.
- [ ] Finish the physical cross-window drop and default PDF handler checks.

## Next speed work

### Existing BOOX PDF storage qualification (P19)

Use the [current work queue](roadmap.md#current-work-queue) for priorities.
The [P19 plan](roadmap.md#p19-exact-boox-pdf-compaction) first qualifies a snapshot
and existing Direct against the original export. Conditional
[vector study research](roadmap.md#vector-study-research-protocol) can reuse
those controls and the static-run proof under its own quality policy.
P19 follows the exact policy below.

Adaptive Direct uses the existing verified current-revision normalizer in
`tools/normalize_boox.py` for supported NeoPdf exports. The temporary snapshot
retains all current logical objects and streams, and the original retains its
revision history. The standalone index-warning helper and the explicitly selected
compression-only engine still reject incremental revisions. General release
qualification follows the holdout and packaging gates in the roadmap.

Static annotation-run compaction and its default-off PDF option remain conditional
on measured need, at least 10% extra savings over normalized Direct, independent
saved-file proofs and the full appearance/interaction qualification. Existing
Direct behavior and the no-flattening rule above remain current production policy.

The research runner `tools/qualify_static_ink.py` first qualifies ordinary Direct,
then consecutive static annotation runs against the same original. It requires
an explicitly selected source hash and a fresh output directory:

```powershell
.\.venv\Scripts\python.exe tools/qualify_static_ink.py INPUT.pdf --output audit-output/NEW_STATIC --expected-sha256 SOURCE_SHA256
```

Add `--selective-pages` to try the same grouping rules on every eligible page
and preserve individual annotations on pages with a measured appearance mismatch.
This research recipe screens changed pages at the exact PDFium display and print
settings and verifies PDF.js display in bounded batches. Renderer and input
errors stop the experiment. Rejected pages keep their original annotation order
and appearances. The assembled and packed file still needs the existing final
verification against the original and the 10% storage gate against Direct.
The report records restored pages and keeps verified Direct when no grouped
pages qualify or when the assembled copy fails appearance verification.

`annotation_ink.py` reuses the existing appearance compiler, opaque-drawing proof,
resource protection and saved-file checks. Missing appearances, image annotations,
unrecognized data and protected references remain ordering barriers. The saved
verifier reconstructs each run from original appearances and checks its annotation
array position independently. This is a research entry point, not a public CLI/GUI
option or a completed real-document qualification. Reports retain the verified
baseline if the static candidate fails; failed and partial recipes are not wins.

The static treatment recognizes BOOX's `/onyxpoints` stream and
`/onyxpointsObjNum` hint as individual stroke-editing data only when they form the
known transport-only stream/positive-decimal pair. The hint is not treated as a
PDF reference: verified qpdf normalization renumbers its stream while BOOX leaves
the historical decimal unchanged. Converted strokes may discard those
editing links under the approved static-copy contract; the rendered vector
appearance is preserved independently. Typed streams, incomplete pairs and other
unknown data remain barriers. Shared point streams remain if another retained
object references them. Missing appearances are never reconstructed from point
data. Ordinary Form calls and annotation appearance descendants are protected
from subsequent page inlining so their saved proofs remain valid.

The first processing-cost refinement removes Direct's final disk-backed root
rebuild. Explicit in-memory reachability cleanup preserves the same cleanup
purpose, including unreachable cycles, while keeping a saved unmerged fallback
and the existing saved navigation/resource checks. Inlining also avoids decoding
non-container Forms and scanning both pen-body grammars. The Direct chain, CLI,
packing recipe and all preservation checks are unchanged; compression-only is
still an explicit selection, not a new heuristic default.

Use stage elapsed times to identify costs inside this chain. Investigate reusing
loaded documents and parsed signatures within a job, and reduce repeated renderer
startup while bounding memory and preserving cancellation. Keep renderer/resolution/
print settings distinct; cached evidence must match its exact verification context.
Validate changes with complete direct jobs and unchanged preservation coverage.
Do not restore an exhaustive optimizer comparison or discard useful transformations
to make a short-document timing target pass.

## Compatibility plan for PDF saves

**Status: proposed.** Production behavior and acceptance rules are documented
in [design.md](design.md). Start with Direct, then qualify the shared preparation
step for Bitmap under its existing study-copy contract.

### What the finished copy must do

Open to the same current document, show the current pages and small marks, and
take readers to the same places through bookmarks, page labels and links. The
source remains the editable master and retains prior saves. The viewing copy can
use a different internal file layout and omit superseded or deleted historical
versions once the active document is proved equivalent.

- **Direct** keeps its exact rendering, geometry and navigation requirements.
  Preserve current text and OCR, images, handwriting, page order and boxes,
  bookmark hierarchy, link targets and hit areas, named destinations, layer
  behavior, attachments, metadata and protected interactive data. Current form
  values, appearances and supported interactions are part of the active document.
- **Bitmap** keeps its documented paper, resolution and supported navigation.
  Require the existing opt-in for Bitmap and a separate opt-in for Flatten text.
  The snapshot step grants no permission to remove search, links, forms, layers
  or editable annotations outside the selected profile's existing contract.
- A source with a signature, signature field, signature permissions, encryption,
  unsupported XFA, unresolved references or unaccounted warnings stays outside
  the new path. Keep the current limits on files, objects, decoding, time and
  scratch space.

### Diagnose the layout before choosing a route

The current strict reader rejects `/Prev`. That pointer can reference an
earlier save or connect the two index sections of a Fast Web View (linearized)
PDF. Fast Web View lets the first page load before the entire file arrives.
Some PDFs also have a linearized base followed by actual appended saves.
A producer name, `/Prev` alone or a `/Linearized` header alone is insufficient
to tell these cases apart. [PDF specification, §7.5.6 and Annex F](https://opensource.adobe.com/dc-acrobat-sdk-docs/standards/pdfstandards/pdf/PDF32000_2008.pdf)

| Source layout | Planned route |
| --- | --- |
| Ordinary PDF accepted by the strict reader | Use the existing Direct or Bitmap path. |
| Verified Fast Web View layout with no appended updates | Prepare a canonical snapshot of the current document and record Fast Web View as the reason. |
| Valid appended saves with a resolved current index | Prepare the latest state, including current object replacements and deletions. Apply the same rule when a linearized base precedes the saves. |
| Existing recognized NeoPdf index warning | Keep the existing narrow exception and its proof. |
| Stale or inconsistent hints, ambiguous index, unsupported input or failed proof | Retain the applicable refusal. Say which condition prevented verification and suggest re-export or Thorough only where that route applies. |

Use the pinned qpdf and the existing strict pypdf reader to check the source.
Confirm the final index, newest-first precedence, free entries and any
linearization layout through structural checks. A source warning requires a
declared layout-specific proof. Every prepared snapshot needs clean qpdf syntax.
Keep exporter-specific and Bitmap index-repair
exceptions tied to their existing warning patterns. Use labels for the cases the
tools can actually establish. An unknown layout can qualify as an incremental
source only after its current index is independently resolved under the same
strict policy.

### Reuse the verified snapshot path

1. Start with `tools/normalize_boox.py`, which already prepares a temporary
   current-revision snapshot and checks it against the original. Separate its
   structural checks from the NeoPdf-only warning exception. Share preparation
   between review and execution, with the existing strict reader as the fast
   path for ordinary inputs. The explicit qpdf-only mode and legacy API defaults
   use their established validation paths.
2. Reserve a fresh temporary path and bind preparation to the reviewed source
   SHA-256. Use the existing qpdf rewrite and resource-preserving options. Read
   the saved snapshot with the existing strict reader and check it with qpdf.
   Reuse `verify_lossless` for the active object graph and streams, including
   currently indexed unreferenced payloads. Qpdf and the source reader must agree
   on which objects are current. Verify newest values and account for freed
   objects so old page content, bookmarks and annotation appearances cannot
   reappear.
3. Enumerate any file-layout-only structures that need special handling in the
   preparation proof. Exclude an xref, object-stream carrier, linearization
   dictionary or hint stream only when its structural role is established and
   it is outside the retained document graph. Verify every unknown or shared
   object as content. If qpdf and the strict reader disagree on the active
   document or an exclusion cannot be proved, stop before optimization.
4. Build the copy through the selected profile's normal path. For Direct, run
   the existing comparison of the final saved file against the **original**,
   including all-page PDFium and PDF.js, geometry, navigation, high-resolution,
   print and detail checks. Use the existing source-reader hook in
   `verify_direct` if the original needs its current-version index resolved for
   structural comparison. For Bitmap, prove the original-to-snapshot step,
   run saved-image and navigation verification on the packed output, and
   qualify readability at matched study scale against the original. Use fresh
   comparisons when qualifying the new routes. A size-only result establishes
   storage savings and carries no rendering-speed claim.
5. Recheck source and output hashes, enforce the existing profile's benefit and
   publication rules, and write the terminal report. Keep the work under the
   existing time and disk budgets. Cancel or clean up only the job's temporary
   files and owned partial outputs. A failed proof or no-benefit result can
   leave a report without a copy. The user continues using the source.

### Make the supported cases automatic

- Direct review should say, “We’ll verify the current version before making a
  viewing copy.” Reuse the existing review and confirmation flow. The normal
  Windows picker, drag-and-drop launcher and Direct CLI/API must apply the same
  rules. Report a specific reason for failures, such as an unreadable current
  index or a bookmark mismatch, through the existing per-file result.
- Record the preparation reason and proof policy, original and snapshot hashes,
  tool identity, phase timings and final proof coverage. Bind recovery to those
  fields, the selected profile and settings, and the saved output/report hashes.
  Check `batch_workflow.py` at review, child launch and result recovery. Reproduce
  runs with an exact build and settings, and use a fresh folder for a changed
  policy. An empty list of reused pages still represents fresh comparisons.
- Begin with Direct. Enable Bitmap on the new layouts only after the same
  snapshot proof and mode-specific tests pass. An input with unsupported Bitmap
  features may be offered Direct through the existing workflow. Report a failed
  preparation in the selected mode. A mode change requires user selection.

### Implementation and qualification order

1. **Reproduce both causes.** Generate a plain PDF, its qpdf-linearized twin and
   an append-saved variant with a known current-state reference. Confirm how
   the released build treats each. Include a source with no optimization benefit
   so the qualification distinguishes support from useful output. Check a small
   representative set of previously refused, authorized files in the released
   Thorough mode, one PDF at a time. Use that evidence to validate the current
   fallback and establish a comparison baseline.
2. **Qualify Direct for clean Fast Web View.** Verify the structural distinction,
   temporary rewrite, preservation and automatic Windows flow. The Direct path
   covers two classic index tables and checks qpdf's hint validation and active
   object offsets against the strict source reader. Keep the plain and NeoPdf
   controls in the same runs. Real-document and native Windows qualification
   remain separate gates.
3. **Implement and qualify Direct preprocessing for clean incremental saves.**
   Follow the [roadmap](roadmap.md#incremental-save-preprocessing-for-direct).
   Qualify classic-table chains first. Use an independently built current-state
   reference and the freed-object regression to check newest-entry precedence.
   Test cross-reference streams, mixed chains and linearized bases with appended
   edits before widening eligibility. Give Fast Web View and incremental
   preparation distinct reasons in the report.
4. **Qualify Bitmap and the packaged workflow.** Reuse the proven preparation,
   preserve existing eligibility, and review the saved study copies and supported
   bookmarks. Build a fresh Windows ZIP and installed skill from maintained
   source. Run fresh CI and test the extracted package in the native picker,
   review, run, cancel and open-output flow. Update the design, test guide and
   user instructions when behavior changes. [Release checks](testing.md#bitmap-study-copy-release-acceptance)

### Regression and release gates

| Exercise | Required evidence |
| --- | --- |
| Plain control, clean Fast Web View, one and multiple appended saves, linearized base plus later edit | Correct route and page count. Latest values and references match an independently built reference. |
| Classic index tables, index streams and supported mixed chains | Newest trailer and object binding wins. Replaced or freed objects never reappear. Unsupported variants get an explicit result. |
| Latest edits to text, drawing, page order, bookmark hierarchy, link target and hit box, annotations and form values | Final Direct copy matches the current source in structure and on every page. Browser checks exercise supported interactions and link jumps using a disposable profile. |
| Unreferenced active payloads, shared objects and attachments | Snapshot retains the payload and reference relationships. |
| Changed hint/length/index pointer, truncated update, unresolved references, warning, signed or encrypted file | Safe result with the expected reason and no published copy. Include a control with a signature outside the page tree. |
| Bitmap-eligible drawing and nested bookmarks, plus an incompatible feature and a text input | Study-scale and print samples retain small marks and bookmark jumps. Existing eligibility and explicit text choice apply. |
| Source changes after review, collision, timeout, cancellation, disk exhaustion and interrupted publication | No overwrite, stale reuse or partial copy. Recovery validates the matching policy and saved hashes. |
| CLI/API, Windows mixed-file batch, and fresh release ZIP | Same eligibility and preservation outcome through supported entry points. One declined file leaves the rest of the batch usable. |

- Run the focused generated tests, the full suite and the existing
  compatibility fixture, render and browser steps. Run native-viewer checks on
  the extracted package before declaring the new routes ready. [Test guide](testing.md#generated-compatibility-matrix)
- Use an authorized real-document sample spanning Fast Web View, genuine
  incremental saves and ambiguous inputs. Include graphics-heavy notes, text
  with navigation and ordinary controls. Run one document at a time. Freeze the
  source hashes, settings, package and expected outcomes, then compare the
  released and candidate builds. Keep an independent holdout for each new case
  and keep source paths and receipts in ignored `audit-output/`.
- Count verified, usable copies once per unique source. Report Direct passes,
  Bitmap visual-review outcomes, safe refusals, no-benefit and failures. Record
  unfinished cases and applicable Thorough results. Run the full frozen corpus
  after the representative sample and holdouts pass. Keep the 90% beta coverage
  target on the roadmap and report the actual result, including any gap.
- Track extra preparation time, end-to-end latency, peak working memory and
  scratch use on new and existing supported inputs. Preserve the ordinary fast
  path and verify the largest applicable control fits the current budgets.
  Measure viewing performance at matched content scale, including first-page
  latency where Fast Web View matters. If either
  new route fails preservation or cannot be bounded, release only the qualified
  route and record the remaining refusal. Each route needs the complete
  preservation and viewer evidence above before release.
