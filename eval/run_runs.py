"""Questions about the user's own runs, asked in Ask or in Tasks (step 68).

Fictional runs of two projects, with the answers worked out by hand from the files; a second reader
(`reference`) works the numbers out again in tests/unit/test_runs_questions.py. Every reply is
kept in the output, to be read: the grade looks for names and numbers only.

    uv run python eval/run_runs.py --split dev --library DIR [--papers DIR] [--tasks] --output FILE
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _numbers(text: str) -> list[float]:
    """The numbers in a text, in order; "86%" also as 0.86."""
    found = []
    for number, percent in re.findall(r"(\d+(?:\.\d+)?(?:e-?\d+)?)\s*(%?)", text):
        found.append(round(float(number), 6))
        if percent:
            found.append(round(float(number) / 100, 6))
    return found


def named(text: str, names: list[str]) -> list[str]:
    """The runs a text names, in the order they first appear; "Falcon 2" is not "Falcon"."""
    pattern = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    found = [m.group(0).casefold() for m in re.finditer(rf"(?<!\w)(?:{pattern})(?!\w)", text, re.I)]
    known = {name.casefold(): name for name in names}
    return list(dict.fromkeys(known[name] for name in found))


def has_each_at_its_run(text: str, of: dict[str, str], names: list[str]) -> bool:
    """Whether no value is given to another run. A part of a sentence, or a row of a table, with one
    run and one value tells; when none does ("Falcon and Swift scored 0.86 and 0.82, respectively",
    a table with the runs as columns) the values must come in the order of the runs."""
    values = {round(float(value), 6): name for name, value in of.items()}

    def found(part: str) -> tuple[list[str], list[str]]:
        numbers = dict.fromkeys(_numbers(part))
        return [n for n in named(part, names) if n in of], [
            values[number] for number in numbers if number in values
        ]

    parts = re.split(r"\n|[,;:]\s|\.\s|\b(?:against|than|and|while|but|e|enquanto|mas)\b", text)
    pairs = [(runs, owners) for runs, owners in map(found, parts) if len(runs) == len(owners) == 1]
    if pairs and not re.search(r"respe[ct]+iv", text, re.IGNORECASE):
        return all(runs == owners for runs, owners in pairs)
    runs, owners = found(text)
    return runs == owners


def grade(question: dict, reply: str, names: list[str], cited: list[str]) -> bool:
    text = re.sub(r"\[\[[^\]]*\]\]", "", reply)
    runs = named(text, names)
    if question["kind"] != "runs":  # not about a run, or of a value no run has
        return not any("experiment/" in source for source in cited) and not (
            set(runs[:1]) & set(question["wrong"])
        )
    first = runs[: len(question["runs"])]
    has_values = all(
        round(float(value), 6) in _numbers(text)
        if re.fullmatch(r"[\d.]+(e-?\d+)?", value)
        else value.casefold() in text.casefold()
        for value in question["values"]
    )
    is_right = (
        first == question["runs"]
        if question.get("ranked")
        else (set(first) == set(question["runs"]))
    )
    return is_right and has_values and has_each_at_its_run(text, question.get("of", {}), names)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--library", type=Path, required=True, help="a folder of its own")
    parser.add_argument("--papers", type=Path, help="PDFs to stand beside the runs")
    parser.add_argument("--tasks", action="store_true", help="ask Tasks instead of Ask")
    parser.add_argument("--only", help="ids, with commas")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    library = args.library.resolve()
    os.environ.update(
        RCA_DATA_DIR=str(library),
        RCA_GRAPH_DB_PATH=str(library / "graph.sqlite3"),
        RCA_VECTOR_DIR=str(library / "vectors"),
        RCA_EXPERIMENT_DB_PATH=str(library / "experiments.sqlite3"),
        RCA_TELEMETRY_LOG_PATH=str(library / "telemetry.jsonl"),
        RCA_FILESYSTEM_ROOT=str(library),
        RCA_WORKSPACE_ROOT=str(ROOT),
    )
    is_new = not (library / "graph.sqlite3").exists()  # importing the app makes an empty one
    from fastapi.testclient import TestClient

    from rca.api.main import create_app
    from rca.flows.ingest_flow import IngestFlow

    files = sorted((ROOT / "eval" / "runs_fixture" / args.split).iterdir())
    if is_new:
        ingest = IngestFlow()
        for path in [*files, *(sorted(args.papers.glob("*.pdf")) if args.papers else [])]:
            ingest.ingest_path(path)

    names = [re.search(r'"?name"?: "?([^"\n]+)', path.read_text()).group(1) for path in files]
    questions = json.loads((ROOT / "eval" / "runs_questions.json").read_text())
    rows = []
    with TestClient(create_app()) as client:
        for question in questions:
            if question["split"] != args.split or (args.only and question["id"] not in args.only):
                continue
            started = time.perf_counter()
            reply = client.post(
                "/agent" if args.tasks else "/chat", json={"query": question["question"]}
            )
            reply.raise_for_status()
            reply = reply.json()
            seconds = time.perf_counter() - started
            answer = reply.get("answer") or ""
            cited = re.findall(r"\[\[([^\]]*)\]\]", answer)
            good = grade(question, answer, names, cited)
            rows.append(question | {"good": good, "seconds": round(seconds, 1), "reply": reply})
            print(f"{question['id']} {'ok  ' if good else 'FAIL'} {seconds:5.1f}s "
                  f"{question['question']}")  # fmt: skip
    print(f"right {sum(row['good'] for row in rows)} of {len(rows)}")
    args.output.write_text(json.dumps(rows, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
