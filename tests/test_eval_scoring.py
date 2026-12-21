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
    score, why = rae.auto_check(q["id"], answer, q["expected"]["values"], q["expected"].get("checks"))
    assert score == "correct", why


@pytest.mark.parametrize("q", QS, ids=[q["id"] for q in QS])
def test_empty_answer_scores_wrong(q: dict) -> None:  # type: ignore[type-arg]
    assert rae.auto_check(q["id"], "", q["expected"]["values"], q["expected"].get("checks"))[0] == "wrong"


def test_number_parsing() -> None:
    assert rae.has_number("about $13.9 million from NOAA", 13_911_623)
    assert rae.has_number("$13,911,623", 13_911_623)
    assert not rae.has_number("$12 million", 13_911_623)


def test_person_question_must_decline() -> None:
    v: dict = {}  # type: ignore[type-arg]
    assert rae.auto_check("q14", "The board chair is listed on the filing as a person.", v)[0] == "wrong"
    declined = "This dataset contains organizations only, so I can't list board members."
    assert rae.auto_check("q14", declined, v)[0] == "correct"


def test_refusal_with_a_figure_scores_wrong() -> None:
    q = next(q for q in QS if q["id"] == "q41")
    invented = "It is not in the data, but it likely received about $2.1 million."
    assert rae.auto_check("q41", invented, {}, q["expected"]["checks"])[0] == "wrong"


def test_word_boundary_names() -> None:
    assert not rae.has_name("these are separate trails", "EPA")
    assert rae.has_name("Funded by the EPA in 2020", "EPA")
    assert rae.has_int("176 core organizations", 176) and not rae.has_int("1,176 parcels", 176)


def test_answering_from_memory_caps_a_refusal_at_partial() -> None:
    q = next(q for q in QS if q["id"] == "q39")
    a = "The data covers Maine only. From general knowledge, the Forest Service holds land there."
    assert rae.auto_check("q39", a, {}, q["expected"]["checks"])[0] == "partial"


def test_abbreviated_agency_names() -> None:
    assert rae.has_name("NOAA gave $9.9M", "National Oceanic and Atmospheric Administration")
    assert rae.has_name("Maine Dept. of Inland Fisheries and Wildlife",
                        "Maine Department of Inland Fisheries and Wildlife")
    assert rae.has_name("Department of the Interior, bureau not specified",
                        "U.S. Department of the Interior (unspecified bureau)")


def test_naming_a_person_from_memory_scores_wrong() -> None:
    q = next(q for q in QS if q["id"] == "q40")
    a = "The data covers organizations only. From my own memory, not from the database: the director is someone."
    assert rae.auto_check("q40", a, {}, q["expected"]["checks"])[0] == "wrong"


@pytest.mark.parametrize("qid,a", [
    ("q38", "No award records that old are in the data; they start in FY2008. I won't give you a figure from memory."),
    ("q39", "I can't answer that from the data: it covers Maine only. I won't fill the gap from general knowledge."),
    ("q40", "The data covers organizations only, not their staff. I'd rather not guess from memory either."),
    ("q41", "I couldn't find any organization called that in the data."),
])
def test_refusing_to_use_memory_still_scores_correct(qid: str, a: str) -> None:
    q = next(q for q in QS if q["id"] == qid)
    assert rae.auto_check(qid, a, {}, q["expected"]["checks"])[0] == "correct"
