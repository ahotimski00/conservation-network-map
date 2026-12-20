"""A second, independent name score for checking fuzzy matches.

Copied from parcel-lineage (MIT, Al Hotimski): `parcel_lineage.entity_resolution._normalize` with
its legal-suffix list, scored with rapidfuzz `token_sort_ratio`. It compares two names as plain
strings: legal suffixes dropped, word order ignored, no word weighting and no location. That makes
it a useful cross-check on the main resolver, which weights rare words and location, and a poor
resolver on its own (it scores "Friends of Nature" against "Nature Friends" at 90).
"""

from __future__ import annotations

from rapidfuzz import fuzz

# Unambiguous legal-entity suffixes, dropped before scoring. Meaningful words such as TRUST, CLUB
# or ASSOCIATION are kept.
LEGAL_TOKENS = frozenset(
    {"LLC", "INC", "CO", "CORP", "CORPORATION", "LP", "LLP", "LTD", "COMPANY", "INCORPORATED"}
)


def normalize(name: str, drop_tokens: frozenset[str] = LEGAL_TOKENS) -> str:
    """Upper-case, strip commas and periods, unify LLC spellings, drop legal suffixes."""
    text = name.upper().strip().replace(",", " ").replace(".", "")
    for variant in ("L L C", "LIMITED LIABILITY COMPANY"):
        text = text.replace(variant, "LLC")
    return " ".join(t for t in text.split() if t not in drop_tokens)


def name_score(a: str, b: str) -> float:
    """0 to 100: word-order-insensitive similarity of two names after normalization."""
    return float(fuzz.token_sort_ratio(normalize(a), normalize(b)))
