# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A file that HEAD holds encrypted stays out of the end-of-turn review while
the work tree has it in plaintext."""
import os

import pytest

from conftest import git, make_repo, metrics_of, run_hook, stop_payload, ups_payload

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
    assert gitutil.plaintext_of_encrypted(str(tmp_path / "repo"), ["a.py"]) == set()


def test_file_without_an_answer_is_left_out(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    monkeypatch.setattr(gitutil, "STORED_ENCRYPTED_TIMEOUT_S", 0)
    monkeypatch.setattr(gitutil, "GIT_CMD", ["sleep", "30"])
    if os.name != "nt":
        assert gitutil.plaintext_of_encrypted(str(repo), ["app.py"]) == {"app.py"}


@pytest.mark.parametrize("new", ["conf/plain.yaml", "other/settings.py"])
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
