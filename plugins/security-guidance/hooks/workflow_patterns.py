# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""
When an edit of a GitHub Actions workflow needs the injection warning: text that
an outsider can set goes into a script, or an outsider's code is checked out by
a run that has secrets.

GitHub fills in `${{ ... }}` before the shell or JavaScript sees it, so there it
is code. As the value of `env:`, `if:`, a job name or an action's input it is
only text, and that is what the warning recommends.

A line whose place is not clear counts as a script.
"""
import re

_EXPRESSION = re.compile(r"\$\{\{((?:(?!\$\{\{|\}\})[\s\S]){1,1000})\}\}")

# What an outsider can set. Not here: workflow_dispatch inputs, github.ref_name,
# labels and releases, which need write access to the repository.
_UNTRUSTED = re.compile(r"""(?ix)
    (?<![\w.-]) github \s{0,5} (?:
        \.head_ref \b
      | \.event (?:
            \.(?:issue|pull_request|discussion) \.(?:title|body) \b
          | \.(?:comment|review|review_comment) \.body \b
          | \.pull_request \.head \.(?:ref|label) \b
          | \.pull_request \.head \.repo \.(?:default_branch|description|homepage) \b
          | \.workflow_run \.(?:head_branch|display_title|head_commit) \b
          | \.workflow_run \.head_repository \.(?:default_branch|description) \b
          | \.(?:commits|head_commit) \b [\w.*\[\]]{0,60} \.(?:message|email|name) \b
          | \.pages \b [\w.*\[\]]{0,60} \.page_name \b
          | \.changes \.(?:title|body) \b
          | \.client_payload \b
          # All of it, as in toJSON(github.event.issue).
          | (?: \.(?:issue|pull_request|discussion|comment|review|review_comment|commits|head_commit
                |workflow_run|changes) (?:\.head)? )? \s{0,5} (?:[,)]|$)
        )
      | \s{0,5} \)
    )""")

# An outsider's commit, branch or repository, for a checkout.
_OUTSIDE_CODE = re.compile(
    r"(?i)(?<![\w.-])github\.(?:head_ref\b|event\.(?:client_payload\b|workflow_run\.head_"
    r"|pull_request\.(?:head\.|number\b|merge_commit_sha\b)|issue\.number\b|number\b))")
# The triggers that give an outsider's change the repository's own secrets.
_PRIVILEGED_NAME = re.compile(r"\b(?:pull_request_target|workflow_run|issue_comment|repository_dispatch)\b")
_PRIVILEGED = re.compile(
    r"(?m)^(?:(?:on|'on'|\"on\")\s{0,5}:.{0,300}?|[ \t]*(?:- +)?)[\x22\x27]?\b"
    r"(?:pull_request_target|workflow_run|issue_comment|repository_dispatch)[\x22\x27]?(?=\s{0,20}(?:[:,\]}#]|$))")
# What an earlier step or job found out, often from the same text.
_FROM_A_STEP = re.compile(r"(?<![\w.-])(?:steps|needs)\.[\w-]{1,80}\.outputs\b")
_CHECKOUT_COMMAND = re.compile(r"(?i)\bgh pr checkout\b|\bgit (?:apply|am)\b|\bgit\b.{0,80}(?:\bpull/|head_?(?:ref|branch|sha)\b)")
_TRIGGERS = re.compile(r"(?m)^(?:on|'on'|\"on\")\s{0,5}:")

_KEY = re.compile(r"^([ \t]*(?:- +)*)([\w.-]{1,80}|'[^']{1,80}'|\"[^\"]{1,80}\")[ \t]{0,20}:(?=\s|$)")
_BLOCK = re.compile(r"^[ \t]*[|>][-+0-9]{0,2}[ \t]*(?:#.*)?$")
_SCRIPT_KEY = re.compile(r"(?i)^(?:run|shell|args|cmd|entrypoint|[\w.-]*(?:script|command)s?)$")
_CHECKOUT_KEY = re.compile(r"(?i)^(?:ref|repository)$")
_CHECKOUT_KEY_INSIDE = re.compile(r"(?:^|[\s{,])['\"]?(?:ref|repository)['\"]?\s{0,5}:(?=\s)")
_INDEX = re.compile(r"\[\s{0,3}['\"]([\w-]{1,80})['\"]\s{0,3}\]")
_NAME = re.compile(r"([\w-]{1,80})['\"]?\s{0,5}:(?=\s)")
_ENV_NAME = re.compile(r"(?<![\w.-])env\.([\w-]{1,80})")


def _one_spelling(text):
    """text with each expression on one line and written as github.event.x."""
    def respell(found):
        return re.sub(r"\s+", " ", re.sub(r"\s{0,20}\.\s{0,20}", ".", _INDEX.sub(r".\1", found.group())))
    return _EXPRESSION.sub(respell, text)


def _indent(line):
    return len(line) - len(line.lstrip(" \t"))


def _places(lines):
    """(line, key) for each line: the key whose value the line is, "" when that
    is not clear, "#" for a comment."""
    value = None         # the key whose value these lines go on with
    column = indent = 0  # where that key starts, and the first line of `run: |`
    env = None           # where an `env:` starts: the names in it are no keys
    for line in lines:
        if value is not None:
            if not line.strip():
                continue
            if indent is None and _indent(line) > column:
                indent = _indent(line)
            if _indent(line) >= (indent or column + 1):
                yield line, value
                continue
            value = None
        if line.lstrip().startswith("#"):
            yield line, "#"
            continue
        found = _KEY.match(line)
        if not found:
            yield line, ""
            continue
        key, column = found.group(2).strip("'\""), len(found.group(1))
        rest = line[found.end():].strip()
        if env is not None and column <= env:
            env = None
        if env is not None:
            yield line, "$" + key
            continue
        if key == "env" and not rest:
            env = column
        if rest[:1] in ("{", "[") and key != "env":
            key = ""  # it holds keys of its own
        if _BLOCK.match(rest):
            value, indent = key, None
        elif rest and rest[0] not in "#&!":
            value, indent = key, 0
        yield line, key


def risky_workflow(content):
    """Does this text of a workflow put an outsider's text or code to use?"""
    content = _one_spelling(content.lstrip("\ufeff"))
    lines = content.splitlines()
    places = list(_places(lines))

    def untrusted(expression):
        if _UNTRUSTED.search(expression):
            return True
        return any(name in carried for name in _ENV_NAME.findall(expression))

    # `TITLE: ${{ github.event.issue.title }}` is safe as "$TITLE" in the
    # script, but as `${{ env.TITLE }}` it is pasted in all the same.
    carried = set()
    for line, key in places:
        if key and not _SCRIPT_KEY.match(key) and any(_UNTRUSTED.search(e) for e in _EXPRESSION.findall(line)):
            carried.update(_NAME.findall(line) if key == "env" else [key.lstrip("$")])

    # Such a run has secrets and is started by outsiders, so there the less
    # certain signs count too.
    privileged = bool(_PRIVILEGED.search(content))
    checkout_is_safe = bool(_TRIGGERS.search(content)) and not privileged
    for line, key in places:
        if key == "#":
            continue
        expressions = _EXPRESSION.findall(line)
        if not key or _SCRIPT_KEY.match(key):
            if any(untrusted(e) for e in expressions):
                return True
            if privileged and (_CHECKOUT_COMMAND.search(line)
                               or any(_FROM_A_STEP.search(e) for e in expressions)
                               or "git " in line and any(_OUTSIDE_CODE.search(e) for e in expressions)):
                return True
        if _CHECKOUT_KEY.match(key) or not key and _CHECKOUT_KEY_INSIDE.search(line):
            if not checkout_is_safe and any(_OUTSIDE_CODE.search(e) for e in expressions):
                return True
            if privileged and any(_FROM_A_STEP.search(e) or _ENV_NAME.search(e) for e in expressions):
                return True
    return False


def risky_edit(new_text, read_file):
    """The same for an edit that put new_text into the file. A few lines don't
    show which key they belong to or what starts the workflow, so when they
    could matter, or when the edit only took lines out, the whole file decides."""
    new_text = _one_spelling(new_text)
    signs = (_UNTRUSTED, _OUTSIDE_CODE, _ENV_NAME, _FROM_A_STEP, _CHECKOUT_COMMAND, _PRIVILEGED_NAME)
    if new_text.strip() and not any(sign.search(new_text) for sign in signs):
        return False
    content = read_file()
    return risky_workflow(new_text if content is None else content)


def is_workflow(path):
    path = path.replace("\\", "/")
    return ".github/workflows/" in path and path.endswith((".yml", ".yaml"))
