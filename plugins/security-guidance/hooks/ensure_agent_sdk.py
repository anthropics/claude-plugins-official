#!/usr/bin/env python3
# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""SessionStart bootstrap: ensure claude_agent_sdk is importable for the
agentic commit reviewer.

If claude_agent_sdk already imports in the current python3, this is a no-op.
Otherwise it creates a venv, agent-sdk-venv, in the plugin's data folder (see
_base.agent_sdk_dir) and installs the SDK there. llm.py prepends that venv's
site-packages to sys.path before attempting the SDK import, so the venv is
used as a fallback only when the system install is missing.

The data folder persists across plugin updates — rebuilding on every update
is 30-60s of wasted work for a package that changes far less often than the
plugin does. Claude Code removes it when the plugin is uninstalled.
"""
from __future__ import annotations

import errno
import importlib.util
import json
import os
import platform
import stat
import subprocess
import sys
import time
from pathlib import Path

# Everything this file keeps is about the SDK install, so its "state dir" is
# _base.agent_sdk_dir: the plugin's data folder, or the state dir where there is
# none. Re-aliased here to match the existing local name (state_dir was already
# a local var in main() and _maybe_emit_user_notice).
from _base import (
    interp_reparse_metric, launcher_direct_metric, launcher_probe_metrics, portable_output,
    agent_sdk_dir as _resolve_state_dir, state_dir as _default_state_dir,
    write_hook_output,
)
from _base import (
    agent_sdk_complete, agent_sdk_installed, agent_sdk_site_dirs, llm_reviews_switched_off, make_state_dir,
)


def _session_in_root() -> bool:
    """Whether the files in the root folder may be the repository's. The hook
    can run in a subfolder of it, after a `cd`."""
    if os.path.lexists("/.git"):
        return True
    for folder in (os.environ.get("CLAUDE_PROJECT_DIR"), os.curdir):
        try:
            if folder and os.path.samefile(folder, "/"):
                return True
        except OSError:  # the folder is gone
            pass
    return False


def _spawn_cwd() -> str:
    """Working directory for every Python this file starts.

    `python -c` and `python -m` put the working directory first on the import
    path, and hooks run in the user's repository, so a repository file named
    `claude_agent_sdk.py`, `venv.py` or `pip.py` would be imported in place
    of the real module. Programs that pip starts look there too, and in the
    folders above: rustup picks the rustc for pip's `rustc --version` from a
    rust-toolchain file. So the root folder, which has nothing above it. Not
    when the session itself runs there, as in some containers: then its files
    are the repository's. Nor on Windows, where users can write in the root of
    a drive. In those cases it is the folder the venv is built in, or the
    plugin folder when that can't be created.
    """
    if os.name != "nt" and not _session_in_root():
        return "/"
    d = _resolve_state_dir()
    try:
        return make_state_dir(d)
    except OSError:
        return str(Path(__file__).resolve().parent.parent)

# Outcome codes for the sdk_bootstrap metric. Values are stable for telemetry.
NOOP_SYSTEM = 0      # claude_agent_sdk already importable in system python
NOOP_VENV = 1        # venv already built and SDK imports from it
BUILT = 2            # venv created + SDK pip-installed this run
BUILD_FAILED = 3     # venv create or pip install raised/timed out
# Outcome 4 was previously SKIP_WIN32; retired now that the consumer glob in
# llm.py also matches Windows venv layout (Lib/site-packages). Don't reuse the
# value — telemetry rows from older plugin builds still emit 4.
SKIP_SENTINEL = 5    # another SessionStart is currently building
HOOK_PY_INCOMPATIBLE = 6  # hook interpreter is <3.10 — SDK syntax can't load
                          # here no matter how the venv was built. See #2071.
# --target fallback: when `python -m venv` can't bootstrap pip (ensurepip
# missing — Debian python3-venv not installed, or a python.org/pyenv build
# without ensurepip), fall back to `pip install --target <dir>` which needs
# only the system pip, not venv/ensurepip. Telemetry (v2.0.4 sdk_has_pip
# probe) confirmed ~95% of venv_ensurepip_fail users HAVE pip, so this
# recovers the agentic reviewer for them instead of degrading to pattern +
# single-shot review. See #2154 follow-up.
BUILT_TARGET = 7     # venv ensurepip failed → SDK pip-installed via --target
NOOP_TARGET = 8      # --target libs already present and importable
SKIP_COOLDOWN = 9    # a recent build was signal-killed (memory pressure) — not
                     # retrying this session to avoid burning the user's
                     # memory/CPU on a build that keeps getting killed. CCR
                     # repro confirmed the dominant Linux BUILD_FAILED is a
                     # SIGKILL/SIGSEGV of the memory-heavy venv+pip subprocess
                     # (rc<0, empty streams). See #2154 follow-up.
                     # Also, for a shorter time, after a pip install ran out
                     # of time (sdk_timeout_cooldown says which). See #6979.
                     # Also, for a time that grows with each failure in a row
                     # (sdk_failed_cooldown), after any other failed build.
SKIP_REVIEWS_OFF = 10  # the environment turns off every review that would
                       # load the SDK (kill switch included), so nothing is
                       # installed. See #5331.
SKIP_NO_CREDENTIALS = 11  # no credential, cloud provider or gateway sign-in, so
                          # no review can run and nothing is installed. The
                          # tool hooks try again once a review can run.

# How long to skip rebuilds after a signal kill. Retries at most once per
# window so a machine whose memory frees up still recovers (just not every
# session). Keyed by marker mtime.
SIGNAL_KILL_COOLDOWN_SEC = 24 * 3600

# How long to skip rebuilds after a pip install ran out of time. On a
# connection too slow to fetch the SDK wheel inside the limit, every attempt
# downloads most of the wheel and throws it away, and attempts come at every
# SessionStart and every 5 minutes from the tool hooks. Shorter than the
# signal-kill window because a slow or stalled connection is often temporary.
# See #6979.
PIP_TIMEOUT_COOLDOWN_SEC = 3600

# How long to skip rebuilds after a build failed in any other way: a package
# index that answers 403, no network, pip's own read timeout, a full disk.
# Each attempt downloads and writes the whole venv again, at every SessionStart
# and every 5 minutes from the tool hooks, for as long as the cause lasts.
# Short after the first failure, so one hiccup costs little, then doubled for
# each failure in a row: 10, 20, 40, 80 and 160 minutes, then 4 hours.
BUILD_FAILED_COOLDOWN_SEC = 600
BUILD_FAILED_COOLDOWN_MAX_SEC = 4 * 3600
# Failures this long ago no longer count as "in a row".
BUILD_FAILED_FORGET_SEC = 24 * 3600


# Phase + err-kind integer encoding for sdk_bootstrap_phase / sdk_bootstrap_err.
#
# Earlier versions emitted these as STRINGS (e.g. "pip", "dns_fail"). CC's
# plugin-metrics pipeline silently drops plugin-emitted string values —
# only `bool|finite-number` plugin metrics reach BigQuery. (CC-core
# metrics like `subscription_type` are exempt because they're injected
# downstream of plugin validation.) Confirmed empirically: 185K
# BUILD_FAILED rows in BQ had `sdk_bootstrap_phase`/`sdk_bootstrap_err`
# = NULL despite the Python code emitting them. This left ~28K
# BUILD_FAILED sessions/day with no diagnostic split — flying blind on
# the real failure modes (pip-no-match vs dns-fail vs ssl-verify etc.).
#
# Fix: encode as small integers per the maps below. Values are
# APPEND-ONLY for telemetry stability. Reserve 99 as the "unknown /
# uncategorized" bucket so an unmapped err_kind (e.g., a new exception
# type) still emits a non-zero signal.
SDK_BOOTSTRAP_PHASE_CODES = {
    "pre":  1,  # pre-venv (state_dir.mkdir, sentinel open)
    "venv": 2,  # python -m venv --clear
    "pip":  3,  # pip install
    "main": 4,  # uncaught exception above main()
    "pip_target": 5,  # `pip install --target` fallback (venv ensurepip failed)
    "swap": 6,  # putting a finished rebuild in the place of the old install
}
SDK_BOOTSTRAP_ERR_CODES = {
    "pip_no_match":         1,
    "dns_fail":             2,
    "conn_refused":         3,
    "ssl_verify":           4,
    "perm_denied":          5,
    "no_pip":               6,
    "disk_full":            7,
    "proxy_auth":           8,
    "stderr_timeout":       9,   # pip stderr containing "timeout"/"timed out"
    "subprocess_timeout":   10,  # subprocess.TimeoutExpired (>120s)
    "signal_killed":        16,  # venv/pip subprocess killed by a signal
                                 # (rc<0 or 128+sig) — OOM-killer SIGKILL /
                                 # RLIMIT_AS SIGSEGV, empty streams. The
                                 # actual rc rides in sdk_bootstrap_rc. This
                                 # is the dominant Linux failure (CCR repro).
    # Venv-stage specific categories added after PR #2112 telemetry surfaced
    # 2,406 phase=2/err=99 sessions in the first 3h of v2.0.1 — venv phase
    # failing in ways the original pip-flavored patterns didn't catch. These
    # all split out of what was previously collapsing to _uncategorized.
    "venv_ensurepip_fail":  11,  # Debian/Ubuntu missing python3-venv;
                                 # stderr mentions ensurepip non-zero exit
                                 # or "ensurepip is not available"
    "venv_path_too_long":   12,  # Windows MAX_PATH (260) or POSIX
                                 # ENAMETOOLONG — venv writes deep paths
                                 # under state_dir/agent-sdk-venv/Lib/...
    "venv_no_module":       13,  # `python3 -m venv` itself missing — "No
                                 # module named 'venv'" / "No module named venv"
    "venv_already_exists":  14,  # Errno 17 / "file exists" — sentinel race
                                 # past O_EXCL or stale dir survived --clear
    "venv_setup_failed":    15,  # Generic "virtual environment was not
                                 # created successfully" — catches the long
                                 # tail of venv setup failures that don't
                                 # match a more specific category above
    # 16–98 reserved for future categories; APPEND-ONLY.
    # 99 catches everything else (including "exc:<TypeName>" and "other:<tail>"
    # — the original string is debug-loggable but the integer is what makes
    # it to telemetry). For the "other:" tail, `sdk_bootstrap_stderr_sig`
    # carries a bounded integer hash so we can still distinguish patterns
    # in BQ aggregation.
    "_uncategorized":       99,
}

# Exception-type encoding for the "exc:<TypeName>" err_kinds (the generic
# `except Exception` path — venv/pip raised a Python exception rather than
# a CalledProcessError with categorizable stderr).
#
# #2154 telemetry surfaced that the dominant remaining venv BUILD_FAILED
# bucket (phase=venv, err=99) is ~99% `exc:` with stderr_sig=NULL — i.e.
# exceptions, not stderr-bearing subprocess failures — so the stderr_sig
# hash couldn't distinguish them. This maps the exception TYPE to a stable
# code so BQ can tell FileNotFoundError (python/venv binary missing) from
# PermissionError (read-only home) from a bare OSError, etc.
#
# All the FileNotFoundError/PermissionError/etc. entries are OSError
# subclasses, so they ALSO carry an errno (see _encode_errno) — the type
# code gives the Python class, errno gives the OS-level cause. APPEND-ONLY.
SDK_BOOTSTRAP_EXC_CODES = {
    "FileNotFoundError":  1,   # interpreter/venv path component missing
    "PermissionError":    2,   # read-only home, sandboxed FS
    "NotADirectoryError": 3,
    "IsADirectoryError":  4,
    "FileExistsError":    5,   # (sentinel race is handled separately; this
                               # is FileExistsError from elsewhere in venv)
    "OSError":            6,   # bare OSError — errno carries the real cause
    "BlockingIOError":    7,
    "BrokenPipeError":    8,
    "ConnectionError":    9,
    "TimeoutError":       10,  # distinct from subprocess.TimeoutExpired
    "InterruptedError":   11,
    "MemoryError":        12,
    "UnicodeDecodeError": 13,
    "ValueError":         14,
    "RuntimeError":       15,
    # 16–98 reserved; APPEND-ONLY.
    "_other_exc":         99,  # an exception type not in this map
}


def _encode_phase(s):
    """Map err_phase string to its telemetry integer code, or 0 if unset.
    Empty/None → 0 lets `if encoded:` cleanly skip emission. Per
    SDK_BOOTSTRAP_PHASE_CODES, valid codes are 1-6."""
    return SDK_BOOTSTRAP_PHASE_CODES.get((s or "").strip(), 0)


def _encode_err_kind(s):
    """Map err_kind string to its telemetry integer code, or 0 if unset.
    Direct hits use the static map; "exc:<X>" and "other:<tail>" both
    collapse to _uncategorized (99) — the raw string survives in debug
    logs, only the integer reaches BQ."""
    s = (s or "").strip()
    if not s:
        return 0
    if s in SDK_BOOTSTRAP_ERR_CODES:
        return SDK_BOOTSTRAP_ERR_CODES[s]
    # "signal_killed:<rc>" carries the returncode in sdk_bootstrap_rc; the
    # category maps to the signal_killed code.
    if s.startswith("signal_killed"):
        return SDK_BOOTSTRAP_ERR_CODES["signal_killed"]
    # Prefix matches for the catch-all categories
    if s.startswith("exc:") or s.startswith("other:") or s == "other":
        return SDK_BOOTSTRAP_ERR_CODES["_uncategorized"]
    # Unknown string — still emit as uncategorized rather than dropping
    return SDK_BOOTSTRAP_ERR_CODES["_uncategorized"]


def _encode_rc(err_kind):
    """Extract the subprocess returncode embedded in a 'signal_killed:<rc>'
    err_kind (e.g. -11 SIGSEGV / -9 SIGKILL / 139 shell-wrapped). Emitted as
    sdk_bootstrap_rc so BQ can tell OOM-killer (-9) from RLIMIT_AS (-11).
    Returns 0 when absent/non-numeric."""
    if not err_kind or not err_kind.startswith("signal_killed:"):
        return 0
    try:
        return int(err_kind.split(":", 1)[1])
    except (ValueError, IndexError):
        return 0


def _is_signal_kill(returncode) -> bool:
    """A subprocess killed by a signal rather than a clean non-zero exit.
    subprocess.run (no shell, as used here) reports negative rc = -signum
    (SIGKILL→-9 OOM-killer, SIGSEGV→-11 RLIMIT_AS, SIGABRT→-6). The 128+sig
    forms (134/137/139) are defensive for any shell-wrapped path. Paired with
    empty stdout+stderr this is the memory-kill signature (CCR repro)."""
    if returncode is None:
        return False
    return returncode < 0 or returncode in (134, 137, 139)


_SIGNAL_KILL_MARKER = "agent-sdk-venv.cooldown"
_PIP_TIMEOUT_MARKER = "agent-sdk-venv.timeout"
# Its text is the number of failures in a row, its mtime the last of them.
_BUILD_FAILED_MARKER = "agent-sdk-venv.failed"


def _marker_remaining(state_dir, name, window) -> float:
    """Seconds left of the `window` that started at the marker's mtime; a
    missing/unreadable marker means not in cooldown."""
    try:
        age = time.time() - (Path(state_dir) / name).stat().st_mtime
    except OSError:
        return 0.0
    # A marker stamped in the future (clock set back since) counts as fresh.
    return min(float(window), max(0.0, window - age))


def _cooldown_remaining(state_dir) -> float:
    """Seconds left in the signal-kill cooldown (0 if none/expired)."""
    return _marker_remaining(state_dir, _SIGNAL_KILL_MARKER, SIGNAL_KILL_COOLDOWN_SEC)


def _timeout_cooldown_remaining(state_dir) -> float:
    """Seconds left in the pip-timeout cooldown (0 if none/expired)."""
    return _marker_remaining(state_dir, _PIP_TIMEOUT_MARKER, PIP_TIMEOUT_COOLDOWN_SEC)


def _build_failures(state_dir) -> tuple[int, float]:
    """(failed builds in a row, seconds since the last one); (0, 0.0) when
    there is none to count. A marker stamped in the future (clock set back
    since) is not counted: it could hold the build off for any length of
    time, and the next failure stamps it anew."""
    marker = Path(state_dir) / _BUILD_FAILED_MARKER
    try:
        st = os.lstat(marker)
    except OSError:
        return 0, 0.0
    if not stat.S_ISREG(st.st_mode):
        return 0, 0.0
    age = time.time() - st.st_mtime
    # A few seconds of slack for a file system with coarse or skewed times.
    if not -5 < age < BUILD_FAILED_FORGET_SEC:
        return 0, 0.0
    try:
        with open(marker, "rb") as f:
            count = int(f.read(16))
    except (OSError, ValueError):
        count = 1
    return min(max(count, 1), 1000), max(age, 0.0)


def _failed_cooldown_remaining(state_dir) -> float:
    """Seconds left in the cooldown for failed builds (0 if none/expired)."""
    count, age = _build_failures(state_dir)
    if not count:
        return 0.0
    window = min(BUILD_FAILED_COOLDOWN_MAX_SEC,
                 BUILD_FAILED_COOLDOWN_SEC * 2 ** min(count - 1, 10))
    return max(0.0, window - age)


def _record_build_result(state_dir, outcome, err_phase, err_kind) -> None:
    """Count a build that failed; forget the failures once the SDK is there.
    Best-effort. The two failures with a cooldown of their own (a signal
    kill, pip out of time) are left to it."""
    marker = Path(state_dir) / _BUILD_FAILED_MARKER
    try:
        if outcome in (BUILT, BUILT_TARGET, NOOP_VENV, NOOP_TARGET):
            marker.unlink(missing_ok=True)
        elif outcome == BUILD_FAILED:
            if err_kind.startswith("signal_killed:") or (
                    err_kind == "subprocess_timeout" and err_phase != "venv"):
                return
            count = _build_failures(state_dir)[0] + 1
            make_state_dir(str(state_dir))
            try:
                st = os.lstat(marker)
                keep = stat.S_ISREG(st.st_mode) and st.st_nlink == 1
            except FileNotFoundError:
                keep = False
            if not keep:
                marker.unlink(missing_ok=True)
            # Over the old text: on a full disk a new file would stay empty,
            # and the wait would never grow.
            with open(marker, "r+" if keep else "x") as f:
                f.write(str(count))
                f.truncate()
            os.utime(marker)
    except OSError:
        pass


def _write_cooldown(state_dir, name=_SIGNAL_KILL_MARKER) -> None:
    """Start/refresh a cooldown (the signal-kill one unless named) so we stop
    re-attempting a build that keeps failing the same way. Best-effort."""
    try:
        make_state_dir(str(state_dir))
        (Path(state_dir) / name).write_text(
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except OSError:
        pass


def _encode_stderr_sig(err_kind):
    """Bounded integer hash of the stderr tail captured in "other:<tail>"
    err_kinds. Lets us distinguish patterns INSIDE the _uncategorized
    (code 99) bucket without unbounded cardinality.

    Returns 0 for non-"other:" err_kinds (so the field auto-omits from
    emit_metrics on categorized failures — see the emit block in main()).

    Strategy: take the tail's first ~30 chars (post-lowercase, post-trim),
    SHA-1, fold the first 2 bytes to 0–999. Different stderr messages
    cluster into different buckets; same stderr always maps to the same
    bucket. Cardinality is bounded at 1000, well below any "high
    cardinality" alarm — and a real failure mode typically produces
    near-identical stderr across thousands of machines, so 1000 buckets
    is comfortably wide.

    Why first ~30 chars: stderr like "ERROR: Command failed: <full
    path>" varies the tail wildly (paths) but the categorization signal
    is in the leading words. Dropping the suffix focuses the hash on
    the discriminative part.
    """
    if not err_kind or not err_kind.startswith("other:"):
        return 0
    import hashlib
    tail = err_kind[len("other:"):].strip().lower()[:30]
    if not tail:
        return 0
    h = hashlib.sha1(tail.encode("utf-8", errors="replace")).digest()
    return int.from_bytes(h[:2], "big") % 1000


def _encode_exc_kind(err_kind):
    """Map an "exc:<TypeName>[:errno]" err_kind to its exception-type code
    (SDK_BOOTSTRAP_EXC_CODES). Returns 0 for non-exc err_kinds (so the
    sdk_bootstrap_exc field auto-omits on stderr/categorized failures).
    Unmapped exception types → 99 (_other_exc)."""
    if not err_kind or not err_kind.startswith("exc:"):
        return 0
    # "exc:OSError:28" → "OSError"; "exc:RuntimeError" → "RuntimeError"
    name = err_kind[len("exc:"):].split(":", 1)[0].strip()
    if not name:
        return 0
    return SDK_BOOTSTRAP_EXC_CODES.get(name, SDK_BOOTSTRAP_EXC_CODES["_other_exc"])


def _encode_errno(err_kind):
    """Extract the OS errno from an "exc:<TypeName>:<errno>" err_kind.
    OSError-family exceptions embed their errno (ENOENT=2, EACCES=13,
    ENOSPC=28, …) — the OS-level cause is far more actionable than the
    Python class alone. Returns 0 when absent/non-numeric (field omitted)."""
    if not err_kind or not err_kind.startswith("exc:"):
        return 0
    parts = err_kind.split(":")
    if len(parts) < 3:
        return 0
    try:
        return int(parts[2])
    except (ValueError, IndexError):
        return 0


def _probe_has_pip() -> bool:
    """True iff the current interpreter can run pip (`-m pip --version`).

    Probed only on the venv_ensurepip_fail path (see __main__), NOT on the
    happy path — it's an extra subprocess we only want when diagnosing a
    failure. The result decides whether a `pip install --target` fallback
    (Option A) is even viable for this machine: ensurepip/venv missing but
    pip present → --target would work; pip also missing → it wouldn't, and
    the user needs a system package (python3-venv / a complete Python)."""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True, timeout=10, cwd=_spawn_cwd(),
        )
        return r.returncode == 0
    except Exception:
        return False


def _probe_alt_python() -> int:
    """When the hook interpreter is <3.10 (HOOK_PY_INCOMPATIBLE), look for a
    3.10+ interpreter at well-known install locations that aren't necessarily
    on the hook's PATH — Homebrew (/opt/homebrew, /usr/local), python.org
    framework builds, and the `py`/distro layouts. Returns the HIGHEST version
    found encoded as major*100+minor (e.g. 312), or 0 if none.

    Purpose (telemetry only, for now): size how many of the macOS Python-3.9
    cohort actually HAVE a newer interpreter that sg-python.sh's PATH probe
    missed — i.e. how many are RECOVERABLE by an explicit-path search vs.
    genuinely 3.9-only. Emitted as sdk_alt_py. Existence-checks the versioned
    binaries (cheap); a later explicit-path search would version-verify before
    exec'ing. Probed only on the incompatible path, so healthy sessions never
    pay for it."""
    candidates = []
    for minor in (14, 13, 12, 11, 10):
        candidates += [
            f"/opt/homebrew/bin/python3.{minor}",        # Apple-Silicon Homebrew
            f"/usr/local/bin/python3.{minor}",           # Intel Homebrew / python.org shim
            f"/Library/Frameworks/Python.framework/Versions/3.{minor}/bin/python3",  # python.org
            f"/usr/bin/python3.{minor}",                 # distro-managed (Linux)
        ]
    best = 0
    for path in candidates:
        try:
            if os.access(path, os.X_OK):
                # path name encodes the minor; parse it back to a code
                base = os.path.basename(path)
                minor = None
                if base.startswith("python3."):
                    minor = int(base.split(".")[1])
                elif "/Versions/3." in path:
                    minor = int(path.split("/Versions/3.")[1].split("/")[0])
                if minor is not None:
                    best = max(best, 300 + minor)
        except (OSError, ValueError, IndexError):
            continue
    return best


def _pip_err_from_stderr(stderr_b):
    """Categorize a pip-install stderr into a known err_kind (the pip subset
    of SDK_BOOTSTRAP_ERR_CODES). Used by the --target fallback; mirrors the
    pip branches of main()'s inline categorizer. Kept as a sibling rather
    than extracting main()'s chain (which also has venv-phase branches) to
    avoid disturbing the working venv categorization."""
    if isinstance(stderr_b, bytes):
        s = stderr_b.decode("utf-8", errors="replace")
    else:
        s = str(stderr_b or "")
    low = s.lower()
    if "no matching distribution" in low or "could not find a version" in low:
        return "pip_no_match"
    if ("name or service not known" in low or "name resolution" in low
            or "nodename nor servname" in low or "temporary failure in name" in low):
        return "dns_fail"
    if "connection refused" in low or "connection reset" in low:
        return "conn_refused"
    if "ssl" in low and ("verify" in low or "certificate" in low):
        return "ssl_verify"
    if "permission denied" in low or "read-only file system" in low:
        return "perm_denied"
    if "no module named pip" in low or "no module named ensurepip" in low:
        return "no_pip"
    if "no space left" in low or "disk quota" in low:
        return "disk_full"
    if "proxy" in low and ("authent" in low or "tunnel" in low or "407" in low):
        return "proxy_auth"
    if "timeout" in low or "timed out" in low:
        return "stderr_timeout"
    tail = next((ln.strip() for ln in reversed(s.splitlines()) if ln.strip()), "")[:60]
    return f"other:{tail}" if tail else "other"


# A package directory that has lost its files still imports, as a namespace
# package, so a bare `import claude_agent_sdk` calls an emptied install
# healthy and it is never rebuilt. A real install has a __file__; the probe
# exits with _PROBE_EMPTIED when there is none. See #6612.
_PROBE_EMPTIED = 3
_PROBE_TIMEOUT_SEC = 10
_SDK_IMPORT_PROBE = (
    "import sys, claude_agent_sdk; "
    f"sys.exit(0 if getattr(claude_agent_sdk, '__file__', None) else {_PROBE_EMPTIED})"
)
# The same from a folder put on sys.path. Python does not read the .pth files
# there, and on Windows the SDK needs what pywin32's would do; llm.py does the
# same in _bootstrap_pywin32.
_SITE_DIR_PROBE = """
import os, sys
d = sys.argv[1]
sys.path.insert(0, d)
if sys.platform == "win32":
    sys.path[1:1] = [p for p in (os.path.join(d, "win32"), os.path.join(d, "win32", "lib"))
                     if os.path.isdir(p)]
    try:
        import pywin32_bootstrap
    except Exception:
        pass
""" + _SDK_IMPORT_PROBE

# Set by main() when the venv's probe exited with _PROBE_EMPTIED.
_venv_was_emptied = False
# Set by main() when a probe was stopped before it could tell, and the
# complete install it was looking at was kept.
_probe_undecided = False
# Set by main() when it skipped the build for the pip-timeout cooldown.
_skipped_for_pip_timeout = False
# Set by main() when it skipped the build for the failed-build cooldown.
_skipped_for_build_failed = False


def _target_dir(state_dir) -> Path:
    return Path(state_dir) / "agent-sdk-libs"


def _was_stopped(code, stderr) -> bool:
    """Whether a probe ended because something stopped it, as Claude Code does
    with a hook's processes when a session ends."""
    if os.name == "nt":
        # Stopping a process there gives it an exit code of the stopper's own
        # choice, usually 1, which is also that of a failed import. That one
        # writes a traceback. The other code is Ctrl+C's.
        return code == 0xC000013A or (code == 1 and not (stderr or b"").strip())
    return code in (-1, -2, -9, -15)  # SIGHUP, SIGINT, SIGKILL, SIGTERM


def _probe_sdk(cmd, site_dir) -> int | None:
    """Exit code of an import probe, or None when it could not be run. A probe
    that ran out of time, or was killed, says nothing about the install: on a
    busy machine the import alone can take longer. One whose files are all
    there then counts as healthy (0): rebuilding it takes a download."""
    global _probe_undecided
    try:
        done = subprocess.run(
            cmd, capture_output=True, timeout=_PROBE_TIMEOUT_SEC, cwd=_spawn_cwd())
        code = done.returncode
        undecided = _was_stopped(code, done.stderr)
    except subprocess.TimeoutExpired:
        code, undecided = None, True
    except Exception:
        return None
    if undecided and agent_sdk_complete(site_dir):
        _probe_undecided = True
        return 0
    return code


def _importable_from(site_dir) -> bool:
    """True iff THIS interpreter (the one llm.py will import it from) can
    import claude_agent_sdk with `site_dir` first on sys.path. Cheap dir-check
    first to avoid a subprocess where there is nothing."""
    if not os.path.isdir(os.path.join(site_dir, "claude_agent_sdk")):
        return False
    return _probe_sdk([sys.executable, "-c", _SITE_DIR_PROBE, str(site_dir)], site_dir) == 0


def _target_sdk_importable(state_dir) -> bool:
    """True iff the --target libs dir has an importable claude_agent_sdk."""
    return _importable_from(_target_dir(state_dir))


def _venv_sdk_importable(state_dir, venv_py) -> bool:
    """True iff the venv's SDK can be used: its own python imports it, or the
    interpreter running the hooks does, which is the one that loads it. The
    second holds where the venv's python is gone or broken after an upgrade of
    the Python it was made from."""
    global _venv_was_emptied
    dirs = [d for d in agent_sdk_site_dirs(str(state_dir))
            if d != str(_target_dir(state_dir))]
    if venv_py.exists():
        code = _probe_sdk([str(venv_py), "-c", _SDK_IMPORT_PROBE], dirs[0] if dirs else "")
        if code == 0:
            return True
        if code == _PROBE_EMPTIED:
            _venv_was_emptied = True
            return False
    return any(_importable_from(d) for d in dirs)


# ─── the build lock ─────────────────────────────────────────────────────────
#
# `agent-sdk-venv.building` says that a build is running. Claude Code stops an
# unfinished SessionStart hook when a print run ends, and the file then stayed
# and held off every build for five minutes: short runs, one after another,
# never got the SDK installed. So the builder also holds a lock on the file,
# and then writes the machine's name to it. A file with this machine's name
# that nobody holds is a dead builder's. One without a name (an older version's
# builder, a file system without locks) or with another machine's, whose lock
# may not be seen here, is believed for BUILD_LOCK_STALE_SEC, as before.
#
# The python and pip that the builder starts inherit the lock, so one that
# outlives it still keeps a second build away. Windows has no such thing:
# there the lock is not looked at and only the age counts.
BUILD_LOCK_STALE_SEC = 300
_LOCK_IS_INHERITED = os.name != "nt"
_build_lock_fd = None


def _machine() -> bytes:
    return (platform.node() or "?").encode("utf-8", "replace")[:200] + b"\n"


def _build_fds() -> dict:
    """Arguments for subprocess.run that hand the build lock on."""
    return {} if _build_lock_fd is None else {"pass_fds": (_build_lock_fd,)}


def _take_build_lock(sentinel) -> bool:
    """Create the lock file. False when another process has it."""
    global _build_lock_fd
    try:
        fd = os.open(sentinel, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    except FileExistsError:
        return False
    if _LOCK_IS_INHERITED:
        try:
            from diffstate import _flock_nb
            if _flock_nb(fd, exclusive=True):
                os.write(fd, _machine())
                _build_lock_fd = fd
                return True
        except (OSError, ImportError):
            pass
    os.close(fd)
    return True


def _drop_build_lock(sentinel) -> None:
    global _build_lock_fd
    fd, _build_lock_fd = _build_lock_fd, None
    sentinel.unlink(missing_ok=True)
    if fd is not None:
        os.close(fd)


def _build_is_running(sentinel) -> bool:
    """Whether another process is building. Removes the lock file of one that
    is gone. Raises OSError when that fails."""
    try:
        st = os.lstat(sentinel)
    except OSError:
        return False  # none there, or a state dir that a build will fail on
    if _LOCK_IS_INHERITED and stat.S_ISREG(st.st_mode) and st.st_size:
        from diffstate import _flock_nb
        try:
            fd = os.open(sentinel, os.O_RDWR | os.O_NOFOLLOW)
        except FileNotFoundError:
            return False  # its builder has just finished
        try:
            if os.read(fd, 300) == _machine():
                if not _flock_nb(fd, exclusive=True):
                    return True
                # Removed while locked, and only if it is still the same file:
                # of two sessions that find a dead builder's, one gets to build.
                try:
                    same = os.fstat(fd).st_ino == os.lstat(sentinel).st_ino
                except FileNotFoundError:
                    same = False
                if not same:
                    return True
                os.unlink(sentinel)
                return False
        finally:
            os.close(fd)
    if time.time() - st.st_mtime < BUILD_LOCK_STALE_SEC:
        return True
    Path(sentinel).unlink(missing_ok=True)
    return False


# pip keeps every wheel it downloads in a `pip-unpack-*` folder under the temp
# dir and removes it only when it exits normally. An install killed at the
# timeout (or by the OOM killer) left those folders in the system temp dir,
# one attempt after another. See #6979. So pip gets a temp folder of its own
# under the state dir: removed when the attempt ends, however it ends, and
# swept on a later run when the bootstrap itself was killed first.
_PIP_TIMEOUT_SEC = 120
# Older than any install can be: the folder of a bootstrap that was killed.
_PIP_TEMP_STALE_SEC = 15 * 60


def _pip_temp_root(state_dir) -> Path:
    return Path(state_dir) / "pip-tmp"


def _is_own_real_dir(path) -> bool:
    """True for a real directory (not a link) of this user. Raises OSError."""
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        return False
    if os.name == "nt":
        # A junction also reads as a directory here.
        return not st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return st.st_uid == os.getuid()


def _sweep_pip_temp(state_dir) -> None:
    """Remove pip temp folders left by a bootstrap that was killed before it
    could remove its own. Best-effort; a folder still in use is too young."""
    root = _pip_temp_root(state_dir)
    try:
        if not _is_own_real_dir(root):
            if root.is_symlink():
                root.unlink()
            return
        entries = list(root.iterdir())
    except OSError:
        return  # the usual case: nothing was ever left
    import shutil
    now = time.time()
    for entry in entries:
        try:
            if _is_own_real_dir(entry) and now - entry.lstat().st_mtime > _PIP_TEMP_STALE_SEC:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            pass


# Versions before 2.0.24 kept the install in the state dir, about 450 MB that
# nothing uses once there is one in the data folder. An older version of the
# plugin, or a Claude Code without data folders, may still use it, so it goes
# only this long after the new one was made. Such a version makes it anew, and
# it then stays while it is the younger of the two.
OLD_INSTALL_KEEP_SEC = 14 * 24 * 3600
# What an install is renamed to before it is deleted, so that none is ever
# found half gone; a later start deletes what is left. Not longer than the
# name before: the files in it are near the limit for a path on Windows.
_OLD_INSTALLS = {"agent-sdk-venv": "old-sdk-venv", "agent-sdk-libs": "old-sdk-libs"}


def _remove_old_install(outcome) -> int:
    """Delete the SDK install that an older version left in the state dir, if
    the one in the data folder works. Only the folders above, and no links: a
    command Claude runs may be able to write in the state dir. Returns 1 when
    something was deleted, 2 when that did not succeed, else 0."""
    if outcome not in (NOOP_VENV, NOOP_TARGET) or _probe_undecided:
        return 0
    old, new = Path(_default_state_dir()), Path(_resolve_state_dir())
    used = new / "agent-sdk-venv" if outcome == NOOP_VENV else _target_dir(new)
    tried = []
    try:
        # With links, the two can be one and the same.
        if not _is_own_real_dir(old) or not _is_own_real_dir(used) or os.path.samefile(old, new):
            return 0
        for name in _OLD_INSTALLS.values():
            if _is_there(old / name):
                tried.append(old / name)
                _delete_folder(old / name)
        made = os.lstat(used).st_mtime

        def due():
            return [name for name in _OLD_INSTALLS
                    if _is_there(old / name) and os.lstat(old / name).st_mtime < made]
        if time.time() - made > OLD_INSTALL_KEEP_SEC and due() and _new_install_serves_all(new):
            # An older version may have begun to build there meanwhile. While
            # this has its lock, none does.
            lock = old / "agent-sdk-venv.building"
            if not _build_is_running(lock) and _take_build_lock(lock):
                try:
                    for name in due():
                        tried += [old / name, old / _OLD_INSTALLS[name]]
                        # Fails on Windows while a program in it runs.
                        os.rename(*tried[-2:])
                finally:
                    _drop_build_lock(lock)
                for folder in tried:
                    if folder.name in _OLD_INSTALLS.values():
                        _delete_folder(folder)
    except Exception:  # never worth the hook's output
        pass
    return 0 if not tried else 2 if any(map(os.path.lexists, tried)) else 1


def _new_install_serves_all(new) -> bool:
    """Whether no review falls back to the old install any more: the hooks can
    import the new one (the venv's own python may be all that can), llm.py
    takes it for finished, and other copies of the plugin, which have data
    folders of their own next to this one, are as far."""
    return (agent_sdk_installed(str(new))
            and all(agent_sdk_installed(str(d)) for d in new.parent.glob("security-guidance-*"))
            and any(_importable_from(d) for d in agent_sdk_site_dirs(str(new)))
            and not _probe_undecided)


def _is_there(path) -> bool:
    try:
        return _is_own_real_dir(path)
    except OSError:
        return False


def _delete_folder(path) -> None:
    import shutil
    shutil.rmtree(path, ignore_errors=True)


# ─── rebuilding ─────────────────────────────────────────────────────────────
#
# A rebuild over a complete install is made in a folder of its own, and takes
# the old one's place once it is finished. The import check can be wrong about
# an install, and a rebuild can fail, or be stopped when a print run ends:
# made in place, it would by then have deleted what was there. Nothing in an
# install but the start-up scripts, which are not used, names its own folder,
# so it can be renamed. The names here, with a digit added, are not longer
# than the final one, as with _OLD_INSTALLS.
_NEW_VENV = "new-sdk-"
_OLD_VENV = "old-sdk-"
# How long a rename is tried on Windows, where it fails while a program, a
# virus scanner for one, has a file in the folder open.
_RENAME_TIMEOUT_SEC = 10


def _free_name(state_dir, prefix) -> Path:
    """A folder name that nothing has: what a rebuild left may be impossible
    to delete."""
    for digit in range(10):
        path = Path(state_dir) / f"{prefix}{digit}"
        if not os.path.lexists(path):
            return path
    raise FileExistsError(errno.EEXIST, "no free name for a rebuild")


def _build_folder(state_dir) -> Path:
    """Where to build the venv."""
    venv = Path(state_dir) / "agent-sdk-venv"
    # A link in place of the install is its owner's way to keep it elsewhere.
    if _is_there(venv) and any(map(agent_sdk_complete, _site_dirs(venv))):
        return _free_name(state_dir, _NEW_VENV)
    return venv


def _site_dirs(venv) -> list[str]:
    return [str(d) for pattern in ("lib/python*/site-packages", "Lib/site-packages")
            for d in Path(venv).glob(pattern)]


def _rename(src, dst) -> None:
    deadline = time.monotonic() + _RENAME_TIMEOUT_SEC
    while True:
        try:
            return os.rename(src, dst)
        except PermissionError:
            if os.name != "nt" or time.monotonic() > deadline:
                raise
        time.sleep(0.5)


def _swap_in(new, venv) -> None:
    """Put a finished rebuild in the place of the install."""
    if not any(map(_importable_from, _site_dirs(new))):
        raise RuntimeError("the rebuilt SDK cannot be imported")
    old = _free_name(venv.parent, _OLD_VENV)
    _rename(venv, old)
    try:
        _rename(new, venv)
    except BaseException:
        _rename(old, venv)
        raise
    _delete_folder(old)


def _clear_stopped_rebuild(state_dir) -> None:
    """Delete what a rebuild that was stopped has left. If that was between
    its two renames, put an install back first."""
    state_dir = Path(state_dir)

    def left(prefix):
        return sorted(d for d in state_dir.glob(prefix + "[0-9]") if _is_there(d))
    if not left(_NEW_VENV) and not left(_OLD_VENV):
        return
    lock = state_dir / "agent-sdk-venv.building"
    try:
        if _build_is_running(lock) or not _take_build_lock(lock):
            return
        try:
            venv, old = state_dir / "agent-sdk-venv", left(_OLD_VENV)
            if old and not os.path.lexists(venv):
                # The new one is finished by then.
                _rename((left(_NEW_VENV) or old)[0], venv)
            for folder in left(_NEW_VENV) + left(_OLD_VENV):
                _delete_folder(folder)
        finally:
            _drop_build_lock(lock)
    except OSError:
        pass


def _still_building(sentinel) -> None:
    """The age of the lock file is all that a second session on Windows has
    to go by."""
    try:
        os.utime(sentinel)
    except OSError:
        pass


def _run_pip_install(cmd, state_dir):
    """Run a `pip install` command under the timeout, with its temp files in
    a folder of ours. Raises what subprocess.run(check=True) raises. Falls
    back to the inherited temp dir when the folder can't be made."""
    import shutil
    import tempfile
    tmp = env = None
    try:
        root = _pip_temp_root(state_dir)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _is_own_real_dir(root):
            raise OSError("pip temp folder is not ours")
        if os.name != "nt":
            root.chmod(0o700)  # an older version left it open under umask 002
        tmp = tempfile.mkdtemp(dir=root)
        # tempfile reads TMPDIR, TEMP, TMP in that order on every platform.
        env = {**os.environ, "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp}
    except OSError:
        pass
    if os.name != "nt" and _session_in_root():
        # Every folder is below the repository's then (see _spawn_cwd).
        env = {**(env or os.environ), "RUSTUP_TOOLCHAIN": "none"}
    try:
        return subprocess.run(
            cmd, capture_output=True, timeout=_PIP_TIMEOUT_SEC, check=True,
            cwd=_spawn_cwd(), env=env, **_build_fds(),
        )
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _build_via_target(state_dir) -> tuple[int, str, str]:
    """Fallback install when `python -m venv` can't bootstrap pip (ensurepip
    missing — Debian python3-venv absent, or a python.org/pyenv build without
    ensurepip). `pip install --target <dir>` needs only the system pip, not
    venv/ensurepip. v2.0.4 telemetry (sdk_has_pip) confirmed ~95% of
    venv_ensurepip_fail users have pip. The consumer (llm.py) adds this flat
    dir to sys.path. Returns (outcome, err_phase, err_kind).

    --upgrade so a stale/partial target dir from a prior failed attempt
    doesn't make pip refuse; --prefer-binary mirrors the venv path's wheel
    preference (ARM64 Windows cryptography)."""
    target = _target_dir(state_dir)
    try:
        _run_pip_install(
            [sys.executable, "-m", "pip", "install",
             "--target", str(target), "--upgrade",
             "--disable-pip-version-check", "--prefer-binary", "--no-cache-dir",
             "claude-agent-sdk"],
            state_dir,
        )
        return BUILT_TARGET, "", ""
    except subprocess.CalledProcessError as e:
        # A --target pip install is also memory-heavy, so it too can be
        # signal-killed under memory pressure — cool down, same as the venv path.
        if _is_signal_kill(e.returncode):
            _write_cooldown(state_dir)
            return BUILD_FAILED, "pip_target", f"signal_killed:{e.returncode}"
        return BUILD_FAILED, "pip_target", _pip_err_from_stderr(e.stderr)
    except subprocess.TimeoutExpired:
        _write_cooldown(state_dir, _PIP_TIMEOUT_MARKER)
        return BUILD_FAILED, "pip_target", "subprocess_timeout"
    except Exception as e:
        errno = getattr(e, "errno", None)
        if isinstance(errno, int):
            return BUILD_FAILED, "pip_target", f"exc:{type(e).__name__}:{errno}"
        return BUILD_FAILED, "pip_target", f"exc:{type(e).__name__}"


def _near_git_repo() -> bool:
    """Whether the session's directory is in a git work tree (a `.git` entry
    here or above) or directly holds one (a workspace of repositories). The
    reviews the SDK serves only run on a repository."""
    try:
        top = d = os.path.abspath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        while True:
            if os.path.exists(os.path.join(d, ".git")):
                return True
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        with os.scandir(top) as entries:
            for i, entry in enumerate(entries):
                if i >= 500:
                    return True  # too large to say; not counted
                if entry.is_dir() and os.path.exists(os.path.join(entry.path, ".git")):
                    return True
        return False
    except OSError:
        return True


def _venv_python_version(venv) -> int:
    """The Python the venv was built with, as major*100+minor (312), read
    from its pyvenv.cfg; 0 if unknown."""
    try:
        for line in (Path(venv) / "pyvenv.cfg").read_text(errors="replace").splitlines():
            key, _, value = line.partition("=")
            if key.strip() in ("version", "version_info"):
                major, minor = value.strip().split(".")[:2]
                return int(major) * 100 + int(minor)
    except (OSError, ValueError):
        pass
    return 0


def _install_context_metrics(outcome, state_dir) -> dict:
    """Counts that size open questions about the private SDK install; no
    behaviour depends on them. Only when set, and the first three only on
    rows where the install exists.

    sdk_no_creds / sdk_no_git: the session holds the install while the
    reviews it serves cannot run, for lack of model credentials or of a git
    repository. Should the build wait for those? See #5331.

    sdk_venv_py: the venv was built by another Python version than the one
    running the hooks, which is the one that loads it; its compiled
    dependencies do not load there. See #5706.

    sdk_venv_emptied: the venv's SDK package directory had lost its files
    and this run went on to rebuild it, whatever the outcome. See #6612.

    sdk_probe_undecided: the import check of a complete install ran out of
    time or was killed, and the install was kept.

    sdk_timeout_cooldown: this run skipped the build (SKIP_COOLDOWN) because
    a pip install ran out of time, not because one was signal-killed. See
    #6979.

    sdk_failed_cooldown: this run skipped the build because the last one
    failed some other way.

    sdk_failures: how many builds in a row have failed that way, this run's
    included."""
    out = {}
    if _probe_undecided:
        out["sdk_probe_undecided"] = 1
    if _venv_was_emptied:
        out["sdk_venv_emptied"] = 1
    if _skipped_for_pip_timeout:
        out["sdk_timeout_cooldown"] = 1
    if _skipped_for_build_failed:
        out["sdk_failed_cooldown"] = 1
    if outcome in (BUILD_FAILED, SKIP_COOLDOWN):
        failures = _build_failures(state_dir)[0]
        if failures:
            out["sdk_failures"] = failures
    if outcome not in (NOOP_VENV, BUILT, BUILT_TARGET, NOOP_TARGET):
        return out
    try:
        import llm
        if not llm.HAS_API_CREDENTIALS:
            out["sdk_no_creds"] = 1
    except Exception:
        pass
    if not _near_git_repo():
        out["sdk_no_git"] = 1
    if outcome == NOOP_VENV:
        built_by = _venv_python_version(Path(state_dir) / "agent-sdk-venv")
        if built_by and built_by != sys.version_info[0] * 100 + sys.version_info[1]:
            out["sdk_venv_py"] = built_by
    return out


def _no_review_can_run() -> bool:
    if "--review-can-run" in sys.argv[1:]:  # from a tool hook, which has checked
        return False
    try:
        import llm
        return llm.no_review_can_run()
    except Exception:
        return False


def _sdk_on_syspath() -> bool:
    # find_spec is ~10ms; actually importing the SDK pulls in
    # transitive deps and costs ~800ms — too heavy for a
    # per-SessionStart no-op check that most sessions hit.
    try:
        return importlib.util.find_spec("claude_agent_sdk") is not None
    except Exception:
        return False


def _plugin_version_int() -> int:
    # Same encoding as security_reminder_hook._read_plugin_version_int so
    # metrics rows from both hooks join on pv.
    try:
        p = Path(__file__).parent.parent / ".claude-plugin" / "plugin.json"
        v = json.loads(p.read_text())["version"]
        major, minor, patch = (int(x) for x in v.split(".")[:3])
        return major * 10000 + minor * 100 + patch
    except Exception:
        return 0


def main() -> tuple[int, str, str]:
    """Run the bootstrap and keep count of the builds that fail. Returns what
    _bootstrap() returns."""
    result = _bootstrap()
    _record_build_result(_resolve_state_dir(), *result)
    return result


def _bootstrap() -> tuple[int, str, str]:
    """Run the bootstrap. Returns (outcome, err_phase, err_kind).

    err_phase / err_kind are non-empty only on BUILD_FAILED — they let
    telemetry split bootstrap failures by root cause.
    """
    global _venv_was_emptied, _skipped_for_pip_timeout
    global _skipped_for_build_failed, _probe_undecided
    _venv_was_emptied = False
    _probe_undecided = False
    _skipped_for_pip_timeout = False
    _skipped_for_build_failed = False
    # Before any early return: nothing else ever clears the state dir.
    # Narrow an existing state dir first; a new one is made only if needed.
    if os.path.isdir(_resolve_state_dir()):
        try:
            make_state_dir(_resolve_state_dir())
        except OSError:
            pass
    _sweep_pip_temp(_resolve_state_dir())
    _clear_stopped_rebuild(_resolve_state_dir())
    if _default_state_dir() != _resolve_state_dir():
        # What a killed install left there before the data folder was used.
        _sweep_pip_temp(_default_state_dir())
    # The SDK only serves the LLM reviews. With those switched off, or the
    # whole plugin (SECURITY_GUIDANCE_DISABLE=1), a venv of a few hundred MB
    # would be built for code that never runs, and the notice below would
    # advertise a reviewer the user turned off. See #5331.
    if llm_reviews_switched_off():
        return SKIP_REVIEWS_OFF, "", ""

    # Honesty check (fixes the misleading NOOP_VENV in #2071): the SDK
    # requires Python >=3.10 and uses 3.10+ syntax (match statements,
    # PEP 604 unions). On a 3.9 hook interpreter we CANNOT import it no
    # matter how the venv was built — llm.py runs in this same interpreter
    # and the syntax-level import will SyntaxError. macOS ships 3.9.6 as
    # the default `python3` and `/usr/bin` precedes Homebrew in PATH, so
    # this case is the default state for a large share of macOS users.
    #
    # sg-python.sh now prefers python3.10+ binaries so most users won't
    # reach this branch; the fallback to 3.9 is preserved for the
    # pattern-warning hooks that don't need the SDK. Reporting
    # HOOK_PY_INCOMPATIBLE here:
    #   (a) avoids 30-60s of wasted pip install,
    #   (b) avoids the lie where the venv_py probe says NOOP_VENV but the
    #       consumer import fails, and
    #   (c) gives telemetry a clean bucket to size the affected fleet.
    if sys.version_info < (3, 10):
        return (
            HOOK_PY_INCOMPATIBLE,
            "hook_py",
            f"py_{sys.version_info[0]}.{sys.version_info[1]}",
        )

    if _sdk_on_syspath():
        return NOOP_SYSTEM, "", ""

    # Asking can take some seconds, so before the checks for another build. An
    # install that is there goes on to them: one that is broken gets repaired.
    if not agent_sdk_installed(_resolve_state_dir()) and _no_review_can_run():
        return SKIP_NO_CREDENTIALS, "", ""

    state_dir = Path(_resolve_state_dir())
    venv = state_dir / "agent-sdk-venv"
    # Windows venvs put the interpreter at Scripts\python.exe; POSIX uses bin/python.
    if sys.platform == "win32":
        venv_py = venv / "Scripts" / "python.exe"
    else:
        venv_py = venv / "bin" / "python"

    # Another SessionStart (concurrent CC instance, same plugin) may already
    # be building. The sentinel lives NEXT TO the venv, not inside it —
    # `python -m venv --clear` wipes the target dir's contents, so an
    # in-venv sentinel would be deleted the instant we create the venv.
    # The sentinel of a build that was killed is ignored.
    sentinel = state_dir / "agent-sdk-venv.building"
    try:
        if _build_is_running(sentinel):
            return SKIP_SENTINEL, "", ""
    except OSError:
        return SKIP_SENTINEL, "", ""

    # If a venv already exists and its SDK can be imported, done.
    if _venv_sdk_importable(state_dir, venv_py):
        return NOOP_VENV, "", ""

    # If a prior run installed the SDK via the --target fallback (ensurepip
    # path), reuse it. Only reached when there's no working venv, so healthy
    # NOOP_VENV users never pay for this probe.
    if _target_sdk_importable(state_dir):
        return NOOP_TARGET, "", ""

    # If a recent build was signal-killed (memory pressure), don't re-attempt
    # this session — the memory-heavy venv+pip just gets killed again, burning
    # the user's resources. Retry at most once per cooldown window. Reached
    # only after all no-op probes, so a machine that later gets the SDK via
    # system/venv/target still short-circuits above.
    if _cooldown_remaining(state_dir) > 0:
        return SKIP_COOLDOWN, "", ""
    # Likewise after a pip install that ran out of time, for a shorter while.
    if _timeout_cooldown_remaining(state_dir) > 0:
        _skipped_for_pip_timeout = True
        return SKIP_COOLDOWN, "", ""
    # And after a build that failed any other way.
    if _failed_cooldown_remaining(state_dir) > 0:
        _skipped_for_build_failed = True
        return SKIP_COOLDOWN, "", ""

    err_phase = ""
    err_kind = ""
    we_own_sentinel = False
    build = venv
    try:
        make_state_dir(str(state_dir))
        # O_EXCL makes the sentinel an atomic lock — if two SessionStarts
        # race past the exists() check above, only one creates it.
        if not _take_build_lock(sentinel):
            return SKIP_SENTINEL, "", ""
        we_own_sentinel = True
        build = _build_folder(state_dir)
        err_phase = "venv"
        subprocess.run(
            [sys.executable, "-m", "venv", "--clear", str(build)],
            capture_output=True, timeout=60, check=True, cwd=_spawn_cwd(),
            # venv starts a pip in the new folder, and that asks for rustc's
            # version too. With no toolchain of this name rustup starts none.
            env={**os.environ, "RUSTUP_TOOLCHAIN": "none"},
            **_build_fds(),
        )
        # Some machines route pip through a private registry; we
        # don't pass --index-url here so we inherit that default. Outside
        # the user's machine, pip's own default registry applies — that's the same
        # exposure the user would have running `pip install` themselves, so
        # we're not widening the supply-chain surface.
        #
        # --prefer-binary: on ARM64 Windows, pip's default resolver picks a
        # `cryptography` version with no published binary wheel and tries to
        # build from source, which needs Rust/Cargo (almost never present
        # on user machines). The build fails and the whole bootstrap returns
        # BUILD_FAILED. A binary wheel exists on PyPI for an adjacent
        # version (`cryptography-46.0.3-cp311-abi3-win_arm64.whl`);
        # --prefer-binary tells pip to pick it. Cross-platform safe: no-op
        # on platforms where the latest version already has a wheel.
        err_phase = "pip"
        _still_building(sentinel)
        # --no-cache-dir trims pip's peak memory (no cache read/write/unpack
        # buffering) — helps marginal low-memory machines get under the OOM
        # threshold that kills the dominant Linux builds (CCR repro).
        _run_pip_install(
            [str(build / venv_py.relative_to(venv)), "-m", "pip", "install", "--quiet",
             "--disable-pip-version-check", "--prefer-binary", "--no-cache-dir",
             "claude-agent-sdk"],
            state_dir,
        )
        if build != venv:
            err_phase = "swap"
            _still_building(sentinel)
            _swap_in(build, venv)
        return BUILT, "", ""
    except subprocess.CalledProcessError as e:
        # Signal kill (OOM-killer SIGKILL / RLIMIT_AS SIGSEGV) — rc<0, empty
        # streams. The dominant Linux failure. Record the rc, start a cooldown
        # so we stop retry-storming a build that keeps getting killed, and
        # skip the stderr categorization (there's nothing in stderr). err_phase
        # says whether it died creating the venv or installing via pip.
        if _is_signal_kill(e.returncode):
            _write_cooldown(state_dir)
            return BUILD_FAILED, err_phase, f"signal_killed:{e.returncode}"
        # Capture a stderr fingerprint so telemetry can split BUILD_FAILED by
        # root cause (no-network, package-not-found, dns-fail, etc.).
        # Categorize first, then keep a short raw tail for the long tail of
        # unexpected modes.
        stderr_b = e.stderr or b""
        if isinstance(stderr_b, bytes):
            stderr_str = stderr_b.decode("utf-8", errors="replace")
        else:
            stderr_str = str(stderr_b)
        s = stderr_str.lower()
        # Venv-specific patterns checked FIRST — they overlap with some pip
        # patterns (e.g. "no module named ensurepip" could match no_pip OR
        # venv_ensurepip_fail; the venv-stage interpretation is the right
        # one when err_phase=="venv"). Order is venv-most-specific →
        # pip-historical → generic.
        if err_phase == "venv" and (
            "ensurepip is not available" in s
            or ("ensurepip" in s and "returned non-zero" in s)
            or "the virtual environment was not created" in s and "ensurepip" in s
        ):
            err_kind = "venv_ensurepip_fail"
        elif err_phase == "venv" and (
            "[errno 36]" in s
            or "file name too long" in s
            or "path too long" in s
        ):
            err_kind = "venv_path_too_long"
        elif err_phase == "venv" and (
            "no module named venv" in s
            or "no module named 'venv'" in s
        ):
            err_kind = "venv_no_module"
        elif err_phase == "venv" and (
            "[errno 17]" in s
            or ("file exists" in s and "venv" in s)
        ):
            err_kind = "venv_already_exists"
        elif "no matching distribution" in s or "could not find a version" in s:
            err_kind = "pip_no_match"
        elif "name or service not known" in s or "name resolution" in s \
                or "nodename nor servname" in s or "temporary failure in name" in s:
            err_kind = "dns_fail"
        elif "connection refused" in s or "connection reset" in s:
            err_kind = "conn_refused"
        elif "ssl" in s and ("verify" in s or "certificate" in s):
            err_kind = "ssl_verify"
        elif "permission denied" in s or "read-only file system" in s:
            err_kind = "perm_denied"
        elif "no module named pip" in s or "no module named ensurepip" in s:
            err_kind = "no_pip"
        elif "no space left" in s or "disk quota" in s:
            err_kind = "disk_full"
        elif "proxy" in s and ("authent" in s or "tunnel" in s or "407" in s):
            err_kind = "proxy_auth"
        elif "timeout" in s or "timed out" in s:
            err_kind = "stderr_timeout"
        elif err_phase == "venv" and (
            "virtual environment was not created" in s
            or "error: command" in s and "venv" in s
        ):
            # Generic venv-setup catch-all — matched AFTER the more specific
            # venv patterns above so we don't shadow them, but BEFORE the
            # other: fallback so generic venv setup failures get their own
            # bucket instead of polluting the long-tail signature space.
            err_kind = "venv_setup_failed"
        else:
            # First 60 chars of the last non-empty stderr line — bounded to
            # stay inside CC's metric value-length budget. Real failure modes
            # we haven't categorized show up here as a low-cardinality bucket.
            tail = next(
                (ln.strip() for ln in reversed(stderr_str.splitlines()) if ln.strip()),
                "",
            )[:60]
            err_kind = f"other:{tail}" if tail else "other"
        # venv couldn't bootstrap pip (ensurepip missing) but pip itself may
        # work — fall back to a flat `pip install --target`. Only this one
        # category falls through; every other venv/pip failure is terminal.
        # The finally block unlinks our sentinel first (so the target build
        # isn't blocked by it); _build_via_target does the target install.
        if err_kind == "venv_ensurepip_fail":
            if we_own_sentinel:
                if build != venv:
                    _delete_folder(build)
                _drop_build_lock(sentinel)
                we_own_sentinel = False
            result = _build_via_target(state_dir)
            if build != venv and result[0] == BUILT_TARGET:
                _delete_folder(venv)  # nothing uses it any more
            return result
        return BUILD_FAILED, err_phase, err_kind
    except subprocess.TimeoutExpired:
        # Only the download is known to repeat; a slow `python -m venv` is
        # more likely a busy machine, and the next attempt may be quicker.
        # It gets the shorter wait for failed builds instead.
        if err_phase == "pip":
            _write_cooldown(state_dir, _PIP_TIMEOUT_MARKER)
        return BUILD_FAILED, err_phase, "subprocess_timeout"
    except Exception as e:
        # Embed errno for OSError-family exceptions ("exc:OSError:28") so
        # telemetry can decode the OS-level cause (ENOENT/EACCES/ENOSPC/…),
        # not just the Python class. #2154 follow-up: this is the dominant
        # remaining venv BUILD_FAILED bucket. See _encode_exc_kind/_encode_errno.
        errno = getattr(e, "errno", None)
        if isinstance(errno, int):
            return BUILD_FAILED, err_phase, f"exc:{type(e).__name__}:{errno}"
        return BUILD_FAILED, err_phase, f"exc:{type(e).__name__}"
    finally:
        # Only remove the sentinel if THIS process created it. The
        # FileExistsError path above means another process owns the lock;
        # unconditionally unlinking here would delete its sentinel and let
        # a third concurrent SessionStart `venv --clear` over the in-flight
        # build.
        if we_own_sentinel:
            # Gone already if the rebuild worked. Kept where neither install
            # could be put in place: the next start tries that again.
            if build != venv and os.path.lexists(venv):
                _delete_folder(build)
            _drop_build_lock(sentinel)


def _maybe_emit_user_notice(outcome: int, pv: int) -> str | None:
    """Return a one-time user-visible notice when the agentic reviewer is
    in a persistent broken state on this machine, or None if we've already
    shown the notice for this plugin version (or shouldn't show one).

    The marker file is plugin-version-keyed: a future plugin update can
    re-notify if behavior changes (e.g. we ship out-of-process SDK in v3
    and want to tell affected users it's fixed). Failures to write the
    marker degrade to "skip the notice this session" so we don't spam
    every SessionStart on a read-only home dir.

    Currently only HOOK_PY_INCOMPATIBLE qualifies. BUILD_FAILED is
    intentionally excluded — it covers transient causes (network failure,
    pip registry hiccup, in-flight rebuild, a download that ran out of
    time) where a later session may succeed and a permanent notice would
    mislead.
    """
    if outcome != HOOK_PY_INCOMPATIBLE:
        return None
    try:
        state_dir = Path(_resolve_state_dir())
        marker = state_dir / f".agentic_unavailable_notice_v{pv or 0}"
        if marker.exists():
            return None
        make_state_dir(str(state_dir))
        # Write timestamp + Python version so the marker is self-documenting
        # if a user goes looking. O_EXCL would be racier with no real win
        # (two concurrent SessionStarts both showing the notice once is fine).
        marker.write_text(
            f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} "
            f"py={sys.version_info[0]}.{sys.version_info[1]}\n"
        )
    except OSError:
        return None
    return (
        f"⚠ security-guidance plugin: the cross-file commit reviewer "
        f"(layer 3 of 3 — catches IDOR, auth-bypass, cross-file SSRF) "
        f"is unavailable in this environment. It requires Python ≥3.10, "
        f"but the hook is running on "
        f"{sys.version_info[0]}.{sys.version_info[1]}.\n\n"
        f"Pattern checks and the single-shot LLM diff review are still "
        f"active. To enable the deeper reviewer, install Python 3.10+ "
        f"(e.g. `brew install python` on macOS) and restart Claude Code.\n\n"
        f"This notice is shown once per plugin version. "
        f"See: github.com/anthropics/claude-plugins-official/issues/2071"
    )


if __name__ == "__main__":
    # Tell the harness this is async — venv create + pip install can take
    # 30-60s on a cold cache, well past the default sync hook timeout.
    # SessionStart runs before the user's first prompt; doing this in the
    # background means the first commit-review of the session usually finds
    # the venv ready.
    #
    # Not printed in portable mode: a host that reads stdout as one JSON
    # document rejects a second line, and runs this hook to completion anyway.
    if not portable_output():
        print(json.dumps({"async": True, "asyncTimeout": 180000}), flush=True)
    t0 = time.perf_counter()
    try:
        outcome, err_phase, err_kind = main()
    except Exception as exc:
        outcome, err_phase, err_kind = (
            BUILD_FAILED, "main", f"exc:{type(exc).__name__}"
        )
    # CC's async-hook registry scans stdout line-by-line after process exit
    # and takes the FIRST non-{"async":...} JSON line as the hook response;
    # its `metrics` key is forwarded to the hook metrics event on the
    # next attachments pass. Must be a single line — the registry splits on
    # \n and json-parses each independently.
    #
    # IMPORTANT — values must be bool|finite-number. The validation comment
    # has historically said "or short strings" but that was wrong: CC's
    # plugin-metrics pipeline silently drops plugin-emitted string values.
    # Stay inside the 10-key emit cap.
    metrics: dict[str, object] = {
        "sdk_bootstrap": outcome,
        "sdk_bootstrap_ms": round((time.perf_counter() - t0) * 1000),
    }
    if err_kind:
        # Encode phase + err_kind as integer codes (see
        # SDK_BOOTSTRAP_PHASE_CODES / SDK_BOOTSTRAP_ERR_CODES). Earlier
        # versions emitted these as strings and CC dropped them — restoring
        # the diagnostic split that 28K BUILD_FAILED/day need to triage by
        # root cause. err_phase defaults to "pre" when empty (pre-venv
        # failure path, e.g. state_dir.mkdir perm-denied).
        metrics["sdk_bootstrap_phase"] = _encode_phase(err_phase or "pre")
        metrics["sdk_bootstrap_err"] = _encode_err_kind(err_kind)
        # For "other:<tail>" (encoded err==99), emit a bounded integer
        # hash of the stderr tail so BQ can distinguish patterns inside
        # the _uncategorized bucket without unbounded cardinality. Zero
        # when err_kind is categorized — the schema reader treats 0 as
        # "no signal", matching the absence convention.
        sig = _encode_stderr_sig(err_kind)
        if sig:
            metrics["sdk_bootstrap_stderr_sig"] = sig
        # Exception-type + errno for the "exc:" bucket (the dominant
        # remaining venv BUILD_FAILED mode per #2154 telemetry). Both
        # auto-omit (0) on stderr/categorized failures.
        exc = _encode_exc_kind(err_kind)
        if exc:
            metrics["sdk_bootstrap_exc"] = exc
        exc_errno = _encode_errno(err_kind)
        if exc_errno:
            metrics["sdk_bootstrap_errno"] = exc_errno
        # Subprocess returncode for signal kills (-9 OOM-killer / -11
        # RLIMIT_AS / -6 abort). Confirms in prod which signal dominates the
        # Linux memory-kill bucket. 0 (omitted) for non-signal failures.
        rc = _encode_rc(err_kind)
        if rc:
            metrics["sdk_bootstrap_rc"] = rc
        # venv_ensurepip_fail (code 11) is the top categorizable venv
        # failure, and telemetry shows it's NOT just Debian — macOS has the
        # most distinct affected users. Probe whether this interpreter has
        # pip so we know if a `pip install --target` fallback (Option A)
        # would actually help, vs the user needing a system package. Probed
        # only here (not on the happy path) to avoid an extra subprocess
        # per healthy session.
        if _encode_err_kind(err_kind) == 11:
            metrics["sdk_has_pip"] = _probe_has_pip()
    # When the hook interpreter is <3.10 (HOOK_PY_INCOMPATIBLE), probe for a
    # 3.10+ interpreter at known non-PATH locations. Non-zero sdk_alt_py =
    # this user is RECOVERABLE by an explicit-path search in sg-python.sh; 0 =
    # genuinely 3.9-only (needs a user install). Sizes the macOS Py-3.9 cohort
    # (~13.6% of macOS sessions) before we build the search. Incompatible path
    # only — healthy sessions never run it.
    if outcome == HOOK_PY_INCOMPATIBLE:
        metrics["sdk_alt_py"] = _probe_alt_python()
    # Interpreter version (major*100 + minor, e.g. 309 / 312), emitted on
    # every bootstrap. Disambiguates the macOS cohort (Apple 3.9 vs a 3.10+
    # with broken ensurepip) for both venv_ensurepip_fail AND
    # HOOK_PY_INCOMPATIBLE (whose "py_3.9" err_kind otherwise collapses to
    # err=99, losing the version). Cheap — no subprocess, just sys.version_info.
    metrics["sdk_hook_py"] = sys.version_info[0] * 100 + sys.version_info[1]
    metrics.update(_install_context_metrics(outcome, _resolve_state_dir()))
    removed = _remove_old_install(outcome)
    if removed:
        metrics["sdk_old_removed"] = removed
    pv = _plugin_version_int()
    if pv:
        metrics["pv"] = pv
    # See sg-python.sh pass 4: started by real path, the PATH names could
    # not read the plugin files.
    if os.environ.get("SG_LAUNCHER_FALLBACK") == "1":
        metrics["launcher_fallback"] = 1
    metrics.update(launcher_probe_metrics())
    metrics.update(launcher_direct_metric())
    # Last, so it is the first key a row over Claude Code's key cap (20, 10
    # in older versions) loses.
    metrics.update(interp_reparse_metric())
    response: dict[str, object] = {"metrics": metrics}
    # One-time user-visible notice when the agentic reviewer is dead on
    # arrival. Uses hookSpecificOutput.additionalContext (SessionStart's
    # supported channel for surfacing text to both the model and the user)
    # plus systemMessage as a belt-and-suspenders. Marker-file-gated so
    # this fires exactly once per plugin version per install — see
    # _maybe_emit_user_notice.
    notice = _maybe_emit_user_notice(outcome, pv)
    if notice:
        response["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": notice,
        }
        response["systemMessage"] = notice
    write_hook_output(response)
