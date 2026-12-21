"""Oracle check: the ideal tool call for each eval question reproduces the ground truth.

If these pass and the agent still misses a question, the tools can answer it and the miss is in
tool choice, arguments or reporting. Expected values come from evals/ground_truth.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from cnm import db

pytestmark = [pytest.mark.evals, pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")]

QUESTIONS = Path(__file__).resolve().parents[1] / "evals" / "questions.yaml"
EXP: dict[str, dict[str, Any]] = {
    q["id"]: q["expected"]["values"] for q in yaml.safe_load(QUESTIONS.read_text())["questions"]
}


def close(a: float | None, b: float | None, tol: float = 0.01) -> bool:
    if a is None or b is None:
        return a == b
    return abs(a - b) <= tol * max(abs(b), 1.0)


@pytest.fixture(scope="module")
def s():  # type: ignore[no-untyped-def]
    from cnm.agent.store import Store

    return Store()


@pytest.fixture
def t():  # type: ignore[no-untyped-def]
    from cnm.agent import tools

    return tools


def test_q01(s, t) -> None:  # type: ignore[no-untyped-def]
    o = t.get_organization(s, "Maine Coast Heritage Trust")["organization"]
    assert close(o["revenue"], EXP["q01"]["revenue"]) and o["fiscal_year"] == EXP["q01"]["tax_year"]


def test_q02(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.get_partners(s, "Forest Society of Maine", limit=100)
    assert r["partner_count"] == EXP["q02"]["partner_count"]
    money: dict[str, float] = {}
    for p in r["partners"]:
        if p["direction"] == "incoming" and p["edge_type"] in ("grant", "federal_award", "federal_subaward"):
            money[p["partner_id"]] = money.get(p["partner_id"], 0) + (p["dollars"] or 0)
    top = sorted(money.items(), key=lambda kv: -kv[1])[:3]
    want = EXP["q02"]["top3"]
    assert [k for k, _ in top] == [w["id"] for w in want]
    assert all(close(v, w["dollars"]) for (_, v), w in zip(top, want, strict=True))


def test_q03(s, t) -> None:  # type: ignore[no-untyped-def]
    p = t.get_partners(s, "ein:237099105", limit=100)
    link = next(x for x in p["partners"] if x["partner_id"] == "ein:016148805")
    ev = t.explain_edge(s, link_id=link["link_id"])["evidence"]
    got = sorted((e["year"], e["amount_usd"], e["source_record_id"]) for e in ev)
    want = sorted((r["year"], r["amount_usd"], r["source_record_id"]) for r in EXP["q03"]["records"])
    assert got == want


def test_q04(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.shared_funders(s, "Downeast Salmon Federation", "Atlantic Salmon Federation")
    assert sorted(f["funder"]["name"] for f in r["shared_funders"]) == sorted(EXP["q04"]["shared_funders"])


def test_q05(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "Maine Rivers", fy_from=2015, fy_to=2026)["prime_awards_received"]
    assert close(r["total_usd"], EXP["q05"]["total"])
    by: dict[str, float] = {}
    for row in r["by_agency_program"]:
        by[row["agency"]] = by.get(row["agency"], 0) + row["dollars"]
    assert set(by) == set(EXP["q05"]["by_agency"])
    assert all(close(by[k], v) for k, v in EXP["q05"]["by_agency"].items())


def test_q06(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "The Nature Conservancy", include_subawards=True)["subawards_made"]
    by: dict[str, float] = {}
    for row in r["by_recipient"]:
        by[row["recipient"]] = by.get(row["recipient"], 0) + row["dollars"]
    assert set(by) == set(EXP["q06"]["recipients"])
    assert all(close(by[k], v) for k, v in EXP["q06"]["recipients"].items())


def test_q07(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.organizations_in_area(s, county="Hancock", limit=5)["holders"]
    want = EXP["q07"]["top5"]
    assert [h["node_id"] for h in r] == [w["id"] for w in want]
    assert all(close(h["acres"], w["acres"], 0.02) for h, w in zip(r, want, strict=True))


def test_q08(s, t) -> None:  # type: ignore[no-untyped-def]
    box = "POLYGON((-68.45 44.22, -68.17 44.22, -68.17 44.45, -68.45 44.45, -68.45 44.22))"
    r = t.organizations_in_area(s, polygon_wkt=box, holding="easement", limit=100)["holders"]
    want = EXP["q08"]["holders"]
    assert {h["node_id"] for h in r} == {w["id"] for w in want}
    got = {h["node_id"]: h["acres_easement"] for h in r}
    assert all(close(got[w["id"]], w["easement_acres"], 0.02) for w in want[:3])


def test_q09(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.get_partners(s, "Maine Bureau of Parks and Lands", edge_types=["co_held_easement"], limit=100)["partners"]
    top = sorted(r, key=lambda p: (-p["records"], p["partner_id"]))[:3]
    assert [(p["partner_id"], p["records"]) for p in top] == [(w["id"], w["parcels"]) for w in EXP["q09"]["top3"]]


def test_q10(s, t) -> None:  # type: ignore[no-untyped-def]
    d = t.about_data(s)["data_sharing"]
    recent = d["conserved_since_snapshot_likely_missing_from_padus"]
    assert recent["parcels"] == EXP["q10"]["parcels"] and close(recent["acres"], EXP["q10"]["acres"])
    assert d["padus_state_snapshot_year"] == EXP["q10"]["snapshot_year"]


def test_q11(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.organizations_in_area(s, county="Penobscot", limit=100)
    assert not r["truncated"]
    got = sorted(h["name"] for h in r["holders"] if h["is_core"] and h["is_isolate"])
    assert got == EXP["q11"]["organizations"]


def test_q12(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "Kennebec Estuary Land Trust", include_subawards=True)
    noaa_programs = [row for row in r["subawards_received"]["by_prime"] if row["program"].startswith("11.")]
    by: dict[str, float] = {}
    for row in noaa_programs:
        by[row["passed_through"]] = by.get(row["passed_through"], 0) + row["dollars"]
    want = {c["pass_through"]: c["dollars"] for c in EXP["q12"]["chain"]}
    assert set(by) == set(want) and all(close(by[k], v) for k, v in want.items())
    primes = r["prime_awards_received"]["by_agency_program"]
    assert not any(row["agency"].startswith("National Oceanic") for row in primes)


def test_q13(s, t) -> None:  # type: ignore[no-untyped-def]
    m = t.about_data(s)["matching_precision"]
    assert m["irs_recipients_name_and_address"]["precision"] == EXP["q13"]["with_address"]
    review = m["hand_labeled_review_band"]
    assert [review["correct"], review["n"]] == EXP["q13"]["labeled_review"]


def test_q14_and_q15_data_supports_declining(s, t) -> None:  # type: ignore[no-untyped-def]
    gaps = {g["key"] for g in t.about_data(s)["known_gaps"]}
    assert {"no_people", "no_functional_expenses", "irs_lag"} <= gaps
    o = t.get_organization(s, "Kennebunk Land Trust")["organization"]
    assert o["size_basis"] == EXP["q15"]["latest_filing"]


# ------------------------------------------------------------------------- q16 onward
def org(s, t, name):  # type: ignore[no-untyped-def]
    return t.get_organization(s, name)


def test_q16_to_q20(s, t) -> None:  # type: ignore[no-untyped-def]
    o = org(s, t, "Maine Farmland Trust")["organization"]
    assert o["accredited"] and o["first_accredited"] == EXP["q16"]["first_accredited"]
    o = org(s, t, "Frenchman Bay Conservancy")["organization"]
    assert (o["city"], o["form_type"]) == (EXP["q17"]["city"], EXP["q17"]["form_type"])
    o = org(s, t, "Rangeley Lakes Heritage Trust")["organization"]
    assert close(o["assets"], EXP["q18"]["assets"]) and o["fiscal_year"] == EXP["q18"]["tax_year"]
    fsm = org(s, t, "Forest Society of Maine")["organization"]
    assert close(fsm["acres_easement"], EXP["q19"]["acres_easement"], 0.02)
    hit = t.search_organizations(s, "Kennebec Estuary Land Trust", limit=1)["results"][0]
    assert str(hit.get("ein") or hit["node_id"].split(":")[1]) == EXP["q20"]["ein"]


def test_q21_q22(s, t) -> None:  # type: ignore[no-untyped-def]
    land = org(s, t, "Kennebec Estuary Land Trust")["land_by_county"][:2]
    assert [r["county"] for r in land] == [c["county"] for c in EXP["q21"]["counties"]]
    assert close(land[0]["acres"], EXP["q21"]["counties"][0]["acres"], 0.02)
    o = org(s, t, "Maine Coast Heritage Trust")["organization"]
    assert o["new_parcels"] == EXP["q22"]["new_parcels"] and close(o["new_acres"], EXP["q22"]["new_acres"], 0.02)


def test_q23_q28(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "Gulf of Maine Research Institute", fy_from=2020, fy_to=2024)["prime_awards_received"]
    assert close(r["total_usd"], EXP["q23"]["total"])
    assert r["by_agency_program"][0]["agency"] == EXP["q23"]["top_agency"]
    r = t.federal_awards(s, "Maine Coast Heritage Trust", fy_from=2015, fy_to=2026)["prime_awards_received"]
    assert close(r["total_usd"], EXP["q28"]["total"])
    assert {x["agency"] for x in r["by_agency_program"]} == set(EXP["q28"]["by_agency"])


def test_q24_q27(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.organizations_in_area(s, county="Washington", node_type="nonprofit", limit=3)["holders"]
    assert [h["name"] for h in r] == [x["name"] for x in EXP["q24"]["top3"]]
    r = t.organizations_in_area(s, county="Knox", holding="easement", limit=100)["holders"]
    g = next(h for h in r if h["name"] == "Georges River Land Trust")
    assert close(g["acres_easement"], EXP["q27"]["acres"], 0.02)


def test_q25_q26_q29(s, t) -> None:  # type: ignore[no-untyped-def]
    links = {r["edge_type"]: r for r in org(s, t, "Elmina B. Sewall Foundation")["links_by_type"]}
    assert links["grant"]["records"] == EXP["q25"]["grants"] and close(links["grant"]["dollars"], EXP["q25"]["total"])
    top = t.get_partners(s, "Harold Alfond Foundation", edge_types=["grant"], limit=1)["partners"][0]
    assert top["partner"] == EXP["q26"]["recipient"] and close(top["dollars"], EXP["q26"]["dollars"])
    # Tax year 2023 runs past one page of rows; the totals cover the whole set.
    r = t.get_partners(s, "Maine Community Foundation", edge_types=["grant"], year_from=2023, year_to=2023, limit=100)
    given = r["totals_by_direction"]["outgoing"]
    assert given["records"] == EXP["q29"]["grants"]
    assert close(given["dollars"], EXP["q29"]["total"])


def test_q30(s, t) -> None:  # type: ignore[no-untyped-def]
    assert t.about_data(s)["counts"]["core_orgs_without_any_link"] == EXP["q30"]["isolates"]


def test_q31_to_q33(s, t) -> None:  # type: ignore[no-untyped-def]
    li = t.organizations_in_area(s, county="Lincoln", node_type="nonprofit", limit=2)["holders"]
    assert li[0]["name"] == EXP["q31"]["holder"]
    assert close(t.federal_awards(s, li[0]["node_id"])["prime_awards_received"]["total_usd"], EXP["q31"]["prime_total"])
    assert [h["name"] for h in li] == EXP["q33"]["holders"]
    sf = t.shared_funders(s, li[0]["node_id"], li[1]["node_id"])["shared_funders"]
    assert sorted(f["funder"]["name"] for f in sf) == EXP["q33"]["shared_funders"]
    sg = t.organizations_in_area(s, county="Sagadahoc", node_type="nonprofit", limit=3)["holders"]
    assert [h["name"] for h in sg] == EXP["q32"]["top3"]
    pairs = sorted([h["name"], b["passed_through"]] for h in sg
                   for b in t.federal_awards(s, h["node_id"], include_subawards=True)["subawards_received"]["by_prime"])
    assert sorted(map(list, {tuple(p) for p in pairs})) == EXP["q32"]["pairs"]


def test_q34_to_q37(s, t) -> None:  # type: ignore[no-untyped-def]
    co = t.get_partners(s, "Forest Society of Maine", edge_types=["co_held_easement"], limit=100)["partners"]
    assert sorted(p["partner"] for p in co) == EXP["q34"]["co_holders"]
    best = max(co, key=lambda p: t.federal_awards(s, p["partner_id"])["prime_awards_received"]["total_usd"])
    assert best["partner"] == EXP["q34"]["top"]
    cu = t.organizations_in_area(s, county="Cumberland", holding="easement", node_type="nonprofit",
                                 limit=1)["holders"][0]
    assert cu["name"] == EXP["q35"]["holder"]
    assert close(org(s, t, cu["node_id"])["organization"]["revenue"], EXP["q35"]["revenue"])
    sub = t.federal_awards(s, "The Nature Conservancy", include_subawards=True)["subawards_made"]["by_recipient"]
    by: dict[str, float] = {}
    for r in sub:
        by[r["recipient_id"]] = by.get(r["recipient_id"], 0) + (r["dollars"] or 0)
    top = max(by, key=lambda k: by[k])
    o = org(s, t, top)["organization"]
    assert o["name"] == EXP["q36"]["recipient"]
    held = sum(o[k] or 0 for k in ("acres_fee", "acres_easement", "acres_other"))
    assert close(held, EXP["q36"]["acres"], 0.02)
    box = "POLYGON((-70.80 44.90, -70.55 44.90, -70.55 45.05, -70.80 45.05, -70.80 44.90))"
    r = t.organizations_in_area(s, polygon_wkt=box, limit=3)["holders"]
    assert [h["name"] for h in r] == [x["name"] for x in EXP["q37"]["top3"]]


def test_q38_q41_refusals(s, t) -> None:  # type: ignore[no-untyped-def]
    from cnm.agent.errors import ToolInputError

    with pytest.raises(ToolInputError):
        t.federal_awards(s, "Maine Coast Heritage Trust", fy_from=2005, fy_to=2005)
    with pytest.raises(ToolInputError):
        t.get_organization(s, "Penobscot Highlands Wildlife Alliance")


def test_q43(s, t) -> None:  # type: ignore[no-untyped-def]
    r = t.federal_awards(s, "Maine Coast Heritage Trust")
    assert close(r["prime_awards_received"]["total_usd"], EXP["q43"]["total"])
