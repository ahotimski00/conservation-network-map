"""Build the DuckDB store that the MCP server, the tests and the cloud export read.

The polars pipeline writes Parquet; this step loads those files, the parcel GeoParquet and
the county boundaries into one DuckDB file with the spatial extension, plus the source
dates, matching precision and known gaps, so every downstream reader sees one snapshot.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import yaml

from cnm import __version__
from cnm.config import CONFIG_DIR, INTERIM, PROCESSED, ROOT, WEB_DATA

DB_PATH = PROCESSED / "cnm.duckdb"
EXT_DIR = ROOT / ".duckdb_extensions"
ACRE_M2 = 4046.8564224
EQUAL_AREA = "EPSG:5070"  # CONUS Albers, equal-area: used for every area figure

# How each evidence row's two ends were identified, from the pipeline's review_status.
MATCH_BASIS = {
    "verified_record": "Both ends identified by a key in the record itself "
                       "(EIN, award recipient, or the public-body table)",
    "auto_matched": "At least one end matched by name above the auto-accept threshold",
    "name_only": "Holder kept by name: no IRS record matched (dissolved or never registered)",
}


def connect(path: Path = DB_PATH, read_only: bool = True) -> duckdb.DuckDBPyConnection:
    """Open the store with the spatial extension loaded from the repo-local extension folder."""
    if read_only and not path.exists():
        raise FileNotFoundError(f"{path} not found; run `uv run cnm db` (or `cnm rebuild`) first")
    con = duckdb.connect(str(path), read_only=read_only, config={"extension_directory": str(EXT_DIR)})
    try:
        con.execute("LOAD spatial")
    except duckdb.Error:
        con.execute("INSTALL spatial")
        con.execute("LOAD spatial")
    return con


def _git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _q(p: Path) -> str:
    return str(p).replace("'", "''")


def _geometry_expr(con: duckdb.DuckDBPyConnection, parquet: Path, col: str = "geometry") -> str:
    """GeoParquet geometry arrives as GEOMETRY or as WKB depending on the DuckDB build."""
    typ = con.execute(f"SELECT typeof({col}) FROM read_parquet('{_q(parquet)}') LIMIT 1").fetchone()
    return col if typ and str(typ[0]).upper().startswith("GEOMETRY") else f"ST_GeomFromWKB({col})"


def _load_tables(con: duckdb.DuckDBPyConnection) -> None:
    nodes, edges, agg = (PROCESSED / f"{n}.parquet" for n in ("nodes", "edges", "edges_agg"))
    fp = PROCESSED / "footprints.parquet"
    for p in (nodes, edges, agg, fp):
        if not p.exists():
            raise FileNotFoundError(f"{p} is missing; run `uv run cnm build` first")

    con.execute(f"CREATE TABLE links AS SELECT * FROM read_parquet('{_q(agg)}')")
    con.execute(f"""
        CREATE TABLE evidence AS
        SELECT e.*, l.agg_id,
               CASE e.review_status {" ".join(f"WHEN '{k}' THEN '{v}'" for k, v in MATCH_BASIS.items())}
               END AS match_basis
        FROM read_parquet('{_q(edges)}') e
        LEFT JOIN links l ON l.edge_type = e.edge_type
            AND ((l.source = e.source AND l.target = e.target)
                 -- undirected links are stored with their ends sorted
                 OR (NOT e.directed AND l.source = e.target AND l.target = e.source))
    """)

    geom = _geometry_expr(con, fp)
    con.execute(f"""
        CREATE TABLE parcels AS
        SELECT mcl_objectid AS parcel_id, mcl_id, acq_year, gis_acres, gap, lmf,
               {geom} AS geom
        FROM read_parquet('{_q(fp)}')
    """)
    # Repair invalid rings before any overlay; the count is kept in build_info.
    con.execute("ALTER TABLE parcels ADD COLUMN geom_repaired BOOLEAN")
    con.execute("UPDATE parcels SET geom_repaired = NOT ST_IsValid(geom)")
    con.execute("UPDATE parcels SET geom = ST_MakeValid(geom) WHERE geom_repaired")
    con.execute(f"""
        ALTER TABLE parcels ADD COLUMN acres DOUBLE;
        UPDATE parcels
        SET acres = ST_Area(ST_Transform(geom, 'EPSG:4326', '{EQUAL_AREA}', always_xy := true)) / {ACRE_M2};
        ALTER TABLE parcels ADD COLUMN lon DOUBLE;
        ALTER TABLE parcels ADD COLUMN lat DOUBLE;
        UPDATE parcels SET lon = ST_X(ST_PointOnSurface(geom)), lat = ST_Y(ST_PointOnSurface(geom));
    """)
    con.execute(f"""
        CREATE TABLE parcel_holders AS
        SELECT mcl_objectid AS parcel_id, h1 AS node_id, 1 AS holder_rank, k1 AS holding
        FROM read_parquet('{_q(fp)}') WHERE h1 IS NOT NULL
        UNION ALL
        SELECT mcl_objectid, h2, 2, k2 FROM read_parquet('{_q(fp)}') WHERE h2 IS NOT NULL
    """)

    counties = WEB_DATA / "counties.geojson"
    con.execute(f"CREATE TABLE counties AS SELECT name, geom FROM ST_Read('{_q(counties)}')")
    con.execute(f"""
        CREATE TABLE parcel_counties AS
        SELECT p.parcel_id, c.name AS county,
               ST_Area(ST_Transform(ST_Intersection(p.geom, c.geom), 'EPSG:4326', '{EQUAL_AREA}', always_xy := true))
                 / {ACRE_M2} AS acres_in_county
        FROM parcels p JOIN counties c ON ST_Intersects(p.geom, c.geom)
    """)
    # Small islands fall outside the generalized (1:500k) county lines: give them the nearest county.
    con.execute("""
        INSERT INTO parcel_counties
        SELECT parcel_id, county, acres FROM (
            SELECT p.parcel_id, c.name AS county, p.acres,
                   row_number() OVER (PARTITION BY p.parcel_id ORDER BY ST_Distance(p.geom, c.geom)) AS rk
            FROM parcels p CROSS JOIN counties c
            WHERE NOT EXISTS (SELECT 1 FROM parcel_counties pc WHERE pc.parcel_id = p.parcel_id)
        ) WHERE rk = 1
    """)

    # Organizations, with an anchor point at the acre-weighted center of their mapped land.
    con.execute(f"""
        CREATE TABLE organizations AS
        WITH anchor AS (
            SELECT h.node_id,
                   sum(p.lon * p.acres) / nullif(sum(p.acres), 0) AS anchor_lon,
                   sum(p.lat * p.acres) / nullif(sum(p.acres), 0) AS anchor_lat
            FROM parcel_holders h JOIN parcels p USING (parcel_id)
            GROUP BY h.node_id
        )
        SELECT n.*, a.anchor_lon, a.anchor_lat
        FROM read_parquet('{_q(nodes)}') n LEFT JOIN anchor a USING (node_id)
    """)

    con.execute("""
        CREATE VIEW awards AS
        SELECT e.edge_id, e.agg_id, e.edge_type, e.source AS payer_id, sp.name AS payer,
               e.target AS recipient_id, rc.name AS recipient, e.year AS fiscal_year, e.amount_usd,
               e.program, e.place, e.source_name, e.source_url, e.source_record_id
        FROM evidence e
        JOIN organizations sp ON sp.node_id = e.source
        JOIN organizations rc ON rc.node_id = e.target
        WHERE e.edge_type IN ('federal_award', 'federal_subaward')
    """)


def _load_metadata(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    summary = json.loads((PROCESSED / "summary.json").read_text())
    con.execute("CREATE TABLE sources (key VARCHAR, name VARCHAR, as_of VARCHAR, retrieved VARCHAR, url VARCHAR, "
                "license VARCHAR)")
    con.executemany("INSERT INTO sources VALUES (?, ?, ?, ?, ?, ?)",
                    [[s.get(k) for k in ("key", "name", "as_of", "retrieved", "url", "license")]
                     for s in summary["sources"]])

    gaps = yaml.safe_load((CONFIG_DIR / "known_gaps.yml").read_text())
    con.execute("CREATE TABLE known_gaps (key VARCHAR, text VARCHAR)")
    con.executemany("INSERT INTO known_gaps VALUES (?, ?)", [[g["key"], g["text"]] for g in gaps])

    # Facts: small JSON blobs from the build, read by about_data and the tests.
    er = summary.get("entity_resolution") or {}
    facts: dict[str, Any] = {
        "graph": summary["graph"],
        "counts": summary["counts"],
        "data_sharing": summary["data_sharing"],
        "entity_resolution": er,
        "summary_generated": summary.get("generated"),
    }
    mcl_path = INTERIM / "mcl_parcels.parquet"
    if mcl_path.exists():
        row = con.execute(f"SELECT count(*) FROM read_parquet('{_q(mcl_path)}')").fetchone()
        facts["state_layer_parcels"] = row[0] if row else None
    con.execute("CREATE TABLE facts (key VARCHAR PRIMARY KEY, value JSON)")
    con.executemany("INSERT INTO facts VALUES (?, ?)", [[k, json.dumps(v, default=str)] for k, v in facts.items()])
    return facts


def _scalar(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = con.execute(sql).fetchone()
    return int(row[0]) if row else 0


def _row_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    tables = ["organizations", "evidence", "links", "parcels", "parcel_holders", "parcel_counties", "counties",
              "sources", "known_gaps"]
    out: dict[str, int] = {}
    for t in tables:
        row = con.execute(f"SELECT count(*) FROM {t}").fetchone()
        out[t] = int(row[0]) if row else 0
    return out


def build(path: Path = DB_PATH) -> dict[str, Any]:
    """Write a fresh store next to the old one, then swap it in, so readers never see a half-built file."""
    tmp = path.with_suffix(".building.duckdb")
    tmp.unlink(missing_ok=True)
    con = connect(tmp, read_only=False)
    try:
        _load_tables(con)
        facts = _load_metadata(con)
        counts = _row_counts(con)
        con.execute("CREATE TABLE build_info (key VARCHAR PRIMARY KEY, value JSON)")
        info = {
            "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "git_commit": _git_commit(),
            "pipeline_version": __version__,
            "duckdb_version": duckdb.__version__,
            "row_counts": counts,
            "state_layer_parcels": facts.get("state_layer_parcels"),
            "parcels_repaired": _scalar(con, "SELECT count(*) FROM parcels WHERE geom_repaired"),
            "parcels_still_invalid": _scalar(con, "SELECT count(*) FROM parcels WHERE NOT ST_IsValid(geom)"),
        }
        con.executemany("INSERT INTO build_info VALUES (?, ?)", [[k, json.dumps(v)] for k, v in info.items()])
        con.execute("CHECKPOINT")
    finally:
        con.close()
    tmp.replace(path)
    shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    return {"path": str(shown), **counts}


BQ_DIR = ROOT / "outputs" / "bq"
BQ_TABLES = {
    "organizations": "SELECT * FROM organizations",
    "evidence": "SELECT * FROM evidence",
    "links": "SELECT * EXCLUDE (subtypes), array_to_string(subtypes, ';') AS subtypes FROM links",
    "parcels": "SELECT * EXCLUDE (geom), ST_AsText(geom) AS geom_wkt FROM parcels",
    "parcel_holders": "SELECT * FROM parcel_holders",
    "parcel_counties": "SELECT * FROM parcel_counties",
    "counties": "SELECT name, ST_AsText(geom) AS geom_wkt FROM counties",
    "sources": "SELECT * FROM sources",
    "known_gaps": "SELECT * FROM known_gaps",
    "facts": "SELECT key, CAST(value AS VARCHAR) AS value FROM facts",
    "build_info": "SELECT key, CAST(value AS VARCHAR) AS value FROM build_info",
}


def export_bq(out_dir: Path = BQ_DIR) -> dict[str, int]:
    """Write each table as Parquet for the BigQuery sandbox, geometry as WKT text (loaded as GEOGRAPHY later)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    con = connect()
    counts: dict[str, int] = {}
    try:
        for name, sql in BQ_TABLES.items():
            path = out_dir / f"{name}.parquet"
            con.execute(f"COPY ({sql}) TO '{_q(path)}' (FORMAT parquet, COMPRESSION zstd)")
            counts[name] = _scalar(con, f"SELECT count(*) FROM ({sql})")
    finally:
        con.close()
    return counts
