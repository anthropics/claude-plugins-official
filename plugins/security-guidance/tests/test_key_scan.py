# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""Live keys in a commit are found without a model, in files no review reads too.

No key is written out here: each is put together when the tests run, so that
this file does not set off the secret scanners it passes through.
"""
import json
import random
import string
import subprocess
import time

import pytest

from conftest import (
    STUB_VULN, VULN_PY, bash_payload, commit_file, git, metrics_of, run_hook,
)

import key_scan

UPPER, HEX, ALNUM = string.ascii_uppercase, "0123456789abcdef", string.ascii_letters + string.digits
B64 = ALNUM + "+/"


def rnd(alphabet, n, seed=7):
    """The same made-up text every run, with nothing in it that marks an example."""
    for i in range(1000):
        text = "".join(random.Random(f"{seed}-{n}-{i}").choices(alphabet, k=n))
        if not key_scan._is_placeholder(text):
            return text


GITHUB = "ghp" + "_" + rnd(ALNUM, 36)
KEYS = {
    "AWS access key": "AKI" + "A" + rnd(UPPER, 16),
    "GitHub token": GITHUB,
    "GitLab token": "glpat" + "-" + rnd(ALNUM, 20),
    "Slack token": "xox" + "b-" + rnd("3456789", 12) + "-" + rnd("3456789", 12) + "-" + rnd(ALNUM, 24),
    "Anthropic API key": "sk-" + "ant-api03-" + rnd(ALNUM, 92) + "-" + "AA",
    "OpenAI API key": "sk-" + "proj-" + rnd(ALNUM, 74) + "T3Blbk" + "FJ" + rnd(ALNUM, 74),
    "Google API key": "AI" + "za" + rnd(ALNUM, 35),
    "Stripe live key": "sk_" + "live_" + rnd(ALNUM, 24),
    "npm token": "npm" + "_" + rnd(ALNUM, 36),
    "PyPI token": "pypi-" + "AgEIcHlwaS5vcmc" + rnd(ALNUM, 120),
    "Hugging Face token": "hf" + "_" + rnd(string.ascii_letters, 34),
    "SendGrid API key": "S" + "G." + rnd(ALNUM, 22) + "." + rnd(ALNUM, 43),
    "Shopify token": "shp" + "at_" + rnd(HEX, 32),
    "DigitalOcean token": "dop" + "_v1_" + rnd(HEX, 64),
    "Databricks token": "da" + "pi" + rnd(HEX, 32),
    "Terraform Cloud token": rnd(ALNUM, 14) + ".atlas" + "v1." + rnd(ALNUM, 67),
    "Grafana token": "gl" + "sa_" + rnd(ALNUM, 32) + "_" + rnd(HEX, 8),
    "Postman API key": "PM" + "AK-" + rnd(HEX, 24) + "-" + rnd(HEX, 34),
    "Pulumi token": "pu" + "l-" + rnd(HEX, 40),
    "Sentry token": "sntry" + "u_" + rnd(HEX, 64),
    "Telegram bot token": "7" + rnd("3456789", 9) + ":" + "AA" + rnd(ALNUM, 33),
    "Azure client secret": "kV3" + "8Q" + "~" + rnd(ALNUM, 33),
}
PEM = "-----BEGIN %sPRIVATE " + "KEY-----"
PEM_END = "-----END %sPRIVATE " + "KEY-----"


def pem(kind="", first="", lines=4):
    body = [first + rnd(B64, 64 - len(first), seed=1)] + [rnd(B64, 64, seed=i) for i in range(2, lines + 1)]
    return "\n".join([PEM % kind, *body, PEM_END % kind])


def diff_of(path, text, start=1):
    lines = text.split("\n")
    return (f"diff --git a/{path} b/{path}\nindex 111..222 100644\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -0,0 +{start},{len(lines)} @@\n" + "\n".join("+" + x for x in lines) + "\n")


def scan(diff, chunk=0):
    s = key_scan.KeyScan()
    data = diff.encode()
    for i in range(0, len(data), chunk or len(data) or 1):
        s.feed(data[i:i + (chunk or len(data))])
    s.close()
    return s.findings


def kinds(diff, **kw):
    return [f["kind"] for f in scan(diff, **kw)]


class TestFormats:
    @pytest.mark.parametrize("kind", KEYS)
    @pytest.mark.parametrize("line", ["{}", "KEY={}", 'key: "{}"', "const k = '{}';", "https://bot:{}@host/x"])
    def test_found(self, kind, line):
        assert kinds(diff_of("deploy/.env", line.format(KEYS[kind]))) == [kind]

    def test_every_format_is_covered(self):
        assert set(KEYS) == {kind for kind, _ in key_scan._FORMATS}

    @pytest.mark.parametrize("kind", KEYS)
    def test_not_inside_a_longer_word(self, kind):
        assert kinds(diff_of("a.py", "x = '" + KEYS[kind] + "Zq7" * 60 + "'")) in ([], [kind]) \
            if kind in ("Stripe live key", "PyPI token") else \
            kinds(diff_of("a.py", "x = 'Zq7" + KEYS[kind] + "Zq7" * 60 + "'")) == []

    @pytest.mark.parametrize("text", [
        "AKI" + "AIOSFODNN7EXAMPLE", "ghp" + "_" + "x" * 36, "ghp" + "_" + "your_token_here",
        "sk-" + "ant-api03-" + "..." , "sk-" + "ant-...", "AI" + "za" + "SyEXAMPLE" + rnd(ALNUM, 26),
        "sk_" + "test_" + rnd(ALNUM, 24), "npm" + "_config_registry", "hf_hub_download",
        "SG.com", "dapi", "password = 'hunter2hunter2'", "pk_" + "live_" + rnd(ALNUM, 24),
        "sha512-" + rnd(B64, 86) + "==", rnd(HEX, 40), "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0." + rnd(ALNUM, 43),
    ])
    def test_examples_and_ordinary_text_are_quiet(self, text):
        assert scan(diff_of("config.py", f"VALUE = '{text}'")) == []

    def test_firebase_web_key_is_meant_to_be_public(self):
        key = KEYS["Google API key"]
        assert scan(diff_of("src/fb.ts", f"const firebaseConfig = {{\n  apiKey: '{key}',\n}};")) == []
        assert scan(diff_of("src/fb.ts", f"const c = {{ apiKey: '{key}',\n  authDomain: 'x.firebaseapp.com' }};")) == []
        assert scan(diff_of("android/app/google-services.json", f'"current_key": "{key}"')) == []
        assert kinds(diff_of("app/gemini.py", f"KEY = '{key}'")) == ["Google API key"]


    def test_firebase_named_only_next_to_the_change(self):
        key = KEYS["Google API key"]
        assert scan("diff --git a/c.ts b/c.ts\n--- a/c.ts\n+++ b/c.ts\n@@ -1,3 +1,3 @@\n"
                    f" const firebaseConfig = {{\n-  apiKey: 'old',\n+  apiKey: '{key}',\n }};\n") == []

    def test_longer_gitlab_token(self):
        token = "glpat" + "-" + rnd(ALNUM, 34) + ".01." + rnd("0123456789abcdefghij", 9)
        assert kinds(diff_of(".env", f"T={token}")) == ["GitLab token"]

    @pytest.mark.parametrize("start", ["b", "p"])
    @pytest.mark.parametrize("first, second", [(13, 13), (14, 13), (13, 14), (14, 14)])
    def test_slack_ids_of_13_and_14_digits(self, start, first, second):
        token = "-".join(["xox" + start, rnd("3456789", first), rnd("3456789", second, seed=8), rnd(ALNUM, 24)])
        assert kinds(diff_of(".env", f"T={token}")) == ["Slack token"]

    def test_slack_user_token_with_three_ids(self):
        token = "-".join(["xox" + "p", *(rnd("3456789", 14, seed=i) for i in range(3)), rnd(HEX, 32)])
        assert kinds(diff_of(".env", f"T={token}")) == ["Slack token"]


class TestPrivateKeys:
    @pytest.mark.parametrize("kind, first, found", [
        ("", "", True), ("OPENSSH ", key_scan._OPENSSH_OPEN, True),
        ("OPENSSH ", "b3BlbnNzaC1rZXktdjEAAAAACmFlczI1Ni1jdHI", False), ("ENCRYPTED ", "", False)])
    def test_replaced_in_place(self, kind, first, found):
        """The first lines of the key stay, so git shows them as unchanged."""
        old, new = pem(kind, first).split("\n"), [rnd(B64, 64, seed=s) for s in (21, 22, 23)]
        keep = 2 if first else 1
        diff = ("diff --git a/s.pem b/s.pem\n--- a/s.pem\n+++ b/s.pem\n@@ -1,6 +1,6 @@\n"
                + "".join(f" {x}\n" for x in old[:keep]) + "".join(f"-{x}\n" for x in old[keep:-1])
                + "".join(f"+{x}\n" for x in new) + f" {old[-1]}\n")
        assert [(f["kind"], f["line"]) for f in scan(diff)] == ([("Private key", 1)] if found else [])

    def test_added_after_a_key_that_stays(self):
        assert scan("diff --git a/s.txt b/s.txt\n--- a/s.txt\n+++ b/s.txt\n@@ -1,6 +1,7 @@\n"
                    + "".join(f" {x}\n" for x in pem().split("\n")) + "+" + rnd(B64, 64, seed=9) + "\n") == []

    @pytest.mark.parametrize("kind, first", [("", ""), ("RSA ", ""), ("EC ", ""),
                                             ("OPENSSH ", key_scan._OPENSSH_OPEN)])
    def test_found_at_its_first_line(self, kind, first):
        found = scan(diff_of("deploy/server.pem", "# host key\n" + pem(kind, first)))
        assert [(f["kind"], f["line"]) for f in found] == [("Private key", 2)]

    def test_on_one_line_of_json(self):
        assert kinds(diff_of("sa.json", json.dumps({"private_key": pem()}))) == ["Private key"]

    @pytest.mark.parametrize("text", [
        pem("ENCRYPTED "),
        (PEM % "RSA ") + "\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,00\n\n" + rnd(B64, 64),
        pem("OPENSSH ", "b3BlbnNzaC1rZXktdjEAAAAACmFlczI1Ni1jdHI"),
        pem().replace("PRIVATE", "PUBLIC"),
        (PEM % "") + "\n...\n" + (PEM_END % ""),
        "if line.startswith('" + (PEM % "") + "'):\n    return True",
        PEM % "",
    ])
    def test_protected_public_or_only_named(self, text):
        assert scan(diff_of("deploy/key.txt", text)) == []

    @pytest.mark.parametrize("path", ["tests/certs/server.pem", "test/key.pem", "pkg/testdata/k.pem", "x/crypto_vectors/rsa/k.pem",
                                      "src/__tests__/k.pem", "fixtures/id_rsa", "server_test.go", "k.test.ts"])
    def test_test_keys_are_quiet_but_tokens_are_not(self, path):
        assert scan(diff_of(path, pem())) == []
        assert kinds(diff_of(path, GITHUB)) == ["GitHub token"]


class TestReadingTheDiff:
    def test_only_added_lines_and_their_numbers(self):
        diff = ("diff --git a/a.env b/a.env\n--- a/a.env\n+++ b/a.env\n@@ -5,3 +5,3 @@ x\n"
                f" A={KEYS['npm token']}\n-B={KEYS['Pulumi token']}\n+B={GITHUB}\n C=1\n"
                f"@@ -40 +40,2 @@\n D=1\n+E={KEYS['GitLab token']}\n")
        assert [(f["kind"], f["line"]) for f in scan(diff)] == [("GitHub token", 6), ("GitLab token", 41)]

    def test_counts_by_file_and_kind(self):
        diff = diff_of("a.env", f"A={GITHUB}\nB={GITHUB}") + diff_of("b.env", f"A={GITHUB}")
        assert [(f["path"], f["line"], f["count"]) for f in scan(diff)] == [("a.env", 1, 2), ("b.env", 1, 1)]

    @pytest.mark.parametrize("chunk", [1, 7, 64, 4096])
    def test_same_result_however_it_arrives(self, chunk):
        diff = diff_of("a.env", f"A={GITHUB}") + diff_of("d/k.pem", pem()) + diff_of("ü b.env", KEYS["npm token"])
        assert scan(diff, chunk=chunk) == scan(diff)
        assert len(scan(diff)) == 3

    def test_content_that_looks_like_a_header(self):
        """A committed patch file: its own headers are content here."""
        inner = diff_of("inner.py", f"A={GITHUB}")
        found = scan(diff_of("fix.patch", inner) + diff_of("z.env", "A=1"))
        assert [f["path"] for f in found] == ["fix.patch"]

    def test_no_newline_at_the_end(self):
        """git's note about it is on neither side, so it counts for no line."""
        note = "\\ No newline at end of file\n"
        diff = (f"diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1 +1,2 @@\n-x\n{note}+y\n+A={GITHUB}\n{note}"
                + diff_of("b.env", KEYS["npm token"]) + note + diff_of("c.env", KEYS["Pulumi token"]))
        assert [(f["path"], f["line"]) for f in scan(diff)] == [("a", 2), ("b.env", 1), ("c.env", 1)]

    def test_empty_lines_without_their_space(self):
        diff = f"diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1,3 +1,4 @@\n x\n\n+T={GITHUB}\n y\n"
        assert [f["line"] for f in scan(diff)] == [3]

    def test_conflicts_of_a_merge(self):
        diff = ("diff --cc a.env\nindex 1,2..3\n--- a/a.env\n+++ b/a.env\n@@@ -1,2 -1,2 +1,3 @@@\n"
                f"  X=1\n- T=a\n -T=b\n++T={GITHUB}\n+ P={KEYS['npm token']}\n"
                + diff_of("b.env", KEYS["Pulumi token"]))
        assert [(f["path"], f["line"], f["kind"]) for f in scan(diff)] == [
            ("a.env", 2, "GitHub token"), ("b.env", 1, "Pulumi token")]

    def test_a_big_file_leaves_room_for_the_rest(self):
        big = diff_of("data.csv", "\n".join(["1,2,3,4,5,6,7,8,9"] * 350_000))
        assert [f["path"] for f in scan(big + diff_of("z.env", GITHUB), chunk=65536)] == ["z.env"]

    def test_each_commit_starts_anew(self):
        s = key_scan.KeyScan()
        s.start("aaaaaaa")
        s.feed(b"diff --git a/big b/big\n--- a/big\n+++ b/big\n@@ -0,0 +1,900 @@\n+half a li")  # read cut short
        s.start("bbbbbbb")
        s.feed(diff_of("b.env", GITHUB).encode())
        s.close()
        assert [(f["commit"], f["path"], f["line"]) for f in s.findings] == [("bbbbbbb", "b.env", 1)]

    def test_third_party_code_is_left_out(self):
        for d in ("node_modules", "vendor", "x/third_party"):
            assert scan(diff_of(f"{d}/lib.js", GITHUB)) == []

    def test_windows_line_ends_and_odd_bytes(self):
        data = diff_of("a.env", f"A={GITHUB}\r").encode().replace(b"A=", b"\xff\xfeA=")
        s = key_scan.KeyScan()
        s.feed(data)
        s.close()
        assert [f["kind"] for f in s.findings] == ["GitHub token"]

    def test_bounded(self):
        s = key_scan.KeyScan()
        started = time.monotonic()
        s.feed(b"diff --git a/big b/big\n--- /dev/null\n+++ b/big\n@@ -0,0 +1 @@\n+")
        for _ in range(400):
            s.feed(b"ghp_AKIAsk-ant-" * 4000)
        s.close()
        assert len(s._pending) <= key_scan._MAX_LINE
        assert time.monotonic() - started < 10

    def test_every_format_is_quick_on_long_lines(self):
        for seed in ("eyJ", "glc_eyJ", "sntrys_eyJ", "pypi-AgEIcHlwaS5vcmc", "sk-proj-", "a.", "8Q~", "xoxb-1", "xapp-1-A-"):
            started = time.monotonic()
            scan(diff_of("a.js", seed * (200_000 // len(seed))))
            assert time.monotonic() - started < 5, seed

    def test_a_fault_ends_only_the_scan(self):
        class Keeper:
            seen, got = 3, b""
            def feed(self, data): self.got += data
            def result(self): return self.got
        class Broken:
            def feed(self, data): raise ValueError
        both = key_scan.WithKeyScan(Keeper(), Broken())
        both.feed(b"ab")
        both.feed(b"c")
        assert both.result() == b"abc" and both.seen == 3


def told(stderr):
    """Nothing of a key may reach the message."""
    for key in KEYS.values():
        assert key not in stderr and key[8:20] not in stderr
    return stderr


def commit(repo, env, files, command="git commit -m change"):
    for name, content in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)
    git(repo, "add", "-A", "-f")
    out = git(repo, "commit", "-m", "change")
    rc, so, se = run_hook(bash_payload(repo, command, out), env)
    return rc, metrics_of(so), told(se), json.loads(so.strip().splitlines()[-1]).get("rewakeSummary", "")


def test_more_places_than_are_listed():
    found = scan("".join(diff_of(f"e{i:02}.env", GITHUB) for i in range(14)))
    vulns = key_scan.as_vulns(found)
    assert len(vulns) == key_scan.MAX_FINDINGS + 1
    assert vulns[-1]["vulnerableCode"] == "4 more keys, in e10.env, e11.env, e12.env, e13.env"


class TestCommitHook:
    def test_every_commit_of_one_command(self, env, gateway, workspace):
        _, repo = workspace
        (repo / ".env").write_text(GITHUB)
        git(repo, "add", "-A", "-f")
        out = git(repo, "commit", "-m", "one")
        _, out2 = commit_file(repo, "app.py", "x = 1\n", msg="two")
        rc, so, se = run_hook(bash_payload(repo, "git commit -m one && git commit -m two", out + out2), env)
        assert rc == 2 and metrics_of(so)["keys_found"] == 1 and "GitHub token on line 1" in se

    def test_key_written_while_resolving_a_merge(self, env, gateway, workspace):
        _, repo = workspace
        commit_file(repo, "a.env", "T=base\n")
        git(repo, "checkout", "-q", "-b", "side")
        commit_file(repo, "a.env", "T=side\n")
        git(repo, "checkout", "-q", "main")
        commit_file(repo, "a.env", "T=main\n")
        subprocess.run(["git", "merge", "side"], cwd=repo, capture_output=True)
        (repo / "a.env").write_text(f"T={GITHUB}\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "merge")
        rc, so, se = run_hook(bash_payload(repo, "git commit -q -m merge", ""), env)
        assert "GitHub token on line 1" in se and rc == 2

    def test_env_file_alone(self, env, gateway, workspace):
        _, repo = workspace
        rc, m, se, summary = commit(repo, env, {".env": f"A=1\nGITHUB_TOKEN={GITHUB}\n"})
        assert rc == 2 and m["keys_found"] == 1 and m["skip_reason"] == 30
        assert "GitHub token on line 2" in se and ".env" in se and "[CRITICAL]" in se
        assert summary == "Commit security review found: Hardcoded Secrets in .env"
        assert gateway.requests == []  # nothing of the file was sent

    def test_without_credentials(self, env, gateway, workspace):
        _, repo = workspace
        env = {k: v for k, v in env.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        rc, m, se, _ = commit(repo, env, {".env": GITHUB, "app.py": VULN_PY})
        assert rc == 2 and m["keys_found"] == 1 and m["skip_reason"] == 22 and "GitHub token" in se
        rc, m, se, _ = commit(repo, env, {"app.py": VULN_PY + "# 2\n"})
        assert rc == 0 and m["skip_reason"] == 22 and "keys_found" not in m and se == ""

    def test_model_reviews_off(self, env, gateway, workspace):
        _, repo = workspace
        rc, m, se, _ = commit(repo, {**env, "ENABLE_CODE_SECURITY_REVIEW": "0"}, {".env": GITHUB})
        assert rc == 2 and m["keys_found"] == 1 and "GitHub token" in se

    @pytest.mark.parametrize("off", ["ENABLE_KEY_SCAN", "ENABLE_COMMIT_REVIEW"])
    def test_switches(self, env, gateway, workspace, off):
        _, repo = workspace
        rc, m, se, _ = commit(repo, {**env, off: "0"}, {".env": GITHUB})
        assert rc == 0 and "keys_found" not in m and se == ""

    def test_next_to_a_clean_review(self, env, gateway, workspace):
        _, repo = workspace
        rc, m, se, _ = commit(repo, env, {".env": GITHUB, "app.py": "x = 1\n"})
        assert rc == 2 and m["vulns_found"] == 0 and m["keys_found"] == 1 and "GitHub token" in se
        assert "sg-reviewed-shas" in [p.name for p in (repo / ".git").iterdir()]

    def test_next_to_a_failed_review(self, env, gateway, workspace):
        _, repo = workspace
        gateway.status = 401
        rc, m, se, _ = commit(repo, env, {".env": GITHUB, "app.py": VULN_PY})
        assert rc == 2 and m["review_failed"] is True and m["api_error"] == 401
        assert "GitHub token" in se and "did not complete: the API rejected" in se
        assert not (repo / ".git" / "sg-reviewed-shas").exists()

    def test_amend_that_takes_the_key_out(self, env, gateway, workspace):
        _, repo = workspace
        commit(repo, env, {".env": GITHUB, "app.py": "x = 1\n"})
        (repo / ".env").write_text("A=1\n")
        git(repo, "add", "-A", "-f")
        out = git(repo, "commit", "--amend", "-m", "change")
        rc, so, se = run_hook(bash_payload(repo, "git commit --amend -m change", out), env)
        assert rc == 0 and "keys_found" not in metrics_of(so) and se == ""

    def test_said_once_for_a_commit(self, env, gateway, workspace):
        """`git commit -q` prints nothing, so the next one looks at both commits."""
        _, repo = workspace
        env = {**env, "ENABLE_CODE_SECURITY_REVIEW": "0"}
        for name, found in ((".env", True), (".env.2", True), ("c.txt", False)):
            (repo / name).write_text(GITHUB if found else "x")
            git(repo, "add", "-A", "-f")
            git(repo, "commit", "-q", "-m", "change")
            rc, so, se = run_hook(bash_payload(repo, "git commit -q -m change", ""), env)
            assert (rc == 2, metrics_of(so).get("keys_found", 0)) == (found, int(found)), name
            assert se.count("GitHub token on line") == int(found)

    def test_old_key_next_to_a_change_is_quiet(self, env, gateway, workspace):
        _, repo = workspace
        commit(repo, {**env, "ENABLE_KEY_SCAN": "0"}, {".env": f"A=1\nT={GITHUB}\n"})
        rc, m, se, _ = commit(repo, env, {".env": f"A=2\nT={GITHUB}\n"})
        assert rc == 0 and "keys_found" not in m


def test_said_once_where_the_model_found_it_too(env, gateway, workspace):
    _, repo = workspace
    gateway.reply = json.dumps({"hasVulnerabilities": True, "vulnerabilities": [
        {**STUB_VULN, "filePath": "app.py", "category": "Hardcoded Secrets", "vulnerableCode": f"T = '{GITHUB}'"},
        {**STUB_VULN, "filePath": "app.py", "category": "Hardcoded Secrets", "vulnerableCode": "PASSWORD = 'x'"},
        {**STUB_VULN, "filePath": "app.py", "category": "Missing Token Verification"},
        {**STUB_VULN, "filePath": "app.py", "category": "Command Injection"}]})
    rc, m, se, _ = commit(repo, env, {"app.py": f"T = '{GITHUB}'\n" + VULN_PY})
    assert rc == 2 and m["vulns_found"] == 4 and "PASSWORD = 'x'" in se and "Missing Token Verification" in se and m["keys_found"] == 1
    assert "GitHub token on line 1" in se and "T = '" not in se and "Command Injection" in se


def test_private_key_quoted_by_the_model_is_not_repeated(env, gateway, workspace):
    _, repo = workspace
    line = json.dumps({"private_key": pem()})
    gateway.reply = json.dumps({"hasVulnerabilities": True, "vulnerabilities": [
        {**STUB_VULN, "filePath": "sa.json", "category": "Hardcoded Secrets", "vulnerableCode": line[:60]}]})
    rc, m, se, _ = commit(repo, env, {"sa.json": line})
    assert rc == 2 and m["keys_found"] == 1 and "Private key on line 1" in se and "BEGIN" not in se


@pytest.mark.parametrize("kind", ["GitHub token", "Slack token"])
def test_another_problem_in_the_key_s_line_is_still_told(env, gateway, workspace, kind):
    _, repo = workspace
    line = f'subprocess.call("curl -H \'Authorization: Bearer {KEYS[kind]}\' https://x/" + user, shell=True)'
    gateway.reply = json.dumps({"hasVulnerabilities": True, "vulnerabilities": [
        {**STUB_VULN, "filePath": "app.py", "category": "Command Injection", "vulnerableCode": line},
        {**STUB_VULN, "filePath": "app.py", "category": "Hardcoded API Token", "vulnerableCode": line}]})
    rc, m, se, _ = commit(repo, env, {"app.py": "import subprocess\n" + line + "\n"})
    assert rc == 2 and m["keys_found"] == 1 and f"{kind} on line 2" in se
    assert "Command Injection" in se and se.count("Bearer [key]") == 2
    assert KEYS[kind] not in se


@pytest.mark.parametrize("code, category, kept", [
    ("T = '{k}'", "Hardcoded Secrets", False),
    ("+  const token = \"{k}\";", "Hardcoded API Token", False),
    ("private static final String TOKEN = \"{k}\";", "Exposed Credentials", False),
    ('{{"token": "{k}"}}', "Hardcoded Secrets", False),
    ("{k}", "Hardcoded Secrets", False),
    ("const t: string = \"{k}\";", "Hardcoded Secrets", False),
    ("os.environ['T'] = '{k}'", "Hardcoded Secrets", False),
    ("    return '{k}'", "Hardcoded Secrets", False),
    ("T = '{k}'  # prod", "Hardcoded Login Credentials", False),
    ("T = '{k}'; DB_PASSWORD = 'hunter2'", "Hardcoded Secrets", True),
    ("T = '{k}'\nDB_PASSWORD = 'hunter2'", "Hardcoded Secrets", True),
    ("DB_PASSWORD = 'hunter2'\nT = '{k}'", "Hardcoded Secrets", True),
    ("log.info('token {k}')", "Secrets/PII in Logs, URLs, or Errors", True),
    ("T = '{k}'", "Secrets/PII in Logs, URLs, or Errors", True),
    ("T = '{k}'", "Command Injection", True),
    ("T = '{other}'", "Hardcoded Secrets", True),
])
def test_only_the_same_finding_is_left_out(code, category, kept):
    found = scan(diff_of("app.py", GITHUB))
    code = code.format(k=GITHUB, other=KEYS["Slack token"])
    v = {**STUB_VULN, "filePath": "app.py", "category": category, "vulnerableCode": code,
         "fix": f"Remove {GITHUB} and read it from the environment"}
    rest = key_scan.merge(found, [v])[1:]
    assert len(rest) == int(kept)
    assert GITHUB not in str(rest) and KEYS["Slack token"] not in str(rest)
    assert all(v["filePath"] == "app.py" and "hunter2" in v["vulnerableCode"] or "hunter2" not in code for v in rest)


def test_code_after_a_private_key_that_was_cut_short():
    head = PEM % ""
    body = rnd(B64, 64, seed=1)
    for start in (f"{head}\n{body}", f"{head}\nMIIE...", f"{head}...", f"{head}\\n{body}\\n{body[:30]}..."):
        assert key_scan.without_keys(f"K = '{start}'\nDB_PASSWORD = 'x'") == "K = '[key]'\nDB_PASSWORD = 'x'", start
    assert key_scan.without_keys(f"K = '{head}\n{body}\n{body[:9]}") == "K = '[key]"
    for join in ('\\n" +\n    "', '",\n  "', '"\n"', '\\n" . "'):
        assert key_scan.without_keys(f'K = "{join.join([head, body, body])}";\nrun(x)') == 'K = "[key]";\nrun(x)', join
        assert key_scan.without_keys(f'K = "{join.join([head, body, body[:9]])}') == 'K = "[key]', join
    for code in (f"if pem.startswith('{head}'): os.system(cmd + user)", f"Reject what starts with {head}, and verify it.",
                 f"a.index('{head}') + f(b); c = a.index('{PEM_END % ''}')"):
        assert key_scan.without_keys(code) == code


def test_key_in_a_file_past_the_listed_ones_is_not_repeated():
    found = scan("".join(diff_of(f"e{i:02}.env", GITHUB) for i in range(14)))
    said = key_scan.merge(found, [{**STUB_VULN, "filePath": "e13.env", "vulnerableCode": f"T = '{GITHUB}'"}])
    assert GITHUB not in str(said) and said[-1]["vulnerableCode"] == "T = '[key]'"


def test_later_reviews_know_the_key_and_nothing_more(hook_env, stub_api, workspace):
    _, repo = workspace
    rc, *_ = commit(repo, hook_env, {"app.py": f"T = '{GITHUB}'\n"})
    assert rc == 2
    stub_api.vulns = [{**STUB_VULN, "filePath": "app.py", "category": "Hardcoded Secrets", "vulnerableCode": "PASSWORD = 'x'"}]
    rc, _, se, _ = commit(repo, hook_env, {"app.py": f"T = '{GITHUB}'\nPASSWORD = 'x'\n"})
    assert rc == 2 and "PASSWORD = 'x'" in se
    assert "app.py [Hardcoded GitHub token]: only the GitHub token on line 1" in stub_api.bodies[-1]
    assert "app.py [Hardcoded Secrets]" not in stub_api.bodies[-1]


def test_key_told_before_is_not_quoted_later(hook_env, stub_api, workspace):
    _, repo = workspace
    commit(repo, hook_env, {"app.py": f"T = '{GITHUB}'\n"})
    stub_api.vulns = [{**STUB_VULN, "filePath": "app.py", "category": "Hardcoded Secrets", "vulnerableCode": f"T = '{GITHUB}'"}]
    rc, m, se, _ = commit(repo, hook_env, {"app.py": f"T = '{GITHUB}'\nx = 1\n"})
    assert rc == 2 and "keys_found" not in m and "T = '[key]'" in se


def test_key_in_an_earlier_commit_of_the_command(env, gateway, workspace):
    _, repo = workspace
    (repo / ".env").write_text(GITHUB)
    git(repo, "add", "-A", "-f")
    out = git(repo, "commit", "-m", "one")
    first = git(repo, "rev-parse", "HEAD").strip()[:7]
    _, out2 = commit_file(repo, "app.py", "x = 1\n", msg="two")
    rc, _, se = run_hook(bash_payload(repo, "git commit -m one && git commit -m two", out + out2), env)
    assert rc == 2 and f"GitHub token on line 1, in commit {first}" in se
    assert "a rebase" in se and "amend it so" not in se


def test_another_commit_made_before_the_message(env, gateway, workspace):
    _, repo = workspace
    (repo / ".env").write_text(GITHUB)
    git(repo, "add", "-A", "-f")
    out = git(repo, "commit", "-m", "one")
    first = git(repo, "rev-parse", "HEAD").strip()[:7]
    commit_file(repo, "app.py", "x = 1\n", msg="two")
    rc, _, se = run_hook(bash_payload(repo, "git commit -m one", out), env)
    assert rc == 2 and f"GitHub token on line 1, in commit {first}" in se and "a rebase" in se


@pytest.mark.parametrize("branch, push, told", [(False, "", False), (True, "", True), (False, "git push && ", True)])
def test_commit_replaced_by_the_same_command(env, gateway, workspace, branch, push, told):
    _, repo = workspace
    (repo / "app.py").write_text(f"T = '{GITHUB}'\n")
    git(repo, "add", "-A")
    out = git(repo, "commit", "-m", "one")
    if branch:
        git(repo, "branch", "kept")
    (repo / "app.py").write_text("T = load()\n")
    out += git(repo, "commit", "-a", "--amend", "-m", "one")
    rc, m, se = run_hook(bash_payload(repo, f"git commit -m one && {push}git commit -a --amend -m one", out), env)
    assert (rc, "GitHub token on line 1, in commit" in se) == (2 if told else 0, told)


def test_commits_rebased_by_the_same_command(env, gateway, workspace):
    _, repo = workspace
    start = git(repo, "rev-parse", "HEAD").strip()
    branch = git(repo, "symbolic-ref", "--short", "HEAD").strip()
    (repo / ".env").write_text(GITHUB)
    git(repo, "add", "-A", "-f")
    out = git(repo, "commit", "-m", "one")
    _, out2 = commit_file(repo, "app.py", "x = 1\n", msg="two")
    git(repo, "checkout", "-q", "-b", "theirs", start)
    commit_file(repo, "other.py", "y = 1\n", msg="theirs")
    git(repo, "checkout", "-q", branch)
    git(repo, "rebase", "-q", "theirs")
    rc, _, se = run_hook(bash_payload(
        repo, "git commit -m one && git commit -m two && git rebase -q theirs", out + out2), env)
    assert rc == 2 and "GitHub token on line 1, in commit" in se


def test_keys_past_the_listed_ones_name_their_commits():
    s = key_scan.KeyScan()
    for sha, names in (("last", [f"e{i:02}.env" for i in range(10)]), ("first", ["old.env"])):
        s.start(sha)
        s.feed("".join(diff_of(n, GITHUB) for n in names).encode())
        s.close()
    rest = key_scan.as_vulns(s.findings, "last")[-1]
    assert rest["vulnerableCode"] == "1 more keys, in old.env; some in commit first" and "a rebase" in rest["fix"]


def test_google_key_far_from_firebase():
    key = KEYS["Google API key"]
    gap = "x = 1\n" * 12
    assert kinds(diff_of("a.ts", f"import 'firebase/app'\n{gap}KEY = '{key}'")) == ["Google API key"]
    assert kinds(diff_of("a.ts", f"KEY = '{key}'\n{gap}import 'firebase/app'")) == ["Google API key"]
    found = scan(diff_of("a.ts", f"GEMINI = '{key}'\n{gap}const firebaseConfig = {{\n  apiKey: '{key}',\n}}"))
    assert [(f["line"], f["count"]) for f in found] == [(1, 1)]
    assert scan(diff_of("a.ts", f"import 'firebase/app'\n{gap}const c = {{\n  apiKey: '{key}',\n  authDomain: 'a.b',\n"
                                "  messagingSenderId: '1',\n}")) == []


def test_says_when_it_did_not_read_all():
    for diff, cut in ((diff_of("a.txt", "x = 1"), False),
                      (diff_of("a.txt", "y" * 99 + "\n" + ("x" * 999 + "\n") * 1200), True),
                      (diff_of("a.txt", "x" * (key_scan._MAX_LINE * 2)), True),
                      (diff_of("a.txt", "x" * (key_scan._MAX_LINE + 900)), True),
                      (diff_of("a.txt", "x = 1").replace("+x", "-" + "x" * (key_scan._MAX_LINE * 2) + "\n+x"), False)):
        s = key_scan.KeyScan()
        s.start("c")
        for i in range(0, len(diff), 65536):
            s.feed(diff[i:i + 65536].encode())
        s.close()
        assert s.cut is cut


def test_without_keys():
    for key in KEYS.values():
        assert key_scan.without_keys(f"a = '{key}'; b = 1") == "a = '[key]'; b = 1"
    assert key_scan.without_keys(f"k = \"{pem('RSA ')}\"; b = 1") == 'k = "[key]"; b = 1'
    assert key_scan.without_keys("k = " + pem()[:60]) == "k = [key]"
    assert key_scan.without_keys(None) == "" and key_scan.without_keys("x = 1") == "x = 1"
