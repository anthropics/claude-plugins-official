# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The Agent SDK is installed in, and loaded from, the plugin's data folder."""
import importlib
import os
import stat
import subprocess
import sys
import time

import pytest

from conftest import HOOKS_DIR
import _base
import ensure_agent_sdk as boot
import llm
import security_reminder_hook as hook
from test_sdk_bootstrap_switches import SWITCHES, _install

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX links and modes")


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    """(state dir, data folder), neither of them there yet."""
    for name in SWITCHES + ("SECURITY_WARNINGS_STATE_DIR",):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    return tmp_path / "cfg" / "security", tmp_path / "data"


@pytest.fixture
def builds(monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append(([str(c) for c in cmd], kwargs))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(boot.subprocess, "run", run)
    return calls


def test_data_folder_is_used_where_there_is_one(dirs):
    assert _base.agent_sdk_dir() == str(dirs[1])


@pytest.mark.parametrize("value", ["", "  ", "relative/folder"])
def test_state_dir_without_a_usable_data_folder(dirs, monkeypatch, value):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", value)
    assert _base.agent_sdk_dir() == str(dirs[0])
    monkeypatch.delenv("CLAUDE_PLUGIN_DATA")
    assert _base.agent_sdk_dir() == str(dirs[0])


def test_named_state_dir_comes_first(dirs, monkeypatch, tmp_path):
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(tmp_path / "named"))
    assert _base.agent_sdk_dir() == str(tmp_path / "named")


def test_build_stays_out_of_the_state_dir(dirs, builds):
    state, data = dirs
    assert boot.main()[0] == boot.BUILT
    assert builds[0][0][-1] == str(data / "agent-sdk-venv")
    assert all(kw["cwd"] == (str(data) if os.name == "nt" else "/") for _, kw in builds)
    assert not state.exists()


def test_old_pip_leftovers_in_the_state_dir_are_removed(dirs, builds):
    left = dirs[0] / "pip-tmp" / "tmpabc"
    left.mkdir(parents=True)
    old = time.time() - boot._PIP_TEMP_STALE_SEC - 10
    os.utime(left, (old, old))
    boot.main()
    assert not left.exists()


def test_install_in_the_state_dir_is_not_counted(dirs, builds, monkeypatch):
    state, data = dirs
    _install(state / "agent-sdk-libs")
    assert not _base.agent_sdk_installed(_base.agent_sdk_dir())
    assert boot.main()[0] == boot.BUILT
    _install(data / "agent-sdk-libs")
    assert _base.agent_sdk_installed(_base.agent_sdk_dir())


def test_reviewer_loads_the_sdk_from_the_data_folder_only(dirs, tmp_path):
    state, data = dirs
    for root, name in ((state, "old"), (data, "new")):
        _install(root / "agent-sdk-libs")
        (root / "agent-sdk-libs" / "where.py").write_text(f"print({name!r})\n")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import llm; "
            "llm._inject_agent_sdk_venv_into_syspath(llm.agent_sdk_dir()); import where")
    r = subprocess.run([sys.executable, "-c", code, str(HOOKS_DIR)], capture_output=True, text=True)
    assert r.stdout.strip() == "new", r.stderr
    assert not any(str(state) in p for p in sys.path)


@pytest.mark.parametrize("new_is_ready", [False, True])
def test_reviews_that_need_the_sdk_use_the_old_install_until_then(dirs, monkeypatch, new_is_ready):
    state, data = dirs
    _install(state / "agent-sdk-libs")
    _install(data / "agent-sdk-libs", finished=new_is_ready)
    asked = []
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)  # not importable
    monkeypatch.setattr(llm, "_inject_agent_sdk_venv_into_syspath", asked.append)
    assert llm._call_claude_via_sdk("x", {}) is None
    assert asked == [str(data if new_is_ready else state)]


def test_agentic_review_never_uses_the_old_install(dirs, monkeypatch, tmp_path):
    state, data = dirs
    _install(state / "agent-sdk-libs")
    asked = []
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)
    monkeypatch.setattr(llm, "_inject_agent_sdk_venv_into_syspath",
                        lambda d: asked.append(d) or False)
    llm.agentic_review(str(tmp_path), [("a.py", "+x")], ["a.py"])
    assert asked == [str(data)]


def test_rescue_looks_in_the_data_folder(dirs, monkeypatch):
    state, data = dirs
    spawns = []
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(hook, "_SDK_BOOTSTRAP_THROTTLE", str(data / ".sdk_bootstrap_spawned"))
    monkeypatch.setattr(hook.subprocess, "Popen", lambda cmd, **kw: spawns.append(cmd))
    _install(state / "agent-sdk-libs")
    hook._maybe_bootstrap_agent_sdk_async()
    assert len(spawns) == 1
    (data / ".sdk_bootstrap_spawned").unlink()
    _install(data / "agent-sdk-libs")
    hook._maybe_bootstrap_agent_sdk_async()
    assert len(spawns) == 1


@posix
def test_data_folder_is_the_users_alone(dirs):
    _, data = dirs
    data.mkdir()
    data.chmod(0o775)
    _base.make_state_dir(str(data))
    assert stat.S_IMODE(data.stat().st_mode) == 0o700


def _log_once(env):
    code = "import sys; sys.path.insert(0, sys.argv[1]); import _base; _base.debug_log('hello')"
    subprocess.run([sys.executable, "-c", code, str(HOOKS_DIR)], check=True,
                   env={**os.environ, **env})


@posix
def test_log_is_not_written_through_a_link(dirs, tmp_path):
    state, _ = dirs
    state.mkdir(parents=True)
    other = tmp_path / "other"
    other.write_text("mine\n")
    (state / "log.txt").symlink_to(other)
    _log_once({})
    assert other.read_text() == "mine\n"
    (state / "log.txt").unlink()
    _log_once({})
    assert "hello" in (state / "log.txt").read_text()


@posix
def test_log_the_user_named_may_be_a_link(dirs, tmp_path):
    other = tmp_path / "other"
    other.write_text("")
    (tmp_path / "named.txt").symlink_to(other)
    _log_once({"SECURITY_GUIDANCE_DEBUG_LOG": str(tmp_path / "named.txt")})
    assert "hello" in other.read_text()
