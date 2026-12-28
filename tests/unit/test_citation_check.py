"""A cited statement is pointed to the passage it is from (step 66c)."""

from __future__ import annotations

import time
import unicodedata

import pytest

from rca.flows.citation_check import (
    better_passage,
    is_in_another_language,
    statement_before,
)

WEEK_5 = """Lab notebook › Week 5
- Correction to the striped tray pilot: it is 15 successes in 20 attempts.
- Changed to a grey backdrop because the black one hid the handle of the pan.
- Próxima reunião: levar o vídeo das falhas e a tabela de latências. A técnica vai reservar a sala."""
WEEK_2 = """Lab notebook › Week 2
- Moved the camera to 62 cm above the tray, because at 45 cm the rim was cut off.
- Reunião com a orientadora: ela quer uma tabela com as falhas por tipo."""
RUN = '{"name": "Falcon", "metrics": {"grasp_success": 0.86, "latency_ms": 220}}'
PASSAGES = [WEEK_5, WEEK_2, RUN]


@pytest.mark.parametrize(
    ("statement", "cited", "right"),
    [
        # The number of the next passage, in two languages.
        ("You changed to a grey backdrop because the black one hid the handle.", [1], 0),
        ("Deve levar o vídeo das falhas e a tabela de latências, e a técnica vai reservar a sala", [1], 0),
        ("- **Quem reserva a sala:** a técnica vai reservar a sala", [1, 2], 0),
        # A number tells more than a word: both weeks say "tray".
        ("The camera stands 62 cm above the tray, not 45 cm.", [0], 1),
        # A number no passage has.
        ("The black backdrop hid the handle of the pan.", [], 0),
        # Only the last sentence is the cited one.
        ("The rim was cut off at 45 cm. The black backdrop hid the handle of the pan.", [1], 0),
    ],
)  # fmt: skip
def test_a_statement_is_pointed_to_the_passage_that_holds_it(statement, cited, right) -> None:
    assert better_passage(statement, cited, PASSAGES) == right


@pytest.mark.parametrize(
    ("statement", "cited"),
    [
        ("You changed to a grey backdrop because the black one hid the handle.", [0]),
        ("You changed to a grey backdrop because the black one hid the handle.", [0, 1]),
        # From another language, or in the model's own words: nothing to go by.
        ("You should bring the video of the failures with the mugs to the meeting.", [2]),
        ("Everything was therefore reconsidered afterwards.", [1]),
        # Two words are too few.
        ("Falcon: 0.86", [0]),
        # About where something stands, not about what it says.
        ("The striped tray pilot, 15 successes in 20 attempts, is in Table II", [1]),
        ("Fig. 2 shows the striped tray pilot, 15 successes in 20 attempts", [1]),
        ("Eq. 3 gives the striped tray pilot, 15 successes in 20 attempts", [1]),
        ("This grey backdrop and the handle of the pan are described in block", [1]),
        ("", [1]),
    ],
)
def test_a_citation_that_may_be_right_stays(statement, cited) -> None:
    assert better_passage(statement, cited, PASSAGES) is None


@pytest.mark.parametrize(
    ("before", "after", "statement"),
    [
        ("The camera moved. The rim was cut off", ".", "The camera moved. The rim was cut off"),
        ("- one\n- The rim was cut off ", "\n", "- The rim was cut off"),
        ("The rim was cut off.", " The pan is grey.", "The rim was cut off."),
        ("The rim was cut off.", "", "The rim was cut off."),
        # The citation stands before what it is for.
        ("In ", " a gripper holds boxes", ""),
        (" a gripper holds porous boxes, whereas in ", " the camera is high.", ""),
        (" shows a gripper with porous boxes, while ", " shows the camera.", ""),
        (" reports a gripper with porous boxes. ", " reports a high camera.", ""),
        ("", " reports a high camera.", ""),
    ],
)
def test_the_statement_of_a_citation(before, after, statement) -> None:
    assert statement_before(before, after) == statement


@pytest.mark.parametrize(
    ("answer", "passage", "expected"),
    [
        ("Your short paper is due on March 14.", "O artigo curto: entregar a 14 de março.", True),
        ("O artigo é para entregar a 14 de março.", "The short paper is due on March 14.", True),
        ("The room is booked.", "The camera is high.\n- A técnica vai reservar a sala.", True),
        ("Falcon reached a grasp success of 86%.", RUN, True),
        ("Paris hosted the Olympics.", "The camera is above the tray for the rim.", False),
        ("O preço da garra é de 12 euros.", "A câmara está em cima da mesa.", False),
        ("Paris hosted the Olympics.", "Camera, 62 cm", False),
    ],
)
def test_whether_a_passage_is_in_another_language(answer, passage, expected) -> None:
    assert is_in_another_language(answer, passage) is expected


def test_an_accent_is_the_same_as_one_letter_or_two() -> None:
    statement = unicodedata.normalize("NFD", "A técnica vai reservar a sala da reunião")
    assert better_passage(statement, [1], [WEEK_5, WEEK_2]) == 0


def test_a_right_citation_of_another_language_stays() -> None:
    """The passage in the answer's language shares a few words with what the other one says."""
    portuguese = "Lab › Week 6\n- A detecção falha quando há mais de seis canecas no tabuleiro."
    english = "Lab › Week 3\n- Labelled failures on the tray with mugs: slip, no detection."
    statement = (
        "The detector fails when there are more than six mugs on the tray, resulting in a "
        "detection failure under those conditions."
    )
    assert better_passage(statement, [0], [portuguese, english]) is None


def test_no_passage_and_empty_passages() -> None:
    assert better_passage("The black backdrop hid the handle.", [], []) is None
    assert better_passage("The black backdrop hid the handle.", [0], ["", ""]) is None


def test_a_long_reply_is_read_in_no_time() -> None:
    passages = [f"{WEEK_5} {n} " * 40 for n in range(8)]
    started = time.perf_counter()
    better_passage("x-" * 20_000 + " grey backdrop. " * 2_000, [1], passages)
    assert time.perf_counter() - started < 1
