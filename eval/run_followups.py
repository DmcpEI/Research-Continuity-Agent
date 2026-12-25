"""Measure follow-up questions: a second turn that leans on the first ("and what does it cost?").

    uv run python eval/run_followups.py --split dev --output eval/results/followups_dev.json

Each case in eval/followups.json asks a golden question, then the follow-up with that answer as
history, as the app sends it. `stands_for` is the golden question the follow-up means, so its
expected paper and facts are known. The first answers are kept in --turns and reused, so two
versions of the code are compared on the same conversations. --ceiling asks the golden question
itself, with no history: the best a follow-up can do.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.keywords import keyword_matches  # noqa: E402
from rca.config.settings import Settings  # noqa: E402
from rca.flows.generate_flow import GeneratedAnswer, GenerateFlow  # noqa: E402

ROOT = Path(__file__).resolve().parent


def load_cases(split: str) -> list[dict[str, Any]]:
    """The follow-ups of a split, each with its first question and what a right answer holds."""
    golden = {q["id"]: q for q in json.loads((ROOT / "golden.json").read_text("utf-8"))}
    cases = []
    for case in json.loads((ROOT / "followups.json").read_text("utf-8")):
        if case["split"] != split:
            continue
        # An open question ("Why does that matter?") is about the paper of the first one.
        meant = golden[case["stands_for"] or case["first"]]
        keywords = meant["expected_keywords"] if case["stands_for"] else []
        # A fact the question itself holds is no sign of an answer.
        repeated, _ = keyword_matches(case["question"], keywords)
        cases.append(
            {
                **case,
                "first_question": golden[case["first"]]["question"],
                "meant": meant["question"],
                # "And how does SayPlan do it?" names the paper it is about itself.
                "expected_source": case.get("expected_source") or meant["expected_source"],
                "expected_keywords": [word for word in keywords if word not in repeated],
            }
        )
    return cases


def conversation(
    case: dict[str, Any], turns: dict[str, dict[str, str]], ask: Callable[..., GeneratedAnswer]
) -> list[dict[str, str]]:
    """The turns before the follow-up, without citation markers, as the app sends them. An answer
    is made once and kept in turns, under the questions that led to it."""
    history: list[dict[str, str]] = []
    asked = ""
    for question in [case["first_question"], *case.get("between", [])]:
        asked = f"{asked}\n{question}".strip()
        if asked not in turns:
            reply = ask(question, conversation_messages=list(history))
            turns[asked] = {
                "answer": GenerateFlow._strip_citation_markers(reply.answer),
                "read_as": (reply.trace.read_as if reply.trace else None) or "",
            }
        history += [
            {"role": "user", "content": question, "read_as": turns[asked]["read_as"]},
            {"role": "assistant", "content": turns[asked]["answer"]},
        ]
    return history


def is_right(case: dict[str, Any], outcome: str, cited: list[str], keywords: list[str]) -> bool:
    """Declined when the papers do not say; else answered from the right paper, with one of the
    expected facts at least (an open question has none to check)."""
    if case["kind"] == "negative":
        return outcome == "not_found"
    return (
        outcome in ("answered", "partial")
        and case["expected_source"] in cited
        and (bool(keywords) or not case["expected_keywords"])
    )


def score(case: dict[str, Any], reply: GeneratedAnswer) -> dict[str, Any]:
    cited = [citation.source_id for citation in reply.citations]
    keywords, _ = keyword_matches(reply.answer, case["expected_keywords"])
    trace = reply.trace
    return {
        **{key: case[key] for key in ("id", "kind", "first", "question", "stands_for")},
        "right": is_right(case, reply.outcome.value, cited, keywords),
        "outcome": reply.outcome.value,
        "expected_source": case["expected_source"],
        "cited": cited,
        "keywords": f"{len(keywords)}/{len(case['expected_keywords'])}",
        "read_as": trace.read_as if trace else None,
        "warnings": trace.warnings if trace else [],
        "searched": trace.rewritten_query if trace else None,
        "context": trace.context_node_ids if trace else [],
        "labels": reply.failure_labels,
        "seconds": round((trace.total_latency_ms if trace else 0) / 1000, 1),
        "answer": reply.answer,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--turns", type=Path, help="first answers, made when missing")
    parser.add_argument("--ceiling", action="store_true")
    args = parser.parse_args(argv)

    cases = load_cases(args.split)
    if args.ceiling:  # the others have no golden question of their own
        cases = [case for case in cases if case["stands_for"]]
    flow = GenerateFlow(settings=Settings())
    turns_path = args.turns or args.output.with_name(f"followup_turns_{args.split}.json")
    turns = json.loads(turns_path.read_text("utf-8")) if turns_path.exists() else {}
    results = []
    for case in cases:
        if args.ceiling:
            reply = flow.generate_answer(case["meant"])
        else:
            history = conversation(case, turns, flow.generate_answer)
            turns_path.write_text(json.dumps(turns, indent=2, ensure_ascii=False), "utf-8")
            reply = flow.generate_answer(case["question"], conversation_messages=history)
        results.append(score(case, reply))
        row = results[-1]
        print(
            f"{'ok ' if row['right'] else 'NO '} {row['id']} {row['kind']:8} {row['outcome']:10}"
            f" {row['keywords']:>4} {row['seconds']:5}s  {row['question'][:80]}",
            flush=True,
        )
        args.output.write_text(json.dumps(results, indent=2, ensure_ascii=False), "utf-8")
    right, total = Counter(), Counter()
    for row in results:
        total[row["kind"]] += 1
        right[row["kind"]] += row["right"]
    print(
        {kind: f"{right[kind]}/{total[kind]}" for kind in total},
        f"{sum(right.values())}/{len(results)}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
