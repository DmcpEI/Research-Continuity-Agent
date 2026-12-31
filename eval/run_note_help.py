"""What the overview of a note says of its lines, against labels (step 72e).

Made-up notes in English and Portuguese, in eval/note_help_fixture/<split>/. After a sentence stands
what it is, as <<result>>; <<result?>> is left out of the count, since it can be seen both ways.
"dev" is for working on, "test" only for the last measurement of a step. The pieces under topics are
printed to be read: only that none is lost is counted.

    uv run python eval/run_note_help.py --split dev [--topics]
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rca.config.settings import get_settings  # noqa: E402
from rca.flows.note_help_flow import (  # noqa: E402
    KINDS,
    NoteLine,
    organise,
    pieces_of,
    read_lines,
    sentences_of,
)
from rca.llm.models import build_llm_for_model  # noqa: E402

_LABEL = re.compile(r" ?<<(\w+)(\??)>>")


def labelled(raw: str) -> tuple[str, dict[tuple[int, str], str | None]]:
    """The note without its labels, and the label of each sentence; "?" for one left out."""
    text = _LABEL.sub("", raw)
    lines = raw.split("\n")
    labels: dict[tuple[int, str], str | None] = {}
    for one in sentences_of(pieces_of(text)):
        found = re.search(re.escape(one.text) + r" ?<<(\w+)(\??)>>", lines[one.line])
        labels[one.line, one.text] = None if not found else "?" if found[2] else found[1]
    return text, labels


def count(lines: list[NoteLine], labels: dict[tuple[int, str], str | None]) -> dict[str, int]:
    counts = {"right": 0, "wrong kind": 0, "none of them": 0, "missed": 0}
    for line in lines:
        label = labels[line.line, line.text]
        if label == "?" or (not label and not line.kind):
            continue
        if line.kind == label:
            counts["right"] += 1
        elif line.kind and label:
            counts["wrong kind"] += 1
        else:
            counts["none of them" if line.kind else "missed"] += 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--model", default=None)
    parser.add_argument("--topics", action="store_true", help="also put each note in order")
    args = parser.parse_args()
    settings = get_settings()
    llm = build_llm_for_model(settings, args.model or settings.generation_model)
    total: dict[str, int] = {}
    for path in sorted((ROOT / "eval" / "note_help_fixture" / args.split).iterdir()):
        text, labels = labelled(path.read_text(encoding="utf-8"))
        started = time.monotonic()
        lines = read_lines(llm, text, lambda done, of: None).lines
        counts = count(lines, labels)
        print(f"== {path.name}: {counts}, {time.monotonic() - started:.1f} s")
        for kind in KINDS:
            for line in lines:
                if line.is_main and line.kind == kind:
                    print(f"  {kind:9}{line.text}")
        total = {name: total.get(name, 0) + value for name, value in counts.items()}
        if args.topics:
            started = time.monotonic()
            ordered = organise(llm, text, lambda done, of: None).text
            lost = [piece.text for piece in pieces_of(text) if piece.text not in ordered]
            print(f"-- in order, {time.monotonic() - started:.1f} s, lost: {lost}\n{ordered}")
    given = total["right"] + total["wrong kind"] + total["none of them"]
    there = total["right"] + total["wrong kind"] + total["missed"]
    print(f"{args.split}: {total}")
    print(f"right {total['right'] / max(1, given):.0%}, found {total['right'] / max(1, there):.0%}")


if __name__ == "__main__":
    main()
