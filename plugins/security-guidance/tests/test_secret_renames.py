# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A tracked file renamed away from a secret-shaped name stays out of the
Stop review, however the rename reached git."""
import errno
import os
import subprocess

import pytest

from conftest import (
    GIT_ENV, bash_payload, commit_file, git, make_repo, metrics_of, run_hook,
    stop_payload, ups_payload,
)

import diffstate
import gitutil

SECRET_BODY = "".join(f"KEY_{i}=SECRET_VALUE_{i}\n" for i in range(30))
EDIT = "import os\nos.system(input())\n"


def _repo(tmp_path):
    return make_repo(tmp_path / "repo", {"deploy_rsa": SECRET_BODY, "app.py": "x = 1\n"})


def _sent(stub_api):
    return "".join(stub_api.bodies)


def _rename(repo, how):
    if how == "moved":
        os.rename(repo / "deploy_rsa", repo / "settings.py")
        return
    git(repo, "mv", "deploy_rsa", "settings.py")
    if how == "committed":
        git(repo, "commit", "-qm", "rename")
    elif how == "amended":
        git(repo, "commit", "-q", "--amend", "-m", "init, renamed")
        # Edited after the commit, so the file is still part of the turn.
        with open(repo / "settings.py", "a") as f:
            f.write("KEY_NEW=SECRET_VALUE_NEW\n")


@pytest.mark.parametrize("how", ["moved", "staged", "committed", "amended"])
def test_stop_review_leaves_the_renamed_file_out(tmp_path, hook_env, stub_api, how):
    repo = _repo(tmp_path)
    run_hook(ups_payload(repo), hook_env)
    _rename(repo, how)
    (repo / "app.py").write_text(EDIT)
    _rc, stdout, _err = run_hook(stop_payload(repo), hook_env)
    m = metrics_of(stdout)
    assert m.get("skip_reason") is None, m
    assert m.get("files_reviewed") == 1
    # A plain mv is not a rename to git: the old name is listed as deleted.
    assert m.get("secret_renamed") == (None if how == "moved" else 1)
    assert "os.system" in _sent(stub_api)
    assert "SECRET_VALUE" not in _sent(stub_api)


def test_stop_review_with_nothing_but_the_rename_sends_nothing(tmp_path, hook_env, stub_api):
    repo = _repo(tmp_path)
    run_hook(ups_payload(repo), hook_env)
    git(repo, "mv", "deploy_rsa", "settings.py")
    _rc, stdout, _err = run_hook(stop_payload(repo), hook_env)
    assert metrics_of(stdout).get("skip_reason") == 7
    assert stub_api.bodies == []


def test_commit_review_leaves_the_renamed_file_out(tmp_path, hook_env, stub_api):
    repo = _repo(tmp_path)
    git(repo, "mv", "deploy_rsa", "settings.py")
    _sha, out = commit_file(repo, "app.py", EDIT)
    run_hook(bash_payload(repo, "git commit -m change", stdout=out), hook_env)
    assert "os.system" in _sent(stub_api)
    assert "SECRET_VALUE" not in _sent(stub_api)


@pytest.fixture
def git_env(monkeypatch):
    """The suite's git settings for calls made in this process."""
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(gitutil, "_secret_rename_origins", {})
    monkeypatch.setattr(diffstate, "_secret_rename_origins", gitutil._secret_rename_origins)


def test_listings_are_unchanged_and_note_the_secret_origin(tmp_path, git_env):
    repo = make_repo(tmp_path / "repo", {
        "deploy_rsa": SECRET_BODY, "old name.py": SECRET_BODY + "x = 1\n",
        "gone.py": "x = 1\n", "edit.py": "x = 1\n"})
    git(repo, "mv", "deploy_rsa", "settings.py")
    git(repo, "mv", "old name.py", "new name.py")
    git(repo, "rm", "-q", "gone.py")
    (repo / "edit.py").write_text("x = 2\n")
    names = {"settings.py", "new name.py", "gone.py", "edit.py"}
    assert gitutil._git_name_only(str(repo), "HEAD") == names
    assert gitutil._secret_rename_origins == {"settings.py": "deploy_rsa"}
    gitutil._secret_rename_origins.clear()
    assert gitutil._git_status_porcelain(str(repo)) == (names, set())
    assert gitutil._secret_rename_origins == {"settings.py": "deploy_rsa"}


def test_review_set_gains_only_the_origin_of_a_reviewed_file(tmp_path, git_env):
    repo = make_repo(tmp_path / "repo", {
        "deploy_rsa": SECRET_BODY, "old.py": SECRET_BODY + "x = 1\n"})
    git(repo, "mv", "deploy_rsa", "settings.py")
    git(repo, "mv", "old.py", "new.py")
    paths, _base, root, _untracked, metrics = diffstate.compute_v2_review_set(str(repo), None, None, {})
    assert sorted(os.path.relpath(p, root) for p in paths) == ["deploy_rsa", "new.py", "settings.py"]
    assert metrics["dirty_now_count"] == 2 and metrics["review_set_count"] == 3
    assert metrics["secret_renamed"] == 1


def test_origin_still_pairs_beside_a_nested_repo_and_a_split_path_list(
        tmp_path, git_env, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"deploy_rsa": SECRET_BODY, "app.py": "x = 1\n"})
    make_repo(repo / "nested", {"inner.py": "y = 1\n"})
    git(repo, "mv", "deploy_rsa", "settings.py")
    (repo / "app.py").write_text(EDIT)
    (repo / "a_much_longer_module_name.py").write_text("y = 1\n")
    (repo / "another_quite_long_module_name.py").write_text("y = 2\n")
    for i in range(20):
        (repo / f"note{i:02d}.txt").write_text("x\n")
    paths, base, root, untracked, metrics = diffstate.compute_v2_review_set(str(repo), None, None, {})
    names = [os.path.relpath(p, root) for p in paths]
    assert "deploy_rsa" in names and "settings.py" in names
    assert not any(n.startswith("nested") for n in names)
    assert metrics["secret_renamed"] == 1

    # The OS refuses the one command that holds every path, so the paths go
    # out in several: the old name has to be in the one with the new name.
    real_popen = subprocess.Popen
    limit = sum(len(a) + 1 for a in gitutil.GIT_CMD) + 220
    diffs = []

    def popen(cmd, *args, **kwargs):
        if sum(len(a) + 1 for a in cmd) > limit:
            raise OSError(errno.E2BIG, "Argument list too long")
        if "diff" in cmd:
            diffs.append(cmd)
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(gitutil, "_MAX_PATH_ARGS_BYTES", 80)
    diff = gitutil.get_git_diff(root, base, paths=paths, untracked_paths=untracked)
    assert len(diffs) > 1 and all("deploy_rsa" in c for c in diffs)
    reviewed = gitutil.parse_diff_into_files(diff)
    assert sorted(f for f, _ in reviewed) == [
        "a_much_longer_module_name.py", "another_quite_long_module_name.py", "app.py"]
    assert "SECRET_VALUE" not in "".join(d for _, d in reviewed)


KEY_FILES = ("server.pem", "tls/server.key", "prod.env", "env.production", "cfg/app.env.local", "store.JKS",
             "server.key.erb", "prod.env.j2", "api_keys.txt", "private.asc", "client.ovpn",
             "env.production.local", "server.key.bak", "password.txt", "prod.env.txt", "id_rsa.txt",
             "id_rsa.bak", "github_token.txt", "access-token.txt")


@pytest.mark.parametrize("old", [*KEY_FILES, "ssl_private_key.erb"])
@pytest.mark.parametrize("how", ["moved", "staged", "committed"])
@pytest.mark.parametrize("edited", [False, True])
def test_key_file_under_a_code_name_is_left_out(tmp_path, hook_env, stub_api, old, how, edited):
    repo = make_repo(tmp_path / "repo", {old: SECRET_BODY, "app.py": "x = 1\n"})
    run_hook(ups_payload(repo), hook_env)
    if how == "moved":
        os.rename(repo / old, repo / "settings.py")
    else:
        git(repo, "mv", old, "settings.py")
    if edited:
        with open(repo / "settings.py", "a") as f:
            f.write("x = 1\n")
    if how == "committed":
        git(repo, "commit", "-qam", "rename")
    (repo / "app.py").write_text(EDIT)
    m = metrics_of(run_hook(stop_payload(repo), hook_env)[1])
    assert m["files_reviewed"] == 1, m
    assert "os.system" in _sent(stub_api) and "SECRET_VALUE" not in _sent(stub_api)


@pytest.mark.parametrize("old", KEY_FILES)
def test_commit_review_leaves_a_renamed_key_file_out(tmp_path, hook_env, stub_api, old):
    repo = make_repo(tmp_path / "repo", {old: SECRET_BODY, "app.py": "x = 1\n"})
    git(repo, "mv", old, "settings.py")
    with open(repo / "settings.py", "a") as f:
        f.write("x = 1\n")
    git(repo, "add", "settings.py")
    _sha, out = commit_file(repo, "app.py", EDIT)
    run_hook(bash_payload(repo, "git commit -m change", stdout=out), hook_env)
    assert "os.system" in _sent(stub_api) and "SECRET_VALUE" not in _sent(stub_api)


@pytest.mark.parametrize("old", ["notes.txt", "bypass.txt", "hotkeys.md"])
def test_text_moved_to_a_code_name(tmp_path, hook_env, stub_api, old):
    repo = make_repo(tmp_path / "repo", {old: SECRET_BODY, "app.py": "x = 1\n"})
    run_hook(ups_payload(repo), hook_env)
    git(repo, "mv", old, "settings.py")
    (repo / "app.py").write_text(EDIT)
    run_hook(stop_payload(repo), hook_env)
    assert "os.system" in _sent(stub_api) and "SECRET_VALUE_9" in _sent(stub_api)


@pytest.mark.parametrize("name", [
    "next-env.d.ts", "env.py", "src/env.ts", "app.env.js", "env", "environment.rb", "monkey", "keys.py",
    "key.go", "pem.rs", "env.yaml", "welcome.erb", "env.html.erb", "Dockerfile.env", "Makefile.key",
    "requirements/env.txt", "vendor/x/env.go", "dist/env.js", "docs/env.png", "env.css",
    "monkey.txt", "environment.md", "docs/api-keys.md", "secrets.md", "id_rsa", "notes.bak", "app.py.bak", "tokens.css", "README.md"])
def test_names_that_are_no_key_file(name):
    assert not gitutil._is_key_file(name)


def test_many_deleted_certificates_do_not_stop_the_review(tmp_path, git_env, monkeypatch):
    certs = [f"certs/c{i:03d}.pem" for i in range(60)]
    repo = make_repo(tmp_path / "repo", {"prod.env": SECRET_BODY, **dict.fromkeys(certs, "x\n")})
    git(repo, "mv", "prod.env", "settings.py")
    git(repo, "rm", "-q", *certs)
    for n in "abc":
        (repo / f"{n}.py").write_text(EDIT)
    paths, base, root, untracked, _ = diffstate.compute_v2_review_set(str(repo), None, None, {})
    real_popen = subprocess.Popen
    limit = sum(len(a) + 1 for a in gitutil.GIT_CMD) + 220

    def popen(cmd, *args, **kwargs):
        if sum(len(a) + 1 for a in cmd) > limit:
            raise OSError(errno.E2BIG, "Argument list too long")
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(gitutil, "_MAX_PATH_ARGS_BYTES", 80)
    diff = gitutil.get_git_diff(root, base, paths=paths, untracked_paths=untracked)
    assert sorted(f for f, _ in gitutil.parse_diff_into_files(diff)) == ["a.py", "b.py", "c.py"]


@pytest.mark.parametrize("old", ["signing.p8", "prod.env"])
def test_commit_review_of_a_key_file_that_became_text_first(tmp_path, hook_env, stub_api, old):
    repo = make_repo(tmp_path / "repo", {old: SECRET_BODY, "app.py": "x = 1\n"})
    git(repo, "mv", old, "notes.txt")
    git(repo, "commit", "-qm", "one")
    git(repo, "mv", "notes.txt", "settings.py")
    _sha, out = commit_file(repo, "app.py", EDIT)
    run_hook(bash_payload(repo, "git commit -m change", stdout=out), hook_env)
    assert "os.system" in _sent(stub_api) and "SECRET_VALUE" not in _sent(stub_api)


def test_moved_certificates_do_not_stop_the_review(tmp_path, git_env, monkeypatch):
    certs = [f"certs/c{i:03d}.pem" for i in range(60)]
    repo = make_repo(tmp_path / "repo", {"tls/server.key": SECRET_BODY, **dict.fromkeys(certs, "x\n")})
    git(repo, "mv", "certs", "old_certs")
    git(repo, "mv", "tls/server.key", "settings.py")
    for n in "abc":
        (repo / f"{n}.py").write_text(EDIT)
    paths, _base, root, _untracked, _ = diffstate.compute_v2_review_set(str(repo), None, None, {})
    tried = []

    def run(cmd, timeout, **kwargs):
        tried.append(cmd)
        if len(tried) == 1:
            raise OSError(errno.E2BIG, "Argument list too long")
        return cmd
    monkeypatch.setattr(gitutil, "_MAX_PATH_ARGS_BYTES", 400)
    names = [os.path.relpath(p, root) for p in paths]
    ran = gitutil._run_git_on_review_paths(["diff"], names, 30, run, cwd=root)
    assert all(os.path.join("tls", "server.key") in c for c in ran)
    assert not any("certs" in a for c in ran for a in c)


def test_secret_with_a_text_ending_stops_the_whole_read():
    diff = ("diff --git a/b/.env.txt b/b/.env.txt\ndeleted file mode 100644\n"
            "diff --git a/notes.txt b/run.py\nsimilarity index 100%\nrename from notes.txt\nrename to run.py\n")
    assert gitutil.renamed_into_review(diff) == []


def test_deleted_certificate_does_not_stop_the_whole_read():
    diff = ("diff --git a/old.pem b/old.pem\ndeleted file mode 100644\n"
            "diff --git a/run.txt b/run.py\nsimilarity index 100%\nrename from run.txt\nrename to run.py\n")
    assert gitutil.renamed_into_review(diff) == ["run.py"]


@pytest.mark.parametrize("old", ["cfg/.env", "cfg/server.pem", "cfg/env.production.erb"])
def test_one_renamed_file_is_counted_once(monkeypatch, old):
    monkeypatch.setattr(gitutil, "_secret_shaped_skipped", set())
    assert not gitutil._section_is_reviewable("settings.py", old)
    assert gitutil._secret_shaped_skipped == {old}
