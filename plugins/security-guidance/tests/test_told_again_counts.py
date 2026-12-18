# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""How often a commit or push review repeats a finding is counted, and nothing else."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))

import pytest  # noqa: E402

import llm  # noqa: E402

REPO = "/repo"
CODE = "cursor.execute(query + name)"


def told(code=CODE, path="app.py", repo=REPO):
    return {"filePath": path, "marks": llm.told_marks({"vulnerableCode": code}), "repo": repo}


def counts(*previous, path="app.py", code=CODE, anchor="off_diff"):
    v = [{"filePath": path, "category": "Injection", "vulnerableCode": code, "_diff_anchor": anchor}]
    return llm._repeats(v, REPO, list(previous))


def test_a_repeat_off_the_diff():
    assert counts(told()) == 1_01_01
    assert counts(told(), code=f"    {CODE}\n    return cursor") == 1_01_01


def test_a_repeat_on_a_changed_line():
    assert counts(told(), anchor="in_diff") == 1_00


@pytest.mark.parametrize("path, code", [
    ("./app.py", CODE), (os.path.join(REPO, "app.py"), CODE), ("app.py", f"+    {CODE}\n+    return cursor")])
def test_the_same_place_written_another_way(path, code):
    assert counts(told(), path=path, code=code) == 1_01_01


def test_what_is_no_repeat():
    for c in (counts(told(), code="database.raw(expression)"), counts(told(), path="other.py"),
              counts(told(repo="/other")), counts(told(), code="name"), counts()):
        assert c == 1_00_00
    assert counts(anchor="in_diff") == 0


def test_several_findings():
    v = [{"filePath": "app.py", "vulnerableCode": c, "_diff_anchor": a}
         for c, a in ((CODE, "off_diff"), (CODE, "in_diff"), ("other(thing_here)", "off_diff"))]
    assert llm._repeats(v, REPO, [told()]) == 2_02_01
    assert llm._repeats(v[:1] * 150, REPO, [told()]) == 99_99_99


def test_without_a_finding_nothing_is_sent():
    assert llm._repeats([], REPO, [told()]) is None and llm._repeats([None], REPO, []) is None
    assert llm._repeats([told()], REPO, [told()]) is None  # not held against the diff


def test_a_short_quote_tells_nothing():
    assert counts(told("x = 1\n}"), code="x = 1\n}") == 1_00_00
    assert counts(told(f"rows = {CODE}")) == counts(told(), code=f"rows = {CODE};") == 1_01_01


@pytest.mark.parametrize("code", ["dangerouslySetInnerHTML", "pickle.loads", "return untrusted_value"])
def test_a_few_long_words_are_enough(code):
    assert counts(told(code), code=code) == 1_01_01


def note(state, *codes, repo=REPO, path="a.py"):
    """Tells findings that quote `codes`. Gives the number kept."""
    import security_reminder_hook as hook
    hook._note_told(state, [{"filePath": path, "category": "c", "vulnerableCode": c} for c in codes], repo)
    return len(state["told_marks"])


def test_each_quote_is_kept_once_and_the_last_told_is_last():
    one, two = "first_sink(value)", "second_sink(value)"
    state = {}
    assert note(state, one, f"{one}\n{two}", two) == 3
    assert note(state, one) == 3
    assert state["told_marks"][-1]["marks"] == llm.told_marks({"vulnerableCode": one})
    assert "previous_findings" not in state


def test_only_the_last_ones_are_kept():
    state = {}
    for n in range(150):
        note(state, f"run_query({n})")
    assert len(state["told_marks"]) == 100
    assert state["told_marks"][-1]["marks"] == llm.told_marks({"vulnerableCode": "run_query(149)"})


def test_the_code_itself_is_not_kept():
    state = {}
    assert note(state, "password = 'hunter2-Sup3r'\n" + "\n".join(f"line_number_{n} = call()" for n in range(200))) == 1
    assert "hunter2" not in json.dumps(state) and "line_number" not in json.dumps(state)
    assert len(state["told_marks"][0]["marks"]) == 100


def test_a_long_quote_from_a_line_earlier():
    code = "\n".join(f"value_{n} = request.args.get('p{n}')" for n in range(40))
    state = {}
    note(state, code, path="app.py")
    assert counts(*state["told_marks"], code=f"def handler(request):\n{code}") == 1_01_01


def test_an_answer_of_another_shape_is_no_error():
    assert note({}, None, "", 5, ["a long enough item"]) == 1
    assert counts(told(None), code=None) == 1_00_00


def test_state_of_another_shape_is_no_error():
    for kept in ("x", [None, "y", {"marks": 5}, {"marks": [["x"]]}]):
        assert note({"told_marks": kept}, CODE) == 1


def test_reading_them_saves_nothing(tmp_path, monkeypatch):
    import security_reminder_hook as hook
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(tmp_path))
    hook._remember_findings("told-read", [{"filePath": "a.py", "category": "c", "vulnerableCode": CODE}],
                            [{"filePath": "a.py", "vulnerableCode": CODE}], REPO)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    assert hook._told_marks("told-read")
    assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before


from test_second_look_diff import contents, prompts  # noqa: E402,F401
from test_reviewer_tools import sdk  # noqa: E402,F401


DIFF = [("a.py", f"@@ -1,1 +1,2 @@\n {CODE}\n+unrelated_value = compute_total()\n")]


@pytest.fixture
def old_fault(prompts, sdk, monkeypatch):  # noqa: F811
    """The first look reports code the diff does not touch."""
    module = sys.modules["claude_agent_sdk"]
    answer = module.query

    async def query(prompt, options):
        async for msg in answer(prompt, options):
            for f in msg.structured_output.get("findings") or []:
                f["vulnerableCode"] = CODE
            yield msg
    monkeypatch.setattr(module, "query", query)


def review(sdk, prompts, tmp_path, *previous):  # noqa: F811
    prompts.clear()
    sdk.clear()  # its first answer is the finding
    return llm.agentic_review(str(tmp_path), DIFF, ["a.py"], list(previous)), prompts[-1]


def test_the_review_is_the_same_whatever_was_told(old_fault, prompts, sdk, tmp_path):  # noqa: F811
    (guidance, vulns, plain), prompt = review(sdk, prompts, tmp_path)
    (guidance2, vulns2, metrics), prompt2 = review(
        sdk, prompts, tmp_path, told(path="a.py", repo=str(tmp_path)))
    assert (guidance, vulns, prompt) == (guidance2, vulns2, prompt2)
    assert (plain["repeats"], metrics["repeats"]) == (1_00_00, 1_01_01)


def git(repo, *args):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=repo, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout + done.stderr


@pytest.fixture
def rows(tmp_path, monkeypatch, capsys):
    """Runs a commit or push hook whose reviewer answers with `CODE`, and gives its row."""
    import security_reminder_hook as hook
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text(CODE + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "first")
    git(tmp_path, "init", "-q", "--bare", "origin.git")
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(repo, "push", "-q", "-u", "origin", "main")
    finding = {"filePath": "app.py", "category": "Injection", "vulnerableCode": CODE, "severity": "high",
               "explanation": "x", "exploitScenario": "x", "recommendation": "x"}

    def review(*a):
        return "guidance", [{**finding, "_diff_anchor": "off_diff"}], {"agentic": True, "candidates": 1, "survived": 1}
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(llm, "_agentic_review", review)
    monkeypatch.setattr(llm, "HAS_API_CREDENTIALS", True)
    monkeypatch.setattr(hook, "_agentic_commit_review_enabled", lambda: True)
    monkeypatch.setattr(hook, "_TAIL_METRICS", {})
    # Not the time since pytest loaded the hook: late in a run, the fallback would start at once and could win.
    monkeypatch.setattr(hook, "_hook_spent_s", lambda: 0.0)

    def run(handler, command, output):
        capsys.readouterr()
        with pytest.raises(SystemExit):
            handler({"session_id": "s1", "cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command},
                     "tool_response": {"stdout": output, "stderr": "", "interrupted": False}})
        return json.loads(capsys.readouterr().out.splitlines()[0])["metrics"]

    def commit():
        with open(repo / "app.py", "a") as f:
            f.write("unrelated_value = compute_total()\n")
        return run(hook.handle_commit_review_posttooluse, "git commit -am more", git(repo, "commit", "-am", "more"))

    def push():
        with open(repo / "app.py", "a") as f:
            f.write("another_value = compute_total()\n")
        git(repo, "commit", "-qam", "unseen")
        return run(hook.handle_push_sweep_posttooluse, "git push", git(repo, "push"))
    return commit, push


def test_the_hooks_count(rows):
    commit, push = rows
    first, second, pushed = commit(), commit(), push()
    assert (first["repeats"], second["repeats"], pushed["repeats"]) == (1_00_00, 1_01_01, 1_01_01)
    assert second["commit_review"] and pushed["push_sweep"]
    # Each in the place of a key that it implies, or that another key does.
    assert not {"race_winner", "push_sweep_on"} & {*first, *second, *pushed}
