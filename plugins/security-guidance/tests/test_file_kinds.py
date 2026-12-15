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
    "show.text.erb", "a.astro", "show.html+phone.erb", "app/views/passwords/edit.html.erb", "views/password.hbs",
    "ui/html/home.page.tmpl", "base.layout.tmpl", "login-update-password.ftl", "secrets.page.tmpl",
    "nginx.conf.erb", "config.yml.erb", "deploy.sh.erb", "env.js.tmpl", "_form.erb", "views/todo.hbs", "install.j2", "templates/product.quick-view.liquid", "api_key.text.erb",
    "user/auth/forgot_password.tmpl", "password.page.tmpl", "login_token.jinja2", "_csrf_token.erb", "passkey.tmpl",
    "public/.htaccess.j2", "rotate-keys.j2", "bin/setenv.j2", "show.pdf.erb", "welcome.mjml.erb", "show.svg.erb",
    "run.bat", "run.CMD", "a.psm1", "rules.mk", "BUILD.bazel", "a.bzl", "flake.nix", "infra/main.bicep",
    "schema.graphql", "api.proto",
    "deploy/nginx.conf", "httpd.conf", "public/.htaccess", "haproxy.cfg", "Web.config",
    "app/src/main/AndroidManifest.xml", "pom.xml", "go.mod", "CMakeLists.txt",
    "requirements.txt", "requirements-dev.txt", "requirements_dev.txt", "dev-requirements.txt",
    "requirements.in", "requirements.prod.txt", "constraints.txt", "a\\b\\requirements.txt",
    "requirements/production.txt", "requirements/mysql.txt", "requirements-kernel-stage2.txt", "ci-constraints-requirements.txt", "x/requirements/base.in", "requirements-py38.txt", "requirements-dev-gpu.txt",
]


@pytest.mark.parametrize("path", LATER)
def test_reviewed_and_counted(path):
    assert gitutil._is_reviewable_source(path)
    assert gitutil.count_later_kinds([(path, "")]) == 1


@pytest.mark.parametrize("path", [
    "app.py", "a.cpp", "a.ts", "config.yaml", "Dockerfile", "Dockerfile.j2", "auth/Dockerfile.prod.j2", "Makefile.tpl", "bin/deploy", "package.json",
])
def test_reviewed_before_and_not_counted(path):
    assert gitutil._is_reviewable_source(path)
    assert gitutil.count_later_kinds([(path, "")]) == 0


@pytest.mark.parametrize("path", [
    "notes.txt", "README.md", "go.sum", "wg0.conf", "my.cnf", "app.ini", "setup.cfg", "app.config", "data.xml",
    "Info.plist", "logo.svg", "key.pem", "my-requirements-notes.md", "requirements.md", "requirement.txt", "my-requirements-notes.txt",
    "docs/product-requirements.txt", "system_requirements.txt", "docs/base.txt",
    ".env", ".env.j2", ".env.tpl", ".npmrc", "credentials", "id_rsa",
    ".npmrc.j2", "credentials.tmpl", "private_dot_netrc.tmpl", "private_id_rsa.tmpl", "roles/x/.pgpass.j2",
    "wg0.conf.j2", "server.key.tmpl", "my.cnf.j2", "roles/web/.htpasswd.j2", "notes.txt.tpl",
    "wg0.conf.erb", "my.cnf.erb", "server.key.erb", ".htpasswd.erb", "tomcat-users.xml.erb", "notes.txt.hbs", "wg0.conf.mustache",
    "server.pem.njk", "roles/app/templates/env.j2", "pgpass.j2", "netrc.j2", "npmrc.tmpl", "git-credentials.erb", "htpasswd.hbs",
    "env.mustache", "passwords.tmpl", "secrets.j2", "secrets.hbs", "credentials.erb", "api_keys.tpl", "env.production.j2",
    "env.production.hbs", "client.ovpn.j2", "a.service.erb",
    "db.secret.mustache", "users.passwd.hbs", "api_keys.mustache", "db_password.tpl", "envrc.j2", "claude.json.j2", "app_env.j2",
    "terraformrc.j2", "msmtprc.erb", "boto.tmpl", "authinfo.j2", "dotenv.j2", "env_file.j2", "environment.j2", "password.j2", "vault_password.j2", "ldap_password.j2", "ssl_private_key.j2",
    "ssh_host_ed25519_key.j2", "aws_secret_access_key.j2", "kubeconfig.j2", "private_dot_vault-token.tmpl", "dot_zshrc.tmpl",
    "templates/users.htpasswd.conf.liquid", "templates/wg0.conf.liquid", "templates/server.key.liquid", "templates/db.env.liquid",
    "snippets/users.htpasswd.liquid", "templates/index.conf.liquid", "my.ovpn.liquid",
    "app.min.js.tmpl", "LICENSE.tmpl", "README.j2", "CHANGELOG.hbs", "wg0.conf.liquid", ".bashrc.tmpl", "private_dot_netrc.j2",
    "encrypted_private_token.tmpl", "encrypted_dot_config.yaml.tmpl", "deploy_rsa.j2.tmpl",
    "node_modules/x/a.cc", "vendor/a.proto", "gen/a.pb.cc", "lib/user.g.dart", "lib/user.freezed.dart",
    "api.pb.dart", "api.pbgrpc.dart", "Api.pbobjc.m", "api.pb.ex",
])
def test_left_out(path):
    assert not gitutil._is_reviewable_source(path)


@pytest.mark.parametrize("path", ["views/credentials.html.erb", "encrypted_store.py.tmpl", ".tmpl"])
def test_templates_of_other_files_are_read(path):
    assert not gitutil._is_secret_shaped(path)


@pytest.mark.parametrize("path", [
    "credentials.tmpl", "passwords.tmpl", "api_keys.tpl", "secrets.j2",
    "keys/wg0.j2", "secrets/token.tmpl", ".kube/config.tmpl", "keys/wg0.conf.j2", "keys/.wgkey.j2", "secrets/a.erb.j2"])
def test_secret_text_stays_so_as_a_template(path):
    assert gitutil._is_secret_text(path)


@pytest.mark.parametrize("old, new, read", [
    ("deps.txt", "requirements.txt", True), ("nginx.txt", "nginx.conf", True), ("a.txt", "a.cc", True),
    ("requirements.txt", "requirements-dev.txt", False), ("notes.txt.erb", "run.rb", True), ("passwords.txt.erb", "run.rb", False), ("edit.txt", "views/passwords/edit.html.erb", True), ("i.txt", "tokens/index.hbs", True), ("a.txt", "keys/a.conf.j2", False),
    ("a.txt", "b.conf", False)])
def test_text_renamed_to_one_of_them(old, new, read):
    assert gitutil._is_text_turned_code(old, new) is read
    assert not read or not gitutil._is_secret_text(new)


def test_page_with_a_secret_name_that_became_code():
    diff = ("diff --git a/views/api_keys.hbs b/src/ApiKeys.vue\nsimilarity index 90%\nrename from views/api_keys.hbs\n"
            "rename to src/ApiKeys.vue\n--- a/views/api_keys.hbs\n+++ b/src/ApiKeys.vue\n@@ -1 +1,2 @@\n <b>\n+A\n")
    assert [f for f, _ in gitutil.parse_diff_into_files(diff)] == ["src/ApiKeys.vue"]


def test_views_and_interfaces_come_after_code():
    files = [("app/views/a.html.erb", "v"), ("lib/upload.rb", "r"), ("api/auth/a.proto", "p"), ("Dockerfile.prod.j2", "d")]
    assert [f for f, _ in gitutil._prioritize_diff_files(files, 30)[0]] == [
        "lib/upload.rb", "Dockerfile.prod.j2", "app/views/a.html.erb", "api/auth/a.proto"]
    protos = [(f"api/auth/v1/{i}.proto", "\n+x" * 9) for i in range(40)]
    models = [(f"app/models/{i}.py", "\n+x") for i in range(10)]
    assert set(models) <= set(gitutil._prioritize_diff_files(protos + models, 30)[0])


def test_text_renamed_to_code_next_to_many_later_kinds(tmp_path, hook_env, stub_api):
    repo = make_repo(tmp_path / "repo")
    commit_file(repo, "notes.txt", "import os\nos.system(input('renamed-code'))\n" * 5)
    (repo / "notes.txt").rename(repo / "run.py")
    for i in range(35):
        (repo / f"a{i}.cc").write_text(f"int v{i};\n")
    _, said = commit_file(repo, "b.cc", "int b;\n")
    run_hook(bash_payload(repo, "git commit -m change", said), hook_env)
    assert "renamed-code" in stub_api.bodies[-1]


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


@pytest.mark.parametrize("path, named", [
    ("secrets.yaml.gotmpl", 1), ("credentials.json.tmpl", 1), ("secrets.yml", 1),
    ("values.yaml.gotmpl", 0), ("secrets.example.yml.j2", 0)])
def test_templates_count_as_secret_named(path, named):
    assert gitutil._is_reviewable_source(path)
    assert gitutil.count_secret_named([(path, "")]) == named


def test_views_take_no_place_of_other_files():
    views = [(f"app/views/sessions/v{i}.html.erb", "\n+x" * 50) for i in range(40)]
    views += [(f"src/views/auth/v{i}.cshtml", "\n+x" * 50) for i in range(10)]
    models = [(f"app/models/m{i}.rb", "\n+x") for i in range(20)]
    pages = [(f"WEB-INF/views/p{i}.jsp", "\n+x" * 50) for i in range(20)]
    migrations = [(f"db/migrations/a{i}.py", "\n+x") for i in range(5)]
    kept, dropped = gitutil._prioritize_diff_files(migrations + views + models, 30)
    assert set(models) <= set(kept) and not set(migrations) & set(kept) and dropped == 45
    kept, _ = gitutil._prioritize_diff_files(pages + [("app/auth.java", ""), *models], 1)
    assert kept == [("app/auth.java", "")]


def test_server_pages_and_scripts_rank_as_code():
    code = [(f, "\n+x" * 80) for f in (
        "admin/api/upload.ashx", "src/login.jsp", "app/auth/session.phtml", "deploy/auth.sh.j2", "src/pages/api/login.astro")]
    data = [(f"src/locales/l{i}.json", "\n+x") for i in range(30)]
    assert set(code) <= set(gitutil._prioritize_diff_files(data + code, 30)[0])


def test_later_kinds_never_make_a_review_give_up():
    earlier, later = [(f"a{i}.h", "") for i in range(200)], [(f"a{i}.cc", "") for i in range(200)]
    assert gitutil.within_file_limit(earlier + later, 300) == (earlier + later[:100], 100)
    assert gitutil.within_file_limit(later + earlier, 300) == (later[:100] + earlier, 100)
    assert gitutil.within_file_limit(earlier * 2 + later, 300) == (earlier * 2, 200)
    assert gitutil.within_file_limit(earlier + later[:100], 300) == (earlier + later[:100], 0)


def _rename(old, new):
    return (f"diff --git a/{old} b/{new}\nsimilarity index 90%\nrename from {old}\nrename to {new}\n"
            f"--- a/{old}\n+++ b/{new}\n@@ -1 +1,2 @@\n DB_PASSWORD=x\n+A=1\n")


@pytest.mark.parametrize("old, new", [
    ("env.j2", "app.yml"), ("env.j2", "env.sh.j2"), ("secrets.j2", "secrets.yml.j2"), ("secrets.j2", "run.sh"),
    ("secrets.erb", "app.yml.erb"), ("secrets.erb", "app.yml"), ("secrets.erb", "k.py"), ("api_keys.hbs", "conf.rb"),
    ("ssl_private_key.erb", "k.py"), ("ssl_private_key.erb", "Key.vue"), ("db_password.erb", "db.php"), ("pgpass.hbs", "p.js"),
    ("vault_token.liquid", "t.js"), ("env.erb", "env.js"), ("environment.erb", "environment.ts"), ("conf/env.erb", "env.html.erb"), ("env.erb", "Env.vue"),
    ("env.production.erb", "EnvProduction.tsx"), ("env.local.erb", "EnvLocal.vue"), ("terraformrc.erb", "rc.ts"),
    ("api_key.erb", "conf.js"), ("prod.env.erb", "ProdEnv.vue"), ("server.key.erb", "ServerKey.vue"), ("environment.erb", "environment.py"),
    ("db_credentials.erb", "db.php"), ("aws_credentials.erb", "config.js"), ("db_password.erb", "db_password.php")])
def test_secret_template_renamed_to_a_reviewed_name(old, new):
    assert gitutil._is_reviewable_source(new)
    assert gitutil.parse_diff_into_files(_rename(old, new)) == []


@pytest.mark.parametrize("order", [(".h", ".cc"), (".cc", ".h")])
def test_a_large_commit_is_still_reviewed(tmp_path, hook_env, stub_api, order):
    repo = make_repo(tmp_path / "repo")
    for n, ext in enumerate(order):
        for i in range(200):
            (repo / f"{n}_{i}{ext}").write_text(f"int marker_{ext[1:]}_{i};\n")
    _, said = commit_file(repo, "z.h", "int last;\n")
    _, out, _ = run_hook(bash_payload(repo, "git commit -m change", said), hook_env)
    m = metrics_of(out)
    assert m["files_reviewed"] == 30 and m["diff_files_dropped"] == 371, m
    assert "int marker_" in stub_api.bodies[-1]


@pytest.mark.parametrize("old, new", [
    ("views/api_keys.hbs", "src/ApiKeys.vue"), ("app/views/_secrets.erb", "src/Secrets.tsx"),
    ("user-credentials.hbs", "UserCredentials.svelte"), ("passwords.erb", "passwords.html.erb"),
    ("api_keys.mustache", "api_keys.cshtml"), ("welcome.erb", "welcome.py"), ("api_keys.hbs", "api_keys.ejs"),
    ("views/api_key.hbs", "src/ApiKey.vue"), ("environment.hbs", "Environment.vue"), ("credential.erb", "Credential.tsx"),
    ("ssh_key.hbs", "SshKey.vue"), ("app/views/ssh_key.erb", "app/views/ssh_key.html.erb"), ("db_password.erb", "DbPassword.tsx"),
    ("views/api_key.erb", "views/api_key.ejs"), ("ssh_key.hbs", "ssh_key.twig"), ("secret.hbs", "secret.cshtml"),
    ("docs/api-keys.md", "docs/api-keys.html"), ("docs/secrets.md", "docs/secrets.astro"), ("api_keys.hbs", "apiKeys.ts"),
    ("views/ssh_key.erb", "views/ssh_keys.html.erb"), ("ssh_key.hbs", "SshKeyForm.vue"),
    ("environment.hbs", "EnvironmentList.vue"), ("secret.erb", "secrets/show.html.erb"),
    ("first_pass.txt", "first_pass.py"), ("environment.txt", "environment.yml")])
def test_page_renamed_to_another_page(old, new):
    assert [f for f, _ in gitutil.parse_diff_into_files(_rename(old, new))] == [new]
