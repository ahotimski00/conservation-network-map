"""Tests for the DuckDB store and the offline rebuild switch.

Key counts are pinned to the December 2026 Maine build. After an intentional data refresh,
update EXPECTED and the README together.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from cnm import db
from cnm.config import PROCESSED, ROOT, WEB_DATA
from cnm.http import CacheMiss, Fetcher

EXPECTED = {
    "organizations": 485,  # graph nodes, including 11 datasets and 1 coalition
    "evidence": 3969,
    "links": 1264,
    "parcels": 10451,  # parcels with a holder in the network
    "counties": 16,
}
STATE_LAYER_PARCELS = 12851

needs_store = pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")
needs_footprints = pytest.mark.skipif(
    not (PROCESSED / "footprints.parquet").exists(), reason="footprints.parquet is rebuilt locally by `cnm build`"
)


@pytest.fixture(scope="module")
def con():  # type: ignore[no-untyped-def]
    c = db.connect()
    yield c
    c.close()


@needs_store
@pytest.mark.parametrize(("table", "n"), EXPECTED.items())
def test_key_counts(con, table: str, n: int) -> None:  # type: ignore[no-untyped-def]
    assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == n


@needs_store
def test_state_layer_count(con) -> None:  # type: ignore[no-untyped-def]
    raw = con.execute("SELECT value FROM build_info WHERE key = 'state_layer_parcels'").fetchone()[0]
    assert json.loads(raw) == STATE_LAYER_PARCELS


@needs_store
def test_organizations_and_public_bodies(con) -> None:  # type: ignore[no-untyped-def]
    n = con.execute("SELECT count(*) FROM organizations WHERE node_type NOT IN ('dataset', 'coalition')").fetchone()[0]
    assert n == 473


@needs_store
def test_every_evidence_row_belongs_to_a_link(con) -> None:  # type: ignore[no-untyped-def]
    assert con.execute("SELECT count(*) FROM evidence WHERE agg_id IS NULL").fetchone()[0] == 0
    total = con.execute("SELECT sum(count) FROM links").fetchone()[0]
    assert total == EXPECTED["evidence"]


@needs_store
def test_ids_are_unique(con) -> None:  # type: ignore[no-untyped-def]
    for table, col in (("organizations", "node_id"), ("evidence", "edge_id"), ("links", "agg_id"),
                       ("parcels", "parcel_id")):
        dupes = con.execute(f"SELECT count(*) - count(DISTINCT {col}) FROM {table}").fetchone()[0]
        assert dupes == 0, f"{table}.{col} has duplicates"


@needs_store
def test_link_ends_exist(con) -> None:  # type: ignore[no-untyped-def]
    orphans = con.execute("""
        SELECT count(*) FROM links l
        WHERE l.source NOT IN (SELECT node_id FROM organizations) OR l.target NOT IN (SELECT node_id FROM organizations)
    """).fetchone()[0]
    assert orphans == 0


@needs_store
def test_geometry_valid_and_every_parcel_has_a_county(con) -> None:  # type: ignore[no-untyped-def]
    assert con.execute("SELECT count(*) FROM parcels WHERE NOT ST_IsValid(geom)").fetchone()[0] == 0
    missing = con.execute("""
        SELECT count(*) FROM parcels p
        WHERE NOT EXISTS (SELECT 1 FROM parcel_counties c WHERE c.parcel_id = p.parcel_id)
    """).fetchone()[0]
    assert missing == 0


@needs_store
def test_equal_area_acres_close_to_layer_acres(con) -> None:  # type: ignore[no-untyped-def]
    ours, layer = con.execute("SELECT sum(acres), sum(gis_acres) FROM parcels").fetchone()
    assert abs(ours - layer) / layer < 0.03


@needs_store
def test_store_matches_web_files(con) -> None:  # type: ignore[no-untyped-def]
    nodes = json.loads((WEB_DATA / "nodes.json").read_text())
    edges = json.loads((WEB_DATA / "edges.json").read_text())
    assert len(nodes) == con.execute("SELECT count(*) FROM organizations").fetchone()[0]
    assert len(edges) == con.execute("SELECT count(*) FROM links").fetchone()[0]


@needs_store
def test_readme_counts_match_build(con) -> None:  # type: ignore[no-untyped-def]
    graph = json.loads(con.execute("SELECT value FROM facts WHERE key = 'graph'").fetchone()[0])
    readme = (ROOT / "README.md").read_text()
    assert f"{graph['nodes']:,} organizations and public bodies" in readme
    assert f"{graph['edges']:,} collaboration links" in readme
    assert f"{EXPECTED['evidence']:,} evidence records" in readme
    assert f"{EXPECTED['parcels']:,} of them held by organizations in the network" in readme
    sharing = json.loads(con.execute("SELECT value FROM facts WHERE key = 'data_sharing'").fetchone()[0])
    recent, missing = sharing["recent"], sharing["missing_from_padus"]
    assert f"{recent['parcels']} parcels (about {round(recent['acres'], -2):,} acres)" in readme
    assert f"{missing['orgs']} of {missing['of_orgs']} organizations" in readme
    assert f"about {round(missing['acres'], -2):,} acres" in readme


@needs_store
def test_no_person_columns(con) -> None:  # type: ignore[no-untyped-def]
    cols = [r[0] for r in con.execute("SELECT column_name FROM information_schema.columns").fetchall()]
    banned = re.compile(r"officer|director|trustee|compensation|person|employee|board", re.IGNORECASE)
    assert not [c for c in cols if banned.search(c)]


@needs_footprints
def test_build_into_temp_file(tmp_path: Path) -> None:
    path = tmp_path / "t.duckdb"
    stats = db.build(path)
    assert stats["organizations"] == EXPECTED["organizations"]
    assert path.exists() and not path.with_suffix(".building.duckdb").exists()


def test_offline_cache_miss_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CNM_OFFLINE", "1")
    f = Fetcher("t", root=tmp_path)
    with pytest.raises(CacheMiss, match=r"example\.invalid"):
        f.get("https://example.invalid/x")


def test_offline_cache_hit_is_served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CNM_OFFLINE", "1")
    f = Fetcher("t", root=tmp_path)
    (tmp_path / "t" / "k.bin").write_bytes(b"cached")
    (tmp_path / "t" / "k.bin.json").write_text(json.dumps({"retrieved_at": "2026-12-01T00:00:00+00:00"}))
    got = f.get("https://example.invalid/x", name="k")
    assert got.body == b"cached" and got.from_cache
