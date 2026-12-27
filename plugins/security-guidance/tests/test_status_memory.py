# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""`git status` and `git ls-files --others` are read as they arrive: a work
tree with millions of untracked files does not put their listing in memory."""
import os
import random
import shutil
import subprocess
import sys
import time
import tracemalloc
import types

import pytest

from conftest import git, make_repo, metrics_of, run_hook, stop_payload, ups_payload, write_cli

import diffstate
import gitutil

SRC = "import os\nos.system(input())\n"
N_LISTED = 100_000
PADDING = "x" * 80


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo")


def _fake_git(tmp_path, monkeypatch, listing=b"", end=""):
    """`git status` and `git ls-files --others` print `listing` and then run
    `end`; every other command goes to the real git."""
    data = tmp_path / "listing"
    data.write_bytes(listing)
    real = shutil.which("git")
    shim = write_cli(tmp_path, "fake-git", (
        "import shutil, subprocess, sys, time\n"
        "if 'status' in sys.argv or '--others' in sys.argv:\n"
        f"    with open({str(data)!r}, 'rb') as f:\n"
        "        shutil.copyfileobj(f, sys.stdout.buffer)\n"
        "    sys.stdout.flush()\n"
        f"    {end or 'pass'}\n"
        "else:\n"
        f"    sys.exit(subprocess.call([{real!r}, *sys.argv[1:]]))\n"))
    cmd = [str(shim), *gitutil.GIT_CMD[1:]]
    monkeypatch.setattr(gitutil, "GIT_CMD", cmd)
    monkeypatch.setattr(diffstate, "GIT_CMD", cmd)


def _listed(prefix=""):
    return "".join(f"{prefix}listed/{PADDING}{i:07d}.py\0" for i in range(N_LISTED)).encode()


def _peak(call):
    tracemalloc.start()
    try:
        result = call()
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _compute(repo, max_paths, snapshot=None, since_ns=None, baseline=None):
    paths, _base, root, _untracked, metrics = diffstate.compute_v2_review_set(
        str(repo), baseline, None, snapshot, since_ns=since_ns, max_paths=max_paths)
    return sorted(os.path.relpath(p, root) for p in paths), metrics


class TestPeakMemory:
    def test_status_when_every_file_was_there_before(self, tmp_path, repo, monkeypatch):
        listing = _listed("?? ")
        _fake_git(tmp_path, monkeypatch, listing)
        real_stat = os.stat
        old = types.SimpleNamespace(st_mtime_ns=0, st_ctime_ns=0)

        def stat(path, *args, **kwargs):
            return old if PADDING in str(path) else real_stat(path, *args, **kwargs)

        monkeypatch.setattr(os, "stat", stat)
        (review, metrics), peak = _peak(
            lambda: _compute(repo, 1000, since_ns=time.time_ns()))
        assert review == []
        assert metrics["preexisting_untracked_excluded"] == N_LISTED
        assert peak < len(listing) // 4, (peak, len(listing))

    def test_status_when_every_file_is_new(self, tmp_path, repo, monkeypatch):
        listing = _listed("?? ")
        _fake_git(tmp_path, monkeypatch, listing)
        (review, _), peak = _peak(lambda: _compute(repo, 1000))
        assert len(review) > 1000
        assert peak < len(listing) // 4, (peak, len(listing))

    def test_untracked_snapshot(self, tmp_path, repo, monkeypatch):
        listing = _listed()
        _fake_git(tmp_path, monkeypatch, listing)
        snap, peak = _peak(lambda: diffstate._list_untracked(str(repo)))
        assert len(snap) == diffstate.UNTRACKED_BASELINE_CAP + 1
        assert diffstate.UNTRACKED_CAPPED_AT_KEY in snap
        assert peak < len(listing) // 4, (peak, len(listing))


def _chunked(monkeypatch, data, rng):
    """git prints `data`, which arrives cut at random places."""
    def run(cmd, timeout, feed, **kwargs):
        pos = 0
        while pos < len(data):
            n = rng.choice([1, 2, 3, 7, 64, 500])
            feed(data[pos:pos + n])
            pos += n
        return subprocess.CompletedProcess(cmd, 0, None, b"")

    monkeypatch.setattr(gitutil, "_run_streamed", run)
    monkeypatch.setattr(diffstate, "_run_streamed", run)


def _random_listing(rng):
    names = [b"a.py", b"dir/b c.js", "café/é%d.py".encode(), "日本.go".encode(),
             b"nested/", b"bad\xff\xc3.py", b"id_rsa", b"settings.py", b"",
             b"bad\xfe\xc3.py"]
    out = []
    for i in range(rng.randrange(0, 40)):
        name = rng.choice(names).replace(b"%d", str(i).encode())
        xy = rng.choice([b"??", b"??", b" M", b"A ", b"R ", b"C ", b"RM"])
        out.append(xy + b" " + name if rng.randrange(10) else b"")
        if b"R" in xy or b"C" in xy:
            out.append(rng.choice(names))
    data = b"".join(r + b"\0" for r in out)
    return data[:-1] if rng.randrange(4) == 0 else data


def _split_status(data):
    """What reading the whole listing at once gives."""
    tracked, untracked, renames = set(), set(), []
    entries = data.decode("utf-8", errors="replace").split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        xy, path = e[:2], e[3:]
        if not e:
            pass
        elif xy == "??":
            if not path.endswith("/"):
                untracked.add(path)
        else:
            tracked.add(path)
            if "R" in xy or "C" in xy:
                i += 1
                # An origin cut off by the end of the output is not a name.
                if i < len(entries) and entries[i]:
                    renames.append((entries[i], path))
        i += 1
    return (tracked, untracked), renames


@pytest.mark.parametrize("seed", range(60))
def test_status_reads_as_when_split_whole(repo, monkeypatch, seed):
    rng = random.Random(seed)
    data = _random_listing(rng)
    want, want_renames = _split_status(data)
    renames = []
    monkeypatch.setattr(gitutil, "_note_rename", lambda old, new: renames.append((old, new)))
    _chunked(monkeypatch, data, rng)
    assert gitutil._git_status_porcelain(str(repo)) == want
    assert [r for r in renames if r[0]] == want_renames


@pytest.mark.parametrize("seed", range(30))
def test_snapshot_reads_as_when_split_whole(repo, monkeypatch, seed):
    rng = random.Random(seed)
    data = _random_listing(rng)
    cap = rng.choice([1, 5, 2000])
    monkeypatch.setattr(diffstate, "UNTRACKED_BASELINE_CAP", cap)
    want = []
    for p in data.decode("utf-8", errors="replace").split("\0"):
        if p and p not in want and len(want) < cap:
            want.append(p)
    _chunked(monkeypatch, data, rng)
    snap = diffstate._list_untracked(str(repo))
    assert snap.pop(diffstate.UNTRACKED_CAPPED_AT_KEY, None) is None or len(want) == cap
    assert list(snap) == want


def test_snapshot_cap_counts_names_that_decode_alike_once(repo, monkeypatch):
    monkeypatch.setattr(diffstate, "UNTRACKED_BASELINE_CAP", 3)
    _chunked(monkeypatch, b"a\xfe.py\0a\xff.py\0b.py\0c.py\0d.py\0", random.Random(0))
    snap = diffstate._list_untracked(str(repo))
    assert diffstate.UNTRACKED_CAPPED_AT_KEY in snap and len(snap) == 3 + 1


def test_pruning_is_amortised(repo, monkeypatch):
    # 90 files stay, just under the limit, then 1000 are dropped.
    data = b"".join(b"?? keep%d.py\0" % i for i in range(90))
    data += b"".join(b"?? gone%d.py\0" % i for i in range(1000))
    _chunked(monkeypatch, data, random.Random(0))
    calls = []
    gitutil._git_status_porcelain(
        str(repo), lambda p: calls.append(p) or p.startswith("gone"), 100)
    assert len(calls) < 3 * 1090


def test_tracked_entries_are_read_after_the_set_is_full(repo, monkeypatch):
    data = b"".join(b"?? n%d.py\0" % i for i in range(20)) + b" M app.py\0R  new.py\0id_rsa\0"
    renames = []
    monkeypatch.setattr(gitutil, "_note_rename", lambda old, new: renames.append((old, new)))
    _chunked(monkeypatch, data, random.Random(0))
    tracked, untracked = gitutil._git_status_porcelain(str(repo), lambda p: False, 3)
    assert tracked == {"app.py", "new.py"}
    assert len(untracked) == 4
    assert renames == [("id_rsa", "new.py")]


@pytest.mark.parametrize("how", ["snapshot", "since", "both"])
def test_new_file_among_many_old_ones_is_reviewed(repo, monkeypatch, how):
    monkeypatch.setattr(diffstate, "_CAPPED_BASELINE_SLACK_NS", 20_000_000)
    for i in range(30):
        (repo / f"old_{i:02d}.py").write_text(SRC)
    time.sleep(0.1)
    snap = diffstate._list_untracked(str(repo)) if how != "since" else None
    since_ns = time.time_ns() if how != "snapshot" else None
    time.sleep(0.1)
    (repo / "zz_new.py").write_text(SRC)
    review, metrics = _compute(repo, 5, snap, since_ns)
    assert review == ["zz_new.py"]
    assert metrics["preexisting_untracked_excluded"] == 30


def test_dropped_unread_files_are_still_counted(repo):
    head = git(repo, "rev-parse", "HEAD").strip()
    for name in [f"a_{i:02d}.png" for i in range(30)] + ["zz_new.py"]:
        (repo / name).write_text(SRC)
    review, metrics = _compute(repo, 5, baseline=head)
    assert "zz_new.py" in review and len(review) < 31
    assert metrics["dirty_now_count"] == metrics["changed_since_count"] == 31
    assert metrics["review_set_count"] == 31


def _stop(repo, hook_env, names):
    env = {**hook_env, "MAX_REVIEW_SET_PATHS": "5"}
    run_hook(ups_payload(repo), env)
    for name in names:
        (repo / name).write_text(SRC)
    return metrics_of(run_hook(stop_payload(repo), env)[1])


def test_stop_hook_skips_more_new_files_than_the_limit(repo, hook_env, stub_api):
    m = _stop(repo, hook_env, [f"new_{i:02d}.py" for i in range(30)])
    assert m["skip_reason"] == 8, m
    # The listing was cut short: not all 30 files were held.
    assert m["review_set_count"] < 30, m
    assert stub_api.calls == []


def test_stop_hook_reviews_the_source_file_among_unread_ones(repo, hook_env, stub_api):
    m = _stop(repo, hook_env, [f"a_{i:02d}.png" for i in range(30)] + ["zz_new.py"])
    assert m["files_reviewed"] == 1, m


def test_stop_hook_with_only_unread_new_files(repo, hook_env, stub_api):
    m = _stop(repo, hook_env, [f"a_{i:02d}.png" for i in range(12)])
    assert m["skip_reason"] == 7 and m["review_set_count"] == 12, m
    assert stub_api.calls == []


@pytest.mark.parametrize("hangs", [False, True])
def test_slow_pruning_does_not_count_against_git_time(tmp_path, repo, monkeypatch, hangs):
    listing = b"".join(b"?? n%d.py\0" % i for i in range(50))
    # Either git hangs after its output, or it closes it and exits only a
    # little after the pruning is done.
    end = "time.sleep(30)" if hangs else "__import__('os').close(1); time.sleep(6)"
    _fake_git(tmp_path, monkeypatch, listing, end)
    real = gitutil._run_streamed
    monkeypatch.setattr(gitutil, "_run_streamed",
                        lambda cmd, timeout, feed, **kw: real(cmd, 3, feed, **kw))

    def drop(path):
        time.sleep(0.1)  # 5 s in all, past the 3 s limit
        return True

    start = time.monotonic()
    got = gitutil._git_status_porcelain(str(repo), drop, 1)
    assert got == ((None, None) if hangs else (set(), set()))
    assert time.monotonic() - start < 20


@pytest.mark.parametrize("end", ["sys.exit(1)", "time.sleep(30)"])
def test_git_that_fails_or_hangs(tmp_path, repo, monkeypatch, end):
    _fake_git(tmp_path, monkeypatch, b"?? a.py\0", end)
    real = gitutil._run_streamed

    def soon(cmd, timeout, feed, **kwargs):
        return real(cmd, 2, feed, **kwargs)

    monkeypatch.setattr(gitutil, "_run_streamed", soon)
    monkeypatch.setattr(diffstate, "_run_streamed", soon)
    before = dict(gitutil._diff_read)
    assert gitutil._git_status_porcelain(str(repo)) == (None, None)
    assert diffstate._list_untracked(str(repo)) == {}
    assert gitutil._diff_read == before


def test_a_diff_that_times_out_is_still_counted(monkeypatch):
    monkeypatch.setattr(gitutil, "_diff_read",
                        {"bytes": 0, "cut_files": 0, "cut_bytes": 0, "timeouts": 0})
    code = "import sys, time; sys.stdout.write('x' * 500); sys.stdout.flush(); time.sleep(30)"
    with pytest.raises(subprocess.TimeoutExpired):
        gitutil._run_diff_bounded([sys.executable, "-c", code], 2)
    assert gitutil._diff_read["bytes"] > 0 and gitutil._diff_read["timeouts"] == 1
