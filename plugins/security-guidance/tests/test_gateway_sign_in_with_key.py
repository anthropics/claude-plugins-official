# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A Claude apps gateway sign-in goes before an exported API credential.

Claude Code uses the gateway in such a session. The plugin used to send its
own review to the API host on the exported credential.
"""
import json

import pytest

import llm
from test_gateway_sign_in import (  # noqa: F401  (no_credential is a fixture)
    NOT_SIGNED_IN, SIGNED_IN, calls_of, make_cli, new_hook_process, no_credential,
)

FIRST_PARTY = json.dumps({"loggedIn": True, "apiProvider": "firstParty"})
SIGN_IN_TOKEN = "sk-ant-oat01-x"


@pytest.fixture
def exported(no_credential, monkeypatch, tmp_path):  # noqa: F811
    def set_up(answer, key="", token="", **cli_args):
        cli, calls = make_cli(tmp_path, answer, **cli_args)
        monkeypatch.setenv("SG_AGENTIC_CLI_PATH", str(cli))
        monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", key)
        monkeypatch.setattr(llm, "ANTHROPIC_AUTH_TOKEN", token)
        monkeypatch.setattr(llm, "HAS_API_CREDENTIALS", True)
        return calls
    return set_up


CREDENTIALS = [dict(key="sk-ant-api03-x"), dict(token="own-bearer"),
               dict(key="sk-ant-api03-x", token=SIGN_IN_TOKEN)]


@pytest.mark.parametrize("cred", CREDENTIALS)
def test_gateway_sign_in_goes_first(exported, monkeypatch, cred):
    exported(SIGNED_IN, **cred)
    sent = []
    monkeypatch.setattr(llm, "_call_claude_via_sdk",
                        lambda *a, **k: sent.append(k["cli_path"]) or {"ok": True})
    monkeypatch.setattr(llm.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("sent to the API host"))
    assert llm.can_review("s1") is True
    assert (llm.ANTHROPIC_API_KEY, llm.ANTHROPIC_AUTH_TOKEN) == ("", "")
    assert llm._call_claude("p", {}, model="m") == {"ok": True}
    assert sent == [llm._gateway_cli] and llm._gateway_cli


@pytest.mark.parametrize("cred", CREDENTIALS)
@pytest.mark.parametrize("answer", [FIRST_PARTY, NOT_SIGNED_IN, "not json"])
def test_credential_is_used_without_a_gateway_sign_in(exported, cred, answer):
    exported(answer, **cred)
    assert llm.can_review("s1") is True
    assert llm.HAS_API_CREDENTIALS is True
    assert llm.ANTHROPIC_API_KEY == cred.get("key", "")
    assert llm._gateway_cli == ""


def test_credential_is_used_when_no_claude_is_found(exported, monkeypatch):
    exported(SIGNED_IN, key="sk-ant-api03-x")
    monkeypatch.setattr(llm, "_user_cli_path", lambda: None)
    assert llm.can_review("s1") is True
    assert llm.ANTHROPIC_API_KEY == "sk-ant-api03-x"


def test_asked_once_per_session(exported, monkeypatch):
    calls = exported(FIRST_PARTY, key="sk-ant-api03-x")
    for _ in range(3):
        assert llm.can_review("s1") is True
        new_hook_process(monkeypatch)
    assert len(calls_of(calls)) == 1


def test_not_asked_for_the_sign_in_claude_code_hands_over(exported):
    calls = exported(SIGNED_IN, token=SIGN_IN_TOKEN)
    assert llm.can_review("s1") is True
    assert calls_of(calls) == []


def test_not_asked_in_another_host(exported, monkeypatch):
    calls = exported(SIGNED_IN, key="sk-ant-api03-x")
    monkeypatch.setattr(llm, "other_host", lambda: True)
    assert llm.can_review("s1") is True
    assert calls_of(calls) == []
    assert llm.ANTHROPIC_API_KEY == "sk-ant-api03-x"


def test_not_asked_on_a_cloud_provider(exported, monkeypatch):
    calls = exported(SIGNED_IN, key="sk-ant-api03-x")
    monkeypatch.setattr(llm, "_is_3p_provider", lambda: True)
    assert llm.can_review("s1") is True
    assert calls_of(calls) == []
    assert llm.ANTHROPIC_API_KEY == "sk-ant-api03-x"
