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
attribution_rate, check_answer, cited_sentences, main, own_names = (
    _module.attribution_rate,
    _module.check_answer,
    _module.cited_sentences,
    _module.main,
    _module.own_names,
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
    assert attribution_rate([checks]) == {
        "checked": 2,
        "misattributed": 1,
        "wrong_paper": 1,
        "wrong_chunk": 0,
        "second_hand": 0,
    }


def test_tokens_found_in_the_cited_passage_or_nowhere_are_not_flagged() -> None:
    answer = (
        "RoboFlamingo uses a Franka Emika Panda arm [[chk:pdf/roboflamingo:0014]]. "
        "It was trained for 3 days on Atlas [[chk:pdf/roboflamingo:0014]]."  # in no passage
    )
    checks = check_answer(answer, PASSAGES)
    assert [c["misattributed"] for c in checks] == [[], []]
    assert checks[1]["checkable"] is False  # nothing to check against: not counted
    assert attribution_rate([checks]) == {
        "checked": 1,
        "misattributed": 0,
        "wrong_paper": 0,
        "wrong_chunk": 0,
        "second_hand": 0,
    }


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
    assert report["summary"] == {
        "checked": 1,
        "misattributed": 1,
        "wrong_paper": 1,
        "wrong_chunk": 0,
        "second_hand": 0,
        "answers": 1,
    }
    assert report["flagged"][0]["misattributed"] == ["vilain"]


# Step 40b: near distractors made answers that credit one paper's work to a paper they name but do
# not cite (moma-001, para-007). The cited paper has the words, so the token check passes.

MOMA = "chk:pdf/language_grounded:0001"
LLMMAP = "chk:pdf/llm_map:0003"


def test_a_paper_owns_the_coined_name_it_uses_far_more_than_any_other() -> None:
    chunks = {
        "src:pdf/language_grounded": ["We present MoMa-LLM.", "MoMa-LLM plans.", "MoMa-LLM acts."],
        "src:pdf/llm_map": ["Unlike MoMa-LLM, we use PDDL.", "PDDL helps.", "Our PDDL planner."],
        "src:pdf/survey": ["ViLaIn and MoMa-LLM are planners."],
    }
    owners = own_names(chunks)
    assert owners["moma-llm"] == "src:pdf/language_grounded"
    assert "pddl" not in owners  # not coined: written as an ordinary capitalised word
    assert "vilain" not in owners  # in fewer than three passages of any paper


def test_a_sentence_naming_one_paper_and_citing_only_another_is_flagged() -> None:
    passages = {MOMA: "We present MoMa-LLM.", LLMMAP: "Unlike MoMa-LLM, we generate PDDL."}
    owners = {"moma-llm": "src:pdf/language_grounded"}
    wrong = "MoMa-LLM generates a PDDL representation [[chk:pdf/llm_map:0003]]."
    assert check_answer(wrong, passages, owners=owners)[0]["misattributed"] == ["moma-llm"]
    right = "MoMa-LLM differs from PDDL planners [[chk:pdf/language_grounded:0001]][[chk:pdf/llm_map:0003]]."
    assert check_answer(right, passages, owners=owners)[0]["misattributed"] == []


def test_headings_and_baselines_are_not_owned() -> None:
    # Real runs: "STRUCTURE" headings and a paper benchmarking LLaVA in many passages
    chunks = {
        "src:pdf/bench": [
            "Bench: a benchmark for VLMs",  # title, then the opening passage
            "We test several models.",
            "LLaVA scores 0.3. MODEL STRUCTURE",
            "LLaVA fails. MODEL STRUCTURE",
            "LLaVA again. MODEL STRUCTURE",
        ],
        "src:pdf/other": ["Other", "Nothing here."],
    }
    assert own_names(chunks) == {}


def test_title_phrases_capitalised_after_a_hyphen_are_not_coined() -> None:
    # sgvl-004 in the random library: "Zero-Shot" owned by a paper with it in its title
    chunks = {
        "src:pdf/zs": ["Zero-Shot Object Customization", "Zero-Shot works.", "Zero-Shot again."],
        "src:pdf/moma": ["MoMa-LLM: search", "MoMa-LLM plans.", "MoMa-LLM acts."],
    }
    assert own_names(chunks) == {"moma-llm": "src:pdf/moma"}


def test_a_cited_passage_that_discusses_the_named_paper_is_second_hand() -> None:
    # hard cross-006: ViLaIn's 99% cited only to a survey passage that reports it
    passages = {"chk:pdf/survey:0004": "ViLaIn reaches 99% accuracy.", VILAIN: "ViLaIn plans."}
    owners = {"vilain": "src:pdf/vilain"}
    second = check_answer("ViLaIn reaches 99% [[chk:pdf/survey:0004]].", passages, owners=owners)[0]
    assert (second["misattributed"], second["kind"]) == (["vilain"], "second hand")
    wrong = check_answer(
        "ViLaIn is evaluated on a Franka arm [[chk:pdf/roboflamingo:0014]].",
        PASSAGES,
        owners=owners,
    )[0]
    assert (wrong["misattributed"], wrong["kind"]) == (["vilain"], "wrong paper")
    assert attribution_rate([[second], [wrong]]) == {
        "checked": 2,
        "misattributed": 2,
        "wrong_paper": 1,
        "wrong_chunk": 0,
        "second_hand": 1,
    }


def test_a_name_in_lower_case_inside_a_url_is_still_a_name() -> None:
    # para-007 near: the MoMa-LLM paper links http://moma-llm.cs.uni-freiburg.de
    passages = {
        MOMA: "Code at http://moma-llm.cs.example.de.",
        LLMMAP: "Scene graphs model objects.",
    }
    owners = {"moma-llm": "src:pdf/language_grounded"}
    answer = "MoMa-LLM builds scene graphs [[chk:pdf/llm_map:0003]]."
    assert check_answer(answer, passages, owners=owners)[0]["misattributed"] == ["moma-llm"]


# Review of the owner rule (step 40c, second round).


def test_a_name_another_paper_uses_half_as_often_is_not_owned() -> None:
    chunks = {
        "src:pdf/a": ["A", "We present SeeClick.", "SeeClick 2.", "SeeClick 3.", "SeeClick 4."],
        "src:pdf/b": ["B", "SeeClick is a baseline.", "SeeClick again.", "SeeClick fails."],
    }
    assert own_names(chunks) == {}  # 4 against 3: neither uses it for itself


def test_the_cited_paper_discussing_the_name_only_elsewhere_is_a_wrong_chunk() -> None:
    # s38 cross-005: SayPlan's subgraph search cited to MoMa-LLM :0015; MoMa-LLM's :0008 has it
    passages = {"chk:pdf/moma:0015": "We search rooms.", "chk:pdf/sayplan:0002": "SayPlan plans."}
    owners = {"sayplan": "src:pdf/sayplan"}
    papers = {"src:pdf/moma": "MoMa We search rooms. Unlike SayPlan, we explore."}
    check = check_answer(
        "SayPlan collapses nodes [[chk:pdf/moma:0015]].", passages, papers, owners
    )[0]
    assert (check["misattributed"], check["kind"]) == (["sayplan"], "wrong chunk")


def test_urls_are_ignored_on_every_side() -> None:
    passages = {
        "chk:pdf/a:0001": "We retrieve passages.",
        "chk:pdf/b:0001": "Code: https://github.com/x/atlas",
    }
    assert check_answer("Here Atlas retrieves passages [[chk:pdf/a:0001]].", passages) == [
        {
            "sentence": "Here Atlas retrieves passages",
            "cited_sources": ["src:pdf/a"],
            "checkable": False,
            "misattributed": [],
            "kind": None,
        }
    ]
    owners = {"vilain": "src:pdf/vilain"}
    url_only = {"chk:pdf/s:0001": "See https://vilain-robot.github.io", VILAIN: "ViLaIn plans."}
    check = check_answer("ViLaIn plans [[chk:pdf/s:0001]].", url_only, owners=owners)[0]
    assert check["kind"] == "wrong paper"


def test_a_hyphenated_coined_name_can_still_open_a_sentence() -> None:
    passages = {"chk:pdf/a:0001": "It iterates.", "chk:pdf/b:0001": "Self-Refine iterates."}
    check = check_answer("Self-Refine iterates on its output [[chk:pdf/a:0001]].", passages)[0]
    assert check["misattributed"] == ["self-refine"]


def test_main_owns_names_from_the_whole_library_by_title(tmp_path: Path) -> None:
    graph = tmp_path / "graph.sqlite3"
    db = sqlite3.connect(graph)
    db.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, kind TEXT, title TEXT, text TEXT)")
    rows = [
        ("src:pdf/robo", "paper", "RoboFlamingo_Imitators", "We imitate."),
        ("chk:pdf/robo:0000", "chunk", None, "We imitate."),
        ("chk:pdf/robo:0001", "chunk", None, "A Franka arm is used."),
        # the owner is never in a context, and names itself only in its title (underscored)
        ("src:pdf/vilain", "paper", "ViLaIn_Vision_Language_Interpreter", "We study planning."),
        ("chk:pdf/vilain:0000", "chunk", None, "We study planning."),
        ("chk:pdf/vilain:0001", "chunk", None, "ViLaIn writes PDDL."),
        ("chk:pdf/vilain:0002", "chunk", None, "ViLaIn corrects errors."),
    ]
    db.executemany("INSERT INTO nodes VALUES (?, ?, ?, ?)", rows)
    db.commit()
    db.close()
    run_dir = tmp_path / "run"
    (run_dir / "traces" / "T1").mkdir(parents=True)
    answer = "ViLaIn is evaluated on a Franka arm [[chk:pdf/robo:0001]]."
    result = {"id": "q1", "outcome": "answered", "answer": answer, "trace_path": ""}
    (run_dir / "run_T1.json").write_text(json.dumps({"results": [result]}))
    (run_dir / "traces" / "T1" / "q1.json").write_text(
        json.dumps({"context_node_ids": ["chk:pdf/robo:0001"]})
    )
    output = tmp_path / "out.json"
    assert (
        main([str(run_dir / "run_T1.json"), "--graph-db", str(graph), "--output", str(output)]) == 0
    )
    report = json.loads(output.read_text())
    assert report["flagged"][0]["misattributed"] == ["vilain"]
    assert report["summary"]["wrong_paper"] == 1
