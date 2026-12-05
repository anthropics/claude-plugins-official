"""Every cloud provider Claude Code can be set to is reviewed through Claude Code."""
import os
import subprocess
import sys

import pytest

import llm
from conftest import HOOKS_DIR

SWITCHES = (
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_MANTLE", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
)


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    for var in (*SWITCHES, *llm._PROVIDER_ENV_VARS):
        monkeypatch.delenv(var, raising=False)


@pytest.mark.parametrize("switch", SWITCHES)
@pytest.mark.parametrize("key", ["", "sk-ant-api03-x"])
def test_review_goes_through_the_cli(monkeypatch, switch, key):
    monkeypatch.setenv(switch, "1")
    monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", key)
    monkeypatch.setattr(llm, "_call_claude_via_sdk", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(llm.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("a direct API call"))
    assert llm._call_claude("p", {}, model=llm.default_review_model()) == {"ok": True}


@pytest.mark.parametrize("switch", SWITCHES)
def test_switch_alone_is_enough_to_review(switch):
    env = {k: v for k, v in os.environ.items()
           if k not in SWITCHES and not k.startswith("ANTHROPIC_")}
    out = subprocess.run([sys.executable, "-c", "import llm; print(llm.HAS_API_CREDENTIALS)"],
                         cwd=HOOKS_DIR, env={**env, switch: "1"}, capture_output=True, text=True)
    assert out.stdout.strip() == "True", out.stderr


@pytest.mark.parametrize("value", ["", "0", "false"])
def test_switch_that_is_off(monkeypatch, value):
    for switch in SWITCHES:
        monkeypatch.setenv(switch, value)
    assert llm._is_3p_provider() is False


def test_the_inner_cli_keeps_the_token_on_a_provider(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-x")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "own-bearer")
    assert llm._agentic_spawn_env()["ANTHROPIC_AUTH_TOKEN"] == ""
    monkeypatch.setenv("CLAUDE_CODE_USE_ANTHROPIC_AWS", "1")
    assert llm._agentic_spawn_env()["ANTHROPIC_AUTH_TOKEN"] == "own-bearer"


def test_google_cloud_switch_is_not_a_provider(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "1")
    assert llm._is_3p_provider() is False
