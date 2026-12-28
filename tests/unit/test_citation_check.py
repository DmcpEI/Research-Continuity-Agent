"""A cited statement is pointed to the passage it is from (step 66c)."""

from __future__ import annotations

import time

import pytest

from rca.flows.citation_check import better_passage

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
        ("This grey backdrop and the handle of the pan are described in block", [1]),
        ("", [1]),
    ],
)
def test_a_citation_that_may_be_right_stays(statement, cited) -> None:
    assert better_passage(statement, cited, PASSAGES) is None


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
