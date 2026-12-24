"""Private checkpoint I/O and locking."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Optional

def atomic_write_text(path: Path, content: str, encoding: str = "utf-8", *,
                      newline: Optional[str] = None) -> None:
    """
    Writes to a temp file in the same directory, then renames over the
    target. On POSIX, os.rename()/Path.replace() is atomic at the
    filesystem level; on Windows it's best-effort but still strictly safer
    than a direct write, which can leave a half-written file if the
    process dies mid-write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline=newline) as f:
            f.write(content)
        Path(tmp_name).replace(path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: dict, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(data, indent=indent, default=str, ensure_ascii=False))


def safe_load_json_cache(cache_path: Path, cache_type: str = "cache",
                          logger: Optional[object] = None) -> Optional[dict]:
    """
    Reads a JSON object from a cache file. Missing, invalid, or unreadable
    files are treated as cache misses.

    Malformed JSON, invalid encoding, and non-object values are logged and
    removed so the next run can re-derive the cache.

    `logger` is optional and duck-typed (expects a `.cache_corrupt(path,
    msg)` method) so this module has no hard dependency on localvault_logger.py
    -- callers that don't care about persisted diagnostics can omit it.
    """
    if not cache_path.exists():
        return None
    try:
        with cache_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data
    except ValueError as e:
        if logger is not None:
            try:
                logger.cache_corrupt(str(cache_path), str(e))
            except Exception:
                pass
        try:
            cache_path.unlink()
        except OSError:
            pass
        return None
    except OSError as e:
        if logger is not None:
            try:
                logger.cache_corrupt(str(cache_path), str(e))
            except Exception:
                pass
        return None

_STALE_LOCK_AGE_SECONDS = 6 * 60 * 60  # 6 hours


def _pid_is_alive(pid: int) -> Optional[bool]:
    """Returns True/False if determinable, None if we can't tell (missing
    psutil and no OS-specific fallback available)."""
    try:
        import psutil
        return psutil.pid_exists(pid)
    except ImportError:
        pass
    if os.name == "posix":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # exists, just owned by someone else
        except OSError:
            return None
    return None


def acquire_run_lock(lock_path: Path) -> bool:
    """
    Attempts to atomically create `lock_path`, stamped with this process's
    PID and start time. Returns True if the lock was acquired, False if
    another live run already holds it. A lock whose owning PID is
    confirmed dead, or whose file is older than _STALE_LOCK_AGE_SECONDS
    with an indeterminate PID, is treated as abandoned and reclaimed.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = f"{os.getpid()}\n{time.time()}\n"

    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w") as f:
            f.write(payload)
        return True
    except FileExistsError:
        pass

    # Someone already holds it (or left it behind) -- decide whether it's
    # actually still live.
    try:
        existing = lock_path.read_text(encoding="utf-8").strip().splitlines()
        existing_pid = int(existing[0]) if existing else -1
        existing_ts = float(existing[1]) if len(existing) > 1 else 0.0
    except (OSError, ValueError, IndexError):
        existing_pid, existing_ts = -1, 0.0

    alive = _pid_is_alive(existing_pid) if existing_pid > 0 else False
    age = time.time() - existing_ts if existing_ts else float("inf")

    if alive is False or (alive is None and age > _STALE_LOCK_AGE_SECONDS):
        try:
            lock_path.unlink()
        except OSError:
            return False
        return acquire_run_lock(lock_path)  # one retry after reclaiming

    return False


def read_run_lock_owner(lock_path: Path) -> str:
    try:
        lines = lock_path.read_text(encoding="utf-8").strip().splitlines()
        return lines[0] if lines else "unknown"
    except OSError:
        return "unknown"


def release_run_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except OSError:
        pass

def compute_content_hash(file_path: Path) -> Optional[str]:
    """Full-file SHA-256, used for rename/move detection (matching an
    orphaned vault note back to its moved source by content). Distinct
    from sampled_content_hash() above -- see that function's docstring."""
    try:
        digest = hashlib.sha256()
        with open(file_path, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None
