# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
The checks of crypto_patterns.py for Java, Kotlin, C#, Ruby and PHP.

They keep its rule names and advice. Like patterns.py, this has no I/O.
"""
import functools
import re

from crypto_patterns import (
    _CRED_KEY, _KEY_VAR, _MAX_NAMES, _MAX_SCOPE, _MAX_TEXT, _NAMED_SECRET, _NOT_STORED, _ONE_MESSAGE_KEY,
    _PASSWORD_KEY, _RANDOM_SALT, _SECRET_NAME, _SIGNS, CRYPTO_PATTERNS, _indent, _line, _prepared, _scope)

_TEST_FILE = re.compile(
    r"(?:(?:(?:Tests?|TestCase|IT)\.(?:java|kts?|cs|php)|(?<!Key)Spec\.(?:kt|php))|(?:_spec|_test)\.(?:rb|php)|(?:^|[/\\])test_[^/\\]*\.(?:rb|php))$"
    r"|[/\\]src[/\\](?:test\w*|\w+Test)[/\\]|[/\\][\w.]+\.(?:\w+)?Tests?[/\\]|[/\\](?:testdata|fixtures)[/\\]")

_JVM = (".java", ".kt", ".kts")
_CSHARP = (".cs",)
_RUBY = (".rb", ".rake")
_PHP = (".php", ".phtml")


@functools.lru_cache(maxsize=1)
def _clean(text):
    """`text` without lines that are only a comment, and with call chains on one line."""
    text = re.sub(r"(?m)^[ \t]*(?:(?://|#(?!\[)).*|/?\*(?!/)(?:(?!\*/).)*(?:\*/[ \t]*)?)\n", "", text[:_MAX_TEXT] + "\n")
    return re.sub(r"\n[ \t]{1,80}(?=(?:->|\?\.)\w)", "", _prepared(lambda prepared: prepared)(text))


def _any(*regexes):
    # Compiled when first used: most hooks check no text at all.
    regex = "|".join(regexes)
    return lambda text: bool(re.search(regex, text))


# ---------------------------------------------------------------------------
# Reading code
# ---------------------------------------------------------------------------

# The start of a line that sets a variable or a field, with or without a type.
_SET = r"(?<![\w.$>])(?:this\.|\$this->|self::|@{1,2})?\$?([A-Za-z_]\w*)(?:\s?:\s?[\w<>?\[\].]{1,40})?[ \t]{0,30}=(?![=>~])\s*"
# The arguments of a call, or one of them, with the calls among them. An argument starts at its first
# character: if it could take the spaces before it too, a call over many lines would be very slow to search.
_INNER = r"\((?:[^()\n]|\((?:[^()\n]|\([^()\n]{0,80}\)){0,80}\)){0,120}\)"
_ARG = rf"(?!\s)(?:[^(),;\n{{\[]|{_INNER}|\{{[^{{}}]{{0,300}}\}}|\[[^\[\]]{{0,300}}\]){{1,80}}?"
_TEXT = r"(?:\x22[^\x22\n]*\x22|\x27[^\x27\n]*\x27)"


def _reach(text, start):
    """As _scope, and what a companion object sets can be used in its whole class."""
    scope = _scope(text, start)
    line_start = text.rfind("\n", 0, start) + 1
    depth = _indent(text[line_start:start] + "x")
    end = line_start
    for line in reversed(text[max(line_start - 4000, 0):line_start].split("\n")[:-1]):
        end -= len(line) + 1
        if line.strip() and _indent(line) < depth:
            if "companion object" in line:
                inside = end + len(line)
                return text[start:max(inside + len(_scope(text, inside)), start + len(scope))]
            break
    return scope


def _variables(text, source, around=""):
    """(name, the text it can be used in) for variables set from `source`, inside what `around` allows."""
    for count, m in enumerate(re.finditer(rf"{_SET}{around}(?:{source})", text)):
        if count == _MAX_NAMES:
            return
        yield m.group(1), _reach(text, m.end())


def _name(name):
    return rf"(?<![\w.$>])(?:this\.|\$this->|self::|@{{1,2}})?\$?{name}(?!\w)"


_FUNCTION = re.compile(
    r"\s*(?:(?:[\w@]+\s+){0,5}(?:def\s+(?:self\.)?|function\s+&?|fun\s+(?:<[^>\n]*>\s*)?(?:\w+\.)?)(\w+)"
    r"|(?!(?:return|new|else|throw|await|yield|case|using|package|import|namespace)\b)"
    r"(?:[\w<>\[\],.?@]+\s+){1,6}(\w+)\s*\((?![^\n]{0,300};\s*$)"
    r"|(?:[\w<>\[\],.?@]+\s+){1,6}(\w+)\s*\([^\n]{0,300}\)\s*=>)")


def _body(text, start):
    """The function whose first line starts at `start`."""
    lines = text[start:start + 8000].split("\n")
    depth = _indent(lines[0])
    end = next((i for i, line in enumerate(lines[1:], 1)
                if line.strip() not in ("", "{") and _indent(line) <= depth), len(lines))
    return "\n".join(lines[:end])


def _functions(text, pos):
    """(name, where it starts) of the functions the code at `pos` is inside."""
    start = text.rfind("\n", 0, pos) + 1
    found = _FUNCTION.match(text[start:pos])
    if found:
        yield next(filter(None, found.groups())), start
    depth = _indent(text[start:pos] + "x")
    while depth and start and pos - start < 8000:
        before = text.rfind("\n", 0, start - 1) + 1
        line = text[before:start - 1]
        start = before
        if line.strip() not in ("", "{") and _indent(line) < depth:
            depth = _indent(line)
            found = _FUNCTION.match(line)
            if found:
                yield next(filter(None, found.groups())), start


# ---------------------------------------------------------------------------
# Comparing a MAC or a credential with an ordinary comparison
# ---------------------------------------------------------------------------

# Comparing with a fixed text or nothing only asks if a value is there.
_FIXED = r"(?:(?i:null|nil|true|false)\b|-?\d|\x22[^\x22\n#${]*\x22|\x27[^\x27\n]*\x27|(?i:string)\.(?:IsNull|Empty))"
_EQUALS = r"\??\.(?:equals|equalsIgnoreCase|contentEquals|Equals|SequenceEqual|eql\?)\(\s*"
_TAKES_BOTH = (
    r"\b(?:Arrays\.equals|Objects\.equals?|\w*StringUtils\.equals\w*|TextUtils\.equals|[sS]tring\.(?:Equals|Compare)|strcmp|strcasecmp)\(")


def _compared(text, value, others=None, inside=""):
    """`value`, or a call that it is `inside`, is compared with something other than a fixed text or `others`."""
    value = rf"(?<!len\()(?:{value})(?:\??\.(?:trim|strip|downcase|toLowerCase|lowercase|to_s|toString|ToString|ToLower\w*)(?:\(\))?)?"
    there = rf"{value}(?![\w.?\[(>-])"
    # A fixed text may stand before a value, as in "sha256=" + expected.
    joined = rf"(?:{_TEXT}\s*[+.]\s*)?{there}"
    fixed = rf"\s*{_FIXED}(?!\s*[+.])"
    regex = re.compile(
        rf"{there}{inside}\s*[!=]==?(?!=)(?!{fixed})"
        rf"|(?P<left>[^\s!=&|(,]{{1,80}})\s*[!=]==?(?!=)\s*{joined}"
        rf"|{value}{_EQUALS}(?!{fixed}\s*[,)])"
        rf"|(?P<quote>[\w\]\x22\x27)])!*{_EQUALS}{joined}"
        rf"|{_TAKES_BOTH}(?![^;\n]{{0,80}},\s*{_FIXED}\s*\))(?!{fixed}\s*,)(?:[^;()\n]|{_INNER}){{0,80}}?{there}")
    for line in text.split("\n"):
        # A new password typed twice, or the kind of credential.
        if not re.search(r"[!=]=|\.[eE]quals|eql\?|SequenceEqual|strc|contentEquals", line) or re.search(
                r"(?i:confirm|repeat|retype)|\b[A-Z_]*(?:SCHEME|PREFIX|BEARER|BASIC)(?![A-Z_])", line):
            continue
        for part in re.split(r"&&|\|\||\b(?:and|or)\b", line):
            if others and re.search(others, part):
                continue
            for m in regex.finditer(part):
                if (m.group("quote") or "") not in ("'", '"') and not (
                        m.group("left") and re.match(_FIXED, m.group("left"))):
                    return True
    return False


def _unsafe_compare(mac, received, given=None, keyed=None):
    """`mac` makes a MAC, `received` reads a credential, and `given` is a parameter that holds one.
    Where `keyed` is found, the hash or cipher calls are those of a MAC."""
    def check(text):
        macs = mac
        if keyed and re.search(keyed[0], text) and not re.search(keyed[1], text):
            macs = f"{mac}|{keyed[2]}"
        if _compared(text, rf"(?:{macs}){_INNER}", inside=r"\)*"):
            return True
        found = list(_variables(text, received, r"\(?(?:string\)\s?)?"))
        for m in list(re.finditer(given, text))[:_MAX_NAMES] if given else ():
            found.append((next(filter(None, m.groups())), text[m.end():m.end() + _MAX_SCOPE]))
        names = {name for name, _ in found}
        for line in text.split("\n"):
            if re.search(received, line) and _compared(line, received, "|".join([rf"(?:{received}).*(?:{received})", *map(_name, names)])):
                return True
        return any(_compared(scope, _name(name)) for name, scope in _variables(text, macs, r"[^;\n]{0,80}?")) or any(
            # Two values that were both sent here are a password typed twice.
            _compared(scope, _name(name), "|".join([received, *map(_name, names - {name})]))
            for name, scope in found[:_MAX_NAMES])
    return check


_REQUEST = r"\b(?:\w*[rR]equest|req|call\.request|ctx|context|exchange)(?:\(\))?"
_HEADER_KEY = rf"(?:\x22{_CRED_KEY}\x22|(?:\w+\.)?(?:AUTHORIZATION|Authorization)|(?:\w+\.)*(?i:\w*(?:api_?key|auth_?token|signature)\w*))"
_QUOTED_KEY = rf"[\x22\x27]{_CRED_KEY}[\x22\x27]"

_jvm_compare = _unsafe_compare(
    r"(?<!\.)\b(?:\w+\.){0,3}(?!(?:has|get|is|set|with|verify|check|validate)[A-Z_]|\w*(?i:length|size|algo\w*|name|type|status)\b)(?i:\w*hmac\w*)(?=\()|\bHmacUtils[^;\n]{0,60}\.hmac\w*(?=\()",
    rf"{_REQUEST}\.(?:getHeader|getParameter|header|headers\(\)\.(?:get|getFirst|header)|getHeaders\(\)\.getFirst|headers\.get)\({_HEADER_KEY}\)"
    rf"|{_REQUEST}\.headers\[{_HEADER_KEY}\]|\bheaders\.getFirst\({_HEADER_KEY}\)",
    rf"@(?:RequestHeader|HeaderParam|CookieValue)\([^)\n]{{0,40}}?{_HEADER_KEY}[^)\n]{{0,40}}\)\s*(?:final\s+)?(?:String\??\s+)?(\w+)",
    (r"\bMac\.getInstance\(", r"\bCipher\.getInstance\(", r"\b\w+\.doFinal(?=\()"))
_csharp_compare = _unsafe_compare(
    r"\bHMAC\w+\.HashData(?=\([^,\n]*,[^,\n]*\))|(?i:\b\w*hmac\w*)\.ComputeHash(?=\()|(?<!new )(?<!\.)\b(?i:(?:compute|calculate|create|generate)\w*hmac\w*)(?=\()",
    rf"\b(?:Request|request|req)\.Headers\[{_HEADER_KEY}\](?:\.\w+(?:\(\))?)?|\b(?:Request|request|req)\.Query\[\x22{_CRED_KEY}\x22\]",
    rf"\bHeaders\.TryGetValue\({_HEADER_KEY},\s*out\s+[\w.?<>]+\s+(\w+)\)|\[FromHeader\([^)\n]{{0,30}}{_HEADER_KEY}\)\]\s*string\??\s+(\w+)",
    (r"\bnew HMAC\w+\(", r"\bSHA\d+\.Create\(", r"\.ComputeHash(?=\()"))
_ruby_unsafe_compare = _unsafe_compare(
    r"\bOpenSSL::HMAC\.\w+(?=\()",
    rf"\brequest\.(?:headers|env|cookies)\[{_QUOTED_KEY}\]|\brequest\.get_header\({_QUOTED_KEY}\)|\bparams\[(?::{_CRED_KEY}|{_QUOTED_KEY})\]|\bcookies\[:?[\x22\x27]?{_CRED_KEY}[\x22\x27]?\]")


def _ruby_compare(text):
    # This hashes the other value itself when it is compared with it.
    return _ruby_unsafe_compare(re.sub(rf"\b[BS]Crypt::Password\.new{_INNER}\s*==", "", text))


_php_compare = _unsafe_compare(
    r"\bhash_hmac(?=\()",
    rf"\$_(?:SERVER|GET|POST|REQUEST|COOKIE)\[{_QUOTED_KEY}\]|\$_SERVER\[[\x22\x27]PHP_AUTH_PW[\x22\x27]\]"
    rf"|\$(?:this->)?request->(?:header|getHeaderLine|input|query|headers->get)\({_QUOTED_KEY}\)|\$(?:this->)?request->bearerToken\(\)")


# ---------------------------------------------------------------------------
# A secret made with an ordinary random number generator
# ---------------------------------------------------------------------------

_MAKES_SECRET = re.compile(rf"(?i)^(?:_|get_?)*(?:gen|new|make|create|random|mint)\w*(?:{_SECRET_NAME}|token|session_?id)$")
_NOT_SECRET = re.compile(
    r"(?i)jitter|backoff|sleep|delay|timeout|retr(?:y|ies)|expir|(?:keys|tokens|secrets|passwords|codes)\)?\s*(?:\[|\.|,\s*1?\)|->|\))")
_SAFE_RANDOM = r"(?i:secure_?random)|RandomNumberGenerator|random_bytes|random_int|openssl_random_pseudo_bytes"


def _weak_random(source, holder=None):
    """`source` is weak randomness, and `holder` a variable that gives it."""
    def check(text):
        weak = list(re.finditer(source, text))[:_MAX_NAMES]
        for m in list(re.finditer(holder, text))[:_MAX_NAMES] if holder else ():
            used = re.compile(rf"{_name(next(filter(None, m.groups())))}\.[nN]ext\w*\(")
            weak += list(used.finditer(text, m.end(), m.end() + len(_scope(text, m.end()))))[:_MAX_NAMES]
        for m in weak:
            line = _line(text, m.start())
            if _NOT_SECRET.search(line):
                continue
            before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
            # What is in closed brackets, or set before a comma, does not hold the value.
            for _ in range(3):
                before = re.sub(r"\{[^{}]*\}|\([^()]*\)", " ", before)
            before = re.split(r",\s*(?=[\x22\x27]?\w+[\x22\x27]?\s*(?:=|:)(?![=:]))", before)[-1]
            names = re.findall(r"([A-Za-z_]\w*)[\x22\x27]?(?:\s?:\s?[\w<>?\[\]]{1,30})?\s{0,30}(?:=>|[.+]?=|<<|:)(?![=:>~])", before)
            if not re.search(_SAFE_RANDOM, line) and any(
                    name.lower() == "token" or _NAMED_SECRET.match(name) for name in names):
                return True
            for name, start in _functions(text, m.start()):
                if _MAKES_SECRET.match(name) and not re.search(_SAFE_RANDOM, _body(text, start)):
                    return True
        return False
    return check


_jvm_random = _weak_random(
    r"\bMath\.random\(\)|\bThreadLocalRandom\.current\(|\bnew (?:java\.util\.)?Random\(|\bRandomStringUtils\.random\w*\("
    r"|(?<![\w.])(?:kotlin\.random\.)?Random(?:\(\w*\))?\.next\w+\(|(?<!uid)(?<!UID)(?<=[\w)\]])\.random\(\)",
    r"\bRandom\s+(\w+)\s*=\s*new\s+Random\(|\bva[lr]\s+(\w+)(?:\s*:\s*Random)?\s*=\s*(?:java\.util\.)?Random\(")
_csharp_random = _weak_random(
    r"\bnew (?:System\.)?Random\(|\bRandom\.Shared\.",
    r"\bRandom\s+(\w+)\s*=\s*new\b|\bvar\s+(\w+)\s*=\s*new\s+(?:System\.)?Random\(")
_ruby_random = _weak_random(
    r"(?<![\w.:@])(?:Kernel\.)?rand(?:\(|\s+\d|\s*\*)|\bRandom\.(?:rand|new|bytes)\b|\.(?:sample|shuffle)\b(?!\([^)\n]*random:)")
_php_random = _weak_random(
    r"(?<![\w>:$])(?:mt_rand|rand|uniqid|lcg_value|str_shuffle|array_rand)\(")


# ---------------------------------------------------------------------------
# An IV or nonce that is the same for every message
# ---------------------------------------------------------------------------

def _fixed_nonce(word, fixed, calls, suffix=""):
    """`fixed` is a value written in the code, and `calls`, which have `word`, use one, at NONCE, to encrypt."""
    def check(text):
        if not re.search(word, text):
            return False
        if _ONE_MESSAGE_KEY.search(text) or _PASSWORD_KEY.search(text) and _RANDOM_SALT.search(text):
            return False
        if re.search(calls.replace("NONCE", rf"(?:{fixed})"), text):
            return True
        for name, scope in _variables(text, rf"(?:{fixed})(?=\s*(?:;|$|\n|\)|//|#))"):
            # The call has to be the first use: anything before it may fill the buffer.
            first = re.search(_name(name), scope)
            call = first and re.search(calls.replace("NONCE", _name(name) + suffix), scope)
            if call and call.start() <= first.start() < call.end() and not (
                    # Counted up in a loop.
                    re.search(r"\b(?:for|foreach|while)\s*\(|\.each\b|\bloop do\b|\bfor\s+\w+ in\b", scope[:call.start()])
                    and re.search(_name(name), scope[call.end():])):
                return True
        return False
    return check


_BYTES = r"\{\s*(?:(?:\(byte\)\s*)?-?(?:0x)?[\da-fA-F]{1,3}\s*,\s*){3,63}(?:(?:\(byte\)\s*)?-?(?:0x)?[\da-fA-F]{1,3}\s*)?\}"
_JVM_TEXT_BYTES = r"\x22[^\x22$\n]+\x22\.(?:getBytes|toByteArray|encodeToByteArray)\([^)\n]{0,40}\)"
_jvm_nonce = _fixed_nonce(
    r"ParameterSpec\(",
    rf"new byte\[\w+\]|new byte\[\]\s*{_BYTES}|{_BYTES}|\bByteArray\(\w+\)(?!\s*\{{)|\bbyteArrayOf\([\s\dxa-fA-F,-]+\)|{_JVM_TEXT_BYTES}|\x22[^\x22$\n]+\x22",
    rf"\b(?:IvParameterSpec|GCMParameterSpec)\(\s*(?:{_ARG},\s*)?NONCE\s*\)",
    r"(?:\.(?:getBytes|toByteArray)\([^)\n]{0,40}\))?")
_csharp_nonce = _fixed_nonce(
    r"\bIV\b|Encrypt",
    rf"new byte\[\w*\](?:\s*{_BYTES})?|{_BYTES}|\b(?:\w+\.)*Encoding\.\w+\.GetBytes\(\x22[^\x22\n]+\x22\)|stackalloc byte\[\w+\]",
    r"(?:\.|[{,]\s*)IV\s*=\s*NONCE(?=\s*[;,}])|\.CreateEncryptor\([^;,\n]{1,60},\s*NONCE\s*\)"
    rf"|\b(?i:\w*(?:aes|gcm|ccm|chacha)\w*)\.Encrypt\(\s*NONCE\s*,(?!\s*\d)|\.EncryptCbc\(\s*{_ARG},\s*NONCE\s*[,)]")
_ruby_nonce = _fixed_nonce(
    r"\.iv\b",
    r"\x22[^\x22#\n]+\x22(?:\s*\*\s*\w+)?|\x27[^\x27\n]+\x27(?:\s*\*\s*\w+)?",
    r"\.iv\s*=\s*NONCE(?=\s*(?:\n|;|$|\.pack|\.unpack))")
_php_nonce = _fixed_nonce(
    r"openssl_encrypt|sodium_crypto",
    r"\x22[^\x22$\n]+\x22|\x27[^\x27\n]+\x27|str_repeat\([^()\n]{1,40}\)|substr\(\s*(?:hash|md5|sha1)\((?![^;\n]{0,80}(?:rand|uniqid|time\())[^;\n]{1,80}\)",
    rf"\bopenssl_encrypt\(\s*(?:{_ARG},\s*){{4}}NONCE\s*[,)]|\bsodium_crypto_secretbox\(\s*{_ARG},\s*NONCE\s*,|\bsodium_crypto_aead_\w+_encrypt\(\s*(?:{_ARG},\s*){{2}}NONCE\s*,")


# ---------------------------------------------------------------------------
# hash(secret + message) as a signature
# ---------------------------------------------------------------------------

def _hash_as_mac(regex):
    def check(text):
        for m in re.finditer(regex, text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            if any(map(_SIGNS.match, re.findall(r"(\w+)(?:\s?:[^=\n]{1,40})?[ \t]{0,30}=(?![=>])", text[line_start:m.start()])
                       + [name for name, _ in _functions(text, m.start())])):
                return True
        return False
    return check


_jvm_hash_as_mac = _hash_as_mac(rf"\.digest\(\(?{_KEY_VAR}\s*\+|\bDigestUtils\.(?:md5|sha)\w*\({_KEY_VAR}\s*\+")
_csharp_hash_as_mac = _hash_as_mac(
    rf"(?:\bComputeHash|\b(?:MD5|SHA\d+)\.HashData)\([\w.]+\.GetBytes\((?:{_KEY_VAR}\s*\+|\$\x22\{{{_KEY_VAR}\}}[^\x22\n]*\{{)")
_ruby_hash_as_mac = _hash_as_mac(
    rf"\bDigest::(?:MD5|SHA\d+)\.\w*digest\(?\s*(?:@?{_KEY_VAR}\s*\+|\x22#\{{@?{_KEY_VAR}\}}[^\x22\n]*#\{{)")
_PHP_KEY_VAR = rf"\$(?:\w+->)?{_KEY_VAR}"
_php_hash_as_mac = _hash_as_mac(
    rf"\b(?:md5|sha1)\(\s*(?:{_PHP_KEY_VAR}\s*\.|\x22\{{?{_PHP_KEY_VAR}\}}?[^\x22\n]*\$)|\bhash\(\s*[\x22\x27](?:md5|sha\d+)[\x22\x27],\s*{_PHP_KEY_VAR}\s*\.")


# ---------------------------------------------------------------------------
# A key written in the code
# ---------------------------------------------------------------------------

# A public key, or a label that a protocol uses as the key.
_NOT_KEY = r"(?!.(?:-----BEGIN (?:\w+ )?(?:PUBLIC|CERT)|WebAppData|Bitcoin seed))"
# A function that takes a variable of this name.
_TAKES = (
    r"\b(?:function|def|fun)\b[^\n]{0,200}(?<!\w)%s(?!\w)"
    r"|(?m:^(?!\s*(?:if|for|while|switch|catch|using|lock)\b)[^\n=;]{0,200}\([^()\n;]{0,200}(?<!\w)%s\s*[,)][^\n;=]{0,200}(?:\{|\n\s*\{))")


def _key_in_code(calls, variable=r"\$?([A-Za-z_]\w*)", suffix=""):
    """`calls` use a key at KEY."""
    # A text that has other text put into it is not all written here.
    literal = calls.replace("KEY", rf"{_NOT_KEY}(?:\x22[^\x22\n$#{{]{{6,}}\x22|\x27(?!#)[^\x27\n]{{6,}}\x27)(?!\s*(?:\+|\.\s*\$|%|\.join)){suffix}")
    used = calls.replace("KEY", rf"(?:this\.|\$this->|self::|@|[A-Z]\w*(?:\.|::))?{variable}{suffix}(?![\w(\[])")

    def check(text):
        if re.search(literal, text):
            return True
        for count, m in enumerate(re.finditer(used, text)):
            if count == _MAX_NAMES:
                break
            name = next(filter(None, m.groups()))
            # The last place before the call that sets the variable.
            before = text[max(m.start() - _MAX_SCOPE, 0):m.start()]
            for found in list(re.finditer(
                    rf"(?<![\w.>])\$?{name}(?:\s?:\s?[\w?]{{1,20}})?[ \t]{{0,30}}=(?![=>~])\s*", before))[-1:]:
                rest = before[found.end():]
                if re.match(_NOT_KEY + r"(?:\x22[^\x22\n$#{]{6,}\x22|\x27[^\x27\n]{6,}\x27)(?:\.(?:getBytes|toByteArray)\([^)\n]{0,40}\))?\s*(?:;|\n|$|//|\.freeze)", rest) \
                        and len(_reach(before, found.end())) == len(rest) and not re.search(_TAKES.replace("%s", name), rest):
                    return True
        return False
    return check


def _given(call, value):
    """`call` is given, at VALUE, a `value` or a variable set from one."""
    alone = r"(?!\s*(?:\+|\.\s*[\x22\x27$]))"
    direct = call.replace("VALUE", rf"(?:{value}){alone}")

    def check(text):
        return bool(re.search(direct, text)) or bool(re.search(call.partition("VALUE")[0], text)) and any(
            re.search(call.replace("VALUE", rf"(?:\w+(?:\.|::))*(?:this\.|\$this->|@)?\$?{name}(?!\w){alone}"), scope)
            for name, scope in _variables(text, rf"(?:{value})\s*(?:;|\n|$|\)|//|\.freeze)"))
    return check


def _either(*checks):
    return lambda text: any(check(text) for check in checks)


_jvm_key = _key_in_code("|".join((
    r"\bSecretKeySpec\(\s*KEY\s*[,)]", r"\b(?:Keys\.)?hmacShaKeyFor\(\s*KEY\s*\)", r"\bAlgorithm\.HMAC(?:256|384|512)\(\s*KEY\s*\)",
    r"\.setSigningKey\(\s*KEY\s*\)", r"\.signWith\(\s*(?:\w+\.)*[HS]+\d+,\s*KEY\s*\)", r"\.verifyWith\(\s*KEY\s*\)")),
    suffix=r"(?:\.(?:getBytes|toByteArray|encodeToByteArray)\([^)\n]{0,40}\))?")
_csharp_key = _either(_key_in_code("|".join(
    call.replace("KEY", r"(?:(?:\w+\.)*(?:Encoding\.\w+\.GetBytes|Convert\.FromBase64String|Convert\.FromHexString)\(\s*)KEY\s*\)") for call in (
        r"\bnew SymmetricSecurityKey\(\s*KEY", r"\bnew HMAC\w+\(\s*KEY", r"\bHMAC\w+\.HashData\(\s*KEY", r"(?:\.|[{,]\s*)Key\s*=\s*KEY",
        r"\bnew Aes(?:Gcm|Ccm)\(\s*KEY"))), _given(
    r"\bnew (?:SymmetricSecurityKey|HMAC\w+|Aes(?:Gcm|Ccm))\(\s*VALUE\s*[,)]", r"(?:\w+\.)*Encoding\.\w+\.GetBytes\(\x22[^\x22\n]{6,}\x22\)"))
_ruby_key = _key_in_code("|".join((
    rf"\bJWT\.(?:en|de)code[( ]\s*{_ARG},\s*KEY\s*[,)\n]", rf"\bOpenSSL::HMAC\.\w+\(\s*{_ARG},\s*KEY\s*,", r"\b\w*(?i:cipher|aes|crypt)\w*\.key\s*=\s*KEY(?=\s*(?:\n|$))",
    r"\bsecret_key(?:_base)?\s*=\s*KEY(?=\s*(?:\n|$))", r"\bMessageEncryptor\.new\(\s*KEY\s*[,)]")))
_php_key = _key_in_code("|".join((
    rf"\bJWT::encode\(\s*{_ARG},\s*KEY\s*[,)]", r"\bnew Key\(\s*KEY\s*,", rf"\bhash_hmac\(\s*{_ARG},\s*{_ARG},\s*KEY\s*[,)]",
    rf"\bopenssl_(?:en|de)crypt\(\s*{_ARG},\s*{_ARG},\s*KEY\s*[,)]")))


# ---------------------------------------------------------------------------
# A signing key with a known value when its setting is missing
# ---------------------------------------------------------------------------

_KEY_SETTING = r"(?i:(?!\w*(?:_?id|_?file|_?path|_?name|_?alias|_?alg\w*|public_?key)\b)\w*(?:jwt|hmac|signing|webhook|cookie|session)_?\w*(?:secret|key)\w*)"
_KNOWN = r"(?:string\.Empty\b|[\x22\x27])"


def _fallback(*regexes):
    regex = "|".join(regexes)

    def check(text):
        for m in re.finditer(regex, text):
            empty = m.group().endswith("Empty") or text[m.end():m.end() + 1] in ("'", '"')
            # Code that looks at whether the key is empty does not use it then.
            held = list(re.finditer(_SET, _line(text, m.start()).split(m.group())[0]))
            name = held and _name(held[-1].group(1))
            if not empty or not name or not re.search(
                    rf"!\s*{name}|\b\w*(?i:empty|blank|whitespace|notnull)\w*\(\s*{name}|{name}\??\.(?:empty\?|blank\?|present\?|is(?:Not)?(?:Empty|Blank)|isNullOr\w+|length|Length)|\b(?:mb_)?strlen\(\s*{name}"
                    rf"|{name}\s*[!=]==?\s*(?:\x27\x27|\x22\x22)|\b(?:if|unless)\s*\(?\s*{name}\s*[):\n&|]", _scope(text, m.end())):
                return True
        return False
    return check


# ---------------------------------------------------------------------------
# A password stored with a fast hash
# ---------------------------------------------------------------------------

_PASSWORD = r"(?i:[\w.>$@\[\x22\x27-]*(?:password|passwd|passphrase|pwd|\$pass)\b)(?!\.length|\.Length|_)"


_NOT_KEPT = re.compile(_NOT_STORED.pattern + r"|secure_compare|hash_equals|FixedTimeEquals|MessageDigest\.isEqual|password_(?:hash|verify)\(")


def _fast_password_hash(fast, slow_made_fast):
    """`fast` hashes a password, and `slow_made_fast` has too low a cost."""
    def check(text):
        return bool(slow_made_fast and re.search(slow_made_fast, text)) or any(
            not _NOT_KEPT.search(text[max(m.start() - 300, 0):m.end() + 300]) for m in re.finditer(fast, text))
    return check


_LOW_ITERATIONS = r"(?:[1-9]\d{0,3}|[1-9]_\d{3})(?![\d_]|\s*<<)"
_jvm_password = _fast_password_hash(
    rf"\bDigestUtils\.(?:md5|sha)\w*\(\s*{_PASSWORD}|\.(?:digest|update)\(\s*{_PASSWORD}\.(?:getBytes|toByteArray)|\bHashing\.(?:md5|sha\d+)\(\)\.hash\w+\(\s*{_PASSWORD}",
    rf"\bNoOpPasswordEncoder\.getInstance\(|\bnew (?:Md[45]|Standard|MessageDigest|Sha)PasswordEncoder\(|\bBCryptPasswordEncoder\([4-9]\)|\bgensalt\([4-9]\)|\bPBEKeySpec\(\s*{_ARG},\s*{_ARG},\s*{_LOW_ITERATIONS}")
_csharp_password = _fast_password_hash(
    rf"(?:\bComputeHash|\b(?:MD5|SHA\d+)\.HashData)\(\s*(?:\w+\.)*\w+\.GetBytes\(\s*{_PASSWORD}",
    rf"\bBCrypt\.HashPassword\([^;\n]{{0,200}}?,\s*(?:workFactor:\s*)?[4-9]\)|\bnew Rfc2898DeriveBytes\(\s*{_ARG},\s*{_ARG},\s*{_LOW_ITERATIONS}|\b(?:Pbkdf2|Rfc2898DeriveBytes)\([^;]{{0,200}}?\biteration(?:s|Count):\s*{_LOW_ITERATIONS}|\bPbkdf2\(\s*{_ARG},\s*{_ARG},\s*{_LOW_ITERATIONS}")
_ruby_password = _fast_password_hash(
    rf"\bDigest::(?:MD5|SHA\d+)\.(?:hex|base64)?digest[( ]\s*[^)\n]{{0,30}}?{_PASSWORD}",
    rf"\bBCrypt::Password\.create\([^;\n]{{0,200}}?\bcost:\s*[4-9]\)|\bpbkdf2_hmac\([^;]{{0,160}}?\biterations:\s*{_LOW_ITERATIONS}|\bpbkdf2_hmac(?:_sha1)?\(\s*{_ARG},\s*{_ARG},\s*{_LOW_ITERATIONS}")
_php_password = _fast_password_hash(
    rf"\b(?:md5|sha1)\(\s*(?:trim\()?[^()\n]{{0,30}}?\$?{_PASSWORD}|\bhash\(\s*[\x22\x27](?:md5|sha\d+)[\x22\x27],\s*[^()\n]{{0,30}}?{_PASSWORD}",
    rf"\bpassword_hash\([^;]{{0,200}}?[\x22\x27]cost[\x22\x27]\s*=>\s*[4-9]\b|\bhash_pbkdf2\(\s*{_ARG},\s*{_ARG},\s*{_ARG},\s*{_LOW_ITERATIONS}")


# ---------------------------------------------------------------------------
# Choices that are broken or weak
# ---------------------------------------------------------------------------

def _unless_decrypting(decrypts, encrypts, check):
    """Code that only reads what is stored has to use what it was stored with."""
    return lambda text: check(text) and not (
        re.search(decrypts, text) and not re.search(encrypts, text))


_JVM_BROKEN = r"\x22(?:(?i:DES|DESede|TripleDES|3DES|RC[24]|ARCFOUR|Blowfish)(?:/[^\x22\n]*)?|(?!RSA|EC|ElGamal)\w+/ECB/[^\x22\n]*|AES|PBEWith(?:MD5|SHA1?)And(?:DES|TripleDES|DESede|RC[24])\w*)\x22"
# aes_ecb_mode has aes-...-ecb in lower case.
_OPENSSL_BROKEN = r"[\x22\x27](?:(?i:des|rc[24]|bf|blowfish|cast5?)(?:-[\w-]*)?|AES-\d+-ECB)[\x22\x27]"
_OPENSSL_SHORT = r"[\x22\x27](?i:aes-?(?:128|192))[\w-]*[\x22\x27]"
_RUBY_CIPHER = r"\bOpenSSL::Cipher(?:::Cipher)?\.new[( ]\s*VALUE"


_SHORT_RSA = "(?:512|768|1024)"
_USUAL_RSA = "(?:1536|2048)"
_LAMBDA_TRUE = r"(?:\([^()\n]*\)|\w+)\s*[-=]>\s*(?:\{\s*return\s+)?true\b"


def _key_sizes(size):
    jvm = rf"\b(?:RSA|DSA|DH|DiffieHellman)\x22[^{{}}]{{0,240}}?\.initialize\(\s*{size}\b|\bRSAKeyGenParameterSpec\(\s*{size}\b|\bkeyPairFor\(\s*{size}\b"
    return {
        _JVM: _any(jvm),
        _CSHARP: _any(rf"\bRSA\.Create\(\s*{size}\s*\)|\bnew (?:RSA|DSA)(?:CryptoServiceProvider|Cng|OpenSsl)\(\s*{size}\b"),
        _RUBY: _any(rf"\bPKey::(?:RSA|DSA|DH)\.(?:new|generate)[( ]\s*{size}\b"),
        _PHP: _any(rf"[\x22\x27]private_key_bits[\x22\x27]\s*=>\s*{size}\b|\bRSA::createKey\(\s*{size}\b"),
    }


def _tls(jvm, okhttp, csharp, ruby, php):
    """A TLS version that is asked for, the least allowed or the most."""
    return {
        _JVM: _any(rf"\bSSLContext\.getInstance\(\s*\x22{jvm}\x22|\.(?:setEnabledProtocols|setProtocols|protocols)\([^;)]{{0,80}}?\x22{jvm}\x22|\.tlsVersions\([^;)]{{0,80}}?\bTLS_{okhttp}\b|\benabledProtocols\s*=\s*[^;\n]{{0,60}}?\x22{jvm}\x22"),
        # Taking a version off the list, or asking which one it is, is fine.
        _CSHARP: _any(
            rf"(?<![~!=<>&^])=(?![=>])[^;=&~<>!]{{0,200}}?\b(?:SecurityProtocolType|SslProtocols)\.{csharp}\b(?!\s*(?:\)|&|==|!=|=>))",
            rf"\bAuthenticateAs\w+\([^;]{{0,160}}?\bSslProtocols\.{csharp}\b"),
        _RUBY: _any(rf"\b(?:ssl_version|min_version|max_version|ssl_min_version)(?:\s*=|:|\s*=>)\s*[:\x22\x27]?(?:OpenSSL::SSL::)?{ruby}"),
        _PHP: _any(rf"(?<!case )(?<!case \\)(?<![\x22\x27])\b(?:CURL_SSLVERSION_{php}|STREAM_CRYPTO_METHOD_{php}_(?:CLIENT|SERVER))\b"),
    }


_SMALL_PQ = r"[\x22\x27](?i:ml-kem-(?:512|768)|ml-dsa-(?:44|65)|slh-dsa-[\w-]+)[\x22\x27]"
_CURVE = r"[\x22\x27](?i:p-(?:192|224|256)|prime192v1|secp224r1|prime256v1|secp256[kr]1|[ex]d?25519|[ex]d?448|eddsa|xdh)[\x22\x27]"


def _made(*regexes):
    """Keys of the kinds in `regexes` that are made."""
    regex = "|".join(regexes)

    def check(text):
        made = [m.group() for m in re.finditer(regex, text)]
        if re.search(r"(?i)ml_?-?kem", re.sub(r"(?://|#).*", "", text)):
            # A key exchange beside ML-KEM is half of a hybrid, which is there on purpose.
            made = [m for m in made if not re.search(r"(?i)x25519|x448|xdh|diffiehellman|_box|_kx|RbNaCl::PrivateKey", m)]
        return bool(made)
    return check


def _ruby_jwt(text):
    unchecked = rf"\bJWT\.decode[( ]\s*{_ARG},\s*{_ARG},\s*false\b"
    # Reading the token before a second call checks it is fine.
    return bool(
        re.search(unchecked, text) and not re.search(r"\bJWT\.decode\b", re.sub(rf"{unchecked}|#.*", "", text))
        or re.search(r"\bJWT\.decode\b[^\n]{0,200}?\balgorithms?(?::|\s*=>)\s*\[?[^\]\n]*[\x22\x27]none[\x22\x27]", text))


_CHECKS = {
    "server_not_verified": {
        _JVM: _any(
            r"\bcheckServerTrusted\([^()]{0,300}\)\s*(?:throws\s[\w.,\s]{1,80})?\{\s*(?:/\*[^*]{0,200}\*/\s*|//[^\n]*\n\s*|return;\s*){0,5}\}", r"\bcheckServerTrusted\([^()]{0,300}\)\s*(?::\s*Unit\s*)?=\s*Unit\b",
            r"\bNoopHostnameVerifier\b(?=\.INSTANCE|\()", r"(?m:^(?![ \t]*import\b).*)\b(?:ALLOW_ALL_HOSTNAME_VERIFIER|AllowAllHostnameVerifier)\b", r"\bTrustAllStrategy(?=\.INSTANCE|\()", r"\bInsecureTrustManagerFactory\.INSTANCE\b",
            rf"(?i:hostnameVerifier)\w*\s*(?:\w+\s*=\s*|[(=]\s*)?{_LAMBDA_TRUE}", r"(?i:hostnameVerifier)\s*\{\s*[\w,: ]*->\s*true\b",
            r"\bverify\(\s*(?:final\s+)?(?:String\s+\w+|\w+:\s*String\??)\s*,\s*(?:final\s+)?(?:SSLSession\s+\w+|\w+:\s*SSLSession\??)\s*\)\s*(?::\s*Boolean\s*)?(?:=\s*true\b|\{\s*return\s+true\b)",
            rf"\bloadTrustMaterial\([^;]{{0,60}}?{_LAMBDA_TRUE}", r"\bonReceivedSslError\([^()]{0,200}\)\s*\{\s*\w+\??\.proceed\(\)",
            r"\x22StrictHostKeyChecking\x22\]?\s*[,=]\s*\x22no\x22", r"\bPromiscuousVerifier\(", r"\bAcceptAllServerKeyVerifier\.INSTANCE\b"),
        _CSHARP: _any(
            rf"\b(?:Remote|Server)?Certificate\w*(?:Validation|Verification)\w*(?:Callback|Handler)\s*(?:\+?=|\()\s*(?:{_LAMBDA_TRUE}|delegate\s*(?:\([^()]{{0,200}}\))?\s*\{{\s*return true\b)",
            r"\bDangerousAcceptAnyServerCertificateValidator\b", rf"\bnew SslStream\([^;]{{0,80}}?{_LAMBDA_TRUE}", r"=>\s*(?:\{\s*)?\w+\.CanTrust\s*=\s*true"),
        _RUBY: _any(
            r"(?<![=!]= )(?<!\? )(?<!SSLVerifyClient => )\bOpenSSL::SSL::VERIFY_NONE\b(?![^\n]*VERIFY_PEER)(?<!VERIFY_PEER : OpenSSL::SSL::VERIFY_NONE)", r"\bssl:\s*\{[^}\n]{0,80}?\bverify:\s*false\b", r"\bverify_ssl(?::|\s*=>?)\s*false\b",
            r"\bssl\.verify\s*=\s*false\b", r"\bHTTParty\.\w+\([^\n]{0,300}?\bverify:\s*false\b", r"\bverify_host_key(?::|\s*=>)\s*(?::never\b|false\b)", r"\bparanoid(?::|\s*=>)\s*false\b"),
        _PHP: _any(
            r"\bCURLOPT_SSL_VERIFY(?:PEER|HOST)\s*(?:,|=>)\s*(?i:false|0)\b", r"[\x22\x27](?:verify_peer(?:_name)?|sslverify)[\x22\x27]\s*=>\s*(?i:false)\b",
            r"(?:->|::)withoutVerifying\(", r"(?:Guzzle|new (?:\w*\\)*Client\(|Http::|->request\()[\s\S]{0,400}?[\x22\x27]verify[\x22\x27]\s*=>\s*false\b",
            r"[\x22\x27]allow_self_signed[\x22\x27]\s*=>\s*(?i:true)\b"),
    },
    "timing_unsafe_compare": {_JVM: _jvm_compare, _CSHARP: _csharp_compare, _RUBY: _ruby_compare, _PHP: _php_compare},
    "weak_random_secret": {_JVM: _jvm_random, _CSHARP: _csharp_random, _RUBY: _ruby_random, _PHP: _php_random},
    "broken_cipher": {
        _JVM: _either(_given(r"\bCipher\.getInstance\(\s*VALUE", _JVM_BROKEN), _any(r"\b(?:DES|DESede|Blowfish|RC[24])(?:Light)?Engine\(")),
        _CSHARP: _any(
            r"\b(?:DES|TripleDES|RC2)\.Create\(", r"\bnew (?:DES|TripleDES|RC2)(?:CryptoServiceProvider|Cng)\(", r"(?<![=!]=)(?<![=!]= )(?<!case )\bCipherMode\.ECB\b(?!\s*(?::|\)?\s*=>))", r"\.EncryptEcb\(", r"\bnew (?:Des|DesEde|RC[24]|Blowfish)Engine\("),
        _RUBY: _either(_given(_RUBY_CIPHER, _OPENSSL_BROKEN), _any(r"\bOpenSSL::Cipher::(?:DES|RC[24]|BF|CAST5)\b", r"\bCipher::AES\.new\([^)\n]{0,30}:ECB\b")),
        _PHP: _either(_given(rf"\bopenssl_(?:en|de)crypt\(\s*{_ARG},\s*VALUE", _OPENSSL_BROKEN), _any(r"\bMCRYPT_(?:DES|3DES|TRIPLEDES|RC[24]|ARCFOUR|BLOWFISH|MODE_ECB)\b")),
    },
    "fixed_nonce": {_JVM: _jvm_nonce, _CSHARP: _csharp_nonce, _RUBY: _ruby_nonce, _PHP: _php_nonce},
    "hash_as_mac": {_JVM: _jvm_hash_as_mac, _CSHARP: _csharp_hash_as_mac, _RUBY: _ruby_hash_as_mac, _PHP: _php_hash_as_mac},
    "jwt_not_verified": {
        _JVM: _any(r"\.parseClaimsJwt\(", r"\.parseUnsecuredClaims\(", r"\.unsecured\(\)\.(?:build|parse)", r"\bJWT\.require\(\s*Algorithm\.none\(\)", r"\bPlainJWT\.parse\(", r"\.setSkipSignatureVerification\(\)", r"\.setDisableRequireSignature\(\)"),
        _CSHARP: _any(r"\bRequireSignedTokens\s*=\s*false\b", r"\bSignatureValidator\s*=\s*(?:delegate\s*)?(?:\([^()\n]*\)|\w+)\s*(?:=>)?\s*\{?\s*(?:return\s+)?new (?:JwtSecurityToken|JsonWebToken)\(", r"\.DoNotVerifySignature\(\)", r"\.WithVerifySignature\(false\)"),
        _RUBY: _ruby_jwt,
        _PHP: _any(r"\bJWT::decode\([^;]{0,120}?[\x22\x27]none[\x22\x27]", r"\bConfiguration::forUnsecuredSigner\("),
    },
    "fallback_verification_key": {
        _JVM: _fallback(
            rf"\bSystem\.getenv\(\x22{_KEY_SETTING}\x22\)\s*\?:\s*{_KNOWN}", rf"\bSystem\.getenv\(\)\.getOrDefault\(\x22{_KEY_SETTING}\x22,\s*{_KNOWN}", rf"\bgetenv\(\x22{_KEY_SETTING}\x22\)\)?\.orElse\({_KNOWN}", rf"\bSystem\.getProperty\(\x22{_KEY_SETTING}\x22,\s*{_KNOWN}",
            rf"@Value\(\x22\\?\$\{{(?![\w.-]*(?i:public))[\w.-]*(?i:jwt|hmac|signing|webhook)[\w.-]*(?i:secret|key):(?!\\?\$\{{[^{{}}:]*:?\}}\}})[^}}#\s]"),
        _CSHARP: _fallback(rf"\bGetEnvironmentVariable\(\x22{_KEY_SETTING}\x22\)\s*\?\?\s*{_KNOWN}", r"\b\w*[cC]onfig\w*\[\x22(?i:[\w:]*(?:jwt|hmac|signing|webhook)[\w:]*(?:secret|key))\x22\]\s*\?\?\s*" + _KNOWN),
        _RUBY: _fallback(rf"\bENV\[[\x22\x27]{_KEY_SETTING}[\x22\x27]\]\s*\|\|\s*{_KNOWN}", rf"\bENV\.fetch\([\x22\x27]{_KEY_SETTING}[\x22\x27](?:,\s*{_KNOWN}|\)\s*\{{\s*{_KNOWN})"),
        _PHP: _fallback(rf"\bgetenv\([\x22\x27]{_KEY_SETTING}[\x22\x27]\)\s*\?:\s*{_KNOWN}", rf"\$_(?:ENV|SERVER)\[[\x22\x27]{_KEY_SETTING}[\x22\x27]\]\s*\?[?:]\s*{_KNOWN}", rf"\benv\([\x22\x27]{_KEY_SETTING}[\x22\x27],\s*[\x22\x27](?![\x22\x27])"),
    },
    "weak_password_hash": {_JVM: _jvm_password, _CSHARP: _csharp_password, _RUBY: _ruby_password, _PHP: _php_password},
    "key_in_code": {_JVM: _jvm_key, _CSHARP: _csharp_key, _RUBY: _ruby_key, _PHP: _php_key},
    "weak_key_size": _key_sizes(_SHORT_RSA),
    "short_key": _key_sizes(_USUAL_RSA),
    "old_tls_version": _tls(r"(?:SSLv[23]|TLSv1(?:\.1)?)", r"1_[01]", r"(?:Ssl[23]|Tls|Tls11)", r"(?:SSLv3|TLSv1(?:[_.]1)?|TLS1(?:_1)?)(?:_VERSION|_client)?\b(?!\.\d)", r"(?:SSLv[23]|TLSv1(?:_[01])?)"),
    "tls_1_2_allowed": _tls(r"TLSv1\.2", r"1_2", r"Tls12", r"(?:TLSv1[_.]2|TLS1_2)(?:_VERSION|_client)?\b", r"TLSv1_2"),
    "short_cipher_key": {
        _JVM: _unless_decrypting(
            r"DECRYPT_MODE", r"ENCRYPT_MODE|KeyGenerator",
            _any(r"\bKeyGenerator\.getInstance\(\x22AES\x22[^{}]{0,240}?\.init\((?:128|192)\b|[\x22](?i:AES_(?:128|192)/)|\x22PBEWith\w+AndAES_(?:128|192)\w*\x22", r"\bPBEKeySpec\([^;]{1,120},\s*(?:128|192)\s*\)(?=[\s\S]{0,600}\x22AES\x22)")),
        _CSHARP: _unless_decrypting(r"CreateDecryptor|Decrypt\w*\(", r"CreateEncryptor|(?<!\w)Encrypt\w*\(|GenerateKey", _any(r"(?:\.|[{,]\s*)KeySize\s*=\s*(?:128|192)\b")),
        _RUBY: _unless_decrypting(r"\.decrypt\b", r"\.encrypt\b", _either(_given(_RUBY_CIPHER, _OPENSSL_SHORT), _any(r"\bCipher::AES(?:\.new\(\s*(?:128|192)|(?:128|192)\b)"))),
        _PHP: _given(rf"\bopenssl_encrypt\(\s*{_ARG},\s*VALUE", _OPENSSL_SHORT),
    },
    "short_signing_hash": {
        _JVM: lambda text: bool(
            re.search(r"\bSecretKeyFactory\.getInstance\(\s*\x22PBKDF2WithHmacSHA(?:1|224|256)\x22", text)
            or re.search(r"\.signWith\([^;]{0,80}?\b(?:RS|ES|PS)256\b", text)
            or "initSign(" in text and re.search(r"\bSignature\.getInstance\(\s*\x22(?i:MD5|SHA-?(?:1|224|256))with", text)),
        _CSHARP: _any(
            r"\bSigningCredentials\([^;]{0,120}?\bSecurityAlgorithms\.(?:RsaSha256|EcdsaSha256|RsaSsaPssSha256)\b", r"\.Sign(?:Data|Hash)\([^;]{0,120}?\bHashAlgorithmName\.(?:MD5|SHA1|SHA256)\b",
            r"\b(?:Rfc2898DeriveBytes|Pbkdf2)\([^;]{0,160}?\bHashAlgorithmName\.SHA(?:1|256)\b", r"(?:prf:|,|(?<![=<>!])=)\s*KeyDerivationPrf\.HMACSHA(?:1|256)\b"),
        _RUBY: _any(
            r"\bJWT\.encode[( ][^\n]{0,300}?[\x22\x27](?:RS|ES|PS)256[\x22\x27]", r"\.sign\(\s*(?:OpenSSL::Digest(?:::SHA(?:1|224|256)\b|\.new\([\x22\x27](?i:sha-?(?:1|224|256))[\x22\x27])|[\x22\x27](?i:sha-?(?:1|224|256))[\x22\x27])",
            r"\bpbkdf2_hmac\([^;]{0,200}?(?:Digest(?:::SHA(?:1|256)\b|\.new\([\x22\x27](?i:sha-?(?:1|256)))|[\x22\x27](?i:sha-?(?:1|256))[\x22\x27])", r"\bpbkdf2_hmac_sha1\("),
        _PHP: _any(
            r"\bJWT::encode\([^;]{0,160}?[\x22\x27](?:RS|ES|PS)256[\x22\x27]", r"\bopenssl_sign\([^;]{0,160}?(?:\bOPENSSL_ALGO_(?:MD5|SHA1|SHA224|SHA256)\b|[\x22\x27](?i:(?:RSA-)?sha-?(?:1|224|256)(?:WithRSAEncryption)?)[\x22\x27])", r"\bhash_pbkdf2\(\s*[\x22\x27](?i:md5|sha(?:1|224|256))[\x22\x27]"),
    },
    "quantum_weak_key": {
        _JVM: _made(rf"\bKeyPairGenerator\.getInstance\(\s*{_CURVE}", rf"(?:\.initialize|\.setAlgorithmParameterSpec)\(\s*(?:new\s+)?ECGenParameterSpec\(\s*{_CURVE}", rf"\bECGenParameterSpec\(\s*{_CURVE}[^{{}}]{{0,300}}?\.initialize\(", r"\bkeyPairFor\([^)\n]{0,40}\bES256\b", r"\bES256\.keyPair\(\)", r"\b(?:Ed|X)(?:25519|448)KeyPairGenerator\(", r"\bnew Ed25519KeyGenerationParameters\("),
        _CSHARP: _made(r"\bEC(?:Dsa|DiffieHellman)\.Create\([^;]{0,40}\bnistP256\b", r"\.GenerateKey\([^;]{0,40}\bnistP256\b", r"\b(?:Ed|X)(?:25519|448)KeyPairGenerator\("),
        _RUBY: _made(rf"\bPKey::EC\.(?:new|generate)[( ]\s*{_CURVE}", rf"\bPKey\.generate_key\(\s*{_CURVE}", r"\bEd25519::SigningKey\.generate\b", r"\bRbNaCl::(?:PrivateKey|SigningKey)\.generate\b"),
        _PHP: _made(rf"[\x22\x27]curve_name[\x22\x27]\s*=>\s*{_CURVE}", rf"\bEC::createKey\(\s*{_CURVE}", r"(?<!function )\bsodium_crypto_(?:sign|box|kx)_keypair\("),
    },
    "small_post_quantum_key": {
        _JVM: _any(
            rf"\bKeyPairGenerator\.getInstance\(\s*{_SMALL_PQ}",
            r"\.initialize\(\s*(?:MLKEMParameterSpec|MLDSAParameterSpec|NamedParameterSpec)\.(?i:ml_kem_(?:512|768)|ml_dsa_(?:44|65))\b", r"\.initialize\(\s*SLHDSAParameterSpec\.\w",
            r"\b(?:MLKEM|MLDSA)KeyGenerationParameters\([^;\n]{1,60}\.(?:ml_kem_(?:512|768)|ml_dsa_(?:44|65))\b"),
        _CSHARP: _any(r"\.GenerateKey\(\s*(?:MLKemAlgorithm\.MLKem(?:512|768)|MLDsaAlgorithm\.MLDsa(?:44|65)|SlhDsaAlgorithm\.\w+)\b"),
        _RUBY: _any(rf"\bPKey\.generate_key\(\s*{_SMALL_PQ}"),
    },
}

_REMINDERS = {
    **{pattern["ruleName"]: pattern["reminder"] for pattern in CRYPTO_PATTERNS},
    "timing_unsafe_compare": "⚠️ Security Warning: Comparing a MAC, token or password with an ordinary comparison lets an attacker guess it from response times. Use MessageDigest.isEqual (Java, Kotlin), CryptographicOperations.FixedTimeEquals (C#), OpenSSL.secure_compare (Ruby) or hash_equals (PHP).",
    "weak_random_secret": "⚠️ Security Warning: This secret comes from a predictable random number generator. Use SecureRandom (Java, Kotlin, Ruby), RandomNumberGenerator (C#), or random_bytes or random_int (PHP).",
    "fixed_nonce": "⚠️ Security Warning: This IV or nonce is the same for every message, which weakens or breaks the encryption. Use a random value for each message, and store it with the message.",
}


def _applies(exts):
    return lambda path: path.endswith(exts) and not _TEST_FILE.search(path)


def _cleaned(check):
    return lambda text: check(_clean(text))


LANGUAGE_CRYPTO_PATTERNS = [
    {"ruleName": rule, "path_filter": _applies(exts), "check": _cleaned(check), "reminder": _REMINDERS[rule]}
    for rule, checks in _CHECKS.items() for exts, check in checks.items()
]
