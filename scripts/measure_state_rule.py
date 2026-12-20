"""Measure a candidate rule: a name-only match is auto-accepted only if the source's state agrees with
the matched organization's state in the IRS Business Master File.

Only sources that give the recipient's own address count (990 Schedule I recipients, USAspending
recipients and subrecipients). Parcel and PAD-US holders carry the region as a hint, not an address,
so they are left out. Prints how many auto-accepted fuzzy matches the rule would move to review,
how many touch organizations on the map, and the pairs it would move.

    uv run python scripts/measure_state_rule.py
Writes outputs/state_rule_disagreements.csv.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

from cnm.er.pipeline import MENTIONS_PATH, _mentions
from cnm.sources.bmf import BMF_PATH

ROOT = Path(__file__).resolve().parents[1]
NODES = ROOT / "data" / "processed" / "nodes.parquet"
OUT = ROOT / "outputs" / "state_rule_disagreements.csv"


def source_states() -> pl.DataFrame:
    """Source-given state per (source, record_id, role), for sources whose state is a real address."""
    rows = [(m.source, m.record_id, m.role, m.state) for m in _mentions()
            if not m.state_is_hint and m.state and not m.ein]
    return pl.DataFrame(rows, schema=["source", "record_id", "role", "source_state"], orient="row").unique()


def main() -> None:
    auto = pl.read_parquet(MENTIONS_PATH).filter((pl.col("method") == "fuzzy") & (pl.col("band") == "auto"))
    bmf = pl.read_parquet(BMF_PATH).select(("ein:" + pl.col("ein")).alias("node_id"),
                                           pl.col("name").alias("irs_name"), pl.col("state").alias("irs_state"))
    on_map = set(pl.read_parquet(NODES)["node_id"])
    d = (auto.join(source_states(), on=["source", "record_id", "role"], how="inner")
         .join(bmf, on="node_id", how="left")
         .with_columns((pl.col("source_state") == pl.col("irs_state")).alias("agrees"),
                       pl.col("node_id").is_in(list(on_map)).alias("on_map")))
    print(f"{auto.height} auto-accepted fuzzy mentions; {d.height} have a source address state")
    print(d.group_by("source").agg(pl.len().alias("with_state"), (~pl.col("agrees")).sum().alias("disagree"))
          .sort("source").rows())
    off = d.filter(~pl.col("agrees"))
    pairs = (off.group_by("raw", "node_id", "irs_name", "source_state", "irs_state", "on_map")
             .agg(pl.len().alias("mentions"), pl.col("source").unique().sort().str.join(",").alias("sources"))
             .sort(["on_map", "mentions"], descending=True))
    print(f"Rule would move {off.height} mentions ({pairs.height} distinct pairs) to review; "
          f"{pairs.filter('on_map').height} pairs ({off.filter('on_map').height} mentions) involve map nodes")
    for r in pairs.head(30).iter_rows(named=True):
        flag = "MAP" if r["on_map"] else "   "
        print(f"  {flag} {r['mentions']:3d}x {r['source_state']}->{r['irs_state']} | "
              f"{r['raw'][:36]} -> {(r['irs_name'] or '?')[:36]}")
    OUT.parent.mkdir(exist_ok=True)
    pairs.write_csv(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
