"""Step 40c: a cited sentence whose names or numbers come from another paper's passage."""

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "eval" / "attribution.py"
_spec = importlib.util.spec_from_file_location("eval_attribution", _PATH)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)
attribution_rate, check_answer, cited_sentences, main = (
    _module.attribution_rate,
    _module.check_answer,
    _module.cited_sentences,
    _module.main,
)

ROBOFLAMINGO = "chk:pdf/roboflamingo:0014"
VILAIN = "chk:pdf/vilain:0008"
PASSAGES = {
    ROBOFLAMINGO: "We evaluate RoboFlamingo with a parallel gripper on a Franka Emika Panda arm.",
    VILAIN: "ViLaIn reaches 99% syntactic accuracy on the blocks world and cooking domains.",
}


def test_a_name_from_another_papers_passage_is_flagged() -> None:
    # step 25's neg-025: RoboFlamingo's Franka arm credited to ViLaIn
    answer = (
        "ViLaIn is evaluated on a Franka Emika Panda robot arm [[chk:pdf/roboflamingo:0014]]. "
        "ViLaIn reaches 99% syntactic accuracy [[chk:pdf/vilain:0008]]."
    )
    checks = check_answer(answer, PASSAGES)

    assert [c["misattributed"] for c in checks] == [["vilain"], []]
    assert checks[0]["cited_sources"] == ["src:pdf/roboflamingo"]
    assert attribution_rate([checks]) == {"checked": 2, "misattributed": 1}


def test_tokens_found_in_the_cited_passage_or_nowhere_are_not_flagged() -> None:
    answer = (
        "RoboFlamingo uses a Franka Emika Panda arm [[chk:pdf/roboflamingo:0014]]. "
        "It was trained for 3 days on Atlas [[chk:pdf/roboflamingo:0014]]."  # in no passage
    )
    checks = check_answer(answer, PASSAGES)
    assert [c["misattributed"] for c in checks] == [[], []]
    assert checks[1]["checkable"] is False  # nothing to check against: not counted
    assert attribution_rate([checks]) == {"checked": 1, "misattributed": 0}


def test_numbers_match_whole_and_sentences_split_on_their_markers() -> None:
    answer = (
        "It reaches 9% on blocks [[chk:pdf/roboflamingo:0014]]; "
        "the cooking domain is covered too [[chk:pdf/vilain:0008]]. Uncited closing remark."
    )
    sentences = cited_sentences(answer)
    assert [ids for _, ids in sentences] == [[ROBOFLAMINGO], [VILAIN]]
    # "9" is not "99": nothing to check, and the uncited remark is not a claim
    assert [c["misattributed"] for c in check_answer(answer, PASSAGES)] == [[], []]


def test_markers_for_passages_missing_from_the_context_are_skipped() -> None:
    checks = check_answer("ViLaIn works [[chk:pdf/gone:0001]].", PASSAGES)
    assert checks == []


def test_ordinary_words_acronyms_and_reference_numbers_are_not_names() -> None:
    # Review of the first real run: these made most of the flags.
    passages = {
        ROBOFLAMINGO: "The models are trained with imitation learning, unlike the LLM planner.",
        VILAIN: "Based on 12 trials, the LLM-based and the language models agree [7] in 2 cases.",
    }
    answer = (
        "Based on the context, the Models use an LLM-based planner [7] [[chk:pdf/roboflamingo:0014]]. "
        "Specifically, it uses 2 arms [[chk:pdf/roboflamingo:0014]]."
    )
    assert [c["misattributed"] for c in check_answer(answer, passages)] == [[], []]


def test_what_the_cited_paper_says_elsewhere_counts_as_cited() -> None:
    # "Jampacker outperforms EP-FFD" citing a JamPacker passage that only says "our method";
    # autobag-004 put YuMi in a sentence citing an AutoBag chunk without it (another one has it)
    passages = {"chk:pdf/jam:0003": "Our method beats EP-FFD.", VILAIN: "Jampacker is cited here."}
    answer = "Jampacker outperforms EP-FFD [[chk:pdf/jam:0003]]."
    papers = {"src:pdf/jam": "Jampacker_An_Efficient_Robotic_Bin_Packing_System Our method ..."}
    assert check_answer(answer, passages)[0]["misattributed"] == []  # first word: not a name
    mid = "In tests, Jampacker outperforms EP-FFD [[chk:pdf/jam:0003]]."
    assert check_answer(mid, passages)[0]["misattributed"] == ["jampacker"]
    assert check_answer(mid, passages, papers)[0]["misattributed"] == []


# Review of step 40c: each case below made a flag that is not a misattribution, or hid one.


def test_a_line_break_ends_an_uncited_heading() -> None:
    answer = "Comparison of ViLaIn and RoboFlamingo\nRoboFlamingo uses a Franka arm [[chk:pdf/roboflamingo:0014]]."
    assert check_answer(answer, PASSAGES)[0]["misattributed"] == []


def test_markdown_bullets_and_bold_do_not_make_names() -> None:
    passages = {ROBOFLAMINGO: "It works with a gripper.", VILAIN: "Specifically, results hold."}
    for answer in (
        "*   Specifically, it works [[chk:pdf/roboflamingo:0014]].",
        "**Results**: it works [[chk:pdf/roboflamingo:0014]].",
        "- Specifically, it works [[chk:pdf/roboflamingo:0014]].",
    ):
        assert check_answer(answer, passages)[0]["misattributed"] == [], answer


def test_thousands_separators_and_rounding_match_the_cited_number() -> None:
    passages = {
        ROBOFLAMINGO: "We collect 2075 comparisons and reach 85.3% success.",
        VILAIN: "ViLaIn uses 5,000 demos, 85 trials and 075 seeds.",
    }
    answer = "It uses 2,075 comparisons and reaches 85% success [[chk:pdf/roboflamingo:0014]]."
    assert check_answer(answer, passages)[0]["misattributed"] == []
    wrong = "It uses 5,000 demos [[chk:pdf/roboflamingo:0014]]."
    assert check_answer(wrong, passages)[0]["misattributed"] == ["5000"]


def test_a_hyphenated_name_counts_when_the_cited_paper_has_its_stem() -> None:
    passages = {ROBOFLAMINGO: "We fine-tune OpenVLA.", VILAIN: "An OpenVLA-based policy."}
    answer = "It is an OpenVLA-based policy [[chk:pdf/roboflamingo:0014]]."
    assert check_answer(answer, passages)[0]["misattributed"] == []


def test_names_with_a_digit_part_are_names() -> None:
    passages = {ROBOFLAMINGO: "Plans come from a planner.", VILAIN: "We prompt GPT-4o."}
    answer = "Plans come from GPT-4o [[chk:pdf/roboflamingo:0014]]."
    assert check_answer(answer, passages)[0]["misattributed"] == ["gpt-4o"]


def test_source_level_context_nodes_keep_their_own_paper() -> None:
    passages = {"src:pdf/roboflamingo": "RoboFlamingo summary.", "src:pdf/vilain": "ViLaIn plans."}
    answer = "ViLaIn is evaluated here [[src:pdf/roboflamingo]]."
    assert check_answer(answer, passages)[0]["misattributed"] == ["vilain"]


def _library(path: Path) -> Path:
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, kind TEXT, title TEXT, text TEXT)")
    db.executemany(
        "INSERT INTO nodes VALUES (?, ?, ?, ?)",
        [
            ("src:pdf/robo_x", "paper", "Robo_X", None),
            ("chk:pdf/robo_x:0001", "chunk", None, "RoboFlamingo uses a Franka arm."),
            ("chk:pdf/vilain:0001", "chunk", None, "ViLaIn plans with PDDL."),
            # "_" is a LIKE wildcard: this paper must not count as robo_x's text
            ("chk:pdf/roboAx:0003", "chunk", None, "Unlike ViLaIn, we act."),
        ],
    )
    db.commit()
    db.close()
    return path


def test_main_reads_the_runs_own_traces_and_survives_a_missing_one(tmp_path: Path) -> None:
    graph = _library(tmp_path / "graph.sqlite3")
    run_dir = tmp_path / "run"
    (run_dir / "traces" / "T1").mkdir(parents=True)
    wrong = "ViLaIn is evaluated on a Franka arm [[chk:pdf/robo_x:0001]]."
    results = [
        {"id": "q1", "outcome": "unverified", "answer": wrong, "trace_path": "/nowhere/q1.json"},
        {"id": "q2", "outcome": "answered", "answer": wrong, "trace_path": "/nowhere/q2.json"},
    ]
    (run_dir / "run_T1.json").write_text(json.dumps({"results": results}))
    context = {"context_node_ids": ["chk:pdf/robo_x:0001", "chk:pdf/vilain:0001"]}
    (run_dir / "traces" / "T1" / "q1.json").write_text(json.dumps(context))
    output = tmp_path / "out.json"

    assert (
        main([str(run_dir / "run_T1.json"), "--graph-db", str(graph), "--output", str(output)]) == 0
    )

    report = json.loads(output.read_text())
    # q1 is checked from the trace next to the run; q2 has no trace and is skipped, not a crash
    assert report["summary"] == {"checked": 1, "misattributed": 1, "answers": 1}
    assert report["flagged"][0]["misattributed"] == ["vilain"]
