"""The agent's BigQuery Store, offline: settings, guards, parameters, and the same answers as DuckDB.

A stand-in client runs the BigQuery Store's SQL on the DuckDB store, translating the one non-spatial
difference (array parameters), so every non-spatial tool can be compared answer for answer. The spatial
SQL and the service account's permissions are checked live in tests/test_agent_bigquery_live.py.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from cnm import db

pytest.importorskip("google.cloud.bigquery")

from cnm.agent import tools
from cnm.agent.bq_store import BigQueryStore, _param, impersonated_client
from cnm.agent.store import Store, open_store

needs_db = pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")
MCHT, FSM, KELT = "ein:237099105", "ein:020413555", "Kennebec Estuary Land Trust"


class Row(dict):  # type: ignore[type-arg]
    pass


class Job:
    def __init__(self, rows: list[Row]) -> None:
        self._rows = rows

    def result(self) -> list[Row]:
        return self._rows


class DuckClient:
    """Answers BigQuery-dialect SQL from the DuckDB store and records what it was sent."""

    def __init__(self) -> None:
        self.con = db.connect(read_only=True)
        self.sent: list[tuple[str, Any]] = []

    def query(self, sql: str, job_config: Any, location: str) -> Job:
        self.sent.append((sql, job_config))
        params = [p.values if hasattr(p, "values") else p.value for p in job_config.query_parameters]
        cur = self.con.execute(sql.replace("IN UNNEST(?)", "IN (SELECT unnest(?))"), params)
        cols = [d[0] for d in cur.description or []]
        return Job([Row(zip(cols, r, strict=True)) for r in cur.fetchall()])


@pytest.fixture(scope="module")
def pair() -> tuple[Store, BigQueryStore, DuckClient]:
    if not db.DB_PATH.exists():
        pytest.skip("run `uv run cnm db` first")
    client = DuckClient()
    return Store(), BigQueryStore(project="proj", dataset="cnm_x", client=client), client


# ------------------------------------------------------------------------------------ settings
def test_bigquery_backend_refuses_to_start_without_the_service_account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CNM_BACKEND", "bigquery")
    monkeypatch.setenv("CNM_BQ_PROJECT", "proj")
    monkeypatch.delenv("CNM_BQ_SERVICE_ACCOUNT", raising=False)
    with pytest.raises(RuntimeError, match="never as your own login"):
        open_store()
    monkeypatch.delenv("CNM_BQ_PROJECT")
    with pytest.raises(RuntimeError, match="CNM_BQ_PROJECT"):
        open_store()
    monkeypatch.setenv("CNM_BACKEND", "postgres")
    with pytest.raises(RuntimeError, match="'duckdb' or 'bigquery'"):
        open_store()


def test_only_service_account_emails_are_impersonated() -> None:
    for bad in ["someone@gmail.com", "cnm-agent-reader", "x@proj.iam.gserviceaccount.com"]:
        with pytest.raises(RuntimeError, match="not a service account email"):
            impersonated_client("proj", bad)


def test_parameters_get_bigquery_types() -> None:
    assert (_param("a").type_, _param(3).type_, _param(2.5).type_, _param(True).type_) == (
        "STRING", "INT64", "FLOAT64", "BOOL")
    arr = _param(["grant", "federal_award"])
    assert arr.array_type == "STRING" and arr.values == ["grant", "federal_award"] and arr.name is None


# --------------------------------------------------------------------------------------- guards
@needs_db
def test_every_query_is_capped_and_scoped_to_the_dataset(pair) -> None:  # type: ignore[no-untyped-def]
    _, bqs, client = pair
    tools.get_organization(bqs, MCHT)
    assert client.sent
    for _, cfg in client.sent:
        assert cfg.maximum_bytes_billed == 1_000_000_000
        assert cfg.default_dataset.project == "proj" and cfg.default_dataset.dataset_id == "cnm_x"
        assert cfg.labels == {"app": "cnm-agent"}


@needs_db
def test_writes_never_reach_bigquery(pair) -> None:  # type: ignore[no-untyped-def]
    _, bqs, client = pair
    before = len(client.sent)
    for sql in ["DELETE FROM organizations WHERE TRUE", "CREATE TABLE x AS SELECT 1", "  insert into x values (1)",
                "MERGE organizations USING x ON FALSE WHEN NOT MATCHED THEN INSERT ROW"]:
        with pytest.raises(PermissionError, match="only SELECT"):
            bqs.rows(sql)
    assert len(client.sent) == before


def test_bigquery_spatial_sql_uses_geography_tables_only() -> None:
    for sql in (tools.POLYGON_AREA["bigquery"], tools.POLYGON_INFO["bigquery"]):
        assert sql.count("?") == 1
        assert not re.search(r"ST_Transform|ST_GeomFromText|ST_IsValid|bool_or|unnest|EPSG", sql, re.IGNORECASE)
        assert re.search(r"\b(parcels_geo|counties_geo)\b", sql)
    for sql in (tools.POLYGON_AREA["duckdb"], tools.POLYGON_INFO["duckdb"]):
        assert sql.count("?") == 1


# ----------------------------------------------------------------------------- same answers
def _same(a: Any, b: Any) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


CALLS = [
    ("search_organizations", {"query": "salmon"}),
    ("search_organizations", {"query": "land trust", "county": "Hancock", "node_type": "nonprofit"}),
    ("get_organization", {"org": "Maine Coast Heritage Trust"}),
    ("get_partners", {"org": FSM, "limit": 100}),
    ("get_partners", {"org": MCHT, "edge_types": ["grant", "co_held_easement"], "year_from": 2018}),
    ("shared_funders", {"org_a": "Downeast Salmon Federation", "org_b": "Atlantic Salmon Federation"}),
    ("organizations_in_area", {"county": "Hancock", "holding": "easement"}),
    ("federal_awards", {"org": KELT, "include_subawards": True}),
    ("federal_awards", {"org": "agency:noaa", "fy_from": 2020}),
    ("about_data", {}),
]


@needs_db
@pytest.mark.parametrize(("tool", "args"), CALLS, ids=[f"{t}-{i}" for i, (t, _) in enumerate(CALLS)])
def test_non_spatial_tools_answer_the_same_on_both_backends(pair, tool: str, args: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    duck, bqs, _ = pair
    fn = getattr(tools, tool)
    want, got = fn(duck, **args), fn(bqs, **args)
    if tool == "about_data":
        assert (want.pop("backend"), got.pop("backend")) == ("duckdb", "bigquery")
    assert _same(want, got)


@needs_db
def test_explain_edge_and_trace_on_bigquery(pair) -> None:  # type: ignore[no-untyped-def]
    duck, bqs, _ = pair
    link_id = tools.get_partners(bqs, FSM)["partners"][0]["link_id"]
    assert _same(tools.explain_edge(duck, link_id=link_id), tools.explain_edge(bqs, link_id=link_id))
    bqs.trace.clear()
    tools.get_organization(bqs, MCHT)
    assert bqs.trace and all(t.sql.startswith(("SELECT", "WITH")) and t.ms >= 0 for t in bqs.trace)
