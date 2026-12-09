# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The reviewed record and the in-flight claims in a SHA-256 repository.

They used to know 40-digit ids only, so there a push reviewed every commit
again that its commit review had already covered.
"""
import os
import subprocess
import time

import pytest

import diffstate
import gitutil
import reporesolve
import security_reminder_hook as hook


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t",
                           "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, capture_output=True, text=True)


@pytest.fixture(params=["sha1", "sha256"])
def repo(request, tmp_path):
    d = tmp_path / "repo"
    d.mkdir()
    if _git(d, "init", "-q", "--object-format=" + request.param).returncode:
        pytest.skip("this git has no --object-format")
    (d / "a.py").write_text("x = 1\n")
    _git(d, "add", "a.py")
    _git(d, "commit", "-qm", "one")
    sha = _git(d, "rev-parse", "HEAD").stdout.strip()
    assert len(sha) == {"sha1": 40, "sha256": 64}[request.param]
    return str(d), sha


def test_reviewed_commit_is_remembered(repo):
    d, sha = repo
    diffstate._append_reviewed_shas(d, diffstate._full_shas(d, [sha[:9]]))
    assert diffstate._load_reviewed_shas(d) == {sha}


def test_record_keeps_out_what_is_no_commit_id(repo):
    d, sha = repo
    diffstate._append_reviewed_shas(
        d, [sha, sha[:-1], sha + "0", "--output=x", sha.upper(), sha[:39] + "١"])
    assert diffstate._load_reviewed_shas(d) == {sha}


def test_commit_under_review_is_claimed(repo):
    d, sha = repo
    diffstate._mark_inflight(d, [sha])
    assert any(os.path.basename(p).endswith(sha) for p in diffstate._inflight_held)


def test_commit_of_the_turn_is_counted(repo):
    d, sha = repo
    now = time.time()
    assert gitutil.turn_commit_shas(d, now - 60, now + 60) == [sha]


def test_full_ids_in_git_output(repo):
    """With core.abbrev at its longest, git prints whole ids."""
    _, sha = repo
    assert hook._COMMIT_SHA_RE.findall("[main %s] one\n" % sha) == [sha]
    m = hook._PUSH_RANGE_RE.search("   %s..%s  main -> main\n" % (sha, sha))
    assert m and m.group(1) == sha and m.group(2) == sha
    assert reporesolve._SHA_RE.match(sha)
