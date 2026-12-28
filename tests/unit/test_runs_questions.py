"""The answers eval/runs_questions.json expects, worked out again from the files (step 68)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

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


def test_the_grade_needs_the_right_run_first_and_its_number() -> None:
    spec = importlib.util.spec_from_file_location("run_runs", ROOT / "eval" / "run_runs.py")
    run_runs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_runs)
    question = {"kind": "runs", "runs": ["Falcon 2"], "values": ["0.88"], "wrong": []}
    known = ["Falcon", "Falcon 2", "Kite"]
    assert run_runs.grade(question, "Falcon 2 leads with 88%, then Falcon.", known, [])
    assert not run_runs.grade(question, "Falcon leads, then Falcon 2 with 0.88.", known, [])
    assert not run_runs.grade(question, "Falcon 2 leads with 0.8.", known, [])
    paper = {"kind": "paper", "runs": [], "values": [], "wrong": ["Kite"]}
    assert not run_runs.grade(paper, "It is 3.", known, ["chk:experiment/kite:0000"])
    assert run_runs.grade(paper, "It is 3.", known, ["chk:pdf/a:0000"])
