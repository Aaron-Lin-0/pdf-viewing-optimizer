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
    left untouched so offline bundles remain read-only.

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
        return None
    except OSError as e:
        if logger is not None:
            try:
                logger.cache_corrupt(str(cache_path), str(e))
            except Exception:
                pass
        return None

_STALE_LOCK_AGE_SECONDS = 6 * 60 * 60  # 6 hours
_PID_REUSE_TOLERANCE_NS = 2 * 1_000_000_000  # 2 seconds
_WINDOWS_UNIX_EPOCH_DIFF_100NS = 116_444_736_000_000_000
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_SYNCHRONIZE = 0x00100000
_WIN_STILL_ACTIVE = 259
_WIN_WAIT_OBJECT_0 = 0
_WIN_WAIT_TIMEOUT = 258
_WIN_ERROR_ACCESS_DENIED = 5
_WIN_ERROR_INVALID_PARAMETER = 87


def _get_kernel32():
    """Return a properly typed kernel32 WinDLL on Windows, else None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _FILETIME(ctypes.Structure):
            _fields_ = [
                ("dwLowDateTime", wintypes.DWORD),
                ("dwHighDateTime", wintypes.DWORD),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
        ]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        return kernel32, _FILETIME
    except Exception:
        return None


def _filetime_to_unix_ns(ft) -> int:
    ticks = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    return (ticks - _WINDOWS_UNIX_EPOCH_DIFF_100NS) * 100


def _windows_pid_status(pid: int, expected_create_time_ns: Optional[int] = None) -> Optional[bool]:
    """Conservative Windows process liveness check without psutil.

    Returns True if active (or access denied / cannot disprove same process),
    False if confirmed dead or PID reused, and None if indeterminate.
    """
    if pid <= 0:
        return False
    loaded = _get_kernel32()
    if loaded is None:
        return None
    kernel32, filetime_cls = loaded
    import ctypes
    from ctypes import wintypes

    has_sync = True
    handle = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION | _WIN_SYNCHRONIZE, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        if err == _WIN_ERROR_INVALID_PARAMETER:
            return False
        if err == _WIN_ERROR_ACCESS_DENIED:
            has_sync = False
            handle = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                err2 = ctypes.get_last_error()
                if err2 == _WIN_ERROR_INVALID_PARAMETER:
                    return False
                if err2 == _WIN_ERROR_ACCESS_DENIED:
                    return True
                return None
        else:
            return None

    try:
        exit_code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return None
        if exit_code.value != _WIN_STILL_ACTIVE:
            return False
        if has_sync:
            wait_res = kernel32.WaitForSingleObject(handle, 0)
            if wait_res == _WIN_WAIT_OBJECT_0:
                return False
            # WAIT_TIMEOUT means running; any unexpected wait result stays conservative (alive).
        if expected_create_time_ns is not None:
            creation = filetime_cls()
            exited = filetime_cls()
            kernel = filetime_cls()
            user = filetime_cls()
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                current_ct_ns = _filetime_to_unix_ns(creation)
                if abs(current_ct_ns - expected_create_time_ns) > _PID_REUSE_TOLERANCE_NS:
                    return False
        return True
    finally:
        kernel32.CloseHandle(handle)


def _current_process_create_time_ns() -> Optional[int]:
    """Return this process's creation time in Unix nanoseconds when available."""
    try:
        import psutil
        return int(psutil.Process(os.getpid()).create_time() * 1_000_000_000)
    except Exception:
        pass
    if os.name == "nt":
        loaded = _get_kernel32()
        if loaded is None:
            return None
        kernel32, filetime_cls = loaded
        import ctypes
        handle = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, os.getpid())
        if not handle:
            return None
        try:
            creation = filetime_cls()
            exited = filetime_cls()
            kernel = filetime_cls()
            user = filetime_cls()
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                return _filetime_to_unix_ns(creation)
        finally:
            kernel32.CloseHandle(handle)
    return None


def _pid_is_alive(pid: int, expected_create_time_ns: Optional[int] = None) -> Optional[bool]:
    """Returns True/False if determinable (including PID-reuse check when
    `expected_create_time_ns` is provided), None if indeterminate."""
    if pid <= 0:
        return False
    try:
        import psutil
        if not psutil.pid_exists(pid):
            return False
        if expected_create_time_ns is not None:
            try:
                current_ct_ns = int(psutil.Process(pid).create_time() * 1_000_000_000)
            except psutil.NoSuchProcess:
                return False
            except psutil.AccessDenied:
                return True
            except Exception:
                return True
            if abs(current_ct_ns - expected_create_time_ns) > _PID_REUSE_TOLERANCE_NS:
                return False
        return True
    except ImportError:
        pass
    if os.name == "nt":
        return _windows_pid_status(pid, expected_create_time_ns)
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


def _parse_lock_payload(raw: str) -> tuple[int, float, Optional[int], bool]:
    """Parse `<pid>\\n<timestamp>\\n[ct_ns=<int>]`.

    Returns `(pid, ts, create_time_ns, valid)`.
    """
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return -1, 0.0, None, False
    try:
        pid = int(lines[0])
        if pid <= 0:
            return -1, 0.0, None, False
    except ValueError:
        return -1, 0.0, None, False
    ts = 0.0
    if len(lines) > 1:
        try:
            parsed_ts = float(lines[1])
            if parsed_ts > 0:
                ts = parsed_ts
        except ValueError:
            pass
    create_time_ns: Optional[int] = None
    for extra in lines[2:]:
        if extra.startswith("ct_ns="):
            try:
                create_time_ns = int(extra.split("=", 1)[1])
            except ValueError:
                create_time_ns = None
            break
    return pid, ts, create_time_ns, True


def acquire_run_lock(lock_path: Path, *, _allow_reclaim: bool = True) -> bool:
    """
    Attempts to atomically create `lock_path`, stamped with this process's
    PID, start time, and (when available) process creation timestamp for
    PID-reuse detection. Returns True if acquired, False if another live
    run (or indeterminate fresh lock) already holds it. A lock whose owning
    PID is confirmed dead or reused, or whose file is older than
    _STALE_LOCK_AGE_SECONDS with an indeterminate state, is treated as
    abandoned and reclaimed once after re-checking its contents.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    ct_ns = _current_process_create_time_ns()
    payload = f"{os.getpid()}\n{time.time()}\n"
    if ct_ns is not None:
        payload += f"ct_ns={ct_ns}\n"

    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        return True
    except FileExistsError:
        pass

    try:
        raw = lock_path.read_text(encoding="utf-8")
        stat_info = lock_path.stat()
    except OSError:
        return False

    existing_pid, existing_ts, existing_ct_ns, parsed = _parse_lock_payload(raw)
    now = time.time()
    mtime_age = max(0.0, now - stat_info.st_mtime)
    if not parsed:
        # Never steal a freshly created/empty/half-written lock file.
        alive: Optional[bool] = None
        age = mtime_age
    elif existing_pid == os.getpid():
        return False
    else:
        alive = _pid_is_alive(existing_pid, existing_ct_ns)
        age = min(now - existing_ts, mtime_age) if existing_ts > 0 else mtime_age

    if _allow_reclaim and (alive is False or (alive is None and age > _STALE_LOCK_AGE_SECONDS)):
        try:
            # Re-verify contents immediately before removing to avoid stealing a replacement lock.
            if lock_path.read_text(encoding="utf-8") != raw:
                return False
            lock_path.unlink()
        except OSError:
            return False
        return acquire_run_lock(lock_path, _allow_reclaim=False)

    return False


def read_run_lock_owner(lock_path: Path) -> str:
    try:
        lines = lock_path.read_text(encoding="utf-8").strip().splitlines()
        return lines[0] if lines else "unknown"
    except OSError:
        return "unknown"


def release_run_lock(lock_path: Path) -> None:
    try:
        raw = lock_path.read_text(encoding="utf-8")
    except OSError:
        return
    owner_pid, _, _, parsed = _parse_lock_payload(raw)
    if parsed and owner_pid != os.getpid():
        # Never remove a lock held by another PID.
        return
    if not parsed:
        return
    try:
        if lock_path.read_text(encoding="utf-8") == raw:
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
