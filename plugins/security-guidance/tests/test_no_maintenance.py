# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The hooks' git runs no automatic maintenance, whatever the repository's
own settings say."""
import json
import os
import subprocess

import pytest

import gitutil


def git(cwd, *args, env=None, cmd=("git",)):
    return subprocess.run([*cmd, *args], cwd=cwd, env=env, capture_output=True,
                          text=True, check=True, timeout=60).stdout


def commit(repo, name):
    (repo / f"{name}.txt").write_text(name)
    git(repo, "add", f"{name}.txt")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.test",
        "-c", "commit.gpgsign=false", "commit", "-qm", name)


@pytest.fixture
def clone(tmp_path):
    origin = tmp_path / "origin"
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    commit(origin, "one")
    copy = tmp_path / "copy"
    git(tmp_path, "clone", "-q", str(origin), str(copy))
    commit(origin, "two")
    git(copy, "config", "gc.auto", "1")
    git(copy, "config", "maintenance.auto", "true")
    git(copy, "config", "fetch.writeCommitGraph", "true")
    return copy


def hooks_env():
    return {**os.environ, **gitutil.git_config_env(gitutil.SAFE_GIT_CONFIG), **gitutil.SAFE_GIT_ENV}


SETTINGS = [("gc.auto", "0"), ("maintenance.auto", "false"), ("fetch.writeCommitGraph", "false")]


@pytest.mark.parametrize("key, value", SETTINGS)
def test_the_environment_wins_over_the_repository(clone, key, value):
    assert git(clone, "config", "--get", key, env=hooks_env()).strip() == value


@pytest.mark.parametrize("key, value", SETTINGS)
def test_the_command_line_wins_over_the_repository(clone, key, value):
    # Also for git that does not read the environment's settings (before 2.31).
    assert git(clone, "config", "--get", key, cmd=gitutil.GIT_CMD).strip() == value


def test_a_fetch_starts_no_maintenance_and_writes_no_commit_graph(clone, tmp_path):
    def fetch(cmd, env, name):
        trace = tmp_path / name
        git(clone, "fetch", "-q", env={**env, "GIT_TRACE2_EVENT": str(trace)}, cmd=cmd)
        events = [json.loads(line) for line in trace.read_text().splitlines()]
        started = [e["argv"] for e in events if e.get("event") == "child_start"]
        info = clone / ".git" / "objects" / "info"
        return (any("maintenance" in a or "gc" in a for a in started),
                (info / "commit-graph").exists() or (info / "commit-graphs").exists())

    assert fetch(gitutil.GIT_CMD, hooks_env(), "hooks") == (False, False)
    # The same repository with its own settings in force.
    git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    assert fetch(("git",), dict(os.environ), "plain") == (True, True)
