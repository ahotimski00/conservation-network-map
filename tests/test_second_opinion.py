"""The second-opinion name score (copied from parcel-lineage) behaves as documented."""

from __future__ import annotations

from cnm.er.second_opinion import name_score, normalize


def test_legal_suffixes_and_punctuation_are_ignored() -> None:
    assert normalize("Acme Timber, L.L.C.") == "ACME TIMBER"
    assert name_score("Northway Forests LLC", "NORTHWAY FORESTS") == 100.0


def test_word_order_is_ignored() -> None:
    assert name_score("Timber Acme", "Acme Timber") == 100.0


def test_meaningful_words_are_kept() -> None:
    assert normalize("Kennebec Land Trust") == "KENNEBEC LAND TRUST"


def test_acronyms_score_low_against_full_names() -> None:
    assert name_score("DCC", "Danbury Cricket Community Inc") < 50
