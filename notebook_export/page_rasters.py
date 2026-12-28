"""Bounded cache of exact RGB inputs to notebook analysis, never of review results."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import sys
import zlib

import PIL
from PIL import Image
import pypdfium2 as pdfium

from . import config
from .localvault_utils import compute_content_hash


# Largest supported raster is the 3328-pixel snapshot. Reject oversized
# entries before decoding. No pickles, PDF objects, paths or TeX in storage.
MAX_BYTES = 256 * 1024 * 1024
MAX_RECORD = 12 * 1024 * 1024
MAX_PIXELS = 3328**2


def renderer_id():
    """Scope reuse to the tested runtime and installed font environment."""
    if sys.platform != "win32":
        return None
    import pypdfium2_raw
    import winreg

    files = [Path(__file__), Path(pypdfium2_raw.__file__).with_name("pdfium.dll")]
    files.extend(
        Path(__file__).with_name(name + ".py")
        for name in ("localvault_figures", "localvault_notebook_vision", "source_evidence")
    )
    hashes = [compute_content_hash(path) for path in files]
    if not all(hashes):
        return None
    fonts = []
    for directory in (
        Path(os.environ["WINDIR"]) / "Fonts",
        Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts",
    ):
        if directory.exists():
            for f in sorted(directory.iterdir()):
                stat = f.stat()
                fonts.append((str(f), stat.st_size, stat.st_mtime_ns))
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                fonts.append(winreg.QueryInfoKey(key))
        except FileNotFoundError:
            fonts.append(None)
    info = [
        hashes,
        str(pdfium.PDFIUM_INFO),
        str(pdfium.PYPDFIUM_INFO),
        PIL.__version__,
        sys.version,
        sys.getwindowsversion().build,
        fonts,
    ]
    return hashlib.sha256(json.dumps(info).encode()).hexdigest()


def pack(image):
    if image.mode != "RGB" or image.width * image.height > MAX_PIXELS:
        return None
    rotation, digital = image.info.get("notebook_page", (0, 2))
    return struct.pack(">IIBB", *image.size, rotation // 90, int(digital)) + zlib.compress(image.tobytes(), 1)


def unpack(data):
    w, h, quarter_turns, digital = struct.unpack(">IIBB", data[:10])
    if not 0 < w * h <= MAX_PIXELS or quarter_turns > 3 or digital > 2:
        raise ValueError("Invalid raster dimensions")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(data[10:], 3 * w * h + 1)
    if not decoder.eof or decoder.unused_data or len(raw) != 3 * w * h:
        raise ValueError("Incomplete or oversized raster")
    image = Image.frombytes("RGB", (w, h), raw)
    if digital != 2:
        image.info["notebook_page"] = (90 * quarter_turns, bool(digital))
    return image


def produce(doc, n, kind):
    if kind == "figure":
        from .localvault_figures import _render_pdf_page_image

        return _render_pdf_page_image(doc, n, dpi=200, classify=True)
    with closing(doc[n - 1]) as page:
        if kind == "coverage":
            from .source_evidence import crop_page

            return crop_page(page, [0, 0, 1000, 1000], limit=1_440_000, dpi=150)
        if kind == "snapshot":
            from .localvault_notebook_vision import render

            return render(page, edge=3328)
    raise ValueError("Unknown page raster")


def _start_worker(source, digest):
    # PDFium is not thread-safe. Each spawned process owns one independent
    # read-only document and never receives a page pointer from the parent.
    global _document
    stream = open(source, "rb")
    actual = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        actual.update(chunk)
    if actual.hexdigest() != digest:
        stream.close()
        raise ValueError("Source changed during raster preparation")
    stream.seek(0)
    _document = pdfium.PdfDocument(stream, autoclose=True)
    _document.init_forms()


def _render(n, kind):
    with produce(_document, n, kind) as image:
        return pack(image)


class RasterCache:
    """One local DB shared across exports. Keep unverified writes in staging."""

    def __init__(self, db, staging, source_hash, runtime):
        self.db = db
        self.staging = staging
        self.prefix = source_hash + ":" + runtime
        self.pending = []
        self.used = set()
        self.staged_bytes = 0
        self.pool = None
        self.futures = {}

    @classmethod
    def open(cls, root, staging, source_hash, doc, stack):
        if not source_hash or doc is None or doc.get_formtype():
            return None
        try:
            runtime = renderer_id()
            if not runtime:
                return None
            root.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(root / "notebook-rgb.sqlite3", timeout=0.1)
            stack.callback(db.close)
            size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={MAX_BYTES // size}")
            db.execute(
                "CREATE TABLE IF NOT EXISTS rgb (id TEXT PRIMARY KEY, digest BLOB, pixels BLOB, used INTEGER)"
            )
            return cls(db, staging, source_hash, runtime)
        except (KeyError, OSError, sqlite3.Error):
            return None

    def prefetch(self, stack, source, pages, accuracy, page_images):
        """CLI only. Keep at most two pages ahead and never spawn on a warm run."""
        if len(pages) < 4 or (os.cpu_count() or 1) < 4:
            return
        self.jobs = {}
        try:
            for n, entry in pages.items():
                if "raw_markdown" not in entry:
                    continue
                kinds = [] if accuracy == "fast-unverified" else ["coverage" if accuracy == "fast" else "snapshot"]
                if "![" in entry["raw_markdown"] and not (accuracy in ("fast", "fast-unverified") and n in (page_images or {})):
                    kinds.append("figure")
                for kind in kinds:
                    config.check_cancelled()
                    key = self.key(n, kind)
                    if not self.db.execute("SELECT 1 FROM rgb WHERE id=?", (key,)).fetchone():
                        self.jobs.setdefault(n, []).append(kind)
            if len(self.jobs) < 3:
                return
            from concurrent.futures import ProcessPoolExecutor
            import multiprocessing

            self.pool = ProcessPoolExecutor(
                3 if (os.cpu_count() or 1) >= 8 else 2,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_start_worker,
                initargs=source,
            )
            stack.callback(self.stop)
            self.order = iter(pages)
            self.window = []
        except (OSError, RuntimeError, sqlite3.Error):
            self.pool = None

    def advance(self):
        if self.pool is None:
            return
        if self.window:
            old = self.window.pop(0)
            for kind in self.jobs.get(old, ()):
                unused = self.futures.pop((old, kind), None)
                if unused:
                    unused.cancel()
        while len(self.window) < 3:
            page = next(self.order, None)
            if page is None:
                break
            self.window.append(page)
            for kind in self.jobs.get(page, ()):
                try:
                    self.futures[page, kind] = self.pool.submit(_render, page, kind)
                except (OSError, RuntimeError):
                    self.stop()
                    return

    def stop(self):
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.pool = None
            self.futures.clear()

    def key(self, n, kind):
        return hashlib.sha256(f"{self.prefix}:{n}:{kind}".encode()).hexdigest()

    def read(self, key):
        try:
            row = self.db.execute(
                "SELECT digest, pixels FROM rgb WHERE id=? AND length(pixels)<=?", (key, MAX_RECORD)
            ).fetchone()
            if row and isinstance(row[1], bytes) and hashlib.sha256(key.encode() + row[1]).digest() == row[0]:
                image = unpack(row[1])
                self.used.add(key)
                return image
        except (sqlite3.Error, ValueError, struct.error, zlib.error):
            pass
        return None

    def image(self, doc, n, kind):
        config.check_cancelled()
        key = self.key(n, kind)
        hit = self.read(key)
        if hit is not None:
            return hit
        future = self.futures.pop((n, kind), None)
        data = None
        if future is not None:
            try:
                data = future.result()
            except Exception:
                # Worker failure is recoverable. Retry synchronously so a
                # genuine rendering failure still reaches the caller.
                self.stop()
            config.check_cancelled()
        image = unpack(data) if data else produce(doc, n, kind)
        if self.staged_bytes >= MAX_BYTES:
            return image
        try:
            data = data or pack(image)
            if data and len(data) <= MAX_RECORD and self.staged_bytes + len(data) <= MAX_BYTES:
                self.staged_bytes += len(data)
                path = self.staging / key
                with path.open("xb") as out:
                    out.write(data)
                self.pending.append((key, hashlib.sha256(key.encode() + data).digest(), path))
        except OSError:
            pass
        return image

    def commit(self):
        """Only after the source has passed the final digest check."""
        try:
            with self.db:
                self.db.executemany(
                    "UPDATE rgb SET used=strftime('%s','now') WHERE id=?", [(k,) for k in self.used]
                )
                total = self.db.execute("SELECT coalesce(sum(length(pixels)),0) FROM rgb").fetchone()[0]
                for key, digest, path in self.pending:
                    config.check_cancelled()
                    data = path.read_bytes()
                    if hashlib.sha256(key.encode() + data).digest() != digest:
                        continue
                    # Leave room for indices and allocation overhead.
                    while total + len(data) > MAX_BYTES * 0.9:
                        oldest = self.db.execute(
                            "SELECT id,length(pixels) FROM rgb ORDER BY used,rowid LIMIT 1"
                        ).fetchone()
                        if not oldest:
                            break
                        self.db.execute("DELETE FROM rgb WHERE id=?", (oldest[0],))
                        total -= oldest[1]
                    self.db.execute(
                        "INSERT OR REPLACE INTO rgb VALUES (?,?,?,strftime('%s','now'))", (key, digest, data)
                    )
                    total += len(data)
        except (OSError, sqlite3.Error):
            pass
