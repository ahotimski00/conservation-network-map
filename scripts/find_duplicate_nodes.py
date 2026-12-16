"""Find organizations that may appear twice in the finished network.

Entity resolution matches each source's names to IRS records, but a name that fails to match
becomes its own name-only node (`org:` id). If the same organization also has an IRS node
(`ein:` id), the map shows it twice. This check compares every pair of organization nodes in
`data/processed/nodes.parquet` and flags pairs whose normalized names are equal, nearly equal,
or where one name is the other plus extra words (often a town: "The Conservation Fund
Arlington").

Writes `outputs/duplicate_candidates.csv` and prints a short summary.

    uv run python scripts/find_duplicate_nodes.py
"""

from __future__ import annotations

import logging
from itertools import combinations
from pathlib import Path

import polars as pl
from rapidfuzz import fuzz

from cnm.config import PROCESSED
from cnm.er.normalize import normalize
from cnm.er.pipeline import MENTIONS_PATH
from cnm.graph.build import _slug

OUT = Path(__file__).resolve().parent.parent / "outputs" / "duplicate_candidates.csv"
SIMILAR = 92  # token_sort_ratio on normalized names
MIN_TOKENS = 2  # a contained name needs at least this many tokens ("land trust" alone is too generic)

log = logging.getLogger("dupes")


def candidates(nodes: pl.DataFrame) -> pl.DataFrame:
    """Score every pair of organization nodes and keep the likely duplicates."""
    orgs = nodes.filter(pl.col("id").str.starts_with("ein:") | pl.col("id").str.starts_with("org:"))
    recs = [(r["id"], r["name"], normalize(r["name"])) for r in orgs.select("id", "name").to_dicts()]
    rows: list[dict[str, object]] = []
    for (id1, name1, n1), (id2, name2, n2) in combinations(recs, 2):
        if not n1 or not n2:
            continue
        t1, t2 = set(n1.split()), set(n2.split())
        short, long_ = (t1, t2) if len(t1) <= len(t2) else (t2, t1)
        if n1 == n2:
            reason, score = "same normalized name", 100.0
        elif len(short) >= MIN_TOKENS and short < long_:
            reason, score = f"contained, extra words: {' '.join(sorted(long_ - short))}", 95.0
        else:
            score = fuzz.token_sort_ratio(n1, n2)
            if score < SIMILAR:
                continue
            reason = "similar spelling"
        rows.append({"id_a": id1, "name_a": name1, "id_b": id2, "name_b": name2, "score": score, "reason": reason})
    schema = {"id_a": pl.Utf8, "name_a": pl.Utf8, "id_b": pl.Utf8, "name_b": pl.Utf8, "score": pl.Float64,
              "reason": pl.Utf8}
    out = pl.DataFrame(rows, schema=schema)
    # Pairs involving a name-only node are the usual culprit; list those first.
    return out.with_columns(
        name_only=pl.col("id_a").str.starts_with("org:") | pl.col("id_b").str.starts_with("org:")
    ).sort(["name_only", "score"], descending=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    nodes = pl.read_parquet(PROCESSED / "nodes.parquet").rename({"node_id": "id"})
    n_org = nodes.filter(pl.col("id").str.starts_with("ein:") | pl.col("id").str.starts_with("org:")).height
    log.info("organization nodes: %d of %d", n_org, nodes.height)
    found = candidates(nodes)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    found.write_csv(OUT)
    log.info("candidate pairs: %d (%d involve a name-only node)", found.height, found["name_only"].sum())
    for r in found.head(15).to_dicts():
        log.info("  %-34.34s | %-34.34s | %s", r["name_a"], r["name_b"], r["reason"])
    # For name-only nodes in a pair: the source spellings behind them, which is what an alias line needs.
    flagged = {i for r in found.filter(pl.col("name_only")).to_dicts() for i in (r["id_a"], r["id_b"])}
    flagged = {i for i in flagged if i.startswith("org:")}
    if flagged:
        m = pl.read_parquet(MENTIONS_PATH).filter(pl.col("band") == "reject")
        m = m.with_columns(org=pl.lit("org:") + pl.col("raw").map_elements(_slug, return_dtype=pl.Utf8))
        m = m.filter(pl.col("org").is_in(list(flagged)))
        summary = m.group_by("org", "raw", "source").agg(n=pl.len(), best=pl.col("score").max()).sort("org", "raw")
        log.info("source spellings behind the flagged name-only nodes:")
        for r in summary.to_dicts():
            log.info("  %s <- %r (%s, %d records, best match score %.0f)", r["org"], r["raw"], r["source"], r["n"],
                     r["best"] or 0)
    log.info("full list: %s", OUT)


if __name__ == "__main__":
    main()
