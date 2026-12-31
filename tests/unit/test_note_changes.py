"""What changed between two texts of a note (step 72e)."""

from __future__ import annotations

import random
import time

from rca.api.note_changes import changes_between

# Seconds of computing, with room for coverage and a slow machine; what these are about took minutes.
_AT_ONCE = 20


def said(before: str, after: str) -> list[tuple]:
    rows = changes_between(before, after)
    return [(row["what"], row["text"], *([row["was"]] if "was" in row else [])) for row in rows]


def test_a_changed_an_added_and_a_removed_line() -> None:
    before = "title\n\n- 17 of 20 on the striped tray\n- buy grease\n- last"
    after = "title\n\n- 15 of 20 on the striped tray\n- last\n- lake test on Friday"
    assert said(before, after) == [
        ("same", "title"),
        ("changed", "- 15 of 20 on the striped tray", "- 17 of 20 on the striped tray"),
        ("removed", "- buy grease"),
        ("same", "- last"),
        ("added", "- lake test on Friday"),
    ]


def test_a_line_that_only_moved_is_neither_added_nor_removed() -> None:
    rows = said("a one\nb two\nc three\nd four", "d four\na one\nb two\nc three")
    assert sorted(row[0] for row in rows) == ["moved", "same", "same", "same"]


def test_nothing_changed_and_empty_texts() -> None:
    assert said("a\n\nb", "a\nb\n") == [("same", "a"), ("same", "b")]
    assert said("", "a") == [("added", "a")]
    assert said("a", "") == [("removed", "a")]
    assert said("", "") == []
    assert said("a\na", "a") == [("same", "a"), ("removed", "a")]


def test_both_texts_can_be_told_from_the_rows() -> None:
    before, after = "a 1\nb 2\nc 3\nx y z\nb 2", "b 2\na 1!\nnew words\nc 3\nc 3"
    rows = changes_between(before, after)
    assert [row["text"] for row in rows if row["what"] != "removed"] == after.split("\n")
    was = [row.get("was", row["text"]) for row in rows if row["what"] != "added"]
    assert sorted(was) == sorted(before.split("\n"))


def test_a_long_note_does_not_take_long() -> None:
    lines = [f"- line {n} with some words of its own" for n in range(8000)]
    changed = [line + "!" if n % 3 == 0 else line for n, line in enumerate(lines)]
    started = time.thread_time()
    rows = changes_between("\n".join(lines), "\n".join(changed))
    assert time.thread_time() - started < _AT_ONCE
    assert len(rows) == 8000


def test_paragraphs_that_were_written_anew_are_compared_at_once() -> None:
    chance = random.Random(3)
    words = (
        "the of a and to in robot plant camera light arm speed sees holds small when with".split()
    )
    before, after = (
        "\n".join(" ".join(chance.choice(words) for _ in range(90)) for _ in range(400))
        for _ in range(2)
    )
    started = time.thread_time()
    rows = changes_between(before, after)
    assert time.thread_time() - started < _AT_ONCE
    assert [row["text"] for row in rows if row["what"] != "removed"] == after.split("\n")


def test_many_equal_lines_are_compared_at_once() -> None:
    started = time.thread_time()
    changes_between("first\n" + "- x\n" * 20_000 + "last", "1st\n" + "- x\n" * 20_001 + "end")
    assert time.thread_time() - started < _AT_ONCE


def test_a_change_after_many_removed_lines_and_in_words_without_spaces() -> None:
    gone = "\n".join(f"- quite another thing {n}" for n in range(25))
    assert said(f"{gone}\nspeed is 0.2 m/s", "speed is 0.3 m/s")[-1] == (
        "changed",
        "speed is 0.3 m/s",
        "speed is 0.2 m/s",
    )
    long = "机器人在温室里移动得很慢" * 10
    assert said(long, f"{long}了") == [("changed", f"{long}了", long)]
