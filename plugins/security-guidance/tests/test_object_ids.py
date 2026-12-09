# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The hooks take commits from the reflog and from the state file by their
full object id."""
import pytest

from conftest import (
    VULN_PY, commit_file, git, make_repo, metrics_of, run_hook, stop_payload,
    ups_payload,
)

import diffstate
import gitutil
import security_reminder_hook as hook


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "ws" / "repo", {"app.py": "print('hi')\n"})


@pytest.mark.parametrize("value,ok", [
    ("a" * 40, True), ("0123456789abcdef" * 4, True),
    ("a" * 39, False), ("a" * 41, False), ("A" * 40, False), ("a" * 40 + "\n", False),
    ("HEAD", False), ("", False), (None, False), (7, False)])
def test_is_object_id(value, ok):
    assert gitutil.is_object_id(value) is ok


def test_amended_commit_is_found(repo):
    commit_file(repo, "a.py", "x = 1\n", "first: a | b")
    was = git(repo, "rev-parse", "HEAD").strip()
    (repo / "b.py").write_text("y = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "--amend", "--no-edit")
    assert hook._resolve_amend_pre_sha(str(repo)) == was


def test_recent_commits_are_found(repo):
    first, _ = commit_file(repo, "a.py", "x = 1\n", "first | one")
    second, _ = commit_file(repo, "b.py", "y = 1\n", "second")
    fresh, stale = gitutil._git_reflog_recent_commits(str(repo))
    assert fresh[:2] == [second, first] and stale == 0


@pytest.mark.parametrize("stored,loaded", [("a" * 40, "a" * 40), ("b" * 64, "b" * 64), ("HEAD", None), (7, None)])
def test_stored_id(monkeypatch, stored, loaded):
    monkeypatch.setattr(diffstate, "with_locked_state", lambda _sid, f: f({"baseline_sha": stored}))
    assert diffstate.load_baseline_sha("s") == loaded


def test_stop_review_of_an_ordinary_turn(hook_env, repo):
    run_hook(ups_payload(repo), hook_env)
    (repo / "app.py").write_text(VULN_PY)
    assert metrics_of(run_hook(stop_payload(repo), hook_env)[1])["files_reviewed"] == 1


def test_ordinary_revisions_work(repo):
    head = git(repo, "rev-parse", "HEAD").strip()
    (repo / "app.py").write_text(VULN_PY)
    for rev in ("HEAD", head, "main"):
        assert gitutil._git_name_only(str(repo), rev) == {"app.py"}
        assert "app.py" in gitutil.get_git_diff(str(repo), rev)
        assert gitutil._is_ancestor(str(repo), rev, "HEAD")
