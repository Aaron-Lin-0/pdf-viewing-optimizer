"""Remove duplicate PDF objects and verify every page before saving a new copy.

Usage: python optimize_pdf.py INPUT.pdf [OUTPUT.pdf]
Requires: pypdf >= 6.10, pypdfium2 >= 5.14, Pillow
"""

import argparse
import hashlib
import math
from pathlib import Path
import shutil
import sys
import tempfile
try:
    from navigation import navigation_fingerprint, reader_for, validate_input
    from pypdf import PdfWriter
except ImportError as exc:
    raise SystemExit(
        "Missing PDF tools. Install them with:\n"
        'python -m pip install "pypdf>=6.10" "pypdfium2>=5.14" Pillow'
    ) from exc


def page_fingerprint(document, index, scale=2, strip_pixels=1 << 23):
    # Huge pages use one shared strip layout so verification cannot exhaust memory.
    page = document[index]
    try:
        width = math.ceil(page.get_width() * scale)
        height = math.ceil(page.get_height() * scale)
        rows = max(1, strip_pixels // width)
        digest = hashlib.sha256()
        for top in range(0, height, rows):
            bottom = min(height, top + rows)
            bitmap = page.render(scale=scale, draw_annots=True,
                                 crop=(0, (height - bottom) / scale, 0, top / scale))
            try:
                with bitmap.to_pil().convert("RGB") as image:
                    if image.size != (width, bottom - top):
                        raise ValueError(f"Page {index + 1} strip rendered at an unexpected size.")
                    digest.update(image.tobytes())
            finally:
                bitmap.close()
        return (width, height), digest.digest()
    finally:
        page.close()


def verify_pages(original, candidate):
    import pypdfium2 as pdfium
    # shortcut: compares pixels at 144 DPI, use more renderers/resolutions for prepress work.
    with pdfium.PdfDocument(original) as before, pdfium.PdfDocument(candidate) as after:
        if len(before) != len(after):
            raise ValueError("Page count changed; optimized copy rejected.")
        count = len(before)
    for index in range(count):
        # Reopening releases PDFium's accumulated resource caches on large BOOX exports.
        with pdfium.PdfDocument(original) as before, pdfium.PdfDocument(candidate) as after:
            before.init_forms()
            after.init_forms()
            if page_fingerprint(before, index) != page_fingerprint(after, index):
                raise ValueError(f"Page {index + 1} changed visually; optimized copy rejected.")
        print(f"Verified page {index + 1}/{count}: identical", flush=True)
    return count


def optimize(source, destination, compact_structure=False, fast_handwriting=False, remove_invisible_text=False,
             inline_handwriting=False, viewing_copy=False, expected_source_sha256=None,
             checkpoint=None,time_budget_seconds=None,disk_budget_bytes=None,verification_workers=None,
             parallel_candidates=False,viewing_optimizer='adaptive',viewing_profile='thorough', study_paper='letter', study_dpi=300,
             study_flatten_text=False, *, skip_verification=None):
    if skip_verification is None:
        skip_verification = viewing_copy
    if viewing_profile not in {'quick','thorough','bitmap'}:raise ValueError('Unknown viewing profile.')
    if (not viewing_copy or viewing_profile != 'bitmap') and (study_paper != 'letter' or study_dpi != 300 or study_flatten_text):
        raise ValueError('Study settings require the bitmap profile.')
    if viewing_copy:
        if any((compact_structure, fast_handwriting, remove_invisible_text, inline_handwriting)):
            raise ValueError('Viewing-copy mode selects its own passes; run other modes separately.')
        if viewing_profile=='bitmap':
            if viewing_optimizer != 'adaptive' or parallel_candidates or verification_workers is not None:
                raise ValueError('Bitmap study mode uses a single raster pass without optimizer or worker selection.')
            from bitmap_study import optimize_bitmap
            return optimize_bitmap(source,destination,expected_source_sha256,checkpoint,time_budget_seconds,disk_budget_bytes,
                                   paper=study_paper,dpi=study_dpi,flatten_text=study_flatten_text,
                                   skip_verification=skip_verification)
        if viewing_profile=='quick':
            if viewing_optimizer not in {'adaptive','qpdf'} or parallel_candidates or verification_workers is not None:
                raise ValueError('Quick mode uses one adaptive transformation chain or qpdf only, without verification workers or parallel candidates.')
            from quick_lossless import optimize_quick
            return optimize_quick(source,destination,expected_source_sha256,checkpoint,time_budget_seconds,disk_budget_bytes,
                                  optimizer=viewing_optimizer,skip_verification=skip_verification)
        if skip_verification:
            from quick_lossless import optimize_quick
            return optimize_quick(source,destination,expected_source_sha256,checkpoint,time_budget_seconds,disk_budget_bytes,
                                  optimizer=viewing_optimizer,skip_verification=True,_profile='thorough')
        from viewing_copy import optimize_viewing
        return optimize_viewing(source, destination, expected_source_sha256,checkpoint,
                                time_budget_seconds,disk_budget_bytes,verification_workers,parallel_candidates,
                                viewing_optimizer)
    if skip_verification:raise ValueError('Skipping verification requires --viewing-copy.')
    if any(value is not None for value in (expected_source_sha256,checkpoint,time_budget_seconds,
                                            disk_budget_bytes,verification_workers)) or parallel_candidates:
        raise ValueError('Expected-source checking, checkpoints, budgets, verification workers and parallel candidates are available only in viewing-copy mode.')
    if viewing_optimizer!='adaptive':raise ValueError('Viewing optimizer selection is available only in viewing-copy mode.')
    if viewing_profile!='thorough':raise ValueError('Viewing profiles require --viewing-copy.')
    if sum((fast_handwriting, remove_invisible_text, inline_handwriting)) > 1:
        raise ValueError('Run handwriting, OCR removal and inlining modes as separate passes.')
    if compact_structure:
        try:
            import pymupdf
        except ImportError as exc:
            raise ValueError('Structure compression requires: python -m pip install pymupdf') from exc
    source = Path(source).expanduser().absolute()
    destination = Path(destination).expanduser().absolute()
    if not source.is_file():
        raise ValueError("Input must be a PDF file.")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Output already exists or is the original. Choose a new filename.")
    if not destination.parent.is_dir():
        raise ValueError("The output folder does not exist.")

    with source.open("rb") as input_file, tempfile.TemporaryDirectory(
        prefix="pdf-dedup-", dir=destination.parent
    ) as temporary:
        reader = reader_for(input_file)
        validate_input(reader)

        original_size = source.stat().st_size
        page_count = len(reader.pages)
        print(f"Reading {page_count} pages ({original_size / 1048576:.1f} MiB)...", flush=True)
        writer = PdfWriter(clone_from=reader)
        if fast_handwriting:
            from handwriting import rewrite_handwriting
            rewrite_handwriting(writer)
        if remove_invisible_text:
            from invisible_text import remove_invisible_text as remove_ocr
            remove_ocr(writer)
        if inline_handwriting:
            from handwriting import inline_handwriting as inline_forms
            inline_forms(writer)
        print("Merging identical objects and removing unreferenced objects...", flush=True)
        writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
        candidate = Path(temporary) / "candidate.pdf"
        writer.write(candidate)
        writer.close()

        if remove_invisible_text or inline_handwriting:
            # A fresh root clone drops entire unreachable resource graphs, including descendants.
            rebuilt = Path(temporary) / 'reachable.pdf'
            with candidate.open('rb') as intermediate:
                reachable = PdfWriter(clone_from=reader_for(intermediate))
                reachable.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
                reachable.write(rebuilt)
                reachable.close()
            candidate = rebuilt

        if compact_structure:
            compacted = Path(temporary) / "compacted.pdf"
            print("Compressing PDF structure while preserving drawing commands...", flush=True)
            with pymupdf.open(candidate) as document:
                document.save(compacted, garbage=4, deflate=True, use_objstms=1, clean=False)
            candidate = compacted

        with candidate.open('rb') as navigation_file:
            if navigation_fingerprint(reader) != navigation_fingerprint(reader_for(navigation_file)):
                raise ValueError('Table of contents, named destinations or attachments changed; candidate rejected.')
        print('Verified table of contents, named destinations and embedded attachments.', flush=True)

        print("Checking every page at 144 DPI, including annotations...", flush=True)
        checker = verify_pages
        if fast_handwriting:
            from handwriting import verify_handwriting
            checker = verify_handwriting
        if checker(source, candidate) != page_count:
            raise ValueError("Page count changed during processing.")

        # Exclusive creation prevents replacing another file, even if it appeared during verification.
        with destination.open("xb") as output_file:
            try:
                with candidate.open("rb") as verified_file:
                    shutil.copyfileobj(verified_file, output_file)
                output_file.flush()
            except BaseException:
                output_file.close()
                destination.unlink()
                raise

    optimized_size = destination.stat().st_size
    reduction = 100 * (1 - optimized_size / original_size)
    print(f"Saved: {destination}")
    print(f"Size: {original_size / 1048576:.1f} -> {optimized_size / 1048576:.1f} MiB ({reduction:.1f}% smaller)")
    if fast_handwriting:
        print(f"All {page_count} pages passed the shading check. Exact segments preserved; edge shading may differ.")
    else:
        print(f"All {page_count} pages rendered identically. Original preserved.")
    return original_size, optimized_size


def main():
    from pdf_runtime import BITMAP_PAPERS, add_verification_options

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--compact-structure", action="store_true",
                        help="Also compress PDF structure with PyMuPDF; retain vector handwriting.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fast-handwriting", action="store_true",
                        help="Batch BOOX strokes and remove duplicate layer draws; permits minor edge shading changes.")
    modes.add_argument('--remove-invisible-text', action='store_true',
                       help='Remove isolated BOOX OCR blocks and unused fonts; loses their search/copy text.')
    modes.add_argument('--inline-handwriting', action='store_true',
                       help='Consolidate supported BOOX handwriting Forms, preserving drawing bytes and clipping.')
    modes.add_argument('--viewing-copy', action='store_true',
                       help='Create a viewing copy using the selected exact or experimental bitmap profile.')
    parser.add_argument('--expected-source-sha256',
                        help='Fail without publication unless the viewing-copy input matches this SHA256.')
    parser.add_argument('--checkpoint',type=Path,
                        help='Resume exact completed viewing-copy stages from this adjacent directory.')
    parser.add_argument('--time-budget-seconds',type=float,
                        help='Stop this viewing-copy run when its elapsed-time budget is exhausted.')
    parser.add_argument('--disk-budget-bytes',type=int,
                        help='Stop this viewing-copy run when checkpoint and working files exceed this budget.')
    parser.add_argument('--verification-workers',type=int,
                        help='Viewing-copy PDF verification processes (default: 2, limited by logical CPUs).')
    parser.add_argument('--parallel-candidates',action='store_true',
                        help='Generate independent built-in viewing-copy candidates concurrently; uses more RAM and disk bandwidth.')
    parser.add_argument('--viewing-optimizer',choices=('adaptive','qpdf','pymupdf'),default='adaptive',
                        help='Viewing-copy engine (default: repository adaptive optimizer).')
    parser.add_argument('--viewing-profile',choices=('quick','thorough','bitmap'),default='thorough',
                        help='Quick: exact transformations without optimizer comparisons/rendering benchmarks; thorough: measured candidate selection; bitmap: experimental finite-resolution study copy.')
    parser.add_argument('--study-paper', choices=tuple(BITMAP_PAPERS), default='letter',
                        help='Bitmap paper size. Each page fits on the selected paper without stretching.')
    parser.add_argument('--study-dpi', type=int, choices=(300,450,600), default=300, help='Bitmap resolution at the selected paper size.')
    parser.add_argument('--study-flatten-text', action='store_true',
                        help='Bitmap only. Rasterize visible text and discard text search, selection and OCR from the copy.')
    add_verification_options(parser, default=None)
    args = parser.parse_args()
    if args.skip_verification is None:
        args.skip_verification = args.viewing_copy
    elif not args.viewing_copy:
        parser.error('Verification options require --viewing-copy.')
    suffix = '.viewing.pdf' if args.viewing_copy else ('.inlined.pdf' if args.inline_handwriting else ('.no-ocr.pdf' if args.remove_invisible_text else '.optimized.pdf'))
    created_run_folder=None
    try:
        if args.output is None and args.viewing_copy:
            from batch_workflow import adjacent_output
            source_parent = args.input.absolute().parent
            output_naming = {'label':'unverified'} if args.skip_verification else {}
            while True:
                destination = adjacent_output(args.input, profile=args.viewing_profile, **output_naming)
                if destination.parent == source_parent:
                    break
                try:
                    destination.parent.mkdir()
                except FileExistsError:
                    continue
                created_run_folder = destination.parent
                break
        else:
            destination = args.output or args.input.with_name(args.input.stem + suffix)
        optimize(args.input, destination, compact_structure=args.compact_structure,
                 fast_handwriting=args.fast_handwriting,
                 remove_invisible_text=args.remove_invisible_text,
                 inline_handwriting=args.inline_handwriting, viewing_copy=args.viewing_copy,
                 expected_source_sha256=args.expected_source_sha256,checkpoint=args.checkpoint,
                 time_budget_seconds=args.time_budget_seconds,disk_budget_bytes=args.disk_budget_bytes,
                 verification_workers=args.verification_workers,parallel_candidates=args.parallel_candidates,
                 viewing_optimizer=args.viewing_optimizer,viewing_profile=args.viewing_profile,study_paper=args.study_paper,
                 study_dpi=args.study_dpi,study_flatten_text=args.study_flatten_text,
                 skip_verification=args.skip_verification)
    except Exception as exc:
        if created_run_folder is not None:
            try:created_run_folder.rmdir()
            except OSError:pass
        print(f"Error: {exc}", file=sys.stderr)
        from pdf_runtime import TimeBudgetExceeded,DiskBudgetExceeded
        if isinstance(exc,TimeBudgetExceeded):return 2
        if isinstance(exc,DiskBudgetExceeded):return 3
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
