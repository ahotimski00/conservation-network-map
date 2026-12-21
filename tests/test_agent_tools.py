"""Unit tests for the MCP agent's tools, run against the built DuckDB store."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from cnm import db

pytestmark = pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")

MCHT = "ein:237099105"
FSM = "ein:020413555"


@pytest.fixture(scope="module")
def s():  # type: ignore[no-untyped-def]
    from cnm.agent.store import Store

    return Store()


@pytest.fixture
def t():  # type: ignore[no-untyped-def]
    from cnm.agent import tools

    return tools


@pytest.fixture
def err():  # type: ignore[no-untyped-def]
    from cnm.agent.errors import ToolInputError

    return ToolInputError


# ------------------------------------------------------------------------------- resolution
def test_resolve_by_id_name_and_variant(s) -> None:  # type: ignore[no-untyped-def]
    assert s.resolve(MCHT)["node_id"] == MCHT
    assert s.resolve("maine coast heritage trust")["node_id"] == MCHT
    assert s.resolve("The Forest Society of Maine")["node_id"] == FSM


def test_ambiguous_name_lists_candidates(s, err) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(err, match=r"ambiguous or inexact.*ein:"):
        s.resolve("Land Trust")


def test_unknown_name(s, err) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(err, match="No organization matches"):
        s.resolve("Zzyzx Qwerty Foundation")


def test_empty_name(s, err) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(err, match="Give an organization"):
        s.resolve("  ")


# ------------------------------------------------------------------------------------ tools
def test_search_ranks_exact_first(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.search_organizations(s, "Maine Coast Heritage Trust")
    assert r["results"][0]["node_id"] == MCHT


def test_search_filters(s, t, err) -> None:  # type: ignore[no-untyped-def]
    r = t.search_organizations(s, "land trust", node_type="nonprofit", county="Knox", limit=100)
    assert r["results"] and all(x["node_type"] == "nonprofit" for x in r["results"])
    with pytest.raises(err, match="node_type"):
        t.search_organizations(s, "x", node_type="university")
    with pytest.raises(err, match="not a Maine county"):
        t.search_organizations(s, "x", county="Essex")


def test_get_organization(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.get_organization(s, MCHT)
    o = r["organization"]
    assert o["fiscal_year"] == 2024 and o["form_type"] == "990" and o["revenue"] > 1e7
    assert {x["edge_type"] for x in r["links_by_type"]} >= {"grant", "co_held_easement"}
    assert r["land_by_county"]


def test_get_partners_counts_match_links(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.get_partners(s, FSM, limit=100)
    n = s.one("""SELECT count(DISTINCT CASE WHEN source = ? THEN target ELSE source END) n FROM links
                 WHERE source = ? OR target = ?""", [FSM, FSM, FSM])["n"]
    assert r["partner_count"] == n
    assert all(p["link_id"] for p in r["partners"])


def test_get_partners_filters(s, t, err) -> None:  # type: ignore[no-untyped-def]
    r = t.get_partners(s, MCHT, edge_types=["grant"], year_from=2024, year_to=2024)
    assert r["partners"] and all(p["edge_type"] == "grant" and p["year_min"] == 2024 for p in r["partners"])
    with pytest.raises(err, match="Unknown edge type"):
        t.get_partners(s, MCHT, edge_types=["friendship"])
    with pytest.raises(err, match="after year_to"):
        t.get_partners(s, MCHT, year_from=2024, year_to=2020)



def test_get_partners_totals_and_paging(s, t, err) -> None:  # type: ignore[no-untyped-def]
    """Maine Community Foundation's tax year 2023 grants run past 100 rows: totals still cover all of them."""
    mcf = s.resolve("Maine Community Foundation")["node_id"]
    args = {"edge_types": ["grant"], "year_from": 2023, "year_to": 2023}
    truth = s.one("SELECT count(*) AS n, sum(amount_usd) AS usd FROM evidence "
                  "WHERE edge_type = 'grant' AND source = ? AND year = 2023", [mcf])
    first = t.get_partners(s, mcf, limit=100, **args)
    out = first["totals_by_direction"]["outgoing"]
    assert first["truncated"] and first["rows_total"] > 100 and first["next_offset"] == 100
    assert out["records"] == truth["n"] and out["dollars"] == pytest.approx(truth["usd"], abs=0.01)
    rest = t.get_partners(s, mcf, limit=100, offset=first["next_offset"], **args)
    assert not rest["truncated"] and rest["next_offset"] is None
    assert len(first["partners"]) + len(rest["partners"]) == first["rows_total"]
    assert rest["totals_by_direction"] == first["totals_by_direction"]
    with pytest.raises(err, match="offset"):
        t.get_partners(s, mcf, offset=-1)

def test_shared_funders(s, t, err) -> None:  # type: ignore[no-untyped-def]
    r = t.shared_funders(s, "Downeast Salmon Federation", "Atlantic Salmon Federation")
    ids = {f["funder"]["id"] for f in r["shared_funders"]}
    assert "agency:noaa" in ids
    assert all(f["to_a"] and f["to_b"] for f in r["shared_funders"])
    with pytest.raises(err, match="same organization"):
        t.shared_funders(s, MCHT, "Maine Coast Heritage Trust")


def test_area_by_county(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.organizations_in_area(s, county="Hancock County", limit=5)
    assert r["area"] == {"county": "Hancock"} and len(r["holders"]) == 5 and r["truncated"]
    acres = [h["acres"] for h in r["holders"]]
    assert acres == sorted(acres, reverse=True)


def test_area_by_polygon_matches_county_when_box_covers_it(s, t) -> None:  # type: ignore[no-untyped-def]
    box = "POLYGON((-68.45 44.22, -68.17 44.22, -68.17 44.45, -68.45 44.45, -68.45 44.22))"  # Mount Desert Island
    r = t.organizations_in_area(s, polygon_wkt=box, holding="easement")
    assert r["holders"] and r["area"]["polygon_acres"] > 1000
    assert all((h["acres_easement"] or 0) > 0 for h in r["holders"])


def test_area_errors(s, t, err) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(err, match="exactly one"):
        t.organizations_in_area(s)
    with pytest.raises(err, match="WKT POLYGON"):
        t.organizations_in_area(s, polygon_wkt="POINT(-68 44)")
    with pytest.raises(err, match="does not overlap Maine"):
        t.organizations_in_area(s, polygon_wkt="POLYGON((44 -68, 44.1 -68, 44.1 -67.9, 44 -67.9, 44 -68))")
    with pytest.raises(err, match="not a valid polygon"):
        t.organizations_in_area(s, polygon_wkt="POLYGON((-69 44, -68 45, -68 44, -69 45, -69 44))")


def test_federal_awards_prime_and_sub_apart(s, t, err) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "Kennebec Estuary Land Trust", include_subawards=True)
    assert "subawards_received" in r and r["prime_awards_received"]["total_usd"] != r["subawards_received"]["total_usd"]
    by_prime = {x["payer_id"] for x in r["subawards_received"]["by_prime"]}
    assert "ein:521384139" in by_prime  # National Fish and Wildlife Foundation
    assert "subawards_received" not in t.federal_awards(s, "Kennebec Estuary Land Trust")
    with pytest.raises(err, match="FY2008 to FY2026"):
        t.federal_awards(s, MCHT, fy_from=2005)


def test_federal_window_matches_the_data(s, t) -> None:  # type: ignore[no-untyped-def]
    span = s.one("SELECT min(fiscal_year) AS lo, max(fiscal_year) AS hi FROM awards")
    assert (span["lo"], span["hi"]) == (t.FY_MIN, t.FY_MAX)


def test_federal_default_total_matches_the_map(s, t) -> None:  # type: ignore[no-untyped-def]
    """With no years given, the tool's prime total is the same money the map's edges carry."""
    nid = s.resolve(MCHT)["node_id"]
    edges = s.one("SELECT sum(amount_usd) AS usd FROM evidence WHERE edge_type = 'federal_award' AND target = ?",
                  [nid])
    got = t.federal_awards(s, MCHT)["prime_awards_received"]["total_usd"]
    assert got == pytest.approx(edges["usd"], abs=0.01)


def test_federal_awards_for_agency(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "agency:noaa")
    assert r["prime_awards_made"]["total_usd"] > 0


def test_explain_edge_by_link_and_record(s, t, err) -> None:  # type: ignore[no-untyped-def]
    link_id = t.get_partners(s, FSM)["partners"][0]["link_id"]
    r = t.explain_edge(s, link_id=link_id)
    assert r["evidence"] and all(e["source_url"] and e["match_basis"] for e in r["evidence"])
    one = t.explain_edge(s, edge_id=r["evidence"][0]["edge_id"])
    assert one["link_id"] == link_id
    with pytest.raises(err, match="exactly one"):
        t.explain_edge(s)
    with pytest.raises(err, match="No link"):
        t.explain_edge(s, link_id="nope")


def test_about_data(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.about_data(s)
    assert r["counts"]["graph"]["nodes"] == 473
    assert r["matching_precision"]["hand_labeled_auto_band"]["correct"] == 99
    assert r["data_sharing"]["conserved_since_snapshot_likely_missing_from_padus"]["parcels"] == 498
    assert any(g["key"] == "no_people" for g in r["known_gaps"])


def test_only_organizations_are_nodes(s) -> None:  # type: ignore[no-untyped-def]
    """Nodes are IRS-registered entities, listed public bodies, or name-only holders that passed the person filter."""
    from cnm.er.normalize import looks_like_person

    rows = s.rows("SELECT node_id, name FROM organizations")
    prefixes = {r["node_id"].split(":", 1)[0] for r in rows}
    assert prefixes <= {"ein", "org", "agency", "gov", "tribe", "coalition", "dataset"}
    name_only = [r["name"] for r in rows if r["node_id"].startswith("org:")]
    assert len(name_only) < 20 and not [n for n in name_only if looks_like_person(n)]


# ------------------------------------------------------------------------------- logging, server
def test_call_log_records_inputs_sql_and_timing(s, t, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cnm.agent import calllog

    monkeypatch.setenv("CNM_LOG_PATH", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("CNM_RUN_TAG", "test-run/q01")
    out = calllog.logged_call(s, "get_organization", t.get_organization, {"org": MCHT})
    assert re.match(r"^[0-9a-f]{8}-[0-9a-f]{8}$", out["call_id"])
    with pytest.raises(Exception, match="ambiguous"):
        calllog.logged_call(s, "get_organization", t.get_organization, {"org": "Land Trust"})
    lines = calllog.read_log(run="test-run")
    assert [rec["tool"] for rec in lines] == ["get_organization", "get_organization"]
    ok, bad = lines
    assert ok["args"] == {"org": MCHT} and ok["queries"] and ok["duration_ms"] >= 0 and ok["error"] is None
    assert ok["result"]["organization"]["node_id"] == MCHT and ok["result_sha1"]
    assert bad["error"].startswith("ToolInputError") and bad["result"] is None
    json.dumps(lines)  # every line is plain JSON


def test_server_registers_eight_read_only_tools() -> None:
    pytest.importorskip("mcp")
    from cnm.agent import server

    listed = asyncio.run(server.mcp.list_tools())
    names = sorted(tool.name for tool in listed)
    assert names == sorted(["search_organizations", "get_organization", "get_partners", "shared_funders",
                            "organizations_in_area", "federal_awards", "explain_edge", "about_data"])
    assert all(tool.annotations and tool.annotations.read_only_hint for tool in listed)
    assert all(tool.description for tool in listed)


def test_store_is_read_only(s) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(Exception, match=r"read-only|read only"):
        s.con.execute("DELETE FROM organizations")


def test_instructions_keep_answers_to_tool_results() -> None:
    pytest.importorskip("mcp")
    from cnm.agent.server import INSTRUCTIONS

    text = " ".join(INSTRUCTIONS.split())
    assert "Answer only from tool results." in text
    assert "Never give a person's name" in text
    assert "FY2008 to FY2026" in text
