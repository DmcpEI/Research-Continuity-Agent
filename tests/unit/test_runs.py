"""The user's runs as records, and what is worked out from them (step 68)."""

from __future__ import annotations

import json
import random
from decimal import Decimal

import pytest

from rca.retrieval.runs import Condition, RunQuery, Runs, as_number, better, state_of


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


def run(name: str, score: object = None, of: str = "score", **more: object) -> dict:
    metrics = {} if score is None else {"metrics": {of: score}}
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


def test_no_value_of_a_file_takes_the_name_of_another() -> None:
    draw = random.Random(68)
    groups = ["config", "params", "metrics", "results", "metadata"]
    for _ in range(300):
        files = []
        for at in range(3):
            data: dict = {"name": f"R{at}"}
            for number in range(draw.randint(1, 5)):
                key = draw.choice(["loss", "Loss", "lr"])
                group = draw.choice([None, *groups])
                (data if group is None else data.setdefault(group, {}))[key] = number
            files.append(data)
        for one in make_runs(*files).runs:
            data = next(data for data in files if data["name"] == one.name)
            count = sum(len(v) if isinstance(v, dict) else 1 for v in data.values())
            assert len(one.values) == count, files


def test_a_setting_of_that_name_does_not_part_what_was_measured() -> None:
    runs = make_runs(
        {"name": "A", "metrics": {"loss": 0.2}},
        {"name": "B", "results": {"Loss": 0.1}},
        {"name": "C", "config": {"loss": "mse"}, "results": {"loss": 0.3}},
        {"name": "D", "params": {"loss": "l1"}},
    )
    assert set(runs.fields) == {"name", "metrics.loss", "config.loss"}
    found = runs.compare(RunQuery(kind="best", measure="metrics.loss", order="lowest"))
    assert names(found.rows) == ["B", "A", "C"]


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
        ("score", ">=", "85", []),  # 85 is not 85%
        ("score", ">=", "1%", ["A", "B"]),
        ("latency_ms", "<", "2", []),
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


def test_the_course_of_a_run_does_not_push_out_its_result() -> None:
    history = [{"epoch": number, "loss": 1} for number in range(5000)]
    runs = make_runs(run("Curvy", 0.99, history=history), run("Plain", 0.95))
    found = runs.compare(BEST)
    assert names(found.best) == ["Curvy"] and not found.without and not runs.cut
    many = {f"value{number}": {"deep": number} for number in range(1500)}
    wide = make_runs(run("Wide", 0.99, aaa=many), run("Plain", 0.95))
    assert names(wide.compare(BEST).best) == ["Wide"] and wide.cut == ["Wide"]


def test_one_measure_has_one_name_whatever_group_or_case_each_run_uses() -> None:
    runs = make_runs(
        {"name": "A", "metrics": {"acc": 0.9}},
        {"name": "B", "results": {"Acc": 0.8}},
        {"name": "C", "acc": 0.95},
        {"name": "D", "metrics": {"acc": 0.99}},
    )
    found = runs.compare(RunQuery(kind="best", measure="acc", order="highest"))
    assert names(found.rows) == ["D", "C", "A", "B"]


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("FAILED: OOM", "failed"),
        ("timeout", "failed"),
        ("aborted by user", "failed"),
        ("falhou", "failed"),
        ("in progress", "running"),
        ("not finished", "running"),
        ("em curso", "running"),
        ("Completed.", "complete"),
        ("early stopped", "complete"),
        ("completed, no errors", "complete"),
        ("0 errors", "unknown"),
        ("not successful", "failed"),
        ("never finished", "running"),
        ("não concluído", "running"),
        ("done; errors=0", "complete"),
        ("done, error: none", "complete"),
        ("complete (previously failed)", "complete"),
        ("cluster", "unknown"),
    ],
)
def test_a_status_is_read_by_its_words(status: str, state: str) -> None:
    assert state_of(status) == state


@pytest.mark.parametrize(
    ("value", "number"),
    [("95%", "0.95"), ("0,95", "0.95"), ("-3", "-3"), ("1,234", None), ("1.2.3", None)]
    + [(text, None) for text in ("7e12345678", "1e9999999", "1e400")],
)
def test_a_number_written_as_text(value: str, number: str | None) -> None:
    assert as_number(value) == (None if number is None else as_number(number))


def test_large_numbers_and_shares_can_be_averaged() -> None:
    average = RunQuery(kind="average", measure="score")
    assert make_runs(run("A", 1e308), run("B", 1e308)).compare(average).average == "1e+308"
    assert make_runs(run("A", "95%"), run("B", "90%")).compare(average).average == "92.5%"
    assert make_runs(run("A", 10**400), run("B", 2)).compare(average).average == "2"


def test_two_values_of_one_condition_are_either() -> None:
    runs = make_runs(*(run(f"S{seed}", 1, seed=seed) for seed in (1, 2, 3)))
    where = [Condition(field="seed", value=value) for value in "12"]
    assert sorted(names(runs.compare(RunQuery(where=where)).rows)) == ["S1", "S2"]


def test_two_values_of_one_condition_stand_together_however_they_are_given() -> None:
    seed, score = ({"field": name, "value": "1"} for name in ("seed", "score"))
    query = RunQuery(where=[seed, score | {"op": "<"}, seed | {"value": "2"}, score | {"op": ">"}])
    assert [(c.field, c.op, c.value) for c in query.where] == [
        ("seed", "=", "1"), ("seed", "=", "2"), ("score", "<", "1"), ("score", ">", "1"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("measure", "values", "is_mixed"),
    [
        ("score", (0.89, 82), True),
        ("score", ("0,89", "82"), True),
        ("testAccuracy", (0.5, 1.5, 60), True),
        ("error_rate", (0.12, 11), True),
        ("f1", (0.89, 0.82), False),
        ("f1", (89, 82), False),
        ("f1", ("89%", 0.82), False),
        ("f1", (0, 1, 82), False),  # none that only a part of 1 can be
        ("accuracy", (0.8, 1.2), False),  # both low, of 100
        ("loss", (0.5, 12), False),
        ("latency_ms", (0.5, 82), False),
        ("time_to_success", (0.5, 12), False),
        ("score", (0.5, 3000), False),
        ("score", (-0.5, 0.5, 12), False),
        ("accuracy", (0.95, 9.2), False),  # 9.2 of 100 is as likely as another scale
        ("win_rate", (0.5, 52), True),
        ("top1", (0.76, 76.1), True),
        ("mAP50", (0.6, 61), True),
        ("mAP", (0.6, 61), True),
        ("test.map", (0.6, 61), True),
        ("map_size", (0.5, 20), False),
        ("map_accuracy_m", (0.05, 1.2), False),
        ("position_accuracy_mm", (0.5, 12), False),
        ("success_reward", (0.5, 10), False),
        ("score_threshold", (0.5, 50), False),
        ("learning_rate", (0.1, 10), False),
    ],
)
def test_a_share_on_two_scales_is_seen(measure: str, values: tuple, is_mixed: bool) -> None:
    runs = make_runs(*(run(f"R{at}", **{measure: value}) for at, value in enumerate(values)))
    found = runs.compare(RunQuery(kind="best", measure=measure, order="highest"))
    assert bool(found.scales) is is_mixed


def test_a_condition_is_checked_for_two_scales_too() -> None:
    """ "At least 85%" leaves out 0.89 when another run is written of 100."""
    runs = make_runs(run("Old", 90), run("New", 0.89), run("Low", 20))
    where = [Condition(field="score", op=">=", value="85%")]
    found = runs.compare(RunQuery(kind="count", where=where))
    [scales] = found.scales
    assert (names(found.rows), names(scales.of_one)) == (["Old"], ["New"])
    assert sorted(names(scales.of_hundred)) == ["Low", "Old"]


@pytest.mark.parametrize(
    "query",
    [
        RunQuery(kind="best", measure="score", where=[
            {"field": "split", "value": "test"}, {"field": "score", "op": ">", "value": "0.5"}]),
        RunQuery(kind="average", measure="score", runs=["src:experiment/r0", "src:experiment/r1"]),
        RunQuery(where=[{"field": "split", "value": "test"}]),
    ],
)  # fmt: skip
def test_a_run_that_is_not_compared_is_not_on_another_scale(query: RunQuery) -> None:
    runs = make_runs(
        run("A", 0.89, split="test"), run("B", 0.85, split="test"), run("C", 82, split="train"),
        run("D", 82, split="val", status="failed"),
    )  # fmt: skip
    found = runs.compare(query)
    assert sorted(names(found.rows)) == ["A", "B"] and not found.scales


def test_two_scales_are_seen_in_all_that_is_shown() -> None:
    runs = make_runs(run("A", 0.9, seed=1), run("B", 88, seed=2), run("C", 82, status="failed"))
    two = ["src:experiment/r0", "src:experiment/r1"]
    for query in (RunQuery(show=["score"]), RunQuery(runs=two), RunQuery(kind="compare", runs=two)):
        assert [scales.field for scales in runs.compare(query).scales] == ["score"]
    # Nothing is compared or shown: no value to go by, or only a count.
    for query in (RunQuery(kind="best"), RunQuery(kind="count", show=["score"])):
        assert not runs.compare(query).scales
    [scales] = runs.compare(RunQuery(kind="best", measure="score")).scales
    assert names(scales.of_hundred) == ["B"]  # the failed one is not compared


def test_a_kept_query_finds_a_value_by_the_name_it_had() -> None:
    before = [run("A", 0.86), {"name": "B", "results": {"score": 0.99}}]
    more = {"name": "C", "config": {"score": "x"}, "results": {"score": 0.5}}
    old = RunQuery(
        kind="best",
        measure="score",
        show=["score"],
        where=[Condition(field="score", op=">", value="0")],
    )
    found = make_runs(*before, more).compare(old)
    assert names(found.best) == ["B"] and found.query.measure == "metrics.score"
    assert names(make_runs(*before).compare(found.query).best) == ["B"]
    gone = RunQuery(kind="best", measure="nothing")
    assert make_runs(*before).compare(gone).query.measure == "nothing"


def test_a_value_in_no_group_is_what_was_measured() -> None:
    runs = make_runs(
        run("Bare") | {"score": 0.99}, run("M", 0.86), run("S", config={"score": "x"}, results={"score": 0.1})
    )  # fmt: skip
    found = runs.compare(RunQuery(kind="best", measure="score", order="highest"))
    assert (names(found.rows), names(found.best)) == (["Bare", "M", "S"], ["Bare"])
    assert set(runs.fields) - {"name", "status"} == {"score", "config.score"}


def test_flat_settings_are_one_value_with_grouped_ones() -> None:
    runs = make_runs({"name": "A", "epochs": 10}, {"name": "B", "config": {"epochs": 20}})
    assert len(runs.compare(RunQuery(kind="average", measure="epochs")).rows) == 2


@pytest.mark.parametrize(
    ("kept", "files"),
    [
        # A setting that has the only name left is not the loss that was asked for, nor the reverse.
        ("metrics.loss", [{"config": {"loss": 0.7}}, {"config": {"loss": 0.5}}]),
        ("config.epochs", [{"results": {"epochs": 12}}, {"results": {"epochs": 10}}]),
        # It can be either, so it is neither.
        (
            "epochs",
            [{"config": {"epochs": 50}}, {"config": {"epochs": 9}, "results": {"epochs": 7}}],
        ),
    ],
)
def test_a_kept_name_is_never_read_as_another_value(kept: str, files: list[dict]) -> None:
    runs = make_runs(*({"name": f"R{at}", **data} for at, data in enumerate(files)))
    assert runs.compare(RunQuery(kind="average", measure=kept)).rows == []
    where = [Condition(field=kept, op=">=", value="0")]
    assert runs.compare(RunQuery(where=where)).rows == []


def test_nothing_is_said_of_files_that_were_not_chosen() -> None:
    whole = {"src:experiment/a": ("A", [("chk:experiment/a:0000", '{"score": 1}')])}
    broken = {"src:experiment/b": ("B", [("chk:experiment/b:0000", "{")])}
    long = json.dumps({f"v{at}": at for at in range(1200)})
    cut = {"src:experiment/c": ("C", [("chk:experiment/c:0000", long)])}
    runs = Runs(whole | broken | cut, only={"src:experiment/a"})
    assert (names(runs.runs), runs.unread, runs.cut) == (["A"], [], [])
    assert set(runs.fields) == {"score"}
    everything = Runs(whole | broken | cut)
    assert (everything.unread, everything.cut) == (["B"], ["C"])


def test_a_count_is_of_runs_whatever_they_have() -> None:
    runs = make_runs(run("A", 1), run("B"), run("C", 2, status="failed"))
    found = runs.compare(RunQuery(kind="count", measure="score"))
    assert len(found.rows) == 3 and found.query.measure is None


def test_values_that_differ_by_a_sign_are_two() -> None:
    runs = make_runs(run("A", language="C"), run("B", language="C++"))
    where = [Condition(field="language", value="C")]
    assert names(runs.compare(RunQuery(where=where)).rows) == ["A"]


@pytest.mark.parametrize("now", [0, 100, 150, 400])
def test_a_run_is_read_whole_after_the_overlap_setting_changed(now: int) -> None:
    text = json.dumps({"name": "A", "notes": [f"line {n}" for n in range(300)], "z": 7}, indent=2)
    passages = [(f"chk:{at}", text[at : at + 650]) for at in range(0, len(text), 500)]
    assert Runs({"src:experiment/a": ("A", passages)}, now).runs[0].values["z"] == 7


def test_a_curve_does_not_fill_the_list_of_values() -> None:
    runs = make_runs(run("A", 1, curve=[{"step": step, "loss": 1} for step in range(5000)]))
    assert len(runs.runs[0].values) <= 300


@pytest.mark.parametrize(
    "name",
    [
        "latency_ms",
        "test.loss",
        "error_rate",
        "collisions",
        "time_s",
        "nll",
        "valLoss",
        "latencyMs",
    ],
)
def test_less_is_better_for(name: str) -> None:
    assert better(name) == "lowest"


@pytest.mark.parametrize(
    "name",
    [
        "accuracy",
        "f1",
        "grasp_success",
        "terms",
        "items",
        "error_free_rate",
        "memory_accuracy",
        "tokens_per_sec",
        "images/s",
    ],
)
def test_more_is_better_for(name: str) -> None:
    assert better(name) != "lowest"


def test_comparisons_equal_a_second_calculation() -> None:
    """300 random sets of runs, worked out again with Decimal from the files' own text. Of a
    reward, which can be 0.4 and 9: as a score those are two scales, and have no best."""
    chance = random.Random(68)
    for _ in range(300):
        files = [
            run(
                f"Run {number}",
                chance.choice([None, round(chance.random(), 3), chance.randint(0, 9)]),
                "reward",
                split=chance.choice(["a", "b"]),
                status=chance.choice(["complete", "complete", "failed"]),
            )
            for number in range(chance.randint(1, 12))
        ]
        runs, order = make_runs(*files), chance.choice(["highest", "lowest"])
        where = [Condition(field="split", value="a")] if chance.random() < 0.5 else []
        good = {
            data["name"]: Decimal(json.dumps(data["metrics"]["reward"]))
            for data in files
            if data["status"] == "complete" and "metrics" in data
            if not where or data["split"] == "a"
        }
        found = runs.compare(RunQuery(kind="best", measure="reward", order=order, where=where))
        end = (max if order == "highest" else min)(good.values(), default=None)
        assert set(names(found.best)) == {name for name, score in good.items() if score == end}
        values = [good[name] for name in names(found.rows)]
        assert values == sorted(good.values(), reverse=order == "highest")
        average = runs.compare(RunQuery(kind="average", measure="reward", where=where)).average
        if good:
            assert abs(Decimal(average) - sum(good.values()) / len(good)) <= Decimal("0.05")
        else:
            assert average is None
