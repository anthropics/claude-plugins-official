# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
Checks for common cryptography mistakes in Go, JavaScript/TypeScript, Python and Rust.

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
    rf"{_REQ}\.(?:headers\.get|header|get|query)\([\x22\x27]{_CRED_KEY}[\x22\x27]\)",
    rf"{_REQ}\.(?:headers|query|cookies)(?:\.{_CRED_KEY}|\[[\x22\x27]{_CRED_KEY}[\x22\x27]\])",
    rf"(?:\bheaders\(\)|(?<!\.)\bheaders|{_REQ}\.headers)\.get\((?:\"{_CRED_KEY}\"|[\w:]{{0,20}}(?:AUTHORIZATION))\)",
))
_MAC = (
    r"\bcreateHmac\([^;\n]{0,200}\.digest\([^)\n]{0,20}\)"
    r"|\bhex::encode\(\w+\.finalize\(\)\.into_bytes\(\)\)|\bhmac::sign\([^;\n]{0,80}\)")
_MAC_STARTED = r"\bhmac\.New\(|\bcreateHmac\("
# Comparing with a fixed text or nothing only asks if a value is there.
_FIXED = r"(?:nil|null|undefined|void 0|None|true|false|-?\d+|\x22[^\x22\n]*\x22|\x27[^\x27\n]*\x27|``|Some\(\x22[^\n]*)"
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
    if not re.search(r"(?i)hmac|header|query|cookies|FormValue|BasicAuth", text):
        return False
    values = f"{_MAC}|{_RECEIVED}"
    if _compares(text, values):
        return True
    scans = iter(range(_MAX_NAMES))
    for name, scope in _assigned(text, values):
        if _compares(scope, _name(name), _cut_from(text, name)):
            return True
    for name, scope in _assigned(text, _MAC_STARTED):
        done = rf"{_name(name)}\.(?:Sum|digest)\([^)\n]{{0,20}}\)"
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
    r"|\bfastrand::\w+\(|\bSmallRng::\w+\(|\w::seed_from_u64\(")
_NOT_SECRET_LINE = re.compile(r"(?i)jitter|backoff|sleep|delay|timeout|\bawait\b|=>\s*\{")
_PICKS_ONE = re.compile(r"(?:=|:|return)\s*&?[\w.]+(?:\[|\.choose\(|\.get\()")
_KEPT = r"(?!\(|\.(?!(?:String|to|join|slice|sub|iter|into|reverse|hex|concat)))"


def _returned(text, pos, depth):
    """The value made at `pos` is part of what its function, indented by `depth`, returns."""
    start = text.rfind("\n", 0, pos) + 1
    if re.search(r"\breturn\b[^;}]*$", text[max(start - 300, 0):pos]):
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
        makes = _MAKES_SECRET if m.group().startswith("Math") else _MAKES_TOKEN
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

@_prepared
def jwt_not_verified(text):
    if re.search(
            r"\bjwt\.(?:verify|decode)\([^;]{0,200}\balgorithms\s*[:=]\s*\[[^\]]{0,100}[\x22\x27]none[\x22\x27]"
            r"|\bUnsecuredJWT\.decode\(|\bInsecureSkipSignatureCheck:\s*true|\breturn jwt\.UnsafeAllowNoneSignatureType\b"
            r"|\balgorithms=\[jwt\.get_unverified_header\(", text):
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

@_prepared
def tls_not_checked(text):
    if re.search(
            r"\brejectUnauthorized\s*=\s*false|\.InsecureSkipVerify\s*=\s*true|\.InsecureIgnoreHostKey\(\)"
            r"|NODE_TLS_REJECT_UNAUTHORIZED(?:[\x22\x27]\]\s*=|[\x22\x27]?\s*:)\s*[\x22\x27]0"
            r"|\bfn verify_server_cert\([^{]{0,600}\{\s*Ok\([\w:]{0,80}ServerCertVerified::assertion\(\)\)\s*\}", text):
        return True
    # A client that gets its own TLS settings, or a server that asks for no client certificate.
    return bool("use_preconfigured_tls" not in text
                and re.search(r"\b(?:tls_)?danger_accept_invalid_(?:certs|hostnames)\(true\)", text)
                or "SslAcceptor" not in text
                and re.search(r"\bset_verify\((?:\w+::)*SslVerifyMode::NONE\)", text))


CRYPTO_PATTERNS = [
    {
        "ruleName": "server_not_verified",
        "path_filter": _applies(".go", ".rs", *_JS_EXTS),
        "check": tls_not_checked,
        "reminder": "⚠️ Security Warning: The server's certificate or SSH host key is not checked, so it can be impersonated. Trust its CA, or check the certificate or host key yourself.",
    },
    {
        "ruleName": "timing_unsafe_compare",
        "path_filter": _applies(".go", ".rs", *_JS_EXTS),
        "check": unsafe_compare,
        "reminder": "⚠️ Security Warning: Comparing a MAC, token or password with an ordinary comparison lets an attacker guess it from response times. Use hmac.Equal or subtle.ConstantTimeCompare (Go), crypto.timingSafeEqual (Node), or Mac::verify_slice or subtle::ConstantTimeEq (Rust).",
    },
    {
        "ruleName": "weak_random_secret",
        "path_filter": _applies(".go", ".rs", *_JS_EXTS),
        "check": weak_random,
        "reminder": "⚠️ Security Warning: This secret comes from a predictable random number generator. Use crypto/rand (Go), crypto.randomBytes or crypto.getRandomValues (JavaScript), or OsRng or getrandom (Rust).",
    },
    {
        "ruleName": "broken_cipher",
        "path_filter": _applies(*_JS_EXTS),
        "regex": r"\bcreateCipheriv\(\s*[\x22\x27](?i:des|rc[24]|bf|blowfish)[\w-]*[\x22\x27]|\bCryptoJS\.(?:mode\.ECB\b|(?:DES|TripleDES|RC4)\.encrypt\()",
        "reminder": "⚠️ Security Warning: ECB, DES, Triple DES, RC2, RC4 and Blowfish are broken. Use AES-GCM or ChaCha20-Poly1305.",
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
]
