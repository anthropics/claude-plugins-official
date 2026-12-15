# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The GitHub Actions reminder comes when a workflow puts text or code that an
outsider controls to use, once per file and session, however the path is written."""

import time

import pytest

from conftest import make_repo, run_hook

import security_reminder_hook as hook
import workflow_patterns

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
    assert [name for name, _ in hook.check_patterns(path, NEW)] == [RULE]


@pytest.mark.parametrize("path", [
    "C:\\r\\.github\\dependabot.yml", "C:\\r\\workflows\\ci.yml", "/r/.github/workflows/README.md"])
def test_other_files_get_none(path):
    assert hook.check_patterns(path, NEW) == []


ON_TARGET = "on: pull_request_target\njobs:\n  a:\n    steps:\n"


@pytest.mark.parametrize("text", [
    'run: echo "${{ github.event.issue.title }}"',
    "- run: |\n    make\n    echo ${{ github.head_ref }}\n",
    "- run: |\r\n    echo ${{ github.head_ref }}\r\n",
    "- run: echo\n    ${{ github.event.comment.body }}",
    "- { name: x, run: 'echo ${{ github.head_ref }}' }",
    "with:\n  script: |\n    f(`${{ github.event.review.body }}`)",
    "run: echo ${{ github.event.commits[0].message }}",
    "run: echo ${{ join(github.event.commits.*.message, ',') }}",
    "run: echo ${{ github.event['issue']['title'] }}",
    "run: echo '${{ toJSON(github.event) }}'",
    "run: deploy ${{ github.event.client_payload.version }}",
    "env:\n  TITLE: ${{ github.event.issue.title }}\nrun: echo ${{ env.TITLE }}",
    "ref: refs/pull/${{ github.event.client_payload.pr_number }}/head",
    ON_TARGET + "      - with:\n          ref: ${{ github.event.pull_request.head.sha }}",
    ON_TARGET + "      - with:\n          ref: ${{ steps.pr.outputs.sha }}",
    ON_TARGET + "      - run: gh pr checkout $PR",
    ON_TARGET + "      - run: echo ${{ steps.title.outputs.title }}",
    "on:\n- pull_request_target\njobs:\n  a:\n    steps:\n    - with:\n        ref: ${{ github.event.pull_request.head.sha }}",
    "run: echo '${{ toJSON(github.event.issue) }}'",
    "run: echo ${{ github . event . issue . title }}",
    "run: |\n  echo ${{\n    github.event.issue.title\n  }}",
    "- run: echo\n    title: ${{ github.event.issue.title }}",
    '- run: "echo\n    title: ${{ github.event.issue.title }}"',
    "shell: ${{ github.event.comment.body }}",
    ON_TARGET + "      - run: curl $URL | git apply",
    ON_TARGET + "      - run: git checkout ${{ github.event.pull_request.head.sha }}",
    ON_TARGET + "      - run: git clone ${{ github.event.pull_request.head.repo.clone_url }}",
    "\ufeffon: pull_request_target\nrun: gh pr checkout 1",
    ON_TARGET + "      - with: { ref: '${{ github.event.pull_request.head.sha }}' }",
    ON_TARGET + "      - {uses: actions/checkout@v4, with: {ref: '${{ github.head_ref }}'}}",
    "with: { script: \"f('${{ github.event.issue.title }}')\" }",
    "jobs: {a: {steps: [{run: 'echo ${{ github.event.issue.title }}'}]}}",
    "steps: [\n    {run: 'echo ${{ github.event.issue.title }}'}]",
    "env: {T: '${{ github.event.issue.title }}'}\nrun: echo ${{ env.T }}",
    "env:\n  COMMAND: ${{ github.event.comment.body }}\nrun: ${{ env.COMMAND }}",
    "on: [push, issue_comment]\nref: ${{ github.event.issue.number }}",
    "env:\n  T: >-\n    ${{ github.event.issue.title }}\n    b\nrun: echo ${{ env.T }}",
    "env:\n  T: >-\n    a\nrun: echo ${{ github.head_ref }}",
])
def test_outside_text_or_code_put_to_use(text):
    assert workflow_patterns.risky_workflow(text)


@pytest.mark.parametrize("text", [
    OLD,
    "run: echo ${{ matrix.os }} ${{ github.sha }} ${{ github.event.pull_request.number }}",
    "run: echo ${{ github.event.inputs.version }}",
    "- env:\n    TITLE: ${{ github.event.issue.title }}\n  run: echo \"$TITLE\"",
    '- run: |\n    echo "$TITLE"\n  env:\n    TITLE: ${{ github.event.issue.title }}',
    "concurrency:\n  group: ${{ github.workflow }}-${{ github.head_ref || github.run_id }}",
    "if: ${{ github.head_ref != 'main' }}",
    "env:\n  COMMAND: ${{ github.event.comment.body }}\n  RUN: ${{ github.head_ref }}\nrun: ./bot \"$COMMAND\"",
    "env: {T: '${{ github.event.issue.title }}'}\nrun: echo \"$T\"",
    "on: pull_request\nwith: { ref: '${{ github.event.pull_request.head.sha }}' }",
    "if: true &&\n  ${{ github.head_ref != 'main' }}",
    "- run: make\n  env:\n    TITLE: ${{ github.event.issue.title }}",
    "- env:\n    T: >-\n      ${{ github.event.issue.title }}\n      b\n  run: echo \"$T\"",
    "- run: echo \"$T\"\n  env:\n    T: a\n      ${{ github.event.issue.title }}\n    U: |\n      ${{ github.head_ref }}",
    "env: # names\n  TITLE: ${{ github.event.issue.title }}",
    "with:\n  body: |\n    Thanks for ${{ github.event.issue.title }}",
    "# ${{ github.head_ref }}",
    "on: pull_request\nref: ${{ github.event.pull_request.head.sha }}",
    "on: push\nrun: echo ${{ steps.version.outputs.version }}",
    "on: push\nname: not pull_request_target\nrun: git fetch origin pull/1/head",
])
def test_other_workflows_get_none(text):
    assert not workflow_patterns.risky_workflow(text)


@pytest.mark.parametrize("text", [
    "${{ " * 20000, "run: ${{ github.event.commits" + "." * 900 + "}}\n", "- " * 50000 + "${{",
    " " * 100000 + "on: ${{", "run: |\n" + "  x: ${{ github.event." * 5000, "git " * 50000])
def test_long_text_is_checked_quickly(text):
    start = time.monotonic()
    workflow_patterns.risky_workflow(text)
    assert time.monotonic() - start < 5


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
        ".github/workflows/ci.yml": OLD, ".github/workflows/risky.yml": NEW, "a.js": "el.innerHTML = a\n"})
    env = dict(hook_env, CLAUDE_PROJECT_DIR=str(repo), ENABLE_CODE_SECURITY_REVIEW="0")
    env.pop("CLAUDE_CODE_REMOTE_SESSION_ID", None)  # it would join the two sessions

    def send(event, session="s1", **payload):
        return run_hook({"session_id": session, "hook_event_name": event,
                         "cwd": str(repo), **payload}, env)

    def run(tool, name, content, session="s1", after=None):
        """after: what the file holds once an edit that added content is done."""
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(after or content)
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


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_no_reminder_for_a_harmless_change(edit, tool):
    assert WORKFLOW not in edit(tool, ".github/workflows/ci.yml", OLD + "# more\n")


def test_the_whole_file_decides_about_an_edit(edit):
    ref = "          ref: ${{ github.event.pull_request.head.sha }}\n"
    job = "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@v4\n        with:\n" + ref
    wf = ".github/workflows/"
    assert WORKFLOW not in edit("Edit", wf + "a.yml", ref, after="on: pull_request\n" + job)
    assert WORKFLOW in edit("Edit", wf + "b.yml", ref, after="on: pull_request_target\n" + job)
    # The trigger is what was added.
    assert WORKFLOW in edit("Edit", wf + "c.yml", "on: pull_request_target", after="on: pull_request_target\n" + job)
    assert WORKFLOW in edit("Edit", wf + "f.yml", "[push, pull_request_target]",
                            after="on: [push, pull_request_target]\n" + job)
    # Taking a line out can be what makes it risky.
    assert WORKFLOW in edit("Edit", wf + "g.yml", "", after="on: pull_request_target\n" + job)
    # Inside a script, where the line alone looks like a setting.
    body = "  title: ${{ github.event.issue.title }}\n"
    assert WORKFLOW in edit("Edit", wf + "d.yml", body, after="on: issues\nrun: |\n  cat <<EOF\n" + body)
    # What was already there.
    assert WORKFLOW not in edit("Edit", wf + "e.yml", "name: ci", after="name: ci\n" + NEW)


def test_a_file_that_cannot_be_read(tmp_path):
    assert hook._read_text(str(tmp_path / "none")) is None
    assert hook._read_text(str(tmp_path)) is None
    if hasattr(hook.os, "mkfifo"):
        hook.os.mkfifo(tmp_path / "pipe")
        assert hook._read_text(str(tmp_path / "pipe")) is None
    (tmp_path / "big").write_text("a" * 1_500_000)
    assert len(hook._read_text(str(tmp_path / "big"))) == 1_000_000


def test_a_second_risk_in_a_risky_file(edit):
    """One rule covers many risks: the old one doesn't hide the new one."""
    assert WORKFLOW in edit("Write", ".github/workflows/risky.yml", NEW + "      - run: echo ${{ github.head_ref }}\n")


def test_content_rules_are_still_compared_with_the_baseline(edit):
    assert "innerHTML" not in edit("Write", "a.js", "el.innerHTML = b\n")
