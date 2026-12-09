# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
Looks for live keys in the lines a commit adds.

No model and no network: each format here has a prefix or shape of its own that
its provider gives to real keys, so a match is hardly ever anything else. What
only looks like a password (`password = "..."`) is left to the model review.

This also reads the files the model review never sends, `.env` among them. A
finding names the file, the line and the kind of key, never any part of the key.
"""
import re

from gitutil import _parse_diff_header

# One line, one file and one commit are read up to these sizes.
_MAX_LINE = 1 << 18
_MAX_FILE = 1 << 20
_MAX_COMMIT = 5 << 20
MAX_FINDINGS = 10

_B64URL = r"[A-Za-z0-9_-]"

# (kind of key, pattern). Group 1 is the key. Where a key can end in a character
# that is not a letter, digit or underscore, `\b` would not end it.
_FORMATS = [(kind, re.compile(pattern)) for kind, pattern in (
    ("AWS access key", r"\b(AKIA[A-Z2-7]{16})\b"),
    ("GitHub token", r"\b(gh[opsur]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59})\b"),
    ("GitLab token", rf"\b(glpat-(?:{_B64URL}{{20}}|{_B64URL}{{27,300}}\.[0-9a-z]{{2}}\.[0-9a-z]{{9}}))(?![\w.-])"),
    ("Slack token", r"\b(xox[bp]-\d{10,20}-\d{10,20}-[A-Za-z0-9-]{20,80}|xapp-\d-[A-Z0-9]+-\d+-[a-f0-9]{40,80})(?![\w-])"),
    ("Anthropic API key", rf"\b(sk-ant-[a-z]{{3,8}}\d\d-{_B64URL}{{80,120}})(?![\w-])"),
    ("OpenAI API key", rf"\b(sk-(?:(?:proj|svcacct|admin)-{_B64URL}{{20,100}}|[A-Za-z0-9]{{20}})T3BlbkFJ{_B64URL}{{20,100}})(?![\w-])"),
    ("Google API key", rf"\b(AIza{_B64URL}{{35}})(?![\w-])"),
    ("Stripe live key", r"\b((?:sk|rk)_live_[A-Za-z0-9]{20,200})\b"),
    ("npm token", r"\b(npm_[A-Za-z0-9]{36})\b"),
    ("PyPI token", rf"\b(pypi-AgEIcHlwaS5vcmc{_B64URL}{{50,1000}})(?![\w-])"),
    ("Hugging Face token", r"\b(hf_[A-Za-z]{34})\b"),
    ("SendGrid API key", rf"\b(SG\.{_B64URL}{{22}}\.{_B64URL}{{43}})(?![\w-])"),
    ("Shopify token", r"\b(shp(?:at|ca|pa|ss)_[a-fA-F0-9]{32})\b"),
    ("DigitalOcean token", r"\b(do[opr]_v1_[a-f0-9]{64})\b"),
    ("Databricks token", r"\b(dapi[a-f0-9]{32}(?:-\d)?)(?![\w-])"),
    ("Terraform Cloud token", rf"\b([A-Za-z0-9]{{14}}\.atlasv1\.{_B64URL}{{60,70}})(?![\w-])"),
    ("Grafana token", r"\b(glsa_[A-Za-z0-9]{32}_[A-Fa-f0-9]{8}|glc_eyJ[A-Za-z0-9+/]{32,400}={0,2})(?![\w+/=])"),
    ("Postman API key", r"\b(PMAK-[a-f0-9]{24}-[a-f0-9]{34})\b"),
    ("Pulumi token", r"\b(pul-[a-f0-9]{40})\b"),
    ("Sentry token", r"\b(sntryu_[a-f0-9]{64}|sntrys_eyJ[A-Za-z0-9+/=]{40,400}_[A-Za-z0-9+/]{43})(?![\w+/])"),
    ("Telegram bot token", rf"\b(\d{{8,10}}:AA{_B64URL}{{33}})(?![\w-])"),
    ("Azure client secret", r"(?<![\w~.-])([A-Za-z0-9_~.]{3}\dQ~[A-Za-z0-9_~.-]{31,34})(?![\w~.-])"),
)]

# A line without one of these holds no key above.
_HINT = re.compile(
    r"AKIA|gh[opsur]_|github_pat_|glpat-|xox[bp]-|xapp-|sk-ant-|T3BlbkFJ|AIza|[sr]k_live_|npm_|pypi-AgE|hf_"
    r"|SG\.|shp(?:at|ca|pa|ss)_|do[opr]_v1_|dapi|\.atlasv1\.|glsa_|glc_|PMAK-|pul-|sntry[us]_|:AA|\dQ~")

# What documentation and examples put in a key's place.
_PLACEHOLDER = re.compile(
    r"(?i)example|placeholder|redacted|dummy|sample|changeme|your[_-]?|x{5}|\.{3}|0{6}|1{6}|123456|abcdef")

_HUNK = re.compile(rb"(@@+) (?:-\d+(?:,\d+)? )+\+(\d+)(?:,\d+)? @@")
_KEY_START = re.compile(r"-----BEGIN ([A-Z0-9 ]{0,40})PRIVATE KEY(?: BLOCK)?-----(.*)")
_KEY_BODY = re.compile(r"[A-Za-z0-9+/=]{40,}")
# The start of an OpenSSH key that has no passphrase.
_OPENSSH_OPEN = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmU"
# Lines between the first line of a key and its body.
_MAX_KEY_HEAD = 4

# Keys in these are made up, or not the project's.
_TEST_PATH = re.compile(
    r"(?i)(?:^|[/_.-])(?:tests?|specs?|testdata|vectors?|fixtures?|mocks?|examples?|samples?|__tests__)(?:[/_.-]|$)")
_THIRD_PARTY = re.compile(r"(?:^|/)(?:node_modules|vendor|third_party|\.venv|site-packages)/")
# Google gives a Firebase app a key that its pages and apps are meant to carry.
_FIREBASE = re.compile(
    r"(?i)firebase|google-services\.json|googleservice-info\.plist|messagingSenderId|measurementId|\.appspot\.com")
# How many lines from such a key one of these can be.
_FIREBASE_NEAR = 10


def _is_placeholder(key):
    return bool(_PLACEHOLDER.search(key)) or len(set(key[-20:])) < 6


_ABOUT_A_KEY = re.compile(
    r"(?i)secret|credential|(?:hard-?coded|exposed|leaked|api|access|private|live)[ _-](?:\w+[ _-])?(?:key|token|password)")
# A key that is printed or sent somewhere is another problem than one in the code.
_IN_OUTPUT = re.compile(r"(?i)\blog(?:s|ged|ging|ger)?\b|\bpii\b|\burls?\b|\berrors?\b")
# What stands between the lines of a key: a line break, written out or not, or
# the end of one string and the start of the next.
_KEY_GAP = r"""(?:\s|\\[nr]|["'][\s+,.\\]+["'])"""
# A whole key, or the start of one that was cut short. Code after that start is
# not part of it, and the first line alone is no key.
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----(?:"
    r"[^()_{};]{0,8000}?-----END [A-Z0-9 ]{0,60}-----"
    rf"|(?={_KEY_GAP}*[A-Za-z0-9+/.\u2026])"
    rf"(?:{_KEY_GAP}|\.{{3}}|\u2026|[A-Z][A-Za-z-]{{2,20}}: [^\n\\]*|[A-Za-z0-9+/=]{{16,}}(?![A-Za-z0-9+/=]))*"
    r"(?:[A-Za-z0-9+/=]+(?=\Z|\.{3}|\u2026)(?:\.{3}|\u2026)?)?)")


def without_keys(text):
    """The text with `[key]` in place of each key."""
    text = _PRIVATE_KEY.sub("[key]", str(text or ""))
    for _, pattern in _FORMATS:
        text = pattern.sub("[key]", text)
    return text


def redact(vulns):
    """The model's findings with `[key]` in place of each key they quote."""
    return [{name: without_keys(value) if isinstance(value, str) and name != "filePath" else value
             for name, value in v.items()} for v in vulns]


# One value given to one name, or the value alone: `const token: string = "[key]";  // prod`.
_ONLY_A_KEY = re.compile(
    r"""[\s+{("'`]*(?:return[ \t]+|(?:[\w.$-]+[ \t]+){0,5}[\w.$-]+(?:\[["'\w-]{1,80}\])?["'`]*"""
    r"""(?:[ \t]*:[ \t]*[\w.]{1,30}(?=[ \t]*=))?[ \t]*(?::=|=>|[:=])[ \t]*)?"""
    r"""["'`]*\[key\][\s"'`;,)}]*(?:(?:#|//)[\w \t]{0,40})?\s*""")


def _says_the_same(v, told):
    """Whether a finding of the model is only about a key that this scan tells
    of. Any other code in it can hold another secret or another flaw."""
    code = str(v.get("vulnerableCode") or "")
    kinds = {kind for kind, pattern in _FORMATS if pattern.search(code)}
    if _PRIVATE_KEY.search(code):
        kinds.add("Private key")
    category = str(v.get("category") or "")
    return (bool(kinds) and all((v.get("filePath"), kind) in told for kind in kinds)
            and bool(_ABOUT_A_KEY.search(category)) and not _IN_OUTPUT.search(category)
            and bool(_ONLY_A_KEY.fullmatch(without_keys(code)[:400])))


def merge(findings, vulns, last=None):
    """What to say of a commit where this scan and the model both found
    something: a key once, without the key, and all else the model found."""
    told = {(f["path"], f["kind"]) for f in findings[:MAX_FINDINGS]}
    return as_vulns(findings, last) + redact([v for v in vulns if not _says_the_same(v, told)])


class KeyScan:
    """Takes `git show` or `git diff` output as it arrives and notes the keys in
    added lines. Call start() before each commit's output. `findings` is a list
    of {"commit", "path", "line", "kind", "count"}, one for each commit, file and
    kind of key. `cut` says that something was too large to read whole."""

    def __init__(self):
        self.findings = []
        self.cut = False
        self._found_at = {}
        self.start("")

    def start(self, commit):
        self._commit = commit
        self._pending = b""
        self._skip_line = False
        self._total = 0
        self._begin(None)

    def feed(self, data):
        lines = (self._pending + data).split(b"\n")
        self._pending = lines.pop()
        for line in lines:
            if not self._skip_line:
                self._line(line)
            self._skip_line = False
        if len(self._pending) > _MAX_LINE:
            # Read what there is of the line, and nothing after it.
            if not self._skip_line:
                self._line(self._pending)
            self._skip_line = True
            self._pending = b""

    def close(self):
        if self._pending and not self._skip_line:
            self._line(self._pending)
        self._pending = b""
        self._end_file()

    def _begin(self, path):
        self._path = path
        self._marks = 0  # columns in front of a line's text; 0 before the first hunk
        self._lineno = 0
        self._read = 0
        self._firebase = bool(path and _FIREBASE.search(path))
        self._firebase_line = -_FIREBASE_NEAR  # the last line that names it
        self._google = []  # lines with a Google key and no such name near
        self._key = None  # a private key whose body is still to come: [line, kind, lines left]

    def _end_file(self):
        if not self._firebase:
            for lineno in self._google:
                self._found(lineno, "Google API key")
        self._google = []

    def _line(self, raw):
        # A line of content starts with a space, `+` or `-`, so only git's own
        # lines can start with these words.
        if raw.startswith(b"diff --"):
            self._end_file()
            text = raw.decode("utf-8", "replace")
            if text.startswith("diff --git "):
                paths = _parse_diff_header(text[11:])
                path = paths and (paths[1] or paths[0])
            else:
                # The conflicts of a merge: `diff --cc <path>`.
                path = text.split(" ", 2)[2] if text.count(" ") > 1 else None
            self._begin(path if path and not _THIRD_PARTY.search(path) else None)
            return
        if raw.startswith(b"@@"):
            hunk = _HUNK.match(raw)
            if hunk:
                # One column for each parent: `@@`, or `@@@` for a merge of two.
                self._marks = len(hunk.group(1)) - 1
                self._lineno = int(hunk.group(2))
                self._key = None
            return
        marks = raw[:self._marks]
        if self._marks and not marks:
            # An empty unchanged line, with diff.suppressBlankEmpty.
            self._lineno += 1
        if not marks or not self._path or b"-" in marks or marks.startswith(b"\\"):
            return
        lineno = self._lineno
        self._lineno += 1
        text = raw[self._marks:_MAX_LINE]
        if marks.strip(b"+"):
            # Not new in this commit, or not against every parent of a merge.
            self._context(lineno, text.decode("utf-8", "replace"))
        elif self._read < _MAX_FILE and self._total < _MAX_COMMIT:
            self.cut = self.cut or len(raw) > _MAX_LINE
            self._read += len(raw)
            self._total += len(raw)
            self._added(lineno, text.decode("utf-8", "replace"))
        else:
            self.cut = True

    def _note_firebase(self, lineno, text):
        if _FIREBASE.search(text):
            self._firebase_line = lineno
            while self._google and lineno - self._google[-1] <= _FIREBASE_NEAR:
                self._google.pop()

    def _context(self, lineno, text):
        """What an unchanged line says about the added ones near it."""
        self._note_firebase(lineno, text)
        start = _KEY_START.search(text)
        if start:
            self._open_key(lineno, start.group(1).strip())
        elif self._key and ("-----END" in text or "ENCRYPTED" in text):
            self._key = None
        elif self._key and self._key[1] == "OPENSSH" and _KEY_BODY.search(text):
            # Only the first line of the body says whether there is a passphrase.
            self._key = [self._key[0], "", _MAX_KEY_HEAD] if text.startswith(_OPENSSH_OPEN) else None

    def _added(self, lineno, text):
        self._note_firebase(lineno, text)
        if _HINT.search(text):
            for kind, pattern in _FORMATS:
                for m in pattern.finditer(text):
                    if _is_placeholder(m.group(1)):
                        continue
                    if kind == "Google API key":
                        if lineno - self._firebase_line > _FIREBASE_NEAR:
                            self._google.append(lineno)
                    else:
                        self._found(lineno, kind)
        start = _KEY_START.search(text)
        if start:
            self._open_key(lineno, start.group(1).strip())
            # The whole key on one line, as in a JSON file.
            text = start.group(2).replace("\\r", "").replace("\\n", "\n").lstrip("\n").split("\n")[0]
            if not text:
                return
        if not self._key:
            return
        line, kind, left = self._key
        body = _KEY_BODY.search(text)
        if "ENCRYPTED" in text or "-----END" in text and not body or left <= 0:
            self._key = None
        elif not body:
            self._key[2] -= 1
        else:
            self._key = None
            if (kind != "OPENSSH" or body.group().startswith(_OPENSSH_OPEN)) and not _is_placeholder(body.group()):
                self._found(line, "Private key")

    def _open_key(self, lineno, kind):
        made_up = kind == "ENCRYPTED" or _TEST_PATH.search(self._path)
        self._key = None if made_up else [lineno, kind, _MAX_KEY_HEAD]

    def _found(self, lineno, kind):
        found = self._found_at.get((self._commit, self._path, kind))
        if found:
            found["count"] += 1
        else:
            found = self._found_at[(self._commit, self._path, kind)] = {
                "commit": self._commit, "path": self._path, "line": lineno, "kind": kind, "count": 1}
            self.findings.append(found)


class WithKeyScan:
    """Stands in for the reader that gitutil._run_diff_bounded fills, and gives
    what arrives to `scan` as well; without a `keeper`, to the scan alone. A
    fault in the scan ends only the scan."""

    def __init__(self, keeper, scan):
        self._keeper = keeper
        self._scan = scan

    def feed(self, data):
        if self._keeper:
            self._keeper.feed(data)
        if self._scan:
            try:
                self._scan.feed(data)
            except Exception:
                self._scan = None

    def result(self):
        if self._scan:
            try:
                self._scan.close()
            except Exception:
                self._scan = None
        return self._keeper.result() if self._keeper else b""

    def __getattr__(self, name):
        # The counts the reader keeps; none without one.
        return getattr(self._keeper, name) if self._keeper else 0


_FIX = (
    "Take the key out of the commit and read it from the environment or a secret store; keep a file that "
    "holds keys in .gitignore. If the commit is not pushed, {undo} "
    "If it is pushed, or the key was shared in any other way, tell the user to replace the key: removing it "
    "from the code is not enough. Ignore this only if the value is clearly made up.")


_AMEND = "amend it so that the key is not in the history."
_REWRITE = ("take the key out of the commit that is named here, for example with a fixup commit and a rebase: "
            "a new commit, or an amend of the last one, leaves it in the history.")


def as_vulns(findings, last=None):
    """The findings in the shape the model reviews give theirs. `last` is the
    commit that an amend would change, as it would be given to start()."""
    vulns = []
    for f in findings[:MAX_FINDINGS]:
        more = f"; {f['count'] - 1} more in this file" if f["count"] > 1 else ""
        earlier = last is not None and f["commit"] != last  # or on another branch
        vulns.append({
            "filePath": f["path"],
            "category": "Hardcoded Secrets",
            "severity": "critical",
            "vulnerableCode": f"{f['kind']} on line {f['line']}{more}"
                              + (f", in commit {f['commit']}" if earlier else ""),
            "fix": _FIX.format(undo=_REWRITE if earlier else _AMEND),
        })
    rest = findings[MAX_FINDINGS:]
    if rest:
        files = list(dict.fromkeys(f["path"] for f in rest))
        commits = list(dict.fromkeys(f["commit"] for f in rest if last is not None and f["commit"] != last))
        vulns.append({
            "filePath": f"{len(files)} more files" if len(files) > 1 else files[0],
            "category": "Hardcoded Secrets",
            "severity": "critical",
            "vulnerableCode": f"{sum(f['count'] for f in rest)} more keys, in "
                              + ", ".join(files[:40]) + (" and others" if len(files) > 40 else "")
                              + (f"; some in commit {', '.join(commits)}" if commits else ""),
            "fix": _FIX.format(undo=_REWRITE) if commits else "As above.",
        })
    return vulns
