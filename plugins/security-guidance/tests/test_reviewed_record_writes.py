# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0
"""Several reviews that end at once each keep their rows in sg-reviewed-shas."""
import hashlib
import os
import re
import subprocess
import sys

import pytest

HOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")
sys.path.insert(0, HOOKS)
import diffstate  # noqa: E402

ROW = re.compile(rb"[0-9a-f]{40}\t\d+\t\d+\t\d+")


def _sha(n):
    return hashlib.sha1(str(n).encode()).hexdigest()


@pytest.fixture
def record(tmp_path, monkeypatch):
    monkeypatch.setattr(diffstate, "_git_dir", lambda root: str(tmp_path))
    return tmp_path / "sg-reviewed-shas"


_WRITER = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import diffstate, hashlib\n"
    "diffstate._git_dir = lambda root: sys.argv[2]\n"
    "diffstate._REVIEWED_SHAS_CAP = 100000\n"
    "print('ready', flush=True)\n"
    "sys.stdin.readline()\n"
    "for n in range(150):\n"
    "    diffstate._append_reviewed_shas('', [hashlib.sha1(f'{sys.argv[3]}.{n}'.encode()).hexdigest()])\n"
)


def test_writers_at_once_lose_no_row(tmp_path, record):
    writers = [subprocess.Popen([sys.executable, "-c", _WRITER, HOOKS, str(tmp_path), str(w)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
               for w in range(3)]
    for w in writers:
        assert w.stdout.readline().strip() == "ready"
    for w in writers:
        w.stdin.write("\n")
        w.stdin.flush()
    for w in writers:
        w.communicate(timeout=120)
        assert w.returncode == 0
    lines = record.read_bytes().splitlines()
    assert [ln for ln in lines if not ROW.fullmatch(ln)] == []
    assert {ln[:40].decode() for ln in lines} == {_sha(f"{w}.{n}") for w in range(3) for n in range(150)}


def test_the_record_is_capped_and_keeps_the_newest(record):
    # As a Windows release before this one left it: past the cap, CR LF.
    record.write_bytes(b"".join(f"{_sha(n)}\t1\t1\t0\r\n".encode() for n in range(1332)))
    diffstate._append_reviewed_shas("", [_sha("new")], vulns_found=2)
    lines = record.read_bytes().splitlines()
    assert len(lines) == diffstate._REVIEWED_SHAS_CAP
    assert lines[-1].startswith(_sha("new").encode()) and lines[-1].endswith(b"\t2")
    assert _sha(1331) in diffstate._load_reviewed_shas("")


def test_a_sha_recorded_again_has_one_row(record):
    for _ in range(2):
        diffstate._append_reviewed_shas("", [_sha("a"), _sha("b")])
    lines = record.read_bytes().splitlines()
    assert len(lines) == 2 and all(ln.endswith(b"\t0") for ln in lines)


@pytest.mark.parametrize("counts", [(3, 0), (0, 3), (1, 3, 0), (3, 1)])
def test_a_row_keeps_the_findings_of_an_earlier_review(record, counts):
    """A push review records again the commits that a commit review has (#7350)."""
    for found in counts:
        diffstate._append_reviewed_shas("", [_sha("a")], vulns_found=found)
        diffstate._append_reviewed_shas("", [_sha("b")])
    rows = [ln.split(b"\t") for ln in record.read_bytes().splitlines()]
    assert {r[0].decode(): int(r[3]) for r in rows} == {_sha("a"): 3, _sha("b"): 0}
    assert len(rows) == 2


def test_rows_in_another_form_do_not_break_the_count(record):
    sha = _sha("a").encode()
    record.write_bytes(sha + b"\t1\t1\t2\n" + sha + b"\t1\t1\tx\n" + sha + b"\t1\n"
                       + b"\t\t\t9\n" + sha + b"\n")
    diffstate._append_reviewed_shas("", [_sha("a")])
    rows = record.read_bytes().splitlines()
    assert len(rows) == 1 and rows[0].split(b"\t")[0] == sha and rows[0].endswith(b"\t2")


@pytest.fixture
def at_the_cut(record, monkeypatch):
    """Runs its callable when the record is about to be written over."""
    real, then = diffstate._open_own_file, []

    def look(path, flags, mode=0o666):
        fd = real(path, flags, mode)
        if flags & os.O_RDWR and not flags & os.O_CREAT:
            then[0]()
        return fd

    monkeypatch.setattr(diffstate, "_open_own_file", look)
    return then


def test_rows_before_stay_readable_while_it_is_cut_back(record, at_the_cut):
    seen = []
    at_the_cut.append(lambda: seen.append(len(record.read_bytes().splitlines())))
    diffstate._append_reviewed_shas("", [_sha(n) for n in range(500)])
    diffstate._append_reviewed_shas("", [_sha("new")])
    assert seen == [501]
    assert len(record.read_bytes().splitlines()) == 500


def test_another_file_of_the_name_is_left_as_it_is(record, tmp_path):
    record.write_bytes(f"{_sha(1)}\t1\t1\t0\n".encode() * 3)
    other = tmp_path / "other"
    other.write_bytes(b"x" * 500)
    with diffstate._open_record(str(record)) as f:
        diffstate._cut_reviewed_shas(str(other), f)
        assert other.read_bytes() == b"x" * 500
        diffstate._cut_reviewed_shas(str(record), f)
    assert len(record.read_bytes().splitlines()) == 1


def test_a_row_added_without_the_lock_meanwhile_is_kept(record, at_the_cut):
    def another():
        with open(record, "ab") as f:
            f.write(f"{_sha('other')}\t1\t1\t0\n".encode())

    at_the_cut.append(another)
    diffstate._append_reviewed_shas("", [_sha(n) for n in range(500)])
    diffstate._append_reviewed_shas("", [_sha("new")])
    assert {_sha("new"), _sha("other"), _sha(499)} <= diffstate._load_reviewed_shas("")
    at_the_cut[0] = lambda: None
    diffstate._append_reviewed_shas("", [_sha("newer")])
    assert len(record.read_bytes().splitlines()) == 500
    assert {_sha("new"), _sha("other"), _sha("newer")} <= diffstate._load_reviewed_shas("")


def test_the_row_stays_when_the_record_cannot_be_cut(record, at_the_cut):
    def refused():
        raise PermissionError("in use")

    at_the_cut.append(refused)
    diffstate._append_reviewed_shas("", [_sha(n) for n in range(500)])
    diffstate._append_reviewed_shas("", [_sha("new")])
    assert _sha("new") in diffstate._load_reviewed_shas("")


def test_one_refused_open_costs_no_row(record, monkeypatch):
    real, refused = diffstate._open_own_file, []

    def once(*a, **k):
        if not refused:
            refused.append(1)
            raise PermissionError("in use")
        return real(*a, **k)

    monkeypatch.setattr(diffstate, "_open_own_file", once)
    diffstate._append_reviewed_shas("", [_sha("a")])
    assert refused and diffstate._load_reviewed_shas("") == {_sha("a")}


def test_a_torn_last_line_takes_no_row_with_it(record):
    record.write_bytes(f"{_sha('a')}\t1\t1\t0\n".encode() + _sha("torn")[:17].encode())
    diffstate._append_reviewed_shas("", [_sha("b")])
    assert diffstate._load_reviewed_shas("") == {_sha("a"), _sha("b")}


def test_where_nothing_can_be_locked_rows_are_still_added(record, monkeypatch):
    def no_locks(fd, exclusive):
        raise OSError("no locks here")

    monkeypatch.setattr(diffstate, "_flock_nb", no_locks)
    for n in range(3):
        diffstate._append_reviewed_shas("", [_sha(n)])
    assert diffstate._load_reviewed_shas("") == {_sha(n) for n in range(3)}
