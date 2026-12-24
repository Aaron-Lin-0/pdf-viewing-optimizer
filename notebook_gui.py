"""Separate notebook settings. Launch the CLI in its own progress console."""
from pathlib import Path
import subprocess
import threading
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parent


def notebook_args(settings):
    engine = settings["engine"]
    offline = engine == "render-only"
    source = Path(settings["source"])
    if not settings["source"] or not (source.is_dir() if offline else source.is_file()):
        raise ValueError("Choose a bundle folder." if offline else "Choose a source PDF.")
    if not settings["output"] or Path(settings["output"]).exists():
        raise ValueError("Choose a new output folder name.")
    args = ["--from-cache", str(source), "--render-only"] if offline else [str(source), "--engine", engine]
    for key in ("output", "pages", "theme", "figure-sizing", "figure-overrides"):
        if settings.get(key):
            args.extend(["--" + key, settings[key]])
    if engine == "ocria":
        args.extend(["--ocria-slots", settings["slots"], "--ocria-mtp", settings["mtp"]])
    if engine == "qwen" and settings.get("start"):
        args.append("--start-server")
    return args


def show_notebook(parent):
    window = tk.Toplevel(parent)
    window.title("PDF to LaTeX notebook")
    panel = ttk.Frame(window, padding=16)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(1, weight=1)
    ttk.Label(panel, text="Study transcription only. Check text, equations and figures against the PDF.").grid(
        row=0, columnspan=3, sticky="w", pady=(0, 12))
    controls, values = {}, {}
    themes = sorted(p.stem for p in (ROOT / "notebook_export/templates/notebook/themes").glob("*.yaml"))
    fields = [
        ("engine", "Engine", ("auto", "digital", "ocria", "qwen", "render-only")),
        ("source", "PDF or bundle", None), ("output", "New folder", None),
        ("pages", "Pages (blank for all)", None),
        ("theme", "Theme", ["textbook"] + [t for t in themes if t != "textbook"]),
        ("figure-sizing", "Figure sizing", ("bounded", "proportional")),
        ("figure-overrides", "Figure edits (JSON)", None),
        ("slots", "OCRia slots", ("auto", "1", "2")),
        ("mtp", "OCRia MTP", ("4", "0", "1", "2", "3", "5", "6", "7", "8")),
    ]

    def browse(key):
        if key == "output":
            path = filedialog.asksaveasfilename(parent=window, title="Name a new folder", confirmoverwrite=False)
        elif key == "source" and values["engine"].get() == "render-only":
            path = filedialog.askdirectory(parent=window, title="Completed notebook bundle")
        else:
            kind = ("PDF", "*.pdf") if key == "source" else ("Figure edits", "*.json")
            path = filedialog.askopenfilename(parent=window, filetypes=[kind])
        if path:
            values[key].set(path)
            if key == "source":
                values["output"].set(str(Path(path).with_name(Path(path).stem + "-notebook")))

    for row, (key, label, choices) in enumerate(fields, 1):
        ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", pady=4)
        var = values[key] = tk.StringVar(window, choices[0] if choices else "")
        widget = (ttk.Combobox(panel, textvariable=var, values=choices, state="readonly") if choices
                  else ttk.Entry(panel, textvariable=var, width=46))
        controls[key] = widget
        widget.grid(row=row, column=1, sticky="ew", padx=8)
        if key in ("source", "output", "figure-overrides"):
            ttk.Button(panel, text="Browse…", command=lambda k=key: browse(k)).grid(row=row, column=2)
    values["start"] = tk.BooleanVar(window)
    start = ttk.Checkbutton(panel, text="Start managed Qwen server", variable=values["start"])
    start.grid(row=10, column=1, sticky="w", padx=8)

    def update_engine(*_):
        engine = values["engine"].get()
        for key in ("slots", "mtp"):
            controls[key].configure(state="readonly" if engine == "ocria" else "disabled")
        start.configure(state="normal" if engine == "qwen" else "disabled")

    values["engine"].trace_add("write", update_engine)
    update_engine()
    status = tk.StringVar(window, "Auto can start OCRia for scans. Use digital to avoid inference.")
    ttk.Label(panel, textvariable=status, wraplength=510).grid(row=11, columnspan=3, sticky="w", pady=10)
    actions = ttk.Frame(panel)
    actions.grid(row=12, columnspan=3, sticky="e")

    def run(plan):
        try:
            args = notebook_args({k: v.get().strip() if k != "start" else v.get() for k, v in values.items()})
            process = subprocess.Popen([sys.executable, "-X", "utf8", "-u", str(ROOT / "notebook_pdf.py"),
                                        *args, *(["--plan"] if plan else [])],
                                       creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                                       stdout=subprocess.PIPE if plan else None,
                                       stderr=subprocess.STDOUT if plan else None,
                                       encoding="utf-8", errors="replace")
        except (ValueError, OSError) as exc:
            messagebox.showerror("Notebook", str(exc), parent=window)
            return
        status.set("See progress in the console. Press Ctrl+C there to interrupt and resume later.")
        for button in actions.winfo_children():
            button.configure(state="disabled")
        results = []

        def wait():
            results.append(process.communicate()[0] or "")

        threading.Thread(target=wait, daemon=True).start()

        def poll():
            if not results:
                window.after(400, poll)
                return
            for button in actions.winfo_children():
                button.configure(state="normal")
            if process.returncode:
                status.set("Stopped. See docs/notebooks.md for setup and recovery.")
                messagebox.showerror("Notebook", results[0][-1500:] or "Export stopped. Run Plan only to check setup.", parent=window)
            else:
                status.set(results[0][-800:] if plan else "Export complete. Check review.json and compare with the PDF.")
        poll()

    ttk.Button(actions, text="Plan only", command=lambda: run(True)).pack(side="left", padx=8)
    ttk.Button(actions, text="Export notebook", command=lambda: run(False)).pack(side="left")
