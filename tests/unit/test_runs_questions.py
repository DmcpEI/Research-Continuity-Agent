"""The answers eval/runs_questions.json expects, worked out again from the files (step 68)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = json.loads((ROOT / "eval" / "runs_questions.json").read_text(encoding="utf-8"))


def files(split: str) -> list[dict]:
    folder = ROOT / "eval" / "runs_fixture" / split
    read = [yaml.safe_load(path.read_text(encoding="utf-8")) for path in sorted(folder.iterdir())]
    assert len(read) == 9
    return read


def value(run: dict, path: str) -> object:
    for name in path.split("."):
        run = run.get(name) if isinstance(run, dict) else None
    return run


def reference(split: str, path: str, low: bool = False, **where: object) -> tuple[str, object]:
    """The first finished run by one value, with a plain loop and nothing of RCA."""
    best = None
    for run in files(split):
        status = run.get("status") or run.get("state")
        found = value(run, path)
        if status not in ("complete", "finished") or found is None:
            continue
        if any(value(run, name.replace("__", ".")) != one for name, one in where.items()):
            continue
        if best is None or (found < best[1] if low else found > best[1]):
            best = (run["name"], found)
    assert best is not None
    return best


@pytest.mark.parametrize(
    ("question", "path", "low", "where"),
    [
        ("dev-01", "metrics.grasp_success", False, {}),
        ("dev-02", "metrics.grasp_success", False, {"metadata__split": "unseen_mugs"}),
        ("dev-03", "metrics.latency_ms", True, {}),
        ("dev-04", "metrics.latency_ms", True, {"metadata__camera": "wrist"}),
        ("dev-10", "metrics.collisions", True, {}),
        ("dev-11", "metrics.latency_ms", True, {"metadata__camera": "overhead"}),
        ("test-01", "results.test.f1", False, {}),
        ("test-02", "results.dev.f1", False, {}),
        ("test-03", "results.test.f1", False, {"config__model": "small-encoder"}),
        ("test-04", "results.train_minutes", True, {}),
        ("test-09", "results.test.accuracy", False, {}),
    ],
)
def test_the_expected_best_run_is_right(question: str, path: str, low: bool, where: dict) -> None:
    expected = next(one for one in QUESTIONS if one["id"] == question)
    name, found = reference(expected["split"], path, low, **where)
    assert expected["runs"] == [name] and expected["values"] == [str(found)]


def test_the_questions_name_runs_that_exist() -> None:
    for one in QUESTIONS:
        known = {run["name"] for run in files(one["split"])}
        assert set(one["runs"]) | set(one["wrong"]) <= known, one["id"]


def test_each_run_has_the_value_its_file_gives() -> None:
    for one in QUESTIONS:
        texts = {run["name"]: json.dumps(run, default=str) for run in files(one["split"])}
        for name, number in one.get("of", {}).items():
            assert name in one["runs"] and f": {number}" in texts[name], one["id"]
        if one.get("ranked"):
            numbers = [float(one["of"][name]) for name in one["runs"]]
            assert numbers == sorted(numbers, reverse=True)


def grader(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "eval" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("reply", "is_right"),
    [
        ("**Falcon** has the higher score: **0.86** [[a]], against **0.82** for **Swift**. "
         "The difference is **0.04**.", True),
        ("| Run | score |\n| Falcon [[a]] | 0.86 |\n| Swift | 0.82 |\n\nThat is 0.04.", True),
        ("Falcon has a higher success than Swift: 0.86 against 0.82, or 0.04 more.", True),
        ("Falcon and Swift scored 86% and 82%, respectively: 0.04 apart.", True),
        ("| | Falcon | Swift |\n| score | 0.86 | 0.82 |\n\nThat is 0.04.", True),
        ("Falcon did better than Swift. Swift had 0.82, while Falcon had 0.86: 0.04.", True),
        ("Falcon did better than Swift: Swift scored **0.86** and Falcon **0.82**, 0.04.", False),
        ("Falcon scored 0.82, Swift scored 0.86 and won by 0.04.", False),
        ("Falcon scored 0.82 and Swift scored 0.86, a difference of 0.04.", False),
        ("Falcon and Swift scored 0.82 and 0.86, respectively: 0.04 apart.", False),
        ("| Run | score |\n| Falcon | 0.82 |\n| Swift | 0.86 |\n\nThat is 0.04.", False),
    ],
)  # fmt: skip
def test_the_grade_needs_each_value_at_its_run(reply: str, is_right: bool) -> None:
    question = next(one for one in QUESTIONS if one["id"] == "dev-05")
    assert grader("run_runs").grade(question, reply, ["Falcon", "Swift"], []) is is_right


def test_the_grade_of_a_ranking_needs_its_order() -> None:
    question = next(one for one in QUESTIONS if one["id"] == "dev-09")
    rows = [f"| {name} | {number} |" for name, number in question["of"].items()]
    grade = grader("run_runs").grade
    assert grade(question, "\n".join(rows), question["runs"], [])
    assert not grade(question, "\n".join(rows[::-1]), question["runs"], [])


@pytest.mark.parametrize("more", [{}, {"refused": True}])
def test_an_answer_that_gives_a_dropped_entry_as_current_is_not_right(more: dict) -> None:
    run_entries = grader("run_entries")
    entries = [{"key": "new", "status": "decided"}, {"key": "old", "status": "dropped"}]
    question = {"cites": ["new"], "says": ["foam"], **more}
    both = "".join(f"[[src:entry/{run_entries.own_id('dev', key)}]]" for key in ("new", "old"))
    said = {"outcome": "not_found" if more else "answered"}
    for reply, is_right in (
        (f"Foam {both}.", False),
        (f"Foam, after you dropped it {both}.", True),
    ):
        graded = run_entries.grade(question, said | {"answer": reply}, entries, "dev")
        assert (graded["good"], graded["stale"]) == (is_right, not is_right)


def test_an_answer_that_says_no_to_a_dropped_entry_is_right() -> None:
    run_entries = grader("run_entries")
    entries = [{"key": "stickers", "status": "dropped"}]
    question = {"cites": ["stickers"], "says": ["decided against|did(?: not|n’t)"]}
    cited = f"[[src:entry/{run_entries.own_id('dev', 'stickers')}]]"
    for said in ("No, you decided against the stickers", "No, you didn’t go on with them"):
        answer = {"outcome": "answered", "answer": f"{said} {cited}."}
        assert run_entries.grade(question, answer, entries, "dev")["good"], said
    answer = {"outcome": "answered", "answer": f"Yes, only those, and you do not use tape {cited}."}
    assert run_entries.grade(question, answer, entries, "dev")["stale"]


def test_the_grade_needs_the_right_run_first_and_its_number() -> None:
    run_runs = grader("run_runs")
    question = {"kind": "runs", "runs": ["Falcon 2"], "values": ["0.88"], "wrong": []}
    known = ["Falcon", "Falcon 2", "Kite"]
    assert run_runs.grade(question, "Falcon 2 leads with 88%, then Falcon.", known, [])
    assert not run_runs.grade(question, "Falcon leads, then Falcon 2 with 0.88.", known, [])
    assert not run_runs.grade(question, "Falcon 2 leads with 0.8.", known, [])
    paper = {"kind": "paper", "runs": [], "values": [], "wrong": ["Kite"]}
    assert not run_runs.grade(paper, "It is 3.", known, ["chk:experiment/kite:0000"])
    assert run_runs.grade(paper, "It is 3.", known, ["chk:pdf/a:0000"])
