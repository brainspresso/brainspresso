"""
Cost of a lock (`actions.locks`, issue #77): what each acquisition may
skip, and that the shortcuts keep the lock file and the exclusion.

* the folder of a lock file is created only when it is missing;
"""

import errno
import multiprocessing
import os
import sys
from pathlib import Path

import pytest

from brainspresso.actions import locks
from brainspresso.actions.locks import (
    LOCAL_DIR_ENV,
    STATE_DIR,
    TIMEOUT_ENV,
    FileLock,
    LockError,
    LockTimeout,
    forget_datasets,
    lock_file,
)

SPAWN = multiprocessing.get_context("spawn")
SOON = 60
WINDOWS = sys.platform == "win32"


@pytest.fixture(autouse=True)
def local_locks(tmp_path, monkeypatch):
    monkeypatch.setenv(LOCAL_DIR_ENV, str(tmp_path / "local-locks"))
    monkeypatch.delenv(TIMEOUT_ENV, raising=False)
    forget_datasets()
    yield
    forget_datasets()
    assert not locks._entries(), "an entry outlived its holders"


def dataset(root: Path) -> Path:
    (root / STATE_DIR).mkdir(parents=True)
    return root


def try_lock(path, exclusive, timeout, result):
    try:
        with FileLock(path, exclusive=exclusive, timeout=timeout):
            result.put("locked")
    except LockTimeout as e:
        result.put(f"timeout: {e.holder}")


def other_process_gets(path, exclusive=True, timeout=0.3):
    result = SPAWN.Queue()
    proc = SPAWN.Process(
        target=try_lock, args=(path, exclusive, timeout, result)
    )
    proc.start()
    out = result.get(timeout=SOON)
    proc.join(SOON)
    assert proc.exitcode == 0
    return out == "locked"


def spy(monkeypatch, module, name, calls):
    """Count the calls of `module.name` (by name)."""
    fn = getattr(module, name)

    def wrapper(*args, **kwargs):
        calls.append(name)
        return fn(*args, **kwargs)

    monkeypatch.setattr(module, name, wrapper)


# ----------------------------------------------------------------------
#   The folder of a lock file is created only when it is missing
# ----------------------------------------------------------------------


def test_missing_lock_folder_is_created(tmp_path, monkeypatch):
    ds = dataset(tmp_path / "DS")  # (no locks/ yet)
    path = ds / "sub-01" / "x.nii"
    lockfile = lock_file(path)[0]
    calls = []
    spy(monkeypatch, os, "mkdir", calls)
    with FileLock(path, exclusive=True) as lock:
        assert lock.locked
    assert lockfile.is_file()
    assert calls  # (created: locks/ and locks/xx/)
    # its folder exists: not created again
    calls.clear()
    for exclusive in (False, True):
        with FileLock(path, exclusive=exclusive) as lock:
            assert lock.locked
    assert not calls
    # nor for a new lock file in an existing folder
    with FileLock(tmp_path / "y", lockfile=tmp_path / "y.lock"):
        pass
    assert not calls


def test_lock_folder_removed_meanwhile_is_retried(tmp_path, monkeypatch):
    path = dataset(tmp_path / "DS") / "x.nii"
    real_open = os.open
    misses = []

    def missing(times):
        def fake(p, flags, *args):
            if flags & os.O_CREAT and str(p).endswith(".lock"):
                if len(misses) < times:
                    misses.append(p)
                    raise FileNotFoundError(errno.ENOENT, "removed", p)
            return real_open(p, flags, *args)

        return fake

    # (the folder vanishes between its creation and the open, twice)
    monkeypatch.setattr(os, "open", missing(locks._OPEN_ATTEMPTS))
    with FileLock(path, exclusive=True) as lock:
        assert lock.locked
    assert len(misses) == locks._OPEN_ATTEMPTS
    # always: a writer raises, a reader reads without a lock
    misses.clear()
    monkeypatch.setattr(os, "open", missing(10**6))
    with pytest.raises(LockError, match="cannot create"):
        FileLock(path, exclusive=True).acquire()
    assert len(misses) == 1 + locks._OPEN_ATTEMPTS
    with FileLock(path) as lock:
        assert not lock.locked


@pytest.mark.parametrize("error", [errno.EACCES, errno.EROFS])
def test_lock_folder_that_cannot_be_created(tmp_path, monkeypatch, error):
    """A read-only `locks/` (simulated): readers go on, writers refuse."""
    ds = dataset(tmp_path / "DS")
    (ds / STATE_DIR / "locks").mkdir()  # (without locks/xx/)
    path = ds / "x.nii"

    def refused(p, *args, **kwargs):
        raise OSError(error, os.strerror(error), p)

    monkeypatch.setattr(os, "mkdir", refused)
    with FileLock(path) as lock:
        assert not lock.locked
    with pytest.raises(LockError, match="for writing"):
        FileLock(path, exclusive=True).acquire()
    assert not lock_file(path)[0].parent.exists()


@pytest.mark.skipif(WINDOWS, reason="POSIX permissions")
def test_read_only_lock_folder(tmp_path):
    """A read-only `locks/`: readers go on, writers refuse."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root ignores permissions")
    ds = dataset(tmp_path / "DS")
    folder = ds / STATE_DIR / "locks"
    folder.mkdir()
    folder.chmod(0o555)
    path = ds / "x.nii"
    try:
        with FileLock(path) as lock:
            assert not lock.locked
        with pytest.raises(LockError, match="for writing"):
            FileLock(path, exclusive=True).acquire()
    finally:
        folder.chmod(0o755)


def test_lock_file_created_lazily_excludes_other_processes(tmp_path):
    path = dataset(tmp_path / "DS") / "sub-01" / "x.nii"
    with FileLock(path, exclusive=True):
        assert not other_process_gets(path, exclusive=False)
    assert other_process_gets(path)
