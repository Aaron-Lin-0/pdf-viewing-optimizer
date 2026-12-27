"""Local notebook review. Saved decisions belong to exactly one source and draft."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


def decision(raw, action, text):
    if action == "edit" and not text.strip():
        raise ValueError("Enter corrected Markdown or choose Keep original.")
    if action == "accept" and text != raw:
        raise ValueError("Choose Use correction to include your edits.")
    return {"action": action, "raw_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            **({"markdown": text} if action == "edit" else {})}


def save_decisions(path, digest, records):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump({"schema": 1, "source_sha256": digest, "pages": records}, stream,
                  ensure_ascii=False, indent=2)


def show_review(parent, folder, on_save, on_retry=None):
    from .review_tools import EquationPanel, read_photo
    from PIL import ImageTk
    from pypdf import PdfReader
    import pypdfium2 as pdfium
    from .localvault_utils import compute_content_hash

    report = json.loads((folder / "review.json").read_text(encoding="utf-8"))
    source = Path(report["source"])
    digest = report.get("source_sha256")
    if not digest or not source.is_file() or compute_content_hash(source) != digest:
        raise ValueError("Cannot match the original PDF. Restore it before reviewing.")
    pages = report["pages"]
    if not pages or any("raw_markdown" not in entry for entry in pages.values()):
        raise ValueError("Select a Markdown notebook bundle.")
    numbers = sorted(pages, key=int)
    with (folder / "notebook.pdf").open("rb") as stream:
        pdf = PdfReader(stream)
        destinations = {key: pdf.get_destination_page_number(value)+1
                        for key, value in pdf.named_destinations.items() if key.startswith("source-")}
        output_count = len(pdf.pages)
    records = {k: p["inspection"]["decision"] for k, p in pages.items()
               if p.get("inspection", {}).get("decision")}
    window = tk.Toplevel(parent)
    window.title("Review notebook")
    window.geometry("1100x750")
    window.minsize(790, 510)
    window.columnconfigure((0, 1), weight=1, uniform="panes")
    window.rowconfigure(2, weight=1)
    top = ttk.Frame(window)
    top.grid(row=0, columnspan=2, sticky="ew", padx=8, pady=6)
    current = tk.StringVar(window, numbers[0])
    selected = ttk.Combobox(top, values=numbers, textvariable=current, state="readonly", width=6)
    ttk.Label(top, text="Source page").pack(side="left", padx=4)
    selected.pack(side="left")
    flags = tk.StringVar(window)
    ttk.Label(window, textvariable=flags, wraplength=750).grid(row=1, columnspan=2, sticky="w", padx=10)
    left = ttk.Frame(window)
    left.grid(row=2, column=0, sticky="nsew", padx=6, pady=5)
    left.rowconfigure(0, weight=1)
    left.columnconfigure(0, weight=1)
    canvas = tk.Canvas(left, background="white", width=300, height=300)
    canvas.grid(sticky="nsew")
    sy = ttk.Scrollbar(left, command=canvas.yview)
    sx = ttk.Scrollbar(left, orient="horizontal", command=canvas.xview)
    canvas.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    sy.grid(row=0, column=1, sticky="ns")
    sx.grid(row=1, column=0, sticky="ew")
    tabs = ttk.Notebook(window)
    tabs.grid(row=2, column=1, sticky="nsew", padx=6, pady=5)

    def text_tab(label):
        frame = ttk.Frame(tabs)
        tabs.add(frame, text=label)
        box = tk.Text(frame, wrap="word", width=35, height=12, undo=True, padx=6, pady=6)
        scroll = ttk.Scrollbar(frame, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)
        return box

    editor = text_tab("Markdown")
    evidence = text_tab("Checks and readings")
    preview = ttk.Frame(tabs)
    tabs.add(preview, text="Typeset PDF")
    output_bar = ttk.Frame(preview)
    output_bar.pack(fill="x")
    ttk.Label(output_bar, text="Output page").pack(side="left")
    output_number = ttk.Combobox(output_bar, values=list(range(1, output_count+1)),
                                 width=6, state="readonly")
    output_number.pack(side="left", padx=5)
    output_number.current(0)
    output = ttk.Label(preview, anchor="center")
    output.pack(fill="both", expand=True)

    def render(path, number, width, height):
        with pdfium.PdfDocument(path) as doc, closing(doc[number-1]) as page:
            w, h = page.get_size()
            with closing(page.render(scale=min(width/w, height/h), draw_annots=True)) as bm:
                return ImageTk.PhotoImage(bm.to_pil().convert("RGB"), master=window)

    def show_output(_event=None):
        if tabs.index("current") == 2:
            output.photo = render(folder / "notebook.pdf", int(output_number.get()),
                                  max(300, preview.winfo_width()-8), max(350, preview.winfo_height()-40))
            output.configure(image=output.photo)

    output_number.bind("<<ComboboxSelected>>", show_output)
    tabs.bind("<<NotebookTabChanged>>", show_output)
    zoom = tk.StringVar(window, "Fit")
    overlay = tk.BooleanVar(window, True)
    active = numbers[0]
    drafts = {}
    dirty = False

    def prepare_retry(path, n, box):
        if dirty or editor.edit_modified():
            messagebox.showinfo("Review", "Save your decisions before starting another job.", parent=window)
            return
        if on_retry and messagebox.askyesno("Prepare OCR retry",
                "Prepare a live one-page OCRia run with this extra crop? Export starts inference. "
                "The previous bundle will remain unchanged.", parent=window):
            window.destroy()
            on_retry(path, n, box)

    math_panel = EquationPanel(window, tabs, canvas, folder, source, prepare_retry)
    layer = ttk.Combobox(top, width=11, state="readonly")
    layer.pack(side="left", padx=6)
    layer.bind("<<ComboboxSelected>>", lambda e: draw())

    def draw(_event=None):
        if canvas.winfo_width() < 10:
            return
        factor = {"Fit": 1, "2x": 2, "3x": 3}[zoom.get()]
        audit = pages[active].get("inspection", {})
        views = audit.get("layers", {}).get("views", {})
        width = max(300, canvas.winfo_width()-4)*factor
        height = max(350, canvas.winfo_height()-4)*factor
        if layer.get() in views:
            canvas.photo = read_photo(window, folder, views[layer.get()], width, height)
        else:
            canvas.photo = render(source, int(active), width, height)
        w, h = canvas.photo.width(), canvas.photo.height()
        canvas.delete("all")
        canvas.create_image(0, 0, anchor="nw", image=canvas.photo)
        canvas.configure(scrollregion=(0, 0, w, h))
        if math_panel.box:
            l,t,r,b = math_panel.box
            canvas.create_rectangle(l*w/1000,t*h/1000,r*w/1000,b*h/1000,
                                    tags="selection", outline="#8623aa", width=2)
        if layer.get() == "Coverage":
            colors = {"associated":"#008447", "figure":"#0755aa", "uncertain":"#c68700","unmapped":"#bd1717"}
            canvas.create_rectangle(0,0,w,h,fill="#aaaaaa",stipple="gray25",outline="")
            for area in audit.get("coverage", {}).get("regions", []):
                x,y,r,b = area["bbox"]
                canvas.create_rectangle(x*w/1000,y*h/1000,r*w/1000,b*h/1000,
                                        outline=colors[area["state"]],width=2)
        elif overlay.get():
            regions = pages[active].get("inspection", {}).get("graphic_regions", [])
            for item in report.get("figures", {}).get(active, []) + regions:
                if not item.get("bbox") or item.get("covered_by_crop"):
                    continue
                x, y, r, b = item["bbox"]
                crop = "asset_type" in item and not item.get("link_only") and not item.get("uncertain")
                canvas.create_rectangle(x*w/1000, y*h/1000, r*w/1000, b*h/1000,
                                        outline="#115cbd" if crop else "#b23215",
                                        dash=() if crop else (5, 3), width=2)

    def load(_event=None):
        nonlocal active, dirty
        if editor.edit_modified():
            dirty = True
            drafts[active] = editor.get("1.0", "end-1c")
        active = current.get()
        page = pages[active]
        audit = page.get("inspection", {})
        mode = layer.get()
        choices = ["Original", *(["Coverage"] if audit.get("coverage") else []),
                   *audit.get("layers", {}).get("views", {})]
        layer.configure(values=choices)
        layer.set(mode if mode in choices else "Original")
        math_panel.reset(active, page)
        record = records.get(active, {})
        editor.delete("1.0", "end")
        editor.insert("1.0", drafts.get(active, record.get("markdown", page["raw_markdown"])))
        editor.edit_reset()
        editor.edit_modified(False)
        items = report.get("review_flags_by_source_page", {}).get(active, [])
        flags.set(f"Page {active}   •   {record.get('action', 'Undecided')}   •   "
                  + (items[0] if items else "Check the source even when no issue was detected."))
        checks = [*items, *page.get("warnings", [])]
        if audit.get("presentation") == "original":
            checks.insert(0, "Original shown. Markdown is still a draft. Check all tables against the source before accepting.")
        for figure in report.get("figures", {}).get(active, []):
            if figure.get("display_caption") and not audit.get("ambiguous_pairs"):
                checks.append(f"Unconfirmed generated label {figure['figure_id']}: {figure['caption']}")
        if audit.get("ambiguous_pairs"):
            labels = {f["figure_id"]: f["caption"] for f in report.get("figures", {}).get(active, [])}
            for pair in audit["ambiguous_pairs"]:
                checks.extend(f"Unconfirmed label {key}: {labels.get(key, '')}" for key in pair["figures"])
        if page.get("previous_render_warnings"):
            checks.append("Earlier rendering only: " + " / ".join(page["previous_render_warnings"]))
        if audit.get("math_review"):
            from collections import Counter
            statuses = Counter(r["status"] for r in audit["math_review"])
            checks.insert(0, "Math checks: "+", ".join(f"{key} {value}" for key,value in statuses.items())
                          +". Analyzed means a limited check ran. Review every expression.")
        if audit.get("unit_assumptions"):
            checks.append("Units: "+json.dumps(audit["unit_assumptions"]))
        if audit.get("coverage"):
            checks.append("Coverage: green associated, blue crop, yellow uncertain, red unmapped, gray background. "
                          "Regions are approximate. "+json.dumps(audit["coverage"]["counts"]))
        if "region_plan" in page:
            checks.append(f"Adaptive regions ({audit.get('regional_status')}): {page['region_plan']['reason']}")
        for label in audit.get("structure", {}).get("region_only", []):
            checks.append(f"Regional heading or number missing from draft: {label}")
        for item in audit.get("unverified_regions", []):
            checks.append(f"Check {item['kind']} at {item['bbox']} — {item.get('asset', 'see original')}")
        for key, phrases in audit.get("prose", {}).items():
            if phrases:
                checks.extend([key.replace("_"," ")+" prose:", *phrases])
        for item in page.get("verifier", {}).get("readings", []):
            checks.append(f"Model opinion about crop {item['bbox']} only: {item['verdict']} — {item['reason']}")
        for item in page.get("detail_readings", []):
            checks.extend([f"Focused crop {item['bbox']}", item["markdown"]])
        comparison = page.get("inspection", {}).get("equation_comparison")
        if comparison:
            for key in ("full_only", "region_only"):
                checks.extend([key.replace("_", " "), *comparison[key]])
        for expr in page.get("retry_disagreements", []):
            checks.append(f"Earlier OCR attempt only (unverified): {expr}")
        for reading in page.get("region_readings", []):
            checks.extend([f"Region {reading['bbox']}", reading["markdown"]])
        evidence.configure(state="normal")
        evidence.delete("1.0", "end")
        evidence.insert("1.0", "\n\n".join(checks) or "No additional readings.")
        evidence.configure(state="disabled")
        canvas.xview_moveto(0)
        canvas.yview_moveto(0)
        draw()
        output_number.set(str(destinations.get("source-" + active, 1)))
        tabs.select(0)

    def move(step):
        index = numbers.index(active) + step
        if 0 <= index < len(numbers):
            current.set(numbers[index])
            load()

    def choose(action):
        nonlocal dirty
        try:
            text = editor.get("1.0", "end-1c")
            records[active] = decision(pages[active]["raw_markdown"], action, text)
        except ValueError as exc:
            messagebox.showerror("Review", str(exc), parent=window)
            return
        dirty = True
        editor.edit_modified(False)
        drafts.pop(active, None)
        load()

    def next_flag():
        start = numbers.index(active)
        for n in numbers[start+1:]+numbers[:start+1]:
            unverified_math = any(row["status"] in ("unsupported", "review", "unresolved")
                                  for row in pages[n].get("inspection", {}).get("math_review", []))
            if n not in records and (report.get("review_flags_by_source_page", {}).get(n) or unverified_math):
                current.set(n)
                load()
                tabs.select(1)
                return
        flags.set("No undecided flagged pages. Other pages still need review.")

    def save():
        if editor.edit_modified() or drafts:
            messagebox.showinfo("Review", "Choose Use correction or Keep original for edited pages before saving.",
                                parent=window)
            return
        if not records:
            messagebox.showinfo("Review", "Choose a decision for at least one page.", parent=window)
            return
        path = filedialog.asksaveasfilename(parent=window, title="Save new review file", defaultextension=".json",
                                            initialdir=str(folder.parent), initialfile="decisions.json",
                                            filetypes=[("JSON", "*.json")], confirmoverwrite=False)
        if path:
            try:
                save_decisions(path, digest, records)
            except OSError as exc:
                messagebox.showerror("Choose a new filename", str(exc), parent=window)
                return
            window.destroy()
            on_save(path)

    def close():
        if not (dirty or editor.edit_modified()) or messagebox.askyesno(
                "Review", "Discard unsaved decisions and edits?", parent=window):
            window.destroy()

    selected.bind("<<ComboboxSelected>>", load)
    ttk.Button(top, text="Previous", command=lambda: move(-1)).pack(side="left", padx=4)
    ttk.Button(top, text="Next", command=lambda: move(1)).pack(side="left")
    scale = ttk.Combobox(top, values=("Fit", "2x", "3x"), textvariable=zoom, width=5, state="readonly")
    scale.pack(side="left", padx=8)
    scale.bind("<<ComboboxSelected>>", draw)
    ttk.Checkbutton(top, variable=overlay, text="Blue crops / dashed regions to check", command=draw).pack(side="left")
    bottom = ttk.Frame(window)
    bottom.grid(row=3, columnspan=2, sticky="ew", padx=8, pady=6)
    for label, action in (("Accept draft", "accept"), ("Use correction", "edit"), ("Keep original", "original")):
        ttk.Button(bottom, text=label, command=lambda a=action: choose(a)).pack(side="left", padx=3)
    ttk.Button(bottom, text="Next issue", command=next_flag).pack(side="left", padx=4)
    ttk.Button(bottom, text="Save decisions…", command=save).pack(side="right")
    window.protocol("WM_DELETE_WINDOW", close)
    timer = None

    def fit(event):
        nonlocal timer
        if timer:
            window.after_cancel(timer)
        timer = window.after(160, draw) if hasattr(canvas, "photo") else window.after_idle(draw)

    canvas.bind("<Configure>", fit)
    window.bind("<Destroy>", lambda event: window.after_cancel(timer)
                if event.widget is window and timer else None)
    window.update_idletasks()
    load()
    return window
