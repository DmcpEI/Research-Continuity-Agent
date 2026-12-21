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

A second rule (step 40b) catches what the first cannot: a sentence that names a paper by the coined
name it uses for itself ("MoMa-LLM ... generates PDDL" citing LLM+MAP, which mentions MoMa-LLM in
its related work) without citing that paper. A paper owns a mixed-case coined name that is in its
title or opening passage (where papers name themselves, unlike the baselines they test), in at
least three of its passages, and in at least twice as many as in any other paper of the library.
A flag is "second hand" when the cited passages themselves discuss every flagged name (a survey
reporting ViLaIn's results: valid, not the primary source), "wrong chunk" when only other passages
of the cited paper do, and "wrong paper" otherwise. Limits: a coined name capitalised after a hyphen
(Self-Refine) is never owned; a model a paper builds on can be owned by it (OpenVLA by OpenVLA-OFT);
a negated mention still counts as discussing.

    uv run python eval/attribution.py RUN.json [RUN.json ...] --graph-db LIB/graph.sqlite3
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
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
_URL = re.compile(r"\S+://\S+|www\.\S+")  # a project URL writes the name in lower case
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


def _coined(word: str, after_hyphen: bool = True) -> bool:
    """ViLaIn, MoMa-LLM, GPT-4o; with after_hyphen=False, not a title phrase capitalised after a
    hyphen (Zero-Shot), which is how own_names reads it."""
    return any(
        c.isdigit() or (c.isupper() and (after_hyphen or p != "-")) for p, c in zip(word, word[1:])
    )


def _clean(text: str) -> str:
    return _URL.sub(" ", _THOUSANDS.sub("", text))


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


def own_names(chunks: dict[str, list[str]]) -> dict[str, str]:
    """Coined name (lower case) -> the paper that uses it for itself (see the module docstring).
    chunks: source id -> its title, then its passages in order (so the front is the title and the
    opening passage)."""
    counts: dict[str, Counter[str]] = {}
    for source, texts in chunks.items():
        for text in texts:
            # mixed case: not an all-caps heading ("STRUCTURE") or acronym
            words = _NAME.findall(_clean(text))
            for word in {w.lower() for w in words if _coined(w, False) and not w.isupper()}:
                counts.setdefault(word, Counter())[source] += 1
    owners = {}
    for word, per in counts.items():
        (top, n), *rest = per.most_common(2) + [("", 0)]
        front = _clean(" ".join(chunks[top][:2])).lower()
        if n >= 3 and n >= 2 * rest[0][1] and _contains(front, word):
            owners[word] = top
    return owners


def check_answer(
    answer: str,
    passages: dict[str, str],
    papers: dict[str, str] | None = None,
    owners: dict[str, str] | None = None,
) -> list[dict]:
    """One check per cited sentence whose cited passages are in the context (passages). What a
    cited paper says anywhere (papers: source id -> title and full text) counts as cited: the
    question is the paper, not the chunk."""
    raw = {i: _clean(text) for i, text in passages.items()}
    lowered = {i: text.lower() for i, text in raw.items()}
    checks = []
    for sentence, ids in cited_sentences(answer):
        cited = [i for i in ids if i in lowered]
        if not cited:
            continue
        sources = {_source(i) for i in cited}
        whole = _clean(
            " ".join((papers or {}).get(s, "").replace("_", " ") for s in sources)
        ).lower()
        passage_text = " ".join(lowered[i] for i in cited)
        cited_text = passage_text + " " + whole
        others = [t for i, t in lowered.items() if _source(i) not in sources]
        misattributed, checkable = [], False
        for token in _tokens(_THOUSANDS.sub("", sentence), list(raw.values())):
            in_cited = _cited(cited_text, token)
            elsewhere = any(_contains(t, token) for t in others)
            checkable |= in_cited or elsewhere
            owner = (owners or {}).get(token)
            checkable |= owner is not None
            if (elsewhere and not in_cited) or (owner is not None and owner not in sources):
                misattributed.append(token)
        checks.append(
            {
                "sentence": sentence,
                "cited_sources": sorted(sources),
                "checkable": checkable,
                "misattributed": misattributed,
                "kind": _kind(misattributed, passage_text, whole),
            }
        )
    return checks


def _kind(tokens: list[str], passage_text: str, whole: str) -> str | None:
    if not tokens:
        return None
    if all(_contains(passage_text, t) for t in tokens):
        return "second hand"
    if all(_contains(passage_text + " " + whole, t) for t in tokens):
        return "wrong chunk"
    return "wrong paper"


def attribution_rate(answers: list[list[dict]]) -> dict[str, int]:
    checked = [c for checks in answers for c in checks if c["checkable"]]
    kinds = Counter(c["kind"] for c in checked)
    return {
        "checked": len(checked),
        "misattributed": sum(bool(c["misattributed"]) for c in checked),
        "wrong_paper": kinds["wrong paper"],
        "wrong_chunk": kinds["wrong chunk"],
        "second_hand": kinds["second hand"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", type=Path, help="harness run_*.json files")
    parser.add_argument("--graph-db", type=Path, required=True, help="the run's library graph")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    db = sqlite3.connect(f"file:{args.graph_db}?mode=ro", uri=True)

    # Every paper: its title (underscores read as spaces), then its passages in order. The source
    # node's own text repeats its first passage, so it is left out.
    papers: dict[str, list[str]] = {
        source: [(title or "").replace("_", " ")]
        for source, title in db.execute(
            "SELECT id, title FROM nodes WHERE id >= 'src:' AND id < 'src;'"
        )
    }
    for chunk_id, text in db.execute(
        "SELECT id, text FROM nodes WHERE id >= 'chk:' AND id < 'chk;' ORDER BY id"
    ):
        papers.setdefault(_source(chunk_id), [""]).append(text or "")
    owners = own_names(papers)

    cases = []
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
            cases.append((result, passages))
    answers, flagged = [], []
    for result, passages in cases:
        whole = {s: " ".join(papers.get(s, [])) for s in {_source(i) for i in passages}}
        checks = check_answer(result["answer"], passages, whole, owners)
        answers.append(checks)
        flagged += [{"id": result["id"], **c} for c in checks if c["misattributed"]]
    summary = attribution_rate(answers) | {"answers": len(answers)}
    print(json.dumps(summary))
    for item in flagged:
        print(
            f"- {item['id']} ({item['kind']}): {item['misattributed']} | {item['sentence'][:160]}"
        )
    if args.output:
        args.output.write_text(json.dumps({"summary": summary, "flagged": flagged}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
