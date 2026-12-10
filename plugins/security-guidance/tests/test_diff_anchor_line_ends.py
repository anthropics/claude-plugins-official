# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""A finding on an added line is in the diff, whatever that line holds.

str.splitlines() also breaks at a form feed, U+2028 and more. The rest of
such a line did not start with "+" and was lost, and a finding on it was
rated as not being in the diff.
"""
import pytest

import review_api

CODE = "subprocess.call(user_input, shell=True)"
ENDS = ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", " ", " ", "\r"]


def _anchor(diff):
    return review_api.tag_diff_anchor([{"vulnerableCode": CODE}], diff)[0]["_diff_anchor"]


def _diff(line, sign="+"):
    return "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1,2 @@\n import os\n%s%s\n" % (sign, line)


@pytest.mark.parametrize("end", ENDS, ids=ascii)
def test_code_after_the_character(end):
    assert _anchor(_diff("note = 1; %s%s" % (end, CODE))) == "in_diff"


@pytest.mark.parametrize("end", ENDS, ids=ascii)
def test_code_on_a_removed_line(end):
    assert _anchor(_diff("note = 1; %s%s" % (end, CODE), sign="-")) == "in_diff"


@pytest.mark.parametrize("line", [CODE, CODE + "\r"])
def test_plain_lines_as_before(line):
    assert _anchor(_diff(line)) == "in_diff"


def test_unchanged_line_is_still_off_the_diff():
    assert _anchor("@@ -1,2 +1,3 @@\n %s\n+x = 1\n" % CODE) == "off_diff"


@pytest.mark.parametrize("end", ENDS, ids=ascii)
def test_character_in_an_unchanged_line_adds_nothing(end):
    """What follows it is no added line, even when it starts with a plus."""
    assert _anchor("@@ -1,2 +1,3 @@\n a %s+%s\n+x = 1\n" % (end, CODE)) == "off_diff"
