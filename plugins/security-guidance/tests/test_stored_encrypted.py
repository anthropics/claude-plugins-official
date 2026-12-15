# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A file that HEAD holds encrypted stays out of the end-of-turn review while
the work tree has it in plaintext."""
import gzip
import os
import shutil

import pytest

from conftest import (STUB_VULN, edit_payload, git, make_repo, metrics_of, run_hook, stop_payload,
                      ups_payload, write_cli)

import gitutil

PLAIN = "password: PLAINTEXT_42\nport: 1\n"
STARTS = {
    "git-crypt": b"\0GITCRYPT\0\x01\x02\x03",
    "openssl": b"Salted__\x01\x02",
    "transcrypt": b"U2FsdGVkX18kPq\n",
    "ansible": b"$ANSIBLE_VAULT;1.1;AES256\n6162\n",
    "age": b"age-encryption.org/v1\n-> X25519 x\n",
    "age-armor": b"-----BEGIN AGE ENCRYPTED FILE-----\nYWdl\n",
    "pgp": b"-----BEGIN PGP MESSAGE-----\n\nhQ\n",
}


def _repo(tmp_path, stored, name="conf/settings.yaml"):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_bytes(stored)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "stored")
    (repo / name).write_text(PLAIN)  # as decrypted for use
    return repo


def _turn(repo, env, name="conf/settings.yaml", edit="host: PLAINTEXT_43\n"):
    run_hook(ups_payload(repo), env)
    with open(repo / name, "a") as f:
        f.write(edit)
    (repo / "app.py").write_text("import os\nos.system(input())\n")
    return metrics_of(run_hook(stop_payload(repo), env)[1])


@pytest.mark.parametrize("kind", STARTS)
def test_plaintext_of_an_encrypted_file_is_not_sent(tmp_path, hook_env, stub_api, kind):
    m = _turn(_repo(tmp_path, STARTS[kind]), hook_env)
    sent = "".join(stub_api.bodies)
    assert m["files_reviewed"] == 1 and m["encrypted_skipped"] == 1
    assert "os.system" in sent and "PLAINTEXT_4" not in sent


def test_reviewed_again_once_committed_in_plaintext(tmp_path, hook_env, stub_api):
    repo = _repo(tmp_path, STARTS["git-crypt"])
    git(repo, "commit", "-qam", "decrypt")
    m = _turn(repo, hook_env)
    assert m["files_reviewed"] == 2 and "encrypted_skipped" not in m
    assert "PLAINTEXT_43" in "".join(stub_api.bodies)


def test_no_review_when_nothing_else_changed(tmp_path, hook_env, stub_api):
    repo = _repo(tmp_path, STARTS["ansible"])
    run_hook(ups_payload(repo), hook_env)
    (repo / "conf/settings.yaml").write_text(PLAIN + "host: PLAINTEXT_43\n")
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    assert m["skip_reason"] == 7 and not any("PLAINTEXT_4" in b for b in stub_api.bodies)


def test_names_and_sizes(tmp_path):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n", "empty.py": ""})
    names = ["with space.py", "über.py", "dir/last.py"]
    (repo / "dir").mkdir()
    for n in names:
        (repo / n).write_bytes(STARTS["git-crypt"] + os.urandom(300_000))
    (repo / "big.py").write_text("y = 1\n" * 100_000)
    # Only at the start: code may name these.
    (repo / "about.py").write_bytes(b"HEAD = '$ANSIBLE_VAULT;1.1'\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "more")
    asked = ["missing.py", "big.py", "empty.py", "dir", "about.py", "a\nb.py", names[0], "app.py",
             *names[1:]]
    assert gitutil.stored_encrypted(str(repo), asked) == {
        "missing.py": None, "big.py": False, "empty.py": False, "dir": False,
        "about.py": False, "app.py": False, **dict.fromkeys(names, True)}


def test_repository_without_commits(tmp_path, hook_env, stub_api):
    (tmp_path / "repo").mkdir()
    git(tmp_path / "repo", "init", "-q")
    assert gitutil.plaintext_of_encrypted(str(tmp_path / "repo"), ["a.py"]) == (set(), set())


def test_file_without_an_answer_is_told_apart(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    monkeypatch.setattr(gitutil, "STORED_ENCRYPTED_TIMEOUT_S", 0)
    monkeypatch.setattr(gitutil, "GIT_CMD", ["sleep", "30"])
    if os.name != "nt":
        assert gitutil.plaintext_of_encrypted(str(repo), ["app.py"]) == (set(), {"app.py"})


def _cat_file_shim(tmp_path, env, body):
    """An environment whose git runs `body` in place of `cat-file`."""
    d = tmp_path / "shim"
    d.mkdir()
    write_cli(d, "git", (
        "import os, subprocess, sys\n"
        "if 'cat-file' in sys.argv and '--batch' in sys.argv:\n"
        f"    {body}\n"
        f"sys.exit(subprocess.call([{shutil.which('git')!r}, *sys.argv[1:]]))\n"))
    return {**env, "PATH": f"{d}{os.pathsep}{env['PATH']}"}


def _edit_turn(repo, env, name, stop_env=None, tool=True):
    run_hook(ups_payload(repo), env)
    (repo / name).write_text("import os\nos.system(input())\n")
    if tool:  # else as a shell command does
        run_hook(edit_payload(repo, repo / name), env)
    return metrics_of(run_hook(stop_payload(repo), stop_env or env)[1])


@pytest.mark.parametrize("name", ["app.py", "new.py"])
@pytest.mark.parametrize("tool", [True, False])
@pytest.mark.parametrize("interrupted", [False, True])
def test_edits_wait_for_the_next_review_when_git_gives_no_answer(
        tmp_path, hook_env, stub_api, name, tool, interrupted):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    silent = _cat_file_shim(tmp_path, hook_env, "sys.exit(128)")
    if interrupted:  # a turn whose Stop never ran, so that its baseline is kept
        run_hook(ups_payload(repo), hook_env)
        run_hook(edit_payload(repo, repo / "app.py"), hook_env)
    m = _edit_turn(repo, hook_env, name, silent, tool)
    assert (m["skip_reason"], m["encrypted_unknown"]) == (7, 1) and "encrypted_skipped" not in m
    assert not stub_api.calls
    m = _edit_turn(repo, hook_env, "later.py")
    assert m["files_reviewed"] == 2 and "encrypted_unknown" not in m
    assert all(n in "".join(stub_api.bodies) for n in (name, "later.py"))


HALF = (  # answers for app.py, and not for b.py
    "[(sys.stdout.buffer.write(b'0' * 40 + b' blob 3\\nabc\\n'), sys.stdout.flush()) "
    "if b'app.py' in l else os._exit(1) for l in iter(sys.stdin.buffer.readline, b'')]")


@pytest.mark.parametrize("finding", [False, True])
def test_subagent_review_without_every_answer_is_not_the_whole_review(
        tmp_path, hook_env, stub_api, finding):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n", "b.py": "x = 2\n"})
    half = _cat_file_shim(tmp_path, hook_env, HALF)
    stub_api.vulns = [STUB_VULN] if finding else []
    run_hook(ups_payload(repo), hook_env)
    for name in ("app.py", "b.py"):
        (repo / name).write_text("import os\nos.system(input())\n")
        run_hook(edit_payload(repo, repo / name), hook_env)
    m = metrics_of(run_hook(stop_payload(repo, "SubagentStop"), half)[1])
    assert (m["files_reviewed"], m["encrypted_unknown"]) == (1, 1), m
    stub_api.bodies.clear()
    stub_api.vulns = []
    assert metrics_of(run_hook(stop_payload(repo), hook_env)[1])["files_reviewed"] == 2
    assert "b.py" in "".join(stub_api.bodies)


@pytest.mark.parametrize("finding", [False, True])
def test_one_file_waits_while_the_other_is_reviewed(tmp_path, hook_env, stub_api, finding):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n", "b.py": "x = 2\n"})
    half = _cat_file_shim(tmp_path, hook_env, HALF)
    stub_api.vulns = [STUB_VULN] if finding else []
    run_hook(ups_payload(repo), hook_env)
    for name in ("app.py", "b.py"):
        (repo / name).write_text("import os\nos.system(input())\n")
    m = metrics_of(run_hook(stop_payload(repo), half)[1])
    assert (m["files_reviewed"], m["encrypted_unknown"]) == (1, 1), m
    stub_api.bodies.clear()
    stub_api.vulns = []
    _edit_turn(repo, hook_env, "later.py")
    assert all(n in "".join(stub_api.bodies) for n in ("b.py", "later.py"))


def test_they_wait_once_when_git_never_answers(tmp_path, hook_env, stub_api):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    silent = _cat_file_shim(tmp_path, hook_env, "sys.exit(128)")
    assert [_edit_turn(repo, hook_env, f"{n}.py", silent)["encrypted_unknown"]
            for n in "abcd"] == [1, 2, 1, 2]
    assert _edit_turn(repo, hook_env, "e.py")["files_reviewed"] == 1


@pytest.mark.parametrize("cut", ["b'0' * 20", "b'0' * 40 + b' blob 500\\n'",
                                 "b'0' * 40 + b' blob 500\\nabc'"])
def test_answer_that_is_cut_off_counts_as_none(tmp_path, hook_env, stub_api, cut):
    repo = _repo(tmp_path, STARTS["git-crypt"])
    env = _cat_file_shim(
        tmp_path, hook_env, f"sys.stdout.buffer.write({cut}); sys.stdout.flush(); sys.exit(1)")
    run_hook(ups_payload(repo), hook_env)
    (repo / "conf/settings.yaml").write_text(PLAIN + "host: PLAINTEXT_43\n")
    m = metrics_of(run_hook(stop_payload(repo), env)[1])
    assert m["encrypted_unknown"] == 1 and not stub_api.calls


def test_second_request_for_the_rest(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"a.py": "x = 1\n", "b.py": "x = 2\n"})
    asked = []
    real = gitutil.stored_encrypted

    def first_only(root, paths):
        asked.append(list(paths))
        return real(root, paths[:1])
    monkeypatch.setattr(gitutil, "stored_encrypted", first_only)
    assert gitutil.plaintext_of_encrypted(str(repo), ["a.py", "b.py"]) == (set(), set())
    assert asked == [["a.py", "b.py"], ["b.py"]]


def test_git_mv_to_another_folder_and_name(tmp_path, hook_env, stub_api):
    repo = _repo(tmp_path, STARTS["git-crypt"])
    run_hook(ups_payload(repo), hook_env)
    (repo / "deploy").mkdir()
    git(repo, "mv", "conf/settings.yaml", "deploy/values.yaml")
    with open(repo / "deploy/values.yaml", "a") as f:
        f.write("host: PLAINTEXT_43\n")
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    assert m["encrypted_skipped"] == 1 and not stub_api.calls


@pytest.mark.parametrize("stored, gone, new, left_out", [
    ("openssl", "conf/settings.yaml", "conf/plain.yaml", True),
    ("openssl", "conf/settings.yaml", "other/settings.json", True),
    ("age", "conf/settings.yaml.age", "conf/settings.yaml", True),
    # Nothing but a common ending.
    ("openssl", "conf/settings.yaml", "deploy/values.yaml", False),
    ("openssl", "lib/secrets.py", "app/views.py", False),
    ("git-crypt", "secrets/api_key", "secrets/Dockerfile", False),
    ("git-crypt", "api_key", "Makefile", False),
])
def test_new_file_while_an_encrypted_one_is_gone(tmp_path, stored, gone, new, left_out):
    repo = _repo(tmp_path, STARTS[stored], gone)
    (repo / gone).unlink()
    assert gitutil.plaintext_of_encrypted(str(repo), [new]) == ({new} if left_out else set(), set())


@pytest.mark.parametrize("new", ["conf/plain.yaml", "other/settings.py", "deploy/values.yaml"])
@pytest.mark.parametrize("how", ["moved", "git mv"])
def test_renamed_during_the_turn(tmp_path, hook_env, stub_api, how, new):
    repo = _repo(tmp_path, STARTS["ansible"])
    run_hook(ups_payload(repo), hook_env)
    (repo / new).parent.mkdir(exist_ok=True)
    if how == "moved":
        os.rename(repo / "conf/settings.yaml", repo / new)
    else:
        git(repo, "mv", "conf/settings.yaml", new)
    with open(repo / new, "a") as f:
        f.write("host: PLAINTEXT_43\n")
    (repo / "app.py").write_text("import os\nos.system(input())\n")
    (repo / "fresh.js").write_text("eval(x)\n")
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    sent = "".join(stub_api.bodies)
    assert m["encrypted_skipped"] == 1 and m["files_reviewed"] == 2
    assert "os.system" in sent and "eval(x)" in sent and "PLAINTEXT_4" not in sent


# As a tool of the user's own writes it, and SOPS.
NO_MARK = {
    "own": b"\xf1\x8f\x01\x02" + bytes(range(256)),
    "gzip": gzip.compress(PLAIN.encode(), mtime=0),
    "sops": b"password: ENC[AES256_GCM,data:p6w=,iv:aa=,tag:bb=,type:str]\nport: 1\nsops:\n    version: 3\n",
}


@pytest.mark.parametrize("kind", NO_MARK)
def test_encrypted_without_a_mark_at_the_start(tmp_path, hook_env, stub_api, kind):
    m = _turn(_repo(tmp_path, NO_MARK[kind]), hook_env)
    sent = "".join(stub_api.bodies)
    assert m["files_reviewed"] == 1 and m["encrypted_skipped"] == 1
    assert "os.system" in sent and "PLAINTEXT_4" not in sent


@pytest.mark.parametrize("kind", NO_MARK)
@pytest.mark.parametrize("how", ["moved", "git mv"])
def test_that_file_renamed(tmp_path, hook_env, stub_api, how, kind):
    if kind == "sops" and how == "moved":
        pytest.skip("only its own name is looked for")
    repo = _repo(tmp_path, NO_MARK[kind])
    run_hook(ups_payload(repo), hook_env)
    (os.rename if how == "moved" else lambda a, b: git(repo, "mv", str(a), str(b)))(
        repo / "conf/settings.yaml", repo / "conf/plain.yaml")
    (repo / "app.py").write_text("import os\nos.system(input())\n")
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    assert m["files_reviewed"] == 1 and "PLAINTEXT_4" not in "".join(stub_api.bodies)


@pytest.mark.parametrize("before, after", [
    ("name = 'M\u00fcller'\n".encode("latin-1"), "name = 'M\u00fcller'\nx = 1\n".encode("latin-1")),
    ("name = 'M\u00fcller'\n".encode("cp1252"), "name = 'M\u00fcller'\nx = 1\n".encode()),
    ("s = '\u65e5\u672c'\n".encode("shift_jis"), "s = '\u65e5\u672c'\nx = 1\n".encode()),
    ("s = '\u65e5\u672c'\n".encode("utf-16"), "s = '\u65e5\u672c'\nx = 1\n".encode()),
    (b"\x00\xff\x01 = 1\n", b"\x00\xff\x01 = 1\nx = 1\n"),  # still no text
    (NO_MARK["sops"], b"x = 1\n"),  # code that names the mark
    ("# \u65e5\u672c\u8a9e\u306e\u8aac\u660e\nx = 1\n".encode("utf-16"), b"x = 1\n"),
    (("# " + "\u65e5\u672c\u8a9e" * 900).encode("utf-16"), b"x = 1\n"),
    (b"\x7fELF\x02\x01\x01\0" + bytes(range(256)), b"x = 1\n"),
    (b"MZ\x90\0\x03" + bytes(range(256)), b"x = 1\n"),
    (bytes.fromhex("cafebabe00000002") + bytes(range(256)), b"x = 1\n"),
    (bytes.fromhex("cefaedfe07000000") + bytes(range(256)), b"x = 1\n"),
    (bytes.fromhex("cffaedfe0c000001") + bytes(range(256)), b"x = 1\n"),
    (b"#!/bin/sh\nexit\n\0" + bytes(range(256)), b"x = 1\n"),
    (b"\x1b[0m = 1\x1a\xff\n", b"x = 1\n"),
    (("\u65e5" * 4000).encode(), b"x = 1\n"),  # a character is cut at the limit
    (b"", b"x = 1\n"),
])
def test_ordinary_files_are_still_reviewed(tmp_path, before, after):
    repo = _repo(tmp_path, before, "a.py")
    (repo / "a.py").write_bytes(after)
    assert gitutil.plaintext_of_encrypted(str(repo), ["a.py"]) == (set(), set())


def test_picture_replaced_by_code(tmp_path):
    repo = _repo(tmp_path, NO_MARK["own"], "img/Logo.png")
    (repo / "img/Logo.png").unlink()
    assert gitutil.plaintext_of_encrypted(str(repo), ["img/Logo.tsx"]) == (set(), set())


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_pipe_in_place_of_the_file_does_not_hang(tmp_path):
    repo = _repo(tmp_path, NO_MARK["own"], "a.py")
    (repo / "a.py").unlink()
    os.mkfifo(repo / "a.py")
    assert gitutil.plaintext_of_encrypted(str(repo), ["a.py"]) == ({"a.py"}, set())


def test_values_far_into_the_file(tmp_path):
    repo = _repo(tmp_path, b"# text\n" * 1000 + NO_MARK["sops"])
    assert gitutil.plaintext_of_encrypted(str(repo), ["conf/settings.yaml"]) == (
        {"conf/settings.yaml"}, set())


def test_file_with_some_encrypted_values_is_reviewed(tmp_path):
    repo = _repo(tmp_path, NO_MARK["sops"])
    (repo / "conf/settings.yaml").write_bytes(NO_MARK["sops"] + b"more: 1\n")
    assert gitutil.plaintext_of_encrypted(str(repo), ["conf/settings.yaml"]) == (set(), set())


@pytest.mark.parametrize("kind, gone, new, left_out", [
    ("sops", "k8s/s.yaml", "k8s/deploy.yaml", False),
    ("sops", "k8s/s.yaml", "k8s/s.json", True),
    ("sops", "k8s/s.yaml", "other/s.yaml", False),
    ("own", "conf/settings.yaml.gpg", "conf/settings.yaml", True),
    ("own", "conf/settings.enc", "conf/settings.yaml", True),
    ("own", "conf/settings.yaml", "conf/plain.yaml", True),
    ("own", "conf/secrets", "conf/secrets.yaml", True),
    ("own", "conf/secrets.bin", "conf/secrets.yaml", True),
    ("own", "conf/secrets.txt", "conf/secrets.yaml", True),
    ("own", "conf/data.bin", "conf/data.py", False),
    ("own", "src/clip.ts", "src/server.ts", False),
    ("own", "k/s.yaml.aes", "k/s.yaml", True),
    ("own", "k/s.yaml.age", "k/s.yaml", True),
    ("sops", "k/secrets.enc.yaml", "k/secrets.yaml", True),
    ("sops", "k/secrets.yaml.enc", "k/secrets.yaml", True),
    ("sops", "infra/db.enc.yaml", "infra/db.tf", False),
    ("own", "deploy/config.enc", "src/config.py", False),
    ("own", "deploy/config.enc", "deploy/config.py", False),
    ("own", "app/keys.py.enc", "app/keys.py", True),
    ("sops", "k/secrets.yaml", "k/secrets.dec.yaml", True),
])
def test_new_file_while_one_without_a_mark_is_gone(tmp_path, kind, gone, new, left_out):
    repo = _repo(tmp_path, NO_MARK[kind], gone)
    (repo / gone).unlink()
    assert gitutil.plaintext_of_encrypted(str(repo), [new]) == ({new} if left_out else set(), set())


def test_script_that_sops_stored(tmp_path):
    repo = _repo(tmp_path, b'{\n\t"data": "ENC[AES256_GCM,data:p6w=,iv:aa=]"\n}\n', "deploy.sh")
    assert gitutil.plaintext_of_encrypted(str(repo), ["deploy.sh"]) == ({"deploy.sh"}, set())


@pytest.mark.parametrize("name", ["group_vars/secrets.yaml.j2", "chart/secrets.yaml.gotmpl"])
def test_template_with_encrypted_values(tmp_path, name):
    repo = _repo(tmp_path, NO_MARK["sops"], name)
    assert gitutil.plaintext_of_encrypted(str(repo), [name]) == ({name}, set())


def test_one_value_replaced_by_hand(tmp_path):
    stored = b"a: ENC[AES256_GCM,data:p6w=,iv:aa=]\nsops:\n    mac: ENC[AES256_GCM,data:bb=,iv:aa=]\n"
    repo = _repo(tmp_path, stored)
    path = repo / "conf/settings.yaml"
    path.write_bytes(stored.replace(b"a: ENC[AES256_GCM,data:p6w=,iv:aa=]", b"a: PLAINTEXT_42"))
    assert gitutil.plaintext_of_encrypted(str(repo), ["conf/settings.yaml"]) == ({"conf/settings.yaml"}, set())
    path.write_bytes(b"b: ENC[AES256_GCM,data:cc=,iv:aa=]\n" + stored)
    assert gitutil.plaintext_of_encrypted(str(repo), ["conf/settings.yaml"]) == (set(), set())


def test_script_that_names_the_mark(tmp_path):
    repo = _repo(tmp_path, b"T='ENC[AES256_GCM,data:abc'\n", "bin/check")
    (repo / "bin/check").write_text("eval $1\n")
    assert gitutil.plaintext_of_encrypted(str(repo), ["bin/check"]) == (set(), set())


E1 = b"ENC[AES256_GCM,data:p6w=,iv:aa=]"


@pytest.mark.parametrize("name, stored, now, left_out", [
    # One value decrypted, another added.
    ("s.yaml", b"a: %s\nb: %s\n" % (E1, E1), b"a: PLAINTEXT_42\nb: %s\nc: %s\n" % (E1, E1), True),
    ("s.json", b'{\n\t"a": "%s",\n\t"b": "%s"\n}' % (E1, E1), b'{\n\t"a": "PLAINTEXT_42",\n\t"b": "%s",\n\t"c": "%s"\n}' % (E1, E1), True),
    ("s.toml", b"a = \"%s\"\nb = \"%s\"\n" % (E1, E1), b"a = \"PLAINTEXT_42\"\nb = \"%s\"\n" % E1, True),
    ("s.yaml", b"a:\n    - %s\n    - %s\n" % (E1, E1), b"a:\n    - PLAINTEXT_42\n    - %s\n" % E1, True),
    ("s.yaml", b"x:\n  - a: %s\n    b: %s\n" % (E1, E1), b"x:\n  - a: |\n      PLAINTEXT_42\n    b: %s\n" % E1, True),
    # A value removed, and a setting added.
    ("s.yaml", b"a: %s\nb: %s\n" % (E1, E1), b"b: %s\nprivileged: true\n" % E1, False),
    ("s.yaml", b"a: %s\nport: 1\n" % E1, b"a: %s\nport: 2\n" % E1, False),
    ("s.yaml", b"a:\n    - %s\n    - %s\n" % (E1, E1), b"a:\n    - http://h/PLAINTEXT_42\n    - %s\n" % E1, True),
    # An encrypted list item or comment removed, and the same key added elsewhere.
    ("s.yaml", b"a:\n    - %s\n    - %s\n" % (E1, E1), b"a:\n    - %s\n" % E1, False),
    ("s.yaml", b"#%s\na: %s\nport: 1\n" % (E1, E1), b"a: %s\nport: 2\n" % E1, False),
    ("s.yaml", b"data:\n  url: %s\n" % E1, b"data:\n  url: %s\n---\nurl: http://x\n" % E1, False),
    ("s.json", b'{"data": "%s", "port": 1}' % E1, b'{"data": "%s", "port": 2}' % E1, False),
])
def test_which_values_are_in_plaintext(tmp_path, name, stored, now, left_out):
    repo = _repo(tmp_path, stored, name)
    (repo / name).write_bytes(now)
    assert gitutil.plaintext_of_encrypted(str(repo), [name]) == ({name} if left_out else set(), set())


def test_json_with_a_key_named_data_is_no_wholly_encrypted_file(tmp_path):
    repo = _repo(tmp_path, b'{"data": "%s", "port": 1}' % E1, "c/s.json")
    (repo / "c/s.json").unlink()
    assert gitutil.plaintext_of_encrypted(str(repo), ["src/s.py"]) == (set(), set())
