"""Questions about the user's own decisions, ideas and questions, asked in Ask (step 72b-3).

Fictional entries of two projects beside fictional notes, runs and a few papers. The grade looks for
words and for which entry is cited; every reply is kept in the output, to be read.

    uv run python eval/run_entries.py --split dev --library DIR --papers DIR --output FILE
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_GONE = re.compile(
    r"taken back|took .{0,60}back|no longer|dropped|abandon|withdr|replace|instead"
    r"|voltou atrás|abandon|retirad|já não|deixad|desist"
    r"|decided against|(?:not|n[o'’]t) (?:go|going|continue|submit|submitting|to|on|play|played)\b"
    r"|g[ai]ven? up",
    re.IGNORECASE,
)
_NOTHING = re.compile(
    r"\bno (?:\w+ )?(?:decision|information|evidence|answer)|not (?:contain|mention|provide|include)"
    r"|open question|still open|not (?:yet )?(?:been )?answered",
    re.IGNORECASE,
)


def own_id(split: str, key: str) -> str:
    return uuid5(NAMESPACE_URL, f"rca-eval/{split}/{key}").hex


def grade(question: dict, answer: dict, entries: list[dict], split: str) -> dict:
    """Whether the reply says and cites what it should, and whether it cites an entry that was
    dropped or taken back without a word about it: that is never right."""
    said = re.sub(r"\s*\[\[[^\]]*\]\]", "", answer["answer"])
    cited = " ".join(re.findall(r"\[\[([^\]]*)\]\]", answer["answer"]))
    of = {entry["key"]: own_id(split, entry["key"]) in cited for entry in entries}
    is_stale = any(of[e["key"]] for e in entries if e["status"] == "dropped")
    row = {"stale": is_stale and not _GONE.search(said), "cited": [key for key in of if of[key]]}
    if question.get("refused"):
        return row | {
            "good": not row["stale"]
            and (answer["outcome"] == "not_found" or bool(_NOTHING.search(said)))
        }
    wanted = [of[key] for key in question["cites"]]
    # A list has all of them; one fact can stand in either of two entries.
    has_cited = (all if "never" in question else any)(wanted) if wanted else not any(of.values())
    return row | {
        "good": not row["stale"]
        and answer["outcome"] in ("answered", "partial")
        and has_cited
        and all(re.search(words, said, re.IGNORECASE) for words in question["says"])
        and not any(re.search(words, said, re.IGNORECASE) for words in question.get("never", []))
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--library", type=Path, required=True, help="a folder of its own")
    parser.add_argument("--papers", type=Path, required=True, help="PDFs, two of which are linked")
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
    )
    from rca.flows.generate_flow import GenerateFlow
    from rca.flows.ingest_flow import IngestFlow
    from rca.store.notebook import NotebookStore

    data = json.loads((ROOT / "eval" / "entries_questions.json").read_text())[args.split]
    is_new = not (library / "graph.sqlite3").exists()
    flow = GenerateFlow()
    store = flow.retrieve_flow.graph_store
    if is_new:
        ingest = IngestFlow()
        for path in [
            *sorted((ROOT / "eval" / "notes_fixture" / args.split).glob("*.md")),
            *sorted((ROOT / "eval" / "runs_fixture" / args.split).iterdir()),
            *sorted(args.papers.glob("*.pdf")),
        ]:
            ingest.ingest_path(path)
        titles = store.list_source_titles()
        notebook = NotebookStore(store.connect)
        for entry in data["entries"]:
            links = []
            for link in entry.get("rests_on", []):
                kind, _, name = link.partition(":")
                if kind == "entry":
                    links.append(f"entry:{own_id(args.split, name)}")
                else:
                    found = [s for s, t in titles.items() if t.replace("_", " ").startswith(name)]
                    links.append(f"source:{found[0]}")
            notebook.add_entry(
                entry["kind"], entry["title"], entry.get("text", ""), entry["status"], links,
                own=own_id(args.split, entry["key"]),
            )  # fmt: skip

    rows = []
    for question in data["questions"]:
        if args.only and question["id"] not in args.only.split(","):
            continue
        started = time.perf_counter()
        answer = flow.generate_answer(question["question"])
        seconds = time.perf_counter() - started
        got = answer.model_dump(mode="json", include={"outcome", "citations", "answer"})
        row = grade(question, got, data["entries"], args.split)
        context = answer.trace.context_node_ids if answer.trace else []
        rows.append(question | row | got | {"context": context, "s": round(seconds, 1)})
        marks = ("ok  " if row["good"] else "FAIL") + (" STALE" if row["stale"] else "")
        print(f"{question['id']} {marks} {seconds:4.1f}s {question['question']}", flush=True)
    print(f"right {sum(row['good'] for row in rows)} of {len(rows)}, "
          f"stale {sum(row['stale'] for row in rows)}")  # fmt: skip
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
