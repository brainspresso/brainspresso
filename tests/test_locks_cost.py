"""
Cost of a lock (`actions.locks`, issue #77): what each acquisition may
skip, and that the shortcuts keep the lock file and the exclusion.

* the folder of a lock file is created only when it is missing;
* the signature of a writer is written in place, padded, without
  truncating the lock file at every hold;
"""

import errno
import multiprocessing
import os
import socket
import subprocess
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


# ----------------------------------------------------------------------
#   The signature of a writer: in place, padded, truncated only if longer
# ----------------------------------------------------------------------

# How earlier versions read the signature of a writer (`_os_holder`)
OLD_READER = """
import os, sys
fd = os.open(sys.argv[1], os.O_RDONLY | getattr(os, "O_BINARY", 0))
os.lseek(fd, 1 if os.name == "nt" else 0, os.SEEK_SET)
print(os.read(fd, 256).decode(errors="replace").strip())
"""


def signature() -> str:
    return f"pid {os.getpid()} on {socket.gethostname()}"


def test_signature_is_padded_and_read_by_earlier_versions(tmp_path):
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path, exclusive=True) as lock:
        data = lock.lockfile.read_bytes()
        assert len(data) == locks._SIGNATURE_SIZE
        assert data == f"\n{signature()}\n".encode().ljust(
            locks._SIGNATURE_SIZE, b"\n"
        )
        if not WINDOWS:  # (byte 0 is locked there: read from a holder
            # of another process only, below)
            out = subprocess.run(
                [sys.executable, "-c", OLD_READER, str(lock.lockfile)],
                capture_output=True,
                text=True,
                check=True,
            )
            assert out.stdout.strip() == signature()
        # what another process reports (`LockTimeout.holder`)
        result = SPAWN.Queue()
        proc = SPAWN.Process(target=try_lock, args=(path, False, 0.2, result))
        proc.start()
        assert result.get(timeout=SOON) == f"timeout: a writer ({signature()})"
        proc.join(SOON)


def test_longer_signature_is_truncated_once(tmp_path, monkeypatch):
    path = dataset(tmp_path / "DS") / "x.nii"
    lockfile = lock_file(path)[0]
    lockfile.parent.mkdir(parents=True)
    # (an earlier version, or a long host name)
    lockfile.write_bytes(b"\npid 1 on " + b"h" * 280 + b"\n" + b"x" * 9)
    calls = []
    spy(monkeypatch, os, "ftruncate", calls)
    with FileLock(path, exclusive=True):
        pass
    assert calls == ["ftruncate"]
    data = lockfile.read_bytes()
    assert len(data) == locks._SIGNATURE_SIZE
    assert data.decode().strip() == signature()
    # the next holds write it in place
    calls.clear()
    for _ in range(3):
        with FileLock(path, exclusive=True):
            pass
    assert not calls
    assert len(lockfile.read_bytes()) == locks._SIGNATURE_SIZE


def test_signature_of_a_long_host_name_is_not_cut(tmp_path, monkeypatch):
    path = dataset(tmp_path / "DS") / "x.nii"
    monkeypatch.setattr(locks, "_host", lambda: "n" * 200)
    with FileLock(path, exclusive=True) as lock:
        text = lock.lockfile.read_bytes().decode()
    assert text == f"\npid {os.getpid()} on {'n' * 200}\n"


def test_writer_hold_writes_once_without_truncation(tmp_path, monkeypatch):
    """A signed hold: no `ftruncate`, no `utime` (the write refreshes
    the times of the lock file); readers and `sign=False` still touch."""
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path, exclusive=True):  # (the lock file exists)
        pass
    lockfile = lock_file(path)[0]
    os.utime(lockfile, (1000, 1000))
    touches = os.utime in os.supports_fd
    calls = []
    for name in ("ftruncate", "utime", "write"):
        spy(monkeypatch, os, name, calls)
    if touches:  # (`_touch` checks it)
        monkeypatch.setattr(os, "supports_fd", {*os.supports_fd, os.utime})
    with FileLock(path, exclusive=True):
        pass
    assert calls == ["write"]
    assert os.stat(lockfile).st_mtime > 1000
    for kwargs in ({}, {"exclusive": True, "sign": False}):
        calls.clear()
        with FileLock(path, **kwargs):
            pass
        assert calls == ["utime"] * touches


def test_host_name_is_cached_not_the_pid(tmp_path, monkeypatch):
    path = dataset(tmp_path / "DS") / "x.nii"
    locks._host.cache_clear()
    names = []
    real = socket.gethostname
    monkeypatch.setattr(
        socket, "gethostname", lambda: names.append(1) or real()
    )
    try:
        for _ in range(3):
            with FileLock(path, exclusive=True):
                pass
        assert len(names) == 1
        # (the pid of a forked child is its own: see the fork test)
    finally:
        locks._host.cache_clear()


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork on Windows")
@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_forked_child_signs_with_its_own_pid(tmp_path):
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path, exclusive=True):  # (caches the host name)
        pass
    lockfile = lock_file(path)[0]
    pid = os.fork()
    if pid == 0:  # pragma: no cover (child)
        try:
            with FileLock(path, exclusive=True):
                ok = lockfile.read_bytes().decode().strip() == signature()
            os._exit(0 if ok else 1)
        except BaseException:  # noqa
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert lockfile.read_bytes().decode().strip() == (
        f"pid {pid} on {socket.gethostname()}"
    )
