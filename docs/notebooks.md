# PDF notebooks and LaTeX

This opt-in study derivative can omit, reorder or misread content and loses original geometry and interactive features. Keep the original. Review every page. No viewing-copy verification applies. Use trusted PDFs, caches and templates only. XeLaTeX runs with shell escape disabled, but TeX is not sandboxed.

## Release notes for the notebook workflow

- Create editable study drafts from native text or local OCRia, or retypeset a saved bundle without inference. The viewing-copy defaults are unchanged.
- Compare the original, source clips and draft together. Review individual equations, keep source evidence for uncertain content, and save source-bound corrections in a new file.
- Styled presets reserve 28 pt for running headers. Custom values still apply. If a tall heading exceeds the available space, the export log and `review.json` report a layout warning separately from page review flags. Use the suggested `headheight` in your theme YAML and retypeset into a fresh folder. Native LaTeX uses its existing report-class layout.

**Check every equation against the original, even on pages with no flags.** A successful build, a retained source clip or agreement between readings cannot establish transcription accuracy.

## Windows quick start

1. Open **Create Viewing Copies.cmd** and choose **LaTeX notebook…** (Alt+N). The main window's verification checkbox applies only to viewing copies. It starts checked for **Skip verification**.
2. Browse to a trusted PDF or select **render-only** and browse to a completed bundle. Check the suggested new folder. Existing names get a numeric suffix. Leave Pages blank for all pages or enter a range such as `2-5`.
3. Choose a theme. **Sample** opens its bundled synthetic image without inference. **Advanced settings** exposes figure sizing, crop/caption JSON, paper, columns, margins, fonts, size and heading family. Blank fields inherit the preset. OCRia slots and MTP are enabled only in explicit OCRia mode. Auto chooses the engine itself.
4. Choose an [accuracy mode](#accuracy-and-review). **Plan only** checks selection and reports the engine without running inference. A plan cannot prove the fonts, model or GPU will work. **Export notebook** (Ctrl+Enter) starts a separate worker. Auto can start local inference. Use Digital or Render-only to avoid it.
5. **Show log** displays worker output. The moving bar indicates activity. **Cancel** requests a stop in that worker at a safe boundary. Wait for an in-flight single-slot request, page render, model-file check or TeX pass to return. Wait for it to stop before retrying. Successful checkpoints can be reused. If publication already finished, keep the bundle and choose a new folder.
6. Open **PDF**, **Review**, **TeX**, **Markdown**, **Assets** or **Folder** after export. Windows uses the registered file association. Compare every source page, including pages without flags. To correct a crop or caption, use [figure edits](#original-figure-crops-and-sizing) and render again to a fresh folder.

## Accuracy and review

These settings apply only to study notebooks. No handwriting database or training is required. All inference is local. Cross-document handwriting examples are disabled unless you choose a crop, a folder and a label. Page caches, source snapshots and saved decisions stay private to the local workflow.

| Accuracy | What the exported notebook contains | Extra inference |
| --- | --- | --- |
| **fast** (default) | A draft with basic checks. Suspected repeated passages, numeric OCR tables and tables adjacent to chart descriptions or figure captions trigger the original page until explicitly reviewed. | None beyond normal extraction |
| **thorough** | Also checks graphic regions, includes original pages for comparison and reports equation disagreements. | Live OCRia rereads pages containing recognized display math, inline equalities, figure markers, numeric tables or repeated passages. |
| **fidelity-first** | Shows a source snapshot for **every undecided page**. Only accepted or corrected pages are typeset. | Live OCRia rereads every complete page. |

The fast setting retains the existing one-pass behavior. In the two advanced modes, **Compare… → Equations** shows per-expression checks and alternate readings. **Advanced settings → Units JSON** supplies known dimensions. **Second local model** is optional and requires explicit OCRia selection.

Thorough and fidelity-first require a Markdown bundle with the source PDF available for offline use. **Render-only never starts OCR**. An existing bundle can be checked and typeset again, but absent regional readings stay absent. Digital never starts OCR. A source snapshot is a rendered image with finite resolution. It cannot replace the original PDF. If a page needs a snapshot and none is available, supply the original PDF alongside the cache.

In live OCRia mode the second pass uses the same local OCRia model, in one slot with the selected MTP, after the main server exits. It reads two overlapping bands along the longer page axis with the original prompt and a separate pixel budget. One ordered inference worker overlaps image preparation with decoding. The same one-slot server can then handle focused crops. The extra readings cost time. A regional reading can split an equation or see it twice. Only distinct normalized equation strings are compared across overlapping bands. No vote or model response replaces the first reading. Missing regions remain reviewable and retryable. Page and region cache keys bind the source, profile and region, with an additional first-draft digest for regions.

### Fast Unverified and later verification

Fast remains the default. **Fast Unverified** (`--accuracy fast-unverified`) skips full review flags, coverage, layers, equation previews and additional model checks. It still checks PDF identity and cached data integrity, compiles the document and retains raw OCR. It also keeps cheap source holds for suspected numeric or graph-derived tables, repeated or incomplete text and recorded retry differences. The banner and skipped status apply even if the warning list is empty. No mode proves transcription accuracy.

Select **Verify cached** after an unverified export, or choose Render-only and select the new bundle. Choose Thorough and export to a new folder. This checks the original raw transcript locally. Re-select the relevant decisions and figure overrides if needed. The original PDF is required. There is no inference call and no attempt to reconstruct alternate readings missing from the bundle.

For older bundles rejected because derived rows disagree with the raw transcription, first inspect the source. Opt in with **Rebuild legacy derived rows** in Render-only or `--from-cache BUNDLE --rebuild-rows-from-raw --output NEW_FOLDER`. Missing or mismatched raw digests cannot qualify. New records include the derived rows hash and schema version. Recovery preserves previous rows and records which pages changed. Digest agreement cannot prove historical authenticity or distinguish an old parser from tampering in a legacy bundle.

In **Compare → Queue**, filter detected issues by scope, kind or status. Inspect the original before accepting an alternate expression or editing the math without delimiters. Accept only where a suggestion exists. Ambiguous or repeated expressions cannot be replaced safely and remain unresolved. Keeping a source clip without a unique anchor or usable box holds the page instead. Bulk confirmation shows the count, skipped items and overwrites. Undo reverts one whole operation. Ignore and source-confirm are manual records and never mark the export verified. Save a new decisions file, then re-export. Use page edits and item replacements separately on a given page.

### Equation evidence and uncertainty

With the original PDF available, a checked OCR notebook can compare isolated display equations against visible, selectable glyphs. It uses baseline positions, font size, weight and simple script attachments to find a unique corresponding line. A case, sign, prime or weight discrepancy can display a vector clip of that line in the study copy. The raw transcription stays in `source-N.md`. Review the evidence under `pages[N].inspection.native_equations`. A clip is a visual reference and does not become an editable formula. A bold letter is not proof of a vector. Hidden text, repeated matches, rotated pages, stacked fractions, complex scripts and unclear boundaries can prevent a match. An absent warning does not mean an equation matched.

Handwriting paths and scans usually lack usable native glyphs. Fast checks include a few specific consistency cues, such as displaced sine cells in a sparse trigonometric matrix, a basis label repeated in its own expansion and a changed factor across an explicit implication. The factor check requires small integer or fractional products and the same simple symbolic factor. It cannot infer whether a contradiction came from the author or transcription.

When independent crop readings are present, **Compare → Equations** lists observable differences including case, derivative and vector notation, frame marks, sign scope, integral bounds and cancellation. An otherwise identical expression with a disputed frame can appear as a review-only counterpart. This weaker association cannot supply a suggestion for acceptance. Missing, ambiguous or conflicting evidence still requires source inspection. Matching readings can share the same error. Fast Unverified skips these comparisons.

### Local rendering and cache behavior

The Windows notebook CLI and desktop worker can prepare page images in separate CPU processes. Each worker verifies the original file digest, opens its own PDFium document and renders at the same resolution as the serial path. At most three workers handle the current page and the next two. PDFium objects never cross process boundaries. A failed worker falls back to the original renderer. Cancellation waits for any active native operations to return.

For a source PDF without forms, the Windows renderer can reuse lossless RGB pixels and the figure page's rotation and digital-page classification. It keeps figure, coverage and appendix images separate. Cache keys include the source SHA-256, page, image purpose, rendering code, PDFium library and runtime versions, plus Windows font metadata. Changes to OCR, decisions, crop overrides and themes are applied after reading the original pixels. Every export reruns crop validation, coverage checks, review decisions, TeX generation, compilation, pagination checks and the final source hash check as applicable. The cache never supplies the finished notebook or the chosen answer to a transcription dispute.

The private file `.localvault_cache/notebook-rgb.sqlite3` under `NOTEBOOK_OUTPUT` has a 256 MiB database limit. Temporary staging and SQLite journaling use additional space during a build. Entries are checked against their key and content digest. Missing, corrupt or unavailable entries fall back to rendering. This cache contains readable source material. With no notebook export running, it can be removed to force fresh rendering, including after changes to fonts installed outside the standard Windows font folders. Keep the separate OCR checkpoints and review bundles. Form PDFs and unsupported environments continue to use the serial source renderer.

Equation previews use independent, bounded XeLaTeX jobs in temporary folders. Results are checked and placed in source order on the calling thread. Failure of one group is recorded on its equations. No equation is replaced. OCRia slots, model settings and the opt-in regional workflow are unchanged.

### Optional dense-page review

Preview the planned review windows locally without inference.

~~~powershell
& ".\Create LaTeX Notebook.cmd" "./notes.pdf" --engine ocria --accuracy thorough --adaptive-regions --pages 1-5 --plan
~~~

Remove `--plan` to run. OCRia still reads the whole page first. This CLI option replaces the usual overlapping halves in **thorough** mode. The planner estimates line pitch in narrow vertical samples, then looks for a clear column gutter or horizontal gaps outside detected graphics. It reads two to four windows directly from the PDF at up to 300 DPI within the pixel budget. Only whitespace overlaps. Sparse pages, unresolved pitch and missing safe seams skip this stage. Other focused checks can still run. Noise and ruling can block cuts. A gap cannot prove that an equation ends there.

In review JSON, `region_plan` records the preview dimensions, pitch in preview pixels, reason and ordered boxes in displayed coordinates from 0 to 1000. Regional readings keep independent signatures and boxes. Compare groups duplicate prose and equation discrepancies without deleting source occurrences. Crops never replace the full-page draft. Check the regional status for skipped or incomplete checks. Offline rendering never fills missing readings.

The structure audit lists headings and ordered-list markers. It checks regional labels against the draft within each region and reports possible omissions or reordering. It cannot establish completeness. Blank OCR or repeated passages can hold a draft for review. A redundant display wrapper can be removed before the existing TeX allowlist runs. Raw Markdown remains unchanged.

Advanced exports list possible side notes, grids and uncovered graphics under `inspection.unverified_regions`. Up to twelve original snapshot crops per page are stored in `evidence/`. Additional boxes refer to the full snapshot. Colored pixel counts describe a crop only. They cannot establish a strikeout, label or sign. In fast proportional layouts with a built-in styled template, an unresolved whole-page fallback can link to its appendix snapshot with an unverified description. Ambiguous nearby drawings may share a source band. Original crops remain in assets.

See [implementation references and decisions](notebook-influences.md).

### Compare and correct

1. Use **Compare…** after export or open it and choose an existing trusted bundle containing `review.json` and `notebook.pdf`. The original PDF must match the saved hash.
2. Select a source page. Blue outlines indicate proposed crops. Dashed outlines show possible unmapped graphic regions. Toggle the overlay or zoom to check annotations. These are geometry hints, not proof that all writing was read. **Checks and readings** includes available alternate readings. **Typeset PDF** opens the source marker when available. Use the output page selector to follow long derivations.
3. Edit the Markdown and choose **Use correction**, or choose **Accept draft** or **Keep original**. Accepting a draft explicitly releases flagged content. Confirm every table against the source first. An unresolved draft remains accessible in the Markdown pane and original files.
4. **Save decisions…** writes a new JSON file and prepares Render-only. Choose the desired output settings and **Export notebook**. A PDF hash, selected page numbers and per-page draft hashes must match. A changed draft needs fresh review. Use the same decisions file on later exports. Use separate [figure edits](#original-figure-crops-and-sizing) to adjust crops or captions.
5. Inspect the new PDF. Original OCR stays in `source-N.md`. Edited pages also have `corrected-N.md`. The review report records the decision, alternate readings, unresolved regions and any pages shown as images. Read the original before relying on any handwritten signs, units or cancellations.

~~~powershell
& ".\Create LaTeX Notebook.cmd" "./notes.pdf" --engine ocria --accuracy thorough --pages 1-3 --plan
& ".\Create LaTeX Notebook.cmd" --from-cache "./exports/notes" --render-only --accuracy fidelity-first --review-decisions "./decisions.json" --output "./exports/notes-reviewed"
~~~

### What the checks mean

- Repeated runs of three substantial blocks and possible numeric OCR tables are review triggers. Legitimate repetition and actual tables can also trigger them. Neither check proves fabrication. Chart values in prose and some unusual table formats can escape detection.
- Fast checks broken delimiters, selected missing operands, incomplete expressions and simple integer arithmetic. Advanced modes also perform the [engineering checks](#engineering-checks) below. A flagged source mistake is left intact.
- Graphic coverage compares raster candidates and embedded image placements with proposed figure rectangles. Text, grids and page decorations can trigger false positives. A partial automatic raster crop can expand to include a single enclosing image and nearby strokes. For consecutive same-row raster diagrams it also checks the gap for intervening source ink. When present it widens the first automatic crop and flags the preserved area for manual review. A formula captured this way is image content and may still be absent from the transcription. The previous crop remains available in assets. Manual boxes and vector clips are unchanged. Full-page fallbacks in the advanced modes link to source context.
- `pages[N].inspection.reviewed_equations` counts matching occurrences of normalized display equations and inline equalities in a human-reviewed page. Signs and scripts matter. Accepting the unchanged draft is self-agreement. It cannot provide an independent accuracy estimate. Use separately prepared references for evaluation. Compiler warning counts, crop coverage and model agreement do not measure recognition accuracy.

### Reading the review flags

An OCR diagram description can disagree with the source. When it is followed by a numbered figure caption, the exporter retains that transcribed caption and withholds the model's separate description. Short captions stay with their images when the Markdown structure permits. **Checks and readings** shows the withheld description. A caption check is a request to inspect the source, not a confirmed error.

If two automatic markers disagree with two distinct side-by-side embedded images, the exporter retains both displayed placements instead of assigning the old captions. Annotations between the images may require a shared full-width view. The original image files, bounds and unconfirmed labels remain available for review. Explicit crops, manual overrides and vector clips do not use this reassignment. An unresolved automatic pair in an advanced mode may use a source band delimited by full-width whitespace. A whole-page no-content marker shows the source and asks you to confirm that it is blank.

Even Fast checks for a repeated indexed equality, self-reference with an extra term, an empty sum, identical symbolic summation bounds, a possible integral without a differential and a changed point label across a time derivative. The unusual form may be intentional or present in the source. Compare the evidence before editing. Earlier render diagnostics are stored separately when retypesetting the same raw draft.

## Engineering checks

Use a trusted PDF or completed bundle. These commands use the notebook accuracy selector, which is independent of the viewing-copy profile.

~~~powershell
& ".\Create LaTeX Notebook.cmd" ".\notes.pdf" --engine ocria --accuracy thorough --pages 1-3 --units-file ".\units.json" --output ".\exports\review"
& ".\Create LaTeX Notebook.cmd" --from-cache ".\exports\review" --render-only --accuracy thorough --units-file ".\units.json" --output ".\exports\recheck"
~~~

The optional units file maps LaTeX symbols to physical units. Escape backslashes as JSON requires. A base declaration applies to indexed forms unless you specify an override. Use separate exports for sections where a symbol has different meanings. The following example applies only where the notes define these quantities accordingly.

~~~json
{
  "p": "Pa",
  "\\rho": "kg/m^3",
  "\\phi": "m^2/s",
  "V": "m/s",
  "g": "m/s^2",
  "y": "m"
}
~~~

In this example adding velocity potential to pressure is dimensionally inconsistent. Without known definitions the checker does not assume that every phi represents a velocity potential. It can infer some definitions such as “$p$ is pressure” and quantities carrying units on the same page. Check the assumptions in **Checks and readings**. Prefer explicitly typeset units like `3\text{ km}` to ambiguous juxtaposition.

The checker uses a restricted expression parser and bounded rational polynomial arithmetic. It never evaluates an OCR string as Python. It can compare continued lines, explicit rearrangements, simple substitutions and conversions, integer powers, fraction signs and antiderivatives by differentiation. It flags changes such as a dropped zero subscript or a vector losing its arrow. Trigonometric factors in the supported grammar are symbolic atoms. Results are conditional on valid denominators. For first and second scalar partial derivatives it checks order, uses dimensions when known and flags adjacent definitions of the same gradient with opposite right-hand sides. It treats the quotient as a symbol. It does not expand differential operators or prove a PDE. The checker does not solve general systems, infer all constants, prove domain equivalence, perform arbitrary integration, or interpret every alignment, matrix, differential, cross-out or diagram. A legitimate new assumption or changed notation can produce a flag.

The `math_status_counts` summary and `pages[N].inspection.math_review` distinguish four outcomes.

| Status | How to use it |
| --- | --- |
| analyzed | At least one limited check ran. Inspect the named checks before trusting the result. |
| review | Inspect the stated discrepancy or alternative against the source. |
| unresolved | A parsed definition or step lacks sufficient context for a conclusion. |
| unsupported | The expression or some operation exceeded the supported grammar or limits. Inspect its reason. |

Neither an analyzed expression nor a verifier “match” certifies the handwriting. A second model can agree with an erroneous crop. Separate conflicting evidence stays visible. Use **Keep original** whenever unsure.

### Source, shape and reading evidence

- In **Compare…**, choose **Original**, **Coverage**, or one of the available **paths**, **colored** and **images** views. Coverage uses green for associated text, blue for crops, amber for uncertain regions, red for unmapped candidates and gray for context. Coverage of a band is not proof of transcription. The sparse layer views are diagnostic approximations. They can contain ordinary vector graphics, lose transparency or omit unsupported transforms. They never replace the original.
- Each compressed `evidence/paths-N.jsonl.gz` record includes available drawing commands, sequence, layer, width and colors. The PDF draw order does not establish the physical pen order. The BOOX adapter source reads timestamped shape entries and pressure samples for supported native formats. Those values cannot be reconstructed reliably from an exported PDF. This notebook workflow consumes PDFs, not native pen streams.
- In live Thorough mode a disputed page receives at most one automatic detail read. Fidelity-first can inspect up to three likely line regions on each complete page. Candidate selection uses ink density and horizontal features. A candidate may include a heading, drawing or more than one equation. No candidate is silently treated as ground truth.
- In **Equations**, choose an expression. **Next to check** steps through flagged or unresolved items. The pane shows the exported draft, available TeX preview, token changes, and structural cues for fractions, integrals, scripts, parentheses and equalities. Preview generation uses only allowlisted expressions and disables shell escape. A failed preview leaves the draft reviewable. A uniquely matched single-expression OCR crop can be compared automatically. Otherwise drag a rectangle on the source and choose **Compare shape**. Detected bars and relative component heights are hints, not symbol recognition.
- Choose **Retry OCR…** on a selected crop to prepare a fresh one-page export. Review the settings, then choose **Export notebook**. Equivalent CLI options are `--engine ocria --accuracy thorough --pages 1 --retry-region 120 230 810 450`. Coordinates use the displayed page from top left on a 0–1000 scale. The worker can reuse matching full-page checkpoints. Different slot profiles can require another full-page reading. A manual retry gets its own evidence directory. Inspect **Checks and readings** before applying anything to the Markdown.
- To opt into handwriting examples, drag a crop and choose **Examples…**. Confirm a label and a private folder to save one image and label in a new JSON file. Select lookup to compare the crop with that folder's normalized shapes. No examples are saved on ordinary corrections. The suggested labels are not confidence scores, are never inserted automatically and are not sent to a model. No automatic training or database service runs.

### Optional local second model

Only enable **Second local model** or `--independent` with a configured local vision pair and explicit `--engine ocria` in an advanced mode. Set `NOTEBOOK_VERIFIER_MODEL` and `NOTEBOOK_VERIFIER_PROJECTOR` to the GGUF files, or supply `chandra-ocr-2.Q8_0.gguf` and `chandra-ocr-2.mmproj-q8_0.gguf` under `OCRIA_MODEL_DIR`. Both files must exist. Plan mode checks them without inference. Never enable it for a render-only run.

The OCRia server exits before the second server starts. The reviewer gets a crop and its proposed reading over loopback. It does not get tools. Review verdicts are associated with model and candidate hashes. Missing or unusable responses generate warnings. This is experimental. A tested verifier agreed with a wrong exponent. Its opinion cannot approve a page. No remote model or network service is required.

## Choose the exporter

| Desired output | CLI | Inference |
| --- | --- | --- |
| Reflow a born-digital PDF, preserving original charts | notebook_pdf.py --engine digital | None |
| Typeset scanned or handwritten notes | notebook_pdf.py --engine ocria | OCRia only |
| Change typography or fix figures in a completed notebook | notebook_pdf.py --from-cache DIR --render-only | None |

The default CLI engine auto selects digital if all selected pages pass the native-page heuristic. Otherwise it selects OCRia, the only live OCR engine. Explicit selection is preferable for comparisons. A digital PDF can still contain raster photos or scans, and its reading order may be incorrect.

## Prerequisites

After normal Python setup, run `.\.venv\Scripts\python.exe -m pip install -r requirements-notebook.txt`. Install Pandoc and XeLaTeX, with fontspec, unicode-math (if choosing a custom math font), geometry, amsmath/amssymb, adjustbox, titlesec, fancyhdr, hyperref, needspace, multicol, longtable, booktabs, ulem, multirow and related TeX packages. Install the selected theme fonts. Check pandoc --version and xelatex --version.

OCRia requires OCRia-1.Q6_K.gguf and OCRia-1.mmproj-bf16.gguf from the [GGUF conversion](https://huggingface.co/prithivMLmods/OCRia-1-GGUF), the exact [provider prompt](https://huggingface.co/llamaindex/OCRia-1/raw/main/prompt.txt), and a compatible llama.cpp build (b12969 CUDA 13.5 used in testing). The code verifies pinned hashes; plan first.

Set process environment variables before launching the app. The default output root is `~/Notebooks`. Checkpoints live in `NOTEBOOK_OUTPUT/.localvault_cache/<source SHA-256>`. Keep caches and reports private. The app does not load a vault or read its .env.

~~~powershell
$env:NOTEBOOK_OUTPUT = "$HOME/Notebooks"
$env:OCRIA_MODEL_DIR = "$HOME/models"
$env:OCRIA_SERVER = "$HOME/models/llama-server.exe"
$env:OCRIA_PROMPT = "$HOME/models/ocria-prompt.txt"
~~~

Explicit digital mode does not need a model server. OCRia is managed locally; do not overlap inference servers on an 8 GB GPU. The GUI suggests a fresh subfolder under NOTEBOOK_OUTPUT.

### Native text, vector handwriting and scans

Auto chooses one engine for the selection. It checks each page until a page needs OCRia, then reports the reason. A page can qualify for vector figure clipping without providing a complete native transcription.

- Native text can use Digital when the existing native-page checks pass and the additional source checks find no mixed content. The existing digital figure detector can preserve PDF clips, including curves and labels. A detected figure covering the suspect strokes with a nearby numbered caption can explain a complex plot.
- Vector pen paths have coordinates but no inherent text semantics. Auto looks for ink or stamp annotations and repeated short diagonal or curved segments alongside text. It also checks for hidden text and substantial bitmap placements, including tiles. A selectable header alone cannot establish coverage.
- Bitmap pages and pages with only a hidden OCR layer use OCRia in Auto. Source images stay in color. There is no automatic deskew, contrast stretch, binarization or bleed-through removal. Such changes can erase minus signs, light ink and dots.
- These are screening heuristics. Small annotations can escape detection and a complex graphic can trigger extra OCR. For known mixed pages choose OCRia explicitly. Select Digital to avoid inference, then verify the original manually. Auto does not combine two transcriptions on a page.

Full-page OCRia renders annotations at 300 DPI before reducing the image to about 4.1 million pixels with Lanczos and sending lossless PNG. Effective sampling can be much lower on a large PDF page. Focused crops render from the PDF again within the crop budget. Enlarging a scanned image cannot restore absent detail. Crop readings remain review evidence.

### What Digital preserves

Digital uses the original PDF without inference. Auto still applies its separate whole-selection checks first. Use Digital explicitly when a mixed document needs a source-backed copy without an OCR request.

- Prose stays editable. A smaller, tightly adjoining number or short identifier with a measured baseline shift in the same font family can become a subscript or superscript. The exporter does not derive algebra from a fraction bar or infer an unknown character from its neighbors.
- An ambiguous formula, a suspicious font mapping or a persistent two-column layout can be kept as a PDF strip bounded by horizontal whitespace. These strips use the source page's vector graphics and text. A chart near a numbered caption can supersede an apparent table formed by its axes. Check the caption against the clip. Region detection can include adjoining prose, leave a small script unresolved or group independent columns incorrectly.
- Digital can separate an unrotated image placement from visible selectable prose when the remaining character stream agrees with an independent page trace. For that mixed case it uses a rendered crop instead of importing an invisible text layer. Overlapping placements, ambiguous ink, incompatible geometry or unaccounted hidden text can trigger the original page instead. A full original page can also appear when a required clip fails verification.
- For pages with extracted text, `native-N.txt` retains the native text extraction separately from `source-N.md`. In eligible mixed pages the extraction excludes the image text layer. Use `pages[N].native_bands` in `review.json` to see displayed coordinates, reasons and identifiers. Match these to `figures[N]` and the assets directory. A source strip preserves appearance, not an editable equation. The extracted text file may still have incorrect glyphs or reading order.
- Re-extract from the original with Digital to apply these checks to old bundles. Retypesetting an existing draft cannot reconstruct missing source geometry. Keep the original PDF available for rendering. Cropped PDF assets may retain off-crop page content and duplicate embedded resources. They are not redactions. Review before sharing.

### Incomplete readings and disputed formulas

A stop response can still contain an unclosed Markdown wrapper, an unfinished HTML table, runaway TeX spacing or a repeated tail. The exporter checks these signals before checkpointing. A parallel truncation goes to the existing single-slot recovery path. An invalid single-slot answer gets at most one anti-loop retry per attempt. A lost single-slot server can restart once. A new invocation may retry unfinished pages. Previous raw and response files are moved together into a fresh previous-* subdirectory before a new reply is saved. Keep the private checkpoint directory to retain failed attempts.

An incomplete draft stays source-backed until corrected. A completed retry that changes or omits earlier formulas shows the original by default. Compare lists the earlier expressions as unverified. This comparison uses available earlier files in the same profile. Old exported bundles alone cannot reconstruct missing attempts. Empty or incomplete regional results cannot count as confirmation.

The pinned prompt asks for chart data as tables. Check every value against the source. Numeric and chart-table holds are heuristic. An OCR-generated diagram description or Mermaid block is unverified. Review flags also identify formula-like descriptions, graph interpretations and equalities inside radicals. No flag supplies a replacement symbol or number.

## Run examples

~~~powershell
& ".\Create LaTeX Notebook.cmd" "./slides.pdf" --engine digital --pages 1-3 --plan
& ".\Create LaTeX Notebook.cmd" "./slides.pdf" --engine digital --pages 1-3 --output "./exports/slides"
& ".\Create LaTeX Notebook.cmd" "./notes.pdf" --engine ocria --pages 22-26 --plan
& ".\Create LaTeX Notebook.cmd" "./notes.pdf" --engine ocria --pages 22-26 --theme times-academic --output "./exports/notes"
~~~

Page numbers are one-based PDF positions; 5- means page 5 onward. Plan mode does not start inference. Use a fresh destination. Interrupted runs can reuse valid page checkpoints.

OCRia uses a single page rendered at 300 DPI initially and downsampled to the provider pixel budget; with provider prompt, greedy first pass and thinking off. It guards against loops/truncation, retains raw Markdown, and uses Pandoc/XeLaTeX with source outline/bookmarks. No second model reviews the transcription. The notebook defaults to native MTP4, automatically two slots when multiple source pages are selected and one slot for one page. Each page is still a separate image/prompt. Use --ocria-slots auto/1/2 and --ocria-mtp 0–8 (0 disables MTP). The two-slot server allocates 49,152 total context and caps each first attempt at 16,384 output tokens; single-slot uses 32,768 context and 24,576 output tokens. Truncated, incomplete or transport-failed parallel pages retry with a single slot and full first-attempt budget; successful pages are kept. Per-page review records actual slot count and MTP. Different inference profiles get separate checkpoint directories. For offline retypesetting choose the completed notebook bundle, particularly when multiple cached profiles exist. Digital uses text/geometry without inference; native math/read order still needs review.

## Long-run progress, failures and recovery

The CLI console and dialog log show model-file validation, cached versus pending page counts, the active slot/MTP profile, server log location, GPU readiness and each successful checkpoint. While a request is still running it prints a heartbeat roughly every 20 seconds. A dense page may take much longer than an ordinary slide; elapsed time alone does not mean the model is stuck.

The initial GPU check retains the existing 6,400 MiB free-VRAM floor and rejects competing inference/simulation processes. It is not a reservation or a runtime cap, and there are no new hard RAM or temperature cutoffs. The floor can be set lower or higher for a particular machine using the process environment (OCRIA_MIN_FREE_VRAM_MIB); for example, in PowerShell, $env:OCRIA_MIN_FREE_VRAM_MIB = "6200". A lower threshold is not proof that the model fits without spill; check actual GPU and RAM/paging behavior. Keep competing model/simulation jobs closed.

If the two-slot model fails to start or a page fails/truncates, the runner closes that server and retries unfinished pages with one slot and its larger output budget. If the single-slot server dies, it restarts once and resumes only unfinished pages. If a live server rejects an individual page, the original page is retained as an explicitly incomplete result and subsequent pages continue. Incomplete pages are not marked as successful cache hits. A repeated server failure stops with the reason, log/cache directory and recovery suggestion.

If interrupted before final export, rerun the same command. If a PDF was already created with incomplete pages, rerun using a fresh --output directory; valid OCR checkpoints are reused. To diagnose failures, inspect review.json, server.log and command.json in the printed cache folder and its parallel-server/sequential-server/sequential-restart subfolders. Avoid deleting the cache unless intentionally starting from scratch. A different MTP/slot profile produces a different checkpoint cache.

## Offline compatibility

Use `--from-cache DIR --render-only` with a LocalVault review bundle, an export-report folder, a compatible legacy structured-pages directory or a single OCRia profile. Supply the PDF as a positional argument if it moved. A recorded hash must match. Old bundles without a digest cannot establish provenance. Verify those manually before reusing them. Pass a fresh output directory even after a partial export. For legacy trial folders use `--from-trial DIR`. No model inference occurs during offline rendering.

### Integrity, legacy compatibility and recovery

- **Digest and derived-row provenance:** Loaded pages record `raw_provenance` (`"verified"` when `raw_sha256` matches, `"unavailable"` when omitted in a legacy bundle) and `rows_provenance` (`"verified"`, `"derived"`, or `"migrated_legacy"`). Valid legacy Windows CRLF/LF bundles remain accepted when their normalized or CRLF digest matches.
- **Legacy pre-repair caption-math migration:** Only rows that match the exact previous `rows_from_markdown()` output for image-alt caption math auto-migrate: canonical `rows` are regenerated, the original list is retained under `previous_rows`, `rows_provenance` is set to `"migrated_legacy"`, and a warning is appended. Any other row/raw disagreement or digest mismatch fails with a `ValueError` naming the source path and recovery guidance, without modifying original files.
- **Malformed review bundles and legacy `page-*/entry.json`:** Torn JSON, invalid UTF-8 in `raw.md`/`source-N.md`, non-object entries, invalid `warnings`, and invalid `outline` keys or values fail loudly with the file path and instructions to keep originals intact and inspect or re-export.
- **Figure confidence metadata:** Non-numeric or unrecognized `confidence` values in figure markers are never trusted; `extract_figure_markers()` sets `uncertain: true`, `confidence_status: "unknown"`, and emits a warning. `format_figure_marker()` rejects invalid confidence values.
- **Checkpoint quarantine:** When a corrupt or mismatched `page.json` is replaced during recovery, the previous evidence is moved non-destructively into a `corrupt-*/` subdirectory containing `page.json` and `reason.txt` inside the page checkpoint folder. Inspect `reason.txt` before deciding whether to keep or manually delete old quarantine folders after a verified export.
- **Run locks and PID reuse:** New lock files write three lines including `ct_ns=<int>` (process creation timestamp in nanoseconds). On Windows without `psutil`, a `ctypes` fallback checks active PIDs and PID reuse conservatively; legacy two-line lock files remain supported conservatively.
- **Matched benchmark records:** `tools/ocria_matched.py` writes `result.json` with exclusive creation, `"schema_version": 1`, `raw_sha256`, and `rows_sha256` (canonical derived-row SHA-256). Replay validation rejects torn metadata, unrecorded artifacts, and digest/row disagreements while keeping older valid v1 records readable.

Illustrative synthetic page metadata (not measured accuracy output):

~~~json
{
  "page": 1,
  "raw_provenance": "unavailable",
  "rows_provenance": "migrated_legacy",
  "previous_rows": [{"kind": "text", "value": "..."}],
  "warnings": ["Page 1: legacy derived rows regenerated from verified raw Markdown (previous_rows retained)."]
}
~~~

If an export stops with unreadable or mismatched metadata:

1. Leave the original PDF and existing bundle untouched.
2. Inspect the exact file path reported in the error (or `corrupt-*/reason.txt` in the checkpoint cache).
3. For missing dependencies or an unconfigured interpreter in `Create LaTeX Notebook.cmd`, run `Setup Dependencies.cmd` and install `requirements-notebook.txt` into `.venv` (or set `PDF_PYTHON`).
4. Rerun into a fresh `--output` directory; valid completed page checkpoints are reused without repeating finished OCR work.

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

In `review.json`, `review_flags_by_source_page` groups deterministic checks by original PDF position. Look for incomplete or empty pages, repeated lines or pages, unmatched math delimiters, equations split into headings, equation or script count differences between Markdown and stored rows, uncertain crops, figure count differences and literal fallback. A discrepancy can be intentional. Both representations can also omit the same material. These checks do not compare handwriting to a reference transcription. `ocr_accuracy` stays `not measured`. Compiler warnings and page flags are counted separately. Raw text and existing crop decisions are unchanged.

Compare signs, subscripts, exponents, units, tables, reading order, captions, diagrams, missing/duplicated content and source labels against the original. Blank or unusable material can fall back to a source snapshot. No compile warnings does not mean no OCR errors.

## Customizing the output

See the [styled theme examples](../examples/notebook-themes/comparison.png). textbook is default; compact is condensed; modern-engineering uses STIX; compact-reference uses Times-like Termes; classic-monograph uses New Computer Modern; latex-default resembles standard LaTeX; times-academic is full-size Times-like typography. **none** uses the native LaTeX report class (10pt defaults, default paper and margins, standard headings, captions, lists, page numbering and fonts). It preserves source links, bounded figures and transcription warnings without decorative styling. Select none in the GUI or use --theme none; explicit CLI font, paper, margin, column, heading and figure-sizing overrides still apply. For a custom native theme, start YAML with base: none and list only the desired overrides; unsupported style-preset settings are rejected rather than silently applied. A title page and contents are standard report class output.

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

Default sizing is bounded by global width/height. Opt-in proportional sizing for OCRia/digital uses source figure width relative to estimated usable source width and applies minimum/global constraints; aspect ratio is preserved. Compatible adjacent crops can be paired with matching short display labels, but intervening prose or uncertainty prevents pairing. Legacy structured figure rows do not yet use the same proportional pairing path. The result is reflow, not exact source layout.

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


## Offline matched OCRia benchmark

Use `tools/ocria_matched.py` for a private comparison separate from notebook production. This is a protocol for six frozen two-page batches and three arms. It requires the existing local OCRia runtime and original inputs. No corpus ships in the package.

~~~powershell
& ".\.venv\Scripts\python.exe" tools/ocria_matched.py --manifest manifest.json --sources sources.json --output new-plan
~~~

The default command runs offline. It checks model and prompt files, server identity, source and reference hashes, full and crop PNGs, and all six permutations of the arm order. It reproduces the archived full and regional pixels from the PDFs. It prepares one larger input per source page and prints the SHA-256 of the resulting plan. A plan is neither a prediction nor an accuracy measurement.

- `sources.json` maps each ID in the manifest's `sources` and `controls` objects to an original PDF path. Those manifest objects map IDs to SHA-256 digests.
- `input_folder` identifies the archived run. Its parent contains `reference-frozen.json` with a `references` list of document ID `doc`, one-based page `p`, displayed 0–1000 region `box` and source grading items. The manifest pins `reference_sha`. Archive images are stored under `ID-pN/full/input.png` and `ID-pN/crop/input.png`.
- `batches` contains six objects with an `order` array and two `items`, each with `page` (ID-pN), `full_sha256` and `crop_sha256`. `spec` must match the notebook's two-slot MTP4 profile. A uses the original prompt and full PNG. B substitutes `replacement` for the chart section up to the Images heading and checks `variant_B_sha256`. C changes only the pixel budget from 4.1 to 5.12 million. No extra controls run without separate frozen grading targets.

Only an explicitly authorized live comparison should use the same command with `--live PLAN_SHA256` and the original plan folder. This starts local inference. Repeating that command resumes unreserved work. Each page and arm gets one exclusive reservation. Errors and interrupted reservations count as losses, even if no answer arrived. Do not delete reservations to retry. Preserve the manifest, original plan, inputs, server logs, session boundaries and all predictions. Sessions without a final identity check need investigation. Partial batches are unsuitable for throughput comparisons.

HTTP and full request times use a monotonic nanosecond clock. Batch time includes both workers and result writes. GPU samples are live-only and report device-wide memory and temperature when available. Missing telemetry means unknown usage. Grade the saved raw answers against the frozen key, blind to the arm, recording math, prose, descriptions, omissions and invented content separately. A successful stop is not a passing grade.

## Public theme samples

- [classic-monograph](../examples/notebook-themes/classic-monograph.pdf)
- [compact](../examples/notebook-themes/compact.pdf)
- [compact-reference](../examples/notebook-themes/compact-reference.pdf)
- [latex-default](../examples/notebook-themes/latex-default.pdf)
- [none (native LaTeX)](../examples/notebook-themes/none.pdf)
- [modern-engineering](../examples/notebook-themes/modern-engineering.pdf)
- [textbook](../examples/notebook-themes/textbook.pdf)
- [times-academic](../examples/notebook-themes/times-academic.pdf)
