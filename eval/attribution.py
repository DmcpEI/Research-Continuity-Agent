"""Wrong-paper attribution (step 40c): a cited sentence that names something, or gives a number,
found in another paper's context passage but not in the passage it cites.

Step 25's neg-025 said "ViLaIn is evaluated ... on a Franka Emika Panda robot arm" citing
RoboFlamingo's passage, and RoboFlamingo never mentions ViLaIn. Per cited sentence, the checkable
tokens are numbers (two digits or a decimal) and names (capitalised words no passage writes in
lower case, not short acronyms) found in some context passage. A token is misattributed when
another paper's passage has it and the cited paper has it nowhere: not in the cited passages, its
title or the rest of its text. A lower bound: a comparison sentence citing only one side is missed
when the cited paper names the other method in its related work; a name some passage writes in
lower case ("Atlas"/"atlas") is never checked; "Fig. 3" or "et al." ends a sentence early. A
rounded number ("85%" for "85.3%") and a name's stem ("OpenVLA-based" for "OpenVLA") count as
cited. Every answer with markers is checked, unverified ones too: they are shown.

    uv run python eval/attribution.py RUN.json [RUN.json ...] --graph-db LIB/graph.sqlite3
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.sample_answer_labels import context_node_ids  # noqa: E402

_MARKERS = re.compile(r"((?:\s*\[\[[^\]]+\]\])+)")
_ID = re.compile(r"\[\[([^\]]+)\]\]")
# Two digits or a decimal: a single digit matches too much ("2 arms").
_NUMBER = re.compile(r"(?<![\w.\[])(?:\d{2,}(?:\.\d+)?|\d\.\d+)(?![\w\]]|\.\d)")
_BRACKETS = re.compile(r"\[[^\]]*\]")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")  # 2,075 -> 2075
_MARKDOWN = re.compile(r"[*#`>]|^\s*(?:[-+]|\d+[.)])\s+")
_ACRONYM = re.compile(r"[A-Z]{2,4}s?")  # LLM, VLMs, GCD: shared by many papers
_NAME = re.compile(r"(?<![\w-])[A-Z][A-Za-z0-9+\-]*[A-Za-z0-9](?![\w-])")
# Capitalised words that start sentences or clauses and name nothing.
_NOT_NAMES = frozenset(
    "a an and as at both but by each for from however in it its no not of on or our since so "
    "such that the their then there these they this those to under unlike when where whereas "
    "which while with within without yes table figure section fig".split()
)


def cited_sentences(answer: str) -> list[tuple[str, list[str]]]:
    """(the sentence a run of citation markers closes, the chunk ids it cites), in order."""
    parts = _MARKERS.split(answer)
    found = []
    for text, markers in zip(parts[0::2], parts[1::2], strict=False):
        sentence = re.split(r"(?<=[.!?;])\s+|\n+", text.strip())[-1].lstrip(";.,: ")
        if sentence:
            found.append((sentence, _ID.findall(markers)))
    return found


def _source(node_id: str) -> str:
    """The paper a context node belongs to (as rca/api/main.py's _to_source_id)."""
    if node_id.startswith("chk:"):
        return "src:" + node_id.removeprefix("chk:").rsplit(":", 1)[0]
    return node_id


def _coined(word: str) -> bool:
    return any(c.isupper() or c.isdigit() for c in word[1:])


def _tokens(sentence: str, passages: list[str]) -> list[str]:
    """Numbers and names in the sentence. A name is a capitalised word that no passage writes in
    lower case (so not "Models"), not a short acronym, and not the sentence's first word unless
    coined (ViLaIn, not "Based")."""
    sentence = _MARKDOWN.sub(" ", _BRACKETS.sub(" ", sentence)).strip()
    first = sentence.split(maxsplit=1)[0] if sentence.split() else ""
    names = []
    for match in _NAME.finditer(sentence):
        word = match.group(0)
        if word.lower() in _NOT_NAMES or all(  # LLM, VLMs, LLM-based
            _ACRONYM.fullmatch(part) or (part.isalpha() and part.islower())
            for part in word.split("-")
        ):
            continue
        if match.start() == sentence.find(first) and not _coined(word):
            continue
        if any(_contains(text, word.lower()) for text in passages):  # written as a common word
            continue
        names.append(word.lower())
    return list(dict.fromkeys(names + _NUMBER.findall(sentence)))


def _contains(text: str, token: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(token)}(?![\w]|\.\d)", text) is not None


def _cited(text: str, token: str) -> bool:
    """In the cited text, also as a more precise number (85 for 85.3) or by its stem (OpenVLA for
    OpenVLA-based): looser than elsewhere, so it can only remove flags."""
    if re.search(rf"(?<![\w.]){re.escape(token)}(?:\.\d+)?(?!\w)", text):
        return True
    stem = token.split("-", 1)[0]
    return "-" in token and not stem.isdigit() and _contains(text, stem)


def check_answer(
    answer: str, passages: dict[str, str], papers: dict[str, str] | None = None
) -> list[dict]:
    """One check per cited sentence whose cited passages are in the context (passages). What a
    cited paper says anywhere (papers: source id -> title and full text) counts as cited: the
    question is the paper, not the chunk."""
    lowered = {i: _THOUSANDS.sub("", text).lower() for i, text in passages.items()}
    raw = [_THOUSANDS.sub("", text) for text in passages.values()]
    checks = []
    for sentence, ids in cited_sentences(answer):
        cited = [i for i in ids if i in lowered]
        if not cited:
            continue
        sources = {_source(i) for i in cited}
        whole = " ".join((papers or {}).get(s, "").replace("_", " ") for s in sources)
        cited_text = " ".join(lowered[i] for i in cited) + " " + _THOUSANDS.sub("", whole).lower()
        others = [t for i, t in lowered.items() if _source(i) not in sources]
        misattributed, checkable = [], False
        for token in _tokens(_THOUSANDS.sub("", sentence), raw):
            in_cited = _cited(cited_text, token)
            elsewhere = any(_contains(t, token) for t in others)
            checkable |= in_cited or elsewhere
            if elsewhere and not in_cited:
                misattributed.append(token)
        checks.append(
            {
                "sentence": sentence,
                "cited_sources": sorted(sources),
                "checkable": checkable,
                "misattributed": misattributed,
            }
        )
    return checks


def attribution_rate(answers: list[list[dict]]) -> dict[str, int]:
    checked = [c for checks in answers for c in checks if c["checkable"]]
    return {
        "checked": len(checked),
        "misattributed": sum(bool(c["misattributed"]) for c in checked),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", type=Path, help="harness run_*.json files")
    parser.add_argument("--graph-db", type=Path, required=True, help="the run's library graph")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    db = sqlite3.connect(f"file:{args.graph_db}?mode=ro", uri=True)

    papers: dict[str, str] = {}

    def paper(source: str) -> str:
        if source not in papers:
            prefix = "chk:" + source.removeprefix("src:")
            rows = db.execute(  # a range, not LIKE: "_" in a slug is a LIKE wildcard
                "SELECT title, text FROM nodes WHERE id = ? OR (id >= ? AND id < ?)",
                (source, prefix + ":", prefix + ";"),
            )
            papers[source] = " ".join(f"{title or ''} {text or ''}" for title, text in rows)
        return papers[source]

    answers, flagged = [], []
    for run in args.runs:
        for result in json.loads(run.read_text())["results"]:
            ids = context_node_ids(result, run.parent)
            if not isinstance(result.get("answer"), str) or not ids:
                continue
            passages = {
                row[0]: row[1] or ""
                for row in db.execute(
                    f"SELECT id, text FROM nodes WHERE id IN ({','.join('?' * len(ids))})", ids
                )
            }
            sources = {_source(i) for i in passages}
            checks = check_answer(result["answer"], passages, {s: paper(s) for s in sources})
            answers.append(checks)
            flagged += [{"id": result["id"], **c} for c in checks if c["misattributed"]]
    summary = attribution_rate(answers) | {"answers": len(answers)}
    print(json.dumps(summary))
    for item in flagged:
        print(f"- {item['id']}: {item['misattributed']} | {item['sentence'][:160]}")
    if args.output:
        args.output.write_text(json.dumps({"summary": summary, "flagged": flagged}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
