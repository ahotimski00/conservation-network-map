"""The BigQuery load runs the right steps and its checks catch mismatches, using a stand-in client.

The stand-in answers queries the way BigQuery would for a correct load: row counts from the loaded files,
no empty geometries, and DuckDB's own answers to each query. Tampering with an answer must fail its check.
The live test against real BigQuery is tests/test_bigquery_live.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pytest

from cnm import db

pytest.importorskip("google.cloud.bigquery")
pytestmark = pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")

from cnm import bq  # noqa: E402


class Row(tuple):  # type: ignore[type-arg]
    def values(self) -> tuple[Any, ...]:
        return tuple(self)


class Field:
    def __init__(self, name: str) -> None:
        self.name = name


class Result:
    def __init__(self, cols: list[str], rows: list[tuple[Any, ...]]) -> None:
        self.schema = [Field(c) for c in cols]
        self.rows = [Row(r) for r in rows]

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.rows)


class Job:
    def __init__(self, result: Result | None = None, output_rows: int = 0) -> None:
        self._result, self.output_rows = result, output_rows

    def result(self) -> Result | None:
        return self._result


class FakeClient:
    """Records loads and SQL; answers queries from the loaded files and DuckDB."""

    def __init__(self, dataset: str, tamper: dict[str, Any] | None = None) -> None:
        self.dataset, self.tamper = dataset, tamper or {}
        self.datasets: list[str] = []
        self.loads: dict[str, Any] = {}
        self.counts: dict[str, int] = {}
        self.sql: list[str] = []
        self.expected = bq.expected()
        self.by_sql = {bq.with_dataset(s, dataset): n for n, s in bq.statements().items()}

    def create_dataset(self, ds: Any, exists_ok: bool = False) -> None:
        self.datasets.append(ds.dataset_id)

    def load_table_from_file(self, fh: Any, table_id: str, job_config: Any, location: str) -> Job:
        table = table_id.rsplit(".", 1)[1]
        n = duckdb.sql(f"SELECT count(*) FROM read_parquet('{Path(fh.name).as_posix()}')").fetchall()[0][0]
        self.loads[table] = job_config
        self.counts[table] = n
        return Job(output_rows=n)

    def query(self, sql: str, job_config: Any, location: str) -> Job:
        self.sql.append(sql)
        if sql.startswith("CREATE OR REPLACE"):
            return Job(Result([], []))
        if sql.startswith("SELECT COUNT(*) AS n FROM "):
            return Job(Result(["n"], [(bq.view_counts()[sql.rsplit(".", 1)[1]],)]))
        if sql.startswith("SELECT COUNT(*) FROM "):
            return Job(Result(["f0_"], [(self.counts[sql.rsplit(".", 1)[1]],)]))
        if "COUNTIF(geom IS NULL)" in sql:
            base = bq.GEO_TABLES[sql.rsplit(".", 1)[1]]
            return Job(Result(["f0_", "f1_", "f2_"], [(self.counts[base], 0, 0)]))
        name = self.by_sql[sql]
        sent = {p.name for p in job_config.query_parameters}
        assert sent == set(bq.used_params(bq.statements()[name])), f"{name} got parameters {sent}"
        cols, rows = self.expected[name]
        rows = self.tamper.get(name, lambda r: r)(rows)
        return Job(Result(cols, rows))


def test_run_loads_every_table_and_every_check_passes(tmp_path: Path) -> None:
    from google.cloud import bigquery

    client = FakeClient("cnm_x")
    checks = bq.run("proj", "cnm_x", "US", client=client, files=tmp_path)
    assert client.datasets == ["cnm_x"]
    assert set(client.loads) == set(bq.TABLES)
    for cfg in client.loads.values():
        assert cfg.source_format == bigquery.SourceFormat.PARQUET
        assert cfg.write_disposition == bigquery.WriteDisposition.WRITE_TRUNCATE
    # load.sql runs against the chosen dataset, never the default `cnm`.
    creates = [s for s in client.sql if s.startswith("CREATE OR REPLACE")]
    assert len(creates) == 3 and all("cnm_x." in s and "cnm." not in s for s in creates)
    assert any("VIEW cnm_x.awards" in s for s in creates)
    assert len(checks) == len(bq.TABLES) * 2 + len(bq.GEO_TABLES) + len(bq.VIEWS) + len(bq.statements())
    assert all(c.ok for c in checks), [c for c in checks if not c.ok]


def test_wrong_answers_fail_their_checks(tmp_path: Path) -> None:
    def off_by_5_percent(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        (name, holding, acres), *rest = rows
        return [(name, holding, acres * 1.05), *rest]

    def drop_a_row(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        return rows[1:]

    client = FakeClient("cnm_y", tamper={bq.POLYGON: off_by_5_percent, "shared_funders": drop_a_row})
    failed = {c.name for c in bq.run("proj", "cnm_y", "US", client=client, files=tmp_path) if not c.ok}
    assert failed == {f"query {bq.POLYGON}", "query shared_funders"}


def test_polygon_tolerance() -> None:
    exp = [("A", "fee", 1000.0), ("B", "easement", 2.0)]
    assert bq.compare_polygon(exp, [("A", "fee", 1005.0), ("B", "easement", 2.3)])[0]  # 0.5% and 0.3 acre
    assert not bq.compare_polygon(exp, [("A", "fee", 1020.0), ("B", "easement", 2.0)])[0]  # 2% and 20 acres
    assert not bq.compare_polygon(exp, [("A", "fee", 1000.0)])[0]  # a holder missing


def test_dataset_substitution_and_fill() -> None:
    sql = "SELECT * FROM cnm.evidence e JOIN cnm.organizations o ON o.node_id = @org"
    assert bq.with_dataset(sql, "d") == "SELECT * FROM d.evidence e JOIN d.organizations o ON o.node_id = @org"
    assert bq.fill(sql, "d").endswith("o.node_id = 'ein:020413555'")
    assert all("cnm." not in s for s in bq.load_statements("d")) and len(bq.load_statements("d")) == 3
