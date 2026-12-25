"""Which models the pickers recommend."""

import pytest

from rca.config.settings import Settings
from rca.llm.models import build_model_options


def _recommended(names: list[str], current: str = "", **given) -> dict[str, bool]:
    options = build_model_options(Settings(**given), names, current)
    return {option.name: option.recommended for option in options}


@pytest.mark.parametrize(
    "name", ["qwen3:4b", "Qwen3:4B", "qwen3:4b-q8_0", "qwen3:4b-thinking-2507", "library/qwen3:4b"]
)
def test_a_model_that_writes_its_thinking_in_the_answer_is_not_recommended(name) -> None:
    """75 of its 89 saved answers start with it; no other measured model does that once."""
    assert _recommended([name, "qwen3.5:4b"]) == {"qwen3.5:4b": True, name: False}
    (option,) = build_model_options(Settings(), [name], "")
    assert "writes its thinking in the answer" in option.reasons
    # Also when it is the one in use, which must stay in the list.
    assert _recommended([name], current=name) == {name: False}
    # Unless the user says so.
    assert _recommended([name], model_recommend_include=[name.lower()]) == {name: True}
    assert _recommended([name], model_recommend_preferred=[name.lower()]) == {name: True}


@pytest.mark.parametrize("name", ["qwen3:4b-instruct", "qwen3:1.7b", "qwen3:8b", "qwen3.5:4b"])
def test_its_relatives_stay_recommended(name) -> None:
    assert _recommended([name]) == {name: True}


def test_the_model_in_use_is_listed_first_whatever_its_name() -> None:
    assert _recommended(["llama3.2:3b", "my-own"], current="my-own") == {
        "my-own": True,
        "llama3.2:3b": True,
    }
