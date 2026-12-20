"""Compare parcel-lineage's name score with this project's match score on the hand-labeled sample.

parcel-lineage normalizes names (drops LLC, INC, CORP and the like) and scores with rapidfuzz
token_sort_ratio. This script scores each labeled (raw name, matched IRS name) pair that way and
compares how well each score separates correct from incorrect matches. parcel-lineage is loaded
for this run only, not added as a dependency:

    uv run --with ../parcel-lineage python scripts/compare_parcel_lineage_scoring.py
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
from parcel_lineage.entity_resolution import LEGAL_TOKENS, _normalize
from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "review" / "er_labels.csv"
OUT = ROOT / "outputs" / "parcel_lineage_scoring_comparison.csv"


def pl_score(a: str, b: str) -> float:
    """parcel-lineage's scoring: legal tokens dropped, then token_sort_ratio."""
    return float(fuzz.token_sort_ratio(_normalize(a, LEGAL_TOKENS), _normalize(b, LEGAL_TOKENS)))


def auc(scores: pl.Series, positive: pl.Series) -> float:
    """Probability that a random correct match outscores a random incorrect one (ties count half)."""
    pos = scores.filter(positive).to_list()
    neg = scores.filter(~positive).to_list()
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def at_threshold(d: pl.DataFrame, col: str, t: float) -> str:
    kept = d.filter(pl.col(col) >= t)
    if kept.height == 0:
        return f">= {t:g}: keeps 0"
    return (f">= {t:g}: keeps {kept.height} of {d.height}, "
            f"{kept['correct'].sum()} correct, {kept.height - kept['correct'].sum()} wrong")


def main() -> None:
    d = pl.read_csv(LABELS, infer_schema_length=0).filter(pl.col("label").is_in(["correct", "incorrect"]))
    d = d.with_columns(
        pl.col("score").cast(pl.Float64).alias("cnm_score"),
        (pl.col("label") == "correct").alias("correct"),
        pl.struct("raw_name", "matched_name").map_elements(
            lambda r: pl_score(r["raw_name"], r["matched_name"]), return_dtype=pl.Float64).alias("pl_score"),
    )
    print(f"{d.height} labeled matches: {d['correct'].sum()} correct, {(~d['correct']).sum()} incorrect")
    for col in ("cnm_score", "pl_score"):
        print(f"{col}: AUC {auc(d[col], d['correct']):.3f}")
    for t in (80, 90, 95):
        print("  parcel-lineage", at_threshold(d, "pl_score", t))
    print("As a second-opinion check on matches the resolver accepted (auto band):")
    auto = d.filter(pl.col("band") == "auto")
    for t in (50, 60, 70):
        flagged = auto.filter(pl.col("pl_score") < t)
        print(f"  flag if parcel-lineage score < {t}: {flagged.height} flagged, "
              f"{(~flagged['correct']).sum()} of {(~auto['correct']).sum()} wrong auto matches caught")
    print("Generic-name trap (why the resolver weights rare words):")
    for a, b in (("Kennebunk Land Trust", "Kittery Land Trust"), ("Friends of Nature", "Nature Friends")):
        print(f"  parcel-lineage score {pl_score(a, b):.1f}: {a} vs {b}")
    print("Incorrect matches, both scores:")
    for r in d.filter(~pl.col("correct")).sort("cnm_score", descending=True).iter_rows(named=True):
        print(f"  cnm {r['cnm_score']:5.1f} | pl {r['pl_score']:5.1f} | "
              f"{r['raw_name'][:38]} -> {r['matched_name'][:38]}")
    OUT.parent.mkdir(exist_ok=True)
    keep = ["source", "band", "raw_name", "matched_name", "matched_place", "label", "cnm_score", "pl_score"]
    d.select(keep).write_csv(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
