# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A build that keeps failing is tried less and less often.

Each attempt deletes and writes the whole venv again, and attempts come at
every SessionStart and every 5 minutes from the tool hooks. A package index
that answers 403, or pip's own read timeout, used to repeat at that rate.
"""
import os
import subprocess
import sys
import time

import pytest

import ensure_agent_sdk as boot
from test_sdk_bootstrap_switches import SWITCHES

pytestmark = pytest.mark.skipif(sys.version_info < (3, 10),
                                reason="bootstrap stops before the install")

FORBIDDEN = b"ERROR: HTTP error 403 while getting https://index/claude_agent_sdk.whl"
READ_TIMEOUT = b"ReadTimeoutError: HTTPSConnectionPool: Read timed out."
NO_MATCH = b"ERROR: No matching distribution found for claude-agent-sdk"


class Builds:
    """Stands in for `python -m venv` and `pip install`. `fail` is what the
    stage named by `stage` raises, or None for a build that works."""

    def __init__(self, state):
        self.state, self.stage, self.fail, self.venvs, self.pips = state, "pip", None, 0, 0

    @property
    def marker(self):
        return self.state / "agent-sdk-venv.failed"

    def age(self, seconds, name="agent-sdk-venv.failed"):
        then = time.time() - seconds
        os.utime(self.state / name, (then, then))

    def run(self, cmd, **kwargs):
        cmd = [str(c) for c in cmd]
        stage = "venv" if cmd[1:3] == ["-m", "venv"] else "pip"
        if stage == "venv":
            self.venvs += 1
        else:
            self.pips += 1
        if self.fail is not None and (stage == self.stage or self.stage == "both"):
            raise self.fail(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")


def exits(stderr, rc=1):
    return lambda cmd: subprocess.CalledProcessError(rc, cmd, b"", stderr)


def times_out(cmd):
    return subprocess.TimeoutExpired(cmd, 1)


@pytest.fixture
def builds(tmp_path, monkeypatch):
    for name in SWITCHES + ("PYTHONPATH",):
        monkeypatch.delenv(name, raising=False)
    b = Builds(tmp_path / "state")
    monkeypatch.setenv("SECURITY_WARNINGS_STATE_DIR", str(b.state))
    monkeypatch.setattr(boot, "_sdk_on_syspath", lambda: False)
    monkeypatch.setattr(boot, "_near_git_repo", lambda: True)
    monkeypatch.setattr(boot, "_venv_was_emptied", False)
    monkeypatch.setattr(boot, "_skipped_for_pip_timeout", False)
    monkeypatch.setattr(boot, "_skipped_for_build_failed", False, raising=False)
    monkeypatch.setattr(boot.subprocess, "run", b.run)
    return b


CAUSES = {
    "forbidden": ("pip", exits(FORBIDDEN)),
    "read timeout": ("pip", exits(READ_TIMEOUT)),
    "no match": ("pip", exits(NO_MATCH)),
    "nothing said": ("pip", exits(b"")),
    "pip not found": ("pip", lambda cmd: FileNotFoundError(2, "gone")),
    "venv fails": ("venv", exits(b"Error: no space left on device")),
    "venv slow": ("venv", times_out),
    "venv and fallback fail": ("both", exits(b"ensurepip is not available")),
}


@pytest.mark.parametrize("cause", CAUSES)
def test_failed_build_is_not_repeated_at_once(builds, cause):
    builds.stage, builds.fail = CAUSES[cause]
    assert boot.main()[0] == boot.BUILD_FAILED
    assert builds.venvs == 1
    # The tool hooks start it again 5 minutes later; so does a new session.
    builds.age(301)
    assert boot.main() == (boot.SKIP_COOLDOWN, "", "")
    assert builds.venvs == 1


def test_first_failure_costs_ten_minutes(builds):
    builds.fail = exits(READ_TIMEOUT)
    boot.main()
    builds.age(599)
    assert boot.main()[0] == boot.SKIP_COOLDOWN
    builds.age(601)
    builds.fail = None
    assert boot.main()[0] == boot.BUILT


def test_wait_doubles_up_to_four_hours(builds):
    builds.fail = exits(FORBIDDEN)
    waits = []
    for _ in range(8):
        assert boot.main()[0] == boot.BUILD_FAILED
        waits.append(round(boot._failed_cooldown_remaining(builds.state) / 60))
        builds.age(waits[-1] * 60 + 1)
    assert waits == [10, 20, 40, 80, 160, 240, 240, 240]


def test_a_day_of_failures_is_few_builds(builds, monkeypatch):
    """The tool hooks start the bootstrap every 5 minutes; it was 288."""
    builds.fail = exits(FORBIDDEN)
    now = [time.time()]
    monkeypatch.setattr(boot.time, "time", lambda: now[0])
    for _ in range(288):
        before = builds.venvs
        boot.main()
        if builds.venvs != before:
            os.utime(builds.marker, (now[0], now[0]))
        now[0] += 300
    assert builds.venvs <= 10


def test_success_forgets_the_failures(builds):
    builds.fail = exits(FORBIDDEN)
    for _ in range(3):
        boot.main()
        builds.age(3 * 3600)
    builds.fail = None
    assert boot.main()[0] == boot.BUILT
    assert not builds.marker.exists()


def test_install_done_by_hand_is_used_and_forgets_the_failures(builds, monkeypatch):
    builds.fail = exits(FORBIDDEN)
    boot.main()
    monkeypatch.setattr(boot, "_target_sdk_importable", lambda state_dir: True)
    assert boot.main()[0] == boot.NOOP_TARGET
    assert not builds.marker.exists()


def test_old_failures_do_not_count(builds):
    builds.fail = exits(FORBIDDEN)
    for _ in range(4):
        boot.main()
        builds.age(5 * 3600)
    builds.age(25 * 3600)
    boot.main()
    assert builds.marker.read_text() == "1"


def test_marker_is_written_over_not_made_anew(builds):
    """On a full disk a new file would stay empty and read as one failure."""
    builds.fail = exits(FORBIDDEN)
    boot.main()
    inode = builds.marker.stat().st_ino
    for count in ("2", "3"):
        builds.age(5 * 3600)
        boot.main()
        assert builds.marker.read_text() == count
        assert builds.marker.stat().st_ino == inode
        assert time.time() - builds.marker.stat().st_mtime < 60


def test_deleting_the_marker_allows_a_build(builds):
    builds.fail = exits(FORBIDDEN)
    boot.main()
    builds.marker.unlink()
    assert boot.main()[0] == boot.BUILD_FAILED
    assert builds.venvs == 2


@pytest.mark.parametrize("fail, marker", [
    (times_out, "agent-sdk-venv.timeout"),
    (exits(b"", -9), "agent-sdk-venv.cooldown"),
])
def test_failures_with_their_own_cooldown_keep_it(builds, fail, marker):
    builds.fail = fail
    assert boot.main()[0] == boot.BUILD_FAILED
    assert (builds.state / marker).exists()
    assert not builds.marker.exists()


def test_skipping_does_not_stretch_the_wait(builds):
    builds.fail = exits(FORBIDDEN)
    boot.main()
    builds.age(500)
    before = builds.marker.stat().st_mtime
    boot.main()
    assert builds.marker.stat().st_mtime == before
    assert builds.marker.read_text() == "1"


@pytest.mark.parametrize("text", [b"", b"x", b"-4", b"\xff\xfe", b"9" * 4000])
def test_damaged_marker(builds, text):
    builds.state.mkdir()
    builds.marker.write_bytes(text)
    assert 0 < boot._failed_cooldown_remaining(builds.state) <= boot.BUILD_FAILED_COOLDOWN_MAX_SEC
    builds.age(boot.BUILD_FAILED_COOLDOWN_MAX_SEC + 1)
    assert boot.main()[0] == boot.BUILT


def test_marker_from_the_future_does_not_hold_the_build_off(builds):
    builds.fail = exits(FORBIDDEN)
    boot.main()
    builds.age(-400 * 24 * 3600)
    assert boot.main()[0] == boot.BUILD_FAILED
    assert abs(builds.marker.stat().st_mtime - time.time()) < 60


@pytest.mark.skipif(os.name == "nt", reason="needs links")
def test_marker_is_never_written_through_a_link(builds, tmp_path):
    other = tmp_path / "other"
    other.write_text("mine")
    builds.state.mkdir()
    os.symlink(other, builds.marker)
    builds.fail = exits(FORBIDDEN)
    assert boot.main()[0] == boot.BUILD_FAILED
    assert other.read_text() == "mine"
    assert not builds.marker.is_symlink()


def test_marker_that_cannot_be_written_breaks_nothing(builds):
    (builds.state / "agent-sdk-venv.failed").mkdir(parents=True)
    builds.fail = exits(FORBIDDEN)
    assert boot.main()[0] == boot.BUILD_FAILED


def test_counts(builds):
    builds.fail = exits(FORBIDDEN)
    outcome = boot.main()[0]
    assert boot._install_context_metrics(outcome, builds.state) == {"sdk_failures": 1}
    outcome = boot.main()[0]
    assert boot._install_context_metrics(outcome, builds.state) == {
        "sdk_failed_cooldown": 1, "sdk_failures": 1}


def test_reviews_off_leaves_the_count_alone(builds, monkeypatch):
    builds.fail = exits(FORBIDDEN)
    boot.main()
    monkeypatch.setenv("SECURITY_GUIDANCE_DISABLE", "1")
    assert boot.main()[0] == boot.SKIP_REVIEWS_OFF
    assert builds.marker.read_text() == "1"
