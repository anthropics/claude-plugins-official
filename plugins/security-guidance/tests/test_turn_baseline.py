# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A message sent while a turn is running comes with that turn's prompt id and
takes a baseline of its own. The turn's Stop review still starts where the turn
began. If the turn is interrupted, the review of the message's turn does."""
import json

import pytest

import diffstate
from conftest import edit_payload, git, make_repo, run_hook, stop_payload, ups_payload


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo", {"app.py": "x = 1\n"})


@pytest.fixture
def session(repo, hook_env, stub_api):
    """Runs the session's hooks. stop() returns what the review was sent."""
    class Session:
        def prompt(self, prompt_id, cwd=repo, transcript=None):
            payload = ups_payload(cwd)
            path = repo.parent / "transcript.jsonl"
            if isinstance(transcript, list):
                transcript = "".join(json.dumps(row) + "\n" for row in transcript)
            if transcript is not None:
                path.write_text(transcript)
            payload["transcript_path"] = str(path)
            if prompt_id:
                payload["prompt_id"] = prompt_id
            assert run_hook(payload, hook_env)[0] == 0

        def edited(self):
            assert run_hook(edit_payload(repo, repo / "app.py"), hook_env)[0] == 0

        def stop(self, prompt_id, cwd=repo):
            payload = stop_payload(cwd)
            if prompt_id:
                payload["prompt_id"] = prompt_id
            stub_api.bodies.clear()
            run_hook(payload, hook_env)
            return "\n".join(stub_api.bodies)

    return Session()


def diffstate_file(env):
    from pathlib import Path
    (path,) = Path(env["SECURITY_WARNINGS_STATE_DIR"]).glob("security_warnings_state_*.json")
    return path


def write(repo, mark, name="app.py"):
    with open(repo / name, "a") as f:
        f.write(f"{mark} = 1\n")


def test_a_message_during_a_turn_leaves_that_turn_its_baseline(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p1")
    write(repo, "MARK_B")
    sent = session.stop("p1")
    assert "+MARK_A" in sent and "+MARK_B" in sent


def test_several_messages_keep_the_first_baseline(session, repo):
    session.prompt("p1")
    for mark in ("MARK_A", "MARK_B", "MARK_C"):
        write(repo, mark)
        session.prompt("p1")
    sent = session.stop("p1")
    assert all("+" + mark in sent for mark in ("MARK_A", "MARK_B", "MARK_C"))


@pytest.mark.parametrize("kind", ["new file", "commit"])
def test_files_and_commits_from_before_the_message(session, repo, kind):
    session.prompt("p1")
    write(repo, "MARK_A", "new.py" if kind == "new file" else "app.py")
    if kind == "commit":
        git(repo, "commit", "-qam", "change")
    session.prompt("p1")
    assert "+MARK_A" in session.stop("p1")


def test_an_edit_before_the_message(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.edited()
    session.prompt("p1")
    write(repo, "MARK_B")
    sent = session.stop("p1")
    assert "+MARK_A" in sent and "+MARK_B" in sent


def test_a_message_after_a_move_to_another_checkout(session, tmp_path):
    other = make_repo(tmp_path / "other", {"app.py": "x = 1\n"})
    session.prompt("p1")
    write(other, "MARK_A")
    git(other, "commit", "-qam", "change")
    write(other, "MARK_B", "new.py")
    session.prompt("p1", other)
    sent = session.stop("p1", other)
    assert "+MARK_A" in sent and "+MARK_B" in sent


def test_the_message_s_turn_starts_from_the_message(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p1")
    assert "+MARK_A" in session.stop("p1")
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_B" in sent and "+MARK_A" not in sent


def test_the_next_turn_starts_from_its_own_prompt(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p1")
    assert "+MARK_A" in session.stop("p1")
    write(repo, "MARK_USER")
    session.prompt("p2")
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_B" in sent and "+MARK_A" not in sent and "+MARK_USER" not in sent


def row(prompt_id, content):
    return {"type": "user", "promptId": prompt_id, "message": {"role": "user", "content": content}}


RESULT = [{"type": "tool_result", "tool_use_id": "t", "content": "done"}]


@pytest.mark.parametrize("rows, running", [
    ([row("p2", "go on"), row("p2", RESULT)], True),
    ([row("p2", "go on"), row("p2", RESULT), row("p2", "x" * 5000)], True),
    ([row("p2", RESULT), row("p2", "x" * (1 << 20))], False),
    ([row("p1", "x" * (1 << 20)), row("p2", RESULT)], True),
    ([row("p1", RESULT), row("p2", "go on")], False),
    ([row("p1", [{**RESULT[0], "content": "p2"}])], False),
    ([row("p1", RESULT), row("p2", 'about p2: "tool_result"')], False),
    ([row("p2", [{"type": "text", "text": "tool_result"}])], False),
    ([row("p2", "go on"), {**row("p2", RESULT), "toolDenialKind": "user-rejected"}], False),
    ([], False),
])
def test_a_message_during_a_queued_message_s_turn(session, repo, rows, running):
    """That turn has a new prompt id and no prompt hook of its own."""
    session.prompt("p1")
    session.prompt("p1")
    session.stop("p1")
    write(repo, "MARK_A")
    session.prompt("p2", transcript=rows)
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_B" in sent and ("+MARK_A" in sent) is running


def test_the_transcript_counts_only_after_a_message(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p2", transcript=[row("p2", RESULT)])
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_B" in sent and "+MARK_A" not in sent


def test_an_ordinary_turn_ends_that(session, repo):
    session.prompt("p1")
    session.prompt("p1")
    session.stop("p1")
    session.prompt("p2")
    session.stop("p2")
    write(repo, "MARK_A")
    session.prompt("p3", transcript=[row("p3", RESULT)])
    write(repo, "MARK_B")
    sent = session.stop("p3")
    assert "+MARK_B" in sent and "+MARK_A" not in sent


def test_messages_in_one_queued_turn_after_another(session, repo):
    session.prompt("p1")
    session.prompt("p1")
    session.stop("p1")
    session.prompt("p2", transcript=[row("p2", RESULT)])
    session.stop("p2")
    write(repo, "MARK_A")
    session.prompt("p3", transcript=[row("p3", RESULT)])
    assert "+MARK_A" in session.stop("p3")


def test_a_message_whose_hook_ends_after_the_turn(session, repo):
    session.prompt("p1")
    session.stop("p1")
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p2", transcript=[row("p2", RESULT)])
    assert "+MARK_A" in session.stop("p2")


@pytest.mark.parametrize("text", [
    '{"promptId": "p2", "tool_result"', '["p2", "tool_result"]', None,
    '{"promptId": "p2", "tool_result": ' + "[" * 200_000,
], ids=["cut", "list", "none", "deep"])
def test_a_transcript_that_cannot_be_read(session, repo, text):
    session.prompt("p1")
    session.prompt("p1")
    session.stop("p1")
    write(repo, "MARK_A")
    session.prompt("p2", transcript=text)
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_B" in sent and "+MARK_A" not in sent


@pytest.mark.parametrize("next_id", ["p1", "p2"])
def test_a_turn_that_ended_is_not_reviewed_again(session, repo, next_id):
    """A prompt hook with the id of a turn whose Stop review has begun."""
    session.prompt("p1")
    write(repo, "MARK_A")
    assert "+MARK_A" in session.stop("p1")
    session.prompt("p1", transcript=[row("p1", RESULT)])
    write(repo, "MARK_B")
    sent = session.stop(next_id)
    assert "+MARK_B" in sent and "+MARK_A" not in sent


def test_the_message_s_turn_after_an_interrupt_covers_both(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p1")
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_A" in sent and "+MARK_B" in sent


def test_a_new_prompt_after_an_interrupt_starts_anew(session, repo):
    session.prompt("p1")
    write(repo, "MARK_A")
    session.prompt("p1")
    session.prompt("p2")
    write(repo, "MARK_B")
    sent = session.stop("p2")
    assert "+MARK_B" in sent and "+MARK_A" not in sent


def test_without_a_prompt_id_the_newest_baseline_counts(session, repo):
    session.prompt(None)
    write(repo, "MARK_A")
    session.prompt(None)
    write(repo, "MARK_B")
    sent = session.stop(None)
    assert "+MARK_B" in sent and "+MARK_A" not in sent


def test_a_late_stop_of_the_turn_before(session, repo):
    session.prompt("p0")
    session.prompt("p1")
    session.stop("p0")
    write(repo, "MARK_A")
    session.prompt("p1")
    assert "+MARK_A" in session.stop("p1")


@pytest.mark.parametrize("value", ["HEAD", "main", "abc123", 7])
def test_a_baseline_put_aside_holds_only_object_ids(value):
    state = {"turn_baseline": {"baseline_sha": value, "head_at_capture": value}}
    taken = diffstate._take_turn_baseline(state, "p1")
    assert (taken["baseline_sha"], taken["head_at_capture"]) == (None, None)
    assert "turn_baseline" not in state


def test_stop_takes_it_in_the_save_it_makes_anyway(session, hook_env, monkeypatch):
    session.prompt("p1")
    session.prompt("p1")
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", hook_env["SECURITY_WARNINGS_STATE_DIR"])
    data = json.loads(diffstate_file(hook_env).read_text())
    saves = []
    monkeypatch.setattr(diffstate, "with_locked_state",
                        lambda _id, callback: saves.append(1) or callback(data))
    snap = diffstate.consume_stop_state("s", prompt_id="p1")
    assert len(saves) == 1
    assert snap["baseline_sha"] and "turn_baseline" not in data and data["turn_over"] == "p1"
