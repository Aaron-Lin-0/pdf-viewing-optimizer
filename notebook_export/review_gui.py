"""Local notebook review. Saved decisions belong to exactly one source and draft."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


UNVERIFIED_NOTICE = (
    "Detected issues only — not all errors are detected. "
    "Accepted suggestions, ignored warnings, and source-clip fallbacks are NOT verified."
)


def _sha256_text(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def decision(raw, action, text):
    if action == "edit" and not text.strip():
        raise ValueError("Enter corrected Markdown or choose Keep original.")
    if action == "accept" and text != raw:
        raise ValueError("Choose Use correction to include your edits.")
    return {"action": action, "raw_sha256": _sha256_text(raw),
            **({"markdown": text} if action == "edit" else {})}


def _valid_bbox(box):
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(type(v) in (int, float) for v in box)
            and 0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)


def build_review_queue(report):
    """Build deterministic queue entries for all *detected* issues without fabricating suggestions."""
    pages = report.get("pages", {})
    figures_by_page = report.get("figures", {})
    flags_by_page = report.get("review_flags_by_source_page", {})
    items = []
    for key in sorted(pages, key=int):
        page_num = int(key)
        page = pages[key]
        raw = page.get("raw_markdown", "")
        raw_sha = _sha256_text(raw)
        audit = page.get("inspection", {})
        seen_ids = set()

        for row in audit.get("math_review", []):
            status = row.get("status", "")
            issues = row.get("issues", [])
            if not issues and status not in ("unsupported", "review", "unresolved"):
                continue
            eq_num = row.get("equation", 0)
            expr = row.get("expression", "")
            item_id = f"p{page_num}-eq-{eq_num}"
            while item_id in seen_ids:
                item_id += "-dup"
            seen_ids.add(item_id)
            alts = row.get("alternatives") or []
            suggestion = None
            source_bbox = None
            boxes = row.get("source_boxes") or []
            if len(boxes) == 1 and _valid_bbox(boxes[0]):
                source_bbox = [float(v) for v in boxes[0]]
            if len(alts) == 1 and isinstance(alts[0], dict) and not alts[0].get("review_only"):
                cand = alts[0].get("expression")
                if isinstance(cand, str) and cand.strip() and cand != expr:
                    suggestion = cand
                if not boxes and _valid_bbox(alts[0].get("bbox")):
                    source_bbox = [float(v) for v in alts[0]["bbox"]]
            anchor = _sha256_text(f"equation|{page_num}|{eq_num}|{expr}")
            items.append({
                "item_id": item_id,
                "page": page_num,
                "kind": "equation",
                "status": status or "review",
                "message": "; ".join(issues) if issues else (row.get("reason") or f"Equation {eq_num} needs review."),
                "original_expr": expr,
                "suggestion": suggestion,
                "source_bbox": source_bbox,
                "raw_sha256": raw_sha,
                "anchor_sha256": anchor,
            })

        for fig in figures_by_page.get(key, []):
            if not (fig.get("uncertain") or fig.get("link_only") or fig.get("asset_type") == "full_page_fallback"
                    or not str(fig.get("caption", "")).strip()):
                continue
            fid = str(fig.get("figure_id", "fig"))
            item_id = f"p{page_num}-fig-{fid}"
            while item_id in seen_ids:
                item_id += "-dup"
            seen_ids.add(item_id)
            box = fig.get("bbox")
            source_bbox = [float(v) for v in box] if _valid_bbox(box) else None
            msg = fig.get("caption") or f"Uncertain figure {fid}"
            anchor = _sha256_text(f"figure|{page_num}|{fid}|{source_bbox}")
            items.append({
                "item_id": item_id,
                "page": page_num,
                "kind": "figure",
                "status": "uncertain",
                "message": f"Check figure {fid}: {msg}",
                "original_expr": None,
                "suggestion": None,
                "source_bbox": source_bbox,
                "raw_sha256": raw_sha,
                "anchor_sha256": anchor,
            })

        for flag in flags_by_page.get(key, []):
            if not isinstance(flag, str) or not flag.strip():
                continue
            h = _sha256_text(f"flag|{page_num}|{flag}")[:10]
            item_id = f"p{page_num}-flag-{h}"
            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            items.append({
                "item_id": item_id,
                "page": page_num,
                "kind": "flag",
                "status": "warning",
                "message": flag,
                "original_expr": None,
                "suggestion": None,
                "source_bbox": None,
                "raw_sha256": raw_sha,
                "anchor_sha256": _sha256_text(f"flag|{page_num}|{flag}"),
            })
    return items


class ReviewDecisionLog:
    """Reversible item-level review decision log with provenance, filters, and stale detection."""

    STATE_LABELS = {
        "accept_suggestion": "accepted_suggestion",
        "edit": "edited",
        "ignore_warning": "ignored_warning",
        "keep_source_clip": "keep_source_clip",
        "source_confirm": "manual_source_confirmed",
    }

    def __init__(self, items, initial_decisions=None):
        self.items = list(items)
        self.by_id = {it["item_id"]: it for it in self.items}
        self.decisions = {}
        self.stale_ids = set()
        self.undo_stack = []
        if initial_decisions:
            self.load_existing(initial_decisions)

    def load_existing(self, mapping):
        """Load prior item decisions, flagging any whose raw_sha256 or anchor_sha256 drifted."""
        if not isinstance(mapping,dict) or any(not isinstance(rec,dict)
                or rec.get("action") not in self.STATE_LABELS for rec in mapping.values()):
            raise ValueError("Malformed review items. Choose a saved decision file.")
        self.stale_ids.clear()
        self.decisions.clear()
        self.undo_stack.clear()
        for item_id, rec in mapping.items():
            if not isinstance(rec, dict):
                continue
            self.decisions[item_id] = dict(rec,decision_state=self.STATE_LABELS[rec["action"]],verified=False)
            cur = self.by_id.get(item_id)
            if cur is None:
                self.stale_ids.add(item_id)
                continue
            if (rec.get("raw_sha256") != cur["raw_sha256"]
                    or rec.get("original_expr") != cur.get("original_expr")
                    or rec.get("source_bbox") != cur.get("source_bbox")
                    or (rec["action"]=="accept_suggestion" and rec.get("suggestion") != cur.get("suggestion"))
                    or (rec.get("anchor_sha256") and rec.get("anchor_sha256") != cur["anchor_sha256"])):
                self.stale_ids.add(item_id)

    def _make_record(self, item, action, *, mode="single", scope="item", replacement=None):
        if action not in self.STATE_LABELS:
            raise ValueError(f"Unknown review item action: {action}")
        if action == "accept_suggestion" and not item.get("suggestion"):
            raise ValueError(f"Item {item['item_id']} has no suggested fix.")
        if action == "edit" and not item.get("original_expr"):
            raise ValueError("Edit non-equation items in the Markdown tab.")
        if action == "edit" and (not isinstance(replacement, str) or not replacement.strip()):
            raise ValueError("Enter a non-empty edit before saving.")
        rec = {
            "page": item["page"],
            "item_kind": item["kind"],
            "action": action,
            "decision_state": self.STATE_LABELS[action],
            "raw_sha256": item["raw_sha256"],
            "anchor_sha256": item["anchor_sha256"],
            "verified": False,
            "manual_source_confirmed": action == "source_confirm",
            "provenance": {
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "mode": mode,
                "scope": scope,
            },
        }
        if item.get("original_expr") is not None:
            rec["original_expr"] = item["original_expr"]
        if item.get("source_bbox") is not None:
            rec["source_bbox"] = list(item["source_bbox"])
        if action == "accept_suggestion":
            rec["suggestion"] = item["suggestion"]
        elif action == "edit":
            rec["replacement"] = replacement
        return rec

    def preview_bulk(self, action, *, scope="page", page=None, filtered_ids=None):
        """Return exact counts for confirmation before executing a bulk decision."""
        if action not in ("accept_suggestion", "ignore_warning", "keep_source_clip"):
            raise ValueError(f"Unsupported bulk action: {action}")
        candidates = self._scope_items(scope=scope, page=page, filtered_ids=filtered_ids)
        eligible = []
        skipped_no_suggestion = 0
        skipped_no_bbox = 0
        overwrites = 0
        for item in candidates:
            if action == "accept_suggestion" and not item.get("suggestion"):
                skipped_no_suggestion += 1
                continue
            if action == "keep_source_clip" and not item.get("source_bbox"):
                skipped_no_bbox += 1
            if item["item_id"] in self.decisions:
                overwrites += 1
            eligible.append(item)
        return {
            "action": action,
            "scope": scope,
            "page": page,
            "total_in_scope": len(candidates),
            "apply_count": len(eligible),
            "skipped_no_suggestion": skipped_no_suggestion,
            "fallback_no_bbox_count": skipped_no_bbox,
            "overwrite_count": overwrites,
            "item_ids": [it["item_id"] for it in eligible],
        }

    def _scope_items(self, *, scope="page", page=None, filtered_ids=None):
        allowed = set(filtered_ids) if filtered_ids is not None else None
        out = []
        for item in self.items:
            if scope == "page" and item["page"] != page:
                continue
            if allowed is not None and item["item_id"] not in allowed:
                continue
            out.append(item)
        return out

    def apply_single(self, item_id, action, *, replacement=None):
        item = self.by_id[item_id]
        prev = self.decisions.get(item_id)
        prev_stale = item_id in self.stale_ids
        rec = self._make_record(item, action, mode="single", scope="item", replacement=replacement)
        self.decisions[item_id] = rec
        self.stale_ids.discard(item_id)
        self.undo_stack.append([(item_id, prev, prev_stale)])
        return rec

    def apply_bulk(self, action, *, scope="page", page=None, filtered_ids=None):
        preview = self.preview_bulk(action, scope=scope, page=page, filtered_ids=filtered_ids)
        snapshot = []
        for item_id in preview["item_ids"]:
            item = self.by_id[item_id]
            snapshot.append((item_id, self.decisions.get(item_id), item_id in self.stale_ids))
            self.decisions[item_id] = self._make_record(item, action, mode="bulk", scope=scope)
            self.stale_ids.discard(item_id)
        if snapshot:
            self.undo_stack.append(snapshot)
        return preview

    def clear_item(self, item_id):
        if item_id not in self.decisions:
            return False
        self.undo_stack.append([(item_id, self.decisions.pop(item_id), item_id in self.stale_ids)])
        self.stale_ids.discard(item_id)
        return True

    def undo(self):
        if not self.undo_stack:
            return 0
        snapshot = self.undo_stack.pop()
        for item_id, prev, was_stale in snapshot:
            if prev is None:
                self.decisions.pop(item_id, None)
            else:
                self.decisions[item_id] = prev
            if was_stale:
                self.stale_ids.add(item_id)
            else:
                self.stale_ids.discard(item_id)
        return len(snapshot)

    def filter_items(self, *, scope="document", page=None, kind="all", state="all"):
        result = []
        for item in self.items:
            if scope == "page" and item["page"] != page:
                continue
            if kind != "all" and item["kind"] != kind:
                continue
            iid = item["item_id"]
            decided = iid in self.decisions and iid not in self.stale_ids
            if state == "unresolved" and decided:
                continue
            if state == "decided" and not decided:
                continue
            if state == "has_suggestion" and not item.get("suggestion"):
                continue
            if state == "no_suggestion" and item.get("suggestion"):
                continue
            if state == "stale" and iid not in self.stale_ids:
                continue
            result.append(item)
        return result

    def counts(self):
        by_state = Counter(
            self.decisions[it["item_id"]]["decision_state"]
            for it in self.items
            if it["item_id"] in self.decisions and it["item_id"] not in self.stale_ids
        )
        unresolved = sum(1 for it in self.items if it["item_id"] not in self.decisions or it["item_id"] in self.stale_ids)
        with_suggestion = sum(1 for it in self.items if it.get("suggestion"))
        return {
            "total": len(self.items),
            "unresolved": unresolved,
            "with_suggestion": with_suggestion,
            "no_suggestion": len(self.items) - with_suggestion,
            "accepted_suggestion": by_state.get("accepted_suggestion", 0),
            "edited": by_state.get("edited", 0),
            "ignored_warning": by_state.get("ignored_warning", 0),
            "keep_source_clip": by_state.get("keep_source_clip", 0),
            "manual_source_confirmed": by_state.get("manual_source_confirmed", 0),
            "stale": len(self.stale_ids),
            "verified": 0,
        }

    def export_items(self):
        """Return non-stale item decisions keyed by stable item ID (never claims verified)."""
        return {
            item_id: dict(rec, verified=False)
            for item_id, rec in sorted(self.decisions.items())
            if item_id not in self.stale_ids and item_id in self.by_id
        }


def save_decisions(path, digest, records, items=None):
    payload = {"schema": 2 if items else 1, "source_sha256": digest, "pages": records}
    if items:
        payload["items"] = items
        payload["verified"] = False
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)


def show_review(parent, folder, on_save, on_retry=None):
    from .review_tools import EquationPanel, read_photo
    from PIL import ImageTk
    from pypdf import PdfReader
    import pypdfium2 as pdfium
    from .localvault_utils import compute_content_hash
    from .source_evidence import crop_page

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
    queue_log = ReviewDecisionLog(build_review_queue(report))
    window = tk.Toplevel(parent)
    window.title("Review notebook")
    window.geometry("1160x780")
    window.minsize(820, 540)
    window.columnconfigure((0, 1), weight=1, uniform="panes")
    window.rowconfigure(2, weight=1)
    top = ttk.Frame(window)
    top.grid(row=0, columnspan=2, sticky="ew", padx=8, pady=6)
    current = tk.StringVar(window, numbers[0])
    selected = ttk.Combobox(top, values=numbers, textvariable=current, state="readonly", width=6)
    ttk.Label(top, text="Source page").pack(side="left", padx=4)
    selected.pack(side="left")
    flags = tk.StringVar(window)
    ttk.Label(window, textvariable=flags, wraplength=1080).grid(row=1, columnspan=2, sticky="w", padx=10)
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

    # Queue tab: detected issues with source crop preview, filters/counts, undo, and bulk actions.
    queue_tab = ttk.Frame(tabs, padding=6)
    tabs.add(queue_tab, text="Queue")
    queue_tab.columnconfigure(0, weight=1)
    queue_tab.rowconfigure(3, weight=1)
    ttk.Label(queue_tab, text=UNVERIFIED_NOTICE, wraplength=480).grid(row=0, sticky="w", pady=(0, 3))
    queue_counts = tk.StringVar(window)
    ttk.Label(queue_tab, textvariable=queue_counts, wraplength=480).grid(row=1, sticky="w", pady=(0, 4))
    filter_bar = ttk.Frame(queue_tab)
    filter_bar.grid(row=2, sticky="ew", pady=(0, 4))
    q_scope = tk.StringVar(window, "document")
    q_kind = tk.StringVar(window, "all")
    q_state = tk.StringVar(window, "all")
    ttk.Label(filter_bar, text="Scope").pack(side="left")
    scope_box = ttk.Combobox(filter_bar, textvariable=q_scope, values=("document", "page"), width=9, state="readonly")
    scope_box.pack(side="left", padx=(2, 6))
    ttk.Label(filter_bar, text="Kind").pack(side="left")
    kind_box = ttk.Combobox(filter_bar, textvariable=q_kind, values=("all", "equation", "figure", "flag"), width=9, state="readonly")
    kind_box.pack(side="left", padx=(2, 6))
    ttk.Label(filter_bar, text="State").pack(side="left")
    state_box = ttk.Combobox(
        filter_bar, textvariable=q_state,
        values=("all", "unresolved", "decided", "has_suggestion", "no_suggestion", "stale"),
        width=13, state="readonly",
    )
    state_box.pack(side="left", padx=(2, 4))
    queue_list = tk.Listbox(queue_tab, height=7, exportselection=False)
    queue_list.grid(row=3, sticky="nsew")
    queue_crop = ttk.Label(queue_tab, anchor="center", text="Select an item to preview source crop.")
    queue_crop.grid(row=4, sticky="ew", pady=4)
    queue_edit = tk.Text(queue_tab, height=4, wrap="word", undo=True)
    queue_edit.grid(row=5, sticky="ew", pady=(0, 4))
    q_actions = ttk.Frame(queue_tab)
    q_actions.grid(row=6, sticky="ew", pady=(0, 3))
    q_bulk = ttk.Frame(queue_tab)
    q_bulk.grid(row=7, sticky="ew")
    queue_msg = tk.StringVar(window)
    ttk.Label(queue_tab, textvariable=queue_msg, wraplength=480).grid(row=8, sticky="w", pady=(3, 0))
    visible_queue = []

    def refresh_queue(keep_id=None):
        nonlocal visible_queue
        c = queue_log.counts()
        queue_counts.set(
            f"Total: {c['total']} | Unresolved: {c['unresolved']} | "
            f"Accepted: {c['accepted_suggestion']} | Edited: {c['edited']} | "
            f"Ignored: {c['ignored_warning']} | Source clip: {c['keep_source_clip']} | "
            f"Source-confirmed: {c['manual_source_confirmed']} | Stale: {c['stale']} | Verified: 0"
        )
        visible_queue = queue_log.filter_items(
            scope=q_scope.get(), page=int(current.get()), kind=q_kind.get(), state=q_state.get()
        )
        queue_list.delete(0, "end")
        select_idx = 0
        for idx, it in enumerate(visible_queue):
            iid = it["item_id"]
            dec = queue_log.decisions.get(iid)
            st = "STALE" if iid in queue_log.stale_ids else (dec["decision_state"] if dec else "unresolved")
            sug = "sug" if it.get("suggestion") else "no-sug"
            queue_list.insert("end", f"p{it['page']} [{it['kind']}] {iid} ({sug}) — {st}")
            if keep_id and iid == keep_id:
                select_idx = idx
        if visible_queue:
            queue_list.selection_clear(0, "end")
            queue_list.selection_set(select_idx)
            show_queue_item()
        else:
            queue_crop.configure(image="", text="No items match current filter.")
            queue_edit.delete("1.0", "end")

    def selected_queue_item():
        sel = queue_list.curselection()
        if not sel or sel[0] >= len(visible_queue):
            return None
        return visible_queue[sel[0]]

    def show_queue_item(_event=None):
        it = selected_queue_item()
        queue_edit.delete("1.0", "end")
        if it is None:
            queue_crop.configure(image="", text="Select an item to preview source crop.")
            return
        dec = None if it["item_id"] in queue_log.stale_ids else queue_log.decisions.get(it["item_id"])
        text = ((dec.get("replacement") or dec.get("suggestion") or it.get("suggestion") or it.get("original_expr") or "")
                if dec else (it.get("suggestion") or it.get("original_expr") or ""))
        queue_edit.insert("1.0", str(text))
        box = it.get("source_bbox")
        if box:
            try:
                with pdfium.PdfDocument(source) as doc, closing(doc[it["page"] - 1]) as page, \
                        crop_page(page, box, limit=600_000, dpi=220) as im:
                    im.thumbnail((420, 120))
                    queue_crop.photo = ImageTk.PhotoImage(im, master=window)
                    queue_crop.configure(image=queue_crop.photo, text="")
            except (OSError, ValueError, RuntimeError) as exc:
                queue_crop.configure(image="", text=f"Crop unavailable: {exc}")
        else:
            queue_crop.configure(image="", text="No bounding box recorded — inspect original page on left.")
        original = f"Original expression: {it['original_expr']}\n" if it.get("original_expr") else ""
        queue_msg.set(original + it["message"][:220] + ("" if it.get("suggestion") else " (No suggestion available.)"))

    def q_apply(action):
        nonlocal dirty
        it = selected_queue_item()
        if it is None:
            queue_msg.set("Select a queue item first.")
            return
        try:
            repl = queue_edit.get("1.0", "end-1c") if action == "edit" else None
            queue_log.apply_single(it["item_id"], action, replacement=repl)
        except ValueError as exc:
            messagebox.showerror("Queue action", str(exc), parent=window)
            return
        dirty = True
        queue_msg.set(f"Applied {action} to {it['item_id']} (NOT marked verified).")
        refresh_queue(keep_id=it["item_id"])

    def q_bulk_apply(action):
        nonlocal dirty
        scope = q_scope.get()
        page_num = int(current.get())
        filtered_ids = [it["item_id"] for it in visible_queue]
        preview = queue_log.preview_bulk(action, scope=scope, page=page_num, filtered_ids=filtered_ids)
        if preview["apply_count"] == 0:
            messagebox.showinfo(
                "Bulk review",
                f"No eligible items to update (skipped {preview['skipped_no_suggestion']} without suggestion).",
                parent=window,
            )
            return
        summary = (
            f"Action: {action}\n"
            f"Scope: {scope}" + (f" (page {page_num})" if scope == "page" else " (all filtered pages)") + "\n"
            f"Items to update: {preview['apply_count']}\n"
            f"Skipped (no suggestion): {preview['skipped_no_suggestion']}\n"
            f"Already decided (will overwrite): {preview['overwrite_count']}\n"
            + (f"No bbox (will hold original page): {preview['fallback_no_bbox_count']}\n"
               if action == "keep_source_clip" else "")
            + "\nAccepted, ignored, and source-clip items are NOT marked verified. Proceed?"
        )
        if not messagebox.askyesno("Confirm bulk review", summary, parent=window):
            return
        queue_log.apply_bulk(action, scope=scope, page=page_num, filtered_ids=filtered_ids)
        dirty = True
        queue_msg.set(f"Bulk {action}: updated {preview['apply_count']} item(s). Undo available. NOT verified.")
        refresh_queue()

    def q_undo():
        nonlocal dirty
        restored = queue_log.undo()
        if restored:
            dirty = True
            queue_msg.set(f"Undid last change ({restored} item(s) restored).")
            refresh_queue()
        else:
            queue_msg.set("Nothing to undo.")

    def q_next():
        if not visible_queue:
            refresh_queue()
            return
        sel = queue_list.curselection()
        start = sel[0] if sel else -1
        for offset in range(1, len(visible_queue) + 1):
            idx = (start + offset) % len(visible_queue)
            if visible_queue[idx]["item_id"] not in queue_log.export_items():
                queue_list.selection_clear(0, "end")
                queue_list.selection_set(idx)
                queue_list.see(idx)
                show_queue_item()
                return
        queue_msg.set("No unresolved items in the current filter.")

    def q_load_file():
        path = filedialog.askopenfilename(parent=window, title="Load existing decisions JSON",
                                          initialdir=str(folder.parent), filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            messagebox.showerror("Load decisions", str(exc), parent=window)
            return
        if not isinstance(data,dict) or data.get("source_sha256") != digest:
            messagebox.showerror("Load decisions", "Decisions file belongs to a different source PDF.", parent=window)
            return
        try:
            queue_log.load_existing(data.get("items", {}))
        except ValueError as exc:
            messagebox.showerror("Load decisions", str(exc), parent=window)
            return
        stale_count = len(queue_log.stale_ids)
        if stale_count:
            messagebox.showwarning(
                "Stale decisions detected",
                f"{stale_count} loaded decision(s) no longer match current draft hashes/anchors "
                "and will NOT be exported until reviewed again.",
                parent=window,
            )
        refresh_queue()

    for label, action in (
        ("Accept sug", "accept_suggestion"),
        ("Save edit", "edit"),
        ("Ignore", "ignore_warning"),
        ("Source clip", "keep_source_clip"),
        ("Source-confirm", "source_confirm"),
    ):
        ttk.Button(q_actions, text=label, command=lambda a=action: q_apply(a)).pack(side="left", padx=2)
    ttk.Button(q_actions, text="Next", command=q_next).pack(side="left", padx=2)
    for label, action in (
        ("Bulk accept sug", "accept_suggestion"),
        ("Bulk ignore", "ignore_warning"),
        ("Bulk source clip", "keep_source_clip"),
    ):
        ttk.Button(q_bulk, text=label, command=lambda a=action: q_bulk_apply(a)).pack(side="left", padx=2)
    ttk.Button(q_bulk, text="Undo", command=q_undo).pack(side="left", padx=2)
    ttk.Button(q_bulk, text="Load…", command=q_load_file).pack(side="right", padx=2)

    for combo in (scope_box, kind_box, state_box):
        combo.bind("<<ComboboxSelected>>", lambda _e: refresh_queue())
    queue_list.bind("<<ListboxSelect>>", show_queue_item)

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
        refresh_queue()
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
        exported_items = queue_log.export_items()
        if not records and not exported_items:
            messagebox.showinfo("Review", "Choose a decision for at least one page or queue item.", parent=window)
            return
        path = filedialog.asksaveasfilename(parent=window, title="Save new review file", defaultextension=".json",
                                            initialdir=str(folder.parent), initialfile="decisions.json",
                                            filetypes=[("JSON", "*.json")], confirmoverwrite=False)
        if path:
            try:
                save_decisions(path, digest, records, items=exported_items or None)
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
    if queue_log.items:
        tabs.select(3)
    return window
