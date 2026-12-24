"""Page extraction and outline context without vault indexing."""
from . import localvault_console as console
from .localvault_utils import atomic_write_json, safe_load_json_cache


def notebook_page_chunks(file_path, rows, destination, number):
    # Only the opening and closing excerpts are used by the outline prompt.
    text = "\n\n".join(("## " if r["kind"] == "heading" else "") + r["value"] for r in rows)
    records = [{"text": text}] if text else []
    atomic_write_json(destination, {"page": number, "version": "outline-1", "chunks": records})
    return records


def extract_notebook_pages(file_path, doc, numbers, cache, client, *, verify=False, layout_aware=False,
                           view="tiled", preset="current"):
    """Phase 1 for a selected notebook. Partial runs never replace vault-wide PDF caches."""
    from contextlib import closing, ExitStack
    from . import localvault_notebook_vision as vision

    previous = {}
    pages = {}
    for index, n in enumerate(numbers):
        if index and numbers[index-1] != n-1:
            previous = {}
        following = n+1 if index+1 < len(numbers) and numbers[index+1] == n+1 else None
        key = vision.page_key(n, previous, following, verify, layout_aware, view, preset)
        path = cache / "pages" / f"{n}-{key}.json"
        entry = safe_load_json_cache(path, "notebook_page")
        print(console.info(f"Phase 1 · source page {n} ({index+1}/{len(numbers)})"), flush=True)
        if not entry or not entry.get("rows") or not entry.get("draft"):
            entry = {"page": n, "warnings": [], "context": [previous.get("page"), following]}
            with ExitStack() as stack:
                page = stack.enter_context(closing(doc[n-1]))
                image = stack.enter_context(vision.render(page))
                preview = None
                if following:
                    neighbor = stack.enter_context(closing(doc[following-1]))
                    preview = stack.enter_context(vision.render(neighbor, edge=1152))
                draft = vision.transcribe(image, client, n, entry, previous, preview,
                                           layout_aware=layout_aware, view=view, preset=preset)
                entry["draft"] = draft
                entry["rows"] = (vision.verify_page(image, client, n, entry, draft, fast=verify == "fast")
                                 if verify else draft)
            atomic_write_json(path, entry)
        else:
            print(console.ok(f"Reused source page {n}"))
        # Keep first-pass context stable when verification is enabled later.
        draft = entry["draft"]
        titles = [r["value"] for r in draft if r["kind"] == "heading"]
        previous = {"page": n, "heading": (titles[-1] if titles else previous.get("heading", ""))[:180],
                    "ending": "\n".join(r["value"] for r in draft[-10:])[-2000:]}
        entry["chunks"] = notebook_page_chunks(file_path, entry["rows"], cache / "chunks" / path.name, n)
        pages[n] = entry
    return pages
