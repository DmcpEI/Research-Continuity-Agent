"""Which week and topic a passage of a note is of (step 66b)."""

import pytest

from rca.extractors.note_sections import heading_paths, note_sections, period_starts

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
    return " › ".join(next(heading_paths(text, note_sections(text), [text.index(words)])))


def test_plain_lines_over_lists_are_the_weeks_and_topics_of_a_note() -> None:
    assert path_of(PLAIN, "* Chose the Alpha") == "PIC2 › Week 2 › Work"
    assert path_of(PLAIN, "* Is Beta") == "PIC2 › Week 2 › What to do"
    assert path_of(PLAIN, "* Gave up") == "Dissertation › Week 1 › Work"
    assert path_of(PLAIN, "* The egg box") == "Dissertation › Week 1 › Robot experiments"
    # "Notes", left empty before the next part, is no part of its own.
    assert not any(s.heading == "Notes" and s.level < 11 for s in note_sections(PLAIN))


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
    + ["4 March 2026", "March 4, 2026", "3 de março", "**Week 5**", "Week 5:"]
    + ["Week 3 (10.03 - 16.03)", "Week #4", "Monday, 3 March", "2 set 2026", "**Week 1:** read on"]
    + ["Week 4: Writing the related work chapter of the dissertation"],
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


@pytest.mark.parametrize(
    "line",
    ["Decision 1", "Setup 2", "Set 2", "Marker 4", "3 decisions", "5 out of 9 boxes failed"]
    + ["Mayor 5", "Weekly 3"],
)
def test_lines_that_only_start_like_a_time(line) -> None:
    text = f"Alpha\n{line}\n* one\n"
    assert period_starts(text, note_sections(text)) == []


@pytest.mark.parametrize("day", ["Day {}", "2026-03-0{}", "{} March"])
def test_a_day_is_part_of_its_week(day) -> None:
    text = "".join(
        f"Week {week}\nSetup\n{day.format(1)}\n* a{week}\n{day.format(2)}\n* b{week}\n"
        for week in (2, 3)
    )
    assert path_of(text, "* a3") == f"Week 3 › {day.format(1)}"
    assert path_of(text, "* b3") == path_of(text, f"{day.format(2)}\n* b3")
    assert path_of(text, "* b3") == f"Week 3 › {day.format(2)}"


def test_a_week_is_not_cut_from_its_first_day() -> None:
    text = "Week 3\nDay 1\n* a\nDay 2\n* b\n"
    starts = period_starts(text, note_sections(text))
    assert [text[start:].split("\n", 1)[0] for start in starts] == ["Week 3", "Day 2"]
    assert path_of(text, "Week 3") == "Week 3 › Day 1"


def test_a_topic_over_a_day_does_not_take_the_place_of_the_week() -> None:
    text = "Thesis\nWeek 3\nRobot tests\nDay 1\n* a\n"
    assert path_of(text, "* a") == "Thesis › Week 3 › Day 1"
    # In a note without weeks, it is what the days are part of.
    assert path_of("Robot tests\nDay 1\n* a\n", "* a") == "Robot tests › Day 1"


def test_a_markdown_heading_that_starts_with_a_time_is_one_whatever_follows() -> None:
    text = (
        "## Week 3\nFoam.\n## Week 4: we wrote. It was long, and we fixed the camera too!\nGlue.\n"
    )
    assert len(period_starts(text, note_sections(text))) == 2


def test_code_that_ends_on_its_line_does_not_hide_the_rest() -> None:
    text = "Week 1\n```pip install x```\nWeek 2\n* one\n"
    assert path_of(text, "* one") == "Week 2"


def test_a_long_note_is_read_in_linear_time() -> None:
    text = "Week 1\nWork\n* a\n" * 20_000
    sections = note_sections(text)
    assert len(sections) == 40_000
    starts = period_starts(text, sections)
    assert len(starts) == 20_000
    paths = list(heading_paths(text, sections, starts))  # minutes when each starts at the top
    assert paths[-1] == ["Week 1"]
    assert note_sections("# a" + " " * 50_000 + "b")[0].level == 1  # one long line
