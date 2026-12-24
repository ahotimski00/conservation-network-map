"""Federal prime award dollars by state and local agency, with each one's share of all federal money."""

from __future__ import annotations

import polars as pl

from cnm.db import connect

SQL = """
    SELECT o.name, o.node_type, count(*) AS awards, sum(e.amount_usd) AS dollars
    FROM evidence e JOIN organizations o ON o.node_id = e.target
    WHERE e.edge_type = 'federal_award'
    GROUP BY ALL
"""


def main() -> None:
    con = connect()
    df = pl.DataFrame(con.execute(SQL).fetchall(), schema=["name", "node_type", "awards", "dollars"], orient="row")
    total = df["dollars"].sum()
    agencies = df.filter(pl.col("node_type") == "state_local_agency").sort("dollars", descending=True)
    agencies = agencies.with_columns(share=pl.col("dollars") / total, cum_share=pl.col("dollars").cum_sum() / total)
    print(f"all federal prime awards: ${total / 1e6:,.1f}M")
    print(
        f"state_local_agency: {agencies.height} recipients, ${agencies['dollars'].sum() / 1e6:,.1f}M "
        f"({agencies['dollars'].sum() / total:.1%})"
    )
    for name, _, n, d, s, c in agencies.head(10).iter_rows():
        print(f"  {name[:60]:60} {n:4} awards  ${d / 1e6:7.1f}M  {s:6.1%}  cumulative {c:6.1%}")


if __name__ == "__main__":
    main()
