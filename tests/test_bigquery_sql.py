"""The non-spatial BigQuery queries also run in DuckDB (the store's catalog is named `cnm`, like the dataset),
and give the same answers as the MCP tools. The spatial query differs by design and is not run here."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cnm import db

pytestmark = pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")
SQL = Path(__file__).resolve().parents[1] / "sql" / "bigquery" / "queries.sql"
PARAMS = {"org": "ein:020413555", "org_a": "ein:010532938", "org_b": "ein:132618801", "county": "Hancock"}


def statements() -> list[str]:
    text = "\n".join(line for line in SQL.read_text().splitlines() if not line.strip().startswith("--"))
    return [s.strip() for s in text.split(";") if s.strip() and "GEOGRAPHY" not in s and "ST_" not in s]


def test_portable_queries_match_tools() -> None:
    from cnm.agent import tools
    from cnm.agent.store import Store

    s = Store()
    results = []
    for stmt in statements():
        used = sorted(set(re.findall(r"@(\w+)", stmt)))
        sql = re.sub(r"@(\w+)", r"$\1", stmt)
        results.append(s.con.execute(sql, {k: PARAMS[k] for k in used}).fetchall())
    partners, shared, county, awards = results
    assert len({r[0] for r in partners}) == tools.get_partners(s, PARAMS["org"])["partner_count"]
    want = {f["funder"]["name"] for f in tools.shared_funders(s, PARAMS["org_a"], PARAMS["org_b"])["shared_funders"]}
    assert {r[0] for r in shared} == want
    top = tools.organizations_in_area(s, county="Hancock", limit=25)["holders"]
    assert [r[0] for r in county] == [h["name"] for h in top]
    got = sum(r[2] for r in awards)
    assert abs(got - tools.federal_awards(s, PARAMS["org"])["prime_awards_received"]["total_usd"]) < 1
