"""Bounded PDFium page rendering. Only encoded pixels leave a worker."""
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from contextlib import closing
from dataclasses import dataclass
import hashlib
import math
import multiprocessing
import sys
from time import monotonic
import zlib

from pdf_runtime import BITMAP_PAPERS, TimeBudgetExceeded
from rust_optimizer import RustBitmapDeflater


def raster_geometry(unit, page, paper, dpi):
    return raster_geometry_for_size(unit, page.get_size(), paper, dpi)


def raster_geometry_for_size(unit, size, paper, dpi):
    # PDFium reports canvas units before the PDF page's physical unit is applied.
    canvas_width, canvas_height = size
    sw, sh = canvas_width * unit, canvas_height * unit
    pw, ph = BITMAP_PAPERS[paper][1] or (sw, sh)
    if not all(math.isfinite(v) and v > 0 for v in (unit, sw, sh, pw, ph)):
        raise ValueError('This PDF has an invalid page size.')
    scale = min(pw / sw, ph / sh)
    render_scale = scale * unit * dpi / 72
    pixels = math.ceil(canvas_width * render_scale) * math.ceil(canvas_height * render_scale)
    if pixels > 40_000_000:
        raise ValueError('This page is too large at the selected paper size and resolution. Choose a smaller paper size or a lower DPI.')
    return pw, ph, sw * scale, sh * scale, render_scale, pixels


def render_workers(pages, *, small_canvas=False):
    """Allow for PDFium caches, pixel buffers and pending encoded images."""
    if (pages < 8 or multiprocessing.current_process().daemon
            or str(getattr(sys.modules['__main__'], '__file__', '')).startswith('<')):
        return 1
    from batch_workflow import system_resources
    resources = system_resources()
    available = resources['available_ram_bytes'] or 0
    # Leave 2 GiB free. A bounded small canvas needs substantially less
    # scratch space for the renderer, channel conversion and queued results.
    per_worker = (1024 if small_canvas else 1536) * 1024**2
    by_ram = (available - 2 * 1024**3) // per_worker
    return max(1, min(6, pages // 4, resources['logical_cpu_count'] // 2, by_ram))


@dataclass
class RenderedPage:
    index: int
    placement: tuple
    size: tuple
    mode: str
    digest: str
    encoded: bytes
    had_text: bool
    native_pixels: bool
    native_compression: bool
    render_seconds: float
    encode_seconds: float


def _encode(bitmap, backend):
    if backend is not None:
        result = backend.encode_pixels(bitmap)
        if result is not None:
            return (*result, True, True)
    from PIL import ImageChops
    with bitmap.to_pil() as original, original.convert('RGB') as image:
        channels = image.split()
        try:
            gray = all(ImageChops.difference(channels[0], c).getbbox() is None for c in channels[1:])
        finally:
            for channel in channels:
                channel.close()
        if gray:
            with image.convert('L') as mono:
                raw = mono.tobytes()
        else:
            raw = image.tobytes()
    encoded = backend.compress(raw) if backend is not None else None
    return (zlib.compress(raw, 6) if encoded is None else encoded, hashlib.sha256(raw).hexdigest(),
            'L' if gray else 'RGB', False, encoded is not None)


def _render_group(path, page_count, options, specs, backend):
    import pypdfium2 as pdfium
    paper, dpi, flatten = options
    results = []
    with pdfium.PdfDocument(path) as document:
        if len(document) != page_count:
            raise ValueError('Renderer page count disagrees with parser.')
        for index, unit, ink_count in specs:
            with closing(document[index]) as page:
                if ink_count and pdfium.raw.FPDFPage_GetAnnotCount(page.raw) != ink_count:
                    raise ValueError(f'The PDF readers disagree about the handwriting on page {index+1}.')
                with closing(page.get_textpage()) as text:
                    had_text = bool(text.count_chars())
                    if had_text and not flatten:
                        raise ValueError('Searchable text requires Flatten text for a bitmap copy. Use Direct to keep it searchable.')
                pw, ph, width, height, scale, pixels = raster_geometry(unit, page, paper, dpi)
                started = monotonic()
                with closing(page.render(scale=scale, draw_annots=True)) as bitmap:
                    rendered = monotonic()
                    if bitmap.width * bitmap.height != pixels:
                        raise ValueError('Renderer dimensions disagree with the planned pixel count.')
                    encoded, digest, mode, native, compressed = _encode(bitmap, backend)
                    results.append(RenderedPage(index, (pw, ph, width, height), (bitmap.width, bitmap.height),
                                                mode, digest, encoded, had_text, native, compressed,
                                                rendered - started, monotonic() - rendered))
    return results


_worker_backend = None


def _init_worker(library, identity):
    global _worker_backend
    if library is not None:
        _worker_backend = RustBitmapDeflater(library)
        if _worker_backend.identity != identity:
            raise ValueError('Bitmap worker loaded a different Rust library.')


def _worker_group(*args):
    return _render_group(*args, _worker_backend)


REORDER_BYTES = 128 * 1024**2


def _schedule(pool, groups, workers, budget, stats):
    """Refill on completion. Bound speculative work behind a slow earlier group."""
    pending, ready = {}, {}
    issued = next_page = buffered = 0
    exhausted = False
    stats.update(out_of_order_groups=0, peak_waiting_bytes=0, peak_waiting_groups=0)
    while True:
        # At most one in-flight group per process plus one window of results.
        # Already running tasks can finish after the byte threshold is reached.
        while (not exhausted and len(pending) < workers and len(ready) < workers
               and buffered < REORDER_BYTES):
            group = next(groups, None)
            if group is None:
                exhausted = True
                break
            specs = group[3]
            if not specs or any(spec[0] != issued+i for i, spec in enumerate(specs)):
                raise ValueError('Invalid Bitmap render group order.')
            pending[pool.submit(_worker_group, *group)] = issued, len(specs)
            issued += len(specs)
        if next_page in ready:
            batch, size = ready.pop(next_page)
            buffered -= size
            next_page += len(batch)
            yield from batch
            del batch
            continue
        if not pending:
            if ready or next_page != issued:
                raise ValueError('Missing rendered Bitmap group.')
            return
        timeout = budget.timeout(budget.seconds) if budget.seconds else None
        done, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
        if not done:
            raise TimeBudgetExceeded('Time budget exhausted during page rendering.')
        for future in done:
            start, count = pending.pop(future)
            results = future.result()
            if len(results) != count or any(p.index != start+i for i,p in enumerate(results)):
                raise ValueError('Missing or out-of-order rendered page.')
            size = sum(len(page.encoded) for page in results)
            ready[start] = results, size
            buffered += size
            if start != next_page:
                stats['out_of_order_groups'] += 1
        stats['peak_waiting_bytes'] = max(stats['peak_waiting_bytes'], buffered)
        stats['peak_waiting_groups'] = max(stats['peak_waiting_groups'], len(ready))
        del done, future, results


def _parallel(groups, workers, backend, budget, stats):
    """Keep PDFium isolated and return only ordered, validated page groups."""
    initargs = (backend.path, backend.identity) if backend is not None else (None, None)
    pool = ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context('spawn'),
                               initializer=_init_worker, initargs=initargs)
    try:
        yield from _schedule(pool, groups, workers, budget, stats)
    except BaseException:
        # A failed page or a closed consumer must release all outstanding readers.
        for process in tuple((getattr(pool, '_processes', None) or {}).values()):
            if process.is_alive():
                process.terminate()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def rasterize_pages(path, page_units, ink_counts, options, backend, budget, check, stats):
    count = len(page_units)
    # Reopen regularly to release PDFium caches. Unknown canvas sizes and
    # large print pages retain the one-page limit on in-flight image data.
    paper, dpi = options['paper'], options['dpi']
    size = BITMAP_PAPERS[paper][1]
    small = size and math.ceil(size[0] * dpi / 72) * math.ceil(size[1] * dpi / 72) <= 10_000_000
    workers = render_workers(count, small_canvas=bool(small))
    batch = 3 if workers > 1 and small else 1
    stats.update(workers=workers, pages_per_open=batch, scheduling='completion' if workers > 1 else 'serial',
                 rust_pixels_pages=0, pillow_pages=0,
                 render_worker_seconds=0.0, encode_worker_seconds=0.0)

    def groups():
        for start in range(0, count, batch):
            check('page rasterization')
            specs = []
            for i in range(start, min(start + batch, count)):
                specs.append((i, page_units[i], ink_counts[i]))
            yield path, count, (paper, dpi, options['flatten_text']), specs

    if workers == 1:
        stream = (page for args in groups() for page in _render_group(*args, backend))
    else:
        stream = _parallel(groups(), workers, backend, budget, stats)
    with closing(stream):
        for index in range(count):
            page = next(stream, None)
            if page is None or page.index != index:
                raise ValueError('Missing or out-of-order rendered page.')
            check('page rasterization')
            stats['rust_pixels_pages' if page.native_pixels else 'pillow_pages'] += 1
            stats['render_worker_seconds'] += page.render_seconds
            stats['encode_worker_seconds'] += page.encode_seconds
            yield page
        if next(stream, None) is not None:
            raise ValueError('Unexpected extra rendered page.')
