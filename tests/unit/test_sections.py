"""Step 37: which part of a paper a passage comes from (references, appendix, contents)."""

import pytest

from rca.extractors.sections import chunk_section, section_spans

BODY = "1 Introduction\nWe pack groceries with a robot arm.\nSee Appendix B.\n5 Conclusion\nIt works.\n"
REFS = (
    "References\n"
    "[1] A. Smith, B. Jones. A survey of grasping. In Proc. ICRA, 2019.\n"
    "[2] C. Lee. Bin packing\nwith robots. arXiv preprint arXiv:2101.00001, 2021.\n"
    "[3] D. Kim. Bagging. IEEE Robotics and Automation Letters, vol. 6, pp. 1-8, 2020.\n"
)
PROSE = (
    "Our planner reaches 78% success on the shelf task. The gripper force was set to 12 N and "
    "the arm moved at 0.5 m/s. Each trial took about four minutes, and we ran ten trials.\n"
)


def label(text: str, part: str) -> str | None:
    """The section of the passage `part`, read as a chunk of `text`."""
    start = text.index(part)
    return chunk_section(section_spans(text), part, start, start + len(part))


def test_a_bibliography_after_its_heading_is_references_and_the_body_is_not() -> None:
    text = BODY + REFS
    assert label(text, BODY) is None
    assert label(text, REFS) == "references"
    assert label(text, REFS[REFS.index("[2]") :]) == "references"  # a later chunk of the list


@pytest.mark.parametrize(
    "heading",
    [
        "REFERENCES",
        "VIII. REFERENCES",
        "6 References",
        "Bibliography",
        "8. Bibliographical References",
        "Works Cited",
        "## References",
        "References:",
    ],
)
def test_references_headings_are_read_in_their_common_forms(heading) -> None:
    refs = REFS.replace("References", heading, 1)
    assert label(BODY + refs, refs) == "references"


def test_an_appendix_heading_after_the_references_starts_an_appendix() -> None:
    for heading in ("Appendix", "VIII. APPENDIX", "- Supplementary Material -", "Appendix A Setup"):
        text = BODY + REFS + heading + "\n" + PROSE
        assert label(text, PROSE) == "appendix", heading


@pytest.mark.parametrize(
    "after",
    [
        "A Implementation Details",
        "A proof of Lemma 2",
        "A.1 Datasets, splits and metrics",
        "B Additional Qualitative Results on Real Robot Grocery Bagging Trials",
        "Proof of Theorem 1",
        "Limitations",
        "Chapter 2\nGrasp Planning",
        "## Results",
    ],
)
def test_text_after_the_references_that_is_not_a_bibliography_is_never_references(after) -> None:
    # Review of step 37: a list with no recognised end marked appendices and later chapters as
    # references, and retrieval put them last.
    text = BODY + REFS + after + "\n" + PROSE
    assert label(text, PROSE) != "references"


def test_a_stray_references_line_in_the_body_does_not_demote_it() -> None:
    text = "the protocol from the original\nreferences\n" + PROSE + REFS
    assert label(text, PROSE) is None


def test_a_document_without_references_has_no_spans() -> None:
    assert section_spans(BODY) == []
    assert section_spans("") == []
    assert chunk_section([], "plain words", 0, 11) is None


def test_a_contents_page_is_told_by_its_dotted_leaders() -> None:
    toc = (
        "Contents\n1 Introduction 4\n2.1 Object Detection . . . . . . . . . . 5\n"
        "2.2 Vision-Language Models . . . . . . . . 5\n3 Related Work 6\n"
        "3.1 Robotic Packing . . . . . . . . . . . . 6\n"
    )
    assert chunk_section([], toc, 0, len(toc)) == "contents"
    one_leader = "Results improve.\nTable 2 . . . . . . . . 7\nWe discuss them below.\nAnd more.\n"
    assert chunk_section([], one_leader, 0, len(one_leader)) is None
    one_line = "Method ........ 78"
    assert chunk_section([], one_line, 0, len(one_line)) is None
