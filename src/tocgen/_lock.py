"""Lightweight cross-process file lock for shared ledgers and Excel workbooks."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

_GUARD = threading.Lock()
_THREAD_LOCKS: dict[Path, threading.RLock] = {}
_ACTIVE_FDS: dict[Path, tuple[int, int]] = {}


def _acquire_os_lock(fd: int, timeout: float) -> None:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if sys.platform == "win32":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待文件锁超时（{timeout:.1f}s）") from exc
            time.sleep(0.02)


def _release_os_lock(fd: int) -> None:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        if sys.platform == "win32":
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _lock_path_for(path: Path | str) -> Path:
    resolved = Path(path).resolve()
    norm = str(resolved).lower() if sys.platform == "win32" else str(resolved)
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / "tocgen-locks" / f"{digest}.lock"


@contextmanager
def file_lock(path: Path | str, *, timeout: float = 15.0):
    """Acquire an intra-process RLock + cross-process exclusive lock for `<path>`."""
    lock_path = _lock_path_for(path)
    with _GUARD:
        tlock = _THREAD_LOCKS.get(lock_path)
        if tlock is None:
            tlock = threading.RLock()
            _THREAD_LOCKS[lock_path] = tlock

    with tlock:
        fd_to_close: int | None = None
        acquired_os = False
        with _GUARD:
            state = _ACTIVE_FDS.get(lock_path)
            if state is not None:
                fd, depth = state
                _ACTIVE_FDS[lock_path] = (fd, depth + 1)
                acquired_os = True
        if not acquired_os:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
            try:
                _acquire_os_lock(fd, timeout)
            except BaseException:
                os.close(fd)
                raise
            with _GUARD:
                _ACTIVE_FDS[lock_path] = (fd, 1)
        try:
            yield lock_path
        finally:
            with _GUARD:
                fd, depth = _ACTIVE_FDS[lock_path]
                if depth > 1:
                    _ACTIVE_FDS[lock_path] = (fd, depth - 1)
                else:
                    del _ACTIVE_FDS[lock_path]
                    fd_to_close = fd
            if fd_to_close is not None:
                _release_os_lock(fd_to_close)
