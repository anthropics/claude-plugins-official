# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""When git fails at the end of a turn, the turn's edited files are kept for the
next Stop review. They used to count as no changes, and were never reviewed."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import diffstate
import gitutil
from session_state import with_locked_state
from conftest import (
    HOOK_SCRIPT, STUB_VULN, VULN_PY, commit_file, edit_payload, git, make_repo, metrics_of, run_hook, stop_payload, ups_payload,
    write_cli,
)

GIT_FAILED = 13


@pytest.fixture
def failing(tmp_path, hook_env):
    """failing(*subcommands, only=n): an environment where those fail (every one
    without any; with `only`, just the n-th such call)."""
    made = []

    def make(*subcommands, only=0):
        d = tmp_path / f"shim{len(made)}"
        made.append(d)
        d.mkdir()
        write_cli(d, "git", (
            "import os, subprocess, sys\n"
            "args = sys.argv[1:]\n"
            "while args and args[0].startswith('-'):\n"
            "    args = args[2:] if args[0] in ('-c', '-C') else args[1:]\n"
            f"hit = not {subcommands!r} or bool(args) and args[0] in {subcommands!r}\n"
            f"if hit and {only}:\n"
            f"    with open({str(d / 'calls')!r}, 'a+') as f:\n"
            "        f.write('x'); f.flush(); f.seek(0)\n"
            f"        hit = len(f.read()) == {only}\n"
            "if hit:\n"
            "    sys.stderr.write('fatal: refused\\n')\n"
            "    sys.exit(128)\n"
            f"sys.exit(subprocess.call([{shutil.which('git')!r}, *sys.argv[1:]]))\n"))
        return {**hook_env, "PATH": f"{d}{os.pathsep}{hook_env['PATH']}"}

    return make


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo", {"app.py": "print('hi')\n"})


def turn(repo, env, files=(), stop_env=None, commit=False, event="Stop"):
    """One turn that writes `files` with the edit tool; the Stop hook's metrics."""
    run_hook(ups_payload(repo), env)
    for name in files:
        if commit:
            commit_file(repo, name, VULN_PY)
        else:
            (repo / name).write_text(VULN_PY)
        run_hook(edit_payload(repo, repo / name), env)
    return metrics_of(run_hook(stop_payload(repo, event), stop_env or env)[1])


def reviewed(stub_api, *names):
    text = "".join(stub_api.bodies)
    return [n for n in names if n in text]


@pytest.mark.parametrize("what, name, commit, code", [
    (("status",), "new.py", False, 1), (("status",), "app.py", False, 1), (("status",), "new.py", True, 1),
    (("diff",), "new.py", False, 2), (("diff",), "app.py", False, 2), (("diff",), "new.py", True, 3),
    (("rev-parse",), "new.py", False, 1), (("merge-base",), "new.py", True, 3), ((), "new.py", False, 1),
    ((), "app.py", False, 1), ((), "new.py", True, 1),
])
def test_edits_are_reviewed_after_the_next_turn(repo, hook_env, failing, stub_api, what, name, commit, code):
    m = turn(repo, hook_env, [name], failing(*what), commit)
    assert (m["skip_reason"], m["git_fail"]) == (GIT_FAILED, code), m
    assert not stub_api.calls
    m = turn(repo, hook_env, ["later.py"])
    assert m["files_reviewed"] == 2, m
    assert reviewed(stub_api, name, "later.py") == [name, "later.py"]
    # And once only.
    assert turn(repo, hook_env)["skip_reason"] in (6, 9)


def test_they_are_reviewed_when_the_next_turn_changes_nothing(repo, hook_env, failing, stub_api):
    turn(repo, hook_env, ["new.py"], failing("status"))
    assert turn(repo, hook_env)["files_reviewed"] == 1
    assert reviewed(stub_api, "new.py")


@pytest.mark.parametrize("finding", [False, True])
def test_uncommitted_edits_are_reviewed_though_the_commits_cannot_be_read(
        repo, hook_env, failing, stub_api, finding):
    stub_api.vulns = [STUB_VULN] if finding else []
    run_hook(ups_payload(repo), hook_env)
    commit_file(repo, "committed.py", VULN_PY)
    (repo / "app.py").write_text(VULN_PY)
    for name in ("committed.py", "app.py"):
        run_hook(edit_payload(repo, repo / name), hook_env)
    m = metrics_of(run_hook(stop_payload(repo), failing("merge-base"))[1])
    assert m["files_reviewed"] == 1, m
    assert reviewed(stub_api, "committed.py", '"app.py', "app.py")[-1] == "app.py"
    stub_api.bodies.clear()
    stub_api.vulns = []
    assert turn(repo, hook_env)["files_reviewed"] == 2
    assert reviewed(stub_api, "committed.py")


def test_they_are_kept_three_turns_in_a_row(repo, hook_env, failing, stub_api):
    bad = failing("status")
    for i in range(4):
        assert turn(repo, hook_env, [f"f{i}.py"], bad)["skip_reason"] == GIT_FAILED
    # The fourth failure gave them up, and the count starts again.
    assert turn(repo, hook_env)["skip_reason"] in (6, 9)
    assert not stub_api.calls
    for i in range(3):
        turn(repo, hook_env, [f"g{i}.py"], bad)
    assert turn(repo, hook_env)["files_reviewed"] == 3


def test_diff_that_takes_too_long_does_not_cost_the_next_turn(repo, tmp_path, hook_env, stub_api):
    d = tmp_path / "slow"
    d.mkdir()
    write_cli(d, "git", (
        "import subprocess, sys, time\n"
        "if 'diff' in sys.argv:\n"
        "    time.sleep(2)\n"
        f"sys.exit(subprocess.call([{shutil.which('git')!r}, *sys.argv[1:]]))\n"))
    hook = tmp_path / "hook.py"  # the Stop hook with half a second for the diff
    hook.write_text(
        "import runpy, sys\n"
        f"sys.path.insert(0, {str(HOOK_SCRIPT.parent)!r})\n"
        "import gitutil\n"
        "real = gitutil._run_diff_bounded\n"
        "gitutil._run_diff_bounded = lambda cmd, timeout, *a, **k: real(cmd, 0.5, *a, **k)\n"
        f"runpy.run_path({str(HOOK_SCRIPT)!r}, run_name='__main__')\n", encoding="utf-8")
    run_hook(ups_payload(repo), hook_env)
    (repo / "big.py").write_text(VULN_PY)
    run_hook(edit_payload(repo, repo / "big.py"), hook_env)
    r = subprocess.run([sys.executable, str(hook)], input=json.dumps(stop_payload(repo)),
                       capture_output=True, text=True, timeout=120,
                       env={**hook_env, "PATH": f"{d}{os.pathsep}{hook_env['PATH']}"})
    m = metrics_of(r.stdout)
    assert (m["skip_reason"], m["git_fail"]) == (GIT_FAILED, 2), m
    assert turn(repo, hook_env, ["later.py"])["files_reviewed"] == 1
    assert reviewed(stub_api, "big.py", "later.py") == ["later.py"]


def test_diff_that_keeps_failing_costs_one_more_turn_at_most(repo, hook_env, failing, stub_api):
    bad = failing("diff")
    for name in ("a.py", "b.py"):
        assert turn(repo, hook_env, [name], bad)["git_fail"] == 2
    # Both were given up, so the third turn starts from its own baseline.
    assert turn(repo, hook_env, ["c.py"])["files_reviewed"] == 1
    assert reviewed(stub_api, "a.py", "b.py", "c.py") == ["c.py"]


def test_failures_on_the_commits_and_the_diff_together_end_too(repo, hook_env, failing, stub_api):
    bad = failing("merge-base", "diff")
    for i in range(4):
        commit_file(repo, f"c{i}.py", VULN_PY)
        run_hook(ups_payload(repo), hook_env)
        commit_file(repo, f"d{i}.py", VULN_PY)
        (repo / "app.py").write_text(VULN_PY + f"# {i}\n")
        for name in (f"d{i}.py", "app.py"):
            run_hook(edit_payload(repo, repo / name), hook_env)
        assert metrics_of(run_hook(stop_payload(repo), bad)[1])["skip_reason"] == GIT_FAILED
    assert turn(repo, hook_env, ["last.py"])["files_reviewed"] == 1


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0,
                    reason="needs a file this user cannot read")
@pytest.mark.parametrize("closed", ["new.py", "app.py"])
def test_file_that_cannot_be_read_does_not_stop_the_review(repo, hook_env, stub_api, closed):
    run_hook(ups_payload(repo), hook_env)
    (repo / closed).write_text(VULN_PY)
    (repo / closed).chmod(0)
    (repo / "other.py").write_text(VULN_PY)
    run_hook(edit_payload(repo, repo / "other.py"), hook_env)
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    assert m.get("files_reviewed") == 1, m
    assert reviewed(stub_api, "other.py")


def test_a_review_in_between_starts_the_count_again(repo, hook_env, failing, stub_api):
    bad = failing("status")
    for i in range(2):
        for j in range(2):
            turn(repo, hook_env, [f"f{i}{j}.py"], bad)
        assert turn(repo, hook_env)["files_reviewed"] == 2


def test_subagent_stop_leaves_them_to_the_stop(repo, hook_env, failing, stub_api):
    m = turn(repo, hook_env, ["new.py"], failing("status"), event="SubagentStop")
    assert m["skip_reason"] == GIT_FAILED
    assert metrics_of(run_hook(stop_payload(repo), hook_env)[1])["files_reviewed"] == 1


@pytest.mark.parametrize("where", ["worktree", "below the project folder", "another repository"])
@pytest.mark.parametrize("what", [(), ("rev-parse",), ("status",)])
def test_session_started_elsewhere(repo, tmp_path, hook_env, failing, stub_api, where, what):
    # A folder of its own: on Windows the hooks take no git from the project folder.
    project = tmp_path / "project folder"
    work, env = project / "repo", {**hook_env, "CLAUDE_PROJECT_DIR": str(project)}
    if where == "below the project folder":
        project.mkdir()
        repo.rename(work)
    if where == "worktree":
        work = tmp_path / "tree"
        git(repo, "worktree", "add", "-q", "-b", "side", str(work))
        env["CLAUDE_PROJECT_DIR"] = str(repo)
    elif where == "another repository":
        work = repo
        env["CLAUDE_PROJECT_DIR"] = str(make_repo(tmp_path / "project", {"p.py": "p = 1\n"}))
    bad = {**failing(*what), "CLAUDE_PROJECT_DIR": env["CLAUDE_PROJECT_DIR"]}
    assert turn(work, env, ["new.py"], bad)["skip_reason"] == GIT_FAILED
    assert turn(work, env, ["later.py"])["files_reviewed"] == 2


@pytest.mark.skipif(os.name == "nt", reason="symbolic links")
def test_unread_commits_are_kept_when_the_rest_is_nothing_to_review(repo, tmp_path, hook_env, failing, stub_api):
    run_hook(ups_payload(repo), hook_env)
    commit_file(repo, "committed.py", VULN_PY)
    run_hook(edit_payload(repo, repo / "committed.py"), hook_env)
    (tmp_path / "shared").mkdir()
    (repo / "link").symlink_to(tmp_path / "shared")
    assert metrics_of(run_hook(stop_payload(repo), failing("merge-base"))[1])["skipped"]
    assert turn(repo, hook_env)["files_reviewed"] == 1
    assert reviewed(stub_api, "committed.py")


def test_prompt_sent_while_the_failing_stop_runs(repo, hook_env, stub_api, monkeypatch, tmp_path):
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(tmp_path / "st"))
    (tmp_path / "st").mkdir()
    old = {"baseline_sha": "1" * 40, "head_at_capture": "2" * 40, "baseline_root": str(repo), "prompt_at": 5.0}
    for root, kept in ((str(repo), True), (str(tmp_path), False)):
        def fill(state):
            state.clear()
            state.update(old, touched_paths=["a.py"])
        with_locked_state("s9", fill)
        snap = diffstate.consume_stop_state("s9")
        with_locked_state("s9", lambda state: state.update(
            baseline_sha="3" * 40, head_at_capture="4" * 40, baseline_root=root, untracked_at_baseline={"u": 1}))
        diffstate.restore_unreviewed_stop_state("s9", snap["touched_paths"], snap["baseline_sha"], snap)
        now = diffstate.consume_stop_state("s9")
        assert now["touched_paths"] == ["a.py"]
        assert (now["baseline_sha"] == old["baseline_sha"]) is kept
        assert (now["untracked_at_baseline"] == {}) is kept


@pytest.mark.parametrize("second_message", [False, True])
def test_new_file_is_kept_when_the_next_prompt_came_first(repo, hook_env, stub_api, monkeypatch, tmp_path, second_message):
    """Both prompts store the same commit, and the later one lists the new file."""
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", hook_env["SECURITY_WARNINGS_STATE_DIR"])
    run_hook(ups_payload(repo), hook_env)
    (repo / "new.py").write_text(VULN_PY)
    run_hook(edit_payload(repo, repo / "new.py"), hook_env)
    snap = diffstate.consume_stop_state("s1")  # as a Stop hook that then waits for git
    run_hook(ups_payload(repo), hook_env)
    if second_message:
        with_locked_state("s1", lambda state: state.update(
            turn_baseline={k: state[k] for k in diffstate.BASELINE_KEYS if k in state}))
    diffstate.restore_unreviewed_stop_state("s1", snap["touched_paths"], snap["baseline_sha"], snap)
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    assert m.get("files_reviewed") == 1, m
    assert reviewed(stub_api, "new.py")


def test_repository_that_has_no_index_yet(tmp_path, hook_env, stub_api):
    d = tmp_path / "fresh"
    git(tmp_path, "init", "-q", "--separate-git-dir", str(tmp_path / "data"), str(d))
    assert not gitutil._has_index_file(str(d))
    assert "add_fail" not in turn(d, hook_env, ["a.py"])
    git(d, "add", "a.py")
    assert gitutil._has_index_file(str(d))


def test_one_failed_call_for_the_index_does_not_hide_a_new_file(repo, hook_env, failing, stub_api, monkeypatch):
    (repo / "new.py").write_text(VULN_PY)
    real, calls = gitutil._find_git_index_and_top, []

    def once(cwd):
        calls.append(cwd)
        return (None, None) if len(calls) == 1 else real(cwd)

    monkeypatch.setattr(gitutil, "_find_git_index_and_top", once)
    assert "new.py" in gitutil.get_git_diff(str(repo), "HEAD", paths=[str(repo / "new.py")], untracked_paths=["new.py"])
    monkeypatch.setattr(gitutil, "_find_git_index_and_top", lambda cwd: (None, None))
    assert gitutil.get_git_diff(str(repo), "HEAD", paths=[str(repo / "new.py")], untracked_paths=["new.py"]) == ""
    assert gitutil._add_failed == {"code": 600001, "left_out": True}
    gitutil._add_failed.update(code=0, left_out=False)


# What is no failure of git, and stays as it was.

def test_folder_in_no_repository(tmp_path, hook_env, stub_api):
    d = tmp_path / "plain"
    d.mkdir()
    assert turn(d, hook_env, ["a.py"])["skip_reason"] == 9


def test_folder_in_no_repository_after_turns_in_one(repo, tmp_path, hook_env, stub_api):
    turn(repo, hook_env, ["a.py"])
    d = tmp_path / "plain"
    d.mkdir()
    (repo / ".git").rename(tmp_path / "gone")
    assert turn(d, hook_env, ["a.py"])["skip_reason"] == 9


def test_repository_without_a_commit(tmp_path, hook_env, stub_api):
    d = tmp_path / "fresh"
    d.mkdir()
    git(d, "init", "-q")
    assert turn(d, hook_env, ["a.py"])["skip_reason"] != GIT_FAILED


def test_orphan_branch(repo, hook_env, stub_api):
    run_hook(ups_payload(repo), hook_env)
    git(repo, "checkout", "-q", "--orphan", "fresh")
    (repo / "new.py").write_text(VULN_PY)
    assert metrics_of(run_hook(stop_payload(repo), hook_env)[1]).get("skip_reason") != GIT_FAILED


def test_ancestry(repo, tmp_path, monkeypatch):
    first = git(repo, "rev-parse", "HEAD").strip()
    second, _ = commit_file(repo, "a.py", "x = 1\n")
    other = make_repo(tmp_path / "other", {"b.py": "y = 1\n"})
    foreign, _ = commit_file(other, "c.py", "z = 1\n")
    assert gitutil._ancestry(str(repo), first, second) is True
    assert gitutil._ancestry(str(repo), second, first) is False
    assert gitutil._ancestry(str(repo), foreign, second) is False
    assert gitutil._ancestry(str(tmp_path / "nowhere"), first, second) is None
    assert gitutil._ancestry(str(Path(repo).parent), first, second) is None


def test_turn_without_an_edit_tool_keeps_nothing(repo, hook_env, failing, stub_api):
    run_hook(ups_payload(repo), hook_env)
    (repo / "new.py").write_text(VULN_PY)
    assert metrics_of(run_hook(stop_payload(repo), failing("status"))[1])["skip_reason"] == GIT_FAILED
    assert turn(repo, hook_env)["skip_reason"] in (6, 9)
