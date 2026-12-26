"""Which week and topic a passage of a note is of (step 66b)."""

import pytest

from rca.extractors.note_sections import heading_path, note_sections, period_starts

PLAIN = """PIC2
Week 1
Work
What to do
Notes

Week 2
Work

* Chose the Alpha dataset
   * Output example:

What to do
* Read about grippers
* Is Beta possible?
   * YES

Notes
Dissertation
Week 1
Work

* Gave up on Alpha

Robot experiments:

* The egg box opens
"""


def path_of(text: str, words: str) -> str:
    return " › ".join(heading_path(text, note_sections(text), text.index(words)))


def test_plain_lines_over_lists_are_the_weeks_and_topics_of_a_note() -> None:
    assert path_of(PLAIN, "* Chose the Alpha") == "PIC2 › Week 2 › Work"
    assert path_of(PLAIN, "* Is Beta") == "PIC2 › Week 2 › What to do"
    assert path_of(PLAIN, "* Gave up") == "Dissertation › Week 1 › Work"
    assert path_of(PLAIN, "* The egg box") == "Dissertation › Week 1 › Robot experiments"
    # "Notes", left empty before the next part, is no part of its own.
    assert not any(s.heading == "Notes" and s.level < 9 for s in note_sections(PLAIN))


def test_a_passage_that_opens_with_a_week_is_of_the_week_not_of_its_first_topic() -> None:
    assert path_of(PLAIN, "PIC2") == "PIC2 › Week 1"
    assert path_of(PLAIN, "Dissertation") == "Dissertation › Week 1"


def test_a_week_starts_with_the_part_above_it() -> None:
    starts = period_starts(PLAIN, note_sections(PLAIN))
    lines = [PLAIN[start:].split("\n", 1)[0] for start in starts]
    assert lines == ["PIC2", "Week 2", "Dissertation"]


def test_markdown_headings_keep_their_levels() -> None:
    text = "# Log\n\n## Week 1\nCut foam.\n### Tests\nIt held.\n## 2026-03-04 ##\nGlue.\n"
    assert path_of(text, "It held") == "Log › Week 1 › Tests"
    assert path_of(text, "Glue") == "Log › 2026-03-04"
    starts = period_starts(text, note_sections(text))
    assert [text[start:].split("\n", 1)[0] for start in starts] == ["# Log", "## 2026-03-04 ##"]


@pytest.mark.parametrize(
    "line",
    ["Week 7-8", "Weeks 7–8", "week 3 (short)", "Semana 4", "Day 12", "2026-03-04", "04/03/2026"]
    + ["4 March 2026", "March 4, 2026", "3 de março", "**Week 5**", "Week 5:"],
)
def test_lines_that_are_a_time(line) -> None:
    text = f"Alpha\n{line}\n* one\nBeta\n* two\n"
    assert period_starts(text, note_sections(text)) == [0]


@pytest.mark.parametrize(
    "text",
    [
        "The gripper is slow.\n* one",  # a sentence
        "* Short item\n* Another item",
        "    Indented words\n* one",
        "```\nWeek 1\nWork\n```\nplain words here",
        "Attendees: User A, User B\n\n* one",
        "See https://example.org\n* one",
        "small words\n* one",
        "Week 3 went well and we finished everything on time.\n* one",
        "",
        "\n\n",
    ],
)
def test_lines_that_are_no_heading(text) -> None:
    assert note_sections(text) == []


def test_a_long_note_is_read_in_linear_time() -> None:
    text = "Week 1\nWork\n* a\n" * 20_000
    sections = note_sections(text)
    assert len(sections) == 40_000
    assert len(period_starts(text, sections)) == 20_000
