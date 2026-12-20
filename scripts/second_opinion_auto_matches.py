"""Score every auto-accepted fuzzy match with the second-opinion name score.

Lists the distinct (raw name, matched IRS name) pairs the resolver auto-accepted, scores each with
cnm.er.second_opinion.name_score, prints the distribution and the lowest-scoring pairs, and writes
all pairs to outputs/second_opinion_auto_matches.csv for review.

    uv run python scripts/second_opinion_auto_matches.py
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl

from cnm.er.pipeline import MENTIONS_PATH
from cnm.er.second_opinion import name_score

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs" / "second_opinion_auto_matches.csv"
NODES = ROOT / "data" / "processed" / "nodes.parquet"
CUTS = (40, 50, 60, 70)


def top_name(candidates: str | None) -> str | None:
    c = json.loads(candidates) if candidates else []
    return c[0]["name"] if c else None


def main() -> None:
    m = pl.read_parquet(MENTIONS_PATH).filter((pl.col("method") == "fuzzy") & (pl.col("band") == "auto"))
    # The matched IRS name is the top candidate; rows resolved from the cache carry no candidates, so
    # fall back to the organization's name in nodes.parquet.
    names = pl.read_parquet(NODES).select("node_id", pl.col("name").alias("node_name"))
    pairs = (
        m.join(names, on="node_id", how="left")
        .with_columns(pl.col("candidates").map_elements(top_name, return_dtype=pl.String).alias("cand_name"))
        .with_columns(pl.coalesce("cand_name", "node_name").alias("matched_name"))
        .filter(pl.col("matched_name").is_not_null())
        .group_by("raw", "matched_name", "node_id")
        .agg(pl.len().alias("mentions"), pl.col("score").first().alias("cnm_score"),
             pl.col("source").unique().sort().str.join(",").alias("sources"))
    )
    pairs = pairs.with_columns(
        pl.struct("raw", "matched_name").map_elements(lambda r: name_score(r["raw"], r["matched_name"]),
                                                      return_dtype=pl.Float64).alias("second_opinion")
    ).sort("second_opinion")
    print(f"{m.height} auto-accepted fuzzy mentions, {pairs.height} distinct pairs")
    for cut in CUTS:
        low = pairs.filter(pl.col("second_opinion") < cut)
        print(f"  second opinion < {cut}: {low.height} pairs, {low['mentions'].sum()} mentions")
    print("Lowest 15:")
    for r in pairs.head(15).iter_rows(named=True):
        print(f"  {r['second_opinion']:5.1f} | cnm {r['cnm_score']:5.1f} | {r['mentions']:4d}x | "
              f"{r['raw'][:34]} -> {r['matched_name'][:34]}")
    OUT.parent.mkdir(exist_ok=True)
    pairs.write_csv(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
