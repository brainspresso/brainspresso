"""
Cost of a lock (`actions.locks`, issue #77): what each acquisition may
skip, and that the shortcuts keep the lock file and the exclusion.

* the folder of a lock file is created only when it is missing;
* the signature of a writer is written in place, padded, without
  truncating the lock file at every hold;
* resolved folders are cached (`_real_dir`), each hit checked by
  `os.stat` (and its resolved path too, through a link): a link
  retargeted, a folder created or replaced later, is resolved again, and
  every entry after `_REAL_DIR_TTL`;
* the lock file is computed on strings (`_lock_path`), from the cached
  plan of the folder of a file: the same lock file as the pathlib
  reference (`_lock_file_reference`), and dataset misses not cached.
"""

import errno
import hashlib
import multiprocessing
import os
import random
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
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
from brainspresso.bids.layout import FlatLayout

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


def read_held(lockfile: Path) -> bytes:
    """
    Content of a lock file that this process holds, from `_SIGNATURE_AT`:
    on Windows, byte 0 holds the lock (`LockFileEx`), which refuses reads
    of it through any other handle, even of this process. (On macOS, the
    close drops classic per-process locks: read last.)
    """
    with open(lockfile, "rb") as f:
        f.seek(locks._SIGNATURE_AT)
        return f.read()


def test_signature_is_padded_and_read_by_earlier_versions(tmp_path):
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path, exclusive=True) as lock:
        # what another process reports (`LockTimeout.holder`). First:
        # reading the lock file below opens and closes it in this
        # process, which drops classic (per-process) locks (macOS).
        result = SPAWN.Queue()
        proc = SPAWN.Process(target=try_lock, args=(path, False, 0.2, result))
        proc.start()
        assert result.get(timeout=SOON) == f"timeout: a writer ({signature()})"
        proc.join(SOON)
        if not WINDOWS:  # (byte 0 is locked there: read from a holder
            # of another process only, above)
            out = subprocess.run(
                [sys.executable, "-c", OLD_READER, str(lock.lockfile)],
                capture_output=True,
                text=True,
                check=True,
            )
            assert out.stdout.strip() == signature()
        assert os.stat(lock.lockfile).st_size == locks._SIGNATURE_SIZE
        expected = f"\n{signature()}\n".encode().ljust(
            locks._SIGNATURE_SIZE, b"\n"
        )
        assert read_held(lock.lockfile) == expected[locks._SIGNATURE_AT :]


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
        text = read_held(lock.lockfile).decode()
    expected = f"\npid {os.getpid()} on {'n' * 200}\n"
    assert text == expected[locks._SIGNATURE_AT :]


def test_writer_hold_writes_once_without_truncation(tmp_path, monkeypatch):
    """A signed hold: no `ftruncate`, then `utime` (the write refreshes
    mtime, not atime); readers and `sign=False` touch only."""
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
    assert calls == ["write"] + ["utime"] * touches
    assert os.stat(lockfile).st_mtime > 1000
    for kwargs in ({}, {"exclusive": True, "sign": False}):
        calls.clear()
        with FileLock(path, **kwargs):
            pass
        assert calls == ["utime"] * touches


@pytest.mark.skipif(
    os.utime not in os.supports_fd, reason="no `utime` of a descriptor"
)
@pytest.mark.parametrize("first", [False, True], ids=["new", "signed"])
def test_writer_hold_refreshes_atime(tmp_path, first):
    """Temporary-file cleaners that go by atime (tmpwatch, tmpreaper):
    a writer-only lock file in the local lock folder must look used."""
    path = tmp_path / "outside" / "x.nii"  # (local lock folder)
    lockfile = lock_file(path)[0]
    lockfile.parent.mkdir(parents=True)
    lockfile.write_bytes(b"")
    if first:  # (signed once: the next hold writes in place)
        with FileLock(path, exclusive=True):
            pass
    os.utime(lockfile, (1000, 1000))
    if os.stat(lockfile).st_atime != 1000:
        pytest.skip("the filesystem does not keep atime")
    with FileLock(path, exclusive=True):
        assert os.stat(lockfile).st_atime > 1000
        assert os.stat(lockfile).st_mtime > 1000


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


# ----------------------------------------------------------------------
#   Resolved folders: cached, each hit checked by `os.stat`
# ----------------------------------------------------------------------


def resolved_key(path) -> str:
    """The alias key as it was, without cache: `realpath` of it all."""
    return unicodedata.normalize("NFC", os.path.realpath(path)).casefold()


def retarget_and_hold(link, target, path, held, release):
    """(In another process) point `link` at `target`, hold `path`."""
    tmp = Path(f"{link}.new")
    tmp.symlink_to(target, target_is_directory=True)
    os.replace(tmp, link)
    with FileLock(path, exclusive=True, timeout=SOON):
        held.set()
        release.wait(SOON)


@pytest.mark.skipif(WINDOWS, reason="a link to a folder is not replaced")
def test_link_retargeted_by_another_process(tmp_path):
    a, b = dataset(tmp_path / "A"), dataset(tmp_path / "B")
    link = tmp_path / "link"
    link.symlink_to(a, target_is_directory=True)
    # (this process resolved and cached the link: to A)
    with FileLock(link / "x.nii", exclusive=True) as lock:
        assert lock.lockfile.is_relative_to(a)
    assert str(link) in locks._real_dirs
    held, release = SPAWN.Event(), SPAWN.Event()
    proc = SPAWN.Process(
        target=retarget_and_hold,
        args=(link, b, b / "x.nii", held, release),
    )
    proc.start()
    try:
        assert held.wait(SOON)
        # the link names B now: its lock file, held by the other process
        lockfile, found = lock_file(link / "x.nii")
        assert found == b and lockfile.is_relative_to(b)
        with pytest.raises(LockTimeout):
            FileLock(link / "x.nii", timeout=0.2).acquire()
        with FileLock(a / "x.nii", exclusive=True, timeout=0) as lock:
            assert lock.locked
    finally:
        release.set()
        proc.join(SOON)
    assert proc.exitcode == 0


def test_folder_created_after_the_first_lock(tmp_path):
    ds, other = dataset(tmp_path / "DS"), dataset(tmp_path / "OTHER")
    folder = ds / "sub-01"
    # (missing: resolved, not cached)
    assert lock_file(folder / "x.nii")[0].is_relative_to(ds)
    with FileLock(folder / "x.nii", exclusive=True):
        pass
    assert str(folder) not in locks._real_dirs
    # created later, as a link to another dataset
    folder.symlink_to(other, target_is_directory=True)
    with FileLock(folder / "x.nii", exclusive=True) as lock:
        assert lock.lockfile.is_relative_to(other)
        assert not other_process_gets(other / "x.nii")
    # then a real folder in its place: resolved again
    folder.unlink()
    folder.mkdir()
    assert lock_file(folder / "x.nii")[0].is_relative_to(ds)
    assert locks._real_dirs[str(folder)][2] == os.path.realpath(folder)


def test_lock_folder_swapped_for_a_link(tmp_path):
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path, exclusive=True) as lock:
        lockfile = lock.lockfile
        assert entry_ident(lock)[2] == resolved_key(lockfile)
    folder = lockfile.parent
    assert str(folder) in locks._real_dirs
    # `locks/xx/` replaced by a link to a copy (another folder)
    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    shutil.rmtree(folder)
    folder.symlink_to(copy, target_is_directory=True)
    with FileLock(path, exclusive=True) as lock:
        assert entry_ident(lock)[2] == resolved_key(lockfile)
        assert resolved_key(lockfile).startswith(resolved_key(copy))
        assert not other_process_gets(path, exclusive=False)
    assert locks._real_dirs[str(folder)][2] == os.path.realpath(copy)


class Clock:
    """`locks.time`, with a `monotonic` that the test moves."""

    def __init__(self):
        self.now = time.monotonic()

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(locks, "time", clock)
    return clock


def fresh_lock_file(path, ds) -> Path:
    """The lock file of `path` in `ds`, all resolved again (no cache)."""
    real = os.path.realpath(path)
    key = Path(os.path.relpath(real, os.path.realpath(ds))).as_posix()
    digest = hashlib.sha256(locks._normalise(key).encode()).hexdigest()
    return ds / STATE_DIR / "locks" / digest[:2] / f"{digest}.lock"


def test_limitation_folder_moved_and_linked_back(tmp_path, clock):
    """
    The accepted limitation (`_real_dirs`): a folder moved, then a link
    to it in its place, keeps its (st_dev, st_ino), so its cached
    resolved path, for up to `_REAL_DIR_TTL`. A lock folder: only the
    alias key (in-process merging of spellings) is stale, the lock file
    is opened by its path, so the exclusion between processes holds. A
    data folder: its files keep the lock files of their old path, while
    a fresh process uses those of the new one, until the entry expires.
    """
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path, exclusive=True) as lock:
        lockfile = lock.lockfile
    folder, moved = lockfile.parent, tmp_path / "moved"
    folder.rename(moved)
    folder.symlink_to(moved, target_is_directory=True)
    with FileLock(path, exclusive=True) as lock:
        assert entry_ident(lock)[2] == resolved_key(folder.parent) + (
            os.sep + folder.name + os.sep + lockfile.name
        )  # (stale: not that of `moved`)
        assert not other_process_gets(path, exclusive=False)
        # (the file it locks is the moved one)
        assert entry_ident(lock)[:2] == locks._path_id(moved / lockfile.name)
    clock.now += locks._REAL_DIR_TTL  # (expired: resolved again)
    with FileLock(path) as lock:
        assert entry_ident(lock)[2] == resolved_key(lockfile)
    forget_datasets()  # (a new command resolves it again)
    with FileLock(path) as lock:
        assert entry_ident(lock)[2] == resolved_key(lockfile)
    # a data folder
    ds = tmp_path / "DS"
    (ds / "sub-01" / "anat").mkdir(parents=True)
    (ds / "arch").mkdir()
    leaf, deep = ds / "sub-01" / "x.json", ds / "sub-01" / "anat" / "y.json"
    warm = lock_file(leaf)[0], lock_file(deep)[0]
    assert warm == (fresh_lock_file(leaf, ds), fresh_lock_file(deep, ds))
    (ds / "sub-01").rename(ds / "arch" / "sub-01")
    # (the separator of the platform: Windows stores a relative target
    # as given, and "/" is not a separator when it follows the link)
    target = os.path.join("arch", "sub-01")
    (ds / "sub-01").symlink_to(target, target_is_directory=True)
    assert os.path.samefile(
        ds / "sub-01" / "anat", ds / "arch" / "sub-01" / "anat"
    )
    clock.now += locks._REAL_DIR_TTL / 2  # (within the time limit)
    within = lock_file(leaf)[0], lock_file(deep)[0]
    fresh = fresh_lock_file(leaf, ds), fresh_lock_file(deep, ds)
    assert fresh[0] != warm[0] and fresh[1] != warm[1]
    if WINDOWS:
        # With the target "arch/sub-01", Windows resolved them afresh:
        # likely a link it does not follow (`os.stat` fails: not cached,
        # `realpath` reads the link). A followed link gives the file index
        # of the moved folder, as for the lock folder above (stale there
        # on Windows too), but this is not yet seen on Windows: either is
        # accepted (fresh is the safe one)
        assert within in (warm, fresh)
    else:
        assert within == warm  # (stale)
    clock.now += locks._REAL_DIR_TTL / 2  # (expired)
    assert (lock_file(leaf)[0], lock_file(deep)[0]) == fresh


def test_resolved_folder_expires(tmp_path, clock, monkeypatch):
    folder = dataset(tmp_path / "DS") / "sub-01"
    folder.mkdir()
    calls = []
    spy(monkeypatch, os.path, "realpath", calls)
    for _ in range(3):
        assert locks._real_dir(str(folder)) == str(folder)
    assert calls == ["realpath"]
    clock.now += locks._REAL_DIR_TTL - 0.01
    locks._real_dir(str(folder))
    assert calls == ["realpath"]
    clock.now += 0.01  # (stored at the first call)
    locks._real_dir(str(folder))
    assert calls == ["realpath"] * 2
    assert locks._real_dirs[str(folder)][3] == clock.now
    locks._real_dir(str(folder))
    assert calls == ["realpath"] * 2


@pytest.mark.skipif(WINDOWS, reason="a link to a folder is not replaced")
@pytest.mark.parametrize(
    "is_dataset", [False, True], ids=["folder", "dataset"]
)
def test_link_retargeted_to_a_reused_inode(tmp_path, is_dataset):
    """
    A link to A is cached; A is deleted, B created (ext4 and tmpfs give
    it the inode number of A at once) and the link retargeted to B: the
    link has the (st_dev, st_ino) of the cached entry, but its resolved
    path is checked too. Else the lock files of A/ would be used (and A
    recreated by the lazy creation of the lock folder, for a dataset).
    """
    root = dataset(tmp_path / "D")
    a, b, cur = root / "A", root / "B", root / "cur"
    (a / STATE_DIR if is_dataset else a).mkdir(parents=True)
    cur.symlink_to("A", target_is_directory=True)
    path = cur / "f.json"
    with FileLock(path, exclusive=True) as lock:
        assert lock.lockfile.is_relative_to(a if is_dataset else root)
    inode = os.stat(a).st_ino
    shutil.rmtree(a)
    b.mkdir()  # (before its state folder: the inode of A, not of A/...)
    if is_dataset:
        (b / STATE_DIR).mkdir()
    if os.stat(b).st_ino != inode:
        shutil.rmtree(b)
        pytest.skip("the inode number of A is not reused here")
    cur.unlink()
    cur.symlink_to("B", target_is_directory=True)
    ds = b if is_dataset else root
    assert lock_file(path) == (fresh_lock_file(b / "f.json", ds), ds)
    with FileLock(path, exclusive=True) as lock:
        assert lock.lockfile == fresh_lock_file(b / "f.json", ds)
        assert not other_process_gets(b / "f.json", exclusive=False)
    assert not a.exists()
    assert locks._real_dirs[str(cur)][2] == str(b)


def with_ident(st, dev, ino):
    """An `os.stat_result` with another (st_dev, st_ino)."""
    fields = list(st[:10])
    fields[1], fields[2] = ino, dev
    return os.stat_result(fields)


def test_folder_without_inode_number_is_not_cached(tmp_path, monkeypatch):
    folder = dataset(tmp_path / "DS") / "sub-01"
    folder.mkdir()
    stat = os.stat

    def no_inode(p, *args, **kwargs):
        st = stat(p, *args, **kwargs)
        if os.fspath(p) == str(folder):
            return with_ident(st, st.st_dev, 0)
        return st

    monkeypatch.setattr(os, "stat", no_inode)
    for _ in range(2):
        assert locks._real_dir(str(folder)) == str(folder)
    assert str(folder) not in locks._real_dirs


@pytest.mark.parametrize("how", ["other", "missing"])
def test_resolved_folder_changed_meanwhile_is_not_cached(
    tmp_path, monkeypatch, how
):
    """`os.stat` of the resolved path: not the folder first seen."""
    folder = dataset(tmp_path / "DS") / "sub-01"
    folder.mkdir()
    link = tmp_path / "link"
    link.symlink_to(folder, target_is_directory=True)
    stat = os.stat

    def changed(p, *args, **kwargs):
        if os.fspath(p) == str(folder):
            if how == "missing":
                raise FileNotFoundError(errno.ENOENT, "gone", str(p))
            st = stat(p, *args, **kwargs)
            return with_ident(st, st.st_dev, st.st_ino + 1)
        return stat(p, *args, **kwargs)

    monkeypatch.setattr(os, "stat", changed)
    assert locks._real_dir(str(link)) == str(folder)
    assert str(link) not in locks._real_dirs


def test_resolved_folder_not_cached_across_forget(tmp_path, monkeypatch):
    """`forget_datasets` while a folder is resolved: not stored."""
    folder = dataset(tmp_path / "DS") / "sub-01"
    folder.mkdir()
    realpath = os.path.realpath

    def racing(p, *args, **kwargs):
        forget_datasets()  # (another thread)
        return realpath(p, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", racing)
    assert locks._real_dir(str(folder)) == str(folder)
    assert str(folder) not in locks._real_dirs
    monkeypatch.setattr(os.path, "realpath", realpath)
    locks._real_dir(str(folder))
    assert str(folder) in locks._real_dirs


def test_plan_not_cached_across_forget(tmp_path, monkeypatch):
    """`forget_datasets` while a dataset is looked up: not stored."""
    ds = dataset(tmp_path / "DS")
    folder = ds / "sub-01"
    folder.mkdir()
    is_state_dir = locks._is_state_dir

    def racing(p):
        forget_datasets()  # (another thread: a nearer state folder)
        return is_state_dir(p)

    monkeypatch.setattr(locks, "_is_state_dir", racing)
    assert locks._plan_of(str(folder))[0] == ds
    assert str(folder) not in locks._datasets
    monkeypatch.setattr(locks, "_is_state_dir", is_state_dir)
    assert locks._plan_of(str(folder))[0] == ds
    assert str(folder) in locks._datasets


def test_lock_file_that_is_a_link(tmp_path):
    path = dataset(tmp_path / "DS") / "x.nii"
    lockfile = lock_file(path)[0]
    lockfile.parent.mkdir(parents=True)
    target = tmp_path / "elsewhere.lock"
    target.write_bytes(b"")
    lockfile.symlink_to(target)
    with FileLock(path, exclusive=True) as lock:
        assert entry_ident(lock)[2] == resolved_key(target)
        assert not other_process_gets(path, exclusive=False)
    assert locks._alias_key(str(lockfile)) == resolved_key(lockfile)


def entry_ident(lock):
    return lock._entry.ident


def test_alias_key_is_that_of_realpath(tmp_path):
    ds = dataset(tmp_path / "DS")
    (tmp_path / "link").symlink_to(ds, target_is_directory=True)
    for path in (
        ds / "x.lock",
        tmp_path / "link" / "x.lock",
        tmp_path / "link" / "missing" / "x.lock",
        tmp_path / "link" / "sub" / ".." / "x.lock",
        tmp_path / "DS" / "Ünïcode.lock",
    ):
        for _ in range(2):  # (cold, then cached)
            assert locks._alias_key(str(path)) == resolved_key(path)


def test_stale_lock_file_drops_its_folder(tmp_path, monkeypatch):
    if WINDOWS:  # (no verification on Windows)
        return
    path = dataset(tmp_path / "DS") / "x.nii"
    with FileLock(path):
        pass
    folder = str(lock_file(path)[0].parent)
    assert folder in locks._real_dirs
    path_id, dropped = locks._path_id, []
    forget = locks._forget_real_dir

    def stale_once(p):
        if not dropped:
            return (0, 0)
        return path_id(p)

    monkeypatch.setattr(locks, "_path_id", stale_once)
    monkeypatch.setattr(
        locks, "_forget_real_dir", lambda f: dropped.append(f) or forget(f)
    )
    with FileLock(path, exclusive=True) as lock:
        assert lock.locked
    assert dropped == [folder]


def test_forget_datasets_drops_resolved_folders(tmp_path):
    path = dataset(tmp_path / "DS") / "sub-01" / "x.nii"
    path.parent.mkdir()
    with FileLock(path):
        pass
    assert locks._real_dirs
    forget_datasets()
    assert not locks._real_dirs


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork on Windows")
@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_forked_child_starts_without_resolved_folders(tmp_path):
    path = dataset(tmp_path / "DS") / "sub-01" / "x.nii"
    path.parent.mkdir()
    with FileLock(path):
        pass
    assert locks._real_dirs
    pid = os.fork()
    if pid == 0:  # pragma: no cover (child)
        try:
            empty = not locks._real_dirs and not locks._datasets
            with FileLock(path, exclusive=True, timeout=5):
                pass
            os._exit(0 if empty else 1)
        except BaseException:  # noqa
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0


def test_resolved_folders_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, "_REAL_DIR_CACHE_SIZE", 3)
    ds = dataset(tmp_path / "DS")
    for i in range(6):
        (ds / f"sub-{i}").mkdir()
        with FileLock(ds / f"sub-{i}" / "x.nii"):
            pass
    assert len(locks._real_dirs) == 3


def test_warm_locks_call_realpath_nowhere(tmp_path, monkeypatch):
    """
    Regression guard: once the folders of the files and of their lock
    files are resolved, an acquisition calls neither `os.path.realpath`
    nor any filesystem function under the module's locks.
    """
    ds = dataset(tmp_path / "DS")
    folder = ds / "rawbids" / "sub-01" / "func"
    folder.mkdir(parents=True)
    paths = [folder / f"sub-01_run-{i}_bold.json" for i in range(40)]

    def hold_all():
        for path in paths:
            with FileLock(path.with_name(path.name + ".download"), True, 0):
                with FileLock(path, exclusive=True):
                    pass
            with FileLock(path):
                pass

    hold_all()  # (cold)
    calls = []

    def guard(name, fn):
        def wrapper(*args, **kwargs):
            calls.append(name)
            assert not locks._registry_lock.locked(), name
            assert not locks._datasets_lock.locked(), name
            return fn(*args, **kwargs)

        return wrapper

    for name in ("stat", "lstat", "listdir", "mkdir", "open"):
        monkeypatch.setattr(os, name, guard(name, getattr(os, name)))
    monkeypatch.setattr(
        os.path, "realpath", guard("realpath", os.path.realpath)
    )
    hold_all()
    assert "realpath" not in calls
    assert "listdir" not in calls and "mkdir" not in calls
    # per acquisition: the folder of the file and of its lock file (one
    # `stat` each), the lock file (`lstat`, then a verification `stat`)
    assert calls.count("open") == 3 * len(paths)
    assert calls.count("stat") == (2 if WINDOWS else 3) * 3 * len(paths)
    assert calls.count("lstat") == 3 * len(paths)


def test_threads_resolving_one_folder(tmp_path):
    ds = dataset(tmp_path / "DS")
    folder = ds / "sub-01"
    folder.mkdir()
    barrier, errors = threading.Barrier(8), []

    def work(k):
        try:
            barrier.wait(SOON)
            for i in range(30):
                with FileLock(folder / f"x{i % 5}.nii", exclusive=k % 2):
                    time.sleep(0)
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(SOON)
    assert not errors
    assert locks._real_dirs[str(folder)][2] == os.path.realpath(folder)


# ----------------------------------------------------------------------
#   The lock file on strings: the same as the pathlib reference
# ----------------------------------------------------------------------

NFD = unicodedata.normalize("NFD", "Région-é")


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """Datasets, nested sites, links, and a folder outside any dataset."""
    ds = dataset(tmp_path / "DS")
    site = dataset(ds / "Site-A")
    (ds / "rawbids" / "sub-01" / "anat").mkdir(parents=True)
    (site / "sub-02").mkdir()
    (ds / NFD).mkdir()
    (tmp_path / "outside" / "sub").mkdir(parents=True)
    (tmp_path / "link").symlink_to(ds, target_is_directory=True)
    (ds / "inner-link").symlink_to(site / "sub-02", target_is_directory=True)
    (ds / "out-link").symlink_to(tmp_path / "outside")
    monkeypatch.chdir(ds / "rawbids")
    return tmp_path


CASES = {
    "dataset root": "DS/README",
    "the dataset itself": "DS",
    "state folder": "DS/.brainspresso/orig/participants.tsv",
    "nested": "DS/rawbids/sub-01/anat/sub-01_T1w.nii.gz",
    "missing folders": "DS/rawbids/sub-09/ses-1/func/x_bold.json",
    "download": "DS/rawbids/sub-01/anat/sub-01_T1w.nii.gz.download",
    "dot-dot": "DS/rawbids/sub-01/../sub-01/anat/x.json",
    "dot-dot above": "DS/rawbids/../../DS/README",
    "link to the dataset": "link/rawbids/sub-01/anat/x.json",
    "link inside": "DS/inner-link/x.json",
    "link outside": "DS/out-link/sub/x.json",
    "NFD name": f"DS/{NFD}/{NFD}.json",
    "upper case": "DS/RAWBIDS/Sub-01/X.JSON",
    "backslash": "DS/rawbids/sub-01\\anat\\x.json",
    "nested site": "DS/Site-A/sub-02/x.json",
    "site through a link": "link/Site-A/sub-02/x.json",
    "outside": "outside/sub/x.json",
    "outside, missing": "outside/none/x.json",
    "relative": "sub-01/anat/x.json",
    "relative dot-dot": "../README",
    "relative dot": "./sub-01/./anat/x.json",
    "file system root": os.sep,
}


@pytest.mark.parametrize("case", CASES, ids=list(CASES))
@pytest.mark.parametrize("kind", ["str", "Path"])
def test_lock_path_is_that_of_the_reference(tree, case, kind):
    given = CASES[case]
    if not os.path.isabs(given) and not case.startswith("relative"):
        given = os.path.join(tree, given)
    path = Path(given) if kind == "Path" else given
    forget_datasets()
    cold = locks._lock_path(path)
    forget_datasets()
    expected, dataset_ = locks._lock_file_reference(path)
    assert cold == (str(expected), dataset_)
    for _ in range(2):  # (cached)
        got, found = locks._lock_path(path)
        assert isinstance(got, str)
        assert got == str(expected)
        assert found == dataset_
        assert lock_file(path) == (expected, dataset_)
    if case in ("nested", "link to the dataset", "upper case"):
        assert found == tree / "DS"


# Lock files of fixed paths relative to a dataset, as computed by the
# code before issue #77 (`origin/main`): processes of every version must
# agree on them (a bug shared by `_lock_path` and `_lock_file_reference`
# would move them)
FROZEN = {
    "README": (
        "711a6108ba2ce6ca93dd47d6817f2361db10d8ab6eec89460b2dfc2c325efabe"
    ),
    "rawbids/sub-01/anat/sub-01_T1w.nii.gz": (
        "79b08bb17f1901133d38c569e0c2dc3a9e1c48f0dfe7b9f8e31c020e42958d9e"
    ),
    "rawbids/sub-01/anat/sub-01_t1w.nii.gz": (
        "79b08bb17f1901133d38c569e0c2dc3a9e1c48f0dfe7b9f8e31c020e42958d9e"
    ),
    "rawbids/sub-01/anat/sub-01_T1w.nii.gz.download": (
        "d0acedd0a13970d04eaf5e2adad6f64424d4bcda403d14e5e881af3ef43ba6f0"
    ),
    f"{NFD}/{NFD}.json": (
        "be73c3d6bb51ddf2918335bdd0d9ddc03263a9cd5cb356b4de9d0b6eb861d1c8"
    ),
    "RAWBIDS/Sub-01/X.JSON": (
        "69e7a77dd288e6dc78e87c1e87f6d0aee739b668e1d76e1354591c0128c3be3b"
    ),
}


@pytest.mark.parametrize("relative", FROZEN, ids=list(range(len(FROZEN))))
def test_lock_file_names_are_frozen(tmp_path, relative):
    ds = dataset(tmp_path / "DS")
    digest = FROZEN[relative]
    expected = ds / STATE_DIR / "locks" / digest[:2] / f"{digest}.lock"
    for _ in range(2):  # (cold, then cached)
        assert lock_file(ds / relative) == (expected, ds)
        assert locks._lock_file_reference(ds / relative) == (expected, ds)
    # (the NFC spelling of the NFD name)
    nfc = unicodedata.normalize("NFC", relative)
    assert lock_file(ds / nfc) == (expected, ds)


def test_lock_path_of_names_on_windows(tree, monkeypatch):
    """A name that pathlib reads as a drive: the reference itself."""
    calls = []
    reference = locks._lock_file_reference
    monkeypatch.setattr(locks, "_WINDOWS", True)
    monkeypatch.setattr(
        locks,
        "_lock_file_reference",
        lambda p: calls.append(p) or reference(p),
    )
    path = tree / "DS" / "x.json:stream"
    assert locks._lock_path(path)[0] == str(reference(path)[0])
    assert calls == [path]


def test_nested_site_created_later_moves_the_plan(tree):
    path = tree / "DS" / "rawbids" / "sub-01" / "anat" / "x.json"
    assert locks._lock_path(path)[1] == tree / "DS"
    FlatLayout(tree / "DS" / "rawbids").ensure_state()  # (forgets)
    lockfile, found = locks._lock_path(path)
    assert found == tree / "DS" / "rawbids"
    assert lockfile == str(locks._lock_file_reference(path)[0])


def make_state_folder(folder):
    (Path(folder) / STATE_DIR / "locks").mkdir(parents=True)


def test_dataset_miss_is_not_cached(tmp_path):
    root = tmp_path / "DS"
    path = root / "sub-01" / "x.nii"
    path.parent.mkdir(parents=True)
    with FileLock(path, exclusive=True) as lock:  # (outside: a miss)
        assert tmp_path / "local-locks" in lock.lockfile.parents
    assert not locks._datasets
    # another process makes it a dataset
    proc = SPAWN.Process(target=make_state_folder, args=(root,))
    proc.start()
    proc.join(SOON)
    assert proc.exitcode == 0
    lockfile, found = lock_file(path)
    assert found == root and lockfile.is_relative_to(root / STATE_DIR)
    with FileLock(path, exclusive=True) as lock:
        assert lock.lockfile == lockfile
        assert not other_process_gets(path, exclusive=False)


def warm_stress_worker(names, spellings, rounds, seed, errors):
    rng = random.Random(seed)
    for base in spellings:  # (warm caches: every folder resolved)
        for name in names:
            with FileLock(Path(base) / name, timeout=SOON):
                pass

    def thread(k):
        for _ in range(rounds):
            name = rng.choice(names)
            base = Path(rng.choice(spellings))
            data = base / name
            try:
                if rng.random() < 0.5:
                    with FileLock(data, exclusive=True, timeout=SOON):
                        n = int(data.read_text().split()[0]) + 1
                        with open(data, "w") as f:  # (not atomic)
                            f.write(f"{n}\n")
                            f.flush()
                            time.sleep(0.0005)
                            f.write(f"{n}\n")
                else:
                    with FileLock(data, timeout=SOON):
                        lines = data.read_text().split()
                        if len(lines) != 2 or lines[0] != lines[1]:
                            errors.put(f"torn read of {name}: {lines}")
            except Exception as e:
                errors.put(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=thread, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def test_stress_with_warm_caches(tmp_path):
    """Processes and threads, through links (resolved, cached)."""
    ds = dataset(tmp_path / "DS")
    folder = ds / "rawbids" / "sub-01"
    folder.mkdir(parents=True)
    (tmp_path / "link").symlink_to(ds, target_is_directory=True)
    (ds / "short").symlink_to(folder, target_is_directory=True)
    names = [f"x{i}.json" for i in range(4)]
    for name in names:
        (folder / name).write_text("0\n0\n")
    spellings = [
        str(folder),
        str(tmp_path / "link" / "rawbids" / "sub-01"),
        str(ds / "short"),
        str(ds / "rawbids" / "sub-01" / ".." / "sub-01"),
    ]
    errors = SPAWN.Queue()
    procs = [
        SPAWN.Process(
            target=warm_stress_worker,
            args=(names, spellings, 40, seed, errors),
        )
        for seed in range(4)
    ]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(SOON * 3)
        assert proc.exitcode == 0
    found = []
    while not errors.empty():
        found.append(errors.get())
    assert not found, found[:5]
    lockfiles = {lock_file(Path(s) / names[0])[0] for s in spellings}
    assert len(lockfiles) == 1


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork on Windows")
@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_forked_child_computes_the_same_lock_files(tmp_path):
    ds = dataset(tmp_path / "DS")
    (ds / "sub-01").mkdir()
    path = ds / "sub-01" / "x.nii"
    lockfile = lock_file(path)[0]
    assert locks._datasets and locks._real_dirs  # (warm)
    held = FileLock(path, exclusive=True).acquire()
    try:
        pid = os.fork()
        if pid == 0:  # pragma: no cover (child)
            try:
                cold = not locks._datasets and not locks._real_dirs
                same = lock_file(path)[0] == lockfile
                try:  # (the parent holds it: it is excluded)
                    FileLock(path, timeout=0.2).acquire()
                    excluded = False
                except LockTimeout:
                    excluded = True
                os._exit(0 if cold and same and excluded else 1)
            except BaseException:  # noqa
                os._exit(2)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
    finally:
        held.release()
