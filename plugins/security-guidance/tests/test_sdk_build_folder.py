# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0
"""The folder the Agent SDK build's programs start in."""
import os
import stat

import pytest

import ensure_agent_sdk as boot

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX only")


def test_no_folder_the_user_can_write_is_searched():
    assert boot._spawn_cwd() == "/"


def test_a_session_in_the_root_folder_does_not_lend_its_files(tmp_path, monkeypatch):
    # `python -m venv` there would run the repository's venv.py.
    monkeypatch.setattr(boot, "_resolve_state_dir", lambda: str(tmp_path / "state"))
    monkeypatch.chdir("/")
    assert boot._spawn_cwd() == str(tmp_path / "state")


def test_nor_does_one_that_moved_into_a_subfolder(tmp_path, monkeypatch):
    monkeypatch.setattr(boot, "_resolve_state_dir", lambda: str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "/")
    assert boot._spawn_cwd() == str(tmp_path / "state")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    assert boot._spawn_cwd() == "/"
    # Started in a subfolder of a repository that is the root folder.
    there = os.path.lexists
    monkeypatch.setattr(boot.os.path, "lexists", lambda p: p == "/.git" or there(p))
    assert boot._spawn_cwd() == str(tmp_path / "state")


@pytest.mark.parametrize("in_root", [False, True])
def test_a_toolchain_file_above_the_build_is_not_used(tmp_path, monkeypatch, in_root):
    """A stand-in for rustup: it starts the toolchain that a rust-toolchain
    file here or above names, unless RUSTUP_TOOLCHAIN does."""
    ran = tmp_path / "ran"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rustc = bin_dir / "rustc"
    rustc.write_text("""#!/bin/sh
echo asked >> "%s.asked"
[ -z "$RUSTUP_TOOLCHAIN" ] || exit 1
d=$PWD
while [ "$d" != / ]; do
    if [ -e "$d/rust-toolchain.toml" ]; then echo "$PWD" >> "%s"; fi
    d=$(dirname "$d")
done
echo "rustc 1.80.0 (x)"
""" % (ran, ran))
    rustc.chmod(rustc.stat().st_mode | stat.S_IXUSR)
    home = tmp_path / "home"
    state = home / ".claude" / "plugins" / "data" / "x"
    state.mkdir(parents=True)
    (home / ".claude" / "rust-toolchain.toml").write_text("")
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("PIP_INDEX_URL", "http://127.0.0.1:9/simple")
    monkeypatch.setenv("PIP_RETRIES", "0")
    monkeypatch.delenv("RUSTUP_TOOLCHAIN", raising=False)
    monkeypatch.setattr(boot, "_resolve_state_dir", lambda: str(state))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    monkeypatch.setattr(boot, "llm_reviews_switched_off", lambda: False)
    if in_root:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", "/")
    outcome, _, _ = boot._bootstrap()
    if not (tmp_path / "ran.asked").exists():
        pytest.skip("this pip does not ask for rustc")
    assert outcome == boot.BUILD_FAILED
    assert not ran.exists(), ran.read_text()
