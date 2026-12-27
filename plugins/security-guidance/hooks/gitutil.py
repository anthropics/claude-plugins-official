# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
Leaf git/subprocess helpers and diff parsing for the security-guidance plugin.

Everything here is a thin wrapper over ``git``/``subprocess`` plus pure
diff-text parsing and source-file classification. None of these functions
reference any name that the test suite monkeypatches on
``security_reminder_hook`` and then calls *through* another function in this
module — that property is what makes them safe to live in their own module
while still being re-exported (so tests that patch ``hook._git_toplevel`` and
then call a handler in ``security_reminder_hook`` continue to see the patched
binding).

Functions that DO compose patched leaves (``compute_v2_review_set``,
``_list_untracked``, ``_append_reviewed_shas``) deliberately remain in
``security_reminder_hook.py`` for that reason.
"""
import codecs
import collections
import contextlib
import errno
import hashlib
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

from _base import _is_link, debug_log
from extensibility import _same_dir


def _git_program(windows=os.name == "nt"):
    """How to start git. On Windows a bare name is looked up in the process's
    working directory before PATH, and the hooks run in the project, so a
    `git.exe` there would start in place of the installed one. Name the first
    git.exe on PATH instead, leaving out relative entries, the working
    directory, and folders inside the project (unless the project holds the
    home folder, and with it the user's own tools). With none, a path that
    does not exist: git is reported missing, as it would be anywhere else."""
    if not windows:
        return "git"
    def norm(p):
        return os.path.normcase(os.path.normpath(p))
    try:
        cwd = norm(os.getcwd())
    except OSError:
        cwd = ""
    home = norm(os.path.expanduser("~")) + os.sep
    roots = [norm(r) for r in (cwd, os.environ.get("CLAUDE_PROJECT_DIR")) if r]
    roots = [r.rstrip(os.sep) + os.sep for r in roots if not home.startswith(r.rstrip(os.sep) + os.sep)]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not os.path.isabs(d) or norm(d) == cwd:
            continue
        if any((norm(d) + os.sep).startswith(r) for r in roots):
            continue
        path = os.path.join(d, "git.exe")
        if os.path.isfile(path):
            return path
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "git.exe")


GIT_CMD = [
    _git_program(),
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null",
    # core.quotePath=false: emit raw UTF-8 in path-emitting commands instead
    # of C-quoting non-ASCII bytes (default `"\\303\\201vila/..."` vs
    # `Ávila/...`). Downstream parsers — both ours (parse_diff_into_files,
    # extract_file_paths_from_diff) and Python stdlib (os.path.isabs,
    # os.path.join) — expect raw paths and silently drop / mishandle the
    # quoted form. Adding the flag globally to GIT_CMD covers every
    # subprocess.run site that uses the splat — diff feeders, rev-parse
    # path queries (--show-toplevel, --git-dir, --git-common-dir),
    # reflog %gs subjects, ls-files, status, etc. — without per-site
    # flag duplication. See #2082, #2099.
    "-c", "core.quotePath=false",
    # A work-tree `git diff` that meets stat-stale entries (mtime changed,
    # content same) rewrites the index under index.lock, GIT_OPTIONAL_LOCKS or
    # not. Off, every diff here only reads the index, so none needs a copy.
    "-c", "diff.autoRefreshIndex=false",
    # The diff parsers read `diff --git a/<old> b/<new>` headers. A user's
    # diff.mnemonicPrefix (c/ w/ i/), diff.noprefix or diff.srcPrefix /
    # diff.dstPrefix changes that shape, and every file would be dropped.
    "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.noprefix=false",
    "-c", "diff.srcPrefix=a/",
    "-c", "diff.dstPrefix=b/",
    # A directory with its own `.git` inside the work tree (a submodule, a
    # vendored checkout, an unpacked archive) is another repository with its
    # own config. To report it as modified, or to show its changes inline
    # (diff.submodule=diff), git starts a second git inside it, which reads
    # that config and runs the commands it names. Such a directory is left
    # out of the review set, and so is a commit that moves one. See also
    # _drop_gitlinks for the commands that take no such setting.
    "-c", "diff.ignoreSubmodules=all",
    "-c", "diff.submodule=short",
    # `git log` and `git show` print commit metadata for the hooks to parse.
    # With log.showSignature set they would also verify each signed commit,
    # adding lines to the output and starting the program gpg.program names.
    "-c", "log.showSignature=false",
    # A `git show` without a format takes format.pretty, whose %G? verifies
    # the signature too.
    "-c", "format.pretty=medium",
    # See SAFE_GIT_CONFIG. Git before 2.31 does not read the variables that
    # carry it.
    "-c", "gc.auto=0",
    "-c", "maintenance.auto=false",
    "-c", "fetch.writeCommitGraph=false",
]

# diff.ignoreSubmodules is a default that the repository's own settings for
# one submodule (.gitmodules, submodule.<name>.ignore) override. The option
# cannot be overridden. Pass it to every `git status` and work-tree `git diff`.
IGNORE_SUBMODULES = "--ignore-submodules=all"

SAFE_GIT_CONFIG = (
    ("core.fsmonitor", "false"),
    ("core.hooksPath", "/dev/null"),
    ("diff.ignoreSubmodules", "all"),
    ("diff.submodule", "short"),
    ("log.showSignature", "false"),
    ("format.pretty", "medium"),
    ("safe.bareRepository", "explicit"),
    # In a partial clone, a command that reads an object can start a fetch.
    # A fetch ends with automatic maintenance, and may write a commit-graph.
    ("gc.auto", "0"),
    ("maintenance.auto", "false"),
    ("fetch.writeCommitGraph", "false"),
)

# The hook's git runs in the background beside the session's own git. Without
# this, `git status` holds .git/index.lock while it writes back a refreshed
# index: a concurrent `git add` fails, and a timeout kill leaves the lock.
SAFE_GIT_ENV = {
    "GIT_OPTIONAL_LOCKS": "0",
}


def git_config_env(pairs, base=None):
    base = os.environ if base is None else base
    try:
        n = max(0, int(base.get("GIT_CONFIG_COUNT") or 0))
    except (TypeError, ValueError):
        n = 0
    env = {}
    for i, (k, v) in enumerate(pairs, start=n):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    env["GIT_CONFIG_COUNT"] = str(n + len(pairs))
    return env


def apply_safe_git_env():
    os.environ.update(git_config_env(SAFE_GIT_CONFIG))
    os.environ.update(SAFE_GIT_ENV)


def index_entry_count(path):
    """The entry count in an index file's header (signature, version, count),
    or None if it cannot be read. A split or sparse index holds fewer entries
    than the repository has tracked files."""
    try:
        with open(path, "rb") as f:
            header = f.read(12)
    except OSError:
        return None
    if header[:4] == b"DIRC" and len(header) == 12:
        return int.from_bytes(header[8:12], "big")
    return None


def windows_drive_mount(path, mountinfo):
    """Whether `path` is on a Windows drive mounted into WSL, given the text
    of /proc/self/mountinfo. Every file status there is a round trip to the
    Windows host."""
    best, best_type = "", ""
    for line in mountinfo.splitlines():
        # id parent dev root mountpoint options [tags] - fstype source options
        before, _, after = line.partition(" - ")
        fields, tail = before.split(), after.split()
        if len(fields) < 5 or not tail:
            continue
        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        inside = path == point or path.startswith(point.rstrip("/") + "/")
        if inside and len(point) >= len(best):
            best, best_type = point, tail[0]
    return best_type in ("9p", "drvfs", "virtiofs")


def on_windows_drive(path):
    """windows_drive_mount for this machine. False anywhere but WSL."""
    try:
        with open("/proc/sys/kernel/osrelease") as f:
            if "microsoft" not in f.read().lower():
                return False
        with open("/proc/self/mountinfo") as f:
            return windows_drive_mount(os.path.realpath(path), f.read())
    except (OSError, ValueError):
        return False


_OBJECT_ID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def is_object_id(value):
    """True for a full object id (SHA-1 or SHA-256) and nothing else."""
    return isinstance(value, str) and bool(_OBJECT_ID_RE.fullmatch(value))


def is_revision(value):
    """True for what can be a revision name."""
    return isinstance(value, str) and bool(value) and not value.startswith("-")


def _git_rev_parse_head(cwd):
    """Return the current HEAD SHA, or None if not a git repo / no commits."""
    try:
        # See #2099: text=True on Windows cp1252 crashes the reader thread on
        # any UTF-8 byte undefined in cp1252 (e.g. via a git error message
        # referencing a non-ASCII filename in stderr). stdout is a SHA so it
        # IS safe; stderr is not. capture_output=True with bytes-by-default
        # never decodes, so the reader thread can't crash.
        result = subprocess.run(
            [*GIT_CMD, "rev-parse", "HEAD"],
            cwd=cwd, capture_output=True, timeout=5
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.decode("utf-8", errors="replace").strip()
        return None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None




def _find_git_index(cwd):
    """
    Find the real index file for a git repo. Handles worktrees where .git
    is a file pointing to the main repo's gitdir.
    Returns the absolute path to the index file, or None.
    """
    try:
        # See #2099: stdout here is a PATH which can contain non-ASCII bytes
        # (e.g. C:\אבטחה\repo\.git). text=True decodes via cp1252 strict on
        # Windows → crashes the reader thread → returns stdout=None →
        # caller does .strip() on None → AttributeError. Decode manually.
        result = subprocess.run(
            [*GIT_CMD, "rev-parse", "--git-dir"],
            cwd=cwd, capture_output=True, timeout=5
        )
        if result.returncode != 0:
            return None
        git_dir = result.stdout.decode("utf-8", errors="replace").strip()
        if not os.path.isabs(git_dir):
            git_dir = os.path.join(cwd, git_dir)
        index_path = os.path.join(git_dir, "index")
        return index_path if os.path.isfile(index_path) else None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


def _find_git_index_and_top(cwd):
    """_find_git_index plus the work tree's top directory, from one git
    call. (None, None) when either is missing: no index file, a bare
    repository, or a `cwd` inside the git directory."""
    try:
        result = subprocess.run(
            [*GIT_CMD, "rev-parse", "--git-dir", "--show-toplevel"],
            cwd=cwd, capture_output=True, timeout=5
        )
        if result.returncode != 0:
            return None, None
        # Paths as bytes from git: decode by hand (see _find_git_index).
        out = result.stdout.decode("utf-8", errors="replace")
        parts = out[:-1].split("\n") if out.endswith("\n") else []
        if len(parts) != 2 or not all(parts):
            # A newline in one of the paths: ask for them one at a time.
            index_path, top = _find_git_index(cwd), _git_toplevel(cwd)
            return (index_path, top) if index_path and top else (None, None)
        git_dir, top = parts
        if not os.path.isabs(git_dir):
            git_dir = os.path.join(cwd, git_dir)
        index_path = os.path.join(git_dir, "index")
        if not os.path.isfile(index_path):
            return None, None
        return index_path, top
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None, None


def _diff_pathspec(cwd, paths):
    """Convert absolute touched-paths to repo-relative pathspec args for
    git diff. Paths outside cwd (e.g. ~/.claude/…) are dropped. Returns the
    list to splice after `--`, or [] for an unrestricted diff. realpath both
    sides so the macOS /var ↔ /private/var symlink doesn't make in-repo
    paths look external."""
    if not paths:
        return []
    cwd_abs = os.path.realpath(cwd)
    rel = []
    for p in paths:
        try:
            r = os.path.relpath(os.path.realpath(p), cwd_abs)
        except ValueError:
            continue
        # `..` is the parent folder; `..name` is a file in this one.
        if r == os.pardir or r.startswith(os.pardir + os.sep):
            continue
        rel.append(r)
    return ["--"] + rel if rel else []


# Bytes of file paths per git call once a path list has proved too long for
# one command. Windows caps a whole command line at 32,767 characters;
# elsewhere the limit is about 1 MB (macOS) or 2 MB (Linux), environment
# included.
_MAX_PATH_ARGS_BYTES = (
    20000 if sys.platform in ("win32", "cygwin", "msys") else 500000)
# More commands than this and the path list is not worth diffing: each one
# matches its paths against the whole index, and a set that large is thrown
# away as pathological after the diff anyway.
_MAX_PATH_BATCHES = 4


def _arg_cost(path):
    # The exec limit also counts a terminator and a pointer per argument.
    return len(os.fsencode(path)) + 9


def _path_args_budget(env=None):
    """_MAX_PATH_ARGS_BYTES, or less where this system's own limit is lower
    (a small stack limit, a BSD, a very large environment). Half of what the
    system leaves after the environment, so the rest of the command fits."""
    try:
        arg_max = os.sysconf("SC_ARG_MAX")
    except (AttributeError, ValueError, OSError):
        return _MAX_PATH_ARGS_BYTES
    env_bytes = sum(len(k) + len(v) + 2 for k, v in (env or os.environ).items())
    return min(_MAX_PATH_ARGS_BYTES, max(4096, (arg_max - env_bytes) // 2))


def _path_batches(paths, budget=None):
    if budget is None:
        budget = _MAX_PATH_ARGS_BYTES
    batch, size = [], 0
    for p in paths:
        n = _arg_cost(p)
        if batch and size + n > budget:
            yield batch
            batch, size = [], 0
        batch.append(p)
        size += n
    if batch:
        yield batch


# Why a path list too long for one command left the last get_git_diff call
# without a diff, for the Stop review's skip reason: "gave_up" (still too
# long once cut down) or "none_reviewable".
_path_list_too_long = set()

# A failed `git add --intent-to-add` during this hook run, for the Stop hook's
# metrics: kind * 100000 + the paths the add was given. One number because a
# review row is near CC's key cap. kind: 1 git could not write the empty blob
# to the object store and the retry failed too, 2 any other git error, 3
# timeout, 4 the retry with a private object directory worked, 5 there was no
# index copy without nested repositories to add them to, 6 git did not say where
# the index is. A git that speaks another language reports a failed retry as 2. But for 4 the new
# files are not in the diff, so a turn that only added files looks like a turn
# with no changes. `left_out` says so for the last get_git_diff alone: the code
# stays set through a fallback diff that worked.
_add_failed = {"code": 0, "left_out": False}

# Next to an index copy: where a retried `git add -N` stores the empty blob.
_OBJECTS_DIR_SUFFIX = ".objects"


def _too_many_args(e):
    """The OS refused to start the command because its arguments are too
    long. Windows reports ERROR_FILENAME_EXCED_RANGE, which Python turns into
    a FileNotFoundError."""
    return e.errno == errno.E2BIG or getattr(e, "winerror", None) == 206


def _run_captured(cmd, timeout, **kwargs):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, **kwargs)


def _run_git_on_review_paths(args, paths, timeout, run=_run_captured, **kwargs):
    """Run `git <args> -- <paths>` for the Stop review; return the results.
    `run(cmd, timeout, **kwargs)` starts each command (_run_diff_bounded for
    the diff, so its output is never held whole).

    One command with every path whenever the OS takes it. When the OS refuses
    the argument list as too long, only reviewable source paths are kept (the
    review drops the rest from the diff anyway) and they go out in as few
    commands as they need, all within `timeout` seconds together. If even
    those need more than _MAX_PATH_BATCHES commands, the refusal is raised
    again.

    Secret-shaped paths that are gone from the work tree go into every one
    of those commands: `git diff` must still pair a rename away from such a
    name, or the secret's content would show as a new source file. A new file
    that only resembles the secret may be paired with it too and left out of
    the review. Any other rename is paired only when both of its paths are
    reviewable source and in the same command; otherwise it shows as a delete
    or an add.

    Every path is taken as a file name, not as a pattern.
    """
    cmd = [*GIT_CMD, *args, "--"]
    paths = list(paths)
    # None is the hook's own environment; {} would be an empty one.
    env = kwargs.get("env")
    kwargs["env"] = _literal_paths_env(os.environ if env is None else env)
    deadline = time.monotonic() + timeout
    try:
        return [run(cmd + paths, timeout, **kwargs)]
    except OSError as e:
        if not _too_many_args(e):
            raise
        too_long = e
    budget = _path_args_budget(kwargs.get("env"))
    batches = list(_path_batches(
        [p for p in paths if _is_reviewable_source(p)], budget))
    root = kwargs.get("cwd") or os.getcwd()
    secret = [p for p in paths if _holds_secrets(p)
              and not os.path.lexists(os.path.join(root, p))]
    debug_log(f"git {args[0]}: {len(paths)} paths do not fit one command; "
              f"{len(batches)} command(s) for the reviewable ones")
    # The secret-shaped paths ride along with every batch, so they get a
    # small share of a command of their own.
    if sum(map(_arg_cost, secret)) > budget // 4:
        # A folder of test certificates can go without its names.
        origins = set(_secret_rename_origins.values())
        secret = [p for p in secret if _is_secret_shaped(p) or p.replace(os.sep, "/") in origins]
    if (len(batches) > _MAX_PATH_BATCHES
            or sum(map(_arg_cost, secret)) > budget // 4):
        raise too_long
    cmd += secret
    results = []
    for batch in batches:
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(cmd, timeout)
        results.append(run(cmd + batch, left, **kwargs))
    return results


_TEMP_INDEX_PREFIX = "security_hook_idx_"
# A copy is named <prefix>pid<hook pid>_<8 random chars>, so a later run can
# tell that the hook which made it is gone. Names from earlier releases have
# only the 8 random characters and never match.
_OWNER_PID = re.compile(re.escape(_TEMP_INDEX_PREFIX) + r"pid(\d+)_[^.]{8}(?:\.|$)")
# A live copy is in use for under a minute (a couple of bounded git calls), so
# anything this old belongs to a run that was killed.
_TEMP_INDEX_STALE_S = 1800
# Unlinking index-sized files is slow; a large backlog drains over several
# calls instead of stalling one hook past its timeout.
_SWEEP_BUDGET_S = 2


def _owner_is_gone(name):
    """True when `name` records the pid of the hook that made it and no such
    process exists. A reused pid reads as alive: the file then waits for the
    age limit. Never probes on Windows, where os.kill would end the process."""
    if not hasattr(os, "getuid"):
        return False
    m = _OWNER_PID.match(name)
    if not m:
        return False
    try:
        os.kill(int(m.group(1)), 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError, ValueError):
        return False
    return False


def _sweep_stale_indexes(dirpath, uid):
    """Delete index copies in `dirpath` that a killed run left behind, and
    their private object directories. Only regular files and directories owned
    by `uid` (None: no ownership check) are touched.

    A copy goes as soon as the hook that made it is gone: a killed hook can
    leave one per run, and index-sized files fill a disk long before the age
    limit. The age limit covers names without a pid and reused pids.

    Age is the newer of mtime and ctime: a copy keeps .git/index's mtime,
    which may be days old, so mtime alone would delete a file that another
    running hook is still using."""
    import stat
    import time
    cutoff = time.time() - _TEMP_INDEX_STALE_S
    deadline = time.monotonic() + _SWEEP_BUDGET_S
    try:
        names = os.listdir(dirpath)
    except OSError:
        return
    for name in names:
        if not name.startswith(_TEMP_INDEX_PREFIX):
            continue
        p = os.path.join(dirpath, name)
        try:
            st = os.lstat(p)
            is_dir = stat.S_ISDIR(st.st_mode) and name.endswith(_OBJECTS_DIR_SUFFIX)
            if not (is_dir or stat.S_ISREG(st.st_mode)):
                continue
            if uid is not None and st.st_uid != uid:
                continue
            if max(st.st_mtime, st.st_ctime) < cutoff or _owner_is_gone(name):
                if is_dir:
                    _remove_objects_dir(p)
                else:
                    os.unlink(p)
                if time.monotonic() > deadline:
                    return
        except OSError:
            pass


def _sweep_stale_stash_indexes(real_index):
    """Delete `<index>.stash.<pid>` files a killed `git stash create` left
    next to the real index. Releases before 2.0.10 ran it there, so a clone
    can hold hundreds, each the size of the index, and nothing else removes
    them. Only our own regular files past the age limit go: git keeps one for
    seconds. `index.lock` is never touched; a live git may hold it."""
    import stat
    import time
    uid = os.getuid() if hasattr(os, "getuid") else None
    cutoff = time.time() - _TEMP_INDEX_STALE_S
    deadline = time.monotonic() + _SWEEP_BUDGET_S
    dirpath = os.path.dirname(real_index)
    stale = re.compile(re.escape(os.path.basename(real_index)) + r"\.stash\.\d+$")
    try:
        names = os.listdir(dirpath)
    except OSError:
        return
    for name in names:
        if not stale.match(name):
            continue
        p = os.path.join(dirpath, name)
        try:
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                continue
            if uid is not None and st.st_uid != uid:
                continue
            if max(st.st_mtime, st.st_ctime) < cutoff:
                os.unlink(p)
                if time.monotonic() > deadline:
                    return
        except OSError:
            pass


# Index copies this process has made and not yet removed.
_live_copies = set()

# A hook working on a copy needs up to three times the index's size for a
# moment (the copy, and git's rewrite and stash index next to it). With many
# agents in one clone that alone can fill a disk, so only so many hooks per
# user work on a copy at once; the others wait, then go without.
_MAX_LIVE_COPIES = 8
_SLOT_WAIT_S = 5


def _copy_slots(tmpdir, index_bytes):
    """How many hooks may work on a copy at once: what fits into a quarter of
    the free space at three times the index each, from 1 to
    _MAX_LIVE_COPIES."""
    import shutil
    try:
        free = shutil.disk_usage(tmpdir).free
    except OSError:
        return 1
    return max(1, min(_MAX_LIVE_COPIES, free // (12 * max(index_bytes, 1))))


@contextlib.contextmanager
def _copy_slot(tmpdir, index_bytes=0):
    """Hold one of the copy slots; yields False when none came free in
    _SLOT_WAIT_S. A slot is an flock, so the kernel frees it when its holder
    dies, however it dies. No cap without flock or a private dir."""
    import time
    try:
        import fcntl
    except ImportError:
        fcntl = None
    if fcntl is None or tmpdir is None:
        yield True
        return
    deadline = time.monotonic() + _SLOT_WAIT_S
    held = None
    while held is None:
        for i in range(_copy_slots(tmpdir, index_bytes)):
            try:
                fd = os.open(os.path.join(tmpdir, f"slot{i}.lock"),
                             os.O_RDWR | os.O_CREAT, 0o600)
            except OSError:
                continue
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = fd
                break
            except OSError:
                os.close(fd)
        if held is None:
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)
    try:
        yield held is not None
    finally:
        if held is not None:
            os.close(held)


def _remove_objects_dir(path):
    """Remove a private object directory. git writes objects read-only, which
    stops Windows from deleting them."""
    import shutil
    import stat

    def writable_then_retry(func, p, _exc):
        # Not a link: chmod would follow it to whatever it points at.
        if func in (os.unlink, os.rmdir) and not os.path.islink(p):
            os.chmod(p, stat.S_IWRITE)
            func(p)

    try:
        shutil.rmtree(path, onerror=writable_then_retry)
    except OSError:
        pass


def _remove_copy(tmp_index):
    """Remove an index copy and the files git wrote next to it."""
    import glob
    for p in glob.glob(glob.escape(tmp_index) + "*"):
        try:
            os.unlink(p)
        except OSError:
            pass
    _remove_objects_dir(tmp_index + _OBJECTS_DIR_SUFFIX)


def remove_copies_on_termination():
    """Remove this process's index copies when it is told to terminate.
    Python's default SIGTERM action ends the process without running
    `finally`, which left an index-sized file behind each time."""
    import signal

    def _on_term(signum, _frame):
        for tmp_index in list(_live_copies):
            _remove_copy(tmp_index)
        os._exit(128 + signum)

    try:
        signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, OSError, AttributeError):
        pass  # not the main thread, or no SIGTERM here


def _hook_tmpdir():
    """Private per-user directory for throwaway index copies, or None to use
    the bare temp dir.

    An index copy can be hundreds of MB and a killed hook cannot clean up, so
    copies live in one 0700 directory and anything stale is swept on entry,
    here and in the bare temp dir. The name is predictable and the temp dir
    may be shared, so anything that is not a real directory we own is
    refused. Windows has no uid and its temp dir is already per-user."""
    import stat
    import tempfile
    base = tempfile.gettempdir()
    uid = os.getuid() if hasattr(os, "getuid") else None
    _sweep_stale_indexes(base, uid)
    if uid is None:
        return None
    d = os.path.join(base, f"claude-security-guidance-{uid}")
    try:
        os.mkdir(d, 0o700)
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        st = os.lstat(d)
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
        return None
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    _sweep_stale_indexes(d, uid)
    return d


def _note_add_failure(kind, paths):
    _add_failed["code"] = kind * 100000 + min(len(paths), 99999)
    _add_failed["left_out"] = kind != 4


def _env_with_private_objects(env, cwd, objects_dir):
    """`env` for a git that writes objects to `objects_dir` and still reads
    the repository's own, wherever git says they are (a linked worktree shares
    them). A path holding the list separator is left out, since git would
    split it; the add then fails only if it has to read an object."""
    out = {**env, "GIT_OBJECT_DIRECTORY": objects_dir}
    try:
        r = subprocess.run([*GIT_CMD, "rev-parse", "--git-path", "objects"],
                           cwd=cwd, capture_output=True, timeout=5, env=env)
    except (subprocess.TimeoutExpired, OSError):
        return out
    own = os.path.join(cwd, os.fsdecode(r.stdout).strip())
    if r.returncode == 0 and os.pathsep not in own:
        out["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = os.pathsep.join(
            p for p in (own, env.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")) if p)
    return out


def _literal_paths_env(env):
    """`env` with every path a git command is given taken as a file name, not
    a pattern: a file named `:(glob)**` stands only for itself. git refuses
    that together with a glob or icase setting from the user's environment."""
    env = {k: v for k, v in env.items()
           if k not in ("GIT_GLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")}
    env["GIT_LITERAL_PATHSPECS"] = "1"
    return env


def _add_new_files(cwd, paths, env, tmp_index):
    """`git add --intent-to-add` the untracked `paths` to the index copy `env`
    names, so the diff shows them. The add has to store the empty blob, so a
    user who cannot write the object store gets a second try that stores it in
    a private directory next to the copy. Nothing needs that blob afterwards:
    `git diff` reads these files from the work tree. `git stash create` would
    fail on such an index, and only runs on a copy with nothing added.

    No stdout used here (only returncode matters), but text=True still spawns
    reader threads that decode stderr — git error messages can reference
    non-ASCII filenames and crash on cp1252. See #2099. Drop text=True so bytes
    stay raw."""

    def add(add_env):
        results = _run_git_on_review_paths(
            [*(SPARSE_AS_IT_IS if may_be_sparse(tmp_index) else []), "add", "--intent-to-add"], paths, timeout=10, cwd=cwd, env=add_env)
        return next((r for r in results if r.returncode != 0), None)

    try:
        failed = add(env)
    except subprocess.TimeoutExpired:
        # No retry: git is slow here, not refused. The diff goes on for the
        # tracked files, so a timeout on every turn cannot stop their reviews.
        _note_add_failure(3, paths)
        return
    if not failed:
        return
    debug_log(f"git add -N failed: {failed.stderr[:200].decode('utf-8', errors='replace')}")
    # Whatever happens to the retry, the diff goes on for the tracked files.
    try:
        objects_dir = tmp_index + _OBJECTS_DIR_SUFFIX
        os.mkdir(objects_dir, 0o700)
        retry_failed = add(_env_with_private_objects(env, cwd, objects_dir))
        if retry_failed:
            debug_log(f"git add -N retry failed: {retry_failed.stderr[:200].decode('utf-8', errors='replace')}")
    except (subprocess.TimeoutExpired, OSError) as e:
        debug_log(f"git add -N retry failed: {e}")
        retry_failed = True
    if retry_failed:
        _note_add_failure(1 if b"empty blob" in failed.stderr else 2, paths)
    else:
        _note_add_failure(4, paths)


def _has_index_file(cwd):
    """Whether the checkout `cwd` is in has an index, as far as can be seen
    without git."""
    try:
        top = _folder_with_git_entry(cwd)
        if not top:
            return False
        git_dir = os.path.join(top, ".git")
        if os.path.isfile(git_dir):  # a linked worktree or a submodule
            with _open_file(git_dir) as f:
                git_dir = os.path.join(top, os.fsdecode(f.read(8192)).partition("gitdir:")[2].strip())
        return os.path.isfile(os.path.join(git_dir, "index"))
    except (OSError, ValueError):
        return False


@contextlib.contextmanager
def _temp_index(cwd, untracked_paths=None):
    """Yield an env dict pointing GIT_INDEX_FILE at a throwaway copy of the
    repo's index with `git add --intent-to-add` applied, so untracked files
    show up in subsequent `git diff` calls without touching the user's real
    index. The copy has no gitlink entry for a nested repository (see
    _drop_gitlinks). Yields None if no index can be found (bare repo / not a
    repo), no copy slot came free, or those entries could not be removed.
    Callers then go on without the copy: the diff reads the real index, and
    the baseline falls back to HEAD. Always cleans up the temp file.

    Perf: when `untracked_paths` is given, only those paths are added (O(n)
    in untracked count). The default `add -N .` stats every file in the
    worktree — slow in large repos vs fast targeted scan. v2 callers
    already know the untracked set from `git status --porcelain`, so they
    pass it; v1 keeps the whole-tree scan since it has no prior list.

    Cleanup removes `<tmp_index>*`, not just the copy: git writes
    `<index>.lock` and `<index>.stash.<pid>` next to the index it is given and
    cannot remove them itself when a subprocess timeout kills it."""
    real_index, top = _find_git_index_and_top(cwd)
    if not real_index and _has_index_file(cwd):
        real_index, top = _find_git_index_and_top(cwd)  # git failed: once more
        if not real_index and untracked_paths:
            debug_log("git did not say where the index is; going on without new files")
            _note_add_failure(6, untracked_paths)
    if not real_index:
        yield None
        return

    _sweep_stale_stash_indexes(real_index)
    tmpdir = _hook_tmpdir()
    try:
        index_bytes = os.path.getsize(real_index)
    except OSError:
        index_bytes = 0
    with _copy_slot(tmpdir, index_bytes) as got_slot:
        if not got_slot:
            debug_log("no index copy slot came free; going without a copy")
            yield None
            return
        with _copied_index(cwd, top, real_index, tmpdir, untracked_paths) as env:
            yield env


@contextlib.contextmanager
def _copied_index(cwd, top, real_index, tmpdir, untracked_paths):
    import shutil
    import tempfile

    tmp_fd, tmp_index = tempfile.mkstemp(
        prefix=f"{_TEMP_INDEX_PREFIX}pid{os.getpid()}_", dir=tmpdir)
    os.close(tmp_fd)
    _live_copies.add(tmp_index)
    try:
        # A hard link where the filesystem allows it: no bytes are copied, and
        # git never writes an index in place (it renames a new file over it),
        # so the real index cannot change through the link. Either way the
        # copy must keep .git/index's mtime (copy2, not copyfile): git
        # re-reads any file whose mtime is not older than the index file's,
        # and with a fresh mtime it would miss a same-size edit made in the
        # same second as the last index write.
        try:
            os.unlink(tmp_index)
            os.link(real_index, tmp_index)
        except (OSError, NotImplementedError, AttributeError):
            shutil.copy2(real_index, tmp_index)
        env = {**os.environ, "GIT_INDEX_FILE": tmp_index}
        # Before `git add` runs, since add reads the gitlinks its paths cover.
        if not _drop_gitlinks(top, env, tmp_index):
            debug_log("no index copy that is known to hold no gitlinks; going on "
                      "without one")
            if untracked_paths:
                _note_add_failure(5, untracked_paths)
            yield None
            return
        if untracked_paths is None:
            if may_be_sparse(tmp_index):
                debug_log("no whole-tree add on a sparse index: it would take it apart")
                yield None
                return
            add_args = ["."]
        elif untracked_paths:
            # `git add -N -- a b nonexistent` is atomic — one missing path
            # makes it exit 128 and add NOTHING, so a file removed between
            # `git status` and here would silently drop ALL untracked files
            # from the diff. --ignore-missing only works with --dry-run, so
            # filter to surviving paths (lexists so dangling symlinks count).
            # A nested repository (`dir/`) would be added as a submodule
            # entry; see diff.ignoreSubmodules in GIT_CMD.
            surviving = [p for p in untracked_paths
                         if not p.endswith("/")
                         and os.path.lexists(os.path.join(cwd, p))]
            add_args = surviving or None
        else:
            add_args = None
        if add_args:
            _add_new_files(cwd, add_args, env, tmp_index)
            # A whole-tree add puts a nested repository back.
            if untracked_paths is None and not _drop_gitlinks(top, env, tmp_index):
                yield None
                return
        yield env
    finally:
        _remove_copy(tmp_index)
        _live_copies.discard(tmp_index)


# An index entry stores its mode as four bytes; this is a gitlink's.
_GITLINK_MODE = b"\x00\x00\xe0\x00"
# Signature of the index extension that says most entries are in a second,
# shared file (core.splitIndex).
_SPLIT_INDEX_EXT = b"link"


# And of the one, always empty, that says a directory's entries can be stored
# as one (a sparse index).
_SPARSE_INDEX_EXT = b"sdir\0\0\0\0"


def may_be_sparse(index_path):
    """False only when the index file holds no directory stored as one entry.
    git takes it apart when the directory is there on disk, at a time of its
    own choosing, and a gitlink can come out of it."""
    return _index_holds(index_path, _SPARSE_INDEX_EXT)


# Keeps git from taking a sparse index apart for files that are there on disk.
SPARSE_AS_IT_IS = ["-c", "sparse.expectFilesOutsideOfPatterns=true"]


def _may_have_gitlinks(index_path):
    """False only when the index file at `index_path` cannot hold a gitlink
    entry: neither a gitlink's mode bytes nor the split-index signature occur
    anywhere in it. Either can occur by chance (in an object id, a file
    size, a path), so True means "list the entries and see". Most
    repositories have no gitlink, and for them this saves a git process on
    every index copy."""
    return _index_holds(index_path, _GITLINK_MODE, _SPLIT_INDEX_EXT)


def _open_file(path):
    """open(path, "rb"). OSError for anything but a file: opening a named pipe
    would wait for someone to write to it, and a device may have no end."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not a file", path)
    return open(fd, "rb")


def _index_holds(index_path, *marks):
    keep = max(map(len, marks)) - 1
    try:
        with _open_file(index_path) as f:
            tail = b""
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    return False
                data = tail + chunk
                if any(mark in data for mark in marks):
                    return True
                tail = data[-keep:]
    except OSError:
        return True


# A larger index belongs to a repository that is big enough to ask git whether
# it is the session's own, before reading all of it here.
_BIG_INDEX_BYTES = 1 << 20
# And this is more than is read here at all.
_MAX_INDEX_BYTES = 64 << 20
_FILE_MODES = (0o100644, 0o100755, 0o120000)


def _file_entries(data, id_len=20):
    """(index file with only the entries for files in the index file `data`,
    number of gitlinks left out). ValueError when it has anything else that
    changes how git reads it. Git reads an index by more than its entries: the
    extensions say where to find them, and a mode or a name that git would not
    write is taken for something else by one command and not by the next. So
    an index that came with the files is not searched, it is written anew.
    `id_len` is the length of an object id, and of the checksum."""
    if data[:4] != b"DIRC":
        raise ValueError("not an index file")
    version, count = struct.unpack_from(">II", data, 4)
    fixed_len = 42 + id_len
    if version not in (2, 3, 4) or len(data) < 12 + fixed_len * count + id_len:
        raise ValueError(f"index version {version}")
    end = len(data) - id_len
    out, kept, left_out, extended, name, at = [], 0, 0, False, b"", 12
    size = 0
    for _ in range(count):
        start = at
        mode, flags = struct.unpack_from(">I", data, at + 24)[0], struct.unpack_from(">H", data, at + 40 + id_len)[0]
        at += fixed_len + (2 if flags & 0x4000 else 0)
        fixed = data[start:at]
        if version == 4:
            # How much to take off the previous name, then the rest.
            cut = data[at] & 127
            while data[at] & 128 and cut <= len(name):  # it only grows
                at += 1
                cut = ((cut + 1) << 7) | (data[at] & 127)
            at += 1
            if cut > len(name):
                raise ValueError("name")
            stop = data.index(b"\0", at, end)
            name, at = name[:len(name) - cut] + data[at:stop], stop + 1
        else:
            stop = data.index(b"\0", at, end)
            name = data[at:stop]
            at = start + ((stop - start + 8) & ~7)
        if min(len(name), 0xFFF) != flags & 0xFFF:
            raise ValueError("name length")
        size += len(name) + 72  # gitlinks too: a name can repeat the one before it
        if size > _MAX_INDEX_BYTES:
            raise ValueError("size")
        if mode & 0o170000 == 0o160000:
            left_out += 1
            continue
        if mode not in _FILE_MODES:
            raise ValueError(f"mode {mode:o}")
        extended = extended or bool(flags & 0x4000)
        out.append(fixed + name + b"\0" * (8 - (len(fixed) + len(name)) % 8))
        kept += 1
    while at < end:  # extensions: none of those git may not skip
        if not 65 <= data[at] <= 90:
            raise ValueError("extension")
        at += 8 + struct.unpack_from(">I", data, at + 4)[0]
    if at != end:
        raise ValueError("length")
    new = b"".join([b"DIRC", struct.pack(">II", 3 if extended else 2, kept), *out])
    return new + _ID_HASHES[id_len](new).digest(), left_out


_ID_HASHES = {20: hashlib.sha1, 32: hashlib.sha256}
_OBJECT_FORMATS = {b"sha1": 20, b"--show-object-format": 20, b"sha256": 32}


def _write_file_entries(top, tmp_index):
    """Replace the index copy with one of only the entries for files. Returns
    how many gitlinks that left out, or None when it was not replaced."""
    try:
        was = os.stat(tmp_index)
        if was.st_size > _MAX_INDEX_BYTES:
            raise ValueError("size")
        # Object ids of another length put every entry somewhere else. git
        # before 2.25 has only the usual ones and prints the option.
        r = subprocess.run([*GIT_CMD, "rev-parse", "--show-object-format"],
                           cwd=top, capture_output=True, timeout=5)
        id_len = _OBJECT_FORMATS.get(r.stdout.strip()) if r.returncode == 0 else None
        if not id_len:
            raise ValueError(f"object format {r.stdout[:20]!r}")
        with _open_file(tmp_index) as f:
            data = f.read(_MAX_INDEX_BYTES + 1)
        if len(data) > _MAX_INDEX_BYTES:
            raise ValueError("size")
        new, left_out = _file_entries(data, id_len)
        # Not in place: the copy can be a hard link to the real index.
        new_file = tmp_index + ".files"
        with open(os.open(new_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
            f.write(new)
        # Keep the mtime the copy came with; see _copied_index.
        os.utime(new_file, ns=(was.st_mtime_ns, was.st_mtime_ns))
        os.replace(new_file, tmp_index)
        return left_out
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError, struct.error, MemoryError) as e:
        debug_log(f"not an index that can be written anew: {type(e).__name__}: {e}")
        return None


def _is_session_checkout(top, project):
    """True for the checkout the session was started in."""
    home = _folder_with_git_entry(project)
    return bool(home and _same_dir(top, home))


def _is_kept_for_session(top, index, ask=False):
    """True for a checkout whose index git itself writes: the one the session
    was started in, and the linked worktrees and submodules of its repository.
    Those are asked about only for a big index, or with `ask`: it takes git
    longer than it takes to write a small index anew."""
    project = _project_folder()
    # An absolute GIT_DIR is one repository for every folder, the user's choice.
    if not project or os.path.isabs(os.environ.get("GIT_DIR") or "") or _is_session_checkout(top, project):
        return True
    if not ask and os.path.getsize(index) <= _BIG_INDEX_BYTES:
        return False
    try:
        return _is_session_repo(top, project)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return False


_GITLINK_LIST_TIMEOUT = 10
# `git ls-files --sparse` (git 2.35) lists a sparse index as it is stored;
# without it git first expands the index to every path in the repository.
# Set to False once this git has refused the option.
_ls_files_sparse = True


def _gitlink_paths(top, env):
    """Paths (bytes, relative to `top`) of the gitlink entries, at any depth,
    in the index `env` names. None if they could not be listed. The listing
    is read as it comes, so a large index costs time but not memory."""
    global _ls_files_sparse
    cmd = [*GIT_CMD, "ls-files", "-s", "-z"] + (["--sparse"] if _ls_files_sparse else [])
    p = subprocess.Popen(cmd, cwd=top, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env)
    killer = threading.Timer(_GITLINK_LIST_TIMEOUT, p.kill)
    killer.daemon = True
    found = set()
    tail = b""
    try:
        killer.start()
        while True:
            chunk = p.stdout.read1(65536)
            if not chunk:
                break
            data = tail + chunk
            end = data.rfind(b"\0") + 1
            # "<mode> <object> <stage>\t<path>", NUL-terminated. Most chunks
            # have no gitlink and are not split up.
            if b"160000 " in data:
                for rec in data[:end].split(b"\0"):
                    if rec.startswith(b"160000 "):
                        found.add(rec.split(b"\t", 1)[1])
            tail = data[end:]
        rc = p.wait()
    finally:
        killer.cancel()
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdout.close()
    if rc == 129 and _ls_files_sparse:
        # Usage error: a git without --sparse.
        _ls_files_sparse = False
        return _gitlink_paths(top, env)
    if rc != 0:
        debug_log(f"git ls-files on the index copy failed (rc={rc})")
        return None
    return found


# True when the last _drop_gitlinks call removed at least one gitlink, so the
# index copy and HEAD can no longer have the same tree even on a clean tree.
last_dropped_gitlinks = False


def _drop_gitlinks(top, env, tmp_index):
    """Remove the gitlink (mode 160000) entry of every nested repository from
    the index copy that `env` names, never from the real index, before
    anything else runs on the copy. A gitlink marks a directory that is, or
    can be, another repository (see diff.ignoreSubmodules in GIT_CMD):
    `git stash create` takes no flag like IGNORE_SUBMODULES, and `git add`
    reads the gitlinks its paths cover. Every gitlink goes, including one
    whose directory has no `.git` now: whether git starts something there is
    decided when git runs, not here. Without the entry, `git stash create` on
    git older than 2.34 fails on a submodule that is not checked out, and the
    baseline falls back to HEAD. `top` is the work tree's top directory.
    Returns True on success, False on any failure; the copy must not be used
    then."""
    global last_dropped_gitlinks
    last_dropped_gitlinks = False
    try:
        if not _is_kept_for_session(top, tmp_index):
            left_out = _write_file_entries(top, tmp_index)
            if left_out is not None:
                last_dropped_gitlinks = left_out > 0
                if left_out:
                    debug_log(f"nested repositories left out of the index copy: {left_out}")
                return True
            if not _is_kept_for_session(top, tmp_index, ask=True):
                return False
        if not _may_have_gitlinks(tmp_index):
            return True
        gitlinks = _gitlink_paths(top, env)
        if gitlinks is None:
            return False
        nested = sorted(gitlinks)
        if not nested:
            return True
        mtime_ns = os.stat(tmp_index).st_mtime_ns
        # git writes a new file and renames it over the copy, so a copy that
        # is a hard link to the real index leaves the real one as it was.
        rm = subprocess.run(
            [*GIT_CMD, "update-index", "--force-remove", "-z", "--stdin"],
            cwd=top, input=b"".join(p + b"\0" for p in nested),
            capture_output=True, timeout=10, env=env)
        if rm.returncode != 0:
            debug_log(f"git update-index on the index copy failed (rc={rm.returncode}): "
                      f"{rm.stderr[:200].decode('utf-8', errors='replace')}")
            return False
        # git says nothing about an entry it does not find, as when the index
        # is not in order (a commit's trees can be in any).
        if _may_have_gitlinks(tmp_index) and _gitlink_paths(top, env) != set():
            debug_log("gitlink entries are still in the index copy")
            return False
        # Keep the mtime the copy came with; see _copied_index.
        os.utime(tmp_index, ns=(mtime_ns, mtime_ns))
        last_dropped_gitlinks = True
        debug_log(f"gitlink entries (nested repositories) removed from the "
                  f"index copy: {len(nested)}; their contents are not reviewed")
        return True
    except (subprocess.TimeoutExpired, OSError, RuntimeError, ValueError) as e:
        # RuntimeError: the timer thread could not start.
        debug_log(f"removing gitlinks from the index copy failed: {e}")
        return False


def _found_through_bare_folder(cwd):
    """True when git, searching up from `cwd`, would take a folder with no
    `.git` entry for the repository. Git versions before 2.38 have no
    safe.bareRepository, so this is what keeps them to ordinary checkouts.
    A repository the caller named through the environment is not searched for."""
    if os.environ.get("GIT_DIR"):
        return False
    folders = [os.path.realpath(cwd or os.curdir)]
    while os.path.dirname(folders[-1]) != folders[-1]:
        folders.append(os.path.dirname(folders[-1]))
    # Such a folder holds a HEAD. Without one below the first `.git` file,
    # which git goes no further than, git need not be asked.
    ask = checkout = False
    for d in folders:
        if not ask and os.path.isfile(os.path.join(d, ".git")):
            return False
        checkout = checkout or os.path.lexists(os.path.join(d, ".git"))
        try:
            mode = os.lstat(os.path.join(d, "HEAD")).st_mode
        except (OSError, ValueError):
            continue
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode)):
            if checkout:
                continue
            return True  # a named pipe: git would open it and wait
        ask = ask or not stat.S_ISDIR(mode)
    if not ask:
        return False
    found, when = _bare_folders.get(folders[0], (False, None))
    if when is None or time.monotonic() - when > _OTHER_REPO_FINE_S:
        found = _git_takes_a_folder_without_git_entry(folders)
        _bare_folders[folders[0]] = (found, time.monotonic())
    return found


_bare_folders = {}  # folder -> (the answer above, when)


def _git_takes_a_folder_without_git_entry(folders):
    try:
        # Newer versions of git refuse such a folder, unless told to name it.
        named = _git_paths(folders[0], "-c", "safe.bareRepository=all", "rev-parse", "--absolute-git-dir")
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return True
    if not named:
        return False  # git finds no repository
    # git looks for a `.git` in a folder first, then at the folder itself. A
    # `.git` file names the repository or stops git.
    for d in folders:
        entry = os.path.join(d, ".git")
        if os.path.isfile(entry) or (os.path.lexists(entry) and _same_dir(entry, named[0])):
            return False
        if _same_dir(d, named[0]):
            return os.path.basename(d) != ".git"
    return True


def _folder_with_git_entry(path):
    d = os.path.realpath(path)
    while not os.path.lexists(os.path.join(d, ".git")):
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return d


def _git_paths(path, *args):
    """The paths a `git rev-parse` prints, one per option, or None when it
    fails. ValueError when a newline in one leaves them unreadable."""
    r = subprocess.run([*GIT_CMD, *args], cwd=path, capture_output=True, timeout=5)
    out = r.stdout[:-1] if r.stdout.endswith(b"\n") else r.stdout
    lines = out.split(b"\n")
    if r.returncode != 0:
        return None
    if len(lines) != len(args) - args.index("rev-parse") - 1:
        raise ValueError("a newline in a path")
    return [os.path.realpath(os.path.join(path, os.fsdecode(line))) for line in lines]


def _is_session_repo(top, project):
    """True when the checkout `top` belongs to the repository the session was
    started in: its work tree, a linked worktree or a submodule that the
    repository keeps and that is where the repository says it is. A folder
    whose `.git` only points at that repository is not."""
    if not os.path.isdir(project):
        return False
    which = ("rev-parse", "--absolute-git-dir", "--git-common-dir")
    # Without a `.git` around it, the folder can be a bare repository that
    # holds the session's worktrees.
    if _folder_with_git_entry(project):
        if _found_through_bare_folder(project):
            return False
        bare = ()
    else:
        bare = ("-c", "safe.bareRepository=all")
    here, ours = _git_paths(top, *which), _git_paths(project, *bare, *which)
    named = _git_paths(top, "rev-parse", "--show-toplevel")
    if not here or not ours or not named:
        return False
    if os.path.islink(os.path.join(top, ".git")) or not _same_dir(named[0], top):
        return False
    # The same repository, a submodule of it, or the one it is a submodule of.
    if not (_same_dir(here[1], ours[1]) or _is_kept_by(here[1], ours[1]) or _is_kept_by(ours[1], here[1])):
        return False
    if not _same_dir(here[0], here[1]):  # a linked worktree
        if not _same_dir(os.path.dirname(here[0]), os.path.join(here[1], "worktrees")):
            return False
        with _open_file(os.path.join(here[0], "gitdir")) as f:
            back = f.read(4096)
        back = os.path.join(here[0], os.fsdecode(back.rstrip(b"\r\n")))
        return _same_dir(os.path.dirname(back), top)
    if _same_dir(os.path.dirname(here[1]), top):  # a main checkout
        return True
    # Its config says where the work tree is, and git has named `top`.
    return any(key == b"core.worktree" for key, _ in _own_settings(top))


def _is_kept_by(inner, outer):
    """True when the git directory `inner` is where git puts those of the
    submodules of `outer`, or of its linked worktrees."""
    parent = os.path.dirname(inner)
    while parent != inner:
        if os.path.basename(parent) == "modules":
            owner = os.path.dirname(parent)
            if _same_dir(owner, outer):
                return True
            trees = os.path.dirname(owner)
            if os.path.basename(trees) == "worktrees" and _same_dir(os.path.dirname(trees), outer):
                return True
        inner, parent = parent, os.path.dirname(parent)
    return False


def _is_below(path, folders):
    parent = os.path.dirname(path)
    while parent != path:
        if any(_same_dir(parent, f) for f in folders):
            return True
        path, parent = parent, os.path.dirname(parent)
    return False


# Settings in a repository's own config that make the git commands here, or a
# filter the user has set up for all repositories, start a command. GIT_CMD
# takes care of core.fsmonitor, core.hooksPath and format.pretty, and the diffs
# of textconv and external diff. Hooks in the config are git 2.54 and later. core.virtualFilesystem is a fork's.
_COMMAND_SETTING = re.compile(
    rb"(?:filter\..*\.(?:clean|process)|hook\..*\.(?:command|event)|lfs\.extension\..*"
    rb"|core\.(?:virtualfilesystem|usegvfshelper))\Z",
    re.DOTALL | re.IGNORECASE)
# What `git lfs install --local` writes, now and in older versions.
_LFS_VALUE = re.compile(rb"git-lfs (?:clean (?:-- )?%f|filter-process(?: --skip)?)\Z")
# git-lfs reads `git config --list` by line, so a value can hold a setting.
_LFS_IN_VALUE = re.compile(rb"[\r\n][^\S\r\n]*lfs\.", re.IGNORECASE)
# The same for a key: git-lfs takes it to end at the first `=`.
_LFS_IN_KEY = re.compile(rb"lfs\.[^=]*=")
# Another file with settings.
_INCLUDE = re.compile(rb"include(?:if\..*)?\.path\Z", re.DOTALL)
# A partial clone: git downloads an object it left out when a command needs it ...
# The name can be missing; git then takes it to be empty.
_PARTIAL_CLONE = re.compile(
    rb"(?:extensions\.partialclone|remote\.(?:.*\.)?(?:promisor|partialclonefilter))\Z", re.DOTALL)
# ... by the remote's URL, unless one of these changes how.
_TRANSPORT_SETTING = re.compile(
    rb"(?:core\.(?:sshcommand|gitproxy|askpass|alternaterefscommand|gvfs|unsetenvvars)|gvfs\..*|gc\.recentobjectshook"
    rb"|remote\..*\.(?:uploadpack|vcs|proxy|proxyauthmethod|serveroption)|fetch\.bundle.*|bundle\..*"
    rb"|alias\.(?:remote|credential)-.*|(?:http|url|protocol|transfer|ssh)\..*"
    rb"|credential\.(?!(?:.*\.)?(?:usehttppath|validate)\Z).*)\Z", re.DOTALL | re.IGNORECASE)
# https, ssh, git, or host:path; no helper::, other scheme or Windows drive.
_PLAIN_URL = re.compile(
    rb"(?:(?:https?|ssh|git)://|(?:[\w.+-]+@)?\w[\w.-]+:(?!:|//))[^\0-\x20]*\Z")


def no_download_env():
    """Environment for a git command that must not download an object a
    partial clone left out. Git before 2.45 does not know the first variable;
    the second then allows only a protocol that does not exist."""
    return {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "x" + os.urandom(16).hex()}


# A config that lists more than this is not looked through.
_MAX_CONFIG_BYTES = 4 << 20


def _list_config(cmd, **kwargs):
    """subprocess.run(cmd, capture_output=True, timeout=5) for a `git config`
    that lists settings. ValueError when it lists more than is held here."""
    try:
        err = tempfile.TemporaryFile()
    except OSError:  # no folder to write in
        err = open(os.devnull, "w+b")
    with err:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, **kwargs)
        held = []
        # On a thread, as in _run_diff_bounded: what git started can hold the
        # pipe open after git itself is gone.
        reader = threading.Thread(
            target=lambda: held.append(p.stdout.read(_MAX_CONFIG_BYTES + 1)), daemon=True)
        try:
            reader.start()
            reader.join(5)
            if not held:
                raise subprocess.TimeoutExpired(cmd, 5)
            if len(held[0]) > _MAX_CONFIG_BYTES:
                raise ValueError("more settings than are read")
            p.wait(5)
        except RuntimeError as e:  # no thread to be had
            raise OSError(str(e)) from e
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            if not reader.is_alive():
                p.stdout.close()
        err.seek(0)
        return subprocess.CompletedProcess(cmd, p.returncode, held[0], err.read(4096))


def _own_settings(path):
    """[(key, value)] from the repository's own config, with the files it
    includes and a worktree's own config, without the user's or the machine's."""
    # GIT_CONFIG is read by `git config` and by no other git command.
    env = {k: v for k, v in os.environ.items() if k.upper() != "GIT_CONFIG"}
    env["LC_ALL"] = "C"

    def run(*args):
        return _list_config([*GIT_CMD, "config", "-z", *args], cwd=path, env=env)

    def pairs(items):
        return [(k, v) for k, _, v in (i.partition(b"\n") for i in items if i)]

    r = run("--show-scope", "--list")
    if r.returncode == 0:
        fields = r.stdout.split(b"\0")
        return pairs(item for scope, item in zip(fields[::2], fields[1::2])
                     if scope in (b"local", b"worktree"))
    # git before 2.26 has no --show-scope.
    out = []
    for where in ("--local", "--worktree"):
        if where == "--worktree" and not any(k == b"extensions.worktreeconfig" for k, _ in out):
            continue
        r = run(where, "--includes", "--list")
        if r.returncode != 0 and b"No such file" not in r.stderr:
            raise ValueError(f"git config exited {r.returncode}")
        out += pairs(r.stdout.split(b"\0"))
    return out


def _names_commands(settings):
    for key, value in settings:
        if _COMMAND_SETTING.match(key) and value and not (
                key.startswith(b"filter.lfs.") and _LFS_VALUE.match(value)):
            return True
        if _LFS_IN_VALUE.search(value) or _LFS_IN_KEY.match(key):
            return True
    promisors = {value if key.startswith(b"extensions.") else key[len(b"remote."):].rpartition(b".")[0]
                 for key, value in settings if _PARTIAL_CLONE.match(key)}
    if not promisors:
        return False
    # git passes the name on to `git fetch`, which would read an option there.
    if not all(re.match(rb"\w[\w./-]*\Z", name) for name in promisors):
        return True
    if any(_TRANSPORT_SETTING.match(key) for key, _ in settings):
        return True
    # A remote without a URL here can be a path or a URL itself, or come from
    # a file outside the config.
    urls = {}
    for key, value in settings:
        if key.startswith(b"remote.") and key.endswith(b".url"):
            urls.setdefault(key[len(b"remote."):-len(b".url")], []).append(value)
    return not all(urls.get(name) and all(_PLAIN_URL.match(u) for u in urls[name])
                   for name in promisors)


def _reads_as_text(path):
    """True when a path that git printed is the same after decoding it."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return path == path.strip() and "\n" not in path and "\r" not in path


_other_repos = {}  # folder with the `.git` -> (True to stay out of it, when that was found)
# A repository that was fine is looked at again after this: a hook can wait
# minutes for a review while the session goes on.
_OTHER_REPO_FINE_S = 5
_other_repos_lock = threading.Lock()


def _project_folder():
    """The folder the session was started in, or None."""
    project = (os.environ.get("CLAUDE_PROJECT_DIR") or "").strip()
    return project if os.path.isabs(project) else None


def _other_repo_with_commands(cwd):
    """True when `cwd` is in a repository other than the one the session was
    started in, and that repository's own config names commands for git to
    run. The session's repository is the user's choice; one that came with
    the files is not. It is left out of the review like one nested in the
    session's work tree (see IGNORE_SUBMODULES)."""
    project = _project_folder()
    git_dir = os.environ.get("GIT_DIR") or ""
    # An absolute GIT_DIR is one repository for every folder, the user's choice.
    if not cwd or not project or os.path.isabs(git_dir):
        return False
    if git_dir and os.path.normpath(git_dir) != ".git":
        return not _same_dir(cwd, project)
    try:
        top = _folder_with_git_entry(cwd)
    except (OSError, ValueError):
        return True
    if top is None:
        return False
    with _other_repos_lock:
        out, found = _other_repos.get(top, (False, None))
        if not out and (found is None or time.monotonic() - found > _OTHER_REPO_FINE_S):
            try:
                out = _is_other_repo_with_commands(top, project)
                why = "settings of its own that start commands or lead elsewhere"
            except (subprocess.TimeoutExpired, OSError, ValueError) as e:
                out, why = True, f"{type(e).__name__}: {e}"
            _other_repos[top] = (out, time.monotonic())
            if out:
                debug_log(f"Staying out of {top!r}: {why}")
        return out


def _only_empty_git_entries(top):
    """True when there is nothing in the `.git` of `top`, nor in any above it:
    then git finds no repository from any folder below either."""
    while top:
        entry = os.path.join(top, ".git")
        if os.path.islink(entry) or (os.listdir(entry) if os.path.isdir(entry) else os.path.getsize(entry)):
            return False
        parent = os.path.dirname(top)
        top = _folder_with_git_entry(parent) if parent != top else None
    return True


def _leads_elsewhere(path):
    """True for a symbolic link, and on Windows also for a junction."""
    if os.path.islink(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    # False only when it is known to be no link.
    return os.name == "nt" and _is_link(path, st, os.readlink) is not False


def _is_plain_path(base, path):
    """True when `path`, as git would take it in `base`, goes through no link."""
    real = os.path.realpath(os.path.join(base, path))
    return os.path.normcase(real) == os.path.normcase(os.path.normpath(os.path.join(base, path)))


def _named_in(file, after=b""):
    """The path in a `.git` or `commondir` file, read as git reads it: only
    what follows `after`, without the newlines at the end."""
    with _open_file(file) as f:
        data = f.read(8192)
    return os.fsdecode(data[len(after):].rstrip(b"\r\n")) if data.startswith(after) else ""


def _has_linked_settings(top):
    """True when the way from `top` to its settings goes through a link, or
    leads to a repository elsewhere that does not know of `top`."""
    base = os.path.realpath(top)
    git_dir = os.path.join(base, ".git")
    if _leads_elsewhere(git_dir):
        return True
    by_file = os.path.isfile(git_dir)
    if by_file:
        named = _named_in(git_dir, b"gitdir: ")
        if not named or not _is_plain_path(base, named):
            return True
        git_dir = os.path.normpath(os.path.join(base, named))
    common = git_dir
    shared = os.path.join(git_dir, "commondir")
    if _leads_elsewhere(shared):
        return True
    if os.path.isfile(shared):
        named = _named_in(shared)
        if not named or not _is_plain_path(git_dir, named):
            return True
        common = os.path.normpath(os.path.join(git_dir, named))
    if any(_leads_elsewhere(p) for p in (
            os.path.join(common, "config"), os.path.join(git_dir, "config.worktree"), common)):
        return True
    # Git has to mean the folders looked at here. (git before 2.13 does not know
    # the first option and prints it back.)
    found = _git_paths(top, "rev-parse", "--absolute-git-dir", "--git-common-dir")
    if found and os.path.isdir(found[0]) and os.path.isdir(git_dir) and not (
            _same_dir(found[0], git_dir) and _same_dir(found[1], common)):
        return True
    if by_file and not os.path.isdir(git_dir):
        return True
    return not (_is_below(git_dir, [base]) and _is_below(common, [base])
                ) and not _knows_of(git_dir, common, base)


def _knows_of(git_dir, common, base):
    """True when a repository kept elsewhere names `base` as a work tree of its own."""
    if common != git_dir:  # a linked worktree
        back = os.path.join(git_dir, "gitdir")
        if (not _same_dir(os.path.dirname(git_dir), os.path.join(common, "worktrees"))
                or _leads_elsewhere(back) or not os.path.isfile(back)):
            return False
        there = os.path.join(git_dir, _named_in(back))
        # Not there: the worktree was moved, and git has not noted it yet.
        return not os.path.lexists(there) or _same_dir(os.path.dirname(there), base)
    values = [v for k, v in _own_settings(base) if k == b"core.worktree"]
    if not values:
        # `git init --separate-git-dir` notes no work tree. What is in a folder
        # named .git belongs to the checkout around it.
        return ".git" not in os.path.normcase(git_dir).lower().split(os.sep)
    # A submodule's. Git reads the value as from the git directory.
    return _same_dir(os.path.join(git_dir, os.fsdecode(values[-1])), base)


def _is_other_repo_with_commands(top, project):
    if _is_session_checkout(top, project):
        return False
    # A folder where git stops with an error is left out as well.
    try:
        settings = _own_settings(top)
    except ValueError:
        if not _git_paths(top, "rev-parse", "--absolute-git-dir"):
            return not _only_empty_git_entries(top)
        raise
    out = (_names_commands(settings) or any(_INCLUDE.match(key) for key, _ in settings)
           or not _reads_as_text(top) or _has_linked_settings(top))
    named = _git_paths(top, "rev-parse", "--show-toplevel")
    if not named:
        if (not _git_paths(top, "rev-parse", "--absolute-git-dir")
                and _only_empty_git_entries(top)):
            return False  # git finds no repository and runs nothing
        out = True
    elif not _same_dir(named[0], top):
        # A `.git` here that is no repository does not stop git: the folder
        # belongs to the repository around it. A core.worktree that leads
        # somewhere else (a submodule's leads back) is another matter.
        if any(key == b"core.worktree" for key, _ in settings) or not _is_below(top, [named[0]]):
            out = True
        else:
            return (not _reads_as_text(top) or _leads_elsewhere(os.path.join(top, ".git"))
                    or _is_other_repo_with_commands(named[0], project))
    return out and not _is_session_repo(top, project)


def repos_left_alone():
    return sum(out for out, _ in list(_other_repos.values()))


# What session_repo_commands() found, added up. 256: the settings could not be read.
_FILTER_BITS = ((b"nbstripout", 1), (b"git-crypt", 2), (b"annex", 4), (b"lfs", 8))


def session_repo_commands():
    """Which kinds of command the own config of the session's repository
    names, as bits. Only counted: the hooks use that repository all the same."""
    project = _project_folder()
    if not project or os.environ.get("GIT_DIR"):
        return 0
    try:
        top = _folder_with_git_entry(project)
        if top is None or _found_through_bare_folder(project):
            return 0
        settings = _own_settings(top)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return 256
    bits = 0
    others = []
    for key, value in settings:
        if _PARTIAL_CLONE.match(key) or not _names_commands([(key, value)]):
            others.append((key, value))
        elif key.startswith(b"filter."):
            name = key[len(b"filter."):].rpartition(b".")[0].lower()
            bits |= next((bit for known, bit in _FILTER_BITS if name.startswith(known)), 16)
        elif key.startswith(b"hook."):
            bits |= 32
        elif key.startswith(b"core."):
            bits |= 64
        else:
            bits |= 8  # lfs.extension, or a value git-lfs reads as one
    # What is left: a partial clone that says how to download.
    return bits | (128 if _names_commands(others) else 0)


def session_repo_instead_of(cwd):
    """The session's own repository when `cwd` is in one the hooks stay out
    of, so a turn spent there does not lose the edits made in it."""
    project = _project_folder()
    return _git_toplevel(project) if project and in_left_out_repo(cwd) else None


def in_left_out_repo(cwd):
    """True in a repository the hooks stay out of, other than the folder the
    session was started in (a bare repository that holds its worktrees)."""
    if not cwd or not _stay_out(cwd):
        return False
    project = _project_folder()
    return not (project and _same_dir(cwd, project))


def _stay_out(cwd):
    """True when the hooks should not run git on the files in `cwd`."""
    return _found_through_bare_folder(cwd) or _other_repo_with_commands(cwd)


def _git_toplevel(cwd):
    """Absolute repo root for `cwd`, or None if not in a work tree."""
    try:
        # See #2099: stdout is a PATH — `C:\אבטחה\repo` returned as UTF-8
        # bytes by git. text=True would decode via cp1252 strict on Windows
        # → reader-thread crash. Decode manually with errors="replace".
        r = subprocess.run(
            [*GIT_CMD, "rev-parse", "--show-toplevel"],
            cwd=cwd, capture_output=True, timeout=5,
        )
        if r.returncode != 0:
            return None
        path = r.stdout.decode("utf-8", errors="replace").rstrip("\r\n")
        return path if path and not _stay_out(cwd) and not _stay_out(path) else None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


def _git_toplevel_and_head(cwd):
    """(repo root, HEAD SHA) for `cwd` from one git call, or (None, None)
    when git cannot give both (not a work tree, no commits)."""
    try:
        r = subprocess.run(
            [*GIT_CMD, "rev-parse", "--show-toplevel", "HEAD"],
            cwd=cwd, capture_output=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None, None
    if r.returncode != 0:
        return None, None
    # See #2099: the first line is a PATH, so decode the bytes manually.
    top, _, head = r.stdout.decode("utf-8", errors="replace").rstrip("\r\n").rpartition("\n")
    top = top.rstrip("\r")
    if not top or _stay_out(cwd) or _stay_out(top):
        return None, None
    return top, (head.strip() or None)


def _git_head_at(cwd, epoch):
    """The SHA this checkout's HEAD pointed at just before `epoch` (seconds),
    read from its own reflog. A checkout created after `epoch` answers with
    the commit it was created at. None when git cannot say (no reflog)."""
    try:
        # Reflog times are whole seconds: ask for the second before, so a
        # commit made in the same second as `epoch` counts as after it.
        r = subprocess.run(
            [*GIT_CMD, "rev-parse", "--verify", "-q", f"HEAD@{{@{int(epoch) - 1}}}"],
            cwd=cwd, capture_output=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError,
            TypeError, ValueError, OverflowError):
        return None
    sha = r.stdout.decode("utf-8", errors="replace").strip()
    return sha if r.returncode == 0 and sha else None


def _git_dir(repo_root):
    """Absolute shared `.git` directory for repo_root.

    Uses `rev-parse --git-common-dir` so linked worktrees resolve to the
    SHARED gitdir, not the per-worktree `.git/worktrees/<name>/`. That way
    push-sweep's reviewed-shas record (and the bash-hook-once sentinel)
    is per-clone — a commit reviewed in one worktree counts as reviewed
    if a different worktree later pushes it. Returns None on failure so
    callers can degrade (push-sweep state is best-effort).
    """
    if _stay_out(repo_root):
        return None
    try:
        # See #2099: stdout is a PATH (shared gitdir), may be non-ASCII.
        # Decode bytes manually to avoid cp1252 reader-thread crash.
        r = subprocess.run(
            [*GIT_CMD, "rev-parse", "--git-common-dir"],
            cwd=repo_root, capture_output=True, timeout=5,
        )
        if r.returncode != 0:
            return None
        d = r.stdout.decode("utf-8", errors="replace").strip()
        return d if os.path.isabs(d) else os.path.join(repo_root, d)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


def _git_rev_list_range(repo_root, base, head="HEAD"):
    """Shas in `base..head`, oldest→newest. Empty list on error."""
    try:
        # See #2099: stdout is ASCII SHAs, but stderr can carry git error
        # messages referencing non-ASCII filenames — keep bytes raw.
        r = subprocess.run(
            [*GIT_CMD, "rev-list", "--reverse", "--topo-order", f"{base}..{head}"],
            cwd=repo_root, capture_output=True, timeout=10,
        )
        if r.returncode != 0:
            return []
        return [s for s in r.stdout.decode("utf-8", errors="replace").strip().split("\n") if s]
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return []


def _git_range_parents(repo_root, base, head="HEAD"):
    """{sha: [parent shas, first parent first]} for `base..head`.

    Empty on error: the caller then treats the range as linear, which reviews
    more, never less.
    """
    try:
        r = subprocess.run(
            [*GIT_CMD, "rev-list", "--parents", f"{base}..{head}"],
            cwd=repo_root, capture_output=True, timeout=10,
        )
        if r.returncode != 0:
            return {}
        rows = [line.split() for line in r.stdout.decode("utf-8", errors="replace").splitlines()]
        return {row[0]: row[1:] for row in rows if row}
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return {}


def _git_merge_resolved_files(repo_root, merge_sha, timeout=30):
    """(path, combined-diff hunks) for each source file a merge changed itself,
    or None on error, also when git takes longer than `timeout` seconds.

    The combined diff shows only lines that match none of the merge's parents:
    conflict resolutions and hand edits. A clean merge has none, and neither
    does a conflict settled by taking one side whole.
    """
    try:
        r = subprocess.run(
            [*GIT_CMD, "diff-tree", "--cc", "-M", "--no-commit-id", "-r", "--no-color",
             "--no-ext-diff", "--no-textconv", merge_sha],
            cwd=repo_root, capture_output=True, timeout=timeout,
        )
        if r.returncode != 0:
            return None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None
    files = []
    # Hunk lines start with one marker column per parent, so only a file
    # header starts with "diff --cc " in the first column.
    text = r.stdout.decode("utf-8", errors="replace")
    for section in re.split(r"^diff --cc ", text, flags=re.M)[1:]:
        header, _, body = section.partition("\n")
        path = header
        if header.startswith('"'):
            quoted = _read_quoted_path(header, 0)
            path = quoted[0] if quoted else None
        at = body.find("@@@")
        if path and at >= 0 and _section_is_reviewable(path, path):
            files.append((path, body[at:].rstrip("\n")))
    return files


def _git_diff_range(repo_root, base, head="HEAD", keeper=None):
    """`git diff -p base head`, as `keeper` leaves it, as text on success, None
    on error.

    Distinguishing failure from success-with-empty-diff matters: the push-sweep
    caller marks the tail reviewed when the diff is empty (nothing to review),
    but on failure (timeout, non-zero exit, missing git) it must NOT mark
    them reviewed — otherwise unreviewed commits get permanently silenced.
    """
    try:
        # GIT_CMD globally passes core.quotePath=false (see definition) so
        # non-ASCII paths in `diff --git a/... b/...` headers come through as
        # raw UTF-8, not C-quoted. Required by the downstream
        # parse_diff_into_files / extract_file_paths_from_diff regex.
        r = _run_diff_bounded(
            [*GIT_CMD, "diff", "-p", "--no-color", "--no-ext-diff", "--no-textconv", base, head],
            30, keeper, cwd=repo_root,
        )
        if r.returncode != 0:
            return None
        return r.stdout.decode("utf-8", errors="replace")
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


def _detect_main_branch(repo_root):
    for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        try:
            # See #2099: stdout is a SHA but stderr can carry non-ASCII git
            # warnings — keep bytes raw to avoid cp1252 reader-thread crash.
            r = subprocess.run(
                [*GIT_CMD, "rev-parse", "--verify", "-q", ref],
                cwd=repo_root, capture_output=True, timeout=5,
            )
            if r.returncode == 0 and r.stdout.strip():
                return ref
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            pass
    return None


# Commits turn_commit_shas reads.
TURN_COMMITS_MAX = 100


def turn_commit_shas(repo_root, since, until, head_before=None):
    """SHAs that `git commit` made in this checkout from `since` to `until`
    (epoch seconds), newest first, from its HEAD reflog. None when git cannot
    say. Not merges, picks, reverts or rebases: no review hook waits for
    those.

    Goes by the time of the reflog entry, so checking out or pulling
    somebody's recent commit does not count as making one (a commit made
    with GIT_COMMITTER_DATE set is dated by that). Those times are whole
    seconds; `head_before`, what HEAD was at `since`, leaves out the commits
    made earlier in that second."""
    try:
        # --date=unix makes %gd `HEAD@{<seconds>}`; %gs is free text, so last.
        r = subprocess.run(
            [*GIT_CMD, "log", "-g", "--no-show-signature", "--date=unix",
             "--basic-regexp", "--grep-reflog=^commit", "-n", str(TURN_COMMITS_MAX),
             "--format=%H %gd %gs", "HEAD", "--"],
            cwd=repo_root, capture_output=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError, ValueError):
        return None
    if r.returncode != 0:
        # A repository without a commit has nothing to count.
        return None if _git_rev_parse_head(repo_root) or not _git_toplevel(repo_root) else []
    since = int(since)
    entries = []
    for line in r.stdout.decode("utf-8", errors="replace").split("\n"):
        m = re.match(r"([0-9a-f]{40}(?:[0-9a-f]{24})?) HEAD@\{(\d+)\} commit(?! \((?:merge|cherry-pick)\))", line)
        if m and since <= int(m.group(2)) <= until:
            entries.append((m.group(1), int(m.group(2))))
    # Oldest match, as the turn itself can come back to where it started.
    for i in range(len(entries) - 1, -1, -1):
        if entries[i][1] > since:
            break
        if entries[i][0] == head_before:
            del entries[i:]
            break
    return list(dict.fromkeys(sha for sha, _ in entries))


def _git_reflog_recent_commits(repo_root, max_age_s=120, max_n=5):
    """Return (fresh_commit_shas, stale_count) from the HEAD reflog.

    Scans the last `max_n` reflog entries and returns the SHAs whose action is
    `commit*` AND whose commit timestamp is within `max_age_s` of now,
    newest-first. `stale_count` is the number of commit-action entries that
    were too old (so the caller can distinguish "no commit happened" from
    "commit happened earlier than the window").

    Used by commit-review when stdout-based `[branch sha]` detection fails
    (output piped/redirected/-q, or a chained command after `git commit`
    pushed the success line off — `git commit && git push` makes HEAD@{0}
    `update by push`, not `commit:`). The HEAD@{0}-only check
    keeps the not-yet-visible-HEAD skip rare; analysis showed the
    residual is dominated by these chained-command and noop-guard cases.

    Safety vs. blindly reading HEAD:
      - cross-repo (`cd ../other && git commit`): repo_root's own reflog has
        no fresh commit, so this returns ([], 0).
      - commit actually failed (pre-commit reject, nothing-staged): reflog's
        recent entries are the prior checkout/commit/reset → ([], 0) or only
        stale entries.
      - HEAD raced ahead (a second commit landed before this async hook ran):
        both commits appear in the scan and both get reviewed — correct.
      - prior Bash call's commit within the window: would be returned here,
        but the call site deduplicates against `.git/sg-reviewed-shas` so a
        SHA is reviewed at most once. This is also the non-overlap invariant
        with push-sweep.
    """
    if not repo_root:
        return [], 0
    try:
        # %gs (the reflog subject) is `commit: <commit-msg first line>` and can
        # contain `|`; put it LAST so split("|", 2) leaves it intact. %H is
        # hex and %ct is integer, so the first two fields are delimiter-safe.
        #
        # Bytes + decode utf-8/replace: %gs embeds commit-message subjects
        # which git stores as raw bytes — commits can be authored in
        # latin-1 / cp1252 / shift-jis etc., and text=True would raise
        # UnicodeDecodeError in the subprocess reader thread on Windows
        # cp1252 (subprocess.run returns r.stdout=None, then
        # r.stdout.splitlines() AttributeErrors). Mirrors the existing
        # migration at security_reminder_hook.py:540 — same pattern was
        # missed here. See anthropics/claude-plugins-official#2056.
        r = subprocess.run(
            [*GIT_CMD, "log", "-g", "-n", str(max_n),
             "--format=%H|%ct|%gs", "HEAD"],
            cwd=repo_root, capture_output=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError, ValueError):
        return [], 0
    if r.returncode != 0:
        return [], 0
    stdout = (r.stdout or b"").decode("utf-8", errors="replace")
    import time as _time
    now = int(_time.time())
    fresh, stale = [], 0
    # Object ids only.
    for idx, line in enumerate(stdout.split("\n")):
        parts = line.split("|", 2)
        if len(parts) != 3:
            continue
        sha, ct, subject = parts
        # `commit: msg`, `commit (amend): msg`, `commit (initial): msg`,
        # `commit (merge): msg` — all create a reviewable commit object.
        if not subject.startswith("commit") or not is_object_id(sha):
            continue
        try:
            age = now - int(ct)
        except ValueError:
            continue
        # HEAD@{0} (idx==0) is exempt from the age gate. The gate exists to
        # bound the WIDENED HEAD@{1..max_n-1} scan from picking up commits
        # made by *prior* Bash calls; HEAD@{0} is by definition the most
        # recent reflog entry and was previously accepted unconditionally
        # (_git_reflog_head_if_just_committed previously had no age check).
        # Applying max_age_s to idx==0 made the not-yet-visible-HEAD skip
        # noticeably more frequent on chained
        # `git commit && <slow command>` where %ct is >120s old by the
        # time the async PostToolUse hook fires.
        if idx == 0 or age <= max_age_s:
            fresh.append(sha)
        else:
            stale += 1
    return fresh, stale


# New name -> old name of a secret file, for the renames and copies git reported
# during this hook run. The Stop review limits its diff to a list of paths:
# with only the new name in it, git shows the secret's content as a new file,
# and the diff parsers cannot tell it came from a name they leave out.
_secret_rename_origins = {}


def _note_rename(old_path, new_path):
    if _is_secret_shaped(old_path) or (
            _is_key_file(old_path) and not _is_secret_shaped(new_path) and _is_reviewable_source(new_path)):
        _secret_rename_origins[new_path] = old_path


def _name_status_pairs(stdout):
    """(old path or None, path) for each entry of `git diff --name-status -z`
    output. Fields are `status\\0path\\0`, or `R<score>\\0old\\0new\\0` for a
    rename or copy, which is listed by its new name."""
    fields = (stdout or b"").decode("utf-8", errors="replace").split("\0")
    i = 0
    while i + 1 < len(fields):
        if not fields[i]:
            # `git log` can put an empty field between two commits.
            i += 1
            continue
        old = None
        if fields[i][:1] in ("R", "C") and i + 2 < len(fields):
            old = fields[i + 1]
            i += 1
        yield old, fields[i + 1]
        i += 2


def _git_name_only(cwd, base, include_untracked=False):
    """Return the set of repo-root-relative paths that differ from `base`,
    or None if git failed (unresolvable ref, not a repo, timeout). Callers
    must distinguish None (error → don't trust as a filter) from set()
    (genuinely nothing changed). `-c core.quotePath=false -z` keeps non-ASCII
    and space-containing paths intact.

    Against the work tree the set can also hold a file whose stat changed and
    whose content did not: the diff does not refresh the index. Callers
    intersect with `git status`, which compares content."""
    # Decode stdout/stderr as UTF-8 with errors="replace" instead of using
    # text=True. core.quotePath=false makes git emit raw UTF-8 for non-ASCII
    # paths, and text=True on Windows decodes via cp1252 strict — a non-ASCII
    # changed path would crash the subprocess reader thread, leave
    # result.stdout=None, and propagate AttributeError out of the helper.
    # Same fix shape as diffstate._list_untracked. See #2056.
    if not is_revision(base):
        debug_log("_git_name_only: not a revision")
        return None

    def _run(env):
        # core.quotePath=false comes from GIT_CMD globally (see definition).
        result = subprocess.run(
            [*GIT_CMD, "diff", IGNORE_SUBMODULES, "--name-status", "-z", base],
            cwd=cwd, capture_output=True, timeout=30,
            env=env,
        )
        if result.returncode != 0:
            stderr_str = (result.stderr or b"").decode("utf-8", errors="replace")
            debug_log(f"_git_name_only({base!r}) rc={result.returncode}: {stderr_str[:200]}")
            return None
        names = set()
        for old, new in _name_status_pairs(result.stdout):
            if old:
                _note_rename(old, new)
            names.add(new)
        return names

    try:
        # The diff only reads the index (diff.autoRefreshIndex is off in
        # GIT_CMD); a copy is for `add -N` alone.
        if not include_untracked:
            return _run(None)
        with _temp_index(cwd) as env:
            return _run(env)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError, ValueError) as e:
        debug_log(f"_git_name_only({base!r}) error: {e}")
        return None


def _git_status_porcelain(cwd, drop=None, max_paths=None):
    """One `git status --porcelain=v1 -z` → (tracked_dirty, untracked) sets of
    repo-root-relative paths, or (None, None) on error. Replaces the
    `_temp_index + git diff HEAD --name-only` pair for the v2 dirty_now
    computation: faster in large repos, and yields the
    untracked set separately so the later get_git_diff can do a targeted
    `add -N -- <files>` instead of a whole-tree `add -N .`.

    -uall: list individual files inside untracked directories (default
    collapses to `dir/`). Required so the untracked set subtracts cleanly
    against the UPS-time `_list_untracked` snapshot, which uses ls-files and
    therefore always lists individual files.

    The output is read as it arrives. With `max_paths`, more untracked paths
    than that are pruned of those `drop` is true for; if more than `max_paths`
    are still left, the set stops growing and is incomplete."""
    tracked, untracked, renames = set(), set(), []
    renamed_to = None
    prune_at = max_paths
    full = False

    def take(record):
        nonlocal renamed_to, prune_at, full
        # Lenient decode: same UTF-8 + errors="replace" pattern as the
        # sibling helpers, for non-ASCII paths. See #2056.
        e = record.decode("utf-8", errors="replace")
        # Rename/copy entries are XY new\0old\0: the second field is the
        # origin path, not a new 2-char-status entry.
        if renamed_to is not None:
            renames.append((e, renamed_to))
            renamed_to = None
            return
        if not e:
            return
        xy, path = e[:2], e[3:]
        if xy != "??":
            tracked.add(path)
            if "R" in xy or "C" in xy:
                renamed_to = path
        # With -uall only a nested repository is listed as `dir/`.
        # It is not a file to review; see diff.ignoreSubmodules.
        elif not full and not path.endswith("/"):
            untracked.add(path)
            if prune_at is not None and len(untracked) > prune_at:
                untracked.difference_update([p for p in untracked if drop(p)])
                full = len(untracked) > max_paths
                # Doubling keeps the total cost of pruning linear.
                prune_at = max(max_paths, 2 * len(untracked))

    try:
        records = _NulRecords(take)
        # core.quotePath=false comes from GIT_CMD globally (see definition).
        r = _run_streamed(
            [*GIT_CMD, "status", IGNORE_SUBMODULES, "--porcelain=v1", "-uall", "-z"],
            30, records.feed, feed_counts=False, cwd=cwd,
        )
        if r.returncode != 0:
            stderr_str = (r.stderr or b"").decode("utf-8", errors="replace")
            debug_log(f"_git_status_porcelain rc={r.returncode}: {stderr_str[:200]}")
            return None, None
        records.close()
        for old, new in renames:
            _note_rename(old, new)
        return tracked, untracked
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError, ValueError) as e:
        # ValueError guards against any future strict-decode regression
        # so the helper degrades to (None, None) instead of crashing.
        debug_log(f"_git_status_porcelain error: {e}")
        return None, None



def _is_ancestor(cwd, maybe_ancestor, descendant):
    """True if `maybe_ancestor` is reachable from `descendant` (i.e. HEAD
    moved forward via commit/merge, not sideways via checkout)."""
    return _ancestry(cwd, maybe_ancestor, descendant) is True


def _has_commit(cwd, rev):
    """Whether git finds the commit, without downloading it. Raises as
    subprocess.run does."""
    return subprocess.run(
        [*GIT_CMD, "rev-list", "--missing=allow-any", "--no-walk", "--max-count=1", f"{rev}^{{commit}}"],
        cwd=cwd, capture_output=True, timeout=5, env=no_download_env(),
    ).returncode == 0


def _head_is_unborn(cwd):
    """True when git says that HEAD names no commit yet, as in a new repository
    or on an orphan branch. False also when git fails."""
    try:
        return subprocess.run(
            [*GIT_CMD, "rev-parse", "--verify", "-q", "HEAD"],
            cwd=cwd, capture_output=True, timeout=5,
        ).returncode == 1
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return False


def _ancestry(cwd, maybe_ancestor, descendant):
    """As _is_ancestor, but None when git failed and the answer is not known. A
    commit that this repository does not have is no ancestor."""
    if not (is_revision(maybe_ancestor) and is_revision(descendant)):
        return False
    try:
        # See #2099: only returncode matters, but text=True spawns reader
        # threads that decode stderr — git error messages can carry non-ASCII
        # filenames. Drop text=True to keep bytes raw, avoid cp1252 crash.
        result = subprocess.run(
            [*GIT_CMD, "merge-base", "--is-ancestor", maybe_ancestor, descendant],
            cwd=cwd, capture_output=True, timeout=5,
        )
        if result.returncode in (0, 1):
            return result.returncode == 0
        # git answers about the one and not about the other: it has no such commit.
        return False if _has_commit(cwd, descendant) and not _has_commit(cwd, maybe_ancestor) else None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


_DEFAULT_FILE_DIFF_BYTES = 4 * 1024 * 1024
_LATE_FILE_DIFF_BYTES = 256 * 1024
_LAST_FILE_DIFF_BYTES = 96 * 1024


def _file_diff_cap():
    """SG_MAX_FILE_DIFF_BYTES, or the default when it is unset, not a number
    or not positive. Never below what a late file keeps, which is well above
    what the review prompt takes of one file."""
    try:
        n = int(os.environ.get("SG_MAX_FILE_DIFF_BYTES", ""))
    except ValueError:
        return _DEFAULT_FILE_DIFF_BYTES
    if n <= 0:
        return _DEFAULT_FILE_DIFF_BYTES
    return max(n, _LATE_FILE_DIFF_BYTES)


# How much of one file's diff the Stop review keeps while it reads git's
# output: this much from the start of the file's section, and as much again
# of the added lines after that. The review prompt takes far less of a file
# (DIFF_PER_FILE_BYTES); the rest is for filter_preexisting_from_diff, which
# needs the removed and the added side of a rewritten file.
MAX_FILE_DIFF_BYTES = _file_diff_cap()
# Past this much kept in total, a further file keeps _LATE_FILE_DIFF_BYTES
# the same two ways; past four times as much, _LAST_FILE_DIFF_BYTES from its
# start, which is still more than the review prompt takes of one file.
MAX_KEPT_DIFF_BYTES = 4 * MAX_FILE_DIFF_BYTES
_SECTION_MARK = b"\ndiff --git "
_MAX_HEADER_BYTES = 64 * 1024
_CUT_MARK = b"\\ [cut by security-guidance: the rest of this file's diff was not read]\n"

# What the last get_git_diff read, for the Stop hook's metrics: bytes of git
# output, reviewable files whose diff was cut and the bytes cut from them,
# and diffs that hit the timeout during this hook run. The commit and push
# reviews report the first and the last.
_diff_read = {"bytes": 0, "cut_files": 0, "cut_bytes": 0, "timeouts": 0}


class _DiffKeeper:
    """Takes `git diff` output as it arrives and keeps only what the review
    can use: the header line of every file, and a bounded part of each file
    parse_diff_into_files would keep. A turn that wrote large data files no
    longer puts their whole diff in memory."""

    def __init__(self):
        self.parts = []
        self.kept = 0
        self.seen = 0
        self.cut_files = 0
        self.cut_bytes = 0
        # Unhandled input. Starts as a newline that is not git's, so a header
        # at the very start of the output is found like any other.
        self._pending = b"\n"
        self._at_start = True
        self._reviewable = True
        self._room = self._added_room = MAX_FILE_DIFF_BYTES
        self._cut = False
        self._ends_nl = True
        # Past the cut: whether the next byte starts a line, and whether the
        # line being read is an added one.
        self._bol = True
        self._in_added = False

    def feed(self, data):
        buf = self._pending + data
        pos = 0
        while True:
            i = buf.find(_SECTION_MARK, pos)
            if i < 0:
                # Hold back a tail that could be the start of a header.
                end = max(pos, len(buf) - len(_SECTION_MARK) + 1)
                self._keep(buf, pos, end)
                self._pending = buf[end:]
                return
            j = buf.find(b"\n", i + 1)
            if j < 0 and len(buf) - i <= _MAX_HEADER_BYTES:
                # The header line is not complete yet.
                self._keep(buf, pos, i)
                self._pending = buf[i:]
                return
            self._keep(buf, pos, i + 1)
            if j >= 0:
                self._begin(buf[i + 1:j])
            pos = i + 1

    def _begin(self, header):
        """A new file's section starts with this `diff --git ` line."""
        self._end_section()
        text = header[len(_SECTION_MARK) - 1:].decode("utf-8", errors="replace")
        paths = _parse_diff_header(text)
        # A section the parser drops, or whose header it cannot read and only
        # counts, keeps its header line.
        self._reviewable = bool(paths) and _section_is_reviewable(
            paths[1] or paths[0], paths[0])
        if not self._reviewable:
            self._room, self._added_room = len(header) + 1, 0
        elif self.kept > 4 * MAX_KEPT_DIFF_BYTES:
            self._room, self._added_room = max(len(header) + 1, _LAST_FILE_DIFF_BYTES), 0
        elif self.kept > MAX_KEPT_DIFF_BYTES:
            self._room = self._added_room = max(len(header) + 1, _LATE_FILE_DIFF_BYTES)
        else:
            self._room = self._added_room = MAX_FILE_DIFF_BYTES
        self._cut = False

    def _end_section(self):
        if not self._ends_nl:
            # Cut inside a line: end it, so what follows starts a line.
            self._append(b"\n")
        if self._cut:
            self._append(_CUT_MARK)

    def _append(self, piece):
        self.parts.append(piece)
        self.kept += len(piece)
        self._ends_nl = piece.endswith(b"\n")

    def _keep(self, buf, start, end):
        if self._at_start and end > start:
            self._at_start = False
            start += 1
        n = end - start
        if n <= 0:
            return
        self.seen += n
        take = min(n, self._room)
        if take:
            self._append(buf[start:start + take])
            self._room -= take
        if take == n or not self._reviewable:
            return
        if not self._cut:
            self._cut = True
            self.cut_files += 1
            self._bol = self._ends_nl
            self._in_added = False
        self.cut_bytes += n - take - self._keep_added(buf, start + take, end)

    def _keep_added(self, buf, pos, end):
        """Past a file's cut, keep its added lines only, up to as much again.
        A rewritten file lists every removed line before the first added one,
        and the review is about the added ones. Returns the bytes kept."""
        kept = 0
        run = -1  # where a run of added lines not yet appended starts
        while pos < end and self._added_room > 0:
            if self._bol:
                self._bol = False
                self._in_added = buf.startswith(b"+", pos)
                if self._in_added and run < 0 and not self._ends_nl:
                    self._append(b"\n")
            if not self._in_added:
                if run >= 0:
                    self._append(buf[run:pos])
                    run = -1
                nxt = buf.find(b"\n+", pos, end)
                if nxt < 0:
                    self._bol = buf.endswith(b"\n", pos, end)
                    break
                pos = nxt + 1
                self._bol = True
                continue
            nl = buf.find(b"\n", pos, end)
            stop = end if nl < 0 else nl + 1
            take = min(stop - pos, self._added_room)
            if run < 0:
                run = pos
            self._added_room -= take
            kept += take
            self._bol = nl >= 0
            if pos + take < stop:
                self._append(buf[run:pos + take])
                run = -1
            pos = stop
        if run >= 0:
            self._append(buf[run:pos])
        return kept

    def result(self):
        self._keep(self._pending, 0, len(self._pending))
        self._pending = b""
        self._end_section()
        self._cut = False
        return b"".join(self.parts)


# The bytes of a UTF-8 character after its first.
_UTF8_CONTINUATION = bytes(range(0x80, 0xc0))
# Added lines past what a file keeps that are still counted.
_MAX_COUNTED_LINES = 50_000
# The least read at once of what a file keeps, so bytes that count for little
# do not make many steps.
_MIN_PIECE = 1024


class _ReviewDiffKeeper(_DiffKeeper):
    """_DiffKeeper for the commit and push reviews, which send the first
    `file_chars` characters of a file's diff at most and give up on a diff of
    more than `max_files` files. A file keeps that many characters, and an
    empty `+` line for each added line after them: _prioritize_diff_files
    counts those. Files that within_file_limit leaves out keep no content once
    there are more than `max_files`, and do not count towards giving up. A file
    parse_diff_into_files drops keeps the lines before its content, which say
    where it came from. Past `max_files` only what the parser needs to list
    each file is kept, for the ones already read too.
    What comes before the first file (`git show` prints the commit there) is
    not kept."""

    def __init__(self, max_files, file_chars):
        super().__init__()
        self._max_files = max_files
        self._file_chars = file_chars
        self._files = set()   # with a hunk, so far
        self._later = set()   # those of a kind within_file_limit leaves out first
        self._heads = []      # each section, cut down to list its file
        self._section = []
        self._path = None
        self._full = False    # whether its content is kept
        # What the section still takes, and the added lines after that.
        self._chars_left = self._bytes_left = 0
        self._more_added = 0
        self._after_nl = False
        # A section's first hunk starts within this many bytes: the lines
        # before it name each path two more times at most, as `rename from`
        # and `rename to`, and as `---` and `+++`.
        self._head_bytes = 0

    def _over(self):
        return len(self._files) - len(self._later) > self._max_files

    def _takes(self, path):
        if self._over():
            return False
        return len(self._files) <= self._max_files or not _is_later_kind(path)

    def _begin(self, header):
        self._end_section()
        text = header[len(_SECTION_MARK) - 1:].decode("utf-8", errors="replace")
        paths = _parse_diff_header(text)
        path = paths and (paths[1] or paths[0])
        self._path = path if path and _section_is_reviewable(path, paths[0]) else None
        self._head_bytes = self._chars_left = 3 * len(header) + 512
        self._full = bool(self._path) and self._takes(self._path)
        if self._full:
            # More than the review takes, so it still says the file was cut.
            self._chars_left += self._file_chars + 1
        # Text that is not UTF-8 can be all continuation bytes.
        self._bytes_left = 4 * self._chars_left

    def _keep(self, buf, start, end):
        if self._at_start and end > start:
            self._at_start = False
            start += 1
        self.seen += max(end - start, 0)
        while start < end and self._chars_left > 0 and self._bytes_left > 0:
            piece = buf[start:min(end, start + max(self._chars_left, _MIN_PIECE),
                                  start + self._bytes_left)]
            self._section.append(piece)
            self._bytes_left -= len(piece)
            self._chars_left -= len(piece.translate(None, _UTF8_CONTINUATION))
            self._after_nl = piece.endswith(b"\n")
            start += len(piece)
        if start < end and self._full:
            self._more_added += (buf.count(b"\n+", start, end)
                                 + (self._after_nl and buf.startswith(b"+", start)))
            self._after_nl = buf.endswith(b"\n", start, end)

    def _end_section(self):
        data = b"".join(self._section)
        more_added = min(self._more_added, _MAX_COUNTED_LINES)
        self._section = []
        self._chars_left = self._bytes_left = self._more_added = 0
        if not data:
            return
        if not data.endswith(b"\n"):
            data += b"\n"
        head = data[:self._head_bytes]
        if self._path:
            at = head.find(b"\n@@")
            if at >= 0:
                head = head[:head.index(b"\n")] + b"\n@@\n"
                self._files.add(self._path)
                if _is_later_kind(self._path):
                    self._later.add(self._path)
        else:
            at = head.find(b"\n--- ")
            head = head[:at + 1] if at >= 0 else head
        if not head.endswith(b"\n"):
            # The next file's header has to start a line.
            head += b"\n"
        self._heads.append(head)
        if self._over():
            self.parts = self._heads
        else:
            self.parts.append(data + b"+\n" * more_added if self._full else head)


class _NulRecords:
    """Splits `-z` output that arrives in chunks and calls `take` with the
    bytes of each record. close() gives it an unterminated last one."""

    def __init__(self, take):
        self._take = take
        self._tail = bytearray()

    def feed(self, chunk):
        parts = chunk.split(b"\0")
        self._tail += parts[0]
        if len(parts) == 1:
            return
        self._take(bytes(self._tail))
        self._tail = bytearray(parts.pop())
        for record in parts[1:]:
            self._take(record)

    def close(self):
        if self._tail:
            self._take(bytes(self._tail))


def _run_streamed(cmd, timeout, feed, feed_counts=True, **kwargs):
    """subprocess.run(cmd, capture_output=True, timeout=timeout), except that
    stdout is handed to `feed` in chunks and not held, and only the start of
    stderr is returned. With feed_counts=False, time spent in `feed` does not
    count against `timeout`."""
    deadline = time.monotonic() + timeout
    try:
        err = tempfile.TemporaryFile()
    except OSError:
        err = None
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                             stderr=err if err is not None else subprocess.DEVNULL,
                             **kwargs)
        failed = []
        given_up = []
        # Seconds spent in finished `feed` calls, and when the running one
        # began. One tuple, so the other thread never sees half an update.
        fed = (0.0, None)

        def _left():
            done, since = fed
            if since is not None:
                done += time.monotonic() - since
            return deadline + (0 if feed_counts else done) - time.monotonic()

        def _read():
            nonlocal fed
            try:
                while not given_up:
                    chunk = p.stdout.read1(65536)
                    if not chunk or given_up:
                        break
                    fed = (fed[0], time.monotonic())
                    feed(chunk)
                    fed = (fed[0] + time.monotonic() - fed[1], None)
            except BaseException as e:
                failed.append(e)

        # Read on a thread, so the timeout holds even while something git
        # started still has the pipe open after git itself is gone.
        reader = threading.Thread(target=_read, daemon=True)
        timed_out = False
        try:
            try:
                reader.start()
            except RuntimeError as e:
                failed.append(e)
            else:
                wait = timeout
                while wait > 0 and reader.is_alive():
                    # The floor keeps a long `feed` from making this spin.
                    reader.join(max(wait, 0.05))
                    wait = _left()
                timed_out = reader.is_alive()
            if timed_out or failed:
                p.kill()
            try:
                returncode = p.wait(max(_left(), 0.1))
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            if timed_out or failed or p.returncode is None:
                # The reader may be left waiting on a pipe something else
                # holds: it keeps nothing more, and the pipe stays its.
                given_up.append(True)
                p.kill()
                p.wait()
                if reader.ident is not None:
                    reader.join(1)
            if not reader.is_alive():
                p.stdout.close()
        if timed_out:
            raise subprocess.TimeoutExpired(cmd, timeout)
        if failed:
            raise OSError(f"reading the output of git failed: {failed[0]!r}")
        stderr = b""
        if err is not None:
            err.seek(0)
            stderr = err.read(4096)
        return subprocess.CompletedProcess(cmd, returncode, None, stderr)
    finally:
        if err is not None:
            err.close()


def _run_diff_bounded(cmd, timeout, keeper=None, **kwargs):
    """subprocess.run(cmd, capture_output=True, timeout=timeout) for a
    `git diff`, except that stdout goes through a _DiffKeeper instead of being
    held whole."""
    keeper = keeper or _DiffKeeper()
    try:
        r = _run_streamed(cmd, timeout, keeper.feed, **kwargs)
    except subprocess.TimeoutExpired:
        _diff_read["timeouts"] += 1
        raise
    finally:
        _diff_read["bytes"] += keeper.seen
    r.stdout = keeper.result()
    _diff_read["cut_files"] += keeper.cut_files
    _diff_read["cut_bytes"] += keeper.cut_bytes
    return r


def unreadable_files(cwd, paths):
    """Those of `paths` that are files this process cannot open for reading."""
    closed = set()
    for path in paths or ():
        full = os.path.join(cwd, path)
        if os.path.isfile(full) and not os.path.islink(full):
            try:
                open(full, "rb").close()
            except OSError:
                closed.add(path)
    return closed


def get_git_diff(cwd, baseline_sha, full_context=False, paths=None, untracked_paths=None):
    """
    Get the git diff between the baseline SHA and the current working tree,
    including untracked (new) files.

    Uses a temporary copy of the git index (GIT_INDEX_FILE) so the user's
    real index is never modified. The temp index gets intent-to-add entries
    for untracked files, making them visible in the diff output. Cleanup
    is just deleting the temp file in a finally block.

    If `paths` is given, the diff is restricted to those paths (relative to
    cwd; absolute paths are converted, paths outside cwd are dropped).
    A path list too long for one command is cut down to reviewable source
    files: see _run_git_on_review_paths.
    `untracked_paths` (repo-root-relative) is forwarded to _temp_index so it
    can add only those files instead of scanning the whole worktree.
    The output is read through _DiffKeeper: files the review would drop come
    back as their header line only, and a file's diff past
    MAX_FILE_DIFF_BYTES is cut down to its added lines.
    """
    _path_list_too_long.clear()
    _add_failed["left_out"] = False
    _diff_read.update(bytes=0, cut_files=0, cut_bytes=0)
    if not is_revision(baseline_sha):
        debug_log("get_git_diff: not a revision")
        return None
    pathspec = _diff_pathspec(cwd, paths)
    if paths and not pathspec:
        # Caller restricted to specific paths but none are inside this repo
        # (e.g. only ~/.claude/... edits). Returning "" flows to skip(6); an
        # empty pathspec would mean an UNRESTRICTED diff — the bug this whole
        # change exists to fix.
        return ""

    # core.quotePath=false comes from GIT_CMD globally (see definition).
    args = ["diff", IGNORE_SUBMODULES, "--no-color", "--no-ext-diff", "--no-textconv", baseline_sha] + (["--unified=99999"] if full_context else [])

    def _run(env):
        if pathspec:
            results = _run_git_on_review_paths(args, pathspec[1:], timeout=30, run=_run_diff_bounded, cwd=cwd, env=env)
        else:
            results = [_run_diff_bounded([*GIT_CMD, *args], 30, cwd=cwd, env=env)]
        if not results:
            _path_list_too_long.add("none_reviewable")
        for result in results:
            if result.returncode != 0:
                debug_log(f"git diff failed: {result.stderr[:200].decode('utf-8', errors='replace')}")
                return None
        # Decode with errors='replace' so binary diffs don't crash
        return b"".join(r.stdout for r in results).decode("utf-8", errors="replace")

    try:
        if untracked_paths is not None and not untracked_paths:
            # Nothing to `add -N`, and the diff only reads the index.
            return _run(None)
        with _temp_index(cwd, untracked_paths) as env:
            # env is None when there is no index (bare repo / not a repo)
            # or no copy slot — diff still runs, just without
            # untracked-file support.
            return _run(env)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
        debug_log(f"git diff error: {e}")
        if isinstance(e, OSError) and _too_many_args(e):
            _path_list_too_long.add("gave_up")
        return None


# Endings a file has on top of its own while it is a template: `.npmrc.j2` is
# an `.npmrc`.
_TEMPLATE_EXTENSIONS = frozenset((
    '.tmpl', '.tpl', '.gotmpl', '.j2', '.jinja', '.jinja2', '.njk', '.erb', '.eex', '.hbs', '.handlebars',
    '.mustache', '.liquid', '.ftl',
))

# Those used for pages only, with no other ending below.
_PAGE_TEMPLATES = ('.erb', '.eex', '.hbs', '.handlebars', '.mustache', '.liquid')

# `home.page.tmpl`, `welcome.text.erb`, `show.pdf.erb`: an ending that says what
# the page is for. Other endings the review does not know stay out, because
# `wg0.conf.j2` is no more code than `wg0.conf`.
_PAGE_PART_EXTENSIONS = frozenset((
    '.page', '.layout', '.partial', '.component', '.fragment', '.email', '.mail', '.text', '.turbo_stream',
    '.xhtml', '.mjml', '.pdf', '.svg', '.rss', '.atom',
))
# A Shopify page's other version is `templates/product.<any name>.liquid`.
_LIQUID_PAGE_RE = re.compile(
    r'/templates/(?:404|article|blog|cart|collection|index|list-collections|metaobject|page|product|search)'
    r'\.(?!(?:conf|cnf|cfg|ini|env|key|pem|crt|secrets?|txt|xml)\.)[\w-]+\.liquid')

# Templates with an ending of their own for the whole file: pages, and pages
# that often hold server code.
_VIEW_EXTENSIONS = frozenset((
    '.haml', '.slim', '.tag', '.ascx', '.cshtml', '.vbhtml', '.razor', '.twig', '.pug', '.heex', '.leex', '.gohtml',
))
# They declare what other files do.
_INTERFACE_EXTENSIONS = frozenset(('.graphql', '.gql', '.proto'))
_SERVER_PAGE_EXTENSIONS = frozenset(('.jsp', '.jspx', '.aspx', '.ashx', '.phtml', '.astro'))

# Kinds of files the review took up after the ones below; counted on their
# own, to show how much of the reviews they are.
_LATER_EXTENSIONS = frozenset((
    # other languages, and other endings of the ones below
    '.cc', '.cxx', '.hh', '.hxx', '.m', '.mm', '.kts', '.pyw', '.pyx',
    '.dart', '.ex', '.exs', '.erl', '.pl', '.pm', '.lua', '.r', '.jl', '.zig',
    '.fs', '.fsx', '.vb', '.clj', '.cljs', '.sol', '.vy',
    # scripts, builds, infrastructure, interfaces
    '.bat', '.cmd', '.psm1', '.mk', '.cmake', '.bzl', '.bazel', '.nix', '.bicep',
)) | _INTERFACE_EXTENSIONS | _TEMPLATE_EXTENSIONS | _VIEW_EXTENSIONS | _SERVER_PAGE_EXTENSIONS
# Server configuration and dependency lists. Other `.conf`, `.ini`, `.txt` and
# `.xml` files stay out: they are mostly data, and some hold passwords.
_LATER_BASENAMES = frozenset((
    'nginx.conf', 'httpd.conf', 'apache2.conf', '.htaccess', 'haproxy.cfg', 'web.config',
    'androidmanifest.xml', 'pom.xml', 'go.mod', 'cmakelists.txt',
))
# pip's, by the names in use: `product-requirements.txt` is a text.
_PIP_LIST = (r'(?:base|common|core|main|min|all|full|app|web|api|dev|develop|development|local|debug|docs?|tests?|testing|ci'
             r'|lint|qa|build|tools?|typing|extras?|optional|runtime|prod|production|stag(?:e|ing)|deploy|pip|python|gpu|cpu)')
_REQUIREMENTS_RE = re.compile(
    rf'(?:.*/)?(?:(?:(?:{_PIP_LIST}|constraints)[._-])*(?:requirements|constraints)(?:[._-][\w.-]*)?'
    r'|(?:requirements|constraints)/[\w.-]+)\.(?:txt|in)')


def _is_later_kind(file_path):
    path = file_path.replace("\\", "/").lower()
    base = os.path.basename(path)
    if base.split(".", 1)[0] in SOURCE_CODE_BASENAMES:
        return False   # `Dockerfile.j2` was always read
    return (os.path.splitext(base)[1] in _LATER_EXTENSIONS
            or base in _LATER_BASENAMES
            or bool(_REQUIREMENTS_RE.fullmatch(path)))


def count_later_kinds(diff_files):
    return sum(1 for file_path, _ in diff_files if _is_later_kind(file_path))


def within_file_limit(diff_files, max_files):
    """A review gives up on more than `max_files` files. Files of the later
    kinds get the room the others leave, so that they never make it give up on
    a change it would review without them. Returns the files and how many are
    left out."""
    room = max(0, max_files - len(diff_files) + count_later_kinds(diff_files))
    kept = []
    for f in diff_files:
        if _is_later_kind(f[0]):
            if not room:
                continue
            room -= 1
        kept.append(f)
    return kept, len(diff_files) - len(kept)


# Source file extensions worth reviewing for security
SOURCE_CODE_EXTENSIONS = _LATER_EXTENSIONS | {
    '.py', '.js', '.ts', '.jsx', '.tsx', '.go', '.java', '.rb', '.php',
    '.rs', '.c', '.cpp', '.h', '.hpp', '.cs', '.swift', '.kt', '.scala',
    '.html', '.htm', '.ejs', '.yaml', '.yml', '.properties',
    '.mjs', '.cjs', '.mts', '.cts', '.vue', '.svelte',
    '.sh', '.bash', '.zsh', '.fish', '.ksh', '.ps1', '.sql',
    '.gradle', '.groovy',
    '.tf', '.hcl', '.tfvars',
    '.json', '.toml', '.ipynb',
}

# Reviewable files identified by basename rather than extension (lowercased).
# These are by-convention extensionless but contain executable recipes/DSL
# with shell/exec surface (Make recipes, Jenkinsfile Groovy, Rakefile Ruby).
SOURCE_CODE_BASENAMES = {
    'dockerfile', 'makefile', 'gnumakefile', 'jenkinsfile', 'vagrantfile',
    'rakefile', 'gemfile', 'procfile', 'brewfile', 'justfile',
}

# Extensionless basenames that are NOT source — plain-text metadata. Anything
# extensionless not in this set is treated as source (likely a shebang script
# under bin/ or scripts/). Analysis of skipped reviews found
# extensionless executables (bin/deploy, scripts/run-canary) were the largest
# remaining false-negative class — they carry shell-injection surface but
# `splitext` gives '' so they were filtered out. _cap_files_for_prompt bounds
# the byte cost downstream, and the reviewer ignores prose, so opting
# extensionless IN with this small deny-list is the better default than
# opting OUT.
NON_SOURCE_EXTENSIONLESS_BASENAMES = {
    'license', 'licence', 'copying', 'notice', 'patents', 'authors',
    'contributors', 'maintainers', 'changelog', 'changes', 'news',
    'readme', 'todo', 'install', 'version', 'codeowners',
    'owners', 'copyright',
}

# Those that are documents as templates too. `todo.hbs` is a page.
_DOCUMENT_NAME_RE = re.compile(r'(?:licen[cs]e|copying|authors|contributors|changelog|readme|codeowners|copyright)(?:[_-].*)?')

# Directory components and file suffixes that are never worth reviewing even
# when the extension is in SOURCE_CODE_EXTENSIONS — vendored deps, build
# output, generated code, minified bundles, lockfiles, protobuf stubs.
# Matched as path *components* (so `node_modules/` matches anywhere in the
# path, not just as a prefix) and as case-sensitive suffixes (the ecosystems
# that emit `.min.js` / `_pb2.py` / `.pb.go` are case-consistent).
SKIP_PATH_PATTERNS = (
    'node_modules/', 'dist/', 'build/', '.next/', 'vendor/',
    '__generated__/', '__pycache__/', '.venv/', 'target/',
)
SKIP_FILE_SUFFIXES = (
    '.min.js', '.min.css', '.d.ts', '.d.mts', '.d.cts',
    '.lock', '_pb2.py', '.pb.go', '.pb.cc', '.g.dart', '.freezed.dart',
    '.pb.dart', '.pbenum.dart', '.pbjson.dart', '.pbgrpc.dart', '.pbserver.dart',
    '.pbobjc.m', '.pbrpc.m', '.pb.ex',
)

# Files that hold secrets by naming convention are never sent for review. The
# review covers everything dirty in the work tree, including files the user
# changed and Claude never opened, so a key file or an encrypted dotfile source
# would otherwise leave the machine in the review request. The list is kept to
# names that are secret stores by convention; ordinary source such as
# `private_api.py` or `id_generator.py` stays reviewable.
_SSH_PRIVATE_KEY_BASENAMES = frozenset((
    'id_rsa', 'id_dsa', 'id_ecdsa', 'id_ecdsa_sk', 'id_ed25519',
    'id_ed25519_sk', 'id_xmss',
))
_PRIVATE_KEY_NAME_SUFFIXES = ('_rsa', '_dsa', '_ecdsa', '_ed25519')
# `.credentials.json` and `.claude.json` are Claude Code's own files: sign-in
# tokens, a saved API key, MCP server secrets. Claude Code rewrites them as it
# runs, so they show up as changed when its config directory is a git repo.
_CREDENTIAL_BASENAMES = frozenset((
    'credentials', '.netrc', '.pgpass', '.npmrc', '.pypirc',
    '.git-credentials', '.dockercfg', '.credentials.json', '.claude.json',
))
# chezmoi encodes a target file's attributes as stacked name prefixes
# (`private_dot_netrc`, `encrypted_private_token`); `dot_` stands for a
# leading dot.
_CHEZMOI_ATTR_PREFIXES = (
    'after_', 'before_', 'create_', 'empty_', 'encrypted_', 'exact_',
    'executable_', 'external_', 'literal_', 'modify_', 'once_', 'onchange_',
    'private_', 'readonly_', 'remove_', 'run_', 'symlink_',
)
# An `encrypted_` source keeps its target's name, so `encrypted_store.py` could
# be either ciphertext or code about encryption. Treat it as ciphertext only
# when it has no extension or a data-file one.
_ENCRYPTED_DATA_EXTENSIONS = frozenset((
    '', '.json', '.yaml', '.yml', '.toml', '.properties', '.tfvars',
))


# Paths skipped as secret-shaped during this hook run. The Stop hook reports
# the count (never the names) so the skip can be watched in telemetry.
_secret_shaped_skipped = set()


def _skip_secret_shaped(file_path):
    if not _is_secret_shaped(file_path):
        return False
    _secret_shaped_skipped.add(file_path)
    return True


def _without_template_ending(name):
    stem, ext = os.path.splitext(name)
    while stem and ext in _TEMPLATE_EXTENSIONS:
        name = stem
        stem, ext = os.path.splitext(name)
    return name


# A template that is written to a secret file mostly has no dot: `env.j2`,
# `pgpass.j2`, `ldap_password.j2`. `forgot_password.tmpl` is a page.
_SECRET_TEMPLATE_RE = re.compile(
    r"(?:[\w-]*[_-])?(?:secrets?|credentials?|creds|passwords|passwd|htpasswd|pgpass|netrc|npmrc|pypirc"
    r"|(?:dot)?env(?:rc|[_-]?(?:file|vars?))?|environment|api[_-]?keys?|kubeconfig|s3cfg|vault[_-]?token"
    r"|(?:private|secret|access|signing|encryption|host|ssh|ssl|tls|rsa|ecdsa|ed25519)[_-]?key)"
    r"|(?!.*(?:forgot|lost|reset|recover|change|update|edit|new|set|create|confirm|enter|your|user|login|show|_form)[_-])"
    r"[\w-]*[a-z0-9][_-]pass(?:word)?"
    r"|git-credentials|dockercfg|boto|authinfo|smbcredentials|(?:bash|zsh)_history|[a-z]{2,}rc")


def _is_secret_template(name, full):
    """Whether `name`, which the template `full` stands for, is a secret file's."""
    stem, ext = os.path.splitext(name)
    ext = ext.partition('+')[0]
    if name == 'claude.json' or name == 'password' and full.endswith('.j2'):
        return True
    return (ext not in SOURCE_CODE_EXTENSIONS and ext not in _PAGE_PART_EXTENSIONS
            and bool(_SECRET_TEMPLATE_RE.fullmatch(stem)))


def _is_readable_template(path):
    """Whether the review reads a template, by the file it stands for."""
    name = _without_template_ending(os.path.basename(path))
    target = _chezmoi_target(name)[0]
    stem, inner = os.path.splitext(target)
    inner, _, variant = inner.partition('+')   # `show.html+phone.erb`
    if not inner and not target.startswith('.'):
        return not _DOCUMENT_NAME_RE.fullmatch(name)
    return (_is_reviewable_source(target)
            or inner in _PAGE_PART_EXTENSIONS
            or bool(variant) and inner in SOURCE_CODE_EXTENSIONS
            or bool(_LIQUID_PAGE_RE.search('/' + path)))


def _chezmoi_target(base):
    """The name chezmoi writes a source file to, and whether it is encrypted."""
    target = base
    encrypted = False
    stripped = True
    while stripped:
        stripped = False
        for prefix in _CHEZMOI_ATTR_PREFIXES:
            if target.startswith(prefix) and len(target) > len(prefix):
                target = target[len(prefix):]
                encrypted = encrypted or prefix == 'encrypted_'
                stripped = True
                break
    if target.startswith('dot_'):
        target = '.' + target[4:]
    return target, encrypted


def _is_secret_shaped(file_path, dotless=True):
    """`dotless`: also a template such as `env.j2`."""
    full = os.path.basename(file_path.replace("\\", "/")).lower()
    base = _without_template_ending(full)
    target, encrypted = _chezmoi_target(base)
    ext = os.path.splitext(target)[1]
    if encrypted and ext in _ENCRYPTED_DATA_EXTENSIONS:
        return True
    for name in {base, target}:
        if name.startswith('.env') or dotless and base != full and _is_secret_template(name, full):
            return True
        if name in _SSH_PRIVATE_KEY_BASENAMES or name in _CREDENTIAL_BASENAMES:
            return True
        if '.' not in name and name.endswith(_PRIVATE_KEY_NAME_SUFFIXES):
            return True
    return False


# Files no review reads, for their ending. Under another name they are still keys
# and settings: `server.pem`, `prod.env`, `env.production`, `server.key.erb`.
_KEY_FILE_RE = re.compile(
    r"(?:.*\.(?:pem|der|key|p8|pk8|p12|pfx|ppk|jks|keystore|kdbx|gpg|pgp|asc|age|ovpn)"
    r"|.*\.env|(?:.*\.)?env\.(?:local|dev|development|test|testing|ci|qa|uat|stag(?:e|ing)|preview|prod|production"
    r"|live|docker|shared|default|secrets?))")
_KEPT_COPY_RE = re.compile(r"(?:\.(?:local|bak|backup|old|orig))+$")
# `first_pass.txt` holds no password, and `environment.txt` lists packages.
_NO_SECRET_TEXT_RE = re.compile(r"environment|.*(?:first|second|third|last|final|next|one|two|single|multi|by)[_-]pass")
# What a text is called that holds nothing else: `github_token.txt`.
_TOKEN_TEXT_RE = re.compile(r"password|(?:[\w-]*[_-])?tokens?")


def _is_key_file(file_path):
    """Also a text named for the secrets in it, `api_keys.txt`."""
    base = _without_template_ending(os.path.basename(file_path.replace("\\", "/")).lower())
    original = _KEPT_COPY_RE.sub("", base)
    stem, ext = os.path.splitext(base)
    return (bool(_KEY_FILE_RE.fullmatch(base) or _KEY_FILE_RE.fullmatch(original)
                 or original != base and _is_secret_shaped(original)
                 # `api-keys.md` is a page about them.
                 or ext in ('.txt', '.text') and not _NO_SECRET_TEXT_RE.fullmatch(stem)
                 and (_SECRET_TEMPLATE_RE.fullmatch(stem) or _KEY_FILE_RE.fullmatch(stem)
                      or _is_secret_shaped(stem) or _TOKEN_TEXT_RE.fullmatch(stem)))
            # Vendored code is unread for its folder, not for its ending.
            and (_is_secret_shaped(base) or not _is_reviewable_source(base)) and not _is_later_kind(_without_template_ending(file_path)))


def _holds_secrets(file_path):
    """Whether what a file was called keeps it out of reviews under a new name."""
    return _is_secret_shaped(file_path) or _is_key_file(file_path)


# Data files whose name says they hold secrets (`secrets.yml`,
# `client_secret.json`). They are reviewed like any other data file; the Stop
# hook only counts how many are in its review set (never the names), to show
# how common they are.
_SECRET_NAMED_STEMS = frozenset((
    'secret', 'secrets', 'credential', 'credentials',
    'client_secret', 'client_secrets', 'client-secret', 'client-secrets',
    'service-account', 'service_account', 'serviceaccount',
    'service-account-key', 'service_account_key', 'serviceaccountkey',
))
_SECRET_NAMED_DATA_EXTENSIONS = frozenset((
    '.json', '.yaml', '.yml', '.toml', '.properties', '.tfvars',
))
# `secrets.example.yml` is a placeholder and `secrets.enc.yaml` is ciphertext.
_NOT_SECRET_NAME_PARTS = frozenset((
    'example', 'sample', 'template', 'tmpl', 'dist', 'schema',
    'enc', 'encrypted', 'sops',
))


def _is_secret_named(file_path):
    base = _without_template_ending(os.path.basename(file_path.replace("\\", "/")).lower())
    parts = base.lstrip('.').split('.')
    if len(parts) < 2 or '.' + parts[-1] not in _SECRET_NAMED_DATA_EXTENSIONS:
        return False
    if _NOT_SECRET_NAME_PARTS.intersection(parts[1:-1]):
        return False
    stem = parts[0]
    # Google's OAuth download is `client_secret_<client id>.json`.
    return stem in _SECRET_NAMED_STEMS or stem.startswith('client_secret_')


def count_secret_named(diff_files):
    return sum(1 for file_path, _ in diff_files if _is_secret_named(file_path))


# Path tokens that bump a file's review priority when a commit exceeds
# MAX_DIFF_FILES and we have to pick a subset. These are exactly the surfaces
# single-shot and agentic reviews disagree on most (auth, routing, IPC,
# subprocess, deserialization). Matched as lowercase substrings against the
# path; not regex — keep it cheap.
_SECURITY_RISK_PATH_TOKENS = (
    "auth", "login", "session", "token", "secret", "credential", "perm",
    "acl", "rbac", "iam", "policy",
    "route", "handler", "controller", "endpoint", "api/", "/api", "gateway",
    "middleware", "view",
    "exec", "subprocess", "shell", "spawn", "command",
    "client", "request", "fetch", "http", "url",
    "serialize", "pickle", "yaml", "parse", "deser",
    # Short tokens that would substring-match unrelated names (`format`,
    # `transform`, `sandbox`, `platform`) are intentionally omitted —
    # `sql`/`query` already cover the DB surface.
    "sql", "query",
)
# Suffixes that pass _is_reviewable_source but are almost always low-signal
# in large scaffolds — generated clients, migrations, test fixtures, config
# shims. These go to the BACK of the priority sort, not dropped outright.
_LOW_PRIORITY_SUFFIXES = (
    ".gen.ts", ".gen.tsx", ".generated.ts", "_gen.py",
    ".test.ts", ".test.tsx", ".test.py", ".spec.ts", ".spec.js",
    ".config.js", ".config.ts", ".config.mjs", ".config.cjs",
)
_LOW_PRIORITY_PATH_TOKENS = (
    "/migrations/", "/alembic/versions/", "/__tests__/", "/fixtures/",
)


def _is_view(low):
    """Whether a lowercase path is a page, or declares an interface.
    `deploy.sh.j2` is a script."""
    ext = os.path.splitext(low)[1]
    if ext not in _TEMPLATE_EXTENSIONS:
        return ext in _VIEW_EXTENSIONS or ext in _INTERFACE_EXTENSIONS
    name = _without_template_ending(os.path.basename(low))
    inner = os.path.splitext(name)[1].partition('+')[0]
    return name.split('.', 1)[0] not in SOURCE_CODE_BASENAMES and not _is_later_kind(name) and (
        inner in ('', '.html', '.htm') or inner not in SOURCE_CODE_EXTENSIONS)


def _prioritize_diff_files(diff_files, cap):
    """When `diff_files` exceeds `cap`, return the top-`cap` by security
    relevance plus the count dropped. Otherwise return (diff_files, 0).

    Score = (risk_tokens_in_path, not_low_priority, not_a_view, added_lines).
    The path of a view does not count as risk: a framework's `views/` folder
    must not take the places of models and services. The
    added-lines proxy is `content.count('\\n+')` which counts diff additions
    cheaply without re-parsing hunks. This is a heuristic, not a guarantee —
    the goal is to review the likely-dangerous subset of an over-cap diff
    instead of reviewing nothing. Diffs that exceed the cap are typically
    large multi-file scaffolds, and the cross-file source→sink vulnerabilities
    in them concentrate in a handful of api/client/route files.
    """
    if len(diff_files) <= cap:
        # The prompt is filled in this order, up to a limit in bytes.
        return sorted(diff_files, key=lambda f: _is_view(f[0].lower())), 0

    def _score(item):
        fp, content = item
        low = fp.lower()
        # Prepend "/" so leading-slash patterns in _LOW_PRIORITY_PATH_TOKENS
        # match top-level dirs (git diff paths are repo-root-relative, e.g.
        # `migrations/001.py` not `/migrations/001.py`). Same trick as
        # _is_reviewable_source.
        low_slashed = "/" + low
        view = _is_view(low)
        server_page = low.endswith(tuple(_SERVER_PAGE_EXTENSIONS))
        risk = 0 if view else sum(1 for t in _SECURITY_RISK_PATH_TOKENS
                                  if t in low and not (server_page and t == "view"))
        low_prio = (
            fp.endswith(_LOW_PRIORITY_SUFFIXES)
            or any(t in low_slashed for t in _LOW_PRIORITY_PATH_TOKENS)
        )
        # added_lines: count('\n+') over-counts by including '+++' header and
        # any literal '+' at line start in context, but it's a consistent
        # ordinal across files in the same diff which is all we need.
        added = content.count("\n+")
        return (risk, not low_prio, not view, added)

    ranked = sorted(diff_files, key=_score, reverse=True)
    return ranked[:cap], len(diff_files) - cap


def _is_reviewable_source(file_path):
    # Normalize for component matching: a path like `.next/x.js` or
    # `pkg/node_modules/y.ts` should both be excluded; matching against
    # `'/' + path` lets each pattern be checked as `'/' + p in '/' + path`
    # without false-positiving on `rebuild/` matching `build/`.
    norm = "/" + file_path.replace("\\", "/")
    if any(("/" + p) in norm for p in SKIP_PATH_PATTERNS):
        return False
    if _skip_secret_shaped(file_path):
        return False
    if file_path.endswith(SKIP_FILE_SUFFIXES):
        return False
    ext = os.path.splitext(file_path)[1].lower()
    if ext in _TEMPLATE_EXTENSIONS:
        return _is_readable_template(norm.lower())
    if ext in SOURCE_CODE_EXTENSIONS:
        return True
    if _is_later_kind(file_path):
        return True
    base = os.path.basename(file_path).lower()
    # Accept dot-suffixed variants too: `Dockerfile.dev`, `Makefile.am`,
    # `Jenkinsfile.release`. splitext gives ext='.dev'/'.am' for these so they
    # miss both the extension check and the exact-basename check otherwise.
    if base in SOURCE_CODE_BASENAMES \
            or base.split(".", 1)[0] in SOURCE_CODE_BASENAMES:
        return True
    # Extensionless files default to reviewable unless they're known
    # plain-text metadata or dotfiles. Covers shebang scripts under bin/ or
    # scripts/ (`deploy`, `run-canary`, `entrypoint`) which carry
    # shell-injection surface but were previously filtered out — the largest
    # remaining false-negative class for extensionless files. Dotfiles (`.gitignore`,
    # `.nvmrc`, `.env`) are config, not code; `.bashrc`-style runnables are
    # rare in repos and not worth the noise. The deny-list is prefix-aware on
    # `-`/`_` so dual-license / i18n variants (`LICENSE-MIT`, `README-CN`)
    # don't fall through as source.
    if ext == "" and not base.startswith("."):
        if any(base == x or base.startswith(x + "-") or base.startswith(x + "_")
               for x in NON_SOURCE_EXTENSIONLESS_BASENAMES):
            return False
        return True
    return False


# A file's section starts at a `diff --git ` line. Inside a section every line
# of file content carries a `+`, `-` or space prefix, so only a real header can
# start a line with it; source text that merely contains the words cannot.
_DIFF_SECTION_RE = re.compile(r'^diff --git ', re.MULTILINE)
_UNQUOTED_HEADER_RE = re.compile(r'^a/(.+?) b/(.+)$')
_C_ESCAPES = {
    'a': b'\a', 'b': b'\b', 'f': b'\f', 'n': b'\n', 'r': b'\r', 't': b'\t',
    'v': b'\v', '\\': b'\\', '"': b'"',
}


def _read_quoted_path(text, start):
    """Decode the C-quoted path whose opening quote is at text[start].
    Returns (path, index after the closing quote), or None if unterminated."""
    out = bytearray()
    i = start + 1
    while i < len(text):
        c = text[i]
        if c == '"':
            return out.decode("utf-8", errors="replace"), i + 1
        if c == '\\' and i + 1 < len(text):
            n = text[i + 1]
            if n in _C_ESCAPES:
                out += _C_ESCAPES[n]
                i += 2
                continue
            octal = re.match(r'[0-7]{1,3}', text[i + 1:i + 4])
            if octal:
                out.append(int(octal.group(0), 8) & 0xFF)
                i += 1 + len(octal.group(0))
                continue
        out += c.encode("utf-8")
        i += 1
    return None


def _parse_diff_header(header):
    """(old_path, new_path) from the text after `diff --git `, or None.

    core.quotePath=false keeps non-ASCII names raw, but git still C-quotes a
    name that contains a double quote, a backslash or a control character:
    `"a/we\\"ird.py" "b/we\\"ird.py"`. Either side can be quoted on its own.
    """
    old = new = None
    # The same name on both sides, as in every section but a rename or a copy.
    # A name that contains ` b/` can only be told apart this way.
    same = header[2:(len(header) - 1) // 2]
    if same and header == f"a/{same} b/{same}":
        return same, same
    if header.startswith('"'):
        first = _read_quoted_path(header, 0)
        if not first:
            return None
        old, end = first
        rest = header[end:].lstrip(' ')
        if rest.startswith('"'):
            second = _read_quoted_path(rest, 0)
            new = second[0] if second else None
        else:
            new = rest
    elif header.endswith('"') and ' "b/' in header:
        split_at = header.index(' "b/')
        old = header[:split_at]
        second = _read_quoted_path(header, split_at + 1)
        new = second[0] if second else None
    else:
        m = _UNQUOTED_HEADER_RE.match(header)
        return (m.group(1), m.group(2)) if m else None
    if not old or not new or not old.startswith('a/') or not new.startswith('b/'):
        return None
    return old[2:], new[2:]


# Section headers that could not be parsed during this hook run; that file is
# left out of the review. The Stop hook reports the count so a header shape
# this parser misses shows up in telemetry instead of passing silently.
_unparsed_diff_headers = set()

# Names of pages as well as of secret files. `ssl_private_key.erb`, `pgpass.hbs`
# and `env.erb` are no pages, and a page does not become `conf.py`.
_PAGE_OR_SECRET_RE = re.compile(
    r"_?(?:[\w-]*[_-])?(?:secrets|credentials|passwords|api[_-]?keys)")
# `env.erb` is a page under no name.
_ENV_NAME_RE = re.compile(r"(?:[\w-]*[_-])?(?:dot)?env(?:rc|[_-]?(?:file|vars?))?")
_ONLY_PAGE_EXTENSIONS = frozenset((
    '.vue', '.svelte', '.jsx', '.tsx', '.html', '.htm', '.ejs',
)) | _VIEW_EXTENSIONS | _SERVER_PAGE_EXTENSIONS
_PAGE_CODE_EXTENSIONS = _ONLY_PAGE_EXTENSIONS | frozenset((
    '.js', '.ts', '.mjs', '.cjs', '.mts', '.cts', '.php', '.ex',
))


def _is_page_renamed(old_path, new_path):
    """Whether a template named like a secret file became another page:
    `api_keys.hbs` one that can be nothing but a page, or code of its name, and
    each other template a page with its name, as `ssh_key.hbs` became
    `SshKeyForm.vue`."""
    name, ext = os.path.splitext(os.path.basename(old_path).lower())
    new, new_ext = os.path.splitext(_without_template_ending(os.path.basename(new_path).lower()))
    if (ext not in _PAGE_TEMPLATES or new_ext not in _PAGE_CODE_EXTENSIONS
            or _is_secret_shaped(old_path, dotless=False)):
        return False
    page = new_ext in _ONLY_PAGE_EXTENSIONS
    bare, new_bare = (re.sub(r"[\W_]", "", n) for n in (name, new))
    if _PAGE_OR_SECRET_RE.fullmatch(name):
        return page or bare == new_bare
    folder = os.path.basename(os.path.dirname(new_path.replace("\\", "/"))).lower()
    return (page and not _ENV_NAME_RE.fullmatch(name)
            and any(bare in n for n in (new_bare, re.sub(r"[\W_]", "", folder))))


def _section_is_reviewable(file_path, old_path):
    """Whether a diff section is sent for review: a source file, and not one
    renamed away from a secret-shaped name, which still carries the secret's
    content."""
    if not _is_reviewable_source(file_path):
        return False
    if file_path != old_path and _is_key_file(old_path):
        _secret_shaped_skipped.add(old_path)
        return False
    if _is_page_renamed(old_path, file_path):
        return True
    return not _skip_secret_shaped(old_path)


def _rename_of(lines):
    """(old path, new path) of a section git shows as a rename or a copy, or
    None. Read from its `rename from` / `rename to` lines, where each path
    stands alone; the header line is ambiguous when a name contains ` b/`."""
    old = None
    for line in lines:
        if line.startswith('@@'):
            break
        m = re.match(r'(?:rename|copy) (from|to) (.+)', line)
        if not m:
            continue
        path = m.group(2)
        if path.startswith('"'):
            quoted = _read_quoted_path(path, 0)
            path = quoted[0] if quoted else path
        if m.group(1) == 'to':
            return (old, path) if old else None
        old = path
    return None


def _iter_diff_sections(diff_output):
    """Yield (new_path, old_path, lines after the header line) per file section."""
    for section in _DIFF_SECTION_RE.split(diff_output)[1:]:
        lines = section.split('\n')
        paths = _rename_of(lines[1:]) or _parse_diff_header(lines[0])
        if paths:
            yield paths[1] or paths[0], paths[0], lines[1:]
        else:
            _unparsed_diff_headers.add(lines[0])


def extract_file_paths_from_diff(diff_output):
    """
    Extract file paths from unified diff output (without content).
    Only includes files with source code extensions.
    """
    if not diff_output or not diff_output.strip():
        return []

    return [
        file_path for file_path, old_path, _ in _iter_diff_sections(diff_output)
        if _section_is_reviewable(file_path, old_path)
    ]


def parse_diff_into_files(diff_output):
    """
    Parse unified diff output into a list of (file_path, diff_content) tuples.
    Only includes files with source code extensions.
    """
    if not diff_output or not diff_output.strip():
        return []

    files = []
    for file_path, old_path, lines in _iter_diff_sections(diff_output):
        # Filter to source code files only. A rename away from a secret-shaped
        # name still carries the secret's content, so the old name counts too.
        if not _section_is_reviewable(file_path, old_path):
            continue

        # Extract the diff content (from first @@ onwards)
        diff_lines = []
        in_hunks = False
        for line in lines:
            if line.startswith('@@'):
                in_hunks = True
            if in_hunks:
                diff_lines.append(line)

        if diff_lines:
            files.append((file_path, '\n'.join(diff_lines)))

    return files


# Names whose content the commit and push reviews never read although it can
# be code: text and documents. Not every name they leave out: a key, an
# archive or a vendored file under a new name is still what it was.
_TEXT_EXTENSIONS = frozenset(('.txt', '.text', '.md', '.markdown', '.rst'))
_DATA_EXTENSIONS = frozenset((
    '.json', '.yaml', '.yml', '.toml', '.properties', '.tfvars', '.ipynb',
))
_CODE_EXTENSIONS = SOURCE_CODE_EXTENSIONS - _DATA_EXTENSIONS


# Text that holds secrets by its name or its folder's (`api_keys.txt`,
# `keys/prod.md`, `.ssh/notes.txt`). It stays unread when it becomes code; so
# does a document that only has such a word in its name (`hotkeys.md`).
_SECRET_TEXT_RE = re.compile(
    r"(?:secrets?|credentials?|creds?|passwords?|passwd|keys?|tokens?|vault"
    r"|/\.(?:ssh|aws|gnupg|kube))/"
    r"|(?:secret|credential|passw|passphrase|api.?key|recovery.?code|service.?account)[^/]*$"
    r"|(?:keys?|tokens?|creds?|pass|pwd|env|logins|pem|ed25519|netrc|npmrc)"
    r"(?![a-z])[^/]*$")


def _is_secret_stem(file_path):
    """`credentials.txt`, `id_rsa.md`: a secret's name with an extension."""
    stem = os.path.splitext(os.path.basename(file_path))[0].lower()
    return (_is_secret_shaped(stem) or stem in _SECRET_NAMED_STEMS
            or stem.startswith('password'))


def _is_secret_text(file_path):
    """Whether a name says the file holds secrets, if it is not a code name."""
    path = "/" + file_path.replace("\\", "/").lower()
    # `passwords/edit.html.erb` and `tokens/index.hbs` are pages, `keys/wg0.j2` is not.
    ext = os.path.splitext(_without_template_ending(path))[1]
    if not ext and path.endswith(_PAGE_TEMPLATES):
        ext = '.html'
    return (_is_secret_shaped(file_path)
            or ext not in _CODE_EXTENSIONS
            and os.path.basename(path) not in SOURCE_CODE_BASENAMES
            and (_is_secret_stem(path) or bool(_SECRET_TEXT_RE.search(path))))


def _is_text_turned_code(old_path, new_path):
    ext = os.path.splitext(new_path)[1].lower()
    return (os.path.splitext(_without_template_ending(old_path.lower()))[1] in _TEXT_EXTENSIONS
            and not _is_secret_text(old_path) and not _is_secret_stem(new_path)
            and (ext in _CODE_EXTENSIONS
                 or os.path.basename(new_path).lower() in SOURCE_CODE_BASENAMES
                 or _is_later_kind(new_path))
            and _section_is_reviewable(new_path, old_path)
            and not _is_reviewable_source(old_path))


def renamed_into_review(diff_output):
    """The new names of the files a diff renames or copies from a text name
    the review leaves out (`notes.txt`) to a code name it reviews. git shows
    only what changed across a rename, and nothing at all when the content did
    not, so what nobody reviewed as text would never be read as code.

    Empty when the diff also removes or renames a secret-shaped file: git
    picks which old name a new file came from, and between two alike it can be
    the other one.
    """
    if "\nrename to " not in diff_output and "\ncopy to " not in diff_output:
        return []
    names = []
    for file_path, old_path, lines in _iter_diff_sections(diff_output):
        renamed = _rename_of(lines)
        if (renamed or lines[:1] and lines[0].startswith("deleted file mode")) \
                and _is_secret_shaped(old_path):
            return []
        if renamed and _is_text_turned_code(old_path, file_path):
            names.append(file_path)
    return names


# How many commits back came_from_secret looks.
_SECRET_ORIGIN_COMMITS = 50


def came_from_secret(repo_root, rev, paths, timeout):
    """Those of `paths` at `rev` that one of the last commits renamed from a
    secret's name, whatever they were called in between. None on error."""
    deadline = time.monotonic() + timeout

    def log(*renames):
        try:
            result = subprocess.run(
                [*GIT_CMD, "-c", "log.diffMerges=separate", "log", "-m",
                 "-n", str(_SECRET_ORIGIN_COMMITS), "--format=", "--name-status", "-z",
                 "--no-ext-diff", *renames, rev, "--"],
                cwd=repo_root, capture_output=True,
                timeout=max(deadline - time.monotonic(), 0.1),
                # A partial clone would download old files to compare them.
                env=no_download_env())
        except (subprocess.TimeoutExpired, OSError) as e:
            debug_log(f"came_from_secret: {e}")
            return None
        return result.stdout if result.returncode == 0 else None

    stdout = log()
    # In a partial clone the old files may not be here to compare. A rename
    # that changed nothing is found by the object ids alone.
    exact_only = stdout is None
    if exact_only:
        stdout = log("-M100%")
        if stdout is None:
            return None
    # Newest commit first: every name each path has had so far.
    had = {path: {path} for path in paths}
    for old, new in _name_status_pairs(stdout):
        for names in had.values():
            if old and new in names:
                names.add(old)

    def secrets(names):
        return any(_is_secret_text(n) or _is_key_file(n) for n in names)

    secret = {path for path, names in had.items() if secrets(names)}
    if exact_only:
        # A rename that also changed the file is listed as one file gone and
        # one added. Where a secret went in these commits, a path that was
        # added may be it.
        gone, added = _gone_and_added(stdout)
        if secrets(gone) and any(
                names & added for path, names in had.items() if path not in secret):
            debug_log("came_from_secret: cannot tell without the old files")
            return None
    return secret


def _gone_and_added(stdout):
    """(names deleted, changed or renamed away, names added) in `git log
    --name-status -z` output. A changed file can be what an added one was
    copied from."""
    gone, added = set(), set()
    fields = iter(stdout.decode("utf-8", errors="replace").split("\0"))
    for status in fields:
        if status[:1] in ("R", "C"):
            gone.add(next(fields, ""))
            next(fields, "")
        elif status:
            name = next(fields, "")
            if status in ("D", "M"):
                gone.add(name)
            elif status == "A":
                added.add(name)
    return gone, added


def git_diff_unpaired(repo_root, revs, paths, timeout):
    """{path: hunks} for those of `paths` the commit or range `revs` names
    (`show` or `diff` arguments) changed, each shown whole instead of against
    the name it was renamed from. Empty hunks for a file git shows none for (a
    binary one). None on error."""
    try:
        result = _run_diff_bounded(
            [*GIT_CMD, revs[0], "-p", "--no-renames", "--no-color", "--no-ext-diff",
             "--no-textconv", *revs[1:], "--", *paths],
            timeout, cwd=repo_root, env=_literal_paths_env(os.environ))
    except (subprocess.TimeoutExpired, OSError) as e:
        debug_log(f"git_diff_unpaired: {e}")
        return None
    if result.returncode != 0:
        debug_log(f"git_diff_unpaired: rc={result.returncode}: "
                  f"{result.stderr[:200].decode('utf-8', errors='replace')}")
        return None
    text = result.stdout.decode("utf-8", errors="replace")
    # A path that used to be a directory also matches the files under it.
    shown = {name: "" for name, _, _ in _iter_diff_sections(text)}
    shown.update(parse_diff_into_files(text))
    return {name: hunks for name, hunks in shown.items() if name in paths}


# How a file starts that a tool stored encrypted: git-crypt, OpenSSL (binary
# and base64, as transcrypt writes it), Ansible Vault, age and PGP.
_ENCRYPTED_STARTS = (
    b"\0GITCRYPT\0", b"Salted__", b"U2FsdGVkX1", b"$ANSIBLE_VAULT;",
    b"age-encryption.org/", b"-----BEGIN AGE ENCRYPTED FILE-----",
    b"-----BEGIN PGP MESSAGE-----",
)
# SOPS encrypts the values and leaves the names. Code can name the mark.
_ENCRYPTED_VALUE_RE = re.compile(rb"ENC\[AES256_GCM,data:[A-Za-z0-9+/]")
_VALUES_BYTES = 1 << 20
# The key a value has in YAML, JSON, dotenv or INI.
_VALUE_KEY_RE = re.compile(
    rb"""^[ \t{,-]*(?:"([^"\r\n]*)"[ \t]*|'([^'\r\n]*)'[ \t]*|([^\s"'#:=\[\]{},-][^"'#:=\[\]{},\r\n]*))[:=]([^\r\n]*)""", re.M)
# A file it has no format for, a script say, is one value.
_ENCRYPTED_WHOLE_RE = re.compile(rb'\s*\{\s*"data":\s*"ENC\[AES256_GCM,data:')
_ENCRYPTED_WHOLE_JSON_RE = re.compile(_ENCRYPTED_WHOLE_RE.pattern + rb'[^"]*",?\s*(?:"sops"|\})')
# `secrets.yaml` from `secrets.enc.yaml`.
_STORED_NAME_RE = re.compile(r"\.(?:enc|encrypted|sops|dec|decrypted)$")
# What tells whether a file is text: 2,000 characters, of at most four bytes.
_START_CHARS = 2000
# Control characters that text has in no encoding but UTF-16 and UTF-32.
_NOT_TEXT_RE = re.compile("[\x00-\x07\x0e-\x19\x1c-\x1f]")
# Programs: for Linux, Windows, macOS and Java, and a script with data behind it.
_PROGRAM_RE = re.compile("\x7fELF|MZ|#!|\ufffd{4}(?:[\x07\x0c\x12]\0\0[\0\x01]|\0\0\0[\x02-\x7f])")
# What tools of the user's own name a file that they encrypted.
_ENCRYPTED_ENDINGS = ('.gpg', '.pgp', '.age', '.enc', '.encrypted', '.crypt', '.secret', '.aes', '.cpt',
                      '', '.txt', '.bin', '.dat', '.conf')
STORED_ENCRYPTED_TIMEOUT_S = 10


def _is_unreadable(text):
    """Whether a file that starts with `text`, decoded with replacements, is no
    text, as one is that a tool of the user's own encrypted. Text in an older
    encoding has the replacements, and not the control characters."""
    return "\ufffd" in text and bool(_NOT_TEXT_RE.search(text)) and not _PROGRAM_RE.match(text)


def _can_have_values(path):
    # `secrets.yaml.j2` is data.
    ext = os.path.splitext(_without_template_ending(path.lower()))[1]
    return bool(ext) and ext not in _CODE_EXTENSIONS


def _bytes_to_read(path):
    return _VALUES_BYTES if _can_have_values(path) else 4 * _START_CHARS


def _values_by_key(text):
    """How often each key in a data file has an encrypted and another value.
    Under None, values with no key, as in a list."""
    encrypted, plain = collections.Counter(), collections.Counter()
    for line in text.splitlines():
        line = line.strip()
        m = _VALUE_KEY_RE.match(line)
        key, value = (b"".join(filter(None, m.groups()[:3])).strip(), m.group(4)) if m else (None, line)
        value = value.strip(b" \t-,[]{}\"'")
        if not value or value.startswith(b"#"):
            continue   # SOPS encrypts comments too
        found = len(_ENCRYPTED_VALUE_RE.findall(value))
        if found:
            encrypted[key] += 1
            encrypted[None] += found - 1
        else:
            plain[key] += 1
    return encrypted, plain


def _how_stored(path, start):
    whole = _ENCRYPTED_WHOLE_JSON_RE if path.lower().endswith(".json") else _ENCRYPTED_WHOLE_RE
    if start.startswith(_ENCRYPTED_STARTS) or whole.match(start):
        return True
    if _can_have_values(path) and _ENCRYPTED_VALUE_RE.search(start):
        return "values", *_values_by_key(start)
    if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        with contextlib.suppress(UnicodeDecodeError):
            codecs.getincrementaldecoder("utf-16")().decode(start[:4 * _START_CHARS])
            return False
    text = start[:4 * _START_CHARS].decode("utf-8", "replace")[:_START_CHARS]
    return "unreadable" if _is_unreadable(text) else False


def _differs_on_disk(repo_root, path, stored):
    """Whether the work tree has in plaintext a file stored as `stored`. Also
    when it cannot be read."""
    try:
        fd = os.open(os.path.join(repo_root, path),
                     os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return True
            text = f.read(_bytes_to_read(path))
            now = _how_stored(path, text)
            if not type(now) is type(stored) is tuple:
                return now != stored
            # One value in plaintext is enough.
            (_, was_encrypted, was_plain), (_, encrypted, plain) = stored, now
            # A value with no key can look as if it had one: `- http://host`.
            return any(encrypted[k] < n and (plain[k] > was_plain[k] if k is not None
                                             else sum(plain.values()) > sum(was_plain.values()))
                       for k, n in was_encrypted.items())
    except (OSError, ValueError):
        return True


def stored_encrypted(repo_root, paths, where="HEAD:"):
    """What HEAD holds under each of `paths` (relative to the repository's
    root): {path: True where it is encrypted, ("values", what
    _values_by_key gives) where values are, "unreadable" where it is no text, False where it is none of these, None
    where HEAD has no such file}. A path git gave no answer for is not in it.
    With `where` ":0:", what the index holds.

    Only the start of each file is kept."""
    # One name per line is all `cat-file --batch` takes in older versions.
    paths = [p for p in paths if "\n" not in p]
    found = {}
    if not paths:
        return found
    try:
        proc = subprocess.Popen(
            [*GIT_CMD, "cat-file", "--batch"], cwd=repo_root, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=no_download_env())
    except (OSError, ValueError) as e:
        debug_log(f"stored_encrypted: {e}")
        return found
    timer = threading.Timer(STORED_ENCRYPTED_TIMEOUT_S, proc.kill)
    timer.daemon = True
    timer.start()
    try:
        for path in paths:
            proc.stdin.write(where.encode() + path.encode("utf-8", "surrogateescape") + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline()
            if not header.endswith(b"\n"):
                break  # ended, or stopped by the timer
            # "<id> <type> <size>", or "<name> missing" for a file not in HEAD.
            m = re.fullmatch(rb"[0-9a-f]{40,64} (\w+) (\d+)\n", header)
            if not m:
                found[path] = None
                continue
            left = int(m.group(2)) + 1  # and the line end after the content
            wanted = min(left, _bytes_to_read(path))
            start = proc.stdout.read(wanted)
            if len(start) < wanted:
                break
            left -= wanted
            while left:
                chunk = proc.stdout.read(min(left, 1 << 16))
                if not chunk:
                    break
                left -= len(chunk)
            # Without the line end that follows the content.
            found[path] = m.group(1) == b"blob" and _how_stored(path, start[:int(m.group(2))])
    except (OSError, ValueError) as e:
        debug_log(f"stored_encrypted: {e}")
    finally:
        timer.cancel()
        proc.kill()
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        proc.wait()
    return found


def _gone_files(repo_root):
    """Files of HEAD that are not in the work tree or not in the index. Only
    names and file times are looked at: no content, so no git filter runs."""
    gone = set()
    for cmd in (["ls-files", "--deleted", "-z"],
                ["diff", "--cached", IGNORE_SUBMODULES, "--name-only", "--no-renames",
                 "--diff-filter=D", "-z", "HEAD"]):
        try:
            r = subprocess.run([*GIT_CMD, *cmd], cwd=repo_root, capture_output=True, timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            continue
        if r.returncode == 0:
            gone.update(p for p in r.stdout.decode("utf-8", "surrogateescape").split("\0") if p)
    return sorted(gone)


def renamed_in_diff(diff_output):
    """{new path: old path} of the files that the diff shows as renamed."""
    return {new: old for new, old, _ in _iter_diff_sections(diff_output) if old and old != new}


def plaintext_of_encrypted(repo_root, paths, renamed=None):
    """(left out, unknown): which of `paths`, files with changes to review, can
    show in plaintext what HEAD holds encrypted, and for which git gave no
    answer. The work tree can have such a file in plaintext: decrypted for an
    edit, or after the git filter that encrypted it is gone, when git shows the
    edit as any other. It is not for a review until the user commits it in
    plaintext.

    Where an encrypted file is gone, a new file can be that file under another
    name: one with its name, whatever the extension, or one in its folder with
    its extension. It is left out too, and so is one that git shows as renamed
    from it (`renamed`, see renamed_in_diff). Where only values were encrypted,
    or by no known tool, a file with its name in its folder.

    Where no known tool's mark shows that HEAD's file is encrypted, it counts
    only if the work tree's is another kind: a binary that stays one, or a file
    with some encrypted values, is an ordinary change."""
    paths = [p for p in paths if "\n" not in p]
    renamed = {p: renamed[p] for p in paths if renamed and "\n" not in renamed.get(p, "\n")}
    asked = list(dict.fromkeys([*paths, *renamed.values()]))
    stored = stored_encrypted(repo_root, asked)
    unanswered = [p for p in asked if p not in stored]
    if unanswered:  # out of time, or git failed: once more for the rest
        stored.update(stored_encrypted(repo_root, unanswered))
    old = {p: stored.get(o, "unknown") for p, o in renamed.items()}
    stored = {p: stored[p] for p in paths if p in stored and old.get(p) != "unknown"}

    def in_plaintext(path, how):
        return how is True or bool(how) and _differs_on_disk(repo_root, path, how)

    stored = {p: how and in_plaintext(p, how) for p, how in stored.items()}
    stored.update((p, True) for p, how in old.items() if p in stored and in_plaintext(p, how))
    names, kinds, beside = set(), set(), set()
    new = [p for p, encrypted in stored.items() if encrypted is None]
    if new:
        # `git mv` keeps the encrypted content in the index.
        stored.update((p, True) for p, how in stored_encrypted(repo_root, new, ":0:").items()
                      if in_plaintext(p, how))
        for path, how in stored_encrypted(repo_root, _gone_files(repo_root)).items():
            folder, name = os.path.split(path)
            stem, extension = os.path.splitext(name)
            if type(how) is tuple or how == "unreadable" and (
                    # `logo.png` is no encrypted file.
                    extension.lower() in SOURCE_CODE_EXTENSIONS or extension.lower() in _ENCRYPTED_ENDINGS):
                # Others of their kind can be beside them.
                beside.add((folder, _STORED_NAME_RE.sub("", stem)))
            if how == "unreadable":
                if extension.lower() in _DATA_EXTENSIONS:
                    kinds.add((folder, extension))
            elif how is True:
                names.add(stem)
                if extension:
                    kinds.add((folder, extension))

    def can_be_a_gone_one(path):
        folder, name = os.path.split(path)
        stem, extension = os.path.splitext(name)
        # The whole name: settings.yaml from settings.yaml.age.
        return (stem in names or name in names or (folder, extension) in kinds
                or (folder, name) in beside
                # `db.py` was not in `db.enc.yaml`.
                or extension.lower() not in _CODE_EXTENSIONS
                and (folder, _STORED_NAME_RE.sub("", stem)) in beside)
    return ({p for p, encrypted in stored.items()
             if encrypted or encrypted is None and can_be_a_gone_one(p)},
            {p for p in paths if p not in stored})


def filter_preexisting_from_diff(diff_files, cwd, baseline_sha):
    """
    Filter out pre-existing content from diff files.
    When a file is fully rewritten (Write tool replaces entire content),
    git shows all lines as removed (-) then re-added (+). This function
    detects such rewrites and strips lines from the + section that also
    appeared in the - section, so the LLM reviewer only sees truly new code.
    """
    if not baseline_sha:
        return diff_files

    filtered = []
    for file_path, diff_content in diff_files:
        lines = diff_content.split('\n')

        # Collect removed and added lines (stripping the +/- prefix)
        removed_lines = set()
        added_lines = []
        for line in lines:
            if line.startswith('-') and not line.startswith('---'):
                removed_lines.add(line[1:].strip())
            elif line.startswith('+') and not line.startswith('+++'):
                added_lines.append(line[1:].strip())

        if not removed_lines:
            # New file, no pre-existing content to filter
            filtered.append((file_path, diff_content))
            continue

        # Check what fraction of added lines were pre-existing
        preexisting_count = sum(1 for l in added_lines if l in removed_lines)
        if preexisting_count == 0:
            filtered.append((file_path, diff_content))
            continue

        added_lines_set = set(added_lines)

        # Rebuild diff with pre-existing lines converted to context (space prefix).
        # Known imprecision: .strip() matches across indentation (so reindented
        # code is treated as unchanged) and the set lets one removal mask N
        # additions of the same stripped text. Accepted trade-off — this filter
        # exists for the full-file Write rewrite case where exact-match would
        # miss everything; the diff-review prompt's previous-findings recheck
        # is the backstop.
        new_lines = []
        for line in lines:
            if line.startswith('+') and not line.startswith('+++'):
                content = line[1:].strip()
                if content in removed_lines:
                    # Convert to context line (pre-existing, not new)
                    new_lines.append(' ' + line[1:])
                else:
                    new_lines.append(line)
            elif line.startswith('-') and not line.startswith('---'):
                content = line[1:].strip()
                if content in added_lines_set:
                    # Skip removed lines that were re-added (they become context)
                    continue
                else:
                    new_lines.append(line)
            else:
                new_lines.append(line)

        filtered.append((file_path, '\n'.join(new_lines)))

    return filtered

