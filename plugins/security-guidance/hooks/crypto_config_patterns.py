# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
Checks for cryptography mistakes in scripts and configuration files.

crypto_patterns.py looks at code. This looks at shell scripts, Dockerfiles, CI
and Kubernetes YAML, Terraform and web server configuration. Nearly all of it is
read one line at a time. A rule here has the name of the rule for code that gives
the same advice. Like patterns.py, this has no I/O.
"""
import functools
import re

_MAX_TEXT = 200_000
_MAX_LINE = 2000

_TEMPLATE = re.compile(r"\.(?:j2|erb|tmpl|tpl|template|in|example|sample|dist)$")
# A test, or a list of what changed.
_NOT_USED = re.compile(r"(?:^|/)(?:(?:__tests__|testdata|fixtures|molecule)/.*|test_[^/]*|changelog[^/]*|[^/]*[._-]tests?\.\w+)$")
_FILE = re.compile(
    r"\.(?:sh|bash|zsh|ksh|fish|ps1|psm1|bat|cmd|mk|dockerfile|ya?ml|toml|tf|tfvars|tofu|hcl|bicep"
    r"|conf|cnf|cfg|cf|ini|properties|vhost)$"
    r"|(?:^|/)(?:(?:docker|container)file(?:[.-](?!(?:c|cs|go|java|kt|php|py|rb|rs|md|[cm]?[jt]sx?)$)[^/]*)?|(?:gnu)?makefile|justfile|jenkinsfile|\.env[^/]*|package\.json"
    r"|\.(?:bashrc|zshrc|zshenv|profile|bash_profile|bash_aliases|npmrc|yarnrc|gitconfig|wgetrc|htaccess)|sshd?_config)$"
    r"|(?:^|/)\.(?:ssh|kube)/config$"
    r"|(?:^|/)(?:sites|conf|mods)-(?:available|enabled)/[^/]+$")
_HCL = re.compile(r"\.(?:tf|tofu|hcl)$")


def _kind(path):
    path = path.replace("\\", "/")
    name = path.lower()
    return "" if _NOT_USED.search(name) else _TEMPLATE.sub("", name)


def _any_file(path):
    return bool(_FILE.search(_kind(path)))


def _json_file(path):
    return _kind(path).endswith(".json") and not _any_file(path)


def _script_without_extension(path):
    return bool(re.search(
        r"(?:^|/)(?!readme|license|licence|copying|notice|authors|contributing|news|todo)[^/.]+$", _kind(path))) and not _any_file(path)


# What a command only prints, up to the end of that command.
_SAYS = re.compile(
    r"\s*(?:@?echo|printf|(?i:write-(?:host|output)))\s(?:\x22(?:[^\x22\\]|\\.)*\x22|\x27[^\x27]*\x27|[^;|&<>\x22\x27])*")
_SHELL_TEST = re.compile(r"(?:\b(?:if|elif|while|until)\s+|&&\s*|\|\|\s*|!\s+|^\s*)(?:\[\[?\s[^\]]*\]|test\s[^;&|]*)")
_COMMENT = re.compile(r"((?:\x22[^\x22]*\x22|\x27[^\x27]*\x27|[^\x22\x27])*?)\s#\s")
_LIST_ITEM = re.compile(r"^\s*-\s+(?=\S)")


def _run(line):
    """`line` without what it only shows to a person."""
    said = _SAYS.match(line)
    if not said or re.search(r"\$\(|`", said.group()):
        return line
    rest = line[said.end():]
    # It goes to a file or another command.
    return line if re.match(r">(?!>?\s*(?:&|/dev/))|\|(?!\|)", rest) else rest


@functools.lru_cache(maxsize=1)
def _lines(text):
    """The lines of `text` that are not comments, with a command on one line."""
    kept = []
    for line in text[:_MAX_TEXT].splitlines():
        # A line this long is data, and slow to search.
        if len(line) >= _MAX_LINE:
            line = ""
        last = kept[-1] if kept else ""
        goes_on = re.search(r"(?:\\|\s`)$", last)
        if re.match(r"\s*#" if goes_on else r"\s*(?:#|//|;|(?i:rem)\s|::)", line):
            # A comment in the middle of a command does not end it.
            continue
        line = re.sub(r"[\w$]{100,}", "_" * 20, line)
        comment = _COMMENT.match(line)
        line = (comment.group(1) if comment else line).rstrip()
        room = len(last) + len(line) < _MAX_LINE
        if room and goes_on:
            kept[-1] = last[:-1].rstrip() + " " + line.lstrip()
        elif room and _LIST_ITEM.match(line) and re.match(r"\s*(?:-\s+)?(?:command|args|entrypoint):(?!.*[|>]$)", last):
            kept[-1] = last + " " + _LIST_ITEM.sub("", line, 1)
        elif re.match(r"\s*value:\s", line) and re.match(r"\s*(?:-\s+)?name:\s*[\x22\x27]?\w+[\x22\x27]?$", last):
            # An environment variable of a container.
            kept[-1] = re.sub(r"name:\s*[\x22\x27]?(\w+)[\x22\x27]?$", r"\1: ", last) + line.split(":", 1)[1].strip()
        else:
            kept.append(re.sub(r"^(\s*(?:ENV|set\s+-g?x)\s+\w+)\s+(?=\S+$)", r"\1: ", line))
    return [line for line in (
        _SHELL_TEST.sub(lambda m: m.group() if re.search(r"\$\(|`", m.group()) else " ", _run(line)) for line in kept) if line.strip()]


def _with_list(lines, number, value):
    """`value`, with the rest of the list that it starts on the line at `number`."""
    items = value.strip()
    if items and not items.startswith("[") or "]" in items:
        return value
    for line in lines[number + 1:number + 12]:
        if not items and not _LIST_ITEM.match(line):
            break
        value += " " + _LIST_ITEM.sub("", line, 1)
        if items and "]" in line:
            break
    return value


# ---------------------------------------------------------------------------
# A server whose certificate or host key is not checked
# ---------------------------------------------------------------------------

# The rest of one command, a quoted text at a time.
_REST = r"(?:\x22[^\x22]{0,200}\x22|\x27[^\x27]{0,200}\x27|[^|;&\x22\x27]){0,200}?"
_START = r"(?<=[\s,\x22\x27(\[=])"
_END = r"(?=[\s,;|&<>\x22\x27)\]`]|$)"
# Only letters that take no value may stand before the k: -okfile is a file name.
_CURL_K = rf"{_START}(?:-[#0-9aBfgGiIjJlLMnNOpqRsSvZ]*k[\w#]*|--insecure){_END}"
_COMMANDS = re.compile("|".join((
    rf"\bcurl(?:\.exe)?\b(?=\W){_REST}{_CURL_K}",
    rf"(?i:\bcurl_?(?:opts?|options|args|flags))\+?=\(?[\x22\x27]?{_REST}(?:(?<=[\s\x22\x27(=]){_CURL_K})",
    rf"{_START}--no-check-certificate{_END}",
    rf"\bpip3?\b{_REST}--trusted-host\b", rf"\baws\b{_REST}--no-verify-ssl{_END}",
    rf"\b(?:kubectl|helm|oc)\b{_REST}--insecure-skip-tls-verify(?:=true)?{_END}",
    rf"\b(?:docker|podman|buildah|skopeo)\b{_REST}--(?:src-|dest-)?tls-verify=false\b",
    rf"\bvault\b{_REST}-tls-skip-verify{_END}", rf"\bgrpcurl\b{_REST}-insecure{_END}",
    rf"(?<![\w:/.-])https?\s{_REST}--verify[= ](?:no|false){_END}",
    r"(?i:\bstrict-ssl\s+false\b|\bhttp\.sslverify\s+[\x22\x27]?(?:false|0)\b)",
    r"(?i:\s-SkipCertificateCheck\b(?!:\$false)|\bServerCertificateValidationCallback\s*=\s*\{\s*(?:return\s*)?\$true)",
)))
_OWN = r"(?:localhost|127\.0\.0\.\d+|\[::1\]|0\.0\.0\.0)(?![\w.-])"


def _to_itself(line, found):
    """The server that the command at `found` talks to is the machine it runs on."""
    start = max(line.rfind(sign, 0, found.start()) for sign in ";|&") + 1
    end = re.search(r"[;|&]|$", line[found.end():]).start() + found.end()
    command = re.sub(r"(?:--proxy|\s-x)[= ]\S+", "", line[start:end])
    if found.re is _SSH:
        return bool(re.search(rf"(?:^|[\s@]){_OWN}", command)) and not re.search(rf"@(?!{_OWN})", command)
    hosts = re.findall(r"https?://(?:[^\s/@]*@)?([^\s/\x22\x27]+)", command)
    if hosts:
        return all(re.match(_OWN, host) for host in hosts)
    return bool(re.search(rf"(?:^|[\s@\x22\x27]){_OWN}", command))


_SSH = re.compile(r"(?i)\bStrictHostKeyChecking(?:\s*=\s*|\s+)[\x22\x27]?(?:no|off)\b|\bUserKnownHostsFile(?:\s*=\s*|\s+)[\x22\x27]?/dev/null\b")

_SEP = r"[\x22\x27]?\s*[:=]\s*[\x22\x27]?"
_CERT = r"cert(?:ificate)?s?"
# Turned on, these turn the check off. The other spelling of the first is tls_verification_disabled's.
_SKIPS = re.compile("|".join((
    r"(?!(?-i:InsecureSkipVerify\s*:\s*true\b))insecure[_-]?skip[_-]?(?:tls[_-]?)?verify",
    rf"(?:skip|disable|ignore|bypass)[_-]?(?:tls|ssl|{_CERT})[_-]?(?:verify|verification|validation|check|errors?)",
    r"(?<![a-z])no[_-]?(?:tls|ssl)[_-]?verify|tls[_-]?skip[_-]?verify|tls[_-]?insecure|allow[_-]unverified[_-]ssl|ssl[_-]no[_-]verify|vault_skip_verify",
    r"insecure[_-]ssl|insecure_connection|no[_-]host[_-]key[_-]check|disable_connection_verification",
)).join(("(?:", rf"){_SEP}(?:true|yes|on|1)(?![\w.-])")), re.I)
_CHECKS = re.compile("|".join((
    rf"validate[_-]?{_CERT}|verify[_-]?(?:ssl|tls|{_CERT})|(?:ssl|tls)[_-]?verify(?:[_-]?mode)?|(?:ssl|tls)[_-]?verification",
    rf"{_CERT}[_-]?(?:verification|validation)|check[_-]?certificate|strict[_-]?ssl|host[_-]?key[_-]?checking",
    r"pythonhttpsverify|verification_mode",
)).join(("(?:", rf"){_SEP}(?:false|no|off|0|none|never)(?![\w.-])")), re.I)
_NEGATED = re.compile(r"(?i)skip|disabl|ignor|bypass|insecure|without|(?:^|[_.-])no(?:[_-]|$)")
_DIRECTIVES = re.compile("|".join((
    r"\bNODE_TLS_REJECT_UNAUTHORIZED[\x22\x27]?\s*:\s*[\x22\x27]?0\b",
    r"\bACCEPT_UNTRUSTED\b", r"^\s*TLS_REQCERT\s+(?:never|allow)\b", r"\b(?:proxy|grpc|uwsgi)_ssl_verify\s+off\b",
    r"^\s*SSLProxyVerify\s+none\b|^\s*SSLProxyCheckPeer(?:CN|Name)\s+off\b",
    r"^\s*(?:default-)?server\s[^\n]{0,300}\sverify\s+none\b",
)), re.I)


def _setting_off(lines):
    for line in lines:
        if _DIRECTIVES.search(line):
            return True
        for m in (*_SKIPS.finditer(line), *_CHECKS.finditer(line)):
            before = re.search(r"(?:-[co]\s*)?[\w.-]*$", line[max(0, m.start() - 80):m.start()]).group()
            # What turns the check off has "no" or "skip" in front of it, and
            # tls_verification_disabled speaks of `verify = False`.
            if m.re is _CHECKS and (
                    _NEGATED.search(before) or before.lower().endswith("strict") or re.search(r"\bverify\s*=\s*False\b", m.group())):
                continue
            # An option of a command.
            if not (before + m.group()).startswith("-") or not _to_itself(line, m):
                return True
    return False


def _not_checked(lines):
    if _setting_off(lines):
        return True
    return any(not _to_itself(line, m) for line in lines for m in (*_COMMANDS.finditer(line), *_SSH.finditer(line)))


def _provider_not_checked(lines):
    return _not_checked(lines) or any(re.match(r"\s*insecure\s*=\s*true\b", line) for line in lines)


# ---------------------------------------------------------------------------
# TLS 1.1 or older
# ---------------------------------------------------------------------------

_OLD = r"(?<![!\w.-])(?:Version)?(?:SSLv?[23](?:\.0)?|TLS_?v?_?1(?:[._]?[01])?(?:_2016)?)(?![\w.-])"
_TLS_KEY = re.compile(
    r"(?<![\w./-])(?P<key>[\w./-]*(?:(?:ssl|tls)[\w./-]*(?:protocol|ver)|min[\w.-]*(?:ver|proto)|enabled[-_.]protocols|security_?policy)\w*)"
    r"[\x22\x27]?(?:\s*(?::=?|=(?!=))\s*|\s+(?![=!]=)|$)(?P<value>[^;#]*)", re.I)
_TLS_MIN = re.compile(r"min[\w.-]*(?:tls|(?<!open)ssl)|(?:tls|(?<!open)ssl)[\w.-]*min", re.I)
_REMOVES = re.compile(r"disabl|exclu|deny|block|reject|unsupported|forbid|remov", re.I)
_OLD_TLS = re.compile("|".join((
    r"\bELBSecurityPolicy-(?:2015-|2016-08|TLS-1-[01]-|FS-2018|FS-1-1-|TLS13-1-[01]-)", r"\bPolicy-Min-TLS-1-0-",
    rf"\bcurl\b{_REST}{_START}--(?:tlsv1\.[01]|sslv[23]|tls-max\s+1\.[01]){_END}",
    rf"\bwget\b{_REST}--secure-protocol=(?:TLSv1(?:_1)?|SSLv[23]){_END}",
    r"(?<![\w-])force-(?:sslv3|tlsv1[01])\b", r"(?i:\bSecurityProtocolType\]?::(?:Ssl3|Tls(?:11)?)(?!\w))",
)))


def _apache_allows_old(value):
    allowed = set()
    old = {"sslv3", "tlsv1", "tlsv1.1"}
    for word in value.lower().split():
        names = {"tlsv1", "tlsv1.1"} if word.lstrip("+-") == "all" else {word.lstrip("+-")} & old
        allowed = allowed - (old if word.lstrip("+-") == "all" else names) if word.startswith("-") else allowed | names
    return bool(allowed)


def _old_tls(lines):
    for number, line in enumerate(lines):
        if not re.search(r"(?i)ssl|tls|proto|polic", line):
            continue
        if _OLD_TLS.search(line):
            return True
        apache = re.match(r"\s*SSL(?:Proxy)?Protocol\s+(.*)", line, re.I)
        if apache:
            if _apache_allows_old(apache.group(1)):
                return True
            continue
        for m in _TLS_KEY.finditer(line):
            if _REMOVES.search(m.group("key")):
                break
            value = m.group("value")
            if m.end() == len(line):
                value = _with_list(lines, number, value)
            if re.search(_OLD, value, re.I) or _TLS_MIN.search(m.group("key")) and re.match(
                    r"[\x22\x27]?1\.[01](?![\w.])", value):
                return True
    return False


# ---------------------------------------------------------------------------
# Broken ciphers, keys that are too short, and a secret that can be guessed
# ---------------------------------------------------------------------------

_CIPHER_LIST = re.compile(r"^\s*[\x22\x27]?[\w./-]*cipher(?:s|[_-]?suites?)[\x22\x27]?(?:\s*[:=]\s*|\s+)(.*)", re.I)
_BROKEN = re.compile(r"(?i)(?<![a-z])(3?des(?![a-z])|rc4|arcfour)")
_OPENSSL_BROKEN = re.compile(
    r"\bopenssl\s[^|;&]{0,200}?(?<=\s)-?(?:des3?(?:-\w+)*|rc[24](?:-\w+)*|bf(?:-\w+)*|aes-?\d{3}-ecb)(?=\s|$)")


def _broken_cipher(lines):
    for number, line in enumerate(lines):
        # Reading what is already encrypted has to use what it was encrypted with.
        for m in _OPENSSL_BROKEN.finditer(line):
            if not re.match(r"[^|;&]*\s-d(?:\s|$)", line[m.start():]):
                return True
        m = _CIPHER_LIST.match(line)
        if not m or _REMOVES.search(line[:m.start(1)]):
            continue
        value = _with_list(lines, number, m.group(1))
        # For SSH, a list that starts with a minus is all removed.
        if value.startswith("-") and ":" not in value:
            continue
        words = re.split(r"[:,\s\x22\x27;\[\]]+", value)
        removed = " ".join(word.upper() for word in words if word.startswith(("!", "-")))
        for word in words:
            found = not word.startswith(("!", "-")) and _BROKEN.search(word)
            if found and ("RC4" if found.group(1).upper() in ("RC4", "ARCFOUR") else "3DES") not in removed:
                return True
    return False


_SHORT_KEY = re.compile(
    r"\bopenssl\s+(?:genrsa|dhparam)\b[^|;&]{0,200}?\s(?:512|768|1024)(?=\s|$|[\x22\x27])|\brsa:(?:512|768|1024)\b"
    r"|\bssh-keygen\b[^|;&]{0,200}?\s-b\s*(?:512|768|1024)\b"
    r"|^\s*[\x22\x27]?(?:rsa_bits|default_bits)[\x22\x27]?\s*[:=]\s*[\x22\x27]?(?:512|768|1024)\b|\bRSA_1024\b")
_GUESSED = re.compile(
    r"(?i)(?<![\w.-])\w*(?:password|passwd|secret|token|api_?key)=(?:(?:\x22[^\x22]{0,80}?|[^\s;&|]{0,80}?)\$\{?(?-i:RANDOM)\b"
    r"|\x22?(?:\$\(|`)\s*date\s+\+%[sN][^|;&]{0,20}\|\s*(?:sha\d*|md5)(?:sum)?\b)")


def _entry(name, find, reminder, path_filter=_any_file):
    return {
        "ruleName": name,
        "path_filter": path_filter,
        "check": lambda text: find(_lines(text)),
        "reminder": "⚠️ Security Warning: " + reminder,
    }


def _any_line(regex):
    return lambda lines: any(map(regex.search, lines))


def _in_script(find):
    """`find`, in text that may be of a shell script. An edit does not show its first line."""
    return lambda text: bool(re.match(r"(?!#!)|#![^\n]*sh\b", text)) and find(_lines(text))


_RULES = [
    ("server_not_verified", _not_checked,
     "The server's certificate or SSH host key is not checked, so it can be impersonated. Install its CA certificate, or add its host key to known_hosts, in place of turning the check off."),
    ("old_tls_version", _old_tls,
     "TLS 1.1 and older have known weaknesses. Allow only TLS 1.3, and TLS 1.2 where the other end cannot use 1.3."),
    ("broken_cipher", _broken_cipher,
     "ECB, DES, Triple DES, RC2, RC4 and Blowfish are broken. Use AES-256-GCM."),
    ("weak_key_size", _any_line(_SHORT_KEY),
     "RSA and Diffie-Hellman keys under 2048 bits can be broken. Use at least 3072 bits."),
    ("weak_random_secret", _any_line(_GUESSED),
     "This secret can be guessed: $RANDOM and the time are predictable. Use openssl rand or /dev/urandom."),
]

CRYPTO_CONFIG_PATTERNS = []
for _name, _find, _reminder in _RULES:
    if _find is _not_checked:
        CRYPTO_CONFIG_PATTERNS += [
            _entry(_name, _find, _reminder, lambda path: _any_file(path) and not _HCL.search(_kind(path))),
            _entry(_name, _provider_not_checked, _reminder, lambda path: bool(_HCL.search(_kind(path)))),
        ]
    else:
        CRYPTO_CONFIG_PATTERNS.append(_entry(_name, _find, _reminder))
    CRYPTO_CONFIG_PATTERNS.append(
        dict(_entry(_name, _find, _reminder, _script_without_extension), check=_in_script(_find)))
CRYPTO_CONFIG_PATTERNS += [
    _entry("server_not_verified", _setting_off, _RULES[0][2], _json_file),
    _entry("old_tls_version", _old_tls, _RULES[1][2], _json_file),
]
