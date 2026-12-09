# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The GitHub Actions reminder matches on the file's path alone, so it comes once
per file and session, whatever the file held before and however the path is
written."""

import pytest

from conftest import make_repo, run_hook

import security_reminder_hook as hook

RULE = "github_actions_workflow"
OLD = "on: push\njobs:\n  a:\n    steps:\n      - run: echo hi\n"
NEW = 'on: issues\njobs:\n  a:\n    steps:\n      - run: echo "${{ github.event.issue.title }}"\n'


@pytest.mark.parametrize("path", [
    "/r/.github/workflows/ci.yml",
    ".github/workflows/ci.yaml",
    "C:\\r\\.github\\workflows\\ci.yml",
    "C:/r/.github/workflows/ci.yml",
    "\\\\server\\share\\r\\.github\\workflows\\ci.yml",
])
def test_path_is_matched_in_either_spelling(path):
    assert [name for name, _ in hook.check_patterns(path, OLD)] == [RULE]


@pytest.mark.parametrize("path", [
    "C:\\r\\.github\\dependabot.yml", "C:\\r\\workflows\\ci.yml", "/r/.github/workflows/README.md"])
def test_other_files_get_none(path):
    assert hook.check_patterns(path, OLD) == []


def test_custom_rule_filters_get_the_path_as_it_is(monkeypatch):
    """With slashes a Windows network path would no longer look absolute."""
    seen = []
    monkeypatch.setattr(hook.extensibility, "user_patterns", lambda: [
        {"ruleName": "user:r", "reminder": "r", "substrings": ["x"], "_source": "t",
         "path_filter": lambda p: seen.append(p)}])
    hook.check_patterns("\\\\server\\share\\a.py", "x")
    assert seen == ["\\\\server\\share\\a.py"]


@pytest.fixture
def edit(hook_env, tmp_path):
    repo = make_repo(tmp_path / "wf-repo", {
        ".github/workflows/ci.yml": OLD, "a.js": "el.innerHTML = a\n"})
    env = dict(hook_env, CLAUDE_PROJECT_DIR=str(repo), ENABLE_CODE_SECURITY_REVIEW="0")
    env.pop("CLAUDE_CODE_REMOTE_SESSION_ID", None)  # it would join the two sessions

    def send(event, session="s1", **payload):
        return run_hook({"session_id": session, "hook_event_name": event,
                         "cwd": str(repo), **payload}, env)

    def run(tool, name, content, session="s1"):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        tool_input = {"file_path": str(path)}
        tool_input.update({"content": content} if tool == "Write"
                          else {"old_string": "x", "new_string": content})
        _, out, err = send("PostToolUse", session, tool_name=tool, tool_input=tool_input,
                           tool_response={})
        return out + err

    for session in ("s1", "s2"):
        send("UserPromptSubmit", session, prompt="x")
    return run


WORKFLOW = "GitHub Actions workflow"


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("name", [".github/workflows/ci.yml", ".github/workflows/new.yml"])
def test_reminder_comes_once_per_session(edit, tool, name):
    assert WORKFLOW in edit(tool, name, NEW)
    assert WORKFLOW not in edit(tool, name, NEW + "# again\n")
    assert WORKFLOW in edit(tool, name, NEW + "# again\n", session="s2")


def test_content_rules_are_still_compared_with_the_baseline(edit):
    assert "innerHTML" not in edit("Write", "a.js", "el.innerHTML = b\n")
