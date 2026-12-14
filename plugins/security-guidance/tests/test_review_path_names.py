# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The end-of-turn review's diff takes each path as a file name."""
import ntpath
import os
import tempfile

import pytest

from conftest import GIT_ENV, VULN_PY, make_repo

import diffstate
import gitutil
from test_stop_review_paths import GIT_CMD_CHARS, _refuse_long_commands

SETTINGS = ["GIT_GLOB_PATHSPECS", "GIT_ICASE_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_LITERAL_PATHSPECS"]


@pytest.fixture(autouse=True)
def git_env(tmp_path, monkeypatch):
    d = tmp_path / "tmproot"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    for k in SETTINGS:
        monkeypatch.delenv(k, raising=False)


def _names(diff):
    assert diff is not None
    return {name for name, _ in gitutil.parse_diff_into_files(diff)}


def _diff_files(repo):
    paths, base, root, untracked, _ = diffstate.compute_v2_review_set(str(repo), None, None, {})
    return _names(gitutil.get_git_diff(root, base, paths=paths, untracked_paths=untracked))


def _edit(repo, *names):
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(VULN_PY)


@pytest.mark.parametrize("name, other", [("[uv].py", "u.py"), ("[id]/p.py", "i/p.py")])
def test_a_name_with_brackets_is_one_file(tmp_path, name, other):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n", other: "x = 1\n"})
    _edit(repo, name, other)
    diff = gitutil.get_git_diff(str(repo), "HEAD", paths=[str(repo / name)], untracked_paths=[name])
    assert _names(diff) == {name}


def test_a_diff_of_tracked_files_alone(tmp_path):
    repo = make_repo(tmp_path / "repo", {"[uv].py": "x = 1\n", "u.py": "x = 1\n"})
    _edit(repo, "[uv].py", "u.py")
    diff = gitutil.get_git_diff(str(repo), "HEAD", paths=[str(repo / "[uv].py")], untracked_paths=[])
    assert _names(diff) == {"[uv].py"}


@pytest.mark.parametrize("setting", SETTINGS)
def test_with_a_pathspec_setting_of_the_users_own(tmp_path, monkeypatch, setting):
    repo = make_repo(tmp_path / "repo", {"sub/app.py": "x = 1\n"})
    _edit(repo, "[ab].py", "sub/app.py", "sub/new.py")
    monkeypatch.setenv(setting, "1")
    assert _diff_files(repo) == {"[ab].py", "sub/app.py", "sub/new.py"}


def test_in_every_command_when_the_paths_need_more_than_one(tmp_path, monkeypatch):
    names = {f"t{i}.py" for i in range(8)}
    repo = make_repo(tmp_path / "repo", {n: "x = 1\n" for n in [*names, "u.py"]})
    _edit(repo, "[uv].py", "u.py", *names)
    monkeypatch.setattr(gitutil, "_MAX_PATH_ARGS_BYTES", 60)
    ran = _refuse_long_commands(monkeypatch, GIT_CMD_CHARS + 150, OSError(7, "Argument list too long"))
    diff = gitutil.get_git_diff(str(repo), "HEAD", untracked_paths=["[uv].py"],
                                paths=[str(repo / n) for n in ["[uv].py", *sorted(names)]])
    assert _names(diff) == {"[uv].py", *names}
    assert ran


INSIDE = ["..guard.py", "...guard.py", "..folder/code.py", ".hidden.py", "plain.py", "sub/..guard.py"]


@pytest.mark.parametrize("new", [True, False], ids=["new", "tracked"])
@pytest.mark.parametrize("name", INSIDE)
def test_a_path_inside_is_in_the_diff(tmp_path, name, new):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n", **({} if new else {name: "x = 1\n"})})
    _edit(repo, name, "app.py")
    assert _diff_files(repo) == {name, "app.py"}


@pytest.mark.parametrize("name", ["..", "../x.py", "../..x.py", "../../x.py", "../repo2/x.py"])
def test_a_path_outside_is_dropped(tmp_path, name):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    assert gitutil._diff_pathspec(str(repo), [os.path.join(str(repo), name)]) == []


@pytest.mark.parametrize("path, kept", [
    (r"C:\w\repo\..guard.py", True), (r"C:\w\repo\..dir\x.py", True),
    (r"C:\w\x.py", False), (r"C:\w\..x.py", False), (r"C:\w", False), (r"D:\x.py", False),
])
def test_windows_separators(monkeypatch, path, kept):
    class NtOs:
        pardir, sep = ntpath.pardir, ntpath.sep

        class path:
            relpath = staticmethod(ntpath.relpath)
            realpath = staticmethod(lambda p: p)
    monkeypatch.setattr(gitutil, "os", NtOs)
    assert bool(gitutil._diff_pathspec(r"C:\w\repo", [path])) is kept
