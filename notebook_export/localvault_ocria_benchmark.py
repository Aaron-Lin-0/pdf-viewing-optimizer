"""OCRia provider, checkpoints and managed server recovery."""
from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import hashlib
import json
import re
import socket
import subprocess
import threading
import tempfile
from pathlib import Path
import time
from typing import Optional

import requests
from PIL import Image

from . import config
from . import localvault_console as console
from .localvault_utils import safe_load_json_cache

from .localvault_notebook_vision import image_part
from .localvault_utils import atomic_write_json, atomic_write_text, compute_content_hash

MATH = re.compile(
    r"(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<!\\)\$([^$\n]+?)(?<!\\)\$"
    r"|(?<!\\)\\\[(.+?)(?<!\\)\\\]|(?<!\\)\\\((.+?)(?<!\\)\\\)", re.S)


def math_value(match):
    return next(part for part in match.groups() if part is not None)


def display_math(match):
    return match[1] is not None or match[3] is not None

_LV_FIGURE_COMMENT_RE = re.compile(r"<!--\s*lv-figure\s*:.*?-->", re.I | re.S)
# https://huggingface.co/prithivMLmods/OCRia-1-GGUF
FILES = {
    "OCRia-1.Q6_K.gguf": "8c824c67d95ddb900623e6dc10c0d8a2b4f066debb21e28ae43cec62008224ad",
    "OCRia-1.mmproj-bf16.gguf": "7e0e6971dad31b7204824ea006ad82f7c7549ad42f1a236ca189880b3bfc0bc7",
}


def _legacy_rows_from_markdown(markdown):
    """Pre-repair row extraction (emitted math inside image alt text).

    Used strictly for read-only recognition of older legitimate review bundles
    so legacy artifacts can be migrated explicitly without accepting tampered rows.
    """
    rows = []
    fenced = re.fullmatch(r"\s*\x60{3}markdown\s*\n(.*?)\n\x60{3}\s*", markdown, re.S | re.I)
    if fenced:
        markdown = fenced[1]
    markdown = _LV_FIGURE_COMMENT_RE.sub("", markdown)
    markdown = re.sub(r"\(\$([A-Za-z](?:_[A-Za-z0-9])?)\$\)", r"(\1)", markdown)
    markdown = re.sub(r"</?(?:u|mark|strong|em|b|i)\b[^>]*>|<hr\s*/?>", "", markdown, flags=re.I)

    def labels(text):
        for line in text.splitlines():
            line = re.sub(r"^\s*(?:#{1,6}|[-*+])\s+", "", line)
            line = line.replace("**", "").strip()
            if line and not line.startswith(chr(96) * 3):
                rows.append({"kind": "text", "value": line})

    pos = 0
    for match in MATH.finditer(markdown):
        labels(markdown[pos:match.start()])
        rows.append({"kind": "math", "value": math_value(match).strip()})
        pos = match.end()
    labels(markdown[pos:])
    return rows


def figure_metadata_warnings(markdown, page=None):
    """Return non-blocking warnings for malformed optional `lv-figure` metadata.

    Never raises or blocks valid page text; keeps source evidence intact.
    """
    from math import isfinite

    warnings = []
    prefix = f"Page {page}: " if page is not None else ""
    for match in _LV_FIGURE_COMMENT_RE.finditer(markdown or ""):
        body = match.group(0)
        colon = body.find(":")
        end = body.rfind("-->")
        raw_json = body[colon + 1:end].strip() if colon != -1 and end != -1 else ""
        try:
            data = json.loads(raw_json)
            if not isinstance(data, dict):
                raise ValueError("expected JSON object")
        except ValueError as exc:
            warnings.append(f"{prefix}malformed optional figure metadata JSON ({exc}); treating figure as uncertain.")
            continue
        if "confidence" in data:
            raw_conf = data["confidence"]
            if type(raw_conf) not in (int, float) or not isfinite(raw_conf) or not (0.0 <= raw_conf <= 1.0):
                warnings.append(
                    f"{prefix}malformed optional figure confidence ({raw_conf!r}); treating as unknown and uncertain."
                )
    return warnings


def rows_from_markdown(markdown):
    rows = []
    fenced = re.fullmatch(r"\s*\x60{3}markdown\s*\n(.*?)\n\x60{3}\s*", markdown, re.S | re.I)
    if fenced:
        markdown = fenced[1]
    markdown = _LV_FIGURE_COMMENT_RE.sub("", markdown)
    # Keep a parenthesized variable in its caption instead of splitting the
    # label into three unrelated blocks. Equations remain separate.
    markdown = re.sub(r"\(\$([A-Za-z](?:_[A-Za-z0-9])?)\$\)", r"(\1)", markdown)
    markdown = re.sub(r"</?(?:u|mark|strong|em|b|i)\b[^>]*>|<hr\s*/?>", "", markdown, flags=re.I)

    def labels(text):
        for line in text.splitlines():
            line = re.sub(r"^\s*(?:#{1,6}|[-*+])\s+", "", line)
            line = line.replace("**", "").strip()
            if line and not line.startswith(chr(96)*3):
                rows.append({"kind": "text", "value": line})

    _image_re = re.compile(r"!\[(?:\\.|[^\]\n])*\](?:\([^)\n]*\))?")
    image_spans = [(m.start(), m.end()) for m in _image_re.finditer(markdown)]

    def _in_image(pos_start, pos_end):
        return any(a <= pos_start and pos_end <= b for a, b in image_spans)

    pos = 0
    for match in MATH.finditer(markdown):
        if _in_image(match.start(), match.end()):
            continue
        labels(markdown[pos:match.start()])
        rows.append({"kind": "math", "value": math_value(match).strip()})
        pos = match.end()
    labels(markdown[pos:])
    return rows


def summarize(result):
    math = [e for e in result["evidence"] if e["label"][5:7] == "M "]
    hits = sum(e["status"] in ("match", "variant") for e in math)
    clean = result["clean_hits"]
    return (f"clean {clean}/{result['checks']}, strict {result['strict_hits']}, "
            f"math {hits}/{len(math)}, labels {clean-hits}/{result['checks']-len(math)}")


class OCRiaServerStartupError(RuntimeError):
    pass


@contextmanager
def server(models, folder, session, executable, *, image_limit=16384, mtp4_pair=False, slots=1, mtp=0, alias="ocria"):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    cmd = [str(executable), "-m", str(models[0]), "--mmproj", str(models[1]),
           "--host", "127.0.0.1", "--port", str(port), "--alias", alias,
           "--jinja", "-c", "32768", "-fa", "on", "-np", "1", "-ngl", "99",
           "--image-max-tokens", str(image_limit), "--no-context-shift"]
    if alias == "review":
        if slots != 1 or mtp or mtp4_pair:
            raise ValueError("The independent reviewer requires one slot with MTP disabled.")
        cmd[cmd.index("-c")+1] = "8192"
    if mtp4_pair:   # Maintain the historical benchmark entry point.
        slots, mtp = 2, 4
    if slots not in (1, 2) or not 0 <= mtp <= 8:
        raise ValueError("OCRia supports one or two slots and 0-8 MTP draft tokens")
    if slots == 2:
        cmd[cmd.index("-c") + 1] = "49152"
        cmd[cmd.index("-np") + 1] = "2"
        cmd.append("--cont-batching")
    if mtp:
        cmd.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", str(mtp)])
    folder.mkdir(exist_ok=True, parents=True)
    atomic_write_json(folder / "command.json", cmd)
    log_path = folder / "server.log"
    print(console.info(f"Loading {alias if alias != 'ocria' else 'OCRia'}: {slots} slot(s), MTP {mtp}, log: {log_path}"), flush=True)
    with log_path.open("wb") as log:
        try:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
        except OSError as exc:
            raise OCRiaServerStartupError(f"Could not launch {executable}: {exc}") from exc
        try:
            for attempt in range(180):
                config.check_cancelled()
                if proc.poll() is not None:
                    raise OCRiaServerStartupError(f"OCRia startup exited with code {proc.returncode}. See {log_path}")
                try:
                    ready = session.get(url + "/health", timeout=2, allow_redirects=False).status_code == 200
                except requests.RequestException:
                    ready = False
                if ready:
                    print(console.ok(f"{alias if alias != 'ocria' else 'OCRia'} model ready ({slots} slot(s), MTP {mtp})"), flush=True)
                    yield url + "/v1/chat/completions"
                    return
                if attempt and attempt % 10 == 0:
                    print(console.info(f"OCRia still loading (health check {attempt}/180); see {log_path}"), flush=True)
                time.sleep(1)
            raise OCRiaServerStartupError(f"OCRia server startup timed out. See {log_path}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


RETRY_SETTINGS = dict(temperature=0.2, top_p=0.95, top_k=20, presence_penalty=1.0, max_tokens=8192)


def loop_prefix(raw):
    """Return only the prefix before a runaway tail. Leave normal repeated rows intact."""
    blocks = re.split(r"\n\s*\n", raw.strip())
    if len(blocks) < 8:
        return None
    # A token limit can cut off the very last copy.
    end = len(blocks)
    if blocks[-1] != blocks[-2] and blocks[-2].startswith(blocks[-1]):
        end -= 1
    start = end-1
    while start and blocks[start-1] == blocks[end-1]:
        start -= 1
    if end-start >= 8 and not blocks[start].startswith(("<", "|")):
        return "\n\n".join(blocks[:start])
    return None


def completion_problem(raw, *, region=False):
    """Strong stop-time evidence only. Never diagnose math from a page boundary."""
    body = raw.strip()
    if re.match(r"^\x60{3}markdown\b", body, re.I):
        lines = body.splitlines()
        if len(lines) < 2 or lines[-1].strip() != chr(96)*3:
            return "Unclosed Markdown response"
        body = "\n".join(lines[1:-1]).strip()
    if not body or (region and body == "NO_CONTENT_HERE"):
        return "No transcription returned"
    if len(re.findall(r"<table\b", body, re.I)) > len(re.findall(r"</table\s*>", body, re.I)):
        return "Unclosed OCR table"
    # Detect unclosed display/inline math delimiters (skip single '$' to avoid currency false flags).
    stripped_comments = re.sub(r"<!--.*?-->", " ", body, flags=re.S)
    no_code = re.sub(r"```.*?```", " ", stripped_comments, flags=re.S)
    if len(re.findall(r"(?<!\\)\$\$", no_code)) % 2 == 1:
        return "Unclosed display math delimiter"
    if no_code.count(r"\[") != no_code.count(r"\]") or no_code.count(r"\(") != no_code.count(r"\)"):
        return "Unclosed math delimiter"
    begins = re.findall(r"(?<!\\)\\begin\{([A-Za-z*]+)\}", no_code)
    ends = re.findall(r"(?<!\\)\\end\{([A-Za-z*]+)\}", no_code)
    if len(begins) > len(ends):
        return "Unclosed LaTeX environment"
    if re.search(r"(?:\\q{1,2}uad\s*){16}(?:\\\w*)?$", body):
        return "Runaway TeX spacing at the end of the response"
    if loop_prefix(body) is not None:
        return "Looping response"
    # Consecutive lines need not have blank separators. Detect a long tail
    # including a repeated multi-line cycle, without trimming a single line.
    tail = [s.strip() for s in body.splitlines() if s.strip()][-32:]
    for width in range(1, 5):
        unit = tail[-width:]
        if (len(tail) >= 8*width and tail[-8*width:] == unit*8
                and sum(map(len, unit)) >= 12 and not any(s.startswith(("|","<")) for s in unit)):
            return "Looping response"
    return None


def _archive_attempt(folder):
    """Never mix a stale raw draft with a new, possibly malformed reply."""
    files = [folder/name for name in ("raw.md","response.json") if (folder/name).exists()]
    if files:
        archive = Path(tempfile.mkdtemp(dir=folder, prefix="previous-"))
        for path in files:
            path.rename(archive/path.name)


class OCRiaTruncated(ValueError):
    pass


def transcribe(session, url, image, prompt, cache, *, sampling=None):
    payload = {"model": "ocria", "temperature": 0, "max_tokens": 24576,
               "chat_template_kwargs": {"enable_thinking": False},
               "messages": [{"role": "system", "content": prompt},
                            {"role": "user", "content": [image_part(image)]}]}
    if sampling:
        payload.update(sampling)
    start = time.monotonic()
    response = session.post(url, json=payload, timeout=(10, 900), allow_redirects=False)
    elapsed = round(time.monotonic()-start, 2)
    response.raise_for_status()
    _archive_attempt(cache)
    data = response.json()
    atomic_write_json(cache / "response.json", data)
    try:
        choice = data["choices"][0]
        raw = choice["message"]["content"] or ""
        finish = choice["finish_reason"]
        if not isinstance(raw, str):
            raise TypeError("content is not text")
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("OCRia returned an invalid completion; see response.json") from exc
    atomic_write_text(cache / "raw.md", raw, newline="")
    if finish == "length":
        raise OCRiaTruncated("Transcription reached the output/context limit")
    if finish != "stop":
        raise ValueError(f"Incomplete transcription ({finish})")
    problem = completion_problem(raw)
    if problem:
        raise OCRiaTruncated(problem)
    rows = rows_from_markdown(raw)
    if not rows:
        raise ValueError("Empty transcription")
    return rows, data.get("usage", {}), elapsed


def prior_failure(folder):
    """A previous interrupted notebook may already have spent the entire greedy budget."""
    if (folder/"page.json").exists() or not (folder/"raw.md").is_file():
        return False
    try:
        choice = json.loads((folder/"response.json").read_text(encoding="utf-8"))["choices"][0]
        raw = (folder/"raw.md").read_text(encoding="utf-8")
        return (choice["message"]["content"].replace("\r\n", "\n") == raw
                and (choice["finish_reason"] == "length" or completion_problem(raw) is not None))
    except (OSError, KeyError, IndexError, TypeError, ValueError, AttributeError):
        return False


def page_result(session, url, image, prompt, folder, n, *, max_tokens=24576, defer_truncation=False):
    start = time.monotonic()
    warnings = []
    selected = folder
    try:
        if prior_failure(folder):
            if defer_truncation:
                raise OCRiaTruncated("Saved parallel attempt was truncated or looping")
            raise ValueError("Saved first attempt was truncated or looping")
        if max_tokens == 24576:
            rows, usage, _ = transcribe(session, url, image, prompt, folder)
        else:
            rows, usage, _ = transcribe(session, url, image, prompt, folder, sampling={"max_tokens": max_tokens})
    except ValueError as exc:
        if defer_truncation and isinstance(exc, OCRiaTruncated):
            raise
        warnings.append(f"Page {n}: {exc}. Retried with anti-loop sampling.")
        print(console.warn(warnings[-1]), flush=True)
        config.check_cancelled()
        selected = folder / "retry"
        selected.mkdir(exist_ok=True)
        try:
            rows, usage, _ = transcribe(session, url, image, prompt, selected, sampling=RETRY_SETTINGS)
        except ValueError as retry_error:
            # Preserve both unedited attempts. Never mark a partial result as a cache hit.
            warnings.append(f"Page {n}: retry failed ({retry_error}). Incomplete, see original page.")
            print(console.warn(warnings[-1]), flush=True)
            raw = next((path.read_bytes().decode("utf8") for path in
                        (folder/"raw.md", selected/"raw.md") if path.is_file()), "")
            return {"rows":rows_from_markdown(raw), "page":n, "warnings":warnings, "pixels":image.size,
                    "request_seconds":round(time.monotonic()-start, 2), "retried":True,
                    "incomplete":True, "raw_markdown":raw}
    if (selected / "raw.md").is_file():
        try:
            raw_text = (selected / "raw.md").read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            raw_text = ""
        if raw_text:
            for fw in figure_metadata_warnings(raw_text, n):
                if fw not in warnings:
                    warnings.append(fw)
    return {"rows":rows, "page":n, "usage":usage, "pixels":image.size, "warnings":warnings,
            "retried":selected != folder, "request_seconds":round(time.monotonic()-start, 2),
            "raw_sha256":compute_content_hash(selected/"raw.md")}


def raw_file(folder, entry):
    if entry.get("sequential_fallback"):
        folder = folder / "sequential"
    return folder / "retry/raw.md" if entry.get("retried") else folder / "raw.md"



PROMPT_SHA = "907944f61490bf666cc93129d93d1537d9d6f872cc285c371c7889700b6f3e38"
LOCALIZE_FIGURES_ADDENDUM = """

Opt-in figure localization:
For every drawing, diagram, sketch, chart, or non-table plot on the page, emit one HTML comment
immediately before the corresponding ![label: description] line using top-left normalized 0..1000
coordinates relative to the full page image:
<!-- lv-figure: {"page":PAGE_NUM,"bbox":[x0,y0,x1,y1],"kind":"drawing","caption":"concise caption"} -->
![drawing: concise caption]
Include axis lines, tick labels, axis titles, and legend labels inside [x0,y0,x1,y1], with
0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000. Emit coordinates only for visual figures/diagrams."""
LOCALIZE_PROMPT_SHA = hashlib.sha256(LOCALIZE_FIGURES_ADDENDUM.encode("utf-8")).hexdigest()


def build_ocria_prompt(base_prompt, *, localize_figures=False, page_num=None):
    if not localize_figures:
        return base_prompt
    page_token = str(page_num) if page_num is not None else "N"
    return base_prompt.rstrip() + LOCALIZE_FIGURES_ADDENDUM.replace("PAGE_NUM", page_token)


def ocria_spec(*, localize_figures=False):
    spec = {"model": next(iter(FILES)), "files": FILES, "prompt_sha256": PROMPT_SHA,
            "dpi": 300, "pixels": 4100000, "temperature": 0, "enable_thinking": False,
            "max_tokens": 24576, "image_ceiling": 8192}
    if localize_figures:
        spec["localize_figures"] = True
        spec["localization_prompt_sha256"] = LOCALIZE_PROMPT_SHA
    return spec


def preflight_ocria(*, localize_figures=False):
    if not config.OCRIA_SERVER.is_file():
        raise FileNotFoundError(config.OCRIA_SERVER)
    if compute_content_hash(config.OCRIA_PROMPT) != PROMPT_SHA:
        raise ValueError("Expected the unchanged LlamaIndex OCRia-1 prompt.txt")
    for name, expected in FILES.items():
        print(console.info(f"Checking OCRia model file: {name}"), flush=True)
        if compute_content_hash(config.OCRIA_MODEL_DIR/name) != expected:
            raise ValueError(f"Missing or unexpected OCRia file: {name}")
    return ocria_spec(localize_figures=localize_figures)


def provider_image(page, *, pixel_budget=4_100_000):
    """Render with annotations at 300 DPI, then apply LlamaIndex's benchmark pixel budget."""
    with closing(page.render(scale=300/72, draw_annots=True)) as bitmap:
        image = bitmap.to_pil().convert("RGB")
    scale = min(1., (pixel_budget/(image.width*image.height))**0.5)
    if scale == 1:
        return image
    with image:
        return image.resize((round(image.width*scale), round(image.height*scale)), Image.Resampling.LANCZOS)


def gpu_readiness():
    """The existing initial VRAM floor is configurable; no extra RAM/thermal gates."""
    try:
        busy = subprocess.check_output(["tasklist", "/fo", "csv", "/nh"], text=True,
                                       errors="replace", timeout=15)
        matches = re.findall(r'^"((?:ansys|fluent|cortex|workbench|runwb|strata-poly|llama-server|rustingstrata|ollama|mapdl|cfx|icem|meshing|mpi)[^"]*)"',
                             busy, re.I | re.M)
        if matches:
            return False, "Competing process(es): " + ", ".join(sorted(set(matches)))
        free = int(subprocess.check_output(["nvidia-smi", "--query-gpu=memory.free",
                                           "--format=csv,noheader,nounits"], text=True,
                                          timeout=15).splitlines()[0])
        minimum = config.OCRIA_MIN_FREE_VRAM_MIB
        return free >= minimum, f"{free} MiB free VRAM (startup minimum {minimum} MiB)"
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        return False, f"Unable to read GPU/process status: {exc}"


def idle():
    return gpu_readiness()[0]


def attach_retry_evidence(folder, entry):
    """Recheck available failed attempts, including older profile directories."""
    from .accuracy import retry_omissions
    chosen = raw_file(folder, entry)
    # Include archived copies even when a new greedy attempt succeeded.
    # Scope discovery to this page's four known attempt locations.
    paths = []
    for directory in (folder, folder/"retry", folder/"sequential", folder/"sequential/retry"):
        paths.extend(directory.glob("previous-*/raw.md"))
        current = directory/"raw.md"
        if current != chosen and current.is_file():
            paths.append(current)
    if not paths or not chosen.is_file():
        return
    paths.sort(key=lambda p: (p.stat().st_mtime_ns, str(p)))
    earlier = [p.read_text("utf8") for p in paths]
    history = [{"path": p.relative_to(folder).as_posix(), "sha256": compute_content_hash(p)}
               for p in [*paths, chosen]]
    source_id = folder.parent.parent.parent.name
    entry["attempt_history"] = {
        "source_sha256": source_id if re.fullmatch(r"[a-f0-9]{64}", source_id) else None,
        "profile": entry.get("spec_hash"), "page": entry["page"], "attempts": history,
    }
    missing = retry_omissions(chosen.read_text("utf8"), earlier)
    if missing:
        previous = entry.get("retry_disagreements", [])
        entry["retry_disagreements"] = list(dict.fromkeys(previous + missing))
        warning = (f"Page {entry['page']}: {len(entry['retry_disagreements'])} earlier formula(s) "
                   "absent or changed after retry. Check original.")
        if warning not in entry.setdefault("warnings", []):
            entry["warnings"].append(warning)
            print(console.warn(warning), flush=True)


def _quarantine_corrupt_checkpoint(folder: Path, reason: str) -> Optional[Path]:
    """Non-destructively move a corrupt `page.json` into `corrupt-*/` before rewriting."""
    page_json = folder / "page.json"
    if not page_json.is_file():
        return None
    quarantine = Path(tempfile.mkdtemp(dir=folder, prefix="corrupt-"))
    target = quarantine / "page.json"
    try:
        page_json.replace(target)
        atomic_write_text(quarantine / "reason.txt", reason + "\n", newline="")
        print(console.warn(f"Quarantined corrupt checkpoint {page_json} -> {target}: {reason}"), flush=True)
        return target
    except OSError:
        return None


def _validate_checkpoint_entry(folder: Path, entry: object, signature: str, number: int) -> Optional[str]:
    """Return None when a checkpoint entry matches profile, bytes, checksum, and rows; else error reason."""
    if not isinstance(entry, dict):
        return "checkpoint metadata is not a JSON object"
    if entry.get("spec_hash") != signature or entry.get("page") != number:
        return "profile or page identity mismatch"
    if entry.get("incomplete"):
        return "checkpoint marked incomplete"
    rows = entry.get("rows")
    if not isinstance(rows, list) or not rows:
        return "missing or empty derived rows"
    if not all(isinstance(r, dict) and isinstance(r.get("kind"), str) and isinstance(r.get("value"), str) for r in rows):
        return "malformed derived row entry"
    expected_sha = entry.get("raw_sha256")
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        return "missing or invalid raw_sha256"
    source_id = folder.parent.parent.parent.name if len(folder.parents) >= 3 else ""
    if "source_sha256" in entry and re.fullmatch(r"[0-9a-f]{64}", source_id):
        if entry["source_sha256"] != source_id:
            return f"source_sha256 mismatch (expected {source_id}, got {entry['source_sha256']!r})"
    raw_path = raw_file(folder, entry)
    if not raw_path.is_file():
        return f"missing raw Markdown file {raw_path.name}"
    if compute_content_hash(raw_path) != expected_sha:
        return "raw Markdown checksum mismatch"
    try:
        raw_text = raw_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"unreadable raw Markdown ({exc})"
    if completion_problem(raw_text) is not None:
        return "raw Markdown failed completion integrity check"
    canonical_rows = rows_from_markdown(raw_text)
    if rows != canonical_rows:
        return "derived rows disagree with raw Markdown"
    return None


def cached_page(folder, signature, number):
    page_json = folder / "page.json"
    if not page_json.exists():
        return None
    entry = safe_load_json_cache(page_json, "ocria_chapter")
    if entry is None:
        print(console.warn(f"Rejected corrupt OCRia checkpoint on page {number}: {page_json}"), flush=True)
        return None
    # Profile mismatch is a normal cache miss (avoid warning noise when switching profiles).
    if entry.get("spec_hash") != signature or entry.get("page") != number:
        return None
    problem = _validate_checkpoint_entry(folder, entry, signature, number)
    if problem is not None:
        print(console.warn(f"Rejected OCRia checkpoint on page {number}: {problem}"), flush=True)
        return None
    attach_retry_evidence(folder, entry)
    return entry


def notebook_profile(spec, count, *, slots="auto", mtp=4):
    """Explicit profile for notebooks; legacy benchmark specs remain unchanged."""
    slots = (2 if count > 1 else 1) if slots == "auto" else int(slots)
    if slots not in (1, 2) or not isinstance(mtp, int) or not 0 <= mtp <= 8:
        raise ValueError("OCRia supports one or two slots and 0-8 MTP draft tokens")
    return dict(spec, slots=slots, mtp=mtp, context_size=49152 if slots == 2 else 32768,
                max_tokens=16384 if slots == 2 else 24576)


def profile_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def wait_for_idle():
    reason = "GPU busy"
    for attempt in range(30):
        config.check_cancelled()
        if idle():
            return
        if attempt % 5 == 0 or attempt == 29:
            _, reason = gpu_readiness()
            print(console.warn(f"OCRia waiting for GPU ({attempt + 1}/30): {reason}"), flush=True)
        time.sleep(2)
    raise RuntimeError(f"OCRia cannot start: {reason}. Close competing jobs or free VRAM, "
                       "then rerun the same command to reuse completed pages.")


@contextmanager
def page_progress(number):
    """A bounded heartbeat so a long request is distinguishable from a crash."""
    stop = threading.Event()
    start = time.monotonic()
    def report():
        while not stop.wait(20):
            seconds = int(time.monotonic() - start)
            print(console.info(f"OCRia page {number}: waiting for model ({seconds}s elapsed)"), flush=True)
    watcher = threading.Thread(target=report, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        stop.set()
        watcher.join()


def extract_pages(source, doc, numbers, cache, spec):
    """Bounded concurrent requests; PDFium stays on the main thread.

    Page checkpoints publish immediately after successful requests. The historical
    benchmark profile stays single-slot; new notebook profiles get distinct caches.
    """
    from .localvault_converter import notebook_page_chunks

    signature = profile_hash(spec)
    base_prompt = config.OCRIA_PROMPT.read_bytes().decode("utf-8")
    localize = bool(spec.get("localize_figures"))
    slots, mtp = spec.get("slots", 1), spec.get("mtp", 0)
    max_tokens = spec.get("max_tokens", 24576)
    models = [config.OCRIA_MODEL_DIR/name for name in FILES]
    pages, missing, reused = {}, [], set()
    cache.mkdir(exist_ok=True, parents=True)
    for n in numbers:
        folder = cache / str(n)
        folder.mkdir(exist_ok=True)
        entry = cached_page(folder, signature, n)
        if entry is not None:
            pages[n] = entry
            reused.add(n)
            print(console.ok(f"OCRia reused source page {n}"), flush=True)
        else:
            missing.append(n)

    print(console.info(f"OCRia: {len(pages)}/{len(numbers)} pages cached, {len(missing)} pending; "
                       f"{slots} slot(s), MTP {mtp}. Checkpoints: {cache}"), flush=True)

    def process(n, image, url, *, sequential=False):
        folder = cache / str(n)
        attempt = folder / "sequential" if sequential else folder
        attempt.mkdir(exist_ok=True)
        prompt = build_ocria_prompt(base_prompt, localize_figures=localize, page_num=n)
        with image, requests.Session() as session, page_progress(n):
            session.trust_env = False
            if slots == 2 and not sequential:
                entry = page_result(session, url, image, prompt, attempt, n,
                                    max_tokens=max_tokens, defer_truncation=True)
            else:
                entry = page_result(session, url, image, prompt, attempt, n)
        entry["inference_slots"] = 1 if sequential else slots
        entry["inference_mtp"] = mtp
        if sequential:
            entry["sequential_fallback"] = True
            entry["warnings"].append(f"Page {n}: retried with one OCRia slot.")
        if not entry.get("incomplete"):
            entry["spec_hash"] = signature
            source_id = folder.parent.parent.parent.name if len(folder.parents) >= 3 else ""
            if re.fullmatch(r"[0-9a-f]{64}", source_id):
                entry.setdefault("source_sha256", source_id)
            attach_retry_evidence(folder, entry)
            page_json = folder / "page.json"
            if page_json.is_file():
                existing_entry = safe_load_json_cache(page_json, "ocria_chapter")
                if existing_entry is None:
                    _quarantine_corrupt_checkpoint(folder, "unreadable or corrupt JSON")
                elif existing_entry.get("spec_hash") == signature and existing_entry.get("page") == n:
                    existing_problem = _validate_checkpoint_entry(folder, existing_entry, signature, n)
                    if existing_problem is not None:
                        _quarantine_corrupt_checkpoint(folder, existing_problem)
            atomic_write_json(page_json, entry)
            print(console.ok(f"OCRia page {n} in {entry['request_seconds']}s (checkpoint saved)"), flush=True)
        return entry

    def image_for(n):
        print(console.info(f"OCRia source page {n}"), flush=True)
        with closing(doc[n-1]) as page:
            return provider_image(page)

    def run_sequential(todo, *, fallback):
        pending = list(todo)
        for launch in range(2):
            config.check_cancelled()
            log_dir = (cache / "sequential-server" if fallback else cache)
            if launch:
                log_dir = cache / "sequential-restart"
            try:
                wait_for_idle()
                with requests.Session() as health:
                    health.trust_env = False
                    with server(models, log_dir, health, config.OCRIA_SERVER,
                                image_limit=spec["image_ceiling"], slots=1, mtp=mtp) as url:
                        while pending:
                            config.check_cancelled()
                            n = pending[0]
                            try:
                                pages[n] = process(n, image_for(n), url, sequential=fallback)
                            except requests.RequestException as exc:
                                try:
                                    alive = health.get(url.replace("/v1/chat/completions", "/health"),
                                                       timeout=3, allow_redirects=False).status_code == 200
                                except requests.RequestException:
                                    alive = False
                                if not alive:
                                    raise OCRiaServerStartupError(f"Lost OCRia server on page {n}: {exc}") from exc
                                # Keep the original source page when even a live server rejects it.
                                warning = f"Page {n}: OCRia request failed ({exc}); original page retained."
                                print(console.warn(warning), flush=True)
                                raw = f"![image: Incomplete OCR on page {n}. Check original page.]"
                                pages[n] = {"page": n, "rows": rows_from_markdown(raw), "raw_markdown": raw,
                                            "warnings": [warning], "incomplete": True, "inference_slots": 1,
                                            "inference_mtp": mtp}
                            pending.pop(0)
                return
            except OCRiaServerStartupError as exc:
                if launch == 0:
                    print(console.warn(f"{exc}; restarting once for {len(pending)} unfinished page(s)."), flush=True)
                else:
                    raise RuntimeError(f"{exc}. {len(pages)}/{len(numbers)} pages processed. "
                                       f"Check logs under {cache}; rerun to resume, or try --ocria-mtp 0 --ocria-slots 1.") from exc

    if missing:
        config.check_cancelled()
        if slots == 1:
            run_sequential(missing, fallback=False)
        else:
            wait_for_idle()
            retry = []
            parallel_log = cache / "parallel-server"
            try:
                # Close server before waiting on worker threads on interruption.
                with ThreadPoolExecutor(max_workers=2) as pool, requests.Session() as health:
                    health.trust_env = False
                    with server(models, parallel_log, health, config.OCRIA_SERVER,
                                image_limit=spec["image_ceiling"], slots=2, mtp=mtp) as url:
                        remaining = iter(missing)
                        pending = {}
                        transport_failed = False

                        def submit():
                            config.check_cancelled()
                            n = next(remaining, None)
                            if n is not None:
                                pending[pool.submit(process, n, image_for(n), url)] = n
                        submit()
                        submit()
                        while pending:
                            config.check_cancelled()
                            done, _ = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
                            for future in done:
                                n = pending.pop(future)
                                try:
                                    entry = future.result()
                                    if entry.get("incomplete"):
                                        print(console.warn(f"Page {n}: queuing a single-slot recovery."), flush=True)
                                        retry.append(n)
                                    else:
                                        pages[n] = entry
                                except (OCRiaTruncated, requests.RequestException) as exc:
                                    print(console.warn(f"OCRia page {n}: {exc}; queued single-slot retry"), flush=True)
                                    retry.append(n)
                                    # After a transport error, don't keep submitting to a potentially dead server.
                                    transport_failed |= isinstance(exc, requests.RequestException)
                                if not transport_failed:
                                    submit()
                        if transport_failed:
                            retry.extend(remaining)
            except OCRiaServerStartupError as exc:
                print(console.warn(f"OCRia parallel run failed ({exc}); retrying unfinished pages with one slot."), flush=True)
                retry = [n for n in missing if n not in pages]
            if retry:
                print(console.warn(f"OCRia retrying {len(set(retry))} unfinished page(s) with one slot."), flush=True)
                run_sequential(sorted(set(retry)), fallback=True)

    result = {}
    for n in numbers:
        entry = pages[n]
        folder = cache / str(n)
        if not entry.get("incomplete"):
            chosen_raw = raw_file(folder, entry)
            if entry.get("raw_sha256") and compute_content_hash(chosen_raw) != entry["raw_sha256"]:
                raise ValueError(f"OCRia checkpoint page {n} raw Markdown changed before publication.")
            entry["raw_markdown"] = chosen_raw.read_bytes().decode("utf-8")
            if n in reused and entry.get("rows") != rows_from_markdown(entry["raw_markdown"]):
                raise ValueError(f"OCRia checkpoint page {n} derived rows disagree with raw Markdown.")
        entry["chunks"] = notebook_page_chunks(source, entry["rows"], folder/"chunks.json", n)
        result[n] = entry
    incomplete = [n for n, entry in result.items() if entry.get("incomplete")]
    if incomplete:
        print(console.warn(f"OCRia completed with {len(incomplete)} incomplete page(s): "
                           f"{', '.join(map(str, incomplete))}. Original evidence retained; rerun with a fresh output folder to retry."), flush=True)
    return result


def plan_regions(page):
    """Use the same geometry in plan-only output and live review."""
    from .source_evidence import adaptive_plan, crop_page
    from .localvault_figures import _detect_graphic_candidates_raster
    with crop_page(page, (0,0,1000,1000), limit=1_440_000, dpi=150) as preview:
        graphics = _detect_graphic_candidates_raster(preview)
        return adaptive_plan(preview, [g["bbox"] for g in graphics])


def regional_readings(doc, pages, cache, spec, *, all_pages=False, owner=None, adaptive=False):
    """Read overlapping bands independently, without modifying first-pass checkpoints."""
    from .accuracy import equations, fingerprint, numeric_table, repeated_span
    from .localvault_figures import extract_figure_markers

    from .source_evidence import crop_page
    pending = []
    for number, entry in pages.items():
        raw = entry["raw_markdown"]
        if entry.get("incomplete") or not (adaptive or all_pages or equations(raw) or numeric_table(raw)
                                           or repeated_span(raw) or extract_figure_markers(raw, number)):
            continue
        config.check_cancelled()
        entry.pop("region_plan", None)
        entry["region_readings"] = []
        with closing(doc[number-1]) as page:
            w, h = page.get_size()
            if adaptive:
                plan = plan_regions(page)
                entry["region_plan"] = plan
                boxes = plan["boxes"]
            else:
                boxes = [(0, 420*i, 1000, 580+420*i) if h >= w else
                         (420*i, 0, 580+420*i, 1000) for i in (0, 1)]
        for bounds in boxes:
            signature = profile_hash({"version": 2 if adaptive else 1, "spec": spec, "page": number, "bbox": bounds,
                                      "raw": fingerprint(raw)})
            folder = cache / "regions" / signature
            record = safe_load_json_cache(folder / "reading.json", "regional OCR")
            raw_region_path = folder / "raw.md"
            raw_region_ok = False
            if isinstance(record, dict):
                if not raw_region_path.is_file():
                    raw_region_ok = True
                else:
                    try:
                        raw_region_text = raw_region_path.read_bytes().decode("utf-8")
                    except (OSError, UnicodeDecodeError):
                        raw_region_ok = False
                    else:
                        lf = raw_region_text.replace("\r\n", "\n")
                        expected_sha = record.get("sha256")
                        raw_region_ok = any(
                            fingerprint(v) == expected_sha
                            for v in (raw_region_text, lf, lf.replace("\n", "\r\n"))
                        )
            if (isinstance(record, dict) and record.get("signature") == signature
                    and isinstance(record.get("markdown"), str) and record["markdown"].strip()
                    and not completion_problem(record["markdown"], region=True)
                    and record.get("sha256") == fingerprint(record["markdown"])
                    and raw_region_ok):
                entry["region_readings"].append(dict(record, bbox=list(bounds)))
            else:
                pending.append((number, bounds, signature, folder))
    if not pending:
        return
    models = [config.OCRIA_MODEL_DIR/name for name in FILES]
    prompt = config.OCRIA_PROMPT.read_text(encoding="utf-8")
    print(console.info(f"Checking {len(pending)} source regions with OCRia, one slot."), flush=True)
    from contextlib import ExitStack, nullcontext
    try:
        wait_for_idle()
        # A caller may retain this single-slot server for the following focused pass.
        with (nullcontext(owner) if owner is not None else ExitStack()) as stack:
            session = stack.enter_context(requests.Session())
            session.trust_env = False
            url = stack.enter_context(server(models, cache / "regional-server", session, config.OCRIA_SERVER,
                                             image_limit=spec["image_ceiling"], slots=1, mtp=spec["mtp"]))
            # PDFium stays on this thread. A single HTTP worker lets the next
            # raster overlap decode without changing request order or slot count.
            def read_region(n, box, signature, folder, image):
                with image:
                    config.check_cancelled()
                    print(console.info(f"Regional OCRia page {n}, bounds {box}"), flush=True)
                    try:
                        with page_progress(n):
                            transcribe(session, url, image, prompt, folder)
                        text = (folder / "raw.md").read_text(encoding="utf-8")
                        if completion_problem(text, region=True):
                            raise ValueError("No regional transcription returned.")
                        record = dict(markdown=text, bbox=list(box), signature=signature, sha256=fingerprint(text))
                        atomic_write_json(folder / "reading.json", record)
                        pages[n]["region_readings"].append(record)
                    except (ValueError, requests.RequestException) as exc:
                        pages[n]["warnings"].append(f"Region {box} could not be checked: {exc}")

            with ThreadPoolExecutor(max_workers=1) as pool:
                last = None
                for n, box, signature, folder in pending:
                    config.check_cancelled()
                    folder.mkdir(parents=True, exist_ok=True)
                    with closing(doc[n-1]) as page:
                        if adaptive:
                            image = crop_page(page, box, dpi=300)
                        else:
                            w, h = page.get_size()
                            x, y, r, b = box
                            scale = min(300/72, (4_100_000/(w*h*.58))**.5)
                            crop = (x*w/1000, (1000-b)*h/1000, (1000-r)*w/1000, y*h/1000)
                            with closing(page.render(scale=scale, crop=crop, draw_annots=True)) as bitmap:
                                image = bitmap.to_pil().convert("RGB")
                    try:
                        if last is not None:
                            last.result()
                        config.check_cancelled()
                        last = pool.submit(read_region, n, box, signature, folder, image)
                    except BaseException:
                        image.close()
                        raise
                last.result()
    except (OCRiaServerStartupError, RuntimeError, requests.RequestException) as exc:
        print(console.warn(f"Regional comparison unavailable: {exc}"), flush=True)
    complete = True
    for number in {task[0] for task in pending}:
        entry = pages[number]
        entry["region_readings"].sort(key=lambda item: item["bbox"][1::-1])
        if len(entry["region_readings"]) != len(entry.get("region_plan", {}).get("boxes", [0, 1])):
            complete = False
            pages[number]["warnings"].append("Incomplete regional comparison. Check original page.")
    if owner is not None and complete:
        return url
