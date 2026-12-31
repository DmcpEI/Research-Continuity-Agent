"""The count of the notes with labels (step 72e)."""

from __future__ import annotations

from eval.run_note_help import ROOT, count, labelled
from rca.flows.note_help_flow import KINDS, NoteLine


def test_every_label_of_the_notes_belongs_to_a_sentence() -> None:
    notes = sorted((ROOT / "eval" / "note_help_fixture").glob("*/*"))
    assert len(notes) == 8
    for path in notes:
        raw = path.read_text(encoding="utf-8")
        text, labels = labelled(raw)
        assert "<<" not in text
        given = [label for label in labels.values() if label]
        assert len(given) == raw.count("<<"), path.name
        assert set(given) <= {*KINDS, "?"}


def test_what_is_right_wrong_too_much_and_missed() -> None:
    text, labels = labelled(
        "- a <<result>>\n- b <<todo>>\n- c\n- d <<question>>\n- e <<result?>>\n- f"
    )
    assert text.startswith("- a\n- b\n")
    kinds = ["result", "decision", "todo", None, "todo", None]
    lines = [NoteLine(line=n, text=word, kind=kinds[n]) for n, word in enumerate("abcdef")]
    assert count(lines, labels) == {"right": 1, "wrong kind": 1, "none of them": 1, "missed": 1}
