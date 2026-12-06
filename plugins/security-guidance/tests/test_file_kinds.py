# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""Which files the reviews read, by name."""
import pytest

from conftest import (
    bash_payload, commit_file, make_repo, metrics_of, run_hook, stop_payload, ups_payload,
)

import gitutil

LATER = [
    "net/server.cc", "x.cxx", "x.hh", "App.m", "App.mm", "build.gradle.kts", "tool.pyw",
    "lib/main.dart", "lib/a.ex", "a.exs", "cgi/a.pl", "a.pm", "a.lua", "a.R", "a.jl", "a.zig", "a.fs", "a.vb",
    "contracts/Token.sol", "a.vy",
    "app/views/show.html.erb", "a.jsp", "Page.aspx", "Index.cshtml", "a.razor", "a.twig", "a.html.j2", "a.hbs",
    "a.pug", "a.heex", "web/a.tmpl", "chart/_helpers.tpl", "deploy.yaml.tpl", "nginx.conf.j2", "index.html.j2", "run.sh.tmpl",
    "show.text.erb", "a.astro",
    "run.bat", "run.CMD", "a.psm1", "rules.mk", "BUILD.bazel", "a.bzl", "flake.nix", "infra/main.bicep",
    "schema.graphql", "api.proto",
    "deploy/nginx.conf", "httpd.conf", "public/.htaccess", "haproxy.cfg", "Web.config",
    "app/src/main/AndroidManifest.xml", "pom.xml", "go.mod", "CMakeLists.txt",
    "requirements.txt", "requirements-dev.txt", "requirements_dev.txt", "dev-requirements.txt",
    "requirements.in", "requirements.prod.txt", "constraints.txt", "a\\b\\requirements.txt",
]


@pytest.mark.parametrize("path", LATER)
def test_reviewed_and_counted(path):
    assert gitutil._is_reviewable_source(path)
    assert gitutil.count_later_kinds([(path, "")]) == 1


@pytest.mark.parametrize("path", [
    "app.py", "a.cpp", "a.ts", "config.yaml", "Dockerfile", "bin/deploy", "package.json",
])
def test_reviewed_before_and_not_counted(path):
    assert gitutil._is_reviewable_source(path)
    assert gitutil.count_later_kinds([(path, "")]) == 0


@pytest.mark.parametrize("path", [
    "notes.txt", "README.md", "go.sum", "wg0.conf", "my.cnf", "app.ini", "setup.cfg", "app.config", "data.xml",
    "Info.plist", "logo.svg", "key.pem", "my-requirements-notes.md", "requirements.md", "requirement.txt",
    ".env", ".env.j2", ".env.tpl", ".npmrc", "credentials", "id_rsa",
    ".npmrc.j2", "credentials.tmpl", "private_dot_netrc.tmpl", "private_id_rsa.tmpl", "roles/x/.pgpass.j2",
    "wg0.conf.j2", "server.key.tmpl", "my.cnf.j2", "roles/web/.htpasswd.j2", "notes.txt.tpl",
    "encrypted_private_token.tmpl", "encrypted_dot_config.yaml.tmpl", "deploy_rsa.j2.tmpl",
    "node_modules/x/a.cc", "vendor/a.proto", "gen/a.pb.cc", "lib/user.g.dart", "lib/user.freezed.dart",
])
def test_left_out(path):
    assert not gitutil._is_reviewable_source(path)


@pytest.mark.parametrize("path", ["views/credentials.html.erb", "encrypted_store.py.tmpl", ".tmpl"])
def test_templates_of_other_files_are_read(path):
    assert not gitutil._is_secret_shaped(path)


@pytest.mark.parametrize("path", ["credentials.tmpl", "passwords.tmpl", "api_keys.tpl", "secrets.j2"])
def test_secret_text_stays_so_as_a_template(path):
    assert gitutil._is_secret_text(path)


@pytest.mark.parametrize("old, new, read", [
    ("deps.txt", "requirements.txt", True), ("nginx.txt", "nginx.conf", True), ("a.txt", "a.cc", True),
    ("requirements.txt", "requirements-dev.txt", False), ("a.txt", "b.conf", False)])
def test_text_renamed_to_one_of_them(old, new, read):
    assert gitutil._is_text_turned_code(old, new) is read


def test_end_of_turn_review_reads_them(tmp_path, hook_env, stub_api):
    repo = make_repo(tmp_path / "repo")
    run_hook(ups_payload(repo), hook_env)
    (repo / "server.cc").write_text("void f(char *s) { char b[8]; strcpy(b, s); }\n")
    (repo / "wg0.conf").write_text("PrivateKey = not-for-review\n")
    _, out, _ = run_hook(stop_payload(repo), hook_env)
    assert metrics_of(out)["files_reviewed"] == 1 and metrics_of(out)["later_kinds"] == 1
    assert "strcpy" in stub_api.bodies[-1] and "not-for-review" not in "".join(stub_api.bodies)


def test_commit_review_reads_them(tmp_path, hook_env, stub_api):
    repo = make_repo(tmp_path / "repo")
    _, said = commit_file(repo, "requirements.txt", "somepkg @ git+https://example.com/x@main\n")
    _, out, _ = run_hook(bash_payload(repo, "git commit -m change", said), hook_env)
    assert metrics_of(out)["files_reviewed"] == 1 and metrics_of(out)["later_kinds"] == 1
    assert "somepkg" in stub_api.bodies[-1]
    _, said = commit_file(repo, "app.py", "x = 1\n")
    _, out, _ = run_hook(bash_payload(repo, "git commit -m change", said), hook_env)
    assert metrics_of(out)["files_reviewed"] == 1 and "later_kinds" not in metrics_of(out)
