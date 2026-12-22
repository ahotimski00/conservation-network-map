"""Load the DuckDB store into BigQuery and check BigQuery's answers against DuckDB.

`run()` exports the store to Parquet, loads the eleven tables the BigQuery SQL and the agent's BigQuery
backend need (replacing any earlier copy), runs sql/bigquery/load.sql to build the GEOGRAPHY tables and the
awards view, then verifies: row counts against the export, no missing or empty geometries, the view's row count, and
every query in sql/bigquery/queries.sql against DuckDB. The four
non-spatial queries must match exactly; the polygon query must match holder for holder, with acres
within 1% or 0.5 acre (BigQuery measures area on the sphere, DuckDB in EPSG:5070).

Needs the `bq` extra (`uv sync --extra bq`) and Google application default credentials
(`gcloud auth application-default login`). The client is passed in, so tests can use a stand-in.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cnm import db
from cnm.config import ROOT

SQL_DIR = ROOT / "sql" / "bigquery"
QUERIES_SQL = SQL_DIR / "queries.sql"
LOAD_SQL = SQL_DIR / "load.sql"
# The tables queries.sql and load.sql use, then the ones only the agent reads (cnm.agent.bq_store).
TABLES = ["organizations", "evidence", "parcel_holders", "parcel_counties", "parcels", "counties",
          "links", "sources", "known_gaps", "facts", "build_info"]
VIEWS = ["awards"]
GEO_TABLES = {"parcels_geo": "parcels", "counties_geo": "counties"}

# Same parameters as tests/test_bigquery_sql.py: Forest Society of Maine; Downeast Salmon Federation and
# Atlantic Salmon Federation; Hancock County; a box around Mount Desert Island (eval question q08).
PARAMS = {"org": "ein:020413555", "org_a": "ein:010532938", "org_b": "ein:132618801", "county": "Hancock",
          "wkt": "POLYGON((-68.45 44.22, -68.17 44.22, -68.17 44.45, -68.45 44.45, -68.45 44.22))"}
POLYGON = "organizations_in_area_polygon"
# DuckDB version of the polygon query: same intersection, area in EPSG:5070 (as the MCP tool measures it).
POLYGON_DUCKDB = """
SELECT o.name, h.holding,
       SUM(ST_Area(ST_Transform(ST_Intersection(p.geom, ST_GeomFromText($wkt)), 'EPSG:4326', 'EPSG:5070',
                                always_xy := true))) / 4046.8564224 AS acres
FROM parcels p
JOIN parcel_holders h USING (parcel_id)
JOIN organizations o USING (node_id)
WHERE ST_Intersects(p.geom, ST_GeomFromText($wkt))
GROUP BY 1, 2
ORDER BY acres DESC
"""
ACRE_TOL, ACRE_ABS = 0.01, 0.5

Rows = list[tuple[Any, ...]]


# ------------------------------------------------------------------------------------------- SQL
def statements() -> dict[str, str]:
    """Every named statement in queries.sql; the name comes from the '-- name: ...' line above each."""
    out: dict[str, str] = {}
    for chunk in QUERIES_SQL.read_text().split(";"):
        lines = chunk.strip().splitlines()
        # The comment line nearest the query names it (the file's own header comes earlier in the first chunk).
        header = next((ln for ln in reversed(lines) if re.match(r"-- \w[\w ()]*: ", ln)), None)
        body = "\n".join(ln for ln in lines if not ln.strip().startswith("--")).strip()
        if body and header is not None:
            out[re.sub(r"[^a-z0-9]+", "_", header[3:].split(":")[0].lower()).strip("_")] = body
    return out


def queries() -> dict[str, str]:
    """The non-spatial statements, which run unchanged in DuckDB."""
    return {k: v for k, v in statements().items() if "ST_" not in v and "GEOGRAPHY" not in v}


def with_dataset(sql: str, dataset: str) -> str:
    """Point the SQL's `cnm.` tables at another dataset."""
    return re.sub(r"\bcnm\.", f"{dataset}.", sql)


def fill(sql: str, dataset: str = "cnm") -> str:
    """Replace @params with quoted literals and `cnm.` with `dataset` (for pasting into the console)."""
    return re.sub(r"@(\w+)", lambda m: "'" + PARAMS[m.group(1)].replace("'", "''") + "'", with_dataset(sql, dataset))


def used_params(sql: str) -> list[str]:
    return sorted(set(re.findall(r"@(\w+)", sql)))


def load_statements(dataset: str) -> list[str]:
    text = "\n".join(ln for ln in LOAD_SQL.read_text().splitlines() if not ln.strip().startswith("--"))
    return [with_dataset(s.strip(), dataset) for s in text.split(";") if s.strip()]


# -------------------------------------------------------------------------------------- DuckDB side
def expected() -> dict[str, tuple[list[str], Rows]]:
    """Each query's answer from the DuckDB store: {name: (columns, rows)}."""
    out: dict[str, tuple[list[str], Rows]] = {}
    con = db.connect(read_only=True)
    try:
        for name, sql in queries().items():
            cur = con.execute(re.sub(r"@(\w+)", r"$\1", sql), {k: PARAMS[k] for k in used_params(sql)})
            out[name] = ([d[0] for d in cur.description], cur.fetchall())
        cur = con.execute(POLYGON_DUCKDB, {"wkt": PARAMS["wkt"]})
        out[POLYGON] = ([d[0] for d in cur.description], cur.fetchall())
    finally:
        con.close()
    return out


def view_counts() -> dict[str, int]:
    """Row count of each view in the DuckDB store."""
    con = db.connect(read_only=True)
    try:
        return {v: int(con.execute(f"SELECT count(*) FROM {v}").fetchall()[0][0]) for v in VIEWS}
    finally:
        con.close()


# ---------------------------------------------------------------------------------------- comparing
def norm(value: Any) -> str:
    """One comparable spelling per value: numbers to 6 significant digits, empty for NULL."""
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.6g}"
    except (TypeError, ValueError):
        return str(value)


def compare_exact(exp_cols: Sequence[str], exp_rows: Rows, act_cols: Sequence[str], act_rows: Rows) -> tuple[bool, str]:
    """Same columns and the same rows as a set (row order and NULL ordering differ between engines)."""
    if list(exp_cols) != list(act_cols):
        return False, f"columns differ: expected {list(exp_cols)}, got {list(act_cols)}"
    exp = sorted(tuple(norm(v) for v in r) for r in exp_rows)
    act = sorted(tuple(norm(v) for v in r) for r in act_rows)
    if exp != act:
        only_e, only_a = sorted(set(exp) - set(act)), sorted(set(act) - set(exp))
        return False, (f"{len(exp)} rows expected, {len(act)} from BigQuery; {len(only_e)} only in DuckDB "
                       f"(e.g. {only_e[:1]}), {len(only_a)} only in BigQuery (e.g. {only_a[:1]})")
    return True, f"{len(exp)} rows match"


def compare_polygon(exp_rows: Rows, act_rows: Rows) -> tuple[bool, str]:
    """Same (holder, holding) rows; acres within ACRE_TOL or ACRE_ABS."""
    exp = {(str(r[0]), str(r[1])): float(r[2]) for r in exp_rows}
    act = {(str(r[0]), str(r[1])): float(r[2]) for r in act_rows}
    if set(exp) != set(act):
        return False, (f"holders differ; only in DuckDB {sorted(set(exp) - set(act))[:3]}, "
                       f"only in BigQuery {sorted(set(act) - set(exp))[:3]}")
    if not exp:
        return False, "no rows"
    worst = max(exp, key=lambda k: abs(act[k] - exp[k]) / max(exp[k], 1e-9))
    rel = abs(act[worst] - exp[worst]) / max(exp[worst], 1e-9)
    off = [k for k in exp if abs(act[k] - exp[k]) > max(ACRE_TOL * exp[k], ACRE_ABS)]
    te, ta = sum(exp.values()), sum(act.values())
    detail = (f"{len(exp)} holder rows; total {ta:,.1f} acres vs {te:,.1f} in DuckDB ({(ta - te) / te:+.3%}); "
              f"largest difference {rel:.3%}, {abs(act[worst] - exp[worst]):.2f} acre "
              f"({worst[0]}, {worst[1]})")
    rule = f"{ACRE_TOL:.0%} or {ACRE_ABS} acre"
    return (not off), (f"{len(off)} rows outside {rule}: " if off else f"within {rule}: ") + detail


# -------------------------------------------------------------------------------------- BigQuery side
@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _query(client: Any, sql: str, location: str, params: dict[str, str] | None = None) -> tuple[list[str], Rows]:
    from google.cloud import bigquery

    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter(k, "STRING", v) for k, v in (params or {}).items()])
    result = client.query(sql, job_config=cfg, location=location).result()
    return [f.name for f in (result.schema or [])], [tuple(r.values()) for r in result]


def load_tables(client: Any, project: str, dataset: str, location: str, files: Path) -> dict[str, int]:
    """Create the dataset if missing and load each table's Parquet, replacing what is there."""
    from google.cloud import bigquery

    client.create_dataset(bigquery.Dataset(f"{project}.{dataset}"), exists_ok=True)
    cfg = bigquery.LoadJobConfig(source_format=bigquery.SourceFormat.PARQUET,
                                 write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    loaded: dict[str, int] = {}
    for table in TABLES:
        with (files / f"{table}.parquet").open("rb") as fh:
            job = client.load_table_from_file(fh, f"{project}.{dataset}.{table}", job_config=cfg, location=location)
        job.result()
        loaded[table] = int(job.output_rows or 0)
    return loaded


def verify(client: Any, dataset: str, location: str, export_counts: dict[str, int]) -> list[Check]:
    """Row counts, geometry conversion and every query, each as one Check."""
    checks: list[Check] = []
    for table in TABLES:
        _, rows = _query(client, f"SELECT COUNT(*) FROM {dataset}.{table}", location)
        n = int(rows[0][0])
        checks.append(Check(f"rows {table}", n == export_counts[table],
                            f"{n} in BigQuery, {export_counts[table]} exported"))
    for geo, base in GEO_TABLES.items():
        _, rows = _query(client, f"SELECT COUNT(*), COUNTIF(geom IS NULL), COUNTIF(ST_ISEMPTY(geom)) "
                                 f"FROM {dataset}.{geo}", location)
        n, missing, empty = (int(v) for v in rows[0])
        checks.append(Check(f"geography {geo}", n == export_counts[base] and missing == 0 and empty == 0,
                            f"{n} rows ({export_counts[base]} exported), {missing} missing, {empty} empty geometries"))
    for view, want_n in view_counts().items():
        _, rows = _query(client, f"SELECT COUNT(*) AS n FROM {dataset}.{view}", location)
        n = int(rows[0][0])
        checks.append(Check(f"view {view}", n == want_n, f"{n} rows in BigQuery, {want_n} in DuckDB"))
    want = expected()
    for name, sql in statements().items():
        cols, rows = _query(client, with_dataset(sql, dataset), location, {k: PARAMS[k] for k in used_params(sql)})
        exp_cols, exp_rows = want[name]
        ok, detail = (compare_polygon(exp_rows, rows) if name == POLYGON
                      else compare_exact(exp_cols, exp_rows, cols, rows))
        checks.append(Check(f"query {name}", ok, detail))
    return checks


def run(project: str, dataset: str = "cnm", location: str = "US", client: Any | None = None,
        files: Path | None = None) -> list[Check]:
    """Export, load, build GEOGRAPHY tables, verify. Returns the checks; all must pass."""
    if client is None:
        from google.cloud import bigquery

        client = bigquery.Client(project=project, location=location)
    files = files or db.BQ_DIR
    export_counts = db.export_bq(files)
    loaded = load_tables(client, project, dataset, location, files)
    checks = [Check(f"load {t}", loaded[t] == export_counts[t], f"{loaded[t]} rows loaded") for t in TABLES]
    for stmt in load_statements(dataset):
        _query(client, stmt, location)
    return checks + verify(client, dataset, location, export_counts)
