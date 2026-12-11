# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
Checks for common cryptography mistakes and weak choices in Go, JavaScript/TypeScript, Python and Rust.

Most of these are only a mistake when one value reaches one call: a buffer of
zeros is fine until it is a nonce. A value is followed through at most one
variable, inside the text of the edit. Like patterns.py, this has no I/O.
"""
import re

_JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")

_TEST_FILE = re.compile(
    r"(?:_test\.go|(?:^|[/\\])(?:test_[^/\\]*|[^/\\]*_tests?|tests?|conftest)\.(?:py|rs)"
    r"|\.(?:test|spec|cy|stories)\.\w+)$|[/\\](?:__tests__|testdata)[/\\]")

# These keep one edit quick to check. More variables than this are not followed,
_MAX_NAMES = 40
# and no more text than this is looked at, in all and after a variable is set.
_MAX_TEXT = 200_000
_MAX_SCOPE = 100_000


def _applies(*exts):
    return lambda path: path.endswith(exts) and not _TEST_FILE.search(path)


_CODE = _applies(".go", ".py", ".rs", *_JS_EXTS)


def _without_rust_tests(text):
    kept = []
    end = after = None
    for line in text.split("\n"):
        if end is not None:
            if line.rstrip() == end:
                end = None
            continue
        if after is not None and line.startswith(after + "mod ") and line.rstrip().endswith("{"):
            end, after = after + "}", None
            continue
        if line.strip() == "#[cfg(test)]":
            after = line[:_indent(line)]
        elif line.strip() and not line.lstrip().startswith(("#[", "//")):
            after = None
        kept.append(line)
    # A module that does not end is not one this can follow.
    return text if end else "\n".join(kept)


def _short_lines(text):
    """`text` without lines too long to be written by hand."""
    return "\n".join(line if len(line) < 2000 else "" for line in text.split("\n"))


def _prepared(check):
    """Run `check` on the text with call chains on one line, and without Rust test modules."""
    def run(text):
        # A word this long is data, and slow to search.
        text = re.sub(r"[\w$]{100,}", "_" * 20, _short_lines(text[:_MAX_TEXT]))
        if "#[cfg(test)]" in text:
            text = _without_rust_tests(text)
        return check(_short_lines(re.sub(r"\n[ \t]{1,80}(?=\.\w)", "", text)))
    return run


def _without_comment_lines(text):
    return re.sub(r"(?m)^[ \t]*(?:#(?![\[\w!])|//)[^\n]*", "", text)


def _indent(line):
    return len(line) - len(line.lstrip())


def _scope(text, start):
    """The text from `start` up to the end of the block it is in."""
    line_start = text.rfind("\n", 0, start) + 1
    text = text[:start + _MAX_SCOPE]
    end = text.find("\n", start)
    if end < 0:
        return text[start:]
    depth = _indent(text[line_start:end])
    pos = end + 1
    while depth and pos < len(text):
        nxt = text.find("\n", pos)
        nxt = len(text) if nxt < 0 else nxt
        line = text[pos:nxt]
        if line.strip() and _indent(line) < depth:
            break
        pos = nxt + 1
    return text[start:pos] if depth else text[start:]


def _line(text, pos):
    end = text.find("\n", pos)
    return text[text.rfind("\n", 0, pos) + 1:end if end >= 0 else len(text)]


# What may stand around a value that a variable is set from. Any other function may change it.
_WRAPPED = (
    r"(?:\s|&|await\b|[\x22\x27][^\x22\x27]*[\x22\x27]\s*\+|`[^`$]*\$\{"
    r"|(?:\[\]byte|string|bytes|cmp\.Or|strings\.\w+|hex\.EncodeToString|base64\.\w+\.EncodeToString|Buffer\.from"
    r"|new TextEncoder\(\)\.encode|(?:\w+::)*Nonce::\w+|rand\.New|fmt\.Sprintf\([^,]*,)\(?(?<=[(,]))*(?:\w+(?:\.|::))*")


def _set_from(text, source):
    """(name, match) where a variable is set from `source` on one line."""
    for count, m in enumerate(re.finditer(source, text)):
        if count == _MAX_NAMES:
            return
        before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        name = re.search(
            rf"(?<![\w$.])([A-Za-z_$][\w$]*)(?:, \w+)?(?:\s?:\s?[^=:]{{1,60}})?\s?:?=(?!=){_WRAPPED}$", before)
        if name:
            yield name.group(1), m


def _assigned(text, source):
    """(name, the text it can be used in) for variables set from `source`."""
    return ((name, _scope(text, m.end())) for name, m in _set_from(text, source))


def _name(name):
    return rf"(?<![\w$.]){re.escape(name)}(?![\w$])"


_FUNCTION = re.compile(
    r"\b(?:func|function|def|fn)\s+(?:\([^)]*\)\s*)?([\w$]+)"
    r"|\b(?:const|let|var)\s+([\w$]+)\s*(?::[^=\n]{1,80})?=\s*(?:async\s*)?(?:function\b|\(|[\w$]+\s*=>)"
    # A class method, or a class field that holds a function.
    r"|^\s*(?:(?:public|private|protected|static|override|readonly|async)\s+)*"
    r"(?!(?:if|for|while|switch|catch|with|function)\b)([\w$]+)\s*"
    r"(?:=\s*(?:async\s*)?\(|\([^;\n]{0,300}\)\s*(?::[^={\n]{1,80})?\{\s*$)")


def _enclosing_functions(text, pos):
    """(name, indentation) of the functions the code at `pos` is inside."""
    line_start = text.rfind("\n", 0, pos) + 1
    depth = _indent(text[line_start:pos] + "x")
    for line in reversed(text[max(0, line_start - 8000):line_start].splitlines()):
        if not depth:
            break
        if line.strip() and _indent(line) < depth:
            depth = _indent(line)
            for found in _FUNCTION.findall(line):
                yield "".join(found), depth


def _enclosing_names(text, pos):
    """Names of the variable and the functions the code at `pos` is inside."""
    line_start = text.rfind("\n", 0, pos) + 1
    return re.findall(r"([\w$]+)(?:\s?:[^=\n]{1,60})?\s?:?=(?!=)", text[line_start:pos]) + [
        name for name, _ in _enclosing_functions(text, pos)]


# ---------------------------------------------------------------------------
# Comparing a MAC or a credential with an ordinary comparison
# ---------------------------------------------------------------------------

_CRED_WORD = r"(?:authoriz|signature|token|secret|api[-_]?key|passw)"
# A page token or a token count is not a credential.
_NOT_CRED = (
    r"(?![\w.-]*(?:tokens|tokeniz|(?:token|secret|key|password|signature)[-_]?"
    r"(?:count|limit|budget|usage|type|id|name|version|hint|alg|expir|kind|source|format)"
    r"|(?:page|next|skip|continuation|sync|resume)[-_]?token))")
_CRED_KEY = rf"(?i:{_NOT_CRED}[\w.-]{{0,40}}?{_CRED_WORD}[\w.-]{{0,40}})"
_REQ = r"(?<![\w$])(?:(?:c|ctx|context)\.)?req(?:uest)?"
_RECEIVED = "|".join((
    rf"\b(?:r|req|request|c|ctx)\.(?:Header(?:\(\))?\.Get|GetHeader|FormValue|PostFormValue|URL\.Query\(\)\.Get)\(\"{_CRED_KEY}\"\)",
    rf"{_REQ}\.(?:headers\.get|META\.get|header|get|query)\([\x22\x27]{_CRED_KEY}[\x22\x27](?:,[^)\n]{{0,20}})?\)",
    rf"{_REQ}\.(?:headers|query|cookies|META)(?:\.{_CRED_KEY}|\[[\x22\x27]{_CRED_KEY}[\x22\x27]\])",
    rf"(?:\bheaders\(\)|(?<!\.)\bheaders|{_REQ}\.headers)\.get\((?:\"{_CRED_KEY}\"|[\w:]{{0,20}}(?:AUTHORIZATION))\)",
))
_MAC = (
    r"\bcreateHmac\([^;\n]{0,200}\.digest\([^)\n]{0,20}\)|\bhmac\.new\([^\n]{0,200}\.(?:hex)?digest\(\)"
    r"|\bhex::encode\(\w+\.finalize\(\)\.into_bytes\(\)\)|\bhmac::sign\([^;\n]{0,80}\)")
_MAC_STARTED = r"\bhmac\.[Nn]ew\(|\bcreateHmac\("
# Comparing with a fixed text or nothing only asks if a value is there.
_FIXED = r"(?:nil|null|undefined|void 0|None|[Tt]rue|[Ff]alse|-?\d+|\x22[^\x22\n]*\x22|\x27[^\x27\n]*\x27|``|Some\(\x22[^\n]*)"
_EQ = r"\s*[!=]==?(?!=)"
_COMPARES = re.compile(r"[!=]=|\.Equal|\.equals\(|\.compare\(")


def _compares(text, value, same=()):
    """`value` is compared with something other than a fixed text or `same`, the names of its own parts."""
    value = rf"(?:{value})(?:\.(?:as_ref|to_string|toString|trim|as_bytes)\([^)\n]{{0,20}}\))?"
    comparison = re.compile(
        rf"(?<!len\(){value}\)*{_EQ}(?!\s*{_FIXED}(?!\s*\+|[\w.]))\s*(?:\w+\()?(?P<right>[\w$]*)"
        rf"|(?<!\S)(?P<left>[^\s!=&|]{{1,80}}){_EQ}\s*(?:Some\()?{value}(?![\w$.\[(])"
        rf"|\b(?:bytes\.Equal|strings\.EqualFold|Buffer\.compare)\((?![^;\n]*,\s*\x22[^\x22\n]*\x22\))[^;\n]{{0,80}}?{value}(?!\[)"
        rf"|{value}\.equals\(")
    pos = 0
    for line in text.split("\n"):
        m = _COMPARES.search(line) and comparison.search(line)
        # A new password typed twice, or a request this code is sending.
        if m and (m.group("right") or m.group("left")) not in same \
                and not (m.group("left") and re.fullmatch(_FIXED, m.group("left").lstrip("("))) \
                and not re.search(r"(?i)confirm|repeat|retype", line) \
                and "RoundTrip" not in _enclosing_names(text, pos + m.start()):
            return True
        pos += len(line) + 1
    return False


@_prepared
def unsafe_compare(text):
    if not re.search(r"(?i)hmac|header|query|cookies|FormValue|BasicAuth|META", text):
        return False
    values = f"{_MAC}|{_RECEIVED}"
    if _compares(text, values):
        return True
    scans = iter(range(_MAX_NAMES))
    for name, scope in _assigned(text, values):
        if _compares(scope, _name(name), _cut_from(text, name)):
            return True
    for name, scope in _assigned(text, _MAC_STARTED):
        done = rf"{_name(name)}\.(?:Sum|(?:hex)?digest)\([^)\n]{{0,20}}\)"
        if _compares(scope, done):
            return True
        for mac, rest in _assigned(scope, done):
            if next(scans, None) is None:
                return False
            if _compares(rest, _name(mac)):
                return True
    for m in re.finditer(r"\w+, (\w+), \w+ :?= \w+\.BasicAuth\(\)", text):
        if next(scans, None) is None:
            return False
        if m.group(1) != "_" and _compares(_scope(text, m.end()), _name(m.group(1))):
            return True
    return False


def _cut_from(text, name):
    """Names that hold `name` without its prefix, and the name it was cut from."""
    cut = r"strings\.(?:TrimPrefix|CutPrefix)\("
    return set(re.findall(rf"(\w+)(?:, \w+)? :?= {cut}{_name(name)}", text)
               + re.findall(rf"{_name(name)}(?:, \w+)? :?= {cut}(\w+)", text))


# ---------------------------------------------------------------------------
# A secret made with an ordinary random number generator
# ---------------------------------------------------------------------------

_SECRET_NAME = (
    r"(?:secret|password|passwd|api_?key|csrf\w*|otp|code_?verifier|oauth_?state"
    r"|(?:csp|oauth|oidc)_?nonce|(?:reset|verification|invite|auth|login)_?code"
    r"|(?:access|auth|session|refresh|bearer|reset|invite|api|login|verification)_?token"
    r"|(?:signing|encryption|hmac|mac|aes|private|master)_?key)")
_NAMED_SECRET = re.compile(rf"(?i)^(?!is|has|show)\w*{_SECRET_NAME}(?:_?bytes)?$")
_MAKES_SECRET = re.compile(rf"(?i)(?:gen|new|make|create|random|mint)\w*{_SECRET_NAME}$")
# A drag or request token is often not a secret in a browser, but is one on a server.
_MAKES_TOKEN = re.compile(rf"(?i)(?:gen|new|make|create|mint)\w*(?:{_SECRET_NAME}|token|session_?id)$")
# The names only math/rand has; rand.Read is in both packages.
_GO_RANDOM = r"\.(?:Int[nN]|Int(?=\(\))|Int(?:31|63|32|64)[nN]?|Uint\w*|Float\w+|Perm)\("
_WEAK_RANDOM = (
    rf"\bMath\.random\(\)|(?<![\w.])m?rand{_GO_RANDOM}"
    r"|(?<![\w.])random\.(?:choices?|sample|rand(?:int|range|bytes|om)|getrandbits|uniform)\("
    r"|\bfastrand::\w+\(|\bSmallRng::\w+\(|\w::seed_from_u64\(")
_NOT_SECRET_LINE = re.compile(r"(?i)jitter|backoff|sleep|delay|timeout|\bawait\b|=>\s*\{")
_PICKS_ONE = re.compile(r"(?:=|:|return)\s*(?:&?[\w.]+(?:\[|\.choose\(|\.get\()|random\.choice\([\w.]*(?i:keys|tokens|secrets|passwords)\))")
_KEPT = r"(?!\(|\.(?!(?:String|to|join|slice|sub|iter|into|reverse|hex|concat)))"


def _goes_on(expression):
    """Code that follows `expression` is still part of it."""
    if ";" in expression:
        return False
    if sum(map(expression.count, "([{")) > sum(map(expression.count, ")]}")):
        return True
    lines = expression.split("\n")
    return all(a.rstrip().endswith(("+", "?", ":", "|", "&")) or b.lstrip().startswith(("+", "?", ":", "|", "&"))
               for a, b in zip(lines, lines[1:]))


def _returned(text, pos, depth):
    """The value made at `pos` is part of what its function, indented by `depth`, returns."""
    start = text.rfind("\n", 0, pos) + 1
    before = re.split(r"\breturn\b", text[max(start - 300, 0):pos])
    if len(before) > 1 and _goes_on(before[-1]):
        return True
    end = text.find("\n", pos)
    end = len(text) if end < 0 else end
    rest = []
    for line in text[end:end + 4000].split("\n"):
        if line.strip() and _indent(line) <= depth:
            break
        rest.append(line)
    rest = "\n".join(rest)
    held = re.findall(
        r"([\w$]+)(?:\[[^\]\n]*\])?(?:\s?:[^=\n:]{1,40})?\s?[:+]?=(?!=)"
        r"|\b([\w$]+)\.(?:push\w*|append|Write\w+)\(", text[start:pos])
    if not held:
        # The last expression of a function that has no return.
        return not rest.strip(" \t\n)]};,") and not re.match(r"\s*(?:if|for|while)\b", text[start:pos])
    for name in filter(None, held[-1]):
        if re.search(rf"\breturn\b[^\n;]*{_name(name)}{_KEPT}|\n\s*{_name(name)}(?:\.\w+\([^()\n]*\))*\s*$", rest):
            return True
        # Or it is put into another value that is returned.
        for into in re.findall(rf"(?m)^\s*(?:(?:const|let|var)\s)?([\w$]+)(?:\[[^\]\n]*\])?\s?[:+]?=(?!=)[^\n]*{_name(name)}", rest)[:3]:
            if re.search(rf"\breturn\b[^\n;]*{_name(into)}{_KEPT}", rest):
                return True
    return False


@_prepared
def weak_random(text):
    weak = _WEAK_RANDOM
    for name, _ in _set_from(text, r"rand\.NewSource\("):
        weak += rf"|{_name(name)}{_GO_RANDOM}"
    for count, m in enumerate(re.finditer(weak, text)):
        if count == _MAX_NAMES:
            break
        start = text.rfind("\n", 0, m.start()) + 1
        line = _line(text, m.start())
        # keys[random] picks one of several real keys.
        if _NOT_SECRET_LINE.search(line) or (
                _PICKS_ONE.search(line) and not re.search(r"\]\s*=|\+=", line)):
            continue
        before = line[:m.start() - start]
        # What is in closed brackets does not hold the value.
        for _ in range(3):
            before = re.sub(r"\{[^{}]*\}|\([^()]*\)", " ", before)
        targets = re.findall(
            r"([\w$]+)(?:\[\w+\])?(?:(?:\s?:\s?[\w.<>\[\]| ]{1,40})?\s?[:+]?=(?!=)|\s?:(?!:))", before)
        as_text = not m.group().startswith("Math") or re.search(r"toString|String\(|floor\(|\$\{", line)
        if as_text and targets and _NAMED_SECRET.match(targets[-1]):
            return True
        if re.search(rf"(?:Key|Secret)::\w+\([^;\n]{{0,60}}$", before):
            return True
        makes = _MAKES_SECRET if m.group().startswith(("Math", "random.")) else _MAKES_TOKEN
        if any(map(makes.search, re.findall(r"([\w$]+)(?:\s?:[^=\n]{1,60})?\s?:?=(?!=)", before))) or any(
                makes.search(name) and _returned(text, m.start(), depth)
                for name, depth in _enclosing_functions(text, m.start())):
            return True
        if re.match(r"fastrand::fill\(", m.group()):
            filled = re.match(r"&mut (\w+)", text[m.end():m.end() + 80])
            if filled and _NAMED_SECRET.match(filled.group(1)):
                return True
    for name, scope in _assigned(text, r"rand\.NewSource\(|\bSmallRng::\w+\(|\w::seed_from_u64\("):
        for m in re.finditer(rf"{_name(name)}\.(?:Read|fill_bytes|fill)\((?:&mut )?(\w+)"
                             rf"|(?<!\w)(\w+)(?:: ?\w+)? = {_name(name)}\.gen", scope):
            if _NAMED_SECRET.match(m.group(1) or m.group(2)):
                return True
    if '"math/rand' in text and '"crypto/rand"' not in text:
        for m in re.finditer(r"(?<![\w.])rand\.Read\((\w+)", text):
            if _NAMED_SECRET.match(m.group(1)) or any(map(_MAKES_TOKEN.search, _enclosing_names(text, m.start()))):
                return True
    return False


# ---------------------------------------------------------------------------
# A nonce that is the same for every message
# ---------------------------------------------------------------------------

_FIXED_BYTES = "|".join((
    r"\bBuffer\.alloc\(\w+(?:, *0)?\)", r"\bBuffer\.from\((?:[\x22\x27][^\x22\x27\n]*[\x22\x27][^)\n]{0,20}|\[[\d, x]+\])\)",
    r"\bnew Uint8Array\((?:\d+|[A-Z_]+)\)", r"\bmake\(\[\]byte,[^)\n]{1,40}\)+", r"\[\]byte\(\x22[^\x22\n]*\x22\)",
    r"\[0(?:u8)?; ?\w+\]", r"\bNonce::default\(\)", r"\bb(?:\x22[^\x22\n]+\x22|\x27[^\x27\n]+\x27)(?:\s*\*\s*\w+\b)?",
    r"\bbytes\((?:\d+|[A-Z_]+)\)",
))
# Not one part of a longer value.
_ALL_OF_IT = r"(?!\s*[+*]|\.join)"
_CIPHER_JS = r"\bcreateCipheriv\(\s*[\x22\x27][\w-]*(?i:gcm|ccm|ctr|chacha20)[\w-]*[\x22\x27],\s*[^,\n]{1,80},\s*"
_NONCE_CALLS = "|".join((
    _CIPHER_JS + "NONCE",
    r"\.encrypt\(\s*\{(?=[^}]{0,200}(?i:gcm|ctr))(?:[^}]{0,200}?\biv:\s*|[^}]{0,200}?(?<=[{,\s])(?=iv\s*[,}]))NONCE",
    r"(?<!box)\.Seal\([^,\n]{1,60},\s*NONCE",
    r"\bcipher\.NewCTR\(\w+,\s*(?!make)NONCE",
    r"\bmodes\.(?:CTR|GCM)\(\s*NONCE",
    r"\bAES\.new\([^)\n]{0,80}\bnonce=NONCE(?![^\n]*initial_value)",
    r"\.(?:encrypt|seal)\w*\(\s*&?(?:\w+::)*Nonce::\w+\(\s*&?NONCE",
    r"\.(?:encrypt|seal)\w*\(\s*&?NONCE\.into\(\)",
    r"\.(?:encrypt|seal)\w*\(\s*&?(?=\w*(?i:nonce))NONCE",
))
_AEAD_PY = r"\b(?:AESGCM|AESCCM|ChaCha20Poly1305)\("
# One key for one message, or a mode made for repeated nonces.
_ONE_MESSAGE_KEY = re.compile(r"(?i)hkdf|x25519|ecdh|ephemeral|gcm[-_]?siv")
_PASSWORD_KEY = re.compile(r"(?i)argon2|scrypt|pbkdf")
_RANDOM_SALT = re.compile(r"(?i)salt\w*(?::[^=\n]{1,40})?\s*:?=[^\n]{0,200}rand|rand[\w.]{0,40}\([^\n]{0,200}salt")


@_prepared
def fixed_nonce(text):
    if not re.search(r"createCipheriv|encrypt|eal\w*\(|NewCTR\(|modes\.|AES\.new", text):
        return False
    if _ONE_MESSAGE_KEY.search(text) or _PASSWORD_KEY.search(text) and _RANDOM_SALT.search(text):
        return False
    calls = _NONCE_CALLS
    if re.search(_AEAD_PY, text):
        # A fixed key as well is a known-answer check.
        calls += r"|(?<!\)\))\.encrypt\(\s*NONCE(?=\s*,)"
    in_place = calls.replace("NONCE", rf"(?:{_FIXED_BYTES}){_ALL_OF_IT}")
    if re.search(rf"{in_place}|{_CIPHER_JS}(?:\x22[^\x22\n]+\x22|\x27[^\x27\n]+\x27)", text):
        return True
    for name, scope in _assigned(text, rf"(?:{_FIXED_BYTES}){_ALL_OF_IT}"):
        # The call has to be the first use: anything before it may fill the buffer.
        first = re.search(_name(name), scope)
        call = first and re.search(calls.replace("NONCE", _name(name) + r"(?!\s*\+)"), scope)
        if call and call.start() <= first.start() < call.end() and not (
                # Filled or counted up in a loop.
                re.search(r"\b(?:for|while)\b", scope[:call.start()])
                and re.search(_name(name), scope[call.end():])):
            return True
    return False


# ---------------------------------------------------------------------------
# hash(secret + message) as a signature
# ---------------------------------------------------------------------------

_SIGNS = re.compile(r"(?i)^(?!.*(?:assign|design|signup|signal|machine|macro|author(?!i[sz])))\w*(?:sig|mac|verify|expected|auth)")
_KEY_VAR = r"[\w.]*(?i:secret(?:_?key)?|(?:signing|hmac|mac|shared)_?key)"
_HASHED_FIRST = "|".join((
    rf"\bcreateHash\([\x22\x27](?i:sha-?(?:1|256|512)|md5)[\x22\x27]\)\.update\((?:{_KEY_VAR}\s*\+(?!\s*\w*(?i:salt))|`\$\{{{_KEY_VAR}\}}[^`\n]*\$\{{|{_KEY_VAR}\)\.update\(|Buffer\.concat\(\[{_KEY_VAR},)",
    rf"\b(?:sha256|sha512|sha1|md5)\.Sum\d*\((?:\[\]byte\({_KEY_VAR}\s*\+(?!\s*\w*(?i:salt))|append\((?:\[\]byte\()?{_KEY_VAR}\b)",
    rf"\bhashlib\.(?:sha256|sha512|sha1|md5)\((?:\(?{_KEY_VAR}(?:\.encode\(\))?\s*\+(?!\s*\w*(?i:salt))|f[\x22\x27]\{{{_KEY_VAR}\}}[^\x22\x27\n]*\{{)",
    rf"\b(?:Sha256|Sha512|Sha1|Md5)::(?:new\(\)\.chain_update\(&?{_KEY_VAR}\)\.chain_update|new_with_prefix\(&?{_KEY_VAR}\)\.chain_update|digest\(&?\[&?{_KEY_VAR},)",
))
_HASH_STARTED = (
    r"(?m)\bcreateHash\([\x22\x27](?i:sha-?(?:1|256|512)|md5)[\x22\x27]\)\s*(?:;|$)|\b(?:sha256|sha512|sha1|md5)\.New\(\)"
    r"|\bhashlib\.(?:sha256|sha512|sha1|md5)\(|\b(?:Sha256|Sha512|Sha1|Md5)::new\(\)\s*;")


@_prepared
def hash_as_mac(text):
    if not re.search(rf"(?i)secret|(?:signing|hmac|mac|shared)_?key", text):
        return False
    for m in re.finditer(_HASHED_FIRST, text):
        if any(map(_SIGNS.match, _enclosing_names(text, m.start()))):
            return True
    for var, m in _set_from(text, _HASH_STARTED):
        rest = text[m.end():m.end() + 400]
        name = _name(var)
        keyed = rf"{name}\.(?:update|write|Write)\((?:\[\]byte\()?&?{_KEY_VAR}[^\n+]*\)"
        keyed_first = re.match(rf"{_KEY_VAR}(?:\.encode\(\))?\)\s*\n\s*{name}\.update\(", rest)
        if (keyed_first or re.match(rf"[\s;)]*{keyed}[;\s]*{name}\.(?:update|write|Write)\(", rest)) and any(
                map(_SIGNS.match, _enclosing_names(text, m.start()))):
            return True
    return False


# ---------------------------------------------------------------------------
# A JWT that is not signed, or that chooses how it is checked
# ---------------------------------------------------------------------------

# Calls of the jsonwebtoken crate, the first by its names in older versions too.
_RUST_UNCHECKED_READ = (
    r"(?<!fn )\b(?:dangerous_(?:insecure|unsafe)_decode(?:_with_validation)?|insecure_decode(?:_claims)?)(?:::<[^\n()]{1,80}>)?\(")
_RUST_CHECK_OFF = r"\.insecure_disable_signature_validation\(\)"
# A token, a key and what to check.
_RUST_READ = r"(?<!fn )(?<![\w.:])(?:jsonwebtoken::|jwt::)?decode(?:::<[^\n()]{1,80}>)?\((?=[^;,]{1,200},[^;,]{1,200},)"


def _rust_jwt_not_verified(text):
    if "insecure_" not in text and "unsafe_decode" not in text or not re.search(r"(?i)jwt|jsonwebtoken|claims", text):
        return False
    text = _without_comment_lines(text)
    off = len(re.findall(_RUST_CHECK_OFF, text))
    if not off and not re.search(_RUST_UNCHECKED_READ, text):
        return False
    # Reading the token before a second call checks it is fine, and so is reading only when it ends.
    used = set(re.findall(r"\bclaims\.(\w+)", text))
    return len(re.findall(_RUST_READ, text)) <= off and not (used and used <= {"exp", "iat"})


@_prepared
def jwt_not_verified(text):
    if _rust_jwt_not_verified(text):
        return True
    if re.search(
            r"\bjwt\.(?:verify|decode)\([^;]{0,200}\balgorithms\s*[:=]\s*\[[^\]]{0,100}[\x22\x27]none[\x22\x27]"
            r"|\bUnsecuredJWT\.decode\(|\bInsecureSkipSignatureCheck:\s*true|\breturn jwt\.UnsafeAllowNoneSignatureType\b"
            r"|\balgorithms=\[jwt\.get_unverified_header\(", text):
        return True
    # Reading the token before a second call checks it is fine.
    unchecked = r"\bjwt\.decode\((?:[^()]|\([^()]*\)){0,200}?[\x22\x27]verify_signature[\x22\x27]\s*:\s*False(?:[^()]|\([^()]*\)){0,100}\)(?!\s*(?:\[|\.get\()[\x22\x27](?:exp|iat)[\x22\x27])"
    if re.search(unchecked, text) and not re.search(
            r"\bjwt\.decode\((?![^\n]{0,200}\bverify(?:_signature[\x22\x27]\s*:|=)\s*False)", re.sub(unchecked, "", text)):
        return True
    for name, scope in _assigned(text, r"\bjwt\.get_unverified_header\("):
        used = re.search(rf"\balgorithms=\[{_name(name)}(?:\[|\.get\()", scope)
        if used and not re.search(rf"\b(?:if|assert)\b[^\n]{{0,200}}\balg", scope[:used.start()]):
            return True
    return False


# ---------------------------------------------------------------------------
# A verification key that is empty or well known when its setting is missing
# ---------------------------------------------------------------------------

_ENV_DEFAULT = "|".join((
    r"\bos\.Getenv\(", r"\bprocess\.env(?:\.\w+|\[[\x22\x27]\w+[\x22\x27]\])\s*(?:\|\||\?\?)\s*[\x22\x27]",
    r"\bos\.(?:getenv|environ\.get)\([\x22\x27]\w+[\x22\x27](?:,\s*[\x22\x27]|\)\s*or\s*[\x22\x27])",
    r"\benv::var\([^)\n]{1,60}\)\.unwrap_or(?:_default\(\)|\(\x22|\(String::new|_else\(\|_\|\s*(?:\x22|String::))",
))
_VERIFY_CALLS = "|".join((
    r"\bhmac\.New\(\w[\w.]*,\s*(?:\[\]byte\()?(?:%s)", r"\bsubtle\.ConstantTimeCompare\([^\n]{0,60}?(?:%s)",
    r"\*jwt\.Token\)[^\n]{0,60}\{\s*return (?:\[\]byte\()?(?:%s)",
    r"\bcreateHmac\([^,\n]{1,30},\s*(?:%s)", r"\btimingSafeEqual\([^\n]{0,80}?(?:%s)", r"\bjwt(?:\.v|V)erify\(\s*[\w.]+,\s*(?:%s)",
    r"\bhmac\.(?:new|digest)\((?:bytes\()?(?:%s)", r"\bhmac\.new\([^\n]{0,60}\bkey=(?:%s)",
    r"\b(?:hmac|secrets)\.compare_digest\([^\n]{0,80}?(?:%s)", r"\bjwt\.decode\(\s*[\w.]+,\s*(?:key=)?(?:%s)",
    r"::new_from_slice\(\s*&?(?:%s)", r"\bhmac::Key::new\([^,\n]{1,40},\s*&?(?:%s)", r"\bDecodingKey::from_secret\(\s*&?(?:%s)",
    r"\.ct_eq\(\s*&?(?:%s)",
))


def _checked(name, fallback_is_text):
    """The code looks at whether the value is the fallback."""
    n = _name(name)
    if fallback_is_text:
        return rf"{n}\s*[!=]==?\s*(?:[\x22\x27](?![\x22\x27])|[A-Z]\w+)|{n}\s+(?:not\s+)?in\b|\.includes\({n}\)"
    return (
        rf"!\s*{n}|\bnot\s+{n}|{n}\s*[!=]==?\s*(?:[\x22\x27]|\w+[,)\s])|\blen\(\s*{n}|{n}\.(?:is_empty|len|length|byteLength)\b"
        rf"|\bif\s*\(?\s*{n}\s*[:)]|\b(?:assert|bool)\b\s*\(?\s*!?{n}|{n}\s*(?:&&|and\b)|\b(?:if|elif)\s+{n}\s+in\b"
        rf"|TrimSpace\({n}\)\s*==|{n}\.trim\(\)\.is_empty")


@_prepared
def fallback_key(text):
    if not re.search(r"(?i)hmac|jwt|ConstantTime|timingSafeEqual|compare_digest|ct_eq|DecodingKey", text):
        return False
    if re.search(_VERIFY_CALLS.replace("%s", _ENV_DEFAULT), text):
        return True
    for name, m in _set_from(text, _ENV_DEFAULT):
        scope = _scope(text, m.end())
        is_text = m.group()[-1] in "\"'" and text[m.end():m.end() + 1] != m.group()[-1]
        if re.search(_VERIFY_CALLS.replace("%s", _name(name)), scope) and not re.search(_checked(name, is_text), scope):
            return True
    return False


# ---------------------------------------------------------------------------
# A server whose identity is not checked, in forms tls_verification_disabled does not know
# ---------------------------------------------------------------------------

# The start of a function that may check an SSH host key, and how it accepts one.
_JS_ARGS = r"\((?:[^(){}]|\([^(){}]{0,80}\)){0,200}\)"
_HOST_KEY_FUNCTIONS = (
    (r"\bhostVerifier(?:\s{0,9}(?::\s{0,9}\w+)?[:=]\s{0,9}(?:function\b\s{0,9}\w*)?)?\s{0,9}"
     rf"(?:{_JS_ARGS}|(?<=[:=\s])\w+(?=\s{{0,9}}=>))(?:\s{{0,9}}:\s{{0,9}}[\w<>]+)?(?:\s{{0,9}}=>)?\s{{0,9}}\{{",
     r"\breturn true\b|\b(?:return )?(?:cb|callback|done|next|verify|accept)\(true\)"),
    (r"\bHostKeyCallback(?:\s{0,9}(?::?=|:|\{\s{0,99}return\b))?\s{0,9}(?:ssh\.HostKeyCallback)?\(?\s{0,9}func\([^{}]{0,200}\{", r"\breturn nil\b"),
    (r"\bfn check_server_key\b[^{};]{0,400}\{", r"\b(?:return )?Ok\(\(?(?:self, )?true\)|\bfinished_bool\(true\)"),
)
# Any of these may be the check, or keep the key for one.
_MAY_CHECK = re.compile(
    r"\b(?:if|match|switch|case|false|Err|throw|panic|known_hosts|else|err)\b|[!=]=|&&|\|\||\?|(?i:equal|compare|verif|trust|check_|learn_)"
    r"|=(?!>)|\breturn\s+[^\s;}]|<-|\b(?:send|lock|set|emit|resolve|insert|push|has|get|includes|add|append|write\w*)\(")
_SSH_OPTION = re.compile(
    r"(?i)(?:(?<![a-z])|(?<=-o)|(?<=\\[nrt]))StrictHostKeyChecking(?:\\?[\x22\x27]?\s*[=:,]\s*\\?[\x22\x27]?|\s+)(?:no|off|false)(?![\w-])")
# Looking for the option in a command, or saying not to use it.
_LOOKS_FOR = re.compile(
    r"(?i)(?:(?:contains|includes|index_?of|match\w*|test|search|find\w*|count|prefix|suffix|starts_?with|ends_?with|replace\w*|remove|discard|compile)\([^)\n]{0,60}|[!=]==?\s*|\bcase\s+)"
    r"[rb]?[\x22\x27`][^\x22\x27`\n]{0,40}$"
    r"|\b(?:blocked|blocklist|denied|deny|forbid\w*|disallow\w*|banned|rejected|never|avoid|do not|don't|raise|throw|panic)(?![a-z(])"
    r"|(?:^|\s)(?:#|//)\s[^\x22\x27`]*$|^\s*/?\*\s")


def _inside(text, start, pair="{}", comment="//"):
    """The text from `start`, just after an opening bracket, up to its closing one, without comments and texts."""
    body = re.sub(r"\x22(?:[^\x22\\\n]|\\.)*\x22|\x27(?:[^\x27\\\n]|\\.){2,}\x27|`[^`]*`|" + comment + r"[^\n]*", "0", text[start:start + 3000])
    depth = 1
    for m in re.finditer("[" + re.escape(pair) + "]", body):
        depth += 1 if m.group() == pair[0] else -1
        if not depth:
            return body[:m.start()]
    return ""


def _accepts_any_key(text):
    """A paramiko policy that does nothing but log the key."""
    for m in re.finditer(r"\bdef missing_host_key\([^)]{0,200}\)[^:\n]{0,40}:", text):
        line_start = text.rfind("\n", 0, m.start()) + 1
        depth = _indent(text[line_start:m.start()] + "x")
        rest = text[m.end():m.end() + 2000]
        # Brackets and texts that go over more than one line are not statements.
        rest = re.sub(r"\x22{3}[^\x22]*\x22{3}|\x22[^\x22\n]*\x22|\x27[^\x27\n]*\x27|#[^\n]*", "0", rest)
        for _ in range(3):
            rest = re.sub(r"\([^()]*\)", "@", rest)
        body, ends = [], False
        for number, line in enumerate(rest.split("\n")):
            if line.strip() and number and _indent(line) <= depth:
                ends = True
                break
            body.append(line.strip())
        body = list(filter(None, body))
        # An edit can stop before the rest of the method.
        ends = ends or body and re.match(r"pass|return|\.\.\.", body[-1])
        if body and ends and all(re.fullmatch(
                r"0|pass|return(?: None| True)?|\.\.\.|print@|(?:\w+\.)*(?:_?log|warn|warning|info|debug|error)@"
                r"|client\.(?:_host_keys|get_host_keys@)\.add@", line) for line in body):
            return True
    return False


def _ssh_host_key_not_checked(text):
    lower = text.lower()
    if not any(word in lower for word in ("hostkey", "host_key", "known_hosts", "knownhosts", "server_key", "hostverifier", "nocheck")):
        return False
    text = _without_comment_lines(text)
    if re.search(
            # In JavaScript, a promise counts as a yes whatever it resolves to.
            rf"\bhostVerifier\s*(?::\s*\w+\s*)?[:=]\s*(?:async\b|(?:\w+|{_JS_ARGS})\s*(?::\s*\w+\s*)?=>\s*(?:true\b(?!\s*[&|?=])|\w+\(true\)))"
            r"|\basync\s+hostVerifier\s*\("
            r"|\bKnownHosts::Accept\b|\bServerCheckMethod::NoCheck\b|\bcnopts\.hostkeys\s*=\s*None\b"
            r"|\bset_missing_host_key_policy\(\s*(?:\w+\.)*MissingHostKeyPolicy\b", text):
        return True
    none = r"\bknown_hosts\s*=\s*None\b(?!\s+if\b)"
    if "asyncssh" in text and (
            re.search(r"[\x22\x27]known_hosts[\x22\x27]\]?\s*[:=]\s*None\b(?!\s+if\b)", text)
            or re.search(none, text) and any(
                count < _MAX_NAMES and re.search(none, _inside(text, m.end(), "()", "#"))
                for count, m in enumerate(re.finditer(r"\basyncssh\.\w+\(", text)))):
        return True
    for count, m in enumerate(_SSH_OPTION.finditer(text)):
        if count == _MAX_NAMES:
            break
        before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        # Then "in", as in `"..." in command`, or a regular expression's test.
        if not _LOOKS_FOR.search(before) and not re.match(
                r"[^\x22\x27\n]{0,40}(?:[\x22\x27]\s+(?:not\s+)?in\b|/\w*\.test\()", text[m.end():m.end() + 80]):
            return True
    for function, accepts in _HOST_KEY_FUNCTIONS:
        for count, m in enumerate(re.finditer(function, text)):
            if count == _MAX_NAMES:
                break
            body = _inside(text, m.end())
            other = re.sub(accepts, " ", body)
            if other != body and not _MAY_CHECK.search(other):
                return True
    return _accepts_any_key(text)


@_prepared
def server_not_checked(text):
    if _ssh_host_key_not_checked(text):
        return True
    if re.search(
            r"\brejectUnauthorized\s*=\s*false|\.InsecureSkipVerify\s*=\s*true|\.InsecureIgnoreHostKey\(\)|\bset_missing_host_key_policy\([^\n]{0,40}(?:AutoAdd|Warning)Policy\b"
            r"|NODE_TLS_REJECT_UNAUTHORIZED(?:[\x22\x27]\]\s*=|[\x22\x27]?\s*:)\s*[\x22\x27]0"
            r"|\bfn verify_server_cert\([^{]{0,600}\{\s*Ok\([\w:]{0,80}ServerCertVerified::assertion\(\)\)\s*\}", text):
        return True
    # A client that gets its own TLS settings, or a server that asks for no client certificate.
    return bool("use_preconfigured_tls" not in text
                and re.search(r"\b(?:tls_)?danger_accept_invalid_(?:certs|hostnames)\(true\)", text)
                or "SslAcceptor" not in text
                and re.search(r"\bset_verify\((?:\w+::)*SslVerifyMode::NONE\)", text))


# ---------------------------------------------------------------------------
# A password stored with a fast hash, or with a slow one made fast
# ---------------------------------------------------------------------------

_PASSWORD = r"(?:\w+\.)*(?i:\w*(?:password|passwd|passphrase|pwd))(?!\w|\.length)"
_FAST_HASH = "|".join((
    rf"\bhashlib\.(?:md5|sha\d+)\([^\n)]{{0,40}}{_PASSWORD}",
    rf"\bcreateHash\([\x22\x27](?i:md5|sha-?\d+)[\x22\x27]\)\.update\([^\n)]{{0,40}}{_PASSWORD}",
    rf"\b(?:md5|sha1|sha256|sha512)\.Sum\d*\(\[\]byte\([^\n)]{{0,40}}{_PASSWORD}",
    rf"\b(?:Md5|Sha1|Sha256|Sha512)::digest\(&?[^\n)]{{0,40}}{_PASSWORD}",
))
_FAST_KDF = "|".join((
    r"\bbcrypt\.hash(?:Sync|pw)?\([^,\n]{1,60},\s*[4-9]\s*[,)]", r"\bgensalt\((?:rounds=)?[4-9]\)",
    r"\bbcrypt\.GenerateFromPassword\([^,\n]{1,60},\s*(?:[4-9]|bcrypt\.MinCost)\)",
    r"\bpbkdf2(?:Sync|\.Key)?\((?:[^,\n]{1,60},\s*){2}[1-9]\d{0,3}\s*,", r"\bpbkdf2_hmac\((?:[^,\n]{1,60},\s*){3}[1-9]\d{0,3}\s*[,)]",
    r"\bPBKDF2HMAC\([^;]{0,200}\biterations=[1-9]\d{0,3}\b",
))
# The slow hash runs on the result, the first characters are looked up in a list of leaked
# passwords, the two sides of a comparison are hashed, or a protocol says what to hash.
_NOT_STORED = re.compile(
    r"(?i)bcrypt|argon2|scrypt|pbkdf|pwned|hibp|mysql_native|scram|realm|ConstantTimeCompare|timingSafeEqual|compare_digest|ct_eq")
_IMPORT = r"(?m)^(?:import|from|use)\b[^\n]*|^[^\n]*\brequire\([^\n]*"


@_prepared
def weak_password_hash(text):
    if re.search(_FAST_KDF, text):
        return True
    text = re.sub(_IMPORT, "", text)
    return any(not _NOT_STORED.search(text[max(m.start() - 300, 0):m.end() + 300]) for m in re.finditer(_FAST_HASH, text))


# ---------------------------------------------------------------------------
# A key written in the code
# ---------------------------------------------------------------------------

# Not a public key, nor a label that a protocol uses as the key.
_KEY_TEXT = (
    r"(?:\[\]byte\()?b?(?!.(?:-----BEGIN (?:\w+ )?(?:PUBLIC|CERT)|WebAppData|Bitcoin seed))"
    r"(?:\x22[^\x22\n]{6,}\x22|\x27[^\x27\n]{6,}\x27)(?!\s*[+%]|\.join)")
_KEY_CALLS = "|".join((
    r"\bjwt\.(?:sign|encode)\(\s*(?:[\w.]+|\{[^}]{0,200}\}),\s*KEY", r"\bjwt\.(?:verify|decode)\(\s*[\w.]+,\s*KEY",
    r"\bcreateHmac\([^,\n]{1,30},\s*KEY", r"\bcreate(?:C|Dec)ipheriv\([^,\n]{1,40},\s*KEY",
    r"\bhmac\.new\(\s*KEY", r"\bhmac\.New\(\w[\w.]*,\s*KEY", r"\baes\.NewCipher\(KEY", r"\.SignedString\(KEY",
    r"\bFernet\(KEY", r"\bAES\.new\(KEY", r"\b(?:AESGCM|ChaCha20Poly1305)\(KEY", r"\b(?:Encoding|Decoding)Key::from_secret\(&?KEY",
))


_SET = r"(?m)^[ \t]*(?:(?:export|const|let|var|final|static|private|public|readonly|pub)\s+)*(?:self\.|this\.)?%s(?:\s?:\s?[^=\n]{1,40})?\s?:?=(?!=)\s*"


@_prepared
def key_in_code(text):
    if re.search(_KEY_CALLS.replace("KEY", _KEY_TEXT), text):
        return True
    used = _KEY_CALLS.replace("KEY", r"(?:\[\]byte\()?([A-Za-z_]\w*)(?:\.(?:encode|as_ref|as_bytes)\(\))?(?!\s*=|[\w.(\[])")
    for count, m in enumerate(re.finditer(used, text)):
        if count == _MAX_NAMES:
            break
        name = re.escape(next(filter(None, m.groups())))
        # The last place before the call that sets the variable.
        before = text[max(m.start() - _MAX_SCOPE, 0):m.start()]
        for found in list(re.finditer(_SET % name, before))[-1:]:
            rest = before[found.end():]
            if re.match(_KEY_TEXT + r"\)?\s*(?:[;\n#]|//|$)", rest) and len(_scope(before, found.end())) == len(rest) \
                    and not re.search(rf"\b(?:def|func|function|fn)\b[^\n]*\b{name}\b", rest):
                return True
    return False


# ---------------------------------------------------------------------------
# A signature or a password hash on a hash under 384 bits
# ---------------------------------------------------------------------------

_SHORT = r"(?i:md5|sha-?(?:1|224|256))"
# The rest of a call's arguments, with the calls among them.
_ARGS = r"(?:[^;()]|\((?:[^;()]|\([^;()]{0,100}\)){0,200}\))"
_JOSE = r"[\x22\x27](?:RS|ES|PS)256[\x22\x27]"
_SIGNED_SHORT = "|".join((
    # Only where a token is made: a check has to accept what the issuer uses.
    rf"\bjwt\.(?:sign|encode)\({_ARGS}{{0,200}}?{_JOSE}", rf"\bsetProtectedHeader\([^;)]{{0,100}}?{_JOSE}",
    r"\bNewWithClaims\(\s*(?:\w+\.)?SigningMethod(?:RS|ES|PS)256\b", r"\bHeader::new\(\s*Algorithm::(?:RS|ES|PS)256\b",
    rf"\bcreateSign\(\s*[\x22\x27](?i:rsa-)?{_SHORT}[\x22\x27]", rf"\bcrypto\.sign\(\s*[\x22\x27](?i:rsa-)?{_SHORT}[\x22\x27]",
    rf"\.sign\(\s*\{{(?![^}}]{{0,120}}\bHMAC\b)[^}}]{{0,80}}?\bhash:\s*(?:\{{\s*name:\s*)?[\x22\x27]{_SHORT}[\x22\x27]",
    r"\.sign\((?:(?!\.verify\(|\bhashes\.Hash\(|\n\s*\w+ = )[^;]){0,200}?\bhashes\.SHA(?:1|224|256)\(", rf"\brsa\.Sign(?:PKCS1v15|PSS)\({_ARGS}{{0,120}}?\bcrypto\.SHA(?:1|224|256)\b",
))
_PBKDF2_SHORT = "|".join((
    rf"\bPBKDF2HMAC\({_ARGS}{{0,80}}?\bhashes\.SHA(?:1|224|256)\(", rf"\bpbkdf2_hmac\(\s*(?:hash_name=)?[\x22\x27]{_SHORT}[\x22\x27]",
    rf"\bpbkdf2(?:Sync)?\([^;{{}}]{{1,200}}?[\x22\x27]{_SHORT}[\x22\x27]", rf"\bname:\s*[\x22\x27]PBKDF2[\x22\x27][^}}]{{0,200}}?\bhash:\s*[\x22\x27]{_SHORT}[\x22\x27]",
    rf"\bpbkdf2\.Key\({_ARGS}{{0,200}}?\bsha(?:1|256)\.New\b", r"\bpbkdf2_hmac(?:_array)?::<(?:\w+::)*Sha(?:1|224|256)\b",
))


@_prepared
def short_signing_hash(text):
    # weak_password_hash already speaks of a password hash that is also too fast.
    return bool(re.search(_SIGNED_SHORT, text)) or any(
        not re.match(_FAST_KDF, text[m.start():]) for m in re.finditer(_PBKDF2_SHORT, text))


# ---------------------------------------------------------------------------
# AES with a key under 256 bits
# ---------------------------------------------------------------------------

_SHORT_AES = "|".join((
    r"\bcreateCipheriv\(\s*[\x22\x27](?i:aes-?(?:128|192))", r"\bgenerateKey(?:Sync)?\(\s*[\x22\x27]aes[\x22\x27],\s*\{\s*length:\s*(?:128|192)\b",
    # The length given with AES-CTR may be that of its counter.
    r"\bname:\s*[\x22\x27]AES-(?!CTR)\w+[\x22\x27],\s*length:\s*(?:128|192)\b", r"\blength:\s*(?:128|192),\s*name:\s*[\x22\x27]AES-(?!CTR)\w+[\x22\x27]",
    r"\bAES(?:GCM|CCM)\.generate_key\((?:bit_length=)?(?:128|192)\b", r"\bFernet\(",
    r"\bAes(?:128|192)\w*(?:::<[^>\n]{1,40}>)?::new", r"[\x22\x27]A(?:128|192)(?:GCM|KW|GCMKW|CBC-HS\d{3})[\x22\x27]",
))


@_prepared
def short_cipher_key(text):
    # Code that only reads what is stored has to use what it was stored with.
    if re.search(r"(?i)decrypt|decipher", text) and not re.search(
            r"(?i)encrypt(?!ed|ion)|seal(?!ed)|createcipher|generate_?key", text):
        return False
    if re.search(_SHORT_AES, text):
        return True
    return any(re.search(rf"\bcreateCipheriv\(\s*{_name(name)}", scope)
               for name, scope in _assigned(text, r"[\x22\x27](?i:aes-?(?:128|192))[\w-]*[\x22\x27]"))


# ---------------------------------------------------------------------------
# A kind of key that the announcement in _ANNOUNCED does not list
# ---------------------------------------------------------------------------

_CURVE = r"[\x22\x27](?:P-(?:192|224|256)|p256|prime192v1|secp224r1|prime256v1|secp256[kr]1|K-256|[Xx]25519|[Ee]d25519|[Xx]448|[Ee]d448|Curve25519)[\x22\x27]"
_QUANTUM_WEAK = "|".join((
    rf"\bgenerateKey(?:Pair)?(?:Sync)?\(\s*(?:\{{\s*name:\s*)?{_CURVE}", rf"\bgenerateKey(?:Pair)?(?:Sync)?\({_ARGS}{{0,80}}?\bnamedCurve:\s*{_CURVE}",
    rf"\bcreateECDH\(\s*{_CURVE}", r"\bnacl\.(?:sign|box)\.keyPair\(",
    r"\b(?:X25519|Ed25519|X448|Ed448)PrivateKey\.generate\(", r"\bec\.generate_private_key\(\s*(?:curve=)?ec\.SECP(?:192|224|256)\w1\(",
    r"\bSigningKey\.generate\(\s*(?:\)|curve=(?:\w+\.)?(?:NIST(?:192|224|256)p|SECP256k1|Ed25519)\b)", rf"\bECC\.generate\(\s*curve={_CURVE}",
    r"\bed25519\.GenerateKey\(", r"\becdh\.(?:X25519|P256)\(\)\.GenerateKey\(", r"\becdsa\.GenerateKey\(\s*elliptic\.P(?:224|256)\(",
))
_RUST_CURVES = r"\b(?:x25519_dalek|ed25519_dalek|p256|k256)::"
_RUST_KEY = r"\b(?:SigningKey|SecretKey|EphemeralSecret|ReusableSecret|StaticSecret)::(?:generate|random|try_from_rng)\w*\("


@_prepared
def quantum_weak_key(text):
    code = re.sub(r"(?://|#).*", "", text)
    made = [m.group() for m in re.finditer(_QUANTUM_WEAK, code)]
    if re.search(_RUST_CURVES, code):
        made += re.findall(_RUST_KEY, code)
    if re.search(r"(?i)ml_?-?kem", code):
        # A key exchange beside ML-KEM is half of a hybrid, which is there on purpose.
        made = [m for m in made if not re.search(r"(?i)x25519|curve25519|x448|ecdh|ephemeral|static|reusable|box", m)]
    return bool(made)


_ANNOUNCED = "The U.S. government's public announcement of December 2, 2026 (https://media.defense.gov/2026/Dec/01/2004039413/-1/-1/0/CSA_Immediate_Actions_Push_Toward_PQC.PDF) lists ML-KEM-1024 for key exchange and ML-DSA-87 for signatures"
_NOT_ENDORSED = " Not affiliated with or endorsed by the U.S. government."
# What is stored already, or what another system picked, cannot be changed on this side alone.
_ASK_FIRST = " Ask before changing what existing data, keys or other systems depend on."


def _has(regex):
    return _prepared(lambda text: bool(re.search(regex, text)))


def _key_size(sizes, more=""):
    return _has((
        r"\bgenerate_private_key\([^)]{0,80}?(?:key_size=|65537,\s*)SIZE\b|\bRSA\.generate\(SIZE\b|\brsa\.GenerateKey\([^,\n]{1,40},\s*SIZE\)|\bmodulusLength:\s*SIZE\b|\bRsaPrivateKey::new\([^,\n]{1,40},\s*SIZE\)|\bRsa::generate\(SIZE\)|"
        r"\bdh\.generate_parameters\([^)]{0,80}?key_size=SIZE\b|\bcreateDiffieHellman\(SIZE\b"
        + more).replace("SIZE", f"(?:{sizes})"))


def _tls(openssl, go, node, rust):
    """A TLS version that is asked for, the least allowed or the most."""
    return _has(
        rf"\bssl\.PROTOCOL_{openssl}\b|\b(?:min|max)imum_version\s*=\s*(?:ssl\.)?TLSVersion\.{openssl}\b|\bsecureProtocol:\s*[\x22\x27]{openssl}_(?:client_|server_)?method|"
        rf"\bM(?:in|ax)Version\s*[:=]\s*tls\.Version{go}\b|"
        rf"\b(?:m(?:in|ax)Version:|DEFAULT_M(?:IN|AX)_VERSION\s*=)\s*[\x22\x27]{node}[\x22\x27]|"
        rf"\b(?:m(?:in|ax)_(?:tls|protocol)|set_m(?:in|ax)_proto)_version\((?:Some\()?(?:\w+::)+{rust}\b")


CRYPTO_PATTERNS = [
    {
        "ruleName": "server_not_verified",
        "path_filter": _CODE,
        "check": server_not_checked,
        "reminder": "⚠️ Security Warning: The server's certificate or SSH host key is not checked, so it can be impersonated. Trust its CA, or check the certificate yourself. For SSH, compare the key with one you already have, such as in known_hosts.",
    },
    {
        "ruleName": "timing_unsafe_compare",
        "path_filter": _CODE,
        "check": unsafe_compare,
        "reminder": "⚠️ Security Warning: Comparing a MAC, token or password with an ordinary comparison lets an attacker guess it from response times. Use hmac.Equal or subtle.ConstantTimeCompare (Go), crypto.timingSafeEqual (Node), hmac.compare_digest (Python), or Mac::verify_slice or subtle::ConstantTimeEq (Rust).",
    },
    {
        "ruleName": "weak_random_secret",
        "path_filter": _CODE,
        "check": weak_random,
        "reminder": "⚠️ Security Warning: This secret comes from a predictable random number generator. Use crypto/rand (Go), crypto.randomBytes or crypto.getRandomValues (JavaScript), secrets (Python), or OsRng or getrandom (Rust).",
    },
    {
        "ruleName": "broken_cipher",
        "path_filter": _CODE,
        "check": _has(
            r"\b(?:DES3?|ARC[24]|Blowfish|CAST)\.new\(|\balgorithms\.(?:TripleDES|ARC4|Blowfish|IDEA|SEED|CAST5)\(|\b(?:des\.New(?:TripleDES)?|rc4\.New|blowfish\.New(?:Salted)?)Cipher\(|\b(?:Des|TdesEde[23]|Rc4|Blowfish)::new|"
            r"\bcreateCipheriv\(\s*[\x22\x27](?i:des|rc[24]|bf|blowfish)[\w-]*[\x22\x27]|\bCryptoJS\.(?:mode\.ECB\b|(?:DES|TripleDES|RC4)\.encrypt\()"),
        "reminder": "⚠️ Security Warning: ECB, DES, Triple DES, RC2, RC4 and Blowfish are broken. Use AES-256-GCM.",
    },
    {
        "ruleName": "fixed_nonce",
        "path_filter": _CODE,
        "check": fixed_nonce,
        "reminder": "⚠️ Security Warning: This nonce is the same for every message, which breaks the encryption once the key is used twice. Use a random value or a counter for each message.",
    },
    {
        "ruleName": "hash_as_mac",
        "path_filter": _CODE,
        "check": hash_as_mac,
        "reminder": "⚠️ Security Warning: Hashing a secret followed by a message lets an attacker forge the hash of a longer message. Use HMAC.",
    },
    {
        "ruleName": "jwt_not_verified",
        "path_filter": _CODE,
        "check": jwt_not_verified,
        "reminder": "⚠️ Security Warning: This accepts unsigned JWTs, or lets the token choose how it is checked, so tokens can be forged. Verify the signature with a fixed list of algorithms that does not include \"none\".",
    },
    {
        "ruleName": "fallback_verification_key",
        "path_filter": _CODE,
        "check": fallback_key,
        "reminder": "⚠️ Security Warning: This key or token is empty or a known value when its environment variable is not set, so anyone can pass the check. Fail at startup when it is missing.",
    },
    {
        "ruleName": "weak_password_hash",
        "path_filter": _CODE,
        "check": weak_password_hash,
        "reminder": "⚠️ Security Warning: This password hash is fast, so a stolen hash is quickly guessed. Use Argon2id, scrypt or bcrypt with their recommended cost.",
    },
    {
        "ruleName": "key_in_code",
        "path_filter": _CODE,
        "check": key_in_code,
        "reminder": "⚠️ Security Warning: This key is written in the code, so anyone who can read the code can use it. Load it from a secret store or the environment, and replace it if it was ever used.",
    },
    {
        "ruleName": "weak_key_size",
        "path_filter": _CODE,
        "check": _key_size("512|768|1024"),
        "reminder": "⚠️ Security Warning: RSA and Diffie-Hellman keys under 2048 bits can be broken. Use at least 3072 bits.",
    },
    {
        "ruleName": "short_key",
        "path_filter": _CODE,
        "check": _key_size("1536|2048", r"|\b(?:getDiffieHellman|createDiffieHellmanGroup)\(\s*[\x22\x27]modp(?:1|2|5|14)[\x22\x27]"),
        "reminder": "⚠️ Security Warning: For RSA and Diffie-Hellman, use keys of at least 3072 bits, or ML-KEM-1024 and ML-DSA-87 where they are available." + _ASK_FIRST,
    },
    {
        "ruleName": "old_tls_version",
        "path_filter": _CODE,
        "check": _tls(r"(?:SSLv[23]|TLSv1(?:_1)?)", r"(?:SSL30|TLS1[01])", r"TLSv1(?:\.1)?", r"(?:Sslv3|SSL3|TLS_1_[01]|Tlsv1[01]|TLS1(?:_1)?)"),
        "reminder": "⚠️ Security Warning: TLS 1.1 and older have known weaknesses. Require TLS 1.3, or TLS 1.2 where the other end cannot use 1.3.",
    },
    {
        "ruleName": "tls_1_2_allowed",
        "path_filter": _CODE,
        "check": _tls("TLSv1_2", "TLS12", r"TLSv1\.2", "(?:TLS_1_2|Tlsv12|TLS1_2)"),
        "reminder": "⚠️ Security Warning: Require TLS 1.3. Allow TLS 1.2 only where the other end cannot use 1.3." + _ASK_FIRST,
    },
    {
        "ruleName": "short_cipher_key",
        "path_filter": _CODE,
        "check": short_cipher_key,
        "reminder": "⚠️ Security Warning: This AES key is shorter than 256 bits. Use AES-256-GCM." + _ASK_FIRST,
    },
    {
        "ruleName": "short_signing_hash",
        "path_filter": _CODE,
        "check": short_signing_hash,
        "reminder": "⚠️ Security Warning: This signature or password hash uses a hash shorter than SHA-384. Use SHA-384 or SHA-512, such as ES384 with a P-384 key, or PBKDF2 with SHA-512." + _ASK_FIRST,
    },
    {
        "ruleName": "quantum_weak_key",
        "path_filter": _CODE,
        "check": quantum_weak_key,
        "reminder": "⚠️ Security Warning: " + _ANNOUNCED + ", or P-384 until those are available. This key is of another kind, so consider one of those." + _ASK_FIRST + _NOT_ENDORSED,
    },
    {
        "ruleName": "small_post_quantum_key",
        "path_filter": _CODE,
        "check": _has(
            r"\bmlkem\.(?:GenerateKey|NewDecapsulationKey)768\(|\b(?:mlkem|kyber)(?:512|768)\.GenerateKey|\bmldsa(?:44|65)\.(?:GenerateKey|NewKeyFromSeed|Sign)|\bslhdsa\.(?:GenerateKey|Sign)|"
            r"\bMLKEM(?:512|768)PrivateKey\.generate\(|\bMLDSA(?:44|65)PrivateKey\.generate\(|\bml_kem_?(?:512|768)(?:\.keygen\(|::KG\b)|\bml_dsa_?(?:44|65)(?:\.|::)(?:try_)?(?:keygen|sign)|\bslh_dsa\w*\.(?:keygen|sign)\(|"
            r"\bMlKem(?:512|768)::(?:generate|from_seed)|\bMlDsa(?:44|65)::(?:key_gen|from_seed)|"
            r"\b(?:generateKeyPair(?:Sync)?|KeyEncapsulation|Signature)\(\s*[\x22\x27](?:(?i:ml-kem-(?:512|768)|ml-dsa-(?:44|65)|slh-dsa-[\w-]+)|Kyber\d+|Dilithium\d|SPHINCS\+[\w-]+)[\x22\x27]"),
        "reminder": "⚠️ Security Warning: " + _ANNOUNCED + ". Prefer those to other sizes and post-quantum algorithms. Keep ML-KEM-768 where it is part of a TLS hybrid such as X25519MLKEM768." + _ASK_FIRST + _NOT_ENDORSED,
    },
]
