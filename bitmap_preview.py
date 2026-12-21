"""On-demand visual comparison for the Windows Bitmap picker."""

from contextlib import closing
from io import BytesIO
import math
import multiprocessing
from pathlib import Path
import queue
import threading

from pdf_runtime import BITMAP_PAPERS


PREVIEW_PAGE_SIZE = (320, 265)
PREVIEW_DETAIL_SIZE = (320, 170)
PREVIEW_DETAIL_PIXELS_PER_POINT = 12
PREVIEW_REFRESH_DELAY_MS = 180


def bitmap_preview(source, page_number, paper, dpi, flatten_text, point=None):
    """Render one advisory comparison in memory, without building a study PDF."""
    from PIL import Image
    import pypdfium2 as pdfium

    from bitmap_study import _raster_geometry, open_bitmap_input, settings

    def render(page, scale, crop=(0, 0, 0, 0)):
        with closing(page.render(scale=scale, crop=crop, draw_annots=True)) as bitmap:
            return bitmap.to_pil().convert('RGB')

    settings(paper, dpi, flatten_text)
    # Match Bitmap's source reader for reviewed save layouts. The preview draws
    # the source directly, while conversion performs any necessary preparation.
    with open_bitmap_input(source) as (reader, _):
        with pdfium.PdfDocument(source) as document:
            total = len(document)
            if total != len(reader.pages):
                raise ValueError('The PDF readers disagree about the number of pages.')
            if not 1 <= page_number <= total:
                raise ValueError(f'Choose a page from 1 to {total:,}.')
            with closing(document[page_number - 1]) as page, closing(page.get_textpage()) as text:
                if not flatten_text and text.count_chars():
                    raise ValueError('This page has searchable text. Enable Flatten text to preview it.')
                pw, ph, _, _, study_scale, _ = _raster_geometry(
                    reader.pages[page_number - 1], page, paper, dpi)
                # The paper margins and source content use the same screen scale.
                overview_scale = min(PREVIEW_PAGE_SIZE[0] / pw, PREVIEW_PAGE_SIZE[1] / ph)
                units = study_scale * 72 / dpi
                with render(page, units * overview_scale) as original, render(page, study_scale) as study:
                    ow, oh = original.size
                    paper_pixels = (max(ow, round(pw * overview_scale)), max(oh, round(ph * overview_scale)))
                    if point is None:
                        # Start on visible content even when the center of the page is blank.
                        with original.convert('L') as gray:
                            ink = min((i for i, level in enumerate(gray.tobytes()) if level < 245),
                                      key=lambda i: (i % ow - ow / 2)**2 + (i // ow - oh / 2)**2,
                                      default=None)
                        point = (.5, .5) if ink is None else ((ink % ow + .5) / ow, (ink // ow + .5) / oh)
                    detail_scale = units * PREVIEW_DETAIL_PIXELS_PER_POINT
                    full_width, full_height = (math.ceil(size * detail_scale) for size in page.get_size())
                    dw = min(PREVIEW_DETAIL_SIZE[0], full_width)
                    dh = min(PREVIEW_DETAIL_SIZE[1], full_height)
                    left = min(max(0, round(point[0] * full_width - dw / 2)), full_width - dw)
                    top = min(max(0, round(point[1] * full_height - dh / 2)), full_height - dh)
                    # PDFium rounds each crop inset up. Choose a value within its
                    # pixel interval to avoid a floating-point off-by-one.
                    crop = tuple(max(0, inset - .25) / detail_scale for inset in
                                 (left, full_height - top - dh, full_width - left - dw, top))
                    box = (left / full_width, top / full_height,
                           (left + dw) / full_width, (top + dh) / full_height)
                    study_box = tuple(value * size for value, size in zip(box, study.size * 2))
                    with (study.resize(original.size, Image.Resampling.LANCZOS) as study_overview,
                          render(page, detail_scale, crop) as original_detail,
                          study.resize((dw, dh), Image.Resampling.BICUBIC, box=study_box) as study_detail):
                        images = []
                        for image in (original, study_overview, original_detail, study_detail):
                            with BytesIO() as buffer:
                                image.save(buffer, format='PNG')
                                images.append(buffer.getvalue())
    return total, paper_pixels, box, images


def bitmap_preview_worker(request, send):
    with send:
        try:
            result = bitmap_preview(*request)
        except Exception as exc:
            send.send((False, str(exc)))
        else:
            send.send((True, result))


def start_bitmap_preview(request):
    context = multiprocessing.get_context('spawn')
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=bitmap_preview_worker, args=(request, send), daemon=True)
    try:
        process.start()
    except BaseException:
        receive.close()
        raise
    finally:
        send.close()

    results = queue.Queue()

    def collect():
        # Reading a whole image message can block even after the pipe is ready.
        with receive:
            try:
                result = receive.recv()
            except (EOFError, OSError):
                result = False, 'The preview stopped before rendering the page.'
        process.join()
        results.put(result)

    threading.Thread(target=collect, daemon=True).start()
    return process, results


def bitmap_preview_dialog(parent, sources, get_settings):
    import tkinter as tk
    from tkinter import ttk

    dialog = tk.Toplevel(parent)
    dialog.title('Bitmap quality preview')
    dialog.resizable(False, False)
    panel = ttk.Frame(dialog, padding=12)
    panel.pack(fill='both', expand=True)
    file_controls = ttk.Frame(panel)
    file_controls.grid(row=0, column=0, sticky='ew', padx=(0, 8))
    ttk.Label(file_controls, text='File').pack(side='left', padx=(0, 6))
    labels = tuple(f'{index}. {Path(path).name} ({Path(path).parent})' for index, path in enumerate(sources, 1))
    source = ttk.Combobox(file_controls, state='readonly', width=42, values=labels)
    source.current(0)
    source.pack(side='left', fill='x', expand=True)
    controls = ttk.Frame(panel)
    controls.grid(row=0, column=1, sticky='e')
    ttk.Label(controls, text='Page').pack(side='left')
    number = tk.StringVar(value='1')
    page = ttk.Spinbox(controls, from_=1, to=1, width=5, textvariable=number)
    page.pack(side='left', padx=6)
    render_button = ttk.Button(controls, text='Show page')
    render_button.pack(side='left')
    settings_text = ttk.Label(panel)
    settings_text.grid(row=1, columnspan=2, sticky='w', pady=(8, 0))
    ttk.Label(panel, text='Select a spot on either page to move the close-up. The arrow keys also move it.').grid(
        row=2, columnspan=2, sticky='w', pady=(4, 8))

    overviews, details = [], []
    for column, title in enumerate(('Original', 'Bitmap study rendering')):
        ttk.Label(panel, text=title).grid(row=3, column=column, pady=(0, 4))
        for row, size, canvases in ((4, PREVIEW_PAGE_SIZE, overviews), (6, PREVIEW_DETAIL_SIZE, details)):
            canvas = tk.Canvas(panel, width=size[0], height=size[1], background='#dddddd',
                               highlightthickness=1, takefocus=(row == 4), cursor='crosshair' if row == 4 else '')
            canvas.grid(row=row, column=column, padx=4)
            canvases.append(canvas)
        ttk.Label(panel, text=f'{title} close-up').grid(row=5, column=column, pady=(8, 4))
    status = ttk.Label(panel, wraplength=510)
    status.grid(row=7, column=0, sticky='w', columnspan=2, pady=(8, 0))
    ttk.Label(panel, text='One-page visual preview. Review and run checks file eligibility.').grid(
        row=8, column=0, sticky='w', pady=(4, 0))
    ttk.Button(panel, text='Close', command=dialog.destroy).grid(row=8, column=1, sticky='e', pady=(4, 0))

    process = after = None
    photo_images, content_bounds = [], []
    detail_box = selected_point = None

    def cancel():
        nonlocal process, after
        if after is not None:
            dialog.after_cancel(after)
            after = None
        if process is not None:
            if process.is_alive():
                process.terminate()
            process = None

    def clear():
        nonlocal detail_box
        for canvas in (*overviews, *details):
            canvas.delete('all')
        photo_images.clear()
        content_bounds.clear()
        detail_box = None

    def show(point=None):
        nonlocal process, after, selected_point
        cancel()
        clear()
        selected_point = point
        try:
            current_page = int(number.get())
            if current_page < 1:
                raise ValueError
        except ValueError:
            status.configure(text='Enter a positive page number.')
            return
        paper, dpi, flatten_text = get_settings()
        settings_text.configure(text=f'{BITMAP_PAPERS[paper][0]} · {dpi} DPI · Same content size in both views')
        status.configure(text=f'Rendering page {current_page:,}…')
        try:
            process, results = start_bitmap_preview((sources[source.current()], current_page, paper, dpi, flatten_text, point))
        except OSError as exc:
            status.configure(text=f'Preview unavailable. {exc}')
            return

        def poll():
            nonlocal after, process, detail_box, selected_point
            try:
                success, result = results.get_nowait()
            except queue.Empty:
                after = dialog.after(60, poll)
                return
            process = after = None
            if not success:
                status.configure(text=f'Preview unavailable. {result}')
                return
            total, paper_size, detail_box, images = result
            if selected_point is None:
                l, t, r, b = detail_box
                selected_point = ((l + r) / 2, (t + b) / 2)
            page.configure(to=total)
            status.configure(text=f'Page {current_page:,} of {total:,}')
            for canvas, data in zip((*overviews, *details), images):
                image = tk.PhotoImage(master=dialog, data=data, format='png')
                photo_images.append(image)
                cx = (int(canvas['width']) + 2) / 2
                cy = (int(canvas['height']) + 2) / 2
                if canvas is overviews[1]:
                    pw, ph = paper_size
                    canvas.create_rectangle(cx-pw/2, cy-ph/2, cx+pw/2, cy+ph/2, fill='white', outline='')
                canvas.create_image(cx, cy, image=image)
                if canvas in overviews:
                    x, y = cx - image.width()/2, cy - image.height()/2
                    content_bounds.append((x, y, image.width(), image.height()))
                    l, t, r, b = detail_box
                    canvas.create_rectangle(x+l*image.width(), y+t*image.height(),
                                            x+r*image.width(), y+b*image.height(), outline='#174d94', width=2)

        after = dialog.after(60, poll)

    def move_detail(event, index):
        if not content_bounds:
            return
        x, y, w, h = content_bounds[index]
        if x <= event.x < x + w and y <= event.y < y + h:
            event.widget.focus_set()
            show(((event.x-x)/w, (event.y-y)/h))

    def step_detail(dx, dy):
        if detail_box:
            l, t, r, b = detail_box
            show((min(1, max(0, (l+r)/2 + dx*(r-l)/2)),
                  min(1, max(0, (t+b)/2 + dy*(b-t)/2))))

    def page_changed(*_args):
        nonlocal selected_point
        cancel()
        clear()
        selected_point = None
        status.configure(text='Select Show page to render this page.')

    def source_changed(_event):
        number.set('1')
        page.configure(to=1)
        show()

    def refresh():
        nonlocal after
        cancel()
        clear()
        status.configure(text='Updating the preview…')
        after = dialog.after(PREVIEW_REFRESH_DELAY_MS, lambda: show(selected_point))

    def destroy(event):
        if event.widget is dialog:
            cancel()
            photo_images.clear()
            number.trace_remove('write', trace)

    trace = number.trace_add('write', page_changed)
    page.bind('<Return>', lambda _event: show())
    source.bind('<<ComboboxSelected>>', source_changed)
    render_button.configure(command=show)
    for index, canvas in enumerate(overviews):
        canvas.bind('<Button-1>', lambda event, i=index: move_detail(event, i))
        for key, dx, dy in (('Left', -1, 0), ('Right', 1, 0), ('Up', 0, -1), ('Down', 0, 1)):
            canvas.bind(f'<{key}>', lambda _event, x=dx, y=dy: step_detail(x, y))
    dialog.bind('<Escape>', lambda _event: dialog.destroy())
    dialog.bind('<Destroy>', destroy)
    show()
    return dialog, refresh
