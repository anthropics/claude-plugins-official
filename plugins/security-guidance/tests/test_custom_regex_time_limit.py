# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""Custom rule regexes run with a time limit, so a slow rule cannot hold a hook."""
import subprocess
import time

import pytest

import extensibility
import security_reminder_hook as hook

SLOW = "(a+){2,}$"
SLOW_TEXT = "a" * 40 + "!"


def _rule(name, regex):
    return {"ruleName": "user:" + name, "reminder": name, "regex": regex, "_source": "t"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(extensibility, "_regex_seconds_left", 30.0)
    monkeypatch.setattr(extensibility, "_regex_start_left", 10.0)
    monkeypatch.setattr(extensibility, "_stopped_regexes", set())
    monkeypatch.setattr(extensibility, "slowest_regex", 0.0)
    monkeypatch.setattr(hook, "SECURITY_PATTERNS", [
        {"ruleName": "builtin", "reminder": "builtin", "substrings": ["danger"]}])


def _short_limit(monkeypatch, seconds=3.0):
    monkeypatch.setattr(extensibility, "_regex_seconds_left", seconds)


def _check(monkeypatch, rules, content):
    monkeypatch.setattr(extensibility, "_user_patterns", rules)
    return [name for name, _ in hook.check_patterns("a.py", content)]


def test_found_and_not_found(monkeypatch):
    rules = [_rule("yes", r"needle\d"), _rule("no", "absent")]
    assert _check(monkeypatch, rules, "x needle1") == ["user:yes"]


def test_non_ascii_content_is_searched(monkeypatch):
    assert _check(monkeypatch, [_rule("r", "é+z")], "caféz \udc80") == ["user:r"]


def test_order_stays_built_in_then_custom_as_listed(monkeypatch):
    substring = {"ruleName": "user:sub", "reminder": "sub", "substrings": ["needle"], "_source": "t"}
    rules = [_rule("first", "needle"), substring, _rule("third", "needle")]
    assert _check(monkeypatch, rules, "danger needle") == [
        "builtin", "user:first", "user:sub", "user:third"]


def test_slow_rule_is_stopped_and_the_others_still_run(monkeypatch):
    _short_limit(monkeypatch)
    rules = [_rule("before", "a!"), _rule("slow", SLOW), _rule("after", "a!")]
    started = time.perf_counter()
    got = _check(monkeypatch, rules, "danger " + SLOW_TEXT)
    assert time.perf_counter() - started < 8
    assert got == ["builtin", "user:before", "user:after"]
    assert extensibility.slowest_regex >= 1.0


def test_stopped_rule_is_not_tried_again(monkeypatch):
    _short_limit(monkeypatch)
    rules = [_rule("slow", SLOW), _rule("other", "a")]
    assert _check(monkeypatch, rules, SLOW_TEXT) == ["user:other"]
    monkeypatch.setattr(extensibility, "_regex_seconds_left", 30.0)
    started = time.perf_counter()
    assert _check(monkeypatch, rules, SLOW_TEXT) == ["user:other"]
    assert time.perf_counter() - started < 5


def test_nothing_runs_when_the_time_is_gone(monkeypatch):
    _short_limit(monkeypatch, 0)
    assert _check(monkeypatch, [_rule("r", "a")], "a") == []


def test_load_starts_a_new_allowance(monkeypatch, tmp_path):
    monkeypatch.setattr(extensibility, "_regex_seconds_left", 0)
    monkeypatch.setattr(extensibility, "_stopped_regexes", {"x"})
    monkeypatch.setattr(extensibility, "_load_guidance", lambda cwd: "")
    monkeypatch.setattr(extensibility, "_load_user_patterns", lambda cwd: [])
    monkeypatch.setattr(extensibility, "_guidance_block", "")
    monkeypatch.setattr(extensibility, "_user_patterns", [])
    monkeypatch.setattr(extensibility, "_refused_regexes", 0)
    extensibility.load_for_session(str(tmp_path))
    assert extensibility._regex_seconds_left == extensibility.REGEX_TIME_LIMIT_S
    assert not extensibility._stopped_regexes


def test_no_child_without_a_custom_regex(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("started a child")
    monkeypatch.setattr(subprocess, "run", boom)
    assert _check(monkeypatch, [], "danger") == ["builtin"]
    # A rule the path filter turns away needs no search either.
    rule = dict(_rule("r", "x"), path_filter=lambda p: False)
    assert _check(monkeypatch, [rule], "x") == []


def test_worker_that_cannot_start_falls_back(monkeypatch):
    def fail(*a, **k):
        raise OSError("no")
    monkeypatch.setattr(subprocess, "run", fail)
    assert _check(monkeypatch, [_rule("r", "x")], "x") == ["user:r"]


def test_worker_that_fails_falls_back(monkeypatch):
    monkeypatch.setattr(extensibility, "_REGEX_WORKER", "import sys; sys.exit(1)")
    assert _check(monkeypatch, [_rule("r", "x")], "x") == ["user:r"]


def _starts(monkeypatch, *seconds, then=None):
    """Delay the first starts of the worker by `seconds`, then do `then`."""
    real, waits = subprocess.run, list(seconds)

    def run(cmd, **kwargs):
        if waits:
            cmd = [*cmd[:-1], f"import time; time.sleep({waits.pop(0)})\n" + cmd[-1]]
        elif then is not None:
            return then(cmd, **kwargs)
        return real(cmd, **kwargs)
    monkeypatch.setattr(subprocess, "run", run)


def test_slow_start_drops_no_rule(monkeypatch):
    _short_limit(monkeypatch)
    _starts(monkeypatch, 2.5)
    rules = [_rule("a", "needle"), _rule("b", "absent"), _rule("c", "needle")]
    assert _check(monkeypatch, rules, "needle") == ["user:a", "user:c"]
    assert not extensibility._stopped_regexes
    assert extensibility.slowest_regex < 1
    # Nor does it use up the time of the searches.
    assert extensibility._regex_seconds_left > 2.5


def test_start_without_end_is_given_up_and_blames_no_rule(monkeypatch):
    monkeypatch.setattr(extensibility, "_regex_start_left", 0.2)
    _short_limit(monkeypatch, 1.0)
    _starts(monkeypatch, 30)
    started = time.perf_counter()
    assert _check(monkeypatch, [_rule("a", "needle"), _rule("b", "needle")], "needle") == []
    assert time.perf_counter() - started < 5
    assert not extensibility._stopped_regexes
    assert extensibility.slowest_regex == 0


def test_all_starts_of_a_hook_run_share_one_limit(monkeypatch):
    """An edit checks several texts, and each stuck regex costs a child."""
    monkeypatch.setattr(extensibility, "_regex_start_left", 1.5)
    _starts(monkeypatch, *[0.6] * 20)
    started = time.perf_counter()
    for _ in range(10):
        _check(monkeypatch, [_rule("a", "needle")], "needle")
    assert time.perf_counter() - started < 6
    assert extensibility._regex_start_left <= 0


def test_late_start_blames_no_rule(monkeypatch):
    """Ready just before the end of the wait, so cut off during a search."""
    out = b"ready\n1 0.001\n"

    def cut_off(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output=out)
    monkeypatch.setattr(subprocess, "run", cut_off)
    assert _check(monkeypatch, [_rule("a", "x"), _rule("b", "x")], "x") == ["user:a"]
    assert not extensibility._stopped_regexes


def _cannot_start(cmd, **kwargs):
    raise OSError("no")


def _exits_at_once(cmd, **kwargs):
    return subprocess.CompletedProcess(cmd, 1, b"", b"")


@pytest.mark.parametrize("then", [_cannot_start, _exits_at_once])
def test_second_worker_that_fails_searches_only_what_is_left(monkeypatch, then):
    _short_limit(monkeypatch)
    _starts(monkeypatch, 0, then=then)
    rules = [_rule("before", "a!"), _rule("slow", SLOW), _rule("after", "a!")]
    started = time.perf_counter()
    assert _check(monkeypatch, rules, SLOW_TEXT) == ["user:before", "user:after"]
    assert time.perf_counter() - started < 8
