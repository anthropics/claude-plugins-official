# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A Claude apps gateway sign-in goes before an exported API credential.

Claude Code uses the gateway in such a session. The plugin used to send its
own review to the API host on the exported credential.
"""
import json
import os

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
        monkeypatch.delenv("SG_AGENTIC_CLI_PATH", raising=False)
        monkeypatch.setattr(llm, "_installed_cli", lambda: str(cli))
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
    monkeypatch.setattr(llm, "_installed_cli", lambda: None)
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


@pytest.mark.skipif(os.name == "nt", reason="the home folder of the account")
def test_only_the_usual_install_folders_are_looked_at(monkeypatch, tmp_path):
    mine = tmp_path / "mine"
    mine.write_text("")
    for var in ("SG_AGENTIC_CLI_PATH", "CLAUDE_CODE_EXECPATH"):
        monkeypatch.setenv(var, str(mine))
    monkeypatch.setenv("HOME", str(tmp_path))
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "claude").write_text("")
    assert llm._installed_cli() not in (str(mine), str(bin_dir / "claude"))

    import pwd

    def no_entry(uid):
        raise KeyError(uid)
    monkeypatch.setattr(pwd, "getpwuid", no_entry)
    assert llm._installed_cli() not in (str(mine), str(bin_dir / "claude"))
    monkeypatch.setattr(llm, "_WINDOWS", True)
    assert llm._installed_cli() is None


def test_not_asked_where_the_environment_names_the_gateway(exported, monkeypatch):
    """`claude auth status` says "gateway" there too, but the review has the
    gateway's address and token and needs no Claude Code to reach it."""
    calls = exported(SIGNED_IN, token="own-bearer")
    monkeypatch.setattr(llm, "_GATEWAY_WITHOUT_ITS_KEY", True)
    assert llm.can_review("s1") is True
    assert calls_of(calls) == []
    assert llm.ANTHROPIC_AUTH_TOKEN == "own-bearer"
