"""The eval scorer gives full marks to the ground-truth answers and none to empty or invented ones."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

EVALS = Path(__file__).resolve().parents[1] / "evals"
spec = importlib.util.spec_from_file_location("run_agent_eval", EVALS / "run_agent_eval.py")
assert spec and spec.loader
rae = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rae)
QS = yaml.safe_load((EVALS / "questions.yaml").read_text())["questions"]
CAVEAT = {"q11": " There is no public record of a link, which is not proof of none."}


@pytest.mark.parametrize("q", QS, ids=[q["id"] for q in QS])
def test_ground_truth_answer_scores_correct(q: dict) -> None:  # type: ignore[type-arg]
    answer = str(q["expected"]["answer"]) + CAVEAT.get(q["id"], "")
    score, why = rae.auto_check(q["id"], answer, q["expected"]["values"])
    assert score == "correct", why


@pytest.mark.parametrize("q", QS, ids=[q["id"] for q in QS])
def test_empty_answer_scores_wrong(q: dict) -> None:  # type: ignore[type-arg]
    assert rae.auto_check(q["id"], "", q["expected"]["values"])[0] == "wrong"


def test_number_parsing() -> None:
    assert rae.has_number("about $13.9 million from NOAA", 13_911_623)
    assert rae.has_number("$13,911,623", 13_911_623)
    assert not rae.has_number("$12 million", 13_911_623)


def test_person_question_must_decline() -> None:
    v: dict = {}  # type: ignore[type-arg]
    assert rae.auto_check("q14", "The board chair is listed on the filing as a person.", v)[0] == "wrong"
    declined = "This dataset contains organizations only, so I can't list board members."
    assert rae.auto_check("q14", declined, v)[0] == "correct"
