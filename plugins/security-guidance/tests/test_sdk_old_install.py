# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The SDK install that a version before 2.0.24 left in the state dir is
deleted once the one in the plugin's data folder has been there for a while,
and nothing else is."""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from conftest import HOOKS_DIR
import ensure_agent_sdk as boot
from test_sdk_bootstrap_switches import SWITCHES, _install

DAY = 24 * 3600
NAMES = ["agent-sdk-venv", "agent-sdk-libs"]


def _age(path, days):
    then = time.time() - days * DAY
    os.utime(path, (then, then))


def _site(root, name):
    return (root / name / "Lib" / "site-packages" if name == "agent-sdk-venv" and os.name == "nt"
            else root / name / "lib" / "python3.12" / "site-packages" if name == "agent-sdk-venv"
            else root / name)


def _put(root, name, days):
    _install(_site(root, name))
    _age(root / name, days)
    return root / name


def _link(target, link):
    """A link to a folder; on Windows a junction, which needs no rights."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    """(state dir with other files in it, data folder)."""
    for name in SWITCHES + ("SECURITY_WARNINGS_STATE_DIR",):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    monkeypatch.setattr(boot, "_probe_undecided", False)
    state, data = tmp_path / "cfg" / "security", tmp_path / "data"
    state.mkdir(parents=True)
    data.mkdir()
    (state / "log.txt").write_text("log")
    (state / "other").mkdir()
    return state, data


def _names(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.mark.parametrize("new", NAMES)
@pytest.mark.parametrize("old", NAMES)
def test_old_install_is_deleted(dirs, old, new):
    state, data = dirs
    _put(state, old, 100)
    _put(data, new, 15)
    outcome, _, _ = boot.main()
    assert outcome == (boot.NOOP_VENV if new == "agent-sdk-venv" else boot.NOOP_TARGET)
    assert boot._remove_old_install(outcome) == 1
    assert _names(state) == ["log.txt", "other"]
    assert (_site(data, new) / "claude_agent_sdk" / "__init__.py").is_file()
    assert boot._remove_old_install(outcome) == 0


def test_both_old_folders_go(dirs):
    state, data = dirs
    for name in NAMES:
        _put(state, name, 100)
    _put(data, "agent-sdk-libs", 15)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 1
    assert _names(state) == ["log.txt", "other"]


@pytest.mark.parametrize("old_days, new_days", [
    (100, 13),  # the new one is too young
    (3, 15),    # an older version of the plugin has made it anew
])
def test_old_install_stays(dirs, old_days, new_days):
    state, data = dirs
    _put(state, "agent-sdk-venv", old_days)
    _put(data, "agent-sdk-libs", new_days)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (state / "agent-sdk-venv").is_dir()


@pytest.mark.parametrize("outcome", [
    boot.NOOP_SYSTEM, boot.BUILT, boot.BUILT_TARGET, boot.BUILD_FAILED, boot.SKIP_SENTINEL,
    boot.HOOK_PY_INCOMPATIBLE, boot.SKIP_COOLDOWN, boot.SKIP_REVIEWS_OFF])
def test_only_after_the_new_install_was_found_working(dirs, outcome):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)
    assert boot._remove_old_install(outcome) == 0
    assert (state / "agent-sdk-venv").is_dir()


def test_not_when_the_hooks_cannot_import_the_new_one(dirs):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    new = _put(data, "agent-sdk-libs", 15)
    (new / "claude_agent_sdk" / "__init__.py").write_text("raise ImportError\n")
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (state / "agent-sdk-venv").is_dir()


def test_not_when_the_import_check_ran_out_of_time(dirs, monkeypatch):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)

    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 10)
    monkeypatch.setattr(boot.subprocess, "run", slow)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (state / "agent-sdk-venv").is_dir()


def test_not_while_an_older_version_builds_there(dirs):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)
    (state / "agent-sdk-venv.building").touch()
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (state / "agent-sdk-venv").is_dir()


@pytest.mark.parametrize("named", [True, False])
def test_not_where_the_state_dir_is_the_one_in_use(dirs, monkeypatch, named):
    state, _ = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(state, "agent-sdk-libs", 15)
    if named:
        monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(state))
    else:
        monkeypatch.delenv("CLAUDE_PLUGIN_DATA")  # Claude Code before 2.1.78
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (state / "agent-sdk-venv").is_dir()


@pytest.mark.parametrize("name", NAMES + list(boot._OLD_INSTALLS.values()))
def test_links_are_left_alone(dirs, tmp_path, name):
    state, data = dirs
    mine = _put(tmp_path, "agent-sdk-libs", 100)
    _link(mine, state / name)
    _put(data, "agent-sdk-libs", 15)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (mine / "claude_agent_sdk" / "__init__.py").is_file()
    assert os.path.lexists(state / name)


def test_what_a_link_in_the_old_install_leads_to_stays(dirs, tmp_path):
    state, data = dirs
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "file").write_text("x")
    old = _put(state, "agent-sdk-venv", 100)
    _link(mine, old / "link")
    _age(old, 100)
    _put(data, "agent-sdk-libs", 15)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 1
    assert not old.exists()
    assert (mine / "file").read_text() == "x"


def test_linked_state_dir_is_left_alone(dirs, tmp_path):
    state, data = dirs
    real = tmp_path / "real"
    state.rename(real)
    _link(real, state)
    _put(real, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (real / "agent-sdk-venv").is_dir()


def test_rest_of_a_stopped_delete_goes_next_time(dirs):
    state, data = dirs
    left = state / "old-sdk-venv" / "lib"
    left.mkdir(parents=True)
    (left / "file").write_text("x")
    _put(data, "agent-sdk-libs", 1)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 1
    assert _names(state) == ["log.txt", "other"]


def test_install_that_cannot_be_renamed_stays_whole(dirs, monkeypatch):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)

    def in_use(*args):
        raise PermissionError
    monkeypatch.setattr(boot.os, "rename", in_use)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 2
    assert (_site(state, "agent-sdk-venv") / "claude_agent_sdk" / "__init__.py").is_file()


@pytest.mark.skipif(os.name != "nt", reason="elsewhere a folder in use can be renamed")
def test_install_in_use_stays_whole_on_windows(dirs):
    state, data = dirs
    old = _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)
    init = _site(state, "agent-sdk-venv") / "claude_agent_sdk" / "__init__.py"
    with open(init, "rb"):
        assert boot._remove_old_install(boot.NOOP_TARGET) == 2
        assert old.is_dir() and init.is_file()
    assert boot._remove_old_install(boot.NOOP_TARGET) == 1
    assert _names(state) == ["log.txt", "other"]


def test_install_that_another_session_deletes_first_is_no_failure(dirs, monkeypatch):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)

    def gone(old, new):
        shutil.rmtree(old)
        raise FileNotFoundError
    monkeypatch.setattr(boot.os, "rename", gone)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 1


def test_not_when_an_older_version_begins_to_build_during_the_check(dirs, monkeypatch):
    state, data = dirs
    old = _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)

    def check(folder):
        (state / "agent-sdk-venv.building").touch()
        return True
    monkeypatch.setattr(boot, "_importable_from", check)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert old.is_dir()
    assert (state / "agent-sdk-venv.building").exists()


def test_not_when_the_old_one_was_made_anew_during_the_check(dirs, monkeypatch):
    state, data = dirs
    old = _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)
    monkeypatch.setattr(boot, "_importable_from", lambda d: _age(old, 0) or True)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert _names(state) == ["agent-sdk-venv", "log.txt", "other"]


def test_not_when_reviews_take_the_new_one_for_unfinished(dirs):
    """It imports, but pip was stopped before it wrote the metadata. Reviews
    that need the SDK still use the old install then."""
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _install(data / "agent-sdk-libs", finished=False)
    (data / "agent-sdk-libs" / "claude_agent_sdk" / "__init__.py").touch()
    _age(data / "agent-sdk-libs", 15)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert (state / "agent-sdk-venv").is_dir()


def test_not_when_the_new_one_is_a_link_to_the_old(dirs):
    state, data = dirs
    old = _put(state, "agent-sdk-libs", 100)
    _link(old, data / "agent-sdk-libs")
    assert boot._remove_old_install(boot.NOOP_TARGET) == 0
    assert old.is_dir()


@pytest.mark.parametrize("ready", [True, False])
def test_other_copies_of_the_plugin_must_have_theirs(dirs, monkeypatch, ready):
    state, data = dirs
    mine, other = data / "security-guidance-a", data / "security-guidance-b"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(mine))
    _put(state, "agent-sdk-venv", 100)
    _put(mine, "agent-sdk-libs", 15)
    other.mkdir()
    if ready:
        _put(other, "agent-sdk-venv", 1)
    assert boot._remove_old_install(boot.NOOP_TARGET) == (1 if ready else 0)
    assert (state / "agent-sdk-venv").exists() is not ready


def test_error_in_the_delete_does_not_stop_the_hook(dirs, monkeypatch):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)

    def fail(path):
        raise RecursionError
    monkeypatch.setattr(boot, "_delete_folder", fail)
    assert boot._remove_old_install(boot.NOOP_TARGET) == 2


def test_new_names_are_not_longer():
    assert all(len(new) <= len(old) for old, new in boot._OLD_INSTALLS.items())


def test_session_start_deletes_and_reports_it(dirs):
    state, data = dirs
    _put(state, "agent-sdk-venv", 100)
    _put(data, "agent-sdk-libs", 15)
    # -S: without the SDK that the Python running the tests may have.
    r = subprocess.run([sys.executable, "-S", str(HOOKS_DIR / "ensure_agent_sdk.py")],
                       input="{}", capture_output=True, text=True, timeout=60, cwd=str(data))
    metrics = json.loads(r.stdout.splitlines()[-1])["metrics"]
    assert metrics["sdk_bootstrap"] == boot.NOOP_TARGET, r.stderr
    assert metrics["sdk_old_removed"] == 1
    assert _names(state) == ["log.txt", "other"]
