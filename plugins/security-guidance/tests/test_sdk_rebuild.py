# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A rebuild takes the place of a complete install only once it is finished.

It used to start by deleting the install, so a rebuild that failed, or that
was stopped because a print run ended, left nothing. See #7343.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import ensure_agent_sdk as boot
from test_sdk_bootstrap_switches import SWITCHES

pytestmark = pytest.mark.skipif(sys.version_info < (3, 10),
                                reason="bootstrap stops before the install")

SITE = Path("Lib/site-packages" if os.name == "nt" else
            f"lib/python{sys.version_info[0]}.{sys.version_info[1]}/site-packages")


def _put(venv, text, finished=True):
    pkg = venv / SITE / "claude_agent_sdk"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(text)
    if finished:
        (venv / SITE / "claude_agent_sdk-1.0.0.dist-info").mkdir()


def _text(state, name="agent-sdk-venv"):
    f = state / name / SITE / "claude_agent_sdk" / "__init__.py"
    return f.read_text() if f.exists() else None


OLD, NEW = "raise ImportError('broken')\n", "# new\n"


class Build:
    """Stands in for `python -m venv --clear` and `pip install`; the import
    checks run. `pip` is called in place of the install."""

    def __init__(self, state):
        self.state, self.folders = state, []
        self.pip = lambda cmd: _put(self.folder, NEW)
        self.real = subprocess.run

    @property
    def folder(self):
        return self.folders[-1]

    @property
    def at(self):
        return [f.name for f in self.folders]

    def run(self, cmd, **kwargs):
        cmd = [str(c) for c in cmd]
        if cmd[1:3] == ["-m", "venv"]:
            import shutil
            self.folders.append(Path(cmd[-1]))
            shutil.rmtree(self.folder / "lib", ignore_errors=True)
            shutil.rmtree(self.folder / "Lib", ignore_errors=True)
            (self.folder / SITE).mkdir(parents=True)
        elif cmd[1:4] == ["-m", "pip", "install"]:
            assert self.folder in Path(cmd[0]).parents or "--target" in cmd
            self.pip(cmd)
        else:
            return self.real(cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")


@pytest.fixture
def build(tmp_path, monkeypatch):
    for name in SWITCHES + ("PYTHONPATH",):
        monkeypatch.delenv(name, raising=False)
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(state))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    b = Build(state)
    monkeypatch.setattr(boot.subprocess, "run", b.run)
    return b


def _names(state):
    return sorted(p.name for p in state.iterdir() if p.name != "pip-tmp")


def test_rebuild_takes_the_place_of_the_install(build):
    _put(build.state / "agent-sdk-venv", OLD)
    assert boot.main()[0] == boot.BUILT
    assert build.at == ["new-sdk-0"]
    assert _text(build.state) == NEW
    assert _names(build.state) == ["agent-sdk-venv"]


def test_install_is_there_while_the_rebuild_runs(build):
    _put(build.state / "agent-sdk-venv", OLD)
    seen = []

    def pip(cmd):
        seen.append(_text(build.state))
        _put(build.folder, NEW)
    build.pip = pip
    boot.main()
    assert seen == [OLD]


@pytest.mark.parametrize("error", [
    subprocess.CalledProcessError(1, "pip", b"", b"connection refused"),
    subprocess.CalledProcessError(-9, "pip", b"", b""),
    subprocess.TimeoutExpired("pip", 1),
    OSError(28, "no space left"),
])
def test_failed_rebuild_keeps_the_install(build, error):
    _put(build.state / "agent-sdk-venv", OLD)

    def pip(cmd):
        raise error
    build.pip = pip
    assert boot.main()[0] == boot.BUILD_FAILED
    assert _text(build.state) == OLD
    assert not (build.state / "new-sdk-0").exists()


def test_stopped_rebuild_keeps_the_install_and_is_cleared_away(build):
    _put(build.state / "agent-sdk-venv", OLD)
    _put(build.state / "new-sdk-0", "# half\n", finished=False)
    (build.state / "new-sdk-0" / "left").touch()
    assert boot.main()[0] == boot.BUILT
    assert _text(build.state) == NEW
    assert not (build.state / "agent-sdk-venv" / "left").exists()
    assert _names(build.state) == ["agent-sdk-venv"]


@pytest.mark.parametrize("running", [False, True])
def test_working_install_clears_a_stopped_rebuild_away(build, running):
    _put(build.state / "agent-sdk-venv", "")
    new = build.state / "new-sdk-0"
    _put(new, "# half\n", finished=False)
    if running:
        (build.state / "agent-sdk-venv.building").touch()
    assert boot.main()[0] == (boot.SKIP_SENTINEL if running else boot.NOOP_VENV)
    assert new.exists() is running and build.folders == []


def test_stopped_rebuild_goes_also_with_the_reviews_off(build, monkeypatch):
    _put(build.state / "new-sdk-0", NEW)
    monkeypatch.setenv("SECURITY_GUIDANCE_DISABLE", "1")
    assert boot.main()[0] == boot.SKIP_REVIEWS_OFF
    assert _names(build.state) == []


@pytest.mark.parametrize("name", ["new-sdk-0", "old-sdk-0"])
def test_only_the_folder_in_use_is_tidied(build, tmp_path, monkeypatch, name):
    """Not the state dir where the SDK is installed in the data folder."""
    data = tmp_path / "data"
    _put(data / "agent-sdk-venv", "")
    _put(build.state / name, NEW)
    monkeypatch.setattr(boot, "_resolve_state_dir", lambda: str(data))
    assert boot.main()[0] == boot.NOOP_VENV
    assert _names(build.state) == [name]


@pytest.mark.parametrize("finished", [True, False])
def test_stopped_between_the_renames(build, finished):
    """The install had been moved away, the new one not yet put there."""
    _put(build.state / "old-sdk-0", "# old\n")
    if finished:
        _put(build.state / "new-sdk-0", NEW)
    assert boot.main()[0] == boot.NOOP_VENV
    assert _text(build.state) == (NEW if finished else "# old\n")
    assert _names(build.state) == ["agent-sdk-venv"]


def test_names_that_are_taken_are_left_alone(build):
    _put(build.state / "agent-sdk-venv", OLD)
    for name in ("new-sdk-0", "old-sdk-0"):  # not folders, so never deleted
        (build.state / name).write_text("mine")
    assert boot.main()[0] == boot.BUILT
    assert build.at == ["new-sdk-1"] and _text(build.state) == NEW
    assert _names(build.state) == ["agent-sdk-venv", "new-sdk-0", "old-sdk-0"]


def test_rebuild_that_cannot_be_imported_is_not_used(build):
    _put(build.state / "agent-sdk-venv", OLD)
    build.pip = lambda cmd: _put(build.folder, "raise ImportError('new')\n")
    assert boot.main() == (boot.BUILD_FAILED, "swap", "exc:RuntimeError")
    assert _text(build.state) == OLD and _names(build.state) == [
        "agent-sdk-venv", "agent-sdk-venv.failed"]


def test_installs_that_cannot_be_put_back_are_not_lost(build, monkeypatch):
    _put(build.state / "agent-sdk-venv", OLD)
    real = os.rename

    def rename(src, dst):
        if Path(dst).name == "agent-sdk-venv":
            raise PermissionError(13, "in use")
        real(src, dst)
    with monkeypatch.context() as m:
        m.setattr(boot.os, "rename", rename)
        m.setattr(boot, "_RENAME_TIMEOUT_SEC", 0)
        assert boot.main()[0] == boot.BUILD_FAILED
    assert boot.main()[0] == boot.NOOP_VENV
    assert _text(build.state) == NEW
    assert _names(build.state) == ["agent-sdk-venv"]


@pytest.mark.parametrize("there", [False, True])
def test_without_a_complete_install_the_build_is_in_place(build, there):
    if there:
        _put(build.state / "agent-sdk-venv", OLD, finished=False)
    assert boot.main()[0] == boot.BUILT
    assert build.at == ["agent-sdk-venv"] and _text(build.state) == NEW


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_linked_install_is_rebuilt_where_it_is(build, tmp_path):
    _put(tmp_path / "other-disk", OLD)
    (build.state / "agent-sdk-venv").symlink_to(tmp_path / "other-disk")
    assert boot.main()[0] == boot.BUILT
    assert (build.state / "agent-sdk-venv").is_symlink()
    assert build.at == ["agent-sdk-venv"] and _text(build.state) == NEW


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
@pytest.mark.parametrize("name", ["new-sdk-0", "old-sdk-0"])
def test_links_at_the_other_names_are_not_followed(build, tmp_path, name):
    _put(build.state / "agent-sdk-venv", OLD)
    mine = tmp_path / "mine"
    (mine / "lib").mkdir(parents=True)
    (mine / "lib" / "file").touch()
    (build.state / name).symlink_to(mine)
    assert boot.main()[0] == boot.BUILT
    assert (mine / "lib" / "file").exists() and (build.state / name).is_symlink()


@pytest.mark.parametrize("which", ["agent-sdk-venv", "new-sdk-0"])
def test_install_that_cannot_be_moved_is_kept(build, monkeypatch, which):
    """On Windows a folder with an open file in it cannot be renamed."""
    _put(build.state / "agent-sdk-venv", OLD)
    real = os.rename

    def rename(src, dst):
        if Path(src).name == which:
            raise PermissionError(13, "in use")
        real(src, dst)
    monkeypatch.setattr(boot.os, "rename", rename)
    monkeypatch.setattr(boot, "_RENAME_TIMEOUT_SEC", 0)
    outcome, phase, kind = boot.main()
    assert (outcome, phase, kind) == (boot.BUILD_FAILED, "swap", "exc:PermissionError:13")
    assert _text(build.state) == OLD
    assert not (build.state / "new-sdk-0").exists()
    assert not (build.state / "agent-sdk-venv.building").exists()


def test_rename_is_tried_again_on_windows(tmp_path, monkeypatch):
    tries = []

    def rename(src, dst):
        tries.append(src)
        if len(tries) < 3:
            raise PermissionError(13, "in use")
    with monkeypatch.context() as m:
        m.setattr(boot.os, "rename", rename)
        m.setattr(boot.os, "name", "nt")
        m.setattr(boot.time, "sleep", lambda s: None)
        boot._rename("a", "b")
    assert len(tries) == 3


def test_fallback_install_leaves_no_rebuild_behind(build, monkeypatch):
    _put(build.state / "agent-sdk-venv", OLD)

    def pip(cmd):
        raise subprocess.CalledProcessError(1, cmd, b"", b"ensurepip is not available")
    build.pip = pip
    monkeypatch.setattr(boot, "_build_via_target", lambda d: (boot.BUILT_TARGET, "", ""))

    def venv(cmd, **kwargs):
        if [str(c) for c in cmd][1:3] == ["-m", "venv"]:
            build.run(cmd, **kwargs)
            pip(cmd)
        return build.run(cmd, **kwargs)
    monkeypatch.setattr(boot.subprocess, "run", venv)
    assert boot.main()[0] == boot.BUILT_TARGET
    assert _names(build.state) == []
