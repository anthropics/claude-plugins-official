# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The prompt hook's entry in hooks.json: the prompt waits for this hook, in
every version of Claude Code."""
import json

import pytest

from conftest import HOOKS_DIR, make_repo, run_hook, ups_payload

HOOKS = json.loads((HOOKS_DIR / "hooks.json").read_text())["hooks"]


def test_no_hook_holds_tools():
    hooks = [(event, hook) for event, groups in HOOKS.items()
             for group in groups for hook in group["hooks"]]
    assert [event for event, hook in hooks if "holdsTools" in hook] == []
    assert [event for event, hook in hooks if event == "UserPromptSubmit"]


@pytest.mark.parametrize("extra, prints", [
    ({}, None),  # metrics only where it was slow
    # The launcher reports a slow start.
    ({"SG_LAUNCHER_PROBE_MS": "4350", "SG_LAUNCHER_PROBE_MAX_MS": "4200"}, True),
    ({"SECURITY_GUIDANCE_DISABLE": "1"}, True),
])
@pytest.mark.parametrize("where", ["repository", "plain folder", "no folder"])
def test_the_prompt_hook_prints_only_metrics(tmp_path, hook_env, where, extra, prints):
    """Of what this hook prints, Claude Code reads only the metrics."""
    payload = ups_payload(make_repo(tmp_path / "repo") if where == "repository" else tmp_path)
    if where == "no folder":
        del payload["cwd"]
        prints = "SECURITY_GUIDANCE_DISABLE" in extra
    rc, out, err = run_hook(payload, {**hook_env, **extra})
    assert rc == 0 and err == ""
    lines = [json.loads(line) for line in out.splitlines() if line.strip()]
    assert all(set(line) == {"metrics"} for line in lines)
    assert prints is None or bool(lines) is prints
