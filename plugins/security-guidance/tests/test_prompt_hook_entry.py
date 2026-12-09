# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The prompt hook's entry in hooks.json: Claude Code 2.1.329 and later send the
prompt at once and Claude's tools wait for this hook. In older versions the
prompt waits, as before."""
import json

import pytest

from conftest import HOOKS_DIR, make_repo, run_hook, ups_payload

HOOKS = json.loads((HOOKS_DIR / "hooks.json").read_text())["hooks"]


def test_only_the_prompt_hook_holds_tools():
    ((event, entry),) = [(event, hook) for event, groups in HOOKS.items()
                         for group in groups for hook in group["hooks"] if "holdsTools" in hook]
    assert event == "UserPromptSubmit"
    assert entry["holdsTools"] is True
    # With any of these, the prompt would wait again or Claude's tools would not.
    assert not {"async", "asyncRewake", "once", "onFailure"} & set(entry)
    assert entry.get("timeout", 30) <= 30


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
