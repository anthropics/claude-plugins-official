# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A build that is cut short costs neither a working install nor later builds.

Claude Code stops an unfinished SessionStart hook when a print run ends. An
import check that took over ten seconds made the bootstrap delete a healthy
install to rebuild it, and a hook stopped at that point left none. Its lock
file then held off every build for five minutes.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import _base
import ensure_agent_sdk as boot
from test_sdk_bootstrap_switches import SWITCHES
from test_sdk_emptied_install import _empty, venv  # noqa: F401

posix_locks = pytest.mark.skipif(
    os.name == "nt", reason="the lock is not inherited on Windows; only the age counts")


def _finish(pkg):
    (pkg.parent / "claude_agent_sdk-0.2.0.dist-info").mkdir()


def _slow(pkg):
    (pkg / "__init__.py").write_text("import time; time.sleep(30)\n")


def test_slow_import_check_keeps_a_complete_install(venv, monkeypatch):
    state, pkg, builds = venv
    _finish(pkg)
    _slow(pkg)
    monkeypatch.setattr(boot, "_PROBE_TIMEOUT_SEC", 1)
    outcome = boot.main()[0]
    assert outcome == boot.NOOP_VENV and builds == []
    assert boot._install_context_metrics(outcome, state)["sdk_probe_undecided"] == 1
    # It belongs to the run that saw it.
    (pkg / "__init__.py").write_text("")
    monkeypatch.setattr(boot, "_PROBE_TIMEOUT_SEC", 30)
    outcome = boot.main()[0]
    assert "sdk_probe_undecided" not in boot._install_context_metrics(outcome, state)


def test_slow_import_check_of_an_unfinished_install_still_rebuilds(venv, monkeypatch):
    _, pkg, builds = venv
    _slow(pkg)
    monkeypatch.setattr(boot, "_PROBE_TIMEOUT_SEC", 1)
    assert boot.main()[0] == boot.BUILT
    assert builds[0][1:4] == ["-m", "venv", "--clear"]


def test_stopped_import_check_keeps_a_complete_install(venv, monkeypatch):
    """Stopped as at the end of a session: exit code 1 and not a word on
    Windows, where a failed import has the same code; a signal elsewhere."""
    state, pkg, builds = venv
    _finish(pkg)
    (pkg / "__init__.py").write_text(
        "import os; os._exit(1)\n" if os.name == "nt" else
        "import os, signal; os.kill(os.getpid(), signal.SIGTERM)\n")
    outcome = boot.main()[0]
    assert outcome == boot.NOOP_VENV and builds == []
    assert boot._install_context_metrics(outcome, state)["sdk_probe_undecided"] == 1


@pytest.mark.parametrize("name, code, stderr, stopped", [
    ("nt", 1, b"", True), ("nt", 1, None, True), ("nt", 0xC000013A, b"", True),
    ("nt", 1, b"Traceback", False), ("nt", 0xC0000005, b"", False),
    ("nt", 0, b"", False), ("nt", boot._PROBE_EMPTIED, b"", False),
    ("posix", -15, b"", True), ("posix", -9, b"", True), ("posix", -11, b"", False),
    ("posix", 1, b"", False),
])
def test_what_counts_as_stopped(monkeypatch, name, code, stderr, stopped):
    with monkeypatch.context() as m:
        m.setattr(boot.os, "name", name)
        got = boot._was_stopped(code, stderr)
    assert got is stopped


def test_failing_import_still_rebuilds_a_complete_install(venv):
    _, pkg, builds = venv
    _finish(pkg)
    (pkg / "__init__.py").write_text("raise ImportError('broken')\n")
    boot.main()
    assert builds[0][1:4] == ["-m", "venv", "--clear"]


def test_slow_import_check_keeps_the_fallback_install(tmp_path, monkeypatch):
    pkg = boot._target_dir(tmp_path) / "claude_agent_sdk"
    pkg.mkdir(parents=True)
    _slow(pkg)
    monkeypatch.setattr(boot, "_PROBE_TIMEOUT_SEC", 1)
    assert boot._target_sdk_importable(tmp_path) is False
    _finish(pkg)
    assert boot._target_sdk_importable(tmp_path) is True


@pytest.mark.parametrize("how", ["gone", "broken"])
def test_install_the_hooks_can_load_survives_its_python(venv, how):
    state, _, builds = venv
    name = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    python = state / "agent-sdk-venv" / name
    python.unlink()
    if how == "broken":
        python.write_text("not a program")
        python.chmod(0o755)
    assert boot.main()[0] == boot.NOOP_VENV and builds == []


# ─── the build lock ───


@pytest.fixture
def state(tmp_path, monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    (tmp_path / "state").mkdir()
    return tmp_path / "state"


@pytest.fixture
def builds(monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(boot.subprocess, "run", run)
    return calls


def _lock(state):
    return state / "agent-sdk-venv.building"


def test_lock_is_gone_after_a_build(state, builds):
    assert boot.main()[0] == boot.BUILT
    assert not _lock(state).exists() and boot._build_lock_fd is None


@posix_locks
def test_build_steps_inherit_the_lock(state, builds):
    assert boot.main()[0] == boot.BUILT
    assert len(builds) == 2 and all(len(kw["pass_fds"]) == 1 for _, kw in builds)


def test_lock_without_text_is_believed_until_it_is_old(state, builds):
    _lock(state).touch()
    assert boot.main()[0] == boot.SKIP_SENTINEL
    old = time.time() - boot.BUILD_LOCK_STALE_SEC - 10
    os.utime(_lock(state), (old, old))
    assert boot.main()[0] == boot.BUILT


BUILDER = """
import subprocess, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import ensure_agent_sdk as boot
assert boot._take_build_lock(Path(sys.argv[2]))
if sys.argv[3] == "child":
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **boot._build_fds())
print("ready", flush=True)
time.sleep(60)
"""


def _builder(state, child=""):
    p = subprocess.Popen(
        [sys.executable, "-c", BUILDER, str(Path(boot.__file__).parent), str(_lock(state)), child],
        stdout=subprocess.PIPE, text=True, start_new_session=True)
    assert p.stdout.readline().strip() == "ready"
    return p


def _end(p):
    os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    p.stdout.close()


@posix_locks
def test_killed_build_does_not_hold_off_the_next(state, builds):
    p = _builder(state)
    try:
        assert boot.main()[0] == boot.SKIP_SENTINEL and builds == []
    finally:
        _end(p)
    assert boot.main()[0] == boot.BUILT


@posix_locks
def test_pip_that_outlives_its_build_still_holds_it(state, builds):
    p = _builder(state, "child")
    try:
        p.kill()
        p.wait()
        assert boot.main()[0] == boot.SKIP_SENTINEL and builds == []
    finally:
        _end(p)
    deadline = time.time() + 10
    while boot.main()[0] != boot.BUILT:
        assert time.time() < deadline
        time.sleep(0.1)


@posix_locks
def test_running_build_is_left_alone_however_old(state, builds):
    p = _builder(state)
    try:
        old = time.time() - boot.BUILD_LOCK_STALE_SEC - 10
        os.utime(_lock(state), (old, old))
        assert boot.main()[0] == boot.SKIP_SENTINEL and builds == []
    finally:
        _end(p)


@posix_locks
def test_lock_of_another_machine_goes_by_its_age(state, builds):
    """A home folder on a network can keep locks to each machine."""
    _lock(state).write_text("some-other-machine\n")
    assert boot.main()[0] == boot.SKIP_SENTINEL
    old = time.time() - boot.BUILD_LOCK_STALE_SEC - 10
    os.utime(_lock(state), (old, old))
    assert boot.main()[0] == boot.BUILT


@posix_locks
def test_link_in_place_of_the_lock_is_not_followed(state, builds, tmp_path):
    other = tmp_path / "other"
    other.write_text("mine")
    _lock(state).symlink_to(other)
    assert boot.main()[0] == boot.SKIP_SENTINEL
    assert other.read_text() == "mine"
