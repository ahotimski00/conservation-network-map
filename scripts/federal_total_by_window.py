"""Federal prime award totals by fiscal-year window and recipient type, to check the "$581M since 2015" wording."""

from __future__ import annotations

import polars as pl

from cnm.db import connect

SQL = """
    SELECT CASE WHEN e.year < 2015 THEN 'FY2008 to FY2014' ELSE 'FY2015 to FY2026' END AS window,
           o.node_type, count(*) AS awards, sum(e.amount_usd) AS dollars
    FROM evidence e JOIN organizations o ON o.node_id = e.target
    WHERE e.edge_type = 'federal_award'
    GROUP BY ALL
"""


def summarize(label: str, d: pl.DataFrame) -> None:
    """Print award count, dollar total and share by recipient type."""
    tot = d["dollars"].sum()
    by = d.group_by("node_type").agg(pl.col("dollars").sum()).sort("dollars", descending=True)
    shares = ", ".join(f"{t} {v / tot:.1%}" for t, v in by.iter_rows())
    print(f"{label}: {d['awards'].sum():,} awards, ${tot / 1e6:,.1f}M; {shares}")


def main() -> None:
    con = connect()
    df = pl.DataFrame(con.execute(SQL).fetchall(), schema=["window", "node_type", "awards", "dollars"], orient="row")
    lo, hi = con.execute("SELECT min(year), max(year) FROM evidence WHERE edge_type = 'federal_award'").fetchone()
    print(f"federal_award years: FY{lo} to FY{hi}")
    summarize("all years", df)
    for w in sorted(df["window"].unique()):
        summarize(w, df.filter(pl.col("window") == w))


if __name__ == "__main__":
    main()
