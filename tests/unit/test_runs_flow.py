"""From a question about runs to the filter, and from the filter to the answer (step 68)."""

from __future__ import annotations

import json
import re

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


@pytest.mark.parametrize("count", [1, 2, 6])
@pytest.mark.parametrize("measure", ["score", "date", "seed", None])
@pytest.mark.parametrize("kind", ["best", "list", "compare", "average", "count"])
def test_every_answer_about_runs_cites_one(kind: str, measure: str | None, count: int) -> None:
    """An average of one run was given without its source (step 68a)."""
    runs = make_runs(*(run(f"R{n}", n, seed=1, date=f"2026-10-0{n + 1}") for n in range(count)))
    where = [Condition(field="seed", value="1")]
    found = runs.compare(RunQuery(kind=kind, measure=measure, where=where))
    text, cited = write_answer(found, runs)
    assert bool(cited) is is_answered(found) is ("[[" in text)


def test_one_run_has_no_average(runs: Runs) -> None:
    where = [Condition(field="split", value="training")]
    found = runs.compare(RunQuery(kind="average", measure="score", where=where))
    assert write_answer(found, runs)[0] == (
        "Only 1 run with split training has a value for score, so there is no average: "
        "**Swift 2**, **0.79** [[chk:experiment/r1:0000]]."
    )


def test_a_run_left_out_of_an_average_is_not_said_to_have_no_value() -> None:
    runs = make_runs(run("Falcon", 0.86), run("Heron", 0.97, status="failed"))
    text, _ = write_answer(runs.compare(RunQuery(kind="average", measure="score")), runs)
    assert text.startswith("Only 1 finished run has a value for score, so there is no average: ")


@pytest.mark.parametrize("kind", ["best", "average", "list", "compare"])
def test_two_scales_are_said_before_the_answer(kind: str) -> None:
    runs = make_runs(run("Old", 82), run("New", 0.89))
    text, _ = write_answer(runs.compare(RunQuery(kind=kind, measure="score")), runs)
    assert text.startswith(
        "The values of score seem to be on two scales: New (0.89) against Old (82). "
    )
    assert "| 82 |" in text and "| 0.89 |" in text  # as written, not converted


@pytest.mark.parametrize("kind", ["best", "average", "list", "compare"])
@pytest.mark.parametrize("order", ["highest", "lowest"])
def test_two_scales_have_no_winner_average_or_difference(kind: str, order: str) -> None:
    """The answer warned of 82 and 0.89, and then gave 41.445 or a winner all the same."""
    runs = make_runs(run("New", 0.89), run("Old", 82), run("Older", 80))
    some = ["src:experiment/r0", "src:experiment/r1"] if kind == "compare" else None
    found = runs.compare(RunQuery(kind=kind, measure="score", order=order, runs=some or []))
    assert (found.best, found.average, found.apart) == ([], None, None)
    text, cited = write_answer(found, runs)
    assert not re.search(r"highest|lowest|higher|lower|difference is|average score", text)
    assert "so RCA names no best run, average or difference" in text
    assert is_answered(found) and len(cited) == (2 if some else 3)


def test_a_limit_on_two_scales_leaves_no_winner_either() -> None:
    """ "The fastest above 80%": 0.89 is left out for how it is written."""
    runs = make_runs(run("Old", 82, latency_ms=300), run("New", 0.89, latency_ms=100))
    where = [Condition(field="score", op=">", value="80")]
    found = runs.compare(RunQuery(kind="best", measure="latency_ms", order="lowest", where=where))
    text, _ = write_answer(found, runs)
    assert not found.best and "lowest" not in text and "New (0.89) against Old (82)" in text


@pytest.mark.parametrize(
    "limit", [("score", ">", "0.8"), ("score", ">", "0"), ("score", "!=", "0")]
)
def test_scales_that_decide_nothing_keep_the_winner(limit: tuple[str, str, str]) -> None:
    """The other scale is only in a run that has no latency; or the limit is met on either."""
    odd = {} if limit[2] == "0.8" else {"latency_ms": 300}
    runs = make_runs(
        run("Old", 82, **odd), run("New", 0.89, latency_ms=100), run("Z", 0, latency_ms=50)
    )
    where = [Condition(field=limit[0], op=limit[1], value=limit[2])]
    found = runs.compare(RunQuery(kind="best", measure="latency_ms", order="lowest", where=where))
    assert [one.name for one in found.best] == ["New"]
    assert "names no best run" not in write_answer(found, runs)[0]


def test_two_scales_are_said_once_and_without_contradiction() -> None:
    runs = make_runs(run("Old", 82, recall=80), run("New", 0.89, recall=0.7))
    asked = RunQuery(kind="best", measure="score", order="highest", show=["recall"])
    text, _ = write_answer(runs.compare(asked), runs)
    assert text.count("on two scales") == 2 and "may be wrong" not in text
    none = asked.model_copy(update={"where": [Condition(field="score", op=">", value="95")]})
    text, _ = write_answer(runs.compare(none), runs)
    assert "There is no run" in text and "these are the values" not in text


def test_two_scales_beside_what_is_compared_keep_the_winner() -> None:
    runs = make_runs(run("Old", 82, latency_ms=300), run("New", 0.89, latency_ms=100))
    asked = RunQuery(kind="best", measure="latency_ms", order="lowest", show=["score"])
    text, _ = write_answer(runs.compare(asked), runs)
    assert "**New** has the lowest latency_ms" in text
    assert "on two scales" in text and "names no best run" not in text


def test_what_is_either_is_said_together_and_shown(runs: Runs) -> None:
    split = [Condition(field="split", value=value) for value in ("unseen_mugs", "training")]
    where = [split[0], Condition(field="latency_ms", op="<", value="300"), split[1]]
    found = runs.compare(RunQuery(measure="score", order="highest", where=where))
    text, _ = write_answer(found, runs)
    assert text.startswith("2 runs with split unseen_mugs or training and latency_ms below 300,")
    assert "| Run | score | split |" in text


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


@pytest.fixture
def field() -> Runs:
    """Four finished runs and a failed one."""
    data = {"epochs": 10, "seed": 1, "reward": -250, "steps": 10000, "date": "2026-03-09"}
    return make_runs(
        run("Falcon", 0.86, **data),
        run("Swift", 0.79, **data | {"seed": 2, "reward": -120, "steps": 25000}),
        run("Kite", 0.94, **data | {"epochs": 20, "seed": 3, "reward": -40, "steps": 30000}),
        run("Wren", 0.60, **data | {"epochs": 30}),
        run("Heron", 0.97, **data | {"status": "FAILED: OOM"}),
    )


def answer(question: str, runs: Runs, **reply: object) -> str:
    asked = read_filter(said(**{"measure": "score", "order": "highest", **reply}), question, runs)
    return write_answer(runs.compare(asked), runs, question)[0]


@pytest.mark.parametrize(
    ("question", "left_out"),
    [
        ("What is the second best run by score?", "second best"),
        ("Average score of my 3 best runs?", "3 best runs"),
        ("What are my top 3 runs by score?", "top 3 runs"),
        ("Mean score, excluding the worst run?", "excluding the worst run"),
        ("What is the median score of my runs?", "median"),
        ("Average score of runs 1 to 5?", "1 to 5"),
        ("How many runs did I do yesterday?", "yesterday"),
        ("Best score of this month?", "this month"),
        ("Average score per seed of my runs?", "per seed"),
        ("Best score not on training mugs?", "not on training mugs"),
        ("Average score of my runs with over 12 widgets?", "over 12 widgets"),
        ("Qual é a segunda melhor experiência em score?", "segunda melhor"),
        ("Qual é a segunda run mais alta em score?", "segunda run"),
    ],
)
def test_what_a_filter_cannot_hold_is_said_and_no_run_is_the_answer(
    question: str, left_out: str, field: Runs
) -> None:
    text = answer(question, field)
    assert text.startswith(f"RCA could not use “{left_out}”"), text
    assert "has the highest" not in text and "The average" not in text
    assert text.index("Kite") < text.index("Swift")  # in order all the same


@pytest.mark.parametrize(
    "question", ["Best run except Kite by score?", "Which run excluding Kite has the best score?"]
)
def test_a_named_run_is_left_out(question: str, field: Runs) -> None:
    text = answer(question, field)
    assert text.startswith("**Falcon** has the highest score, of 3 runs with name other than Kite")
    assert "RCA cannot" not in text


def test_the_second_lowest_is_looked_for_from_the_lowest(field: Runs) -> None:
    text = answer("Which run has the second lowest score?", field)
    assert "4 runs, lowest score first" in text


def test_several_named_runs_are_left_out(field: Runs) -> None:
    text = answer("Best score except Kite and Falcon?", field)
    assert text.startswith("**Swift** has the highest score")


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How many runs beat Swift on score?", "**3 runs** with score above 0.79: "),
        ("Which run is better than Falcon by score?", "**Kite** [[chk:experiment/r2:0000]]"),
        ("Which runs have a lower score than Falcon?", "2 runs with score below 0.86"),
    ],
)
def test_better_than_a_run_is_a_limit(question: str, expected: str, field: Runs) -> None:
    assert answer(question, field).startswith(expected)


def test_either_of_two_values(field: Runs) -> None:
    where = [one("seed", "=", "1"), one("seed", "=", "2")]
    text = answer("Runs with seed 1 or 2, by score?", field, where=where)
    assert text.startswith("3 runs with seed 1 or 2, highest score first")
    text = answer("Runs with seed 1 or 2, by score?", field, where=where[:1])
    assert text.startswith("RCA could not use “1 or 2”")


@pytest.mark.parametrize(
    ("question", "where", "expected"),
    [
        ("Runs of more than 20k steps?", [one("steps", ">", "20000")], ("steps", ">", "20000")),
        ("Runs of more than 1 million steps?", [], ("steps", ">", "1000000")),
        ("Runs with reward above -100?", [one("reward", ">", "-100")], ("reward", ">", "-100")),
        ("Runs with reward above −100?", [one("reward", ">", "-100")], ("reward", ">", "-100")),
        ("Average score of my runs with more than 15 epochs?", [], ("epochs", ">", "15")),
        ("Best score under 20 epochs?", [], ("epochs", "<", "20")),
        ("Average score of my runs with over 12 widgets?", [], None),
        ("Which runs have a score above 0.8 in training?", [], ("score", ">", "0.8")),
    ],
)
def test_a_limit_stays_with_what_it_counts(
    question: str, where: list, expected: tuple | None, field: Runs
) -> None:
    asked = read_filter(said(measure="score", where=where), question, field)
    assert [(c.field, c.op, c.value) for c in asked.where] == ([expected] if expected else [])


@pytest.mark.parametrize(
    ("question", "measure", "order", "expected"),
    [
        ("Which run has the lowest score?", "score", "none", "lowest"),
        ("Which run has the lowest score?", "score", "highest", "lowest"),
        ("What is my latest run?", "date", "lowest", "highest"),
        ("Which run has the best steps?", "steps", "lowest", "lowest"),  # the name does not say
    ],
)
def test_the_end_that_is_asked_for(
    question: str, measure: str, order: str, expected: str, field: Runs
) -> None:
    assert read_filter(said(measure=measure, order=order), question, field).order == expected


def test_how_many_of_a_value_is_no_count_of_runs(field: Runs) -> None:
    for question in ("How many epochs do my runs have?", "How many epochs did the runs take?"):
        assert read_filter(said(measure="epochs"), question, field).kind == "list"
    assert read_filter(said(), "How many of my runs failed?", field).kind == "count"


def test_did_not_fail(field: Runs) -> None:
    question = "Which of my runs did not fail?"
    for where in (one("status", "=", "complete"), one("status", "=", "failed")):
        asked = read_filter(said(where=[where]), question, field)
        assert "Heron" not in {found.name for found in field.compare(asked).rows}
        assert not asked.left_out and len(field.compare(asked).rows) == 4
    # A status in the file's own words.
    failed = read_filter(said(where=[one("status", "=", "failed")]), "Which runs failed?", field)
    assert [found.name for found in field.compare(failed).rows] == ["Heron"]


def test_a_number_is_no_run_and_a_run_called_by_a_number_needs_the_word() -> None:
    runs = make_runs(*(run(f"{number}", number / 10) for number in range(1, 8)), run("test", 1))
    asked = read_filter(said(measure="score"), "Which runs have a score above 0.5?", runs)
    assert (asked.runs, asked.where[0].value) == ([], "0.5")
    assert read_filter(said(measure="score"), "What score has run 5?", runs).runs == [
        "src:experiment/r4"
    ]
    assert with_run_tags("The score is 0.5, or 5 in all.", runs) == "The score is 0.5, or 5 in all."


@pytest.mark.parametrize(
    "question",
    [
        "When will the experiments for the paper be ready?",
        "Which experiments go in the article?",
        "What is still missing in the experiments section of the paper?",
        "What did the supervisor say about the experiment paper deadline?",
        "Que experiências faltam para o artigo?",
    ],
)
def test_the_users_own_paper_does_not_hide_their_notes(question: str, runs: Runs) -> None:
    assert not may_be_about_runs(question, runs)
    assert not asks_for_runs_of_a_paper(question, runs)


@pytest.mark.parametrize(
    "text",
    [
        "Run `Falcon --fast`.",
        "```\nFalcon\n```",
        "[Falcon](http://a.example/Falcon)",
        "See http://a.example/Falcon now.",
        "Falcon-XL is another.",
    ],
)
def test_no_citation_goes_into_code_links_or_other_names(text: str, runs: Runs) -> None:
    assert with_run_tags(text, runs) == text


def test_of_many_values_the_model_gets_those_that_matter() -> None:
    many = {f"a{number:03}": 1 for number in range(200)}
    runs = make_runs(
        *({"name": n, "config": many, "metrics": {"zeal": v}} for n, v in ("A1", "B2"))
    )
    assert "zeal" in filter_schema(runs, "Which run is best?")["properties"]["measure"]["enum"]
    said_one = filter_schema(runs, "Which run has the best a150?")
    assert "a150" in said_one["properties"]["measure"]["enum"]


def test_a_bare_number_from_the_model_is_a_value(field: Runs) -> None:
    kinds = filter_schema(field)["properties"]["where"]["items"]["properties"]["value"]["anyOf"]
    assert {"type": "number"} in kinds  # held to text, the model wrote blanks until its limit
    reply = json.loads(said(measure="score", where=[one("seed", "=", "1")]))
    reply["where"][0]["value"] = 1
    asked = read_filter(json.dumps(reply), "Runs with seed 1 by score?", field)
    assert asked.where[0].value == "1"
    reply["where"] = ["seed"]
    assert read_filter(json.dumps(reply), "Runs with seed 1 by score?", field) is None


def test_slower_is_a_limit_on_time() -> None:
    runs = make_runs(*({"name": n, "latency_ms": v} for n, v in (("A1", 5), ("B2", 9), ("C3", 7))))
    asked = read_filter(said(measure="latency_ms"), "Which run is slower than C3?", runs)
    assert [found.name for found in runs.compare(asked).rows] == ["B2"]


def test_a_value_the_question_names_is_shown_whatever_the_model_lists() -> None:
    runs = make_runs(run("A1", 0.9, batch_size=8, seed=1), run("B2", 0.7, batch_size=64, seed=1))
    question = "Which batch size gave the worst score?"
    asked = read_filter(said(kind="best", measure="score"), question, runs)
    assert (asked.order, asked.show) == ("lowest", ["batch_size"])
    where = [one("batch_size", "=", "8")]
    of_one = read_filter(said(measure="score", where=where), "Score with batch size 8?", runs)
    assert of_one.show == []  # the same for all of them


def layers(name: str, score: float, split: str, count: int, *, augment: bool, model: str) -> dict:
    config = {"layers": count, "augment": augment, "model": model}
    return run(name, score, split=split, config=config)


@pytest.fixture
def nets() -> Runs:
    return make_runs(
        layers("Aa1", 0.95, "test", 4, augment=False, model="small"),
        layers("Bb2", 0.9, "val", 2, augment=True, model="large"),
        layers("Cc3", 0.7, "val", 2, augment=True, model="large"),
    )


@pytest.mark.parametrize(
    ("question", "where", "best"),
    [
        ("Which run has the best score on the validation set?", one("split", "=", "val"), "Bb2"),
        ("Best score with two layers?", one("layers", "=", "2"), "Bb2"),
        ("Best score with data augmentation?", one("augment", "=", "true"), None),  # says "data"
        ("Best score with augmentation?", one("augment", "=", "true"), "Bb2"),
        ("Best score without augmentation?", one("augment", "=", "true"), "Aa1"),
        ("Qual a melhor run em score com o modelo grande?", one("model", "=", "large"), None),
        ("Best score on the validation set?", None, None),
        ("Best score outside the val split?", one("split", "=", "val"), None),
        ("Best score excluding the test split?", one("split", "=", "test"), "Bb2"),
    ],
)
def test_no_word_of_the_question_is_dropped_in_silence(
    question: str, where: dict | None, best: str | None, nets: Runs
) -> None:
    reply = said(measure="score", order="highest", where=[where] if where else [])
    asked = read_filter(reply, question, nets)
    found = nets.compare(asked)
    if best:
        assert ([one.name for one in found.best], asked.left_out) == ([best], [])
    else:
        assert not found.best and asked.left_out


@pytest.fixture
def dated() -> Runs:
    def of(name: str, score: float, ms: int, steps: int, optimizer: str, date: str, **more) -> dict:
        return run(name, score, latency_ms=ms, steps=steps, optimizer=optimizer, date=date, **more)

    return make_runs(
        of("Falcon", 0.86, 120, 10000, "adam", "2026-03-09", epochs=10),
        of("Swift", 0.79, 90, 25000, "adam", "2026-03-12", epochs=10),
        of("Kite", 0.94, 300, 30000, "adam", "2026-04-01", epochs=20),
        of("Wren", 0.60, 60, 10000, "sgd", "2026-04-10", epochs=30),
        of("Heron", 0.97, 80, 10000, "adam", "2026-04-02", epochs=10, status="FAILED: OOM"),
    )


@pytest.mark.parametrize(
    ("question", "where", "expected"),
    [
        ("What was the score of my last run?", [], "Wren"),
        ("What score did my latest run get?", [], "Wren"),
        ("What score did my first run get?", [], "Falcon"),
        ("Qual foi o score da minha última run?", [], "Wren"),
        ("Which run has a score between 0.8 and 0.9?", [], "Falcon"),
        ("Which run has a score not higher than 0.7?", [one("score", "<=", "0.7")], "Wren"),
        ("Which run never got a score above 0.7?", [], "Wren"),
        ("Which run has a score below 0.7 and under 200 ms?", [], "Wren"),
        ("Which runs have over 25 epochs?", [], "Wren"),
        ("Which run took 0.07 s or less?", [], "Wren"),
        ("Which runs have latency under 0.07 s?", [], "Wren"),
        ("Runs with score 90% or more?", [], "Kite"),
        ("Runs com mais de 25.000 steps?", [], "Kite"),
        ("Runs over 25 000 steps?", [], "Kite"),
        ("Which runs beat Falcon and Swift?", [], "Kite"),
        ("Runs with a score below Swift?", [], "Wren"),
        ("What is the highest score after Kite?", [], "Falcon"),
        ("Best score, ignoring Kite?", [], "Falcon"),
        ("Best score aside from Kite?", [], "Falcon"),
        ("Best score, Kite excluded?", [], "Falcon"),
        ("Melhor score fora a Kite?", [], "Falcon"),
        ("Melhor score para além da Kite?", [], "Falcon"),
        ("Best score without adam?", [one("optimizer", "=", "adam")], "Wren"),
        ("Which run finished without errors with the best score?",
         [one("status", "=", "complete")], "Kite"),
        ("I can't remember which run had the best score", [], "Kite"),
        ("I don't know which of my runs has the best score so far", [], "Kite"),
    ],
)  # fmt: skip
def test_what_can_be_held_is(question: str, where: list, expected: str, dated: Runs) -> None:
    asked = read_filter(said(measure="score", order="highest", where=where), question, dated)
    found = dated.compare(asked)
    assert asked.left_out == []
    assert [run.name for run in (found.best or found.rows)][:1] == [expected], asked
    assert found.best or len(found.rows) == 1, asked


@pytest.mark.parametrize(
    "question",
    [
        "Which run has the best score but the lowest latency?",
        "Which run with the smallest number of steps has the best score?",
        "Difference in score between my best and worst run?",
        "Average score by optimizer?",
        "Average score grouped by optimizer?",
        "Média do score por optimizer?",
        "Which optimizer gives the best average score?",
        "Which two runs have the best score?",
        "What are the three runs with the highest score?",
        "Best score since April?",
        "Best score in May?",
        "Best score since Monday?",
        "Best score with 10 to 20 epochs?",
        "Best score with a learning rate below 2e-4?",
        "Which run has a higher score than Falcon but lower latency?",
        "Best score on the kitchen scene?",
    ],
)
def test_what_is_left_over_is_said_and_all_runs_are_in_order(question: str, dated: Runs) -> None:
    asked = read_filter(said(measure="score", order="highest"), question, dated)
    text = write_answer(dated.compare(asked), dated, question)[0]
    assert text.startswith("RCA could not use “"), text
    assert asked.kind == "list" and asked.order == "highest", text


def test_what_is_asked_of_a_named_run_is_answered_with_its_value(dated: Runs) -> None:
    text = answer("Is the score of Falcon higher than 0.9?", dated)
    assert text == "**Falcon** [[chk:experiment/r0:0000]]: score **0.86**."


def test_runs_that_did_not_finish(dated: Runs) -> None:
    for state in ("complete", "failed", "running"):
        where = [one("status", "=", state)]
        for question in ("How many of my runs did not finish?", "Which runs never finished?"):
            asked = read_filter(said(where=where), question, dated)
            assert [run.name for run in dated.compare(asked).rows] == ["Heron"]
            assert asked.left_out == []


def test_an_average_without_the_failed_runs(dated: Runs) -> None:
    where = [one("status", "!=", "failed")]
    text = answer("Average score excluding failed runs?", dated, where=where)
    assert text.startswith("The average score of 4 runs"), text


def test_a_measure_written_out_and_a_run_called_like_a_word() -> None:
    fps = make_runs({"name": "A1", "fps": 10}, {"name": "B2", "fps": 90})
    asked = read_filter(said(measure="fps", order="highest"), "Best frames per second?", fps)
    assert (asked.kind, asked.left_out) == ("best", [])
    runs = make_runs(run("Average", 0.5), run("Last", 0.7), run("Kite", 0.9))
    asked = read_filter(said(measure="score"), "Average score of my runs?", runs)
    assert (asked.kind, asked.runs) == ("average", [])


def test_a_question_that_nothing_in_the_files_answers_is_left_to_the_search(dated: Runs) -> None:
    question = "What did my supervisor say about the experiments?"
    assert read_filter(said(kind="list"), question, dated) is None
    # Though a run is named, or a value: the rest is said.
    asked = read_filter(said(measure="score"), "Why was the score of Falcon low?", dated)
    assert asked.left_out


def test_runs_without_the_value_of_a_condition_are_named() -> None:
    runs = make_runs(run("Aa1", 0.95), run("Bb2", 0.8, epochs=50), run("Cc3", 0.7, epochs=60))
    text = answer("Best score with more than 20 epochs?", runs)
    assert (
        text.startswith("**Bb2**") and "Not looked at, as epochs is not in the file: Aa1." in text
    )


def test_one_date_does_not_stand_for_a_month(dated: Runs) -> None:
    where = [one("date", "=", "2026-04-01")]
    for question in ("Which runs did I do in April 2026?", "Which runs did I do in 2026?"):
        asked = read_filter(said(measure="date", where=where), question, dated)
        assert asked.where == [] and asked.left_out
    since = [one("date", ">=", "2026-04-01")]
    asked = read_filter(said(measure="score", where=since), "Best score since April 2026?", dated)
    assert [run.name for run in dated.compare(asked).best] == ["Kite"] and not asked.left_out


def test_a_run_beside_the_best_one_is_seen_in_the_order_of_all(dated: Runs) -> None:
    question = "How does the score of Falcon compare to my best run?"
    asked = read_filter(said(measure="score", order="highest"), question, dated)
    assert (asked.kind, asked.runs, asked.left_out) == ("list", [], [])


def test_another_value_asked_of_a_named_run_is_shown(dated: Runs) -> None:
    text = answer("What is the score of Falcon and its latency?", dated)
    assert text.endswith("score **0.86**; latency_ms **120**.") and "RCA" not in text


def test_a_limit_with_its_unit_before_or_less(dated: Runs) -> None:
    asked = read_filter(said(measure="score"), "Runs of 15 or more epochs?", dated)
    assert [(c.field, c.op, c.value) for c in asked.where] == [("epochs", ">=", "15")]


def test_a_text_pasted_into_the_question_is_not_read_for_runs(runs: Runs) -> None:
    question = "Which of my runs has the best score?"
    assert may_be_about_runs(question, runs)
    assert not may_be_about_runs(question + " word" * 300, runs)


def test_what_is_asked_of_the_best_or_last_run_stands_in_the_sentence(dated: Runs) -> None:
    text = answer("What was the score of my last run?", dated)
    assert "**2026-04-10** [[chk:experiment/r3:0000]]. It has score **0.6**." in text


def test_a_value_and_what_another_one_is_are_about_runs(nets: Runs) -> None:
    runs = make_runs({"name": "A1", "grasp_success": 0.8, "split": "unseen_mugs"})
    assert may_be_about_runs("Best grasp success on unseen mugs?", runs)
    assert not may_be_about_runs("Best grasp success on new cups?", runs)
    assert not may_be_about_runs("How do robots hold unseen mugs?", runs)


@pytest.fixture
def models() -> Runs:
    def of(name: str, accuracy: float, optimizer: str, epochs: int, dropout: float, **more) -> dict:
        config = {"optimizer": optimizer, "epochs": epochs, "dropout": dropout}
        config |= {"augmentation": dropout > 0, "lr": epochs / 1000, "batch_size": epochs * 2}
        metrics = {"accuracy": accuracy, "val_loss": 1 - accuracy, "runtime": epochs * 360}
        metrics |= {
            "train_hours": epochs / 10,
            "failed_grasps": epochs - 9,
            "collisions": epochs % 4,
        }
        about = {"model": "resnet50", "date": f"2026-04-{epochs}", "status": "complete"}
        return about | {"name": name, "config": config, "metrics": metrics} | more

    return make_runs(
        of("Mm1", 0.92, "adam", 10, 0.1),
        of("Mm2", 0.88, "sgd", 20, 0.0),
        of("Mm3", 0.81, "adam", 30, 0.2),
        of("Mm4", 0.74, "sgd", 16, 0.0),
        of("Mm5", 0.95, "adam", 12, 0.0, status="failed"),
        of("Mm6", 0.50, "adam", 14, 0.0, status="running"),
    )


def rows(question: str, runs: Runs, **reply: object) -> list[str]:
    """The run named as the answer, or else those listed; empty when something is left out."""
    reply = {"measure": "accuracy", "order": "highest", **reply}
    asked = read_filter(said(**reply), question, runs)
    found = runs.compare(asked)
    if asked.left_out:
        assert not found.best
        return []
    return [run.name for run in (found.best or found.rows)]


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("Which is better, Falcon or Swift?", ["Falcon", "Swift"]),
        ("Qual é melhor, Falcon ou Swift?", ["Falcon", "Swift"]),
        ("Which runs did I do after Falcon?", []),
        ("Runs with a score higher than Swift and lower latency than Kite?", ["Falcon"]),
        ("How many runs have a score?", []),
        ("What rank is Falcon by score?", []),
        ("What was the score of my last three runs?", []),
        ("What is Kite's best score?", ["Kite"]),
    ],
)
def test_other_ways_to_name_runs(question: str, names: list[str], dated: Runs) -> None:
    assert rows(question, dated, measure="score") == names


def test_a_faster_run_of_two(dated: Runs) -> None:
    question = "Which one is faster, Falcon or Swift?"
    asked = {"measure": "latency_ms", "order": "lowest"}
    assert rows(question, dated, **asked) == ["Swift", "Falcon"]
    question = "Which runs are faster than 100 ms?"
    assert set(rows(question, dated, **asked)) == {"Swift", "Wren"}


@pytest.mark.parametrize(
    ("question", "where", "names"),
    [
        # How far a "not" reaches.
        ("Which runs without augmentation have an accuracy above 0.8?",
         [one("augmentation", "=", "false")], ["Mm2"]),
        ("Which runs not using sgd have an accuracy above 0.9?", [one("optimizer", "!=", "sgd")],
         ["Mm1"]),
        ("Best accuracy without augmentation using sgd?",
         [one("augmentation", "=", "false"), one("optimizer", "=", "sgd")], ["Mm2"]),
        ("Best accuracy with no dropout and sgd?",
         [one("dropout", "=", "0"), one("optimizer", "=", "sgd")], ["Mm2"]),
        ("Best accuracy with no dropout?", [one("dropout", "=", "0")], ["Mm2"]),
        ("Best accuracy with no dropout?", [], []),
        ("Best accuracy with zero dropout?", [one("dropout", "=", "0")], ["Mm2"]),
        ("Which run had no collisions and the best accuracy?", [one("collisions", "=", "0")],
         ["Mm2"]),
        # "After" and "over" that are no limits.
        ("Best accuracy after 10 epochs?", [one("epochs", "=", "10")], []),
        ("Best accuracy after training with adam?", [one("optimizer", "=", "adam")], []),
        ("Average accuracy over 3 seeds?", [], []),
        ("Average accuracy over 20 epochs?", [], []),
        # "Or" between two things.
        ("Runs with sgd or batch size 20?",
         [one("optimizer", "=", "sgd"), one("batch_size", "=", "20")], []),
        ("Which runs crashed or got an accuracy below 0.8?", [one("status", "=", "failed")], []),
        ("Accuracy of the runs with adam or sgd above 0.9?",
         [one("optimizer", "=", "adam"), one("optimizer", "=", "sgd")], ["Mm1"]),
        # Units and shares.
        ("Which runs took less than 2 hours?", [one("runtime", "<", "7200")],
         ["Mm1", "Mm4"]),
        ("Which runs have accuracy above 90 percent?", [], ["Mm1"]),
        ("Runs com accuracy acima dos 90%?", [], ["Mm1"]),
        ("Which runs used at most ten epochs?", [one("epochs", "<=", "10")], ["Mm1"]),
        # The model leaves out a condition, or gives a near one.
        ("Best accuracy with augmentation?", [], []),
        ("Best accuracy with resnet101?", [one("model", "=", "resnet50")], []),
        ("Best accuracy with AdamW?", [one("optimizer", "=", "adam")], []),
        ("Runs with accuracy above 0.8 and val loss under 0.1?", [], ["Mm1"]),
        ("Best accuracy before 15 April?", [one("date", ">=", "2026-04-15")], ["Mm1"]),
        ("Best accuracy since 1 April?", [one("date", ">=", "2026-03-01")], []),
        ("Best accuracy since 11 April and before 25 April?",
         [one("date", ">=", "2026-04-11")], []),
        ("Best accuracy since 11 April and before 25 April?",
         [one("date", ">=", "2026-04-11"), one("date", "<", "2026-04-25")], ["Mm2"]),
        ("Best accuracy with a learning rate of 0.02?", [one("lr", "=", "0.02")], ["Mm2"]),
        ("Which learning rate gave the best accuracy?", [], ["Mm1"]),
        ("What are the best and worst runs by accuracy?", [], []),
        ("Sort my latest runs by accuracy", [], []),
        ("Ordena as runs por accuracy", [], ["Mm1", "Mm2", "Mm3", "Mm4"]),
    ],
)  # fmt: skip
def test_only_what_the_question_says(
    question: str, where: list, names: list[str], models: Runs
) -> None:
    assert rows(question, models, where=where) == names


def test_the_words_of_a_measure_are_no_state(models: Runs) -> None:
    for question in ("Which run has the fewest failed grasps?", "Lowest failed grasps?"):
        assert rows(question, models, measure="failed_grasps", order="lowest") == ["Mm1"]


def test_states_that_the_model_leaves_out(models: Runs) -> None:
    asked = {"measure": "none", "order": "none"}
    assert rows("Which runs are still running?", models, **asked) == ["Mm6"]
    assert len(rows("How many runs finished?", models)) == 4
    assert len(rows("Which runs worked?", models, **asked)) == 4


def test_two_ends_and_a_word_of_speed(dated: Runs) -> None:
    asked = {"measure": "latency_ms", "order": "lowest"}
    assert rows("What are the fastest and slowest runs?", dated, **asked) == []
    assert rows("Average latency of the slow runs?", dated, **asked) == []
    text = answer("What was the score of my fastest run?", dated, **asked, show=["score"])
    assert "**60** [[chk:experiment/r3:0000]]. It has score **0.6**." in text


def test_a_limit_without_a_measure(models: Runs) -> None:
    for question in ("Which runs used at least 20 epochs?", "Que runs têm pelo menos 20 epochs?"):
        where = [one("epochs", ">=", "20")]
        names = rows(question, models, measure="none", order="none", where=where)
        assert sorted(names) == ["Mm2", "Mm3"]


def test_an_abbreviation_is_not_read_into_other_words() -> None:
    runs = make_runs({"name": "Aa1", "ATE": 0.3, "WER": 9}, {"name": "Bb2", "ATE": 0.2, "WER": 8})
    assert rows("Best ATE after ten epochs?", runs, measure="ATE", order="lowest") == []
    assert rows("Best WER without external rescoring?", runs, measure="WER", order="lowest") == []


def test_many_values_of_one_run_are_shown_or_said() -> None:
    names = [f"val{letter}" for letter in "abcdefghijk"]
    runs = make_runs({"name": "Aa1"} | dict.fromkeys(names, 1), {"name": "Bb2"})
    asked = read_filter(said(), f"What are {', '.join(names)} of Aa1?", runs)
    assert len(asked.show) == 8 and len(asked.left_out) == 3


@pytest.mark.parametrize("question", ["What is the difference between Falcon and Swift?",
                                      "Qual é a diferença entre a Falcon e a Swift?"])  # fmt: skip
def test_two_runs_beside_each_other(question: str, dated: Runs) -> None:
    asked = read_filter(said(), question, dated)
    assert len(asked.runs) == 2 and not asked.left_out


def test_numbers_and_replies_that_nobody_writes(runs: Runs) -> None:
    question = "Runs with a score above 1e308 million?"
    assert read_filter(said(measure="score"), question, runs) is not None
    assert read_filter("[" * 200_000, question, runs) is None


def test_short_and_portuguese_ways_to_say_without_and_with(models: Runs) -> None:
    without = [one("augmentation", "=", "false")]
    assert rows("Best accuracy w/o augmentation?", models, where=without) == ["Mm2"]
    asked = {"measure": "none", "order": "none"}
    names = rows("Que runs usaram dropout?", models, where=[one("dropout", ">", "0")], **asked)
    assert sorted(names) == ["Mm1", "Mm3"]
    assert len(rows("Which runs are done?", models, **asked)) == 4


def test_how_long_the_best_run_took(models: Runs) -> None:
    question = "How long did my run with the best accuracy take?"
    text = answer(question, models, measure="accuracy", show=["runtime"])
    assert text.startswith("**Mm1** has the highest accuracy") and "runtime **3600**" in text


def test_a_value_and_a_day_are_about_runs(dated: Runs) -> None:
    assert may_be_about_runs("Best score since 12 March 2026?", dated)
    assert may_be_about_runs("Highest score on 2026-04-01?", dated)
    assert not may_be_about_runs("Best score in papers since 2023?", dated)


def test_a_condition_does_not_show_values_of_the_same_name() -> None:
    runs = make_runs(run("Aa1", 0.9, seed=2), run("Bb2", 0.8, seed=1, training={"seed": 2}))
    asked = read_filter(said(where=[one("seed", "=", "2")]), "Which runs have seed 2?", runs)
    assert [c.field for c in asked.where] == ["seed"] and asked.show == []
