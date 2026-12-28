"""From a question about runs to the filter, and from the filter to the answer (step 68)."""

from __future__ import annotations

import json

import pytest

from rca.flows.runs_flow import (
    asks_for_runs_of_a_paper,
    filter_schema,
    is_answered,
    may_be_about_runs,
    read_filter,
    with_run_tags,
    write_answer,
)
from rca.retrieval.runs import Condition, RunQuery, Runs
from tests.unit.test_runs import make_runs, run

FALCON, SWIFT, HERON = (f"src:experiment/r{number}" for number in range(3))


@pytest.fixture
def runs() -> Runs:
    return make_runs(
        run("Falcon", 0.86, split="unseen_mugs", latency_ms=220, seed=1, model="small-encoder"),
        run("Swift 2", 0.79, split="training", latency_ms=128, seed=2, model="large-encoder"),
        run("Heron", 0.97, split="unseen_mugs", status="failed", error="power lost", seed=1),
    )


def said(**changes: object) -> str:
    reply = {"kind": "list", "measure": "none", "order": "none", "where": [], "show": []}
    return json.dumps(reply | changes)


def one(field: str, op: str, value: str) -> dict:
    return {"field": field, "op": op, "value": value}


@pytest.mark.parametrize(
    "question",
    [
        "Which run has the best score?",
        "Qual das minhas experiências foi a mais rápida?",
        "How did Falcon do?",
        "Compare swift 2 with the others",
        "What is my highest score?",
    ],
)
def test_may_be_about_runs(question: str, runs: Runs) -> None:
    assert may_be_about_runs(question, runs)


@pytest.mark.parametrize(
    "question",
    [
        "What is the best score in the papers?",
        "What does the best run of the paper report?",
        "Which experiments do the authors describe?",
        "How do falcons hunt?",
        "What is a latency budget?",
    ],
)
def test_is_not_about_runs(question: str, runs: Runs) -> None:
    assert not may_be_about_runs(question, runs)


def test_a_run_of_a_paper_is_none_of_the_users(runs: Runs) -> None:
    assert asks_for_runs_of_a_paper("What does the best run of the paper report?", runs)
    assert not asks_for_runs_of_a_paper("Do my runs agree with the paper?", runs)
    assert not asks_for_runs_of_a_paper("Is Falcon like the runs of the paper?", runs)
    assert not asks_for_runs_of_a_paper("What does the paper report?", runs)


def test_the_model_can_only_name_values_that_the_files_have(runs: Runs) -> None:
    schema = filter_schema(runs)["properties"]
    assert set(schema["measure"]["enum"]) - {"none", "not in the files"} == set(runs.measures)
    assert "name" not in schema["where"]["items"]["properties"]["field"]["enum"]


@pytest.mark.parametrize(
    "reply", ["", "no", "[]", "{}", said(kind="something else"), said(where=3)]
)
def test_no_filter(reply: str, runs: Runs) -> None:
    assert read_filter(reply, "Which run is best?", runs) is None


@pytest.mark.parametrize(
    ("question", "condition", "is_kept"),
    [
        ("Best score on unseen mugs?", one("split", "=", "unseen_mugs"), True),
        ("Best score?", one("split", "=", "unseen_mugs"), False),
        ("Best run with seed 2?", one("seed", "=", "2"), True),
        ("Best run?", one("seed", "=", "1"), False),
        ("Best run with the small model?", one("model", "=", "small-encoder"), True),
        ("Which run with the encoder is best?", one("model", "=", "small-encoder"), False),
        ("Which of my runs failed?", one("status", "=", "failed"), True),
        ("Which of my runs is best?", one("status", "=", "complete"), False),
        ("Which run has no collisions above 0?", one("latency_ms", ">", "0"), True),
        ("Best of Falcon?", one("score", ">", "Falcon"), False),
        ("Which runs?", one("not_there", "=", "runs"), False),
    ],
)
def test_a_condition_is_kept_only_when_the_question_states_it(
    question: str, condition: dict, is_kept: bool, runs: Runs
) -> None:
    asked = read_filter(said(measure="score", where=[condition]), question, runs)
    assert asked is not None and bool(asked.where) is is_kept


@pytest.mark.parametrize(
    "condition",
    [one("lr", "=", "run-03"), one("started", "=", "2026-03-09"), one("seed", "=", "3")],
)
def test_the_name_of_a_run_is_no_value(condition: dict) -> None:
    data = {"lr": "2e-5", "started": "2026-03-09", "seed": 3}
    runs = make_runs({"name": "run-03", **data}, {"name": "run-04", **data})
    asked = read_filter(said(measure="lr", where=[condition]), "What lr did run-03 use?", runs)
    assert (asked.where, asked.runs) == ([], ["src:experiment/r0"])


def test_the_word_runs_asks_for_no_value_of_that_name() -> None:
    runs = make_runs({"name": "A", "score": 1, "seed": 4, "runs": [{"f1": 1}, {"f1": 2}]})
    [first, *_] = [name for name in runs.fields if name.startswith("runs.")]
    reply = said(measure="score", show=[first, "seed"])
    asked = read_filter(reply, "Which of my runs has the best score, and what seed?", runs)
    assert asked.show == ["seed"]


@pytest.mark.parametrize(
    ("question", "is_kept"),
    [("Runs since the 9th?", True), ("Runs since March?", True), ("My 5 best runs?", False)],
)
def test_a_date_is_kept_only_when_a_part_of_it_is_said(question: str, is_kept: bool) -> None:
    runs = make_runs({"name": "A", "started": "2026-03-09"})
    condition = one("started", ">=", "2026-03-09")
    asked = read_filter(said(measure="started", where=[condition]), question, runs)
    assert bool(asked.where) is is_kept


def test_a_word_of_the_measure_is_no_status() -> None:
    runs = make_runs({"name": "A", "status": "complete", "metrics": {"grasp_success": 1}})
    condition = one("status", "=", "complete")
    reply = said(measure="grasp_success", where=[condition])
    assert read_filter(reply, "What is the average grasp success of my runs?", runs).where == []


@pytest.mark.parametrize(
    ("question", "op", "value"),
    [
        ("Which runs have a score of at least 85%?", ">=", "85%"),
        ("Que experiências têm pelo menos 0,85?", ">=", "0.85"),
        ("Which runs have a score below 0.8?", "<", "0.8"),
        ("Which runs have a score of more than 0?", ">", "0"),
    ],
)
def test_a_limit_is_read_from_the_question(question: str, op: str, value: str, runs: Runs) -> None:
    asked = read_filter(said(measure="score"), question, runs)
    assert asked.where == [Condition(field="score", op=op, value=value)]
    assert asked.kind == "list"


@pytest.mark.parametrize(
    ("question", "measure", "order", "expected"),
    [
        ("Which run is best?", "latency_ms", "highest", "lowest"),
        ("Which run is best?", "score", "lowest", "highest"),
        ("Which run is the worst?", "score", "highest", "lowest"),
        ("Which run has the lowest score?", "score", "lowest", "lowest"),
    ],
)
def test_what_is_better_does_not_rest_on_the_model(
    question: str, measure: str, order: str, expected: str, runs: Runs
) -> None:
    asked = read_filter(said(measure=measure, order=order), question, runs)
    assert (asked.kind, asked.order) == ("best", expected)


def test_named_runs_are_read_from_the_question(runs: Runs) -> None:
    asked = read_filter(said(measure="score"), "Is Falcon or swift 2 ahead on score?", runs)
    assert (asked.kind, set(asked.runs)) == ("compare", {FALCON, SWIFT})
    # The question is about all of them, though it names one.
    asked = read_filter(said(measure="score"), "Is Falcon my run with the best score?", runs)
    assert (asked.kind, asked.runs) == ("best", [])


def test_how_many_runs_is_a_count_but_how_many_of_a_value_is_not(runs: Runs) -> None:
    assert read_filter(said(), "How many runs did I do?", runs).kind == "count"
    asked = read_filter(said(measure="latency_ms"), "How many ms did Falcon take?", runs)
    assert (asked.kind, asked.measure) == ("list", "latency_ms")


def test_a_value_no_run_has_is_said_and_no_run_is_the_best(runs: Runs) -> None:
    asked = read_filter(said(measure="not in the files"), "Which run has the best F1?", runs)
    found = runs.compare(asked)
    text, cited = write_answer(found, runs)
    assert "no value" in text and "score" in text
    assert not cited and not is_answered(found)
    assert not any(name in text for name in ("Falcon", "Swift", "Heron"))


def test_the_answer_names_the_best_what_was_left_out_and_every_source(runs: Runs) -> None:
    text, cited = write_answer(
        runs.compare(RunQuery(kind="best", measure="score", order="highest")), runs
    )
    assert text.startswith(
        "**Falcon** has the highest score, of 2 runs: **0.86** [[chk:experiment/r0:0000]]."
    )
    assert "Left out, as not finished: Heron (failed)." in text
    assert "have the same split" in text
    assert [one_run.id for one_run, *_ in cited] == [FALCON, SWIFT]


@pytest.mark.parametrize(
    ("question", "measure", "is_said"),
    [
        ("Which run has the best grasp success?", "score", True),
        ("Which run is best?", "score", True),
        ("Which run has the best scores?", "score", False),
        ("Which run is the fastest?", "latency_ms", False),
        ("Which run is the fastest?", "score", True),
        ("Which run has the best mAP?", "mAP50", False),
        ("What was my latest run?", "date", False),
        ("", "score", False),  # chosen by the user
    ],
)
def test_a_value_the_question_does_not_name_is_said(
    question: str, measure: str, is_said: bool
) -> None:
    runs = make_runs(run("A", 1, latency_ms=2, mAP50=3, date="2026-10-01"))
    found = runs.compare(RunQuery(kind="best", measure=measure, order="highest"))
    line = f"Your question does not name {measure}: RCA took it as the value you meant."
    assert (line in write_answer(found, runs, question)[0]) is is_said


def test_the_answer_of_two_runs_says_how_far_they_are_apart(runs: Runs) -> None:
    query = RunQuery(kind="compare", measure="latency_ms", order="lowest", runs=[FALCON, SWIFT])
    text, _ = write_answer(runs.compare(query), runs)
    assert text.startswith("**Swift 2**") and "lower latency_ms: **128**" in text
    assert "The difference is **92**." in text


def test_nothing_that_matches_is_said(runs: Runs) -> None:
    found = runs.compare(RunQuery(where=[Condition(field="seed", value="7")]))
    assert write_answer(found, runs)[0] == "There is no run with seed 7, among your 3 runs."
    assert not is_answered(found)


def test_names_in_a_file_cannot_make_links_citations_or_columns() -> None:
    name = "A | [x](http://evil.example) [[src:pdf/a]] <b>\n# B"
    runs = make_runs(run(name, 1), run("C", 2))
    query = RunQuery(kind="best", measure="score", order="lowest")
    text, _ = write_answer(runs.compare(query), runs)
    assert r"A \| \[x\](http://evil.example) \[\[src:pdf/a\]\] \<b\> # B" in text
    assert "[[src:pdf/a]]" not in text


def test_a_long_list_says_how_much_of_it_is_shown() -> None:
    runs = make_runs(*(run(f"Run {number}", number) for number in range(45)))
    text, cited = write_answer(
        runs.compare(RunQuery(kind="list", measure="score", order="highest")), runs
    )
    assert "The first 20 of 45 are shown." in text and len(cited) == 20


def test_runs_named_in_a_reply_get_their_citation_once() -> None:
    runs = make_runs(run("Falcon", 1), run("Falcon 2", 2), run("Kite", 3))
    reply = "**Falcon 2** beats Falcon. Falcon 2 is new. Kite [[chk:experiment/r2:0000]] is best."
    assert with_run_tags(reply, runs) == (
        "**Falcon 2** [[chk:experiment/r1:0000]] beats Falcon [[chk:experiment/r0:0000]]. "
        "Falcon 2 is new. Kite [[chk:experiment/r2:0000]] is best."
    )
    assert with_run_tags("No run is named.", runs) == "No run is named."
