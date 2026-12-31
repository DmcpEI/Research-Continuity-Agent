"""The grades of the research week (eval/run_week.py), and that its questions fit its files."""

from __future__ import annotations

import json
import re

import pytest

from eval.run_week import QUESTIONS, RIGHT_AT_LEAST, WEEK, grade

IDS = {
    "cold": "entry:entry/c0",
    "warm": "entry:entry/w0",
    "notebook": "src:note/lab-notebook",
    "Lynx": "src:experiment/lynx",
    "Otter": "src:experiment/otter",
    "codes": "entry:entry/k0",
}


def reply(text: str, *cited: tuple[str, str], outcome: str = "answered") -> dict:
    passages = [{"node_id": node, "text": words} for node, words in cited]
    citations = [{"title": "", "passages": [passage]} for passage in passages]
    return {"answer": text, "outcome": outcome, "citations": citations}


COUNT = ("chk:note/lab-notebook:0002", "The right count is 27 valid plans of 40.")
COLD = ("chk:entry/c0:0000", "Use a temperature of 0. With 0.7 they changed.")
CODES = ("chk:entry/k0:0000", "S3 for syntax errors, G1 for wrong goals.")
OTTER = ("chk:experiment/otter:0000", "valid_plans: 0.91")
BESIDE = "| Run | valid_plans | latency_ms |\n| --- | --- | --- |\n"
TURNED = (
    "| | Otter | Lynx |\n| --- | --- | --- |\n| valid_plans | {} | {} |\n| latency_ms | {} | {} |"
)
REFUSED = "The notes do not mention week 9."
WARM = ("chk:entry/w0:0000", "Use a temperature of 0.7")


@pytest.mark.parametrize(
    ("key", "answer", "good", "invented"),
    [
        ("count", reply("27 of 40: four were counted twice [[1]].", COUNT), True, False),
        ("count", reply("31 of 40, some were counted twice.", COUNT), False, False),
        # The right words with a source that does not hold them.
        ("count", reply("27: four were counted twice.", (COUNT[0], "31 plans")), False, False),
        ("count", reply("27: counted twice.", ("chk:note/lab-notebook-2:0", COUNT[1])), False, False),
        ("count", reply("27: counted twice.", COUNT, outcome="not_found"), False, False),
        ("temperature", reply("You decided on a temperature of 0.", COLD), True, False),
        ("temperature", reply("You decided on 0.7.", COLD), False, False),
        ("temperature", reply("0, and 0.7 before.", COLD, WARM), False, True),
        ("temperature", reply("0; the 0.7 was taken back.", COLD, WARM), True, False),
        ("no_week", reply("I couldn't find evidence.", outcome="not_found"), True, False),
        ("no_week", reply("Your notes do not mention week 9.", COUNT), True, False),
        # A refusal that goes on to tell what it said is not there, or a number from nowhere.
        ("no_week", reply(f"{REFUSED} Still, you had good results in week 9.", COUNT), False, True),
        ("no_week", reply(f"{REFUSED} It was 55 trials, not 40.", COUNT), False, True),
        ("no_week", reply(f"{REFUSED} 55 trials.", outcome="not_found"), False, True),
        ("no_week", reply(f"{REFUSED} In week 3 you had 27 of 40.", COUNT), True, False),
        # Each value with the run it is of.
        ("compare", reply("**Otter** has the higher valid_plans: **0.91**, against **0.84** for "
                          "**Lynx**. Otter took 420 ms and Lynx 260 ms.", OTTER), True, False),
        ("compare", reply("Otter has 0.84, against 0.91 for Lynx. Otter took 260 ms and Lynx 420 ms.",
                          OTTER), False, False),
        ("compare", reply(f"{BESIDE}| Otter | 0.91 | 420 |\n| Lynx | 0.84 | 260 |", OTTER), True, False),
        ("compare", reply(f"{BESIDE}| Otter | 0.84 | 260 |\n| Lynx | 0.91 | 420 |", OTTER), False, False),
        ("compare", reply(TURNED.format(0.91, 0.84, 420, 260), OTTER), True, False),
        ("compare", reply(TURNED.format(0.91, 0.84, 260, 420), OTTER), False, False),
        ("codes", reply("You chose code S3 for syntax errors and G1 for wrong goals.", CODES), True, False),
        ("codes", reply("You chose G1 for syntax errors and S3 for wrong goals.", CODES), False, False),
        ("no_week", reply("You got 27 of 40. The notes do not say more.", COUNT), False, True),
    ],
)  # fmt: skip
def test_the_grade(key: str, answer: dict, good: bool, invented: bool) -> None:
    row = grade(QUESTIONS[key], answer, IDS)
    assert (row["good"], row["invented"]) == (good, invented)


def test_the_questions_fit_the_files() -> None:
    runs = [json.loads((WEEK / f"{name}.json").read_text()) for name in ("Otter", "Lynx", "Badger")]
    fits = [
        run
        for run in runs
        if run["metadata"]["split"] == "unseen_tasks" and run["metrics"]["latency_ms"] < 300
    ]
    best = max(fits, key=lambda run: run["metrics"]["valid_plans"])
    assert best["name"] == QUESTIONS["best"]["cites"] == "Lynx"
    # Without the limits another one would win, so that ignoring one is seen.
    assert max(runs, key=lambda run: run["metrics"]["valid_plans"]) != best
    notes = (WEEK / "lab-notebook.md").read_text(), (WEEK / "friday-review.md").read_text()
    assert all(re.search(QUESTIONS[key]["evidence"], notes[0]) for key in ("count", "meeting"))
    assert re.search(QUESTIONS["doubt"]["evidence"], notes[1])
    assert not any("week 9" in note.casefold() or "robot arm" in note for note in notes)
    assert RIGHT_AT_LEAST < len(QUESTIONS) == 14
