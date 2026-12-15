# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
Regex-based security pattern definitions for the security-guidance plugin.

Pure data + one pure helper. No env-var reads, no I/O, no debug_log — kept
side-effect-free so it can be imported in isolation.
"""
from enum import IntEnum

from crypto_config_patterns import CRYPTO_CONFIG_PATTERNS
from crypto_patterns import CRYPTO_PATTERNS
from crypto_languages import LANGUAGE_CRYPTO_PATTERNS
from workflow_patterns import is_workflow, risky_edit, risky_workflow


_JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
_PY_EXTS = (".py", ".pyi", ".ipynb")
_DOC_EXTS = (".md", ".mdx", ".txt", ".rst", ".json", ".yaml", ".yml")


_UNSAFE_DESERIALIZATION_REMINDER = """⚠️ Security Warning: Loading pickle data (or equivalents: cPickle, cloudpickle, dill, the standard library's .pyc serializer and its load()/loads(), shelve, joblib, pandas.read_pickle, numpy with allow_pickle=True) from untrusted sources allows arbitrary code execution.

For simple data, prefer JSON or msgspec. For typed objects, prefer a schema-validated deserializer (msgspec.Struct, pydantic, marshmallow) that constructs only declared types.

If this is safe or is explicitly needed, briefly document that in a comment before continuing."""

_UNSAFE_YAML_LOAD_REMINDER = """⚠️ Security Warning: yaml.load() / yaml.unsafe_load() execute arbitrary Python via !!python/object tags.

Use yaml.safe_load() if the file only contains simple data structures (dicts, lists, strings, numbers). If you need typed objects, parse with safe_load and validate the result against a schema (pydantic, msgspec, marshmallow) — never use a custom Loader that constructs arbitrary types."""

_UNSAFE_TORCH_LOAD_REMINDER = """⚠️ Security Warning: torch.load() defaults to weights_only=False, which unpickles arbitrary Python objects and allows arbitrary code execution.

If the file only contains tensors and simple data structures, pass weights_only=True (or set TORCH_FORCE_WEIGHTS_ONLY_LOAD=1)."""


def _call_args():
    """Regex for the arguments of one call, read from just after its "(".

    Steps over strings, comments and up to three levels of nested brackets as
    units, across lines, so text that follows it is an argument of this call: not
    of a nested one, not part of a comment, and not past the closing bracket.
    Each alternative starts with a different character and every repeat is
    bounded, so it cannot backtrack badly.
    """
    char = r"[^()\x22\x27#]"
    string = r"\x22(?:[^\x22\\\n]|\\.){0,300}\x22|\x27(?:[^\x27\\\n]|\\.){0,300}\x27"
    comment = r"#[^\n]{0,300}\n"
    leaf = rf"{char}|{string}|{comment}"
    group = rf"\((?:{leaf}){{0,200}}\)"
    for _ in range(2):
        group = rf"\((?:{leaf}|{group}){{0,200}}\)"
    return rf"(?:{leaf}|{group}){{0,400}}"


_CALL_ARGS = _call_args()


def _page_function_call():
    """Regex for Playwright's and Puppeteer's `$eval('selector', function`, read
    from its "eval(". It runs the function, so nothing is evaluated from a string.

    Both have to be written out in the call: a string with nothing put into it,
    then a function. AngularJS `scope.$eval(expr)` and any other `$eval(` do not
    match. Every repeat is bounded.
    """
    selector = r"\x22[^\x22\\\n]{0,300}\x22|\x27[^\x27\\\n]{0,300}\x27|`[^`$\\]{0,300}`"
    arrow = r"(?:[\w$]{1,60}|\([^()]{0,200}\))\s{0,20}(?::[^=\n]{0,60})?=>"
    return rf"eval\(\s{{0,200}}(?:{selector})\s{{0,20}},\s{{0,200}}(?:async\b\s{{0,20}})?(?:function\b|{arrow})"


_PAGE_FUNCTION_CALL = _page_function_call()


def _child_process_exec():
    """`child_process.exec` and `execSync`, and `execFile` only next to a shell.

    execFile() is what the warning recommends: it starts the program itself.
    It runs a shell only with a `shell` option or a shell as the program, so
    one of those has to be named shortly after the call, or before it (options
    built first). Every repeat is bounded.
    """
    shell = (r"(?i:\b(?:shell\b(?![\x22\x27]?\s{0,20}:\s{0,20}false)|comspec\b)"
             r"|[\x22\x27`/\\](?:(?:ba|z|da|k|a|fi|c|tc)?sh|cmd|powershell|pwsh)(?:\.exe)?[\x22\x27`])")
    return (r"child_process\.exec(?!File)"
            rf"|child_process\.execFile(?=[\s\S]{{0,400}}?{shell})"
            rf"|{shell}[\s\S]{{0,400}}?child_process\.execFile")


_CHILD_PROCESS_EXEC = _child_process_exec()


def _safe_html_value():
    """Regex for a value that puts no untrusted text in the page, read from just
    after `innerHTML =`: a whole string written out in the code, or a plain
    `DOMPurify.sanitize(value)`, with no options.

    The value has to end there. `'<b>' + name`, `'' || html` and a string that
    goes on with a method call do not match, nor does one cut off by the end of
    an edit. Neither does text that looks like a string but is code that builds
    code ("el.innerHTML = '" + html + "';"). Every repeat is bounded.
    """
    quote = r"[\x22\x27`]"
    put_in = rf"(?!\$\{{|\{{\{{|<%|%s|{quote}\s{{0,5}}[+,.)]|[+,]\s{{0,5}}{quote})"
    string = "|".join(
        rf"{q}(?:{put_in}[^{q}\\{stop}]|\\.){{0,4000}}{q}"
        for q, stop in ((r"\x22", r"\n"), (r"\x27", r"\n"), ("`", ""))
    )
    # A comma or spread would bring in options, which can allow scripts.
    plain = r"(?:(?!\.\.\.)[^(){}\x22\x27`,]){0,200}"
    inner = r"\([^(){}\x22\x27`]{0,200}\)"
    sanitized = rf"DOMPurify\.sanitize\({plain}(?:{inner}{plain}){{0,3}}\)"
    # A line break ends the value unless the next line carries on with an
    # operator, a bracket, a template or a comment.
    end = r"[^\S\n]{0,50}(?:[;,)}\]:]|\n\s{0,200}[\w$@#})\]])"
    return rf"\s{{0,200}}(?:{string}|{sanitized}){end}"


_SAFE_HTML_VALUE = _safe_html_value()

# Security patterns configuration
SECURITY_PATTERNS = [
    {
        "ruleName": "github_actions_workflow",
        "path_filter": is_workflow,
        "check": risky_workflow,
        "check_edit": risky_edit,
        "reminder": """⚠️ Security Warning: This edit of a GitHub Actions workflow uses text or code that an outsider can control. Check for these risks:

1. **Command Injection**: Never use untrusted input (like issue titles, PR descriptions, commit messages) directly in run: commands without proper escaping
2. **Use environment variables**: Instead of ${{ github.event.issue.title }}, use env: with proper quoting
3. **Review the guide**: https://github.blog/security/vulnerability-research/how-to-catch-github-actions-workflow-injections-before-attackers-do/

Example of UNSAFE pattern to avoid:
run: echo "${{ github.event.issue.title }}"

Example of SAFE pattern:
env:
  TITLE: ${{ github.event.issue.title }}
run: echo "$TITLE"

Other risky inputs to be careful with:
- github.event.issue.body
- github.event.pull_request.title
- github.event.pull_request.body
- github.event.comment.body
- github.event.review.body
- github.event.review_comment.body
- github.event.pages.*.page_name
- github.event.commits.*.message
- github.event.head_commit.message
- github.event.head_commit.author.email
- github.event.head_commit.author.name
- github.event.commits.*.author.email
- github.event.commits.*.author.name
- github.event.pull_request.head.ref
- github.event.pull_request.head.label
- github.event.pull_request.head.repo.default_branch
- github.event.client_payload.* (repository_dispatch events — attacker can set any field)

4. **Ref injection**: Never use untrusted input in `ref:` parameters of `actions/checkout`. For `client_payload.pr_number`, validate it matches `^[0-9]+$` before using in `ref: refs/pull/${{ ... }}/head`
- github.head_ref""",
    },
    {
        "ruleName": "child_process_exec",
        # Gate to JS/TS files — bare `exec(` otherwise fires on Python's
        # exec() and on prose/docstrings mentioning exec.
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        "substrings": ["execSync("],
        "regex": r"(?<![a-zA-Z0-9_\.])exec\(|" + _CHILD_PROCESS_EXEC,
        "reminder": """⚠️ Security Warning: Using child_process.exec() can lead to command injection vulnerabilities.

exec() runs the command string through a shell, so any user input interpolated into it can inject arbitrary commands. Prefer child_process.execFile() (or spawn()) with an argument array instead of building a shell string.

Instead of:
  exec(`command ${userInput}`)

Use:
  import { execFile } from 'node:child_process'
  execFile('command', [userInput], callback)

Why execFile/spawn with an argument array is safer:
- No shell is involved, so shell metacharacters in arguments are not interpreted
- Arguments are passed directly to the program rather than interpolated into a command string

Only use exec() if you absolutely need shell features and the input is guaranteed to be safe.""",
    },
    {
        "ruleName": "new_function_injection",
        # JS-only construct: gate to JS/TS files so docs/.md and other prose
        # mentioning "new Function" don't trip the warning.
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        # The whole word: `new FunctionRegistry()` is another class. The two names
        # code gives to Function itself still count.
        "regex": r"new Function(?:Constructor|Ctor)?(?![\w$])",
        "reminder": "\u26a0\ufe0f Security Warning: Using new Function() with string interpolation is a CODE INJECTION vulnerability. If any variable is concatenated or interpolated into the function body string, an attacker controlling that variable can execute arbitrary code. Use safe alternatives: for property access use obj[key] or array.reduce((o, k) => o[k], root); for computation use a safe expression parser. NEVER interpolate untrusted strings into new Function() bodies.",
    },
    {
        "ruleName": "eval_injection",
        # Lookbehind excludes `.` so method calls like PyTorch model.eval(),
        # redis.eval(), spec.eval() don't match. Playwright's page.$eval('selector',
        # function) is left out too. Skip doc/prose files.
        "path_filter": lambda p: not p.endswith(_DOC_EXTS),
        "regex": rf"(?<![a-zA-Z0-9_\.])(?!(?<=\$){_PAGE_FUNCTION_CALL})eval\(",
        "reminder": "⚠️ Security Warning: eval() executes arbitrary code and is a major security risk. Use JSON.parse() for data, ast.literal_eval() for Python literals, or a safe expression parser. If this is safe or is explicitly needed, briefly document that in a comment before continuing.",
    },
    {
        "ruleName": "react_dangerously_set_html",
        # JS/TS-only (React); gate so .md docs / .py / .go files don't trip.
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        "substrings": ["dangerouslySetInnerHTML"],
        "reminder": "⚠️ Security Warning: dangerouslySetInnerHTML can lead to XSS vulnerabilities if used with untrusted content. Ensure all content is properly sanitized using an HTML sanitizer library like DOMPurify, or use safe alternatives.",
    },
    {
        "ruleName": "document_write_xss",
        # Browser DOM API: only meaningful in JS/TS source.
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        "substrings": ["document.write"],
        "reminder": "⚠️ Security Warning: document.write() can be exploited for XSS attacks and has performance issues. Use DOM manipulation methods like createElement() and appendChild() instead.",
    },
    {
        "ruleName": "innerHTML_xss",
        # Browser DOM API: only meaningful in JS/TS source. Closes FPs like
        # docs/example HTML, playground/self-contained skills that hardcode
        # innerHTML strings with zero user input (#410).
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        # An assignment, not a `==` or `===` comparison, and not of a value that
        # is safe as written. `+=` always counts, and so does Vue's attribute
        # `.innerHTML="name"`, where the string is code: nothing is before its dot.
        "regex": rf"\.innerHTML\s*(?:\+=|=(?!=)(?!{_SAFE_HTML_VALUE}))|(?<![\w$)\]!?])\.innerHTML\s*=(?!=)",
        "reminder": "⚠️ Security Warning: Setting innerHTML with untrusted content can lead to XSS vulnerabilities. Use textContent for plain text or safe DOM methods for HTML content. If you need HTML support, consider using an HTML sanitizer library such as DOMPurify.",
    },
    {
        "ruleName": "pickle_deserialization",
        # Match deserialization only (load/loads/Unpickler). pickle.dump is
        # not the RCE surface. `pkl_load` needs a word boundary so similarly
        # named safe loaders don't match.
        "path_filter": lambda p: p.endswith(_PY_EXTS),
        "regex": r"(?<![a-zA-Z0-9_])pickle\.(loads?|Unpickler)\b|(?<![a-zA-Z0-9_])pkl_load\(",
        "reminder": _UNSAFE_DESERIALIZATION_REMINDER,
    },
    {
        "ruleName": "os_system_injection",
        "path_filter": lambda p: p.endswith(_PY_EXTS),
        "regex": r"\bos\.system\s*\(",
        "substrings": ["from os import system"],
        "reminder": "⚠️ Security Warning: os.system() runs a shell and is a command-injection sink. Use subprocess.run([...]) with a list of arguments instead. If this is safe or is explicitly needed, briefly document that in a comment before continuing.",
    },
    {
        "ruleName": "python_subprocess_shell",
        "regex": r"subprocess\.(?:run|call|Popen|check_output|check_call)\(.*shell\s*=\s*True",
        "reminder": """⚠️ Security Warning: Using subprocess with shell=True enables command injection.

UNSAFE:
  subprocess.run(f"ls {user_input}", shell=True)
  subprocess.call("grep " + pattern, shell=True)

SAFE - pass arguments as a list without shell:
  subprocess.run(["ls", user_input])
  subprocess.call(["grep", pattern])

When arguments are passed as a list without shell=True, special characters cannot be interpreted as shell metacharacters.""",
    },
    # =====================================================================
    # Go-specific security patterns
    # =====================================================================
    {
        "ruleName": "go_exec_shell_injection",
        # Detect exec.Command with shell invocation (sh, bash, /bin/sh, /bin/bash)
        "regex": r'exec\.Command\(\s*"(?:sh|bash|/bin/sh|/bin/bash)"',
        "reminder": """⚠️ Security Warning: Using exec.Command with a shell interpreter (sh/bash) enables command injection.

UNSAFE:
  exec.Command("sh", "-c", "ping -c 1 " + host)
  exec.Command("bash", "-c", fmt.Sprintf("df -h %s", path))

SAFE - pass arguments directly without a shell:
  exec.Command("ping", "-c", "1", host)
  exec.Command("df", "-h", path)

When arguments are passed directly (not through a shell), special characters in user input cannot be interpreted as shell metacharacters. This prevents command injection entirely.

Additionally, validate user inputs:
- For hostnames/IPs: use net.ParseIP() or a hostname regex
- For file paths: use filepath.Clean() and verify the result is within an allowed directory
- For numeric values: parse to int/float first""",
    },
    {
        "ruleName": "unsafe_yaml_load",
        # Suppressed by SafeLoader or CSafeLoader among the call's own arguments.
        "regex": rf"\byaml\.load\s*\((?![^)\n]{{0,80}}\bC?Safe|{_CALL_ARGS}\bC?SafeLoader\b)",
        "reminder": _UNSAFE_YAML_LOAD_REMINDER,
    },
    {
        "ruleName": "node_createcipher_no_iv",
        "regex": r"\bcrypto\.(createCipher|createDecipher)\b",
        "reminder": "⚠️ Security Warning: Use crypto.createCipheriv() / createDecipheriv(). createCipher was removed in Node 22 and derives the key insecurely (no IV, MD5-based KDF).",
    },
    {
        "ruleName": "aes_ecb_mode",
        "regex": r"\bAES\.MODE_ECB\b|\bmodes\.ECB\s*\(|[\x22\x27]aes-\d+-ecb[\x22\x27]",
        "reminder": "⚠️ Security Warning: Use AES-256-GCM. ECB mode leaks plaintext structure (identical blocks encrypt to identical ciphertext).",
    },
    {
        "ruleName": "tls_verification_disabled",
        "regex": r"\bverify\s*=\s*False\b|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*[\x22\x27]?0|ssl\._create_unverified_context|check_hostname\s*=\s*False",
        "reminder": "⚠️ Security Warning: Don't disable TLS verification. This allows MITM attacks. For self-signed dev certs, add the CA to your trust store or use a properly-issued cert.",
    },
    {
        "ruleName": "marshal_loads",
        "regex": r"\bmarshal\.loads?\s*\(",
        "reminder": _UNSAFE_DESERIALIZATION_REMINDER,
    },
    {
        "ruleName": "shelve_open",
        "regex": r"\bshelve\.open\s*\(",
        "reminder": _UNSAFE_DESERIALIZATION_REMINDER,
    },
    {
        "ruleName": "xml_unsafe_parse",
        "regex": r"\b(xml\.etree\.ElementTree|ElementTree|ET)\.(parse|fromstring|XML)\s*\(|\bminidom\.(parse|parseString)\s*\(|\bxml\.sax\.(parse|make_parser)\b",
        "reminder": "⚠️ Security Warning: Use defusedxml.ElementTree. Python's stdlib XML parsers are vulnerable to XXE (external entity) and billion-laughs attacks by default.",
    },
    {
        "ruleName": "pickle_variants_load",
        "regex": r"\b(cPickle|cloudpickle|dill)\.(load|loads)\s*\(",
        "reminder": _UNSAFE_DESERIALIZATION_REMINDER,
    },
    {
        "ruleName": "outerHTML_xss",
        # Browser DOM API: only meaningful in JS/TS source.
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        "regex": r"\.outerHTML\s*\+?=(?!=)",
        "reminder": "⚠️ Security Warning: Use textContent or sanitize with DOMPurify. outerHTML assignment is an XSS sink equivalent to innerHTML.",
    },
    {
        "ruleName": "insertAdjacentHTML_xss",
        # Browser DOM API: only meaningful in JS/TS source.
        "path_filter": lambda p: p.endswith(_JS_EXTS),
        "substrings": [".insertAdjacentHTML("],
        "reminder": "⚠️ Security Warning: Use insertAdjacentText() or sanitize with DOMPurify. insertAdjacentHTML is an XSS sink.",
    },
    {
        "ruleName": "script_src_without_sri",
        # Detect remote code execution via dynamic import/eval of fetched content.
        # Negative lookahead after src checks for integrity= anywhere in the remaining tag.
        "regex": (
            r"<script\s+(?![^>]{0,400}integrity\s*=)"
            r"[^>]{0,200}src\s*=\s*[\x22\x27](?:https?:)?//"
            r"[^\x22\x27]{1,300}[\x22\x27]"
            r"[^>]{0,100}>"
        ),
        "reminder": '⚠️ Security Warning: Add integrity="sha384-..." crossorigin="anonymous" to external script tags. Loading scripts without Subresource Integrity exposes you to CDN compromise.',
    },
    {
        "ruleName": "torch_unsafe_load",
        # Suppressed by weights_only=True among the call's own arguments. weights_only=False
        # still triggers.
        "regex": (
            r"(?:\btorch\.load|\.torch_load)\s*\("
            rf"(?![^)\n]{{0,200}}weights_only\s*=\s*True|{_CALL_ARGS}\bweights_only\s*=\s*True)"
        ),
        "reminder": _UNSAFE_TORCH_LOAD_REMINDER,
    },
    {
        "ruleName": "yaml_unsafe_load_variants",
        # yaml.unsafe_load (stdlib alias) plus unsafe wrapper method names seen in the wild.
        # Bare yaml.load() is unsafe_yaml_load's job (RuleId 12).
        "regex": r"(?:\byaml\.unsafe_load|\.yaml_unsafe_load)\s*\(",
        "reminder": _UNSAFE_YAML_LOAD_REMINDER,
    },
    {
        "ruleName": "pickle_wrapper_load",
        # Library APIs that unpickle without saying "pickle". numpy.load only triggers
        # when allow_pickle=True is explicit (defaults to False since numpy 1.16.3).
        "regex": (
            r"\bjoblib\.load\s*\(|\b(?:pd|pandas)\.read_pickle\s*\(|\.cloudpickle_load\s*\("
            rf"|\b(?:np|numpy)\.load\s*\((?:[^)\n]{{0,200}}|{_CALL_ARGS}\b)allow_pickle\s*=\s*True"
        ),
        "reminder": _UNSAFE_DESERIALIZATION_REMINDER,
    },
    *LANGUAGE_CRYPTO_PATTERNS,
    *CRYPTO_PATTERNS,
    *CRYPTO_CONFIG_PATTERNS,
]


class RuleId(IntEnum):
    """
    Stable numeric IDs for SECURITY_PATTERNS rules, emitted via the PostToolUse
    metrics field so telemetry can attribute pattern-warning events to
    specific checks. The metrics schema only allows bool|number values (no
    strings), so rule names can't be sent directly.

    Values are frozen: do not renumber existing entries. Append new ones.
    """
    GITHUB_ACTIONS_WORKFLOW = 1
    CHILD_PROCESS_EXEC = 2
    NEW_FUNCTION_INJECTION = 3
    EVAL_INJECTION = 4
    REACT_DANGEROUSLY_SET_HTML = 5
    DOCUMENT_WRITE_XSS = 6
    INNERHTML_XSS = 7
    PICKLE_DESERIALIZATION = 8
    OS_SYSTEM_INJECTION = 9
    PYTHON_SUBPROCESS_SHELL = 10
    GO_EXEC_SHELL_INJECTION = 11
    UNSAFE_YAML_LOAD = 12
    NODE_CREATECIPHER_NO_IV = 13
    AES_ECB_MODE = 14
    TLS_VERIFICATION_DISABLED = 15
    MARSHAL_LOADS = 16
    SHELVE_OPEN = 17
    XML_UNSAFE_PARSE = 18
    PICKLE_VARIANTS_LOAD = 19
    OUTERHTML_XSS = 20
    INSERTADJACENTHTML_XSS = 21
    SCRIPT_SRC_WITHOUT_SRI = 22
    TORCH_UNSAFE_LOAD = 23
    YAML_UNSAFE_LOAD_VARIANTS = 24
    PICKLE_WRAPPER_LOAD = 25
    TIMING_UNSAFE_COMPARE = 26
    WEAK_RANDOM_SECRET = 27
    BROKEN_CIPHER = 28
    FIXED_NONCE = 29
    HASH_AS_MAC = 30
    JWT_NOT_VERIFIED = 31
    FALLBACK_VERIFICATION_KEY = 32
    SERVER_NOT_VERIFIED = 33
    WEAK_PASSWORD_HASH = 34
    KEY_IN_CODE = 35
    WEAK_KEY_SIZE = 36
    OLD_TLS_VERSION = 37
    TLS_1_2_ALLOWED = 38
    SHORT_CIPHER_KEY = 39
    SHORT_SIGNING_HASH = 40
    SHORT_KEY = 41
    QUANTUM_WEAK_KEY = 42
    SMALL_POST_QUANTUM_KEY = 43


_RULE_NAME_TO_ID = {
    "github_actions_workflow": RuleId.GITHUB_ACTIONS_WORKFLOW,
    "child_process_exec": RuleId.CHILD_PROCESS_EXEC,
    "new_function_injection": RuleId.NEW_FUNCTION_INJECTION,
    "eval_injection": RuleId.EVAL_INJECTION,
    "react_dangerously_set_html": RuleId.REACT_DANGEROUSLY_SET_HTML,
    "document_write_xss": RuleId.DOCUMENT_WRITE_XSS,
    "innerHTML_xss": RuleId.INNERHTML_XSS,
    "pickle_deserialization": RuleId.PICKLE_DESERIALIZATION,
    "os_system_injection": RuleId.OS_SYSTEM_INJECTION,
    "python_subprocess_shell": RuleId.PYTHON_SUBPROCESS_SHELL,
    "go_exec_shell_injection": RuleId.GO_EXEC_SHELL_INJECTION,
    "unsafe_yaml_load": RuleId.UNSAFE_YAML_LOAD,
    "node_createcipher_no_iv": RuleId.NODE_CREATECIPHER_NO_IV,
    "aes_ecb_mode": RuleId.AES_ECB_MODE,
    "tls_verification_disabled": RuleId.TLS_VERIFICATION_DISABLED,
    "marshal_loads": RuleId.MARSHAL_LOADS,
    "shelve_open": RuleId.SHELVE_OPEN,
    "xml_unsafe_parse": RuleId.XML_UNSAFE_PARSE,
    "pickle_variants_load": RuleId.PICKLE_VARIANTS_LOAD,
    "outerHTML_xss": RuleId.OUTERHTML_XSS,
    "insertAdjacentHTML_xss": RuleId.INSERTADJACENTHTML_XSS,
    "script_src_without_sri": RuleId.SCRIPT_SRC_WITHOUT_SRI,
    "torch_unsafe_load": RuleId.TORCH_UNSAFE_LOAD,
    "yaml_unsafe_load_variants": RuleId.YAML_UNSAFE_LOAD_VARIANTS,
    "pickle_wrapper_load": RuleId.PICKLE_WRAPPER_LOAD,
    "timing_unsafe_compare": RuleId.TIMING_UNSAFE_COMPARE,
    "weak_random_secret": RuleId.WEAK_RANDOM_SECRET,
    "broken_cipher": RuleId.BROKEN_CIPHER,
    "fixed_nonce": RuleId.FIXED_NONCE,
    "hash_as_mac": RuleId.HASH_AS_MAC,
    "jwt_not_verified": RuleId.JWT_NOT_VERIFIED,
    "fallback_verification_key": RuleId.FALLBACK_VERIFICATION_KEY,
    "server_not_verified": RuleId.SERVER_NOT_VERIFIED,
    "weak_password_hash": RuleId.WEAK_PASSWORD_HASH,
    "key_in_code": RuleId.KEY_IN_CODE,
    "weak_key_size": RuleId.WEAK_KEY_SIZE,
    "old_tls_version": RuleId.OLD_TLS_VERSION,
    "tls_1_2_allowed": RuleId.TLS_1_2_ALLOWED,
    "short_cipher_key": RuleId.SHORT_CIPHER_KEY,
    "short_signing_hash": RuleId.SHORT_SIGNING_HASH,
    "short_key": RuleId.SHORT_KEY,
    "quantum_weak_key": RuleId.QUANTUM_WEAK_KEY,
    "small_post_quantum_key": RuleId.SMALL_POST_QUANTUM_KEY,
}

# Fail loudly at import time if a pattern is added without a RuleId.
# This fires in pytest on every PR, so desync is caught before merge.
assert set(_RULE_NAME_TO_ID) == {p["ruleName"] for p in SECURITY_PATTERNS}, (
    f"RuleId enum out of sync with SECURITY_PATTERNS: "
    f"missing={set(p['ruleName'] for p in SECURITY_PATTERNS) - set(_RULE_NAME_TO_ID)}, "
    f"extra={set(_RULE_NAME_TO_ID) - set(p['ruleName'] for p in SECURITY_PATTERNS)}"
)


def rule_names_to_mask(rule_names):
    """Pack a set of rule names into a bitmask. Bit N set means RuleId(N) matched.
    User-defined patterns (rule_name starting with "user:") have no static
    RuleId and are excluded from the mask."""
    mask = 0
    for name in rule_names:
        if name in _RULE_NAME_TO_ID:
            mask |= 1 << _RULE_NAME_TO_ID[name]
    return mask
