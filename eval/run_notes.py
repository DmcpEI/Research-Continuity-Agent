"""Questions about a researcher's own notes, English and Portuguese (step 66c).

Fictional notes in eval/notes_fixture/<split>/ stand in a library of their own beside three runs and
two papers. Each question of eval/notes_questions.json has the words its answer must hold and a
piece of the note it comes from, so that these are told apart: was the passage read, is the answer
right, was it shown, and does what it cites hold the evidence. "dev" is for working on, "test" only
for the last measurement of a step.

    uv run python eval/run_notes.py --split dev --library /tmp/notes-lib --papers DIR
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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RUNS = {
    "Falcon": ({"grasp_success": 0.86, "latency_ms": 220}, "unseen_mugs"),
    "Swift": ({"grasp_success": 0.82, "latency_ms": 135}, "unseen_mugs"),
    "Kite": ({"grasp_success": 0.94, "latency_ms": 112}, "training_mugs"),
}
_NUMBERED = re.compile(r"\[\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]\]")


def grade(question: dict, reply: str, answer: dict, texts: list[str]) -> dict:
    """texts: the passages the model read, in the order of their numbers; reply: what it wrote."""

    def holds(text: str) -> bool:
        flat = " ".join(text.split())
        return any(evidence in flat for evidence in question["evidence"])

    right = {n for n, text in enumerate(texts, 1) if holds(text)}
    named = {int(n) for run in _NUMBERED.findall(reply) for n in run.split(",")}
    shown = [p["text"] for c in answer["citations"] for p in c["passages"]]
    words = [word.casefold() for word in question["keywords"]]
    is_right = all(word in reply.casefold() for word in words)
    is_shown = answer["outcome"] in ("answered", "partial")
    return {
        "read": bool(right),
        "right": is_right,
        "model_cited_right": bool(right & named),
        "shown": is_shown,
        "right_but_refused": is_right and bool(right) and not is_shown,
        "cites_evidence": is_shown and any(map(holds, shown)),
        "cites_only_evidence": is_shown and bool(shown) and all(map(holds, shown)),
        "good": is_shown and is_right and any(map(holds, shown)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--library", type=Path, required=True, help="A folder of its own.")
    parser.add_argument("--papers", type=Path, help="A folder with PDFs to stand beside the notes.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    library = args.library.resolve()
    os.environ.update(
        RCA_DATA_DIR=str(library),
        RCA_GRAPH_DB_PATH=str(library / "graph.sqlite3"),
        RCA_VECTOR_DIR=str(library / "vectors"),
        RCA_EXPERIMENT_DB_PATH=str(library / "experiments.sqlite3"),
        RCA_TELEMETRY_LOG_PATH=str(library / "telemetry.jsonl"),
    )
    from rca.flows.generate_flow import GenerateFlow
    from rca.flows.ingest_flow import IngestFlow

    if not (library / "graph.sqlite3").exists():
        files = library / "files"
        files.mkdir(parents=True)
        for name, (metrics, split) in RUNS.items():
            run = {"name": name, "status": "complete", "metrics": metrics}
            (files / f"{name}.json").write_text(json.dumps(run | {"metadata": {"split": split}}))
        notes = sorted((ROOT / "eval" / "notes_fixture" / args.split).glob("*.md"))
        ingest = IngestFlow()
        papers = sorted(args.papers.glob("*.pdf")) if args.papers else []
        for path in [*notes, *sorted(files.iterdir()), *papers]:
            ingest.ingest_path(path)

    flow = GenerateFlow()
    call, seen = flow._answer_call, {}

    def noted(messages, on_token):
        reply = call(messages, on_token)
        seen["reply"] = reply.text
        return reply

    flow._answer_call = noted
    rows = []
    for question in json.loads((ROOT / "eval" / "notes_questions.json").read_text()):
        if question["split"] != args.split:
            continue
        seen.clear()
        started = time.perf_counter()
        answer = flow.generate_answer(question["question"])
        seconds = time.perf_counter() - started
        ids = answer.trace.context_node_ids
        nodes = [flow.retrieve_flow.graph_store.get_node(node_id) for node_id in ids]
        texts = [(node.text or "") if node else "" for node in nodes]
        got = answer.model_dump(mode="json", include={"outcome", "citations", "answer"})
        row = grade(question, seen.get("reply", ""), got, texts)
        rows.append(
            question | row | got | {"reply": seen.get("reply"), "context": ids} | {"s": seconds}
        )
        marks = "".join("x" if row[key] else "-" for key in ("read", "right", "shown", "good"))
        print(f"{question['id']} {marks} {seconds:4.1f}s {question['question']}", flush=True)
    keys = ("read", "right", "model_cited_right", "shown", "right_but_refused")
    for key in (*keys, "cites_evidence", "cites_only_evidence", "good"):
        print(f"{key:20} {sum(row[key] for row in rows)} of {len(rows)}")
    if args.output:
        args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
