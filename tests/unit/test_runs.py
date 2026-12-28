"""The user's runs as records, and what is worked out from them (step 68)."""

from __future__ import annotations

import json
import random
from decimal import Decimal

import pytest

from rca.retrieval.runs import Condition, RunQuery, Runs, less_is_better


def make_runs(*files: dict, size: int = 10**9) -> Runs:
    """Runs as the library stores them: pretty JSON, cut in passages that share 40 characters."""
    stored = {}
    for number, data in enumerate(files):
        text = json.dumps(data, indent=2, sort_keys=True)
        starts = range(0, max(len(text) - 40, 1), size)
        passages = [
            (f"chk:experiment/r{number}:{place:04d}", text[start : start + size + 40])
            for place, start in enumerate(starts)
        ]
        stored[f"src:experiment/r{number}"] = (data.get("name", f"r{number}"), passages)
    return Runs(stored, overlap=40)


def run(name: str, score: object = None, **more: object) -> dict:
    metrics = {} if score is None else {"metrics": {"score": score}}
    return {"name": name, "status": "complete", **metrics, **more}


def names(found: list) -> list[str]:
    return [one.name for one in found]


BEST = RunQuery(kind="best", measure="score", order="highest")


def test_a_value_has_the_shortest_name_that_no_other_value_has() -> None:
    runs = make_runs(
        {"name": "A", "results": {"dev": {"f1": 1}, "test": {"f1": 2}}, "config": {"seed": 3}},
        {"name": "B", "config": {"loss": 0.5}, "results": {"loss": 0.1}},
    )
    assert set(runs.fields) == {"name", "dev.f1", "test.f1", "seed", "config.loss", "results.loss"}


@pytest.mark.parametrize(
    ("said", "state"),
    [
        ({"status": "completed"}, "complete"),
        ({"State": "Finished"}, "complete"),
        ({"state": "CRASHED"}, "failed"),
        ({"metadata": {"status": "running"}}, "running"),
        ({}, "unknown"),
        ({"status": None}, "unknown"),
        ({"status": "odd"}, "unknown"),
    ],
)
def test_status_is_read_from_its_usual_names(said: dict, state: str) -> None:
    assert make_runs({"name": "A", **said}).runs[0].state == state


def test_the_best_run_is_not_one_that_failed_or_is_still_going() -> None:
    runs = make_runs(
        run("Low", 0.5),
        run("High", 0.8),
        run("Broken", 0.97, status="failed"),
        run("Going", 0.9, status="running"),
        run("Unsaid", 0.7, status=None),
        run("Empty"),
    )
    found = runs.compare(BEST)
    assert names(found.best) == ["High"]
    assert names(found.rows) == ["High", "Unsaid", "Low"]
    assert sorted(names(found.unfinished)) == ["Broken", "Going"]
    assert names(found.without) == ["Empty"]
    also = runs.compare(BEST.model_copy(update={"unfinished": True}))
    assert names(also.best) == ["Broken"] and not also.unfinished


def test_a_failed_run_counts_when_it_is_named_or_asked_for() -> None:
    runs = make_runs(run("A", 0.5), run("Broken", 0.9, status="crashed"))
    named = runs.compare(BEST.model_copy(update={"runs": ["src:experiment/r1"]}))
    assert names(named.rows) == ["Broken"]
    asked = Condition(field="status", value="failed")
    assert names(runs.compare(BEST.model_copy(update={"where": [asked]})).rows) == ["Broken"]


def test_equal_runs_are_both_the_best_whatever_way_the_number_is_written() -> None:
    runs = make_runs(run("A", 0.5), run("B", "5e-1"), run("C", 0.50), run("D", 0.4))
    assert sorted(names(runs.compare(BEST).best)) == ["A", "B", "C"]


@pytest.mark.parametrize("score", [True, "n/a", None, float("nan"), float("inf"), {"a": 1}])
def test_what_is_no_number_is_not_compared(score: object) -> None:
    runs = make_runs(run("A", 0.5), {"name": "B", "metrics": {"score": score}})
    found = runs.compare(BEST)
    assert names(found.best) == ["A"] and names(found.without) == ["B"]


def test_zero_is_a_value() -> None:
    runs = make_runs(run("A", 0), run("B", 3))
    assert names(runs.compare(RunQuery(kind="best", measure="score", order="lowest")).best) == ["A"]


def test_average_and_difference_are_exact() -> None:
    runs = make_runs(run("A", 0.86), run("B", 0.82))
    asked = RunQuery(kind="compare", measure="score", order="highest")
    assert runs.compare(asked).apart == "0.04"
    assert runs.compare(asked.model_copy(update={"kind": "average"})).average == "0.84"
    thirds = make_runs(run("A", 1), run("B", 1), run("C", 2))
    assert thirds.compare(RunQuery(kind="average", measure="score")).average == "1.3"


@pytest.mark.parametrize(
    ("field", "op", "value", "expected"),
    [
        ("score", ">=", "85%", ["A"]),
        ("score", ">=", "85", ["A"]),
        ("score", "<", "0.86", ["B"]),
        ("score", "=", "0.860", ["A"]),
        ("split", "=", "Unseen mugs", ["A"]),
        ("split", "!=", "unseen_mugs", ["B"]),
        ("lr", "=", "0.00002", ["A"]),
        ("latency_ms", ">", "100", ["B"]),
        ("status", "=", "finished", ["A", "B"]),
        ("date", ">=", "2026-10-02", ["B"]),
        ("nothing", "!=", "1", []),
        ("split", ">", "a", []),
    ],
)
def test_conditions(field: str, op: str, value: str, expected: list[str]) -> None:
    runs = make_runs(
        run("A", 0.86, split="unseen_mugs", lr="2e-5", latency_ms=90, date="2026-10-01"),
        run("B", 0.82, split="training", lr="1e-5", latency_ms=120, date="2026-10-02T08:00:00"),
    )
    found = runs.compare(RunQuery(where=[Condition(field=field, op=op, value=value)]))
    assert sorted(names(found.rows)) == expected


def test_a_value_the_run_does_not_have_meets_no_condition() -> None:
    runs = make_runs(run("A", split="x"), run("B"))
    found = runs.compare(RunQuery(where=[Condition(field="split", op="!=", value="y")]))
    assert names(found.rows) == ["A"]


def test_dates_are_compared_in_utc() -> None:
    runs = make_runs(
        run("Lisbon", started="2026-07-01T00:30:00+01:00"),  # 23:30 the day before
        run("Utc", started="2026-06-30T23:45:00Z"),
        run("Naive", started="2026-06-30T23:40:00"),
    )
    assert names(runs.runs) == ["Utc", "Naive", "Lisbon"]
    asked = RunQuery(kind="best", measure="started", order="lowest")
    assert names(runs.compare(asked).best) == ["Lisbon"]


def test_it_is_said_when_runs_were_not_measured_on_the_same() -> None:
    runs = make_runs(run("A", 1, split="test"), run("B", 2, split="train"), run("C", 3))
    [difference] = runs.compare(BEST).differ
    assert difference.field == "split"
    assert difference.runs == {"test": ["A"], "train": ["B"], "not given": ["C"]}
    assert not make_runs(run("A", 1, split="t"), run("B", 2, split="t")).compare(BEST).differ


def test_two_runs_of_one_name_can_be_told_apart() -> None:
    assert sorted(names(make_runs(run("A", 1), run("A", 2)).runs)) == ["A (r0)", "A (r1)"]


def test_a_run_of_many_passages_is_read_whole_and_cited_where_the_value_is() -> None:
    long = run("Long", 0.9, notes=[f"line {number} of the log" for number in range(300)])
    runs = make_runs(long, size=500)
    assert runs.runs[0].values["score"] == 0.9
    assert '"score": 0.9' in runs.passage_with(runs.runs[0], "score")[1]
    assert runs.passage_with(runs.runs[0], None)[0].endswith(":0000")


def test_a_run_that_cannot_be_read_is_named_and_the_others_still_count() -> None:
    stored = {
        "src:experiment/a": ("A", [("chk:experiment/a:0000", '{"score": 1}')]),
        "src:experiment/b": ("B", [("chk:experiment/b:0000", '{"score": ')]),
        "src:experiment/c": ("C", [("chk:experiment/c:0000", "[1, 2]")]),
    }
    runs = Runs(stored)
    assert names(runs.runs) == ["A"] and runs.unread == ["B", "C"]


def test_a_curve_does_not_fill_the_list_of_values() -> None:
    runs = make_runs(run("A", 1, curve=[{"step": step, "loss": 1} for step in range(5000)]))
    assert len(runs.runs[0].values) <= 300


@pytest.mark.parametrize("name", ["latency_ms", "test.loss", "error_rate", "collisions", "time_s"])
def test_less_is_better_for(name: str) -> None:
    assert less_is_better(name)


@pytest.mark.parametrize("name", ["accuracy", "f1", "grasp_success", "terms", "items", "runtimes"])
def test_more_is_better_for(name: str) -> None:
    assert not less_is_better(name)


def test_comparisons_equal_a_second_calculation() -> None:
    """300 random sets of runs, worked out again with Decimal from the files' own text."""
    chance = random.Random(68)
    for _ in range(300):
        files = [
            run(
                f"Run {number}",
                chance.choice([None, round(chance.random(), 3), chance.randint(0, 9)]),
                split=chance.choice(["a", "b"]),
                status=chance.choice(["complete", "complete", "failed"]),
            )
            for number in range(chance.randint(1, 12))
        ]
        runs, order = make_runs(*files), chance.choice(["highest", "lowest"])
        where = [Condition(field="split", value="a")] if chance.random() < 0.5 else []
        good = {
            data["name"]: Decimal(json.dumps(data["metrics"]["score"]))
            for data in files
            if data["status"] == "complete" and "metrics" in data
            if not where or data["split"] == "a"
        }
        found = runs.compare(RunQuery(kind="best", measure="score", order=order, where=where))
        end = (max if order == "highest" else min)(good.values(), default=None)
        assert set(names(found.best)) == {name for name, score in good.items() if score == end}
        values = [good[name] for name in names(found.rows)]
        assert values == sorted(good.values(), reverse=order == "highest")
        average = runs.compare(RunQuery(kind="average", measure="score", where=where)).average
        if good:
            assert abs(Decimal(average) - sum(good.values()) / len(good)) <= Decimal("0.05")
        else:
            assert average is None
