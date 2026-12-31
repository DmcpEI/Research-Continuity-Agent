"""How a note is cut into pieces, and what is made of the answers of a model (step 72e)."""

from __future__ import annotations

import json
import random
import re
import time

import pytest

from rca.flows.note_help_flow import (
    MOST_MAIN,
    NoteHelpError,
    NoteLine,
    organise,
    pieces_of,
    read_lines,
    say_kind,
    sentences_of,
)
from rca.llm.client import ChatResponse, EchoLLMClient

NOTE = """# Arm notes

tues
- sensor 3 was dead
\t- cable, not the sensor
- speed stays at 0.2

thursday
- buy grease. Is it enough?
"""

# Seconds of computing, with room for coverage and a slow machine; what these are about took minutes.
_AT_ONCE = 20


class Model(EchoLLMClient):
    """Answers by what is asked for: `kinds`, `worth` and `places` are by a word of the line."""

    def __init__(self, kinds=None, worth=None, topics=("Arm",), places=None) -> None:
        self.kinds, self.worth = kinds or {}, worth or {}
        self.topics, self.places = list(topics), places or {}
        self.asked: list[str] = []

    def chat_json(self, messages, schema):
        self.asked.append(messages[-1].content)
        wanted = schema["properties"]
        if "topics" in wanted:
            return ChatResponse(text=json.dumps({"topics": self.topics}))
        allowed = wanted["1"]["enum"]
        answers = (
            self.kinds if "todo" in allowed else self.worth if "past" in allowed else self.places
        )
        lines = re.findall(r"^\[(\d+)\] (.*)", messages[-1].content, re.MULTILINE)
        given = {
            number: next((answers[word] for word in answers if word in line), allowed[-1])
            for number, line in lines
        }
        return ChatResponse(text=json.dumps(given))


def nothing(done, of) -> None:
    pass


def test_a_piece_is_a_point_with_the_points_under_it() -> None:
    assert [(piece.under, piece.text) for piece in pieces_of(NOTE)] == [
        ("tues", "- sensor 3 was dead\n\t- cable, not the sensor"),
        ("tues", "- speed stays at 0.2"),
        ("thursday", "- buy grease. Is it enough?"),
    ]


def test_a_sentence_knows_its_line_its_day_and_the_point_it_stands_under() -> None:
    assert [tuple(one)[:5] for one in sentences_of(pieces_of(NOTE))] == [
        (2, "tues", "", "", 0),  # it can be more than a day
        (3, "sensor 3 was dead", "tues", "", 0),
        (4, "cable, not the sensor", "tues", "sensor 3 was dead", 1),
        (5, "speed stays at 0.2", "tues", "", 0),
        (7, "thursday", "", "", 0),
        (8, "buy grease.", "thursday", "", 0),
        (8, "Is it enough?", "thursday", "", 0),
    ]


def test_headings_in_headings_a_table_code_and_a_broken_line_stay_whole() -> None:
    broken = "The camera hangs above the tray at a height of sixty centimetres and it\nis tilted."
    note = f"## Week 1\n### Monday\n{broken}\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\nx = 1\n\ny = 2\n```\n## Week 2\n"
    assert [(piece.under, piece.text) for piece in pieces_of(note)] == [
        ("Week 1, Monday", broken),
        ("Week 1, Monday", "| a | b |\n|---|---|\n| 1 | 2 |"),
        ("Week 1, Monday", "```\nx = 1\n\ny = 2\n```"),
        ("", "Week 2"),  # nothing under it: it is something the note says
    ]


def test_short_lines_without_signs_are_one_thought_each() -> None:
    note = "gpu nova chegou\ndriver 550 dá erro, com o 535 funciona\nficou decidido usar o 535\n"
    assert len(pieces_of(note)) == 3


def test_no_line_of_any_note_is_lost() -> None:
    parts = ["# T", "## H", "### Deep", "tues", "- a point.", "\t- under it", "  * two", "1. one"]
    parts += [
        "",
        "",
        "plain words",
        "Whole sentence. Another!",
        "| a | b |",
        "> said",
        "```",
        "é: ã?",
    ]
    parts += ["x" * 80, "goes on here", "    indented", "#hashtag", "10 março", "- [ ] box"]
    parts += ["---", "~~~", "````", "```pip x``` failed", "Learn C#", "    - deep", "2) two", "==="]
    chance = random.Random(72)
    for _ in range(3000):
        lines = [chance.choice(parts) for _ in range(chance.randint(1, 14))]
        lines = [f"{line} {n}" if line.strip("-`~=") else line for n, line in enumerate(lines)]
        note = "\n".join(lines)
        pieces = pieces_of(note)
        kept = "\n".join(piece.text for piece in pieces).split("\n")
        under = {head for piece in pieces for head in piece.under.split(", ")}
        for number, line in enumerate(lines):
            words = line.strip().lstrip("#").strip()
            is_there = line in kept or words in kept or words in under or line in under
            is_there = is_there or set(words) <= set("-=")  # a rule says nothing
            assert is_there or not words or number == 0, (line, note)
        said = [line for line in kept if any(letter.isalnum() for letter in line)]
        assert len(said) == len(set(said)), note  # none twice


def test_the_kinds_and_the_main_lines_are_the_words_of_the_note() -> None:
    model = Model(
        kinds={"cable": "result", "speed": "decision", "grease": "todo", "enough": "question"},
        worth={"speed": "main", "cable": "past", "grease": "detail"},
    )
    lines = read_lines(model, NOTE, nothing).lines
    assert [(line.text, line.kind, line.is_main) for line in lines] == [
        ("tues", None, False),
        ("sensor 3 was dead", None, False),
        ("cable, not the sensor", "result", False),  # no longer so
        ("speed stays at 0.2", "decision", True),
        ("thursday", None, False),
        ("buy grease.", "todo", True),  # the only to-do that holds, or none would be shown
        ("Is it enough?", "question", False),
    ]
    assert "  - cable" in model.asked[0]  # it sees what stands under what


def test_a_long_note_is_read_in_parts_and_has_few_main_lines() -> None:
    note = "\n".join(f"- result number {n}" for n in range(130))
    model = Model(kinds={"result": "result"}, worth={"5": "main"})
    told: list[tuple[int, int]] = []
    lines = read_lines(model, note, lambda done, of: told.append((done, of))).lines
    assert len(lines) == 130
    assert sum(line.is_main for line in lines) == MOST_MAIN
    assert all(done < of for done, of in told)
    assert [done for done, _ in told[:8]] == list(range(8))
    assert max(map(len, model.asked)) < 7000


def test_what_the_model_should_not_say_counts_as_nothing() -> None:
    class Odd(Model):
        def chat_json(self, messages, schema):
            return ChatResponse(text='{"1": "nonsense", "2": 5, "99": "result"}')

    assert {line.kind for line in read_lines(Odd(), NOTE, nothing).lines} == {None}

    class Cut(Model):
        def chat_json(self, messages, schema):
            return ChatResponse(text='{"1": "res')

    with pytest.raises(NoteHelpError, match="did not finish"):
        read_lines(Cut(), NOTE, nothing)
    with pytest.raises(NoteHelpError, match="nothing in this note"):
        read_lines(Model(), "# Title\n\n", nothing)


def test_what_the_user_says_of_a_line_counts() -> None:
    lines = [NoteLine(line=1, text="a", kind="result", is_main=True), NoteLine(line=2, text="b")]
    assert say_kind(lines, "a", None)
    assert (lines[0].kind, lines[0].is_main, lines[0].by_me) == (None, False, True)
    assert not say_kind(lines, "c", "todo")


def test_the_pieces_stand_under_topics_as_they_were_written() -> None:
    model = Model(
        topics=["Sensors", "Buying", "sensors"], places={"sensor": "Sensors", "buy": "Buying"}
    )
    assert organise(model, NOTE, nothing).text == (
        "## Sensors\n\n*tues*\n\n"
        "- sensor 3 was dead\n\t- cable, not the sensor\n\n"
        "## Buying\n\n*thursday*\n\n- buy grease. Is it enough?\n\n"
        "## Other\n\n*tues*\n\n- speed stays at 0.2\n"
    )


def test_too_little_and_no_topic_are_said() -> None:
    with pytest.raises(NoteHelpError, match="too little"):
        organise(Model(), "- one", nothing)
    with pytest.raises(NoteHelpError, match="no topics"):
        organise(Model(topics=[" ", "other"]), NOTE, nothing)
    with pytest.raises(NoteHelpError, match="nothing under a topic"):
        organise(Model(topics=["Boats"]), NOTE, nothing)


def cut(note: str) -> list[tuple[str, str]]:
    return [(piece.under, piece.text) for piece in pieces_of(note)]


@pytest.mark.parametrize(
    "whole",
    [
        "| run | acc |\n|---|---|\n| b | 87 |",
        "> they said\n> it holds",
        "The camera hangs above the tray at a height of sixty centimetres and it\nis tilted",
    ],
)
def test_the_last_line_before_a_list_is_not_torn_out(whole) -> None:
    assert cut(f"{whole}\n\n- next") == [("", whole), ("", "- next")]


def test_a_rule_is_no_heading_but_makes_one_of_the_line_above_it() -> None:
    assert cut("Mon\n- b\n\n---\n\n- c") == [("Mon", "- b"), ("Mon", "- c")]
    assert cut("Week 1\n======\n\nplain.\n\n- a") == [("Week 1", "plain."), ("Week 1", "- a")]


@pytest.mark.parametrize(
    "code",
    [
        "````\n```\nx\n```\n````",
        "```\n```python\nx\n```",
        "```\n~~~\nx\n```",
        "- ```\n  x\n  ```",
    ],
)
def test_code_ends_where_markdown_ends_it(code) -> None:
    assert cut(f"{code}\n\nafter") == [("", code), ("", "after")]
    assert [one.text for one in sentences_of(pieces_of(f"{code}\n\nafter"))] == ["after"]


def test_code_on_a_line_opens_nothing_and_open_code_is_closed() -> None:
    assert len(cut("```pip install x``` failed.\n\n- a\n- b")) == 3
    # It could stand before other pieces, which would then be code too.
    assert cut("- a\n\n```\nx = 1") == [("", "- a"), ("", "```\nx = 1\n```")]


def test_what_is_indented_stays_with_its_point() -> None:
    note = "- a\n\n  more of it\n\n      code\n\n  - under\n- b"
    assert cut(note) == [("", note[:-4]), ("", "- b")]
    assert [(one.line, one.text) for one in sentences_of(pieces_of(note))] == [
        (0, "a"),
        (2, "more of it"),
        (4, "code"),
        (6, "under"),
        (7, "b"),
    ]
    assert cut("  - a\n  - b") == [("", "  - a"), ("", "  - b")]


def test_the_words_of_a_heading_are_kept_and_a_first_line_too() -> None:
    assert [under for under, _ in cut("## Learn C#\n- a\n## Closed ##\n- b")] == [
        "Learn C#",
        "Closed",
    ]
    assert cut("Speed stays at 0.2\n\nAnother thing")[0] == ("", "Speed stays at 0.2")


def test_a_sentence_says_where_on_its_line_it_starts() -> None:
    lines = read_lines(Model(), "x.\n- It works well. It works", nothing).lines
    assert [(line.line, line.at, line.text) for line in lines][1:] == [
        (1, 2, "It works well."),
        (1, 17, "It works"),
    ]


def test_only_lines_that_follow_each_other_are_one_sentence() -> None:
    long = "The camera hangs above the tray at a height of sixty centimetres and it"
    texts = [one.text for one in sentences_of(pieces_of(f"{long}\n    ```\n    x\n    ```\nis so"))]
    assert texts == [long, "is so"]


@pytest.mark.parametrize(
    "note",
    [
        "# a" + " " * 200_000 + "b",
        "## a" + " #" * 100_000 + "b",
        "a\n" * 100_000,
        "- a\n" + "  - b\n" * 100_000,
        "```\n" + "x\n" * 100_000,
        "- " * 100_000 + "x",
        "word. " * 40_000,
    ],
    ids=["spaces", "signs", "lines", "one piece", "code", "rule", "sentences"],
)
def test_a_huge_note_is_cut_at_once(note) -> None:
    started = time.thread_time()
    sentences_of(pieces_of(note))
    assert time.thread_time() - started < _AT_ONCE


def test_numbers_of_points_stay_what_they_were() -> None:
    note = "1. alpha\n2. beta\n3. gamma\n4. gamma too"
    model = Model(topics=["A", "B"], places={"beta": "B", "a": "A"})
    # Another sign starts another list; in one list the browser would count 1, 2, 3.
    assert organise(model, note, nothing).text == (
        "## A\n\n1. alpha\n3) gamma\n4) gamma too\n\n## B\n\n2. beta\n"
    )


def test_a_point_that_stood_further_in_is_not_put_under_another() -> None:
    model = Model(topics=["A"], places={"x": "A"})
    note = "- x one\n\n## H\n  - x two\n    - x three"
    assert "\n- x two\n  - x three\n" in organise(model, note, nothing).text


@pytest.mark.parametrize("topics", ["Sensors", 5, None, [5, {}]])
def test_topics_that_are_no_list_of_words_are_no_topics(topics) -> None:
    model = Model()
    model.topics = topics
    with pytest.raises(NoteHelpError, match="no topics"):
        organise(model, NOTE, nothing)


def test_a_line_that_was_none_and_that_the_user_gives_a_kind_is_a_main_one() -> None:
    lines = [NoteLine(line=1, text="a"), NoteLine(line=2, text="b", kind="todo")]
    say_kind(lines, "a", "decision")
    say_kind(lines, "b", "result")
    assert [line.is_main for line in lines] == [True, False]


def test_the_end_of_a_paragraph_is_no_heading_of_the_list_under_it() -> None:
    note = "gpu nova chegou\nficou decidido usar o 535\n\n- comprar cabo"
    assert cut(note) == [
        ("", "gpu nova chegou"),
        ("", "ficou decidido usar o 535"),
        ("", "- comprar cabo"),
    ]


def test_a_line_over_a_list_is_read_too() -> None:
    model = Model(kinds={"Speed": "decision"})
    lines = read_lines(model, "Speed stays at 0.2\n\n- a one\n- b one", nothing).lines
    assert [(line.line, line.text, line.under, line.kind) for line in lines] == [
        (0, "Speed stays at 0.2", "", "decision"),
        (2, "a one", "Speed stays at 0.2", None),
        (3, "b one", "Speed stays at 0.2", None),
    ]


def test_what_stands_before_a_note_for_other_programs_is_left_out() -> None:
    note = "---\ntitle: X\ntags: thesis\n---\n\nThe driver is 535.\n"
    assert cut(note) == [("", "The driver is 535.")]
    assert cut("---\nplain\n\n- a") == [("plain", "- a")]  # not closed: a rule


def test_a_table_without_signs_at_its_sides_stays_whole() -> None:
    table = "run | acc\n--- | ---\na | 91\nb | 87"
    assert cut(f"{table}\n\n- next") == [("", table), ("", "- next")]


def test_points_with_another_sign_are_not_put_in_one_list() -> None:
    model = Model(topics=["A", "B"], places={"plain": "B", "o": "A"})
    text = organise(model, "- one\n\nplain.\n\n• two\n• four", nothing).text
    assert "- one\n\n• two\n• four\n" in text


def test_a_rule_ends_what_stands_before_it() -> None:
    assert cut("- a\n\n---\n\n  - b") == [("", "- a"), ("", "  - b")]
    assert cut("#arm #thesis\n===\n\nplain.") == [("#arm #thesis", "plain.")]


def test_where_a_sentence_starts_is_counted_as_a_browser_does() -> None:
    lines = read_lines(Model(), "- 😀😀 No. No.", nothing).lines
    assert [line.at for line in lines] == [2, 11]
