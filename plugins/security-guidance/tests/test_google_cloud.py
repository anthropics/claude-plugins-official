# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""No LLM review runs on Claude Platform on Google Cloud."""
import json

import pytest

from conftest import (
    VULN_PY, bash_payload, commit_file, edit_payload, metrics_of, run_hook, stop_payload,
    ups_payload,
)
from test_gateway_sign_in import SIGNED_IN, calls_of, make_cli

SWITCH = "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD"


@pytest.mark.parametrize("extra", [
    {"ANTHROPIC_API_KEY": "sk-ant-api03-x"}, {"ANTHROPIC_AUTH_TOKEN": "own-bearer"}, {},
    {"ANTHROPIC_API_KEY": "sk-ant-api03-x", "CLAUDE_CODE_USE_BEDROCK": "1"},
])
@pytest.mark.parametrize("value", ["1", "\ufeff1"])
def test_no_review_and_the_user_is_told(workspace, hook_env, stub_api, tmp_path, extra, value):
    _, repo = workspace
    cli, calls = make_cli(tmp_path, SIGNED_IN)
    env = {k: v for k, v in hook_env.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env.update({SWITCH: value, "SG_AGENTIC_CLI_PATH": str(cli)}, **extra)
    run_hook(ups_payload(repo), env)
    (repo / "app.py").write_text(VULN_PY)
    _, out, _ = run_hook(edit_payload(repo, repo / "app.py", new_string=VULN_PY), env)
    notice = json.loads(next(l for l in out.splitlines() if l.startswith("{")))["systemMessage"]
    assert "does not run on Claude Platform on Google Cloud" in notice
    _, out, _ = run_hook(stop_payload(repo), env)
    assert metrics_of(out)["skip_reason"] == 3
    _, printed = commit_file(repo, "app.py", VULN_PY + "# again\n")
    for command in ("git commit -m change", "git push origin main"):
        _, out, _ = run_hook(bash_payload(repo, command, stdout=printed), env)
        assert metrics_of(out)["skip_reason"] == 22
    assert stub_api.calls == [] and calls_of(calls) == []


@pytest.mark.parametrize("value", ["", "0", "false", "1\x85"])
def test_reviews_run_with_the_switch_off(workspace, hook_env, stub_api, value):
    _, repo = workspace
    env = dict(hook_env, **{SWITCH: value})
    run_hook(ups_payload(repo), env)
    (repo / "app.py").write_text(VULN_PY)
    run_hook(edit_payload(repo, repo / "app.py"), env)
    run_hook(stop_payload(repo), env)
    assert stub_api.calls
