# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The Agent SDK is installed only where a review can run."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys

import pytest

from conftest import HOOKS_DIR
import ensure_agent_sdk as boot
import llm
import security_reminder_hook as hook

real_check = boot._no_review_can_run


@pytest.fixture
def builds(tmp_path, monkeypatch):
    """No SDK and no credentials; records the venv and pip commands."""
    calls = []

    def run(cmd, **kwargs):
        calls.append([str(c) for c in cmd])
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    monkeypatch.setattr(boot, "_no_review_can_run", real_check)
    monkeypatch.setattr(boot.subprocess, "run", run)
    monkeypatch.setattr(llm, "HAS_API_CREDENTIALS", False)
    monkeypatch.setattr(llm, "ON_GOOGLE_CLOUD", False)
    monkeypatch.setattr(llm, "_gateway_check_cli", lambda: str(tmp_path / "claude"))
    return calls


@pytest.mark.parametrize("cli", [None, "claude"])
def test_nothing_is_built_without_a_claude_to_ask(builds, monkeypatch, tmp_path, cli):
    monkeypatch.setattr(llm, "_gateway_check_cli", lambda: cli)
    assert boot.main() == (boot.SKIP_NO_CREDENTIALS, "", "")
    assert builds == [] and not (tmp_path / "state").exists()


@pytest.mark.parametrize("signed_in, outcome", [
    (False, boot.SKIP_NO_CREDENTIALS), (True, boot.BUILT), (None, boot.BUILT)])
def test_the_gateway_sign_in_decides(builds, monkeypatch, signed_in, outcome):
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: signed_in)
    assert boot.main()[0] == outcome


def test_a_credential_or_cloud_provider_builds_without_asking(builds, monkeypatch):
    monkeypatch.setattr(llm, "HAS_API_CREDENTIALS", True)
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: pytest.fail("asked"))
    assert boot.main()[0] == boot.BUILT


def test_nothing_is_built_on_google_cloud(builds, monkeypatch):
    monkeypatch.setattr(llm, "ON_GOOGLE_CLOUD", True)
    assert boot.main()[0] == boot.SKIP_NO_CREDENTIALS


def test_a_failing_check_builds(builds, monkeypatch):
    monkeypatch.setattr(llm, "no_review_can_run", lambda: 1 / 0)
    assert boot.main()[0] == boot.BUILT


def test_a_start_from_a_tool_hook_builds_without_asking(builds, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ensure_agent_sdk.py", "--review-can-run"])
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: pytest.fail("asked"))
    assert boot.main()[0] == boot.BUILT


@pytest.mark.parametrize("signed_in", [True, False, None])
def test_tool_hooks_go_by_the_saved_gateway_answer(builds, monkeypatch, signed_in):
    asked = []
    monkeypatch.delenv("CLAUDE_CODE_REMOTE_SESSION_ID", raising=False)
    monkeypatch.setattr(llm, "_gateway_cli", None)
    monkeypatch.setattr(llm, "_gateway_check_unanswered", False)
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: asked.append(cli) or signed_in)
    assert llm.known_to_review("s1") is None and asked == []
    llm.can_review("s1")
    assert llm.known_to_review("s1") is signed_in
    assert len(asked) == 1


def test_tool_hooks_install_with_a_credential_except_on_google_cloud(builds, monkeypatch):
    monkeypatch.setattr(llm, "HAS_API_CREDENTIALS", True)
    assert llm.known_to_review("s1")
    monkeypatch.setattr(llm, "ON_GOOGLE_CLOUD", True)
    assert not llm.known_to_review("s1")


@pytest.fixture
def starts(builds, tmp_path, monkeypatch):
    """Records the starts of the install by the tool and review hooks."""
    calls = []
    monkeypatch.delenv("CLAUDE_CODE_REMOTE_SESSION_ID", raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(hook, "_SDK_BOOTSTRAP_THROTTLE", str(tmp_path / "state" / ".spawned"))
    monkeypatch.setattr(hook.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd[1:]))
    monkeypatch.setattr(llm, "_gateway_cli", None)
    return calls


def _edit(monkeypatch, tmp_path):
    payload = {"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Edit", "cwd": str(tmp_path),
               "tool_input": {"file_path": str(tmp_path / "a.py"), "old_string": "", "new_string": "x = 1\n"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(hook, "apply_safe_git_env", lambda: None)
    monkeypatch.setattr(hook, "remove_copies_on_termination", lambda: None)
    with contextlib.suppress(SystemExit):
        hook.main()


def test_signing_in_during_the_session_starts_the_install(starts, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: False)
    assert boot.main()[0] == boot.SKIP_NO_CREDENTIALS
    # The first edit has the sign-in looked up once more, in the background.
    for _ in range(3):
        _edit(monkeypatch, tmp_path)
    assert [c[1:] for c in starts] == [[]]
    monkeypatch.setattr(llm, "HAS_API_CREDENTIALS", True)
    for _ in range(3):
        _edit(monkeypatch, tmp_path)
    assert [c[1:] for c in starts] == [[], ["--review-can-run"]]


def test_edits_start_nothing_without_a_claude_to_ask(starts, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "_gateway_check_cli", lambda: None)
    _edit(monkeypatch, tmp_path)
    assert starts == []


def test_a_broken_install_is_repaired_without_credentials(builds, tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: False)
    site = tmp_path / "state" / "agent-sdk-venv" / "lib" / "python3.12" / "site-packages"
    (site / "claude_agent_sdk").mkdir(parents=True)
    (site / "claude_agent_sdk" / "__init__.py").write_text("")
    (site / "claude_agent_sdk-0.2.0.dist-info").mkdir()
    monkeypatch.setattr(boot, "_venv_sdk_importable", lambda *a: False)
    assert boot.main()[0] == boot.BUILT


def test_the_sign_in_is_asked_before_another_build_is_looked_for(builds, tmp_path, monkeypatch):
    """Another session can finish its install while this one asks."""
    order = []
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: order.append("asked"))
    monkeypatch.setattr(boot, "_build_is_running", lambda s: order.append("looked"))
    monkeypatch.setattr(boot, "_venv_sdk_importable", lambda *a: order.append("probed") or True)
    assert boot.main()[0] == boot.NOOP_VENV
    assert order == ["asked", "looked", "probed"]


def test_a_review_that_can_run_starts_the_install(starts, monkeypatch):
    # A gateway sign-in is known only once a review has asked for it.
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: True)
    assert hook._llm_review_off("s1") is None
    assert len(starts) == 1


def test_a_review_that_cannot_run_starts_nothing(starts, monkeypatch):
    monkeypatch.setattr(llm, "_gateway_signed_in", lambda cli: False)
    assert hook._llm_review_off("s1")[1] == {"no_creds": True}
    assert starts == []


@pytest.mark.parametrize("env, installs", [
    ({}, False),
    ({"ANTHROPIC_API_KEY": "test-key"}, True),
    ({"ANTHROPIC_AUTH_TOKEN": "sk-ant-oat-test"}, True),
    ({"ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_AUTH_TOKEN": "gateway-token"}, True),
    *[({v: "1"}, True) for v in llm._PROVIDER_ENV_VARS],
    ({"CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD": "1", "ANTHROPIC_API_KEY": "test-key"}, False),
])
def test_every_sign_in_counts(tmp_path, env, installs):
    """In a process of its own, as the environment is read on import."""
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("ANTHROPIC_", "CLAUDE")) and k != "SG_AGENTIC_CLI_PATH"}
    clean.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), PATH=os.path.dirname(sys.executable),
                 SECURITY_WARNINGS_STATE_DIR=str(tmp_path / "state"), PYTHONDONTWRITEBYTECODE="1",
                 SG_AGENTIC_CLI_PATH="not-a-full-path", **env)
    code = ("import ensure_agent_sdk as b, llm\n"
            "print(b._no_review_can_run(), llm.known_to_review('s1'))")
    out = subprocess.run([sys.executable, "-c", code], cwd=HOOKS_DIR, env=clean,
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == [str(not installs), str(installs)], out.stderr
