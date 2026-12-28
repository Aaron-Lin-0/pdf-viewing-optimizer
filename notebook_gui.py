"""Separate notebook settings. Stream the optional CLI without importing its dependencies."""
from pathlib import Path
import os
import subprocess
import threading
import queue
import tempfile
import json
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parent


def notebook_args(settings):
    engine = settings["engine"]
    if engine not in ("auto", "digital", "ocria", "render-only"):
        raise ValueError("Choose Auto, Digital, OCRia or Render-only.")
    offline = engine == "render-only"
    source = Path(settings["source"])
    if not settings["source"] or not (source.is_dir() if offline else source.is_file()):
        raise ValueError("Choose a bundle folder." if offline else "Choose a source PDF.")
    if not offline and source.suffix.lower() != ".pdf":
        raise ValueError("Choose a source PDF.")
    output = Path(settings["output"])
    if not settings["output"] or output.exists() or any(p.is_file() for p in output.parents):
        raise ValueError("Choose a new output folder name.")
    if settings.get("figure-overrides") and not Path(settings["figure-overrides"]).is_file():
        raise ValueError("Choose an existing figure edits JSON file.")
    if settings.get("review-decisions") and (not offline or not Path(settings["review-decisions"]).is_file()):
        raise ValueError("Choose render-only and an existing decisions JSON file.")
    if settings.get("units-file") and settings.get("accuracy") in ("fast", "fast-unverified"):
        raise ValueError("Select thorough or fidelity-first for units checks.")
    if settings.get("units-file") and not Path(settings["units-file"]).is_file():
        raise ValueError("Choose an existing units JSON file.")
    args = ["--from-cache", str(source), "--render-only"] if offline else [str(source), "--engine", engine]
    for key in ("output", "pages", "theme", "accuracy", "units-file", "review-decisions", "figure-sizing", "figure-overrides",
                "font-size", "margin", "columns", "paper", "heading-family", "main-font", "math-font"):
        if settings.get(key):
            args.extend(["--" + key, settings[key]])
    if offline and settings.get("rebuild-rows-from-raw"):
        args.append("--rebuild-rows-from-raw")
    if engine == "ocria":
        if settings.get("accuracy") in ("fast", "fast-unverified") and (settings.get("independent") or settings.get("retry-region")):
            raise ValueError("Select thorough or fidelity-first for additional readings.")
        if settings.get("independent"):
            args.append("--independent")
        if settings.get("retry-region"):
            args.extend(["--retry-region", *settings["retry-region"].split(",")])
        args.extend(["--ocria-slots", settings["slots"], "--ocria-mtp", settings["mtp"]])
    return args


def fresh_folder(source):
    base = Path(os.getenv("NOTEBOOK_OUTPUT") or Path.home() / "Notebooks")
    stem = Path(source).stem + "-notebook"
    candidate = base / stem
    version = 2
    while candidate.exists():
        candidate = base / f"{stem}-{version}"
        version += 1
    return str(candidate)


def summarize_export_status(report):
    """Build a concise completion status line keeping every review signal visible."""
    if not isinstance(report, dict):
        return "Could not read review.json. Check the output folder."
    pages = report.get("pages")
    held = report.get("original_pages", [])
    flagged = report.get("review_flags_by_source_page", {})
    raw_warnings = report.get("warnings", [])
    math = report.get("math_status_counts", {})
    if (
        not isinstance(pages, dict)
        or not isinstance(held, list)
        or not isinstance(flagged, dict)
        or not isinstance(raw_warnings, list)
        or not isinstance(math, dict)
    ):
        return "Could not read review.json. Check the output folder."
    unsupported = math.get("unsupported", 0)
    unresolved = math.get("unresolved", 0)
    if (
        not all(isinstance(p, dict) for p in pages.values())
        or isinstance(unsupported, bool)
        or isinstance(unresolved, bool)
        or not isinstance(unsupported, int)
        or not isinstance(unresolved, int)
    ):
        return "Could not read review.json. Check the output folder."

    missing = [str(n) for n, p in pages.items() if p.get("incomplete")]
    unchecked = max(0, unsupported) + max(0, unresolved)
    warnings = len(raw_warnings)
    details = []
    if held:
        details.append(f"{len(held)} original page(s)")
    if unchecked:
        details.append(f"{unchecked} unresolved math")
    if flagged:
        details.append(f"{len(flagged)} flagged page(s)")
    if warnings:
        details.append(f"{warnings} compiler warning(s)")

    if missing:
        msg = "Incomplete source page(s): " + ", ".join(missing)
        if details:
            msg += "; " + ", ".join(details)
        return msg + ". Retry in a new folder. OCR accuracy is unmeasured."
    if report.get("verification_skipped"):
        return (
            "UNVERIFIED FAST EXPORT — verification checks were skipped (distinct from ignored warnings). "
            + (" · ".join(details) + ". " if details else "")
            + "Compare with the source or run Thorough from this saved bundle without repeating OCR."
        )
    if details:
        return "Review needed: " + ", ".join(details) + ". Open Compare. OCR accuracy is unmeasured."
    return "Export complete. Compare the transcription with the source. OCR accuracy is unmeasured."


def show_notebook(parent):
    window = tk.Toplevel(parent)
    window.title("LaTeX notebook")
    window.transient(parent)
    window.busy = False
    panel = ttk.Frame(window, padding=10)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(1, weight=1)
    ttk.Label(panel, text="Unverified study transcription. Check text, equations and figures against the PDF.").grid(
        row=0, columnspan=3, sticky="w", pady=(0, 8))
    fields = {}
    inputs = []
    process = None
    destination = None
    control = None
    status = tk.StringVar(window, "Ready")
    hint = tk.StringVar(window)
    source_label = tk.StringVar(window)

    independent = tk.BooleanVar(window)
    rebuild_rows = tk.BooleanVar(window)

    def browse(key):
        if key == "output":
            path = filedialog.asksaveasfilename(parent=window, title="Name a new folder", confirmoverwrite=False)
        elif key == "source" and fields["engine"].get() == "render-only":
            path = filedialog.askdirectory(parent=window, title="Completed notebook bundle")
        else:
            kind = ("PDF", "*.pdf") if key == "source" else ("JSON", "*.json")
            path = filedialog.askopenfilename(parent=window, filetypes=[kind])
        if path:
            fields[key].delete(0, "end")
            fields[key].insert(0, path)
            fields[key].xview_moveto(1)
            if key == "source":
                fields["retry-region"].state(["!disabled"])
                fields["retry-region"].delete(0, "end")
                engine_changed()
                compare_button.configure(command=compare)
                fields["review-decisions"].delete(0, "end")
                fields["output"].delete(0, "end")
                fields["output"].insert(0, fresh_folder(path))
                fields["output"].xview_moveto(1)

    def field(frame, row, key, label, choices=None, col=0):
        options = {"textvariable": label} if isinstance(label, tk.StringVar) else {"text": label}
        ttk.Label(frame, **options).grid(row=row, column=col, sticky="w", pady=3)
        if choices:
            widget = ttk.Combobox(frame, name=key, values=choices, state="readonly", width=15)
            widget.current(0)
        else:
            widget = ttk.Entry(frame, name=key, width=42 if frame == panel else 15)
        fields[key] = widget
        inputs.append(widget)
        widget.grid(row=row, column=col+1, sticky="ew", padx=7)
        if key in ("source", "output", "figure-overrides", "review-decisions", "units-file"):
            button = ttk.Button(frame, text="Browse…", command=lambda: browse(key))
            button.grid(row=row, column=col+2, sticky="ew", columnspan=1 if frame == panel else 2)
            inputs.append(button)

    def open_path(path):
        try:
            os.startfile(path)
        except (AttributeError, OSError) as exc:
            messagebox.showerror("Cannot open file", f"{path}\n{exc}", parent=window)

    themes = sorted(p.stem for p in (ROOT / "notebook_export/templates/notebook/themes").glob("*.yaml"))
    field(panel, 1, "engine", "Engine", ("auto", "digital", "ocria", "render-only"))
    ttk.Label(panel, textvariable=hint).grid(row=2, column=1, columnspan=2, sticky="w", padx=7)
    field(panel, 3, "source", source_label)
    field(panel, 4, "output", "New folder")
    field(panel, 5, "pages", "Pages (blank for all)")
    field(panel, 6, "theme", "Theme", ["textbook"] + [t for t in themes if t != "textbook"])
    ttk.Button(panel, text="Sample", command=lambda: open_path(
        ROOT / "examples/notebook-themes" / (fields["theme"].get() + ".png"))).grid(row=6, column=2, sticky="ew")

    field(panel, 7, "accuracy", "Accuracy", ("fast", "fast-unverified", "thorough", "fidelity-first"))
    accuracy_hint = tk.StringVar(window)
    ttk.Label(panel, textvariable=accuracy_hint, wraplength=455).grid(row=8, columnspan=3, sticky="w", pady=3)

    def update_accuracy(_event=None):
        mode = fields["accuracy"].get()
        note = {"fast": "Check the draft for repeated passages and numeric tables.",
                "fast-unverified": "UNVERIFIED: skip automated checks, coverage/layer maps, and extra OCR passes. Saves raw transcript for later Verify/Review.",
                "thorough": "Compare possible missing figures and equations.",
                "fidelity-first": "Show original pages until you approve or correct each draft."}[mode]
        if mode in ("thorough", "fidelity-first") and fields["engine"].get() in ("auto", "ocria"):
            note += " OCRia may run extra regional passes."
        accuracy_hint.set(note)

    fields["accuracy"].bind("<<ComboboxSelected>>", update_accuracy)
    advanced = ttk.Frame(panel)
    advanced.columnconfigure((1, 3), weight=1)
    field(advanced, 0, "slots", "OCRia slots", ("auto", "1", "2"))
    field(advanced, 0, "mtp", "MTP", ("4", "0", "1", "2", "3", "5", "6", "7", "8"), 2)
    field(advanced, 1, "paper", "Paper", ("", "letter", "a4", "legal", "executive", "b5"))
    field(advanced, 1, "columns", "Columns", ("", "1", "2"), 2)
    field(advanced, 2, "font-size", "Size (pt)")
    field(advanced, 2, "margin", "Margin (e.g. 1in)", col=2)
    field(advanced, 3, "main-font", "Body font")
    field(advanced, 3, "math-font", "Math font", col=2)
    field(advanced, 4, "heading-family", "Headings", ("", "serif", "sans"))
    field(advanced, 4, "figure-sizing", "Figure sizing", ("", "bounded", "proportional"), 2)
    field(advanced, 5, "figure-overrides", "Crop/caption JSON")
    field(advanced, 6, "review-decisions", "Decisions JSON")
    field(advanced, 7, "units-file", "Units JSON")
    field(advanced, 8, "retry-region", "Retry crop")
    verify = ttk.Checkbutton(advanced, text="Second local model", variable=independent)
    verify.grid(row=8, column=2, columnspan=2, sticky="w")
    inputs.append(verify)
    rebuild_chk = ttk.Checkbutton(advanced, text="Rebuild legacy derived rows from verified raw", variable=rebuild_rows)
    rebuild_chk.grid(row=9, column=0, columnspan=4, sticky="w")
    inputs.append(rebuild_chk)
    ttk.Label(advanced, text="Blank fields inherit the theme. Retry/second model require OCRia. Rebuild requires render-only.").grid(
        row=10, columnspan=4, sticky="w")

    def engine_changed(_event=None):
        update_accuracy()
        engine = fields["engine"].get()
        source_label.set("Bundle folder" if engine == "render-only" else "Source PDF")
        hint.set({"auto": "Scans may start OCRia. Choose digital to avoid inference.",
                  "digital": "No OCR. Check source clips for math and mixed content.",
                  "ocria": "Use local OCRia. Check model setup with Plan only.",
                  "render-only": "Reuse a saved transcription without inference."}[engine])
        verify.configure(state="normal" if engine == "ocria" else "disabled")
        rebuild_chk.configure(state="normal" if engine == "render-only" else "disabled")
        fields["retry-region"].configure(state="normal" if engine == "ocria" else "disabled")
        if engine != "ocria":
            independent.set(False)
        if engine != "render-only":
            rebuild_rows.set(False)
        for key in ("slots", "mtp"):
            fields[key].configure(state="readonly" if engine == "ocria" else "disabled")

    fields["engine"].bind("<<ComboboxSelected>>", engine_changed)
    engine_changed()
    bar = ttk.Frame(panel)
    bar.grid(row=9, columnspan=3, sticky="ew", pady=6)
    log = tk.Text(panel, height=6, width=60, state="disabled", wrap="word", font="TkFixedFont")
    panel.rowconfigure(11, weight=1)

    def resize():
        window.update_idletasks()
        width = max(window.winfo_width(), window.winfo_reqwidth())
        height = window.winfo_reqheight()
        window.minsize(window.winfo_reqwidth(), height)
        window.geometry(f"{width}x{height}")

    def toggle(widget, row, variable):
        if variable.get():
            widget.grid(row=row, columnspan=3, sticky="nsew")
        else:
            widget.grid_remove()
        resize()

    show_options = tk.BooleanVar(window)
    show_log = tk.BooleanVar(window)
    ttk.Checkbutton(bar, text="Advanced settings", variable=show_options,
                    command=lambda: toggle(advanced, 10, show_options)).pack(side="left")
    ttk.Checkbutton(bar, text="Show log", variable=show_log,
                    command=lambda: toggle(log, 11, show_log)).pack(side="left", padx=12)
    progress = ttk.Progressbar(panel, mode="indeterminate")
    ttk.Label(panel, textvariable=status, width=1, wraplength=500).grid(
        row=13, columnspan=3, sticky="ew", pady=6)
    links = ttk.Frame(panel)
    actions = ttk.Frame(panel)
    actions.grid(row=15, columnspan=3, sticky="e", pady=(6, 0))

    def compare():
        bundle = destination if destination and (destination / "review.json").is_file() else None
        if fields["engine"].get() == "render-only" and fields["source"].get().strip():
            bundle = Path(fields["source"].get().strip())
        if not bundle:
            selected = filedialog.askdirectory(parent=window, title="Notebook bundle to review")
            if not selected:
                return
            bundle = Path(selected)
        open_review(bundle)

    def open_review(bundle):
        from notebook_export.review_gui import show_review

        def saved(path):
            prior = json.loads((bundle / "review.json").read_text(encoding="utf-8"))
            fields["accuracy"].set(prior.get("accuracy_mode", "fast"))
            if prior.get("theme") in fields["theme"]["values"]:
                fields["theme"].set(prior["theme"])
            fields["engine"].set("render-only")
            engine_changed()
            for key, value in (("source", bundle), ("output", fresh_folder(bundle)),
                               ("pages", ""), ("review-decisions", path)):
                fields[key].delete(0, "end")
                fields[key].insert(0, str(value))
                fields[key].xview_moveto(1)
            show_options.set(True)
            toggle(advanced, 10, show_options)
            status.set("Decisions saved. Export to a new folder to apply them without inference.")

        def retry(path, number, box):
            fields["engine"].set("ocria")
            fields["accuracy"].set("thorough")
            engine_changed()
            for key, value in (("source", path), ("output", fresh_folder(path)), ("pages", number),
                               ("review-decisions", ""), ("figure-overrides", ""),
                               ("retry-region", ",".join(map(str, box)))):
                fields[key].delete(0, "end")
                fields[key].insert(0, str(value))
            show_options.set(True)
            toggle(advanced, 10, show_options)
            status.set("Ready to retry a selected region. Export notebook starts a live one-page run.")

        try:
            review = show_review(window, bundle, saved, retry)
            review.transient(window)
            review.grab_set()
        except (OSError, ValueError, KeyError, ImportError, TypeError, RuntimeError) as exc:
            messagebox.showerror("Cannot compare notebook", str(exc), parent=window)

    compare_button = ttk.Button(panel, text="Compare…", command=compare)
    compare_button.grid(row=7, column=2, sticky="ew")
    inputs.append(compare_button)

    def cancel():
        if window.busy and cancel_button.instate(["!disabled"]):
            cancel_button.state(["disabled"])
            status.set("Stopping after the current operation…")
            try:
                (Path(control.name) / "cancel").touch()
            except OSError as exc:
                status.set(f"Cannot request cancellation: {exc}")
                cancel_button.state(["!disabled"])

    def prepare_verification(bundle):
        fields["engine"].set("render-only")
        fields["accuracy"].set("thorough")
        engine_changed()
        rebuild_rows.set(False)
        for key in ("source","output","pages","review-decisions","figure-overrides","retry-region","units-file"):
            widget = fields[key]
            widget.configure(state="normal")
            widget.delete(0,"end")
        fields["source"].insert(0,str(bundle))
        fields["output"].insert(0,str(fresh_folder(bundle)))
        engine_changed()
        status.set("Ready to check saved raw OCR. Re-select any decisions or crop overrides, then export. No inference.")

    def finish(plan):
        window.busy = False
        control.cleanup()
        progress.stop()
        progress.grid_remove()
        for widget in inputs:
            widget.state(["!disabled"])
        engine_changed()
        cancel_button.state(["disabled"])
        if process.returncode:
            show_log.set(True)
            toggle(log, 11, show_log)
            status.set("Interrupted. Rerun to reuse saved pages." if process.returncode == 130
                       else "Stopped. See the log for details.")
        elif plan:
            show_log.set(True)
            toggle(log, 11, show_log)
            status.set("Plan complete. No export was started.")
        else:
            try:
                report = json.loads((destination / "review.json").read_text(encoding="utf-8"))
                status.set(summarize_export_status(report))
                if report.get("verification_skipped"):
                    ttk.Button(links,text="Verify cached",command=lambda b=destination:prepare_verification(b)).pack(side="left")
            except (OSError, ValueError, KeyError, AttributeError, TypeError):
                status.set("Could not read review.json. Check the output folder.")
            for label, name in (("PDF", "notebook.pdf"), ("Review", "review.json"), ("TeX", "notebook.tex"),
                                ("Markdown", "notebook.md"), ("Assets", "assets"), ("Folder", "")):
                path = destination / name
                if path.exists():
                    ttk.Button(links, text=label, command=lambda p=path: open_path(p)).pack(side="left", padx=1)
            compare_button.configure(command=lambda bundle=destination: open_review(bundle))
            links.grid(row=14, columnspan=3, sticky="w")
            fields["output"].delete(0, "end")
            fields["output"].insert(0, fresh_folder(fields["source"].get()))
        resize()

    def run(plan):
        nonlocal process, destination, control
        if window.busy:
            return
        try:
            settings = {k: w.get().strip() for k, w in fields.items()}
            settings["independent"] = independent.get()
            settings["rebuild-rows-from-raw"] = rebuild_rows.get()
            args = notebook_args(settings)
            destination = Path(settings["output"]).absolute()
            control = tempfile.TemporaryDirectory(prefix='notebook-control-')
            process = subprocess.Popen([sys.executable, "-X", "utf8", "-u", str(ROOT / "notebook_pdf.py"),
                                        "--gui-worker", str(Path(control.name) / "cancel"), *args, *(["--plan"] if plan else [])],
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       encoding="utf-8", errors="replace")
        except (ValueError, OSError) as exc:
            if control:
                control.cleanup()
            messagebox.showerror("Notebook", str(exc), parent=window)
            return
        compare_button.configure(command=compare)
        window.busy = True
        for widget in inputs:
            widget.state(["disabled"])
        cancel_button.state(["!disabled"])
        for child in links.winfo_children():
            child.destroy()
        links.grid_remove()
        log.configure(state="normal")
        log.delete("1.0", "end")
        log.configure(state="disabled")
        status.set("Checking plan…" if plan else "Starting export…")
        progress.grid(row=12, columnspan=3, sticky="ew")
        progress.start()
        resize()
        events = queue.Queue()

        def read():
            with process.stdout:
                for line in process.stdout:
                    events.put(line)
            process.wait()
            events.put(None)

        def poll():
            for _ in range(100):
                try:
                    line = events.get_nowait()
                except queue.Empty:
                    break
                if line is None:
                    finish(plan)
                    return
                log.configure(state="normal")
                log.insert("end", line)
                log.see("end")
                log.configure(state="disabled")
                if line.strip() and cancel_button.instate(["!disabled"]):
                    status.set(line.strip()[:140])
            window.after(100, poll)

        threading.Thread(target=read, daemon=True).start()
        poll()

    for label, plan in (("Plan only", True), ("Export notebook", False)):
        button = ttk.Button(actions, text=label, command=lambda p=plan: run(p))
        inputs.append(button)
        button.pack(side="left", padx=4)
    cancel_button = ttk.Button(actions, text="Cancel", command=cancel, state="disabled")
    cancel_button.pack(side="left")

    def close():
        if not window.busy:
            window.destroy()
        elif messagebox.askyesno("Notebook", "Stop the active operation?", parent=window):
            cancel()

    window.protocol("WM_DELETE_WINDOW", close)
    window.bind("<Escape>", lambda _: close())
    window.bind("<Control-Return>", lambda _: run(False))
    fields["source"].focus_set()
    resize()
    return window
