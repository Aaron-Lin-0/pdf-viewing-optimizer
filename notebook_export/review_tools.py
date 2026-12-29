"""Explicitly selected source crops, optional examples and equation review."""
from contextlib import closing
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import uuid

from PIL import Image, ImageTk
import pypdfium2 as pdfium


def descriptor(image):
    from .source_evidence import ink_mask
    mask = Image.fromarray(ink_mask(image))
    if not mask.getbbox():
        raise ValueError("This crop contains no visible marks.")
    with mask.crop(mask.getbbox()) as cropped:
        cropped.thumbnail((48, 48))
        tile = Image.new("L", (48, 48))
        tile.paste(cropped, ((48-cropped.width)//2, (48-cropped.height)//2))
        return tile


def save_example(folder, image, symbol):
    """Only called after a user explicitly selects a folder, crop and label."""
    import base64
    import io
    if not symbol.strip() or len(symbol) > 120:
        raise ValueError("Enter a short label.")
    descriptor(image)
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    path = folder / f"example-{uuid.uuid4().hex}.json"
    with path.open("x", encoding="utf8") as f:
        json.dump(dict(label=symbol, png=base64.b64encode(stream.getvalue()).decode("ascii")), f)
    return path


def similar_examples(folder, image):
    import base64
    import io
    from PIL import ImageChops, ImageStat
    thumb = descriptor(image)
    scores = []
    for path in folder.glob("example-*.json"):
        data = json.loads(path.read_text("utf8"))
        with Image.open(io.BytesIO(base64.b64decode(data["png"], validate=True))) as saved:
            distance = ImageStat.Stat(ImageChops.difference(thumb, descriptor(saved))).mean[0]
            scores.append((distance, data["label"]))
    return [label for _, label in sorted(scores)[:3]]


def read_photo(window, folder, rel, width, height):
    path = (folder/rel).resolve()
    if not path.is_relative_to(folder.resolve()) or path.suffix.lower() != ".png":
        raise ValueError("Review image outside the notebook.")
    with Image.open(path) as im:
        im.thumbnail((width, height))
        return ImageTk.PhotoImage(im, master=window)


class EquationPanel:
    def __init__(self, window, tabs, canvas, folder, source, retry):
        self.window, self.canvas, self.folder, self.source, self.retry = window, canvas, folder, source, retry
        self.rows, self.box, self.start = [], None, None
        self.panel = panel = ttk.Frame(tabs, padding=6)
        tabs.add(panel, text="Equations")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(4, weight=1)
        bar = ttk.Frame(panel)
        bar.grid(row=0, sticky="ew")
        self.select = ttk.Combobox(bar, width=24, state="readonly")
        self.select.pack(side="left")
        self.select.bind("<<ComboboxSelected>>", lambda event: self.show())
        ttk.Button(bar, text="Next to check", command=self.next_issue).pack(side="left", padx=5)
        self.info = tk.StringVar(window)
        ttk.Label(panel, textvariable=self.info, wraplength=360).grid(row=1, sticky="w", pady=6)
        self.image = ttk.Label(panel)
        self.image.grid(row=2, sticky="w")
        ttk.Label(panel, text="Drag on the original to select an equation or a symbol.", wraplength=350).grid(
            row=3, sticky="w", pady=6)
        self.details = tk.Text(panel, height=6, width=35, font="TkFixedFont", wrap="word", state="disabled")
        self.details.grid(row=4, sticky="nsew")
        actions = ttk.Frame(panel)
        actions.grid(row=5, sticky="ew", pady=(6,0))
        for label, action in [("Compare shape", self.compare), ("Retry OCR…", self.prepare_retry),
                              ("Examples…", self.examples)]:
            ttk.Button(actions, text=label, command=lambda fn=action: self.perform(fn)).pack(side="left")
        self.selection = tk.StringVar(window, "No source crop selected")
        ttk.Label(panel, textvariable=self.selection, wraplength=350).grid(row=6, sticky="w")
        canvas.bind("<ButtonPress-1>", self.begin)
        canvas.bind("<B1-Motion>", self.drag)
        canvas.bind("<ButtonRelease-1>", self.end)

    def reset(self, number, entry):
        self.number = int(number)
        self.box = self.start = None
        self.selection.set("No source crop selected")
        self.rows = entry.get("inspection", {}).get("math_review", [])
        self.select.configure(values=[f"{r['equation']}   {r['status']}" for r in self.rows])
        if self.rows:
            self.select.current(0)
        else:
            self.select.set("")
        self.show()

    def next_issue(self):
        for i in range(len(self.rows)):
            index = (self.select.current()+1+i) % len(self.rows)
            if self.rows[index]["issues"] or self.rows[index]["status"] in ("unsupported", "unresolved"):
                self.select.current(index)
                self.show()
                return
        self.info.set("No flagged equation on this page. Check unsupported expressions manually.")

    def show(self):
        self.image.configure(image="")
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        if self.rows:
            row = self.rows[self.select.current()]
            self.info.set(row["expression"][:360])
            lines = [row["status"], *row["checks"], *row["issues"]]
            if row.get("reason"):
                lines.append(row["reason"])
            if row.get("preview"):
                self.image.photo = read_photo(self.window, self.folder, row["preview"], 355, 150)
                self.image.configure(image=self.image.photo)
            if row.get("preview_error"):
                lines.append(row["preview_error"])
            for other in row.get("alternatives", []):
                lines.extend([f"Possible counterpart in {other['bbox']}", other["expression"]])
                for change in other["token_changes"]:
                    lines.append(f"Draft {''.join(change['draft']) or '(empty)'} / "
                                 f"other {''.join(change['other']) or '(empty)'}")
            lines.append("Notation: "+json.dumps(row["notation"]))
            self.details.insert("end", "\n".join(lines))
        else:
            self.info.set("No recorded math checks. Use Thorough or Fidelity-first.")
        self.details.configure(state="disabled")

    def begin(self, event):
        self.box = None
        self.start = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        self.canvas.delete("selection")

    def drag(self, event):
        if self.start:
            c = self.canvas
            c.delete("selection")
            c.create_rectangle(*self.start, c.canvasx(event.x), c.canvasy(event.y),
                               tags="selection", outline="#8623aa", width=2)

    def end(self, event):
        c = self.canvas
        if self.start and hasattr(c,"photo"):
            x, y = self.start
            l, r = sorted((x, c.canvasx(event.x)))
            t, b = sorted((y, c.canvasy(event.y)))
            self.start = None
            w, h = c.photo.width(), c.photo.height()
            box = [max(0,min(1000,round(1000*d/s))) for d,s in zip((l,t,r,b), (w,h,w,h))]
            if box[2]-box[0] >= 4 and box[3]-box[1] >= 4:
                self.box = box
                self.selection.set("Source crop " + ", ".join(map(str,box)))
            else:
                self.selection.set("Drag a larger box.")

    def perform(self, action):
        if not self.box:
            self.selection.set("Select an area on the left first.")
            return
        from .source_evidence import crop_page
        try:
            with pdfium.PdfDocument(self.source) as doc, closing(doc[self.number-1]) as page, \
                    crop_page(page, self.box, limit=1_000_000) as image:
                action(image)
        except (ValueError, OSError, RuntimeError, KeyError, ImportError) as exc:
            messagebox.showerror("Source crop", str(exc), parent=self.window)

    def compare(self, image):
        from .source_evidence import structure
        if not self.rows or "rendered_structure" not in self.rows[self.select.current()]:
            raise ValueError("Choose an equation with a rendered preview.")
        actual, expected = structure(image), self.rows[self.select.current()]["rendered_structure"]
        self.show()
        self.details.configure(state="normal")
        self.details.insert("end", "\n\nVisual hints (source / typeset)\n")
        for key in ("bars", "raised_components", "lowered_components", "baseline"):
            a, b = actual.get(key), expected.get(key)
            if key == "bars":
                a, b = len(a), len(b)
            self.details.insert("end", f"{key}: {a} / {b}\n")
        self.details.insert("end", "Handwriting and crop margins affect these counts.")
        self.details.see("end")
        self.details.configure(state="disabled")

    def prepare_retry(self, image):
        if self.retry:
            self.retry(self.source, self.number, self.box)

    def examples(self, image):
        choice = messagebox.askyesnocancel("Optional handwriting examples",
            "Save this crop and a confirmed label locally?\n\nYes: save one example.\nNo: look up similar shapes.\nCancel: do neither.",
            parent=self.window)
        if choice is None:
            return
        path = filedialog.askdirectory(parent=self.window, title="Choose a private examples folder")
        if not path:
            return
        if choice:
            symbol = simpledialog.askstring("Confirmed symbol", "Label for this crop", parent=self.window)
            if symbol:
                save_example(Path(path), image, symbol)
                self.selection.set("Saved one local example.")
        else:
            labels = similar_examples(Path(path), image)
            self.selection.set("Closest shapes, not confirmed: " + ", ".join(labels) if labels else "No examples found.")
