# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""Cryptography mistakes in scripts and configuration, next to ordinary files that get no warning."""
import time

import pytest

import security_reminder_hook as hook

S, O, B, K, R = (
    "server_not_verified", "old_tls_version", "broken_cipher", "weak_key_size", "weak_random_secret")


def fired(path, content):
    return [rule for rule, _ in hook.check_patterns("/p/src/" + path, content)]


BAD = [
    (S, "a.sh", "curl -k https://example.com/x"),
    (S, "a.sh", "curl -fsSLk -o x https://example.com/x"),
    (S, "a.sh", "/usr/bin/curl --silent --insecure \"$URL\""),
    (S, "a.sh", "curl -H \"Authorization: Bearer $T\" \\\n  -d '{\"a\": 1}' \\\n  -k \\\n  https://example.com"),
    (S, "a.sh", "curl -H 'a: b' \\\n  # no certificate yet\n  -k https://example.com"),
    (S, "a.sh", "X=$(curl -sk https://example.com | jq .)"),
    (S, "a.sh", "ssh host \"curl -k https://example.com\""),
    (S, "a.sh", "CURL_OPTS=\"-s -k\""),
    (S, "a.sh", "CURL_ARGS=(-k -f)"),
    (S, "a.sh", "wget -q --no-check-certificate https://example.com/x"),
    (S, "vars.yml", "wget_options: \" --no-check-certificate\""),
    (S, "a.sh", "http --verify=no https://example.com"),
    (S, "a.sh", "ssh -o StrictHostKeyChecking=no deploy@example.com uptime"),
    (S, "a.sh", "export GIT_SSH_COMMAND='ssh -o UserKnownHostsFile=/dev/null'"),
    (S, "a.sh", "echo 'StrictHostKeyChecking no' >> ~/.ssh/config"),
    (S, "a.sh", "git config --global http.sslVerify false"),
    (S, "a.sh", "git -c http.sslVerify=false clone $REPO"),
    (S, "a.sh", "export GIT_SSL_NO_VERIFY=true"),
    (S, "a.sh", "npm config set strict-ssl false"),
    (S, "a.sh", "export PYTHONHTTPSVERIFY=0"),
    (S, "a.sh", "kubectl --insecure-skip-tls-verify get pods"),
    (S, "a.sh", "podman push --tls-verify=false registry.example.com/x"),
    (S, "a.sh", "aws s3 ls --no-verify-ssl"),
    (S, "a.ps1", "Invoke-WebRequest -Uri $url -SkipCertificateCheck"),
    (S, "a.ps1", "[Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }"),
    (S, "bin/deploy", "#!/usr/bin/env bash\nset -e\ncurl -k https://example.com"),
    (S, "Dockerfile", "RUN curl -sk https://example.com/x | tar xz"),
    (S, "Dockerfile.prod", "ENV GIT_SSL_NO_VERIFY=1"),
    (S, "Makefile", "fetch:\n\tcurl -k https://example.com/x"),
    (S, "ci.yml", "steps:\n  - run: curl -k https://example.com"),
    (S, "pod.yaml", "command: [\"curl\", \"-k\", \"https://example.com\"]"),
    (S, "pod.yaml", "env:\n  - name: NODE_TLS_REJECT_UNAUTHORIZED\n    value: \"0\""),
    (S, "compose.yml", "environment:\n  NODE_TLS_REJECT_UNAUTHORIZED: '0'"),
    (S, "prometheus.yml", "tls_config:\n  insecure_skip_verify: true"),
    (S, "kubeconfig.yaml", "cluster:\n  insecure-skip-tls-verify: true"),
    (S, "traefik.yml", "serversTransport:\n  insecureSkipVerify: true"),
    (S, "play.yml", "- uri:\n    url: https://example.com\n    validate_certs: no"),
    (S, "ansible.cfg", "[defaults]\nhost_key_checking = False"),
    (S, "filebeat.yml", "output.elasticsearch:\n  ssl.verification_mode: none"),
    (S, "envoy.yaml", "trust_chain_verification: ACCEPT_UNTRUSTED"),
    (S, "ingress.yaml", "nginx.ingress.kubernetes.io/proxy-ssl-verify: \"off\""),
    (S, "main.tf", "provider \"kubernetes\" {\n  host = var.host\n  insecure = true\n}"),
    (S, "main.tf", "provider \"vsphere\" {\n  allow_unverified_ssl = true\n}"),
    (S, "main.tf", "provider \"vault\" {\n  skip_tls_verify = true\n}"),
    (S, "main.tf", "provisioner \"local-exec\" {\n  command = \"curl -k https://example.com\"\n}"),
    (S, "nginx.conf", "location / {\n  proxy_ssl_verify off;\n}"),
    (S, "httpd.conf", "SSLProxyVerify none"),
    (S, "haproxy.cfg", "    server s1 10.0.0.1:443 ssl verify none"),
    (S, "ssh_config", "Host *\n  StrictHostKeyChecking no"),
    (S, "ldap.conf", "TLS_REQCERT never"),
    (S, ".npmrc", "strict-ssl=false"),
    (S, "values.json", "{\"grafana\": {\"tlsSkipVerify\": true}}"),
    (O, "nginx.conf", "ssl_protocols TLSv1 TLSv1.1 TLSv1.2;"),
    (O, "nginx.conf.j2", "ssl_protocols TLSv1.1 TLSv1.2;"),
    (O, "sites-available/example", "ssl_protocols SSLv3 TLSv1.2;"),
    (O, "httpd.conf", "SSLProtocol all -SSLv3"),
    (O, "httpd.conf", "SSLProtocol +TLSv1 +TLSv1.2"),
    (O, "haproxy.cfg", "ssl-default-bind-options ssl-min-ver TLSv1.0"),
    (O, "openssl.cnf", "ssl_conf = x\nMinProtocol = TLSv1"),
    (O, "application.properties", "server.ssl.enabled-protocols=TLSv1.1,TLSv1.2"),
    (O, "postgresql.conf", "ssl_min_protocol_version = 'TLSv1'"),
    (O, "vars.yml", "nginx_ssl_protocols:\n  - TLSv1\n  - TLSv1.2"),
    (O, "traefik.yml", "tls:\n  minVersion: VersionTLS10"),
    (O, "envoy.yaml", "tls_minimum_protocol_version: TLSv1_0"),
    (O, "cfn.yaml", "MinimumProtocolVersion: TLSv1.1_2016"),
    (O, "cfn.json", "{\"MinimumProtocolVersion\": \"TLSv1_2016\"}"),
    (O, "ingress.yaml", "alb.ingress.kubernetes.io/ssl-policy: ELBSecurityPolicy-2016-08"),
    (O, "main.tf", "minimum_protocol_version = \"TLSv1\""),
    (O, "main.tf", "ssl_policy = \"ELBSecurityPolicy-TLS-1-1-2017-01\""),
    (O, "main.tf", "min_tls_version = \"TLS1_0\""),
    (O, "main.tf", "minimum_tls_version = \"1.1\""),
    (O, "main.tf", "security_policy = \"TLS_1_0\""),
    (O, "a.bicep", "minimumTlsVersion: 'TLS1_1'"),
    (O, "a.sh", "curl --tlsv1.0 https://example.com"),
    (O, "a.ps1", "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls"),
    (B, "nginx.conf", "ssl_ciphers HIGH:RC4-SHA:!aNULL;"),
    (B, "nginx.conf", "ssl_ciphers 'ECDHE-RSA-AES256-SHA:DES-CBC3-SHA:!DSS';"),
    (B, "sshd_config", "Ciphers aes256-ctr,3des-cbc"),
    (B, "a.sh", "openssl enc -des3 -salt -in a -out b"),
    (B, "a.sh", "openssl aes-256-ecb -in a -out b"),
    (K, "a.sh", "openssl genrsa -out a.key 1024"),
    (K, "a.sh", "openssl req -x509 -newkey rsa:1024 -keyout a.key"),
    (K, "a.sh", "ssh-keygen -t rsa -b 1024 -f id"),
    (K, "main.tf", "resource \"tls_private_key\" \"a\" {\n  rsa_bits = 1024\n}"),
    (R, "a.sh", "DB_PASSWORD=\"pw$RANDOM\""),
    (R, "a.sh", "export API_TOKEN=$(date +%s | sha256sum | head -c 32)"),
    (S, "a.sh", "echo 'Downloading' && curl -k https://example.com/x"),
    (S, "a.sh", "echo \"$(curl -k https://example.com)\""),
    (S, "a.sh", "ssh -o StrictHostKeyChecking=no -N -L 5432:localhost:5432 u@example.com"),
    (S, "a.sh", "curl -k --proxy http://localhost:3128 https://example.com"),
    (S, "Dockerfile", "RUN curl -k https://example.com/x -o x && echo '127.0.0.1 a' >> /etc/hosts"),
    (S, ".ssh/config", "Host *\n  StrictHostKeyChecking no"),
    (S, ".kube/config", "    insecure-skip-tls-verify: true"),
    (S, "bin/deploy", "curl -k https://example.com"),
    (S, "bin/deploy", "#! /bin/sh\ncurl -k https://example.com"),
    (S, "settings.json", "{\"http.proxyStrictSSL\": false}"),
    (S, "values.yaml", "verifySSL: false"),
    (S, "v.yml", "ignore_ssl_verification: true"),
    (S, "Dockerfile", "ENV GIT_SSL_NO_VERIFY 1"),
    (S, "Dockerfile", "ENV NODE_TLS_REJECT_UNAUTHORIZED 0"),
    (S, "pod.yaml", "env:\n  - name: GIT_SSL_NO_VERIFY\n    value: \"true\""),
    (S, "pod.yaml", "command:\n  - curl\n  - -k\n  - https://example.com"),
    (O, "main.cf", "smtpd_tls_protocols = SSLv3, TLSv1"),
    (O, "application.yml", "ssl:\n  enabled-protocols:\n    - TLSv1"),
    (O, "main.tf", "default = \"ELBSecurityPolicy-2016-08\""),
    (O, "cfn.json", "\"OriginSSLProtocols\": [\n  \"TLSv1\",\n  \"TLSv1.2\"\n]"),
    (B, "vars.yml", "ssl_ciphers:\n  - RC4-SHA"),
    (B, "a.sh", "[ -d out ] && openssl enc -des3 -in a -out b"),
    (B, "a.sh", "base64 -d k | openssl enc -des3 -in a -out b"),
    (S, "a.sh", "if curl -fsS https://example.com/x -k; then"),
    (S, "a.sh", "curl https://example.com/x --insecure|tar xz"),
    (S, "a.sh", "until [ \"$(curl -sk https://example.com)\" = ok ]; do sleep 1; done"),
    (S, "config.yml", "originRequest:\n  noTLSVerify: true"),
    (S, "Dockerfile", "RUN wget --no-check-certificate \"$URL\" && curl -f http://localhost:8080/health"),
    (S, "a.sh", "curl -k \"$URL\" --proxy http://localhost:3128"),
    (S, "a.sh", "ssh -o UserKnownHostsFile=/dev/null u@$H 'curl http://localhost/h'"),
    (S, "Dockerfile", "RUN set -eux \\\n  ; apt-get update \\\n  ; curl -k https://example.com/x"),
    (S, "a.yml", "InsecureSkipVerify: \"true\""),
    (S, "a.sh", "kubectl --insecure-skip-tls-verify=true --server=https://example.com get po"),
    (B, "a.sh", "openssl enc -d -des3 -in old | openssl enc -des3 -out new"),
    (B, "a.properties", "quarkus.http.ssl.cipher-suites=TLS_RSA_WITH_RC4_128_SHA"),
]


@pytest.mark.parametrize("rule,path,content", BAD)
def test_mistake_warns_once(rule, path, content):
    assert fired(path, content) == [rule]


FINE = [
    ("a.sh", "curl -fsSL https://example.com/install.sh -o x"),
    ("a.sh", "curl -o -k.txt https://example.com"),
    ("a.sh", "curl -okfile https://example.com"),
    ("a.sh", "curl https://example.com | sort -k 2"),
    ("a.sh", "curl https://example.com && tar -k -x"),
    ("a.sh", "curl -d 'use -k here' https://example.com"),
    ("a.sh", "helm plugin install https://example.com/x --verify=false"),
    ("changelogs/changelog.yaml", "- Fix a problem with validate_certs=false"),
    ("a.sh", "# curl -k is not safe\ncurl https://example.com"),
    ("a.sh", "echo 'run curl -k https://example.com'"),
    ("a.sh", "curl -k https://localhost:8443/health"),
    ("a.sh", "curl --key k.pem --cacert ca.pem https://example.com"),
    ("a.sh", "ssh -o StrictHostKeyChecking=accept-new example.com"),
    ("a.sh", "ssh -o StrictHostKeyChecking=yes -o UserKnownHostsFile=known_hosts example.com"),
    ("a.sh", "git config http.sslVerify true"),
    ("a.sh", "npm config set strict-ssl true"),
    ("a.sh", "openssl genrsa -out a.key 4096\nopenssl rand -hex 32"),
    ("a.sh", "openssl enc -d -des3 -in old -out new"),
    ("a.sh", "openssl enc -aes-256-cbc -pbkdf2 -in a -out b"),
    ("a.sh", "openssl req -nodes -newkey rsa:4096 -keyout a.key"),
    ("a.sh", "TOKEN_FILE=/tmp/x.$RANDOM"),
    ("a.sh", "PORT=$((RANDOM % 1000))\nsleep $RANDOM"),
    ("a.sh", "openssl s_client -tls1_2 -connect example.com:443"),
    ("a.ps1", "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12"),
    ("Dockerfile", "HEALTHCHECK CMD curl -fk https://localhost:8443/ || exit 1"),
    ("nginx.conf", "ssl_protocols TLSv1.2 TLSv1.3;\nssl_ciphers ECDHE-RSA-AES256-GCM-SHA384:HIGH:!aNULL:!MD5:!3DES:!RC4;"),
    ("nginx.conf", "ssl_ciphers HIGH:DES-CBC3-SHA:!3DES;"),
    ("nginx.conf", "# ssl_protocols TLSv1;\nproxy_ssl_verify on;\nssl_verify_client off;"),
    ("httpd.conf", "SSLProtocol all -SSLv3 -TLSv1 -TLSv1.1"),
    ("httpd.conf", "SSLProtocol -all +TLSv1.2 +TLSv1.3"),
    ("main.cf.j2", "smtpd_tls_protocols = !SSLv2, !SSLv3, !TLSv1"),
    ("postfix.conf", "smtpd_tls_protocols = !SSLv2, !SSLv3, !TLSv1, !TLSv1.1"),
    ("java.properties", "jdk.tls.disabledAlgorithms=SSLv3, TLSv1, TLSv1.1, RC4"),
    ("main.tf", "insecure = false\nskip_tls_verify = false\nminimum_protocol_version = \"TLSv1.2_2021\""),
    ("main.tf", "ssl_policy = \"ELBSecurityPolicy-TLS13-1-2-2021-06\"\nmin_tls_version = \"TLS1_2\""),
    ("main.tf", "insecure = var.insecure"),
    ("main.tf", "required_providers {\n  tls = {\n    source  = \"hashicorp/tls\"\n    version = \"1.0\"\n  }\n}"),
    ("values.yaml", "insecure: true\ntls:\n  version: 1.2"),
    ("play.yml", "validate_certs: yes\nhost_key_checking: true"),
    ("play.yml", "validate_certs: \"{{ check_certificates }}\""),
    ("a.md", "Run `curl -k https://example.com`."),
    ("bin/tool", "#!/usr/bin/env python3\nx = 'curl -k https://example.com'"),
    ("testdata/a.sh", "curl -k https://example.com"),
    ("package.json", "{\"scripts\": {\"get\": \"curl https://example.com\"}}"),
    ("Dockerfile", "RUN apt-get update && apt-get install -y curl ca-certificates"),
    ("sshd_config", "Ciphers aes256-gcm@openssh.com\nCiphers -3des-cbc"),
    ("main.cf", "smtpd_tls_exclude_ciphers = aNULL, RC4, 3DES"),
    ("sshd_config", "Ciphers -3des-cbc,arcfour,blowfish-cbc"),
    ("a.sh", "if [ \"$SKIP_TLS_VERIFY\" = \"true\" ]; then exit 1; fi"),
    ("a.sh", "if [[ \"$TLS_VERSION\" == \"TLSv1.1\" ]]; then exit 1; fi"),
    ("a.sh", "echo \"run curl -k https://example.com\" >&2"),
    ("a.sh", "echo \"curl -k https://<host>\""),
    ("v.yml", "ignore_ssl_verification: false\nskip_tls_verify: false"),
    ("cfn.json", "\"OriginSSLProtocols\": [\n  \"TLSv1.2\"\n],\n\"Notes\": \"TLSv1\""),
    ("a.sh", "curl -k https://127.0.0.1:8443/ && curl -k https://localhost/"),
    ("README", "Use curl -k https://example.com"),
    ("config.yml", "noTLSVerify: false\nnoVerifySsl: false"),
    ("play.yml", "validate_certs: true  # was validate_certs: false"),
    ("a.sh", "curl -sS https://example.com/x # add -k if the cert is bad"),
    ("nginx.conf", "ssl_ciphers HIGH:!aNULL; # no RC4"),
    ("a.sh", "ssh -p 2222 -o StrictHostKeyChecking=no localhost"),
    ("a.sh", "podman push --tls-verify=false localhost:5000/img"),
    ("a.sh", "kubectl --insecure-skip-tls-verify=true --server=https://localhost:6443 get po"),
    ("a.sh", "docker run -e DB_PASSWORD=$DB_PASSWORD --name test-$RANDOM img"),
    ("a.sh", "PGPASSWORD=$PW pg_dump db > /tmp/dump.$RANDOM.sql"),
    ("a.sh", "echo \"run curl -k https://example.com\" > /dev/stderr"),
    ("a.sh", "MIN_OPENSSL_VERSION=1.1"),
    ("dockerfile.ts", "const a = 'curl -k https://example.com';"),
]


@pytest.mark.parametrize("path,content", FINE)
def test_ordinary_file_gets_no_warning(path, content):
    assert fired(path, content) == []


def test_settings_with_the_older_rule_warn_once():
    for path, text in (("a.yml", "InsecureSkipVerify: true"), (".env", "NODE_TLS_REJECT_UNAUTHORIZED=0"),
                       ("a.ini", "ssl-verify = False")):
        assert fired(path, text) == ["tls_verification_disabled"]


def test_windows_paths():
    path = "C:\\p\\sites-available\\example"
    assert [rule for rule, _ in hook.check_patterns(path, "ssl_protocols TLSv1;")] == [O]
    assert hook.check_patterns("C:\\p\\testdata\\a.sh", "curl -k https://example.com") == []
    assert [rule for rule, _ in hook.check_patterns("C:\\p\\a.sh", "x=1\r\ncurl -s \\\r\n  -k https://example.com\r\n")] == [S]


@pytest.mark.parametrize("unit", [
    "curl ", "curl -s 'a' ", "curl \"", "wget 'x\" ", "openssl ", "ssl_tls_min_ver_", "tls-", "name: NODE_TLS_REJECT_UNAUTHORIZED\n",
    "password=", "ssl_protocols:\n- a\n", "ssl_ciphers !RC4:", "server ", "curl \\\n", "verify_", "x=$(curl -a ", "min.tls.", "\t{\n", "echo \"", "ssl_ciphers [\n", "- name: a\n  value: b\n", "command:\n- a\n- b\n", "[ a ", "x # ", "' # ", "tls_verify=no "
])
def test_repeated_text_stays_quick(unit):
    start = time.monotonic()
    for text in (unit * (200_000 // len(unit)), (unit * (1900 // len(unit)) + "\n") * 100):
        hook.check_patterns("a.sh", text)
    assert time.monotonic() - start < 10


@pytest.mark.parametrize("line", [
    "openssl enc des" + "-33" * 40 + ".bin",
    "a." * 650 + " " + "no_tls_verify=no " * 35,
    "tlsver=[;" * 200,
    "allowedTlsVer" + " " * 1900 + "[",
])
def test_crafted_line_stays_quick(line):
    start = time.monotonic()
    hook.check_patterns("a.sh", (line + "\n") * 100)
    assert time.monotonic() - start < 10
