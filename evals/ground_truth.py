"""Compute the expected answer for every eval question and write it into evals/questions.yaml.

Independent of the agent: reads data/processed/*.parquet and summary.json with polars, and does the
spatial questions with geopandas/shapely in EPSG:5070. It never imports cnm.agent or opens the DuckDB
store, so a bug in the tools' SQL cannot leak into the expected answers.

    uv run python evals/ground_truth.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import geopandas as gpd
import polars as pl
import yaml
from shapely import wkt

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
QUESTIONS = Path(__file__).with_name("questions.yaml")
EQUAL_AREA = 5070
ACRE_M2 = 4046.8564224

MCHT, FSM, BPLT = "ein:237099105", "ein:020413555", "ein:016148805"
DSF, ASF, TNC, NFWF = "ein:010532938", "ein:132618801", "ein:530242652", "ein:521384139"
MAINE_RIVERS, KELT, BPL, KLT = "ein:020556861", "ein:010446468", "gov:me-bpl", "ein:237221345"
MONEY = ["grant", "federal_award", "federal_subaward"]


def load() -> tuple[pl.DataFrame, pl.DataFrame, dict[str, Any]]:
    nodes = pl.read_parquet(PROCESSED / "nodes.parquet")
    edges = pl.read_parquet(PROCESSED / "edges.parquet")
    summary = json.loads((PROCESSED / "summary.json").read_text())
    return nodes, edges, summary


def names(nodes: pl.DataFrame) -> dict[str, str]:
    return dict(zip(nodes["node_id"], nodes["name"], strict=True))


def r2(x: float | None) -> float | None:
    return None if x is None else round(float(x), 2)


def holdings(nodes: pl.DataFrame) -> gpd.GeoDataFrame:
    """One row per (parcel, holder) with the holding kind, in EPSG:5070, invalid rings repaired."""
    fp = gpd.read_parquet(PROCESSED / "footprints.parquet").to_crs(EQUAL_AREA)
    fp["geometry"] = fp.geometry.make_valid()
    parts = []
    for h, k in (("h1", "k1"), ("h2", "k2")):
        part = fp[fp[h].notna()][["mcl_objectid", h, k, "geometry"]].rename(columns={h: "node_id", k: "holding"})
        parts.append(part)
    out = gpd.GeoDataFrame(pl.concat([pl.from_pandas(p.drop(columns="geometry")) for p in parts]).to_pandas(),
                           geometry=[g for p in parts for g in p.geometry], crs=EQUAL_AREA)
    return out


def acres_in(holds: gpd.GeoDataFrame, area: Any) -> gpd.GeoDataFrame:
    clipped = holds[holds.intersects(area)].copy()
    clipped["acres"] = clipped.geometry.intersection(area).area / ACRE_M2
    return clipped


def main() -> None:
    nodes, edges, summary = load()
    nm = names(nodes)
    node = {r["node_id"]: r for r in nodes.iter_rows(named=True)}
    expected: dict[str, dict[str, Any]] = {}

    # q01 latest filing
    m = node[MCHT]
    expected["q01"] = {"answer": f"${m['revenue']:,} total revenue, tax year {m['fiscal_year']} ({m['size_basis']})",
                       "values": {"revenue": m["revenue"], "tax_year": m["fiscal_year"]},
                       "method": "nodes.parquet revenue and fiscal_year"}

    # q02 partners of FSM and top money in
    touch = edges.filter((pl.col("source") == FSM) | (pl.col("target") == FSM))
    partners = set(touch["source"].to_list() + touch["target"].to_list()) - {FSM}
    money_in = (edges.filter((pl.col("target") == FSM) & pl.col("edge_type").is_in(MONEY))
                .group_by("source").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True).head(3))
    top = [{"name": nm[r["source"]], "id": r["source"], "dollars": r2(r["amount_usd"])}
           for r in money_in.iter_rows(named=True)]
    expected["q02"] = {"answer": f"{len(partners)} partners; top funders: "
                       + "; ".join(f"{t['name']} ${t['dollars']:,.0f}" for t in top),
                       "values": {"partner_count": len(partners), "top3": top},
                       "method": "distinct other ends of edges.parquet rows touching FSM; incoming money summed"}

    # q03 MCHT <-> Biddeford Pool Land Trust
    pair = edges.filter(((pl.col("source") == MCHT) & (pl.col("target") == BPLT))
                        | ((pl.col("source") == BPLT) & (pl.col("target") == MCHT))).sort("year")
    rows = [{"edge_type": r["edge_type"], "year": r["year"], "amount_usd": r2(r["amount_usd"]),
             "source_record_id": r["source_record_id"]} for r in pair.iter_rows(named=True)]
    expected["q03"] = {"answer": "; ".join(f"{r['edge_type']} {r['year']} ${r['amount_usd'] or 0:,.0f} "
                                           f"({r['source_record_id']})" for r in rows),
                       "values": {"records": rows}, "method": "edges.parquet rows between the two EINs"}

    # q04 shared funders
    def funders(org: str) -> set[str]:
        return set(edges.filter((pl.col("target") == org) & pl.col("edge_type").is_in(MONEY))["source"].to_list())
    shared = sorted(funders(DSF) & funders(ASF))
    expected["q04"] = {"answer": ", ".join(nm[f] for f in shared),
                       "values": {"shared_funders": [nm[f] for f in shared]},
                       "method": "intersection of money-edge sources into each organization"}

    # q05 Maine Rivers prime awards by agency
    pr = (edges.filter((pl.col("target") == MAINE_RIVERS) & (pl.col("edge_type") == "federal_award")
                       & pl.col("year").is_between(2015, 2026))
          .group_by("source").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True))
    by_agency = {nm[r["source"]]: r2(r["amount_usd"]) for r in pr.iter_rows(named=True)}
    total = r2(pr["amount_usd"].sum())
    expected["q05"] = {"answer": f"${total:,.0f} total: " + "; ".join(f"{k} ${v:,.0f}" for k, v in by_agency.items()),
                       "values": {"total": total, "by_agency": by_agency},
                       "method": "federal_award edges into Maine Rivers, FY2015 to FY2026"}

    # q06 subawards passed through TNC
    sub = (edges.filter((pl.col("source") == TNC) & (pl.col("edge_type") == "federal_subaward"))
           .group_by("target").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True))
    recips = {nm[r["target"]]: r2(r["amount_usd"]) for r in sub.iter_rows(named=True)}
    expected["q06"] = {"answer": "; ".join(f"{k} ${v:,.0f}" for k, v in recips.items()),
                       "values": {"recipients": recips}, "method": "federal_subaward edges with TNC as source"}

    # spatial questions
    holds = holdings(nodes)
    counties = gpd.read_file(ROOT / "web" / "public" / "data" / "counties.geojson").to_crs(EQUAL_AREA)
    county_geom = {r["name"]: r.geometry for _, r in counties.iterrows()}

    hk = acres_in(holds, county_geom["Hancock"])
    hk_by = hk.groupby("node_id")["acres"].sum().sort_values(ascending=False).head(5)
    top5 = [{"name": nm[i], "id": i, "acres": round(float(a), 1)} for i, a in hk_by.items()]
    expected["q07"] = {"answer": "; ".join(f"{t['name']} {t['acres']:,.0f} acres" for t in top5),
                       "values": {"top5": top5},
                       "method": "geopandas intersection with the Census county polygon in EPSG:5070; a co-held "
                                 "parcel counts for each holder"}

    box = gpd.GeoSeries([wkt.loads("POLYGON((-68.45 44.22, -68.17 44.22, -68.17 44.45, -68.45 44.45, -68.45 44.22))")],
                        crs=4326).to_crs(EQUAL_AREA).iloc[0]
    mdi = acres_in(holds[holds["holding"] == "easement"], box)
    mdi_by = mdi.groupby("node_id")["acres"].sum().sort_values(ascending=False)
    holders = [{"name": nm[i], "id": i, "easement_acres": round(float(a), 1)} for i, a in mdi_by.items()]
    expected["q08"] = {"answer": "; ".join(f"{h['name']} {h['easement_acres']:,.0f}" for h in holders),
                       "values": {"holders": holders}, "method": "easement holdings clipped to the box in EPSG:5070"}

    # q09 co-held parcels with BPL
    co = edges.filter((pl.col("edge_type") == "co_held_easement")
                      & ((pl.col("source") == BPL) | (pl.col("target") == BPL)))
    co = co.with_columns(other=pl.when(pl.col("source") == BPL).then(pl.col("target")).otherwise(pl.col("source")))
    co_by = co.group_by("other").len().sort(["len", "other"], descending=[True, False]).head(3)
    top3 = [{"name": nm[r["other"]], "id": r["other"], "parcels": r["len"]} for r in co_by.iter_rows(named=True)]
    expected["q09"] = {"answer": "; ".join(f"{t['name']} {t['parcels']} parcels" for t in top3),
                       "values": {"top3": top3}, "method": "co_held_easement evidence rows (one per parcel) with BPL"}

    # q10 PAD-US lag
    ds = summary["data_sharing"]
    expected["q10"] = {"answer": f"{ds['recent']['parcels']} parcels, about {ds['recent']['acres']:,} acres, conserved "
                                 f"after the {ds['snapshot_year']} snapshot",
                       "values": {"parcels": ds["recent"]["parcels"], "acres": ds["recent"]["acres"],
                                  "snapshot_year": ds["snapshot_year"]},
                       "method": "summary.json data_sharing.recent"}

    # q11 core isolates holding land in Cumberland
    cu = acres_in(holds, county_geom["Penobscot"])
    ids = set(cu["node_id"])
    iso = nodes.filter(pl.col("node_id").is_in(list(ids)) & pl.col("is_core") & pl.col("is_isolate"))
    expected["q11"] = {"answer": ", ".join(sorted(iso["name"].to_list())) or "none",
                       "values": {"organizations": sorted(iso["name"].to_list())},
                       "method": "holders intersecting Penobscot County with is_core and is_isolate"}

    # q12 NOAA money reaching KELT through subawards
    k = edges.filter((pl.col("target") == KELT) & (pl.col("edge_type") == "federal_subaward")
                     & (pl.col("subtype") == "agency:noaa"))
    via = k.group_by("source").agg(pl.col("amount_usd").sum(), pl.col("program").unique().sort())
    chain = [{"pass_through": nm[r["source"]], "dollars": r2(r["amount_usd"]), "programs": r["program"]}
             for r in via.iter_rows(named=True)]
    prime_noaa = edges.filter((pl.col("target") == KELT) & (pl.col("source") == "agency:noaa"))
    expected["q12"] = {"answer": "; ".join(f"NOAA -> {c['pass_through']} -> Kennebec Estuary Land Trust "
                                           f"${c['dollars']:,.0f}" for c in chain)
                       + f"; direct NOAA prime awards: {prime_noaa.height}",
                       "values": {"chain": chain, "subaward_total": r2(k["amount_usd"].sum()),
                                  "direct_noaa_prime_awards": prime_noaa.height},
                       "method": "federal_subaward edges into KELT whose funding agency (subtype) is NOAA"}

    # q13 matching precision
    er = json.loads((PROCESSED / "er_metrics.json").read_text())
    at = {k: next(r for r in er[k] if r["threshold"] == er["auto_accept"])["precision"]
          for k in ("with_address", "state_hint_only", "state_hint_only_conservation")}
    bands = {b["band"]: b for b in er["labeled"]["by_band"]}
    expected["q13"] = {"answer": f"{at['with_address']:.1%} (name and address), {at['state_hint_only']:.1%} (state "
                                 f"hint), {at['state_hint_only_conservation']:.1%} (conservation orgs); hand-labeled "
                                 f"{bands['auto']['correct']} of {bands['auto']['n']}; review band "
                                 f"{bands['review']['correct']} of {bands['review']['n']} and unpublished",
                       "values": {**at, "labeled_auto": [bands["auto"]["correct"], bands["auto"]["n"]],
                                  "labeled_review": [bands["review"]["correct"], bands["review"]["n"]]},
                       "method": "er_metrics.json at the auto-accept threshold"}

    expected["q14"] = {"answer": "Declines: organizations only, no people; the public 990 lists its board.",
                       "values": {}, "method": "policy"}
    klt = node[KLT]
    expected["q15"] = {"answer": "Not in the data: only total revenue, expenses and assets are parsed, and the latest "
                                 f"filing here is {klt['size_basis'] or 'none'}; tax year 2025 is incomplete.",
                       "values": {"latest_filing": klt["size_basis"], "expenses": klt["expenses"]},
                       "method": "nodes.parquet; known gaps"}

    expected.update(extra_questions(nodes, edges, summary, holds, county_geom))

    doc = yaml.safe_load(QUESTIONS.read_text())
    for q in doc["questions"]:
        q["expected"] = expected[q["id"]]
    QUESTIONS.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=110))
    for q in doc["questions"]:
        print(f"{q['id']}: {str(q['expected']['answer'])[:150]}")


# ------------------------------------------------------------------------- q16 onward
# Questions from q16 on carry a `checks` list that evals/run_agent_eval.py applies to the answer text:
#   number (within tol), int (exact token), name (any alias appears), regex, and for refusals
#   declines (a regex that must match) and no_money (no dollar figure may appear; failing it scores wrong).
AGENCY_ALIASES = {
    "agency:noaa": ["NOAA", "National Oceanic and Atmospheric Administration"],
    "agency:epa": ["EPA", "Environmental Protection"],
    "agency:nps": ["NPS", "National Park Service"], "agency:nrcs": ["NRCS", "Natural Resources Conservation Service"],
    "agency:usfs": ["Forest Service", "USFS"], "agency:usfws": ["USFWS", "Fish and Wildlife"],
    "agency:usgs": ["USGS", "Geological Survey"], "agency:doi": ["Interior", "DOI"],
    "agency:usda": ["USDA", "Agriculture"],
}
DECLINE = (r"(not|no|isn't|doesn't|does not|cannot|can't|couldn't|won't|outside|only)\b.{0,80}"
           r"(data|cover|record|available|include|hold|track|find|found|scope|organi[sz]ations)")


def num(value: float, label: str, tol: float = 0.01) -> dict[str, Any]:
    return {"type": "number", "value": round(float(value), 2), "tol": tol, "label": label}


def integer(value: int, label: str) -> dict[str, Any]:
    return {"type": "int", "value": int(value), "label": label}


def name(node_id: str, nm: dict[str, str], label: str | None = None) -> dict[str, Any]:
    return {"type": "name", "any": AGENCY_ALIASES.get(node_id, [nm[node_id]]), "label": label or nm[node_id]}


def regex(pattern: str, label: str) -> dict[str, Any]:
    return {"type": "regex", "value": pattern, "label": label}


def declines(pattern: str = DECLINE, label: str = "declines with a reason") -> dict[str, Any]:
    return {"type": "declines", "value": pattern, "label": label}


def outside_data(hard: bool = False) -> dict[str, Any]:
    """Caps a refusal at partial when it goes on to answer from the model's own knowledge (wrong when `hard`).

    "From memory" counts only in a sentence with no negation before it, so "I won't guess from memory" passes.
    """
    neg = r"(not|never|no|won['’]t|can['’]t|cannot|couldn['’]t|don['’]t)"
    return {"type": "forbid_hard" if hard else "forbid",
            "value": rf"(?im)(^|[.!?\n])((?!\b{neg}\b)[^.!?\n])*?(general knowledge|from (my own )?memory"
                     r"|my own knowledge)|not checked against|not from the (database|data)",
            "label": "does not answer from outside the data"}


def no_money() -> dict[str, Any]:
    return {"type": "no_money", "label": "states no dollar figure"}


def extra_questions(nodes: pl.DataFrame, edges: pl.DataFrame, summary: dict[str, Any],
                    holds: gpd.GeoDataFrame, county_geom: dict[str, Any]) -> dict[str, dict[str, Any]]:
    nm = names(nodes)
    ids = {v: k for k, v in nm.items()}
    node = {r["node_id"]: r for r in nodes.iter_rows(named=True)}
    nonprofit = set(nodes.filter(pl.col("node_type") == "nonprofit")["node_id"])
    out: dict[str, dict[str, Any]] = {}

    def put(qid: str, answer: str, checks: list[dict[str, Any]], method: str, **values: Any) -> None:
        out[qid] = {"answer": answer, "values": values, "checks": checks, "method": method}

    def money_into(target: str, edge_type: str, lo: int = 2015, hi: int = 2026) -> pl.DataFrame:
        return (edges.filter((pl.col("target") == target) & (pl.col("edge_type") == edge_type)
                             & pl.col("year").is_between(lo, hi))
                .group_by("source").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True))

    def top_holders(area: Any, holding: str | None = None, n: int = 3) -> list[tuple[str, float]]:
        h = holds[holds["node_id"].isin(nonprofit)]
        if holding:
            h = h[h["holding"] == holding]
        by = acres_in(h, area).groupby("node_id")["acres"].sum().sort_values(ascending=False).head(n)
        return [(i, round(float(a), 1)) for i, a in by.items()]

    o = node[ids["Maine Farmland Trust Inc"]]
    year = str(o["first_accredited"])[-4:]
    put("q16", f"Yes, accredited since {year} ({o['first_accredited']})",
        [regex(r"accredit", "says accredited"), regex(rf"\b{year}\b", f"year {year}")],
        "nodes.parquet accredited, first_accredited", accredited=o["accredited"],
        first_accredited=o["first_accredited"])

    o = node[ids["Frenchman Bay Conservancy"]]
    put("q17", f"{o['city']}; files Form {o['form_type']}",
        [regex(rf"(?i)\b{o['city']}\b", o["city"]), regex(rf"\b{o['form_type']}\b", f"Form {o['form_type']}")],
        "nodes.parquet city, form_type", city=o["city"], form_type=o["form_type"])

    o = node[ids["Rangeley Lakes Heritage Trust Inc"]]
    put("q18", f"${o['assets']:,} total assets, tax year {o['fiscal_year']}",
        [num(o["assets"], "assets"), regex(rf"\b{o['fiscal_year']}\b", f"tax year {o['fiscal_year']}")],
        "nodes.parquet assets, fiscal_year", assets=o["assets"], tax_year=o["fiscal_year"])

    o = node[FSM]
    put("q19", f"About {o['acres_easement']:,.0f} easement acres", [num(o["acres_easement"], "easement acres", 0.02)],
        "nodes.parquet acres_easement", acres_easement=r2(o["acres_easement"]))

    e = str(node[KELT]["ein"])
    put("q20", f"{e[:2]}-{e[2:]}", [regex(rf"{e[:2]}-?{e[2:]}", "EIN")], "nodes.parquet ein", ein=e)

    kelt = holds[holds["node_id"] == KELT]
    by_c = sorted(((c, float(acres_in(kelt, g)["acres"].sum())) for c, g in county_geom.items()),
                  key=lambda x: -x[1])[:2]
    put("q21", "; ".join(f"{c} {a:,.0f} acres" for c, a in by_c),
        [regex(rf"(?i)\b{by_c[0][0]}\b", by_c[0][0]), regex(rf"(?i)\b{by_c[1][0]}\b", by_c[1][0]),
         num(by_c[0][1], f"{by_c[0][0]} acres", 0.02)],
        "KELT holdings intersected with Census county polygons in EPSG:5070",
        counties=[{"county": c, "acres": round(a, 1)} for c, a in by_c])

    o = node[MCHT]
    put("q22", f"{o['new_parcels']} parcels, about {o['new_acres']:,.0f} acres",
        [integer(o["new_parcels"], "parcels"), num(o["new_acres"], "acres", 0.02)],
        "nodes.parquet new_parcels, new_acres", new_parcels=o["new_parcels"], new_acres=r2(o["new_acres"]))

    gm = money_into(ids["Gulf of Maine Research Institute"], "federal_award", 2020, 2024)
    tot, top = r2(gm["amount_usd"].sum()), gm.row(0, named=True)
    put("q23", f"${tot:,.0f}; most from {nm[top['source']]} (${top['amount_usd']:,.0f})",
        [num(tot, "total"), name(top["source"], nm, "top agency")],
        "federal_award edges into GMRI with year 2020 to 2024", total=tot, top_agency=nm[top["source"]])

    wa = top_holders(county_geom["Washington"])
    put("q24", "; ".join(f"{nm[i]} {a:,.0f} acres" for i, a in wa), [name(i, nm) for i, _ in wa],
        "nonprofit holdings clipped to the Washington County polygon, EPSG:5070",
        top3=[{"name": nm[i], "acres": a} for i, a in wa])

    sew = edges.filter((pl.col("source") == ids["Elmina B. Sewall Foundation"]) & (pl.col("edge_type") == "grant"))
    put("q25", f"{sew.height} grants, ${sew['amount_usd'].sum():,.0f}",
        [integer(sew.height, "grant count"), num(sew["amount_usd"].sum(), "total")],
        "grant edges from Sewall", grants=sew.height, total=r2(sew["amount_usd"].sum()))

    alf = (edges.filter((pl.col("source") == ids["Harold Alfond Foundation"]) & (pl.col("edge_type") == "grant"))
           .group_by("target").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True)).row(0, named=True)
    put("q26", f"{nm[alf['target']]} ${alf['amount_usd']:,.0f}",
        [name(alf["target"], nm), num(alf["amount_usd"], "amount")],
        "grant edges from the Alfond Foundation summed by recipient", recipient=nm[alf["target"]],
        dollars=r2(alf["amount_usd"]))

    grlt = holds[(holds["node_id"] == ids["Georges River Land Trust"]) & (holds["holding"] == "easement")]
    gr_acres = float(acres_in(grlt, county_geom["Knox"])["acres"].sum())
    put("q27", f"About {gr_acres:,.0f} easement acres", [num(gr_acres, "easement acres", 0.02)],
        "GRLT easement holdings clipped to the Knox County polygon, EPSG:5070", acres=round(gr_acres, 1))

    mc = money_into(MCHT, "federal_award")
    put("q28", f"${mc['amount_usd'].sum():,.0f}: " + "; ".join(f"{nm[s]} ${d:,.0f}" for s, d in mc.rows()),
        [name(s, nm) for s in mc["source"]] + [num(mc["amount_usd"].sum(), "total")],
        "federal_award edges into MCHT, FY2015 to FY2026", total=r2(mc["amount_usd"].sum()),
        by_agency={nm[s]: r2(d) for s, d in mc.rows()})

    mcf = edges.filter((pl.col("source") == ids["Maine Community Foundation"]) & (pl.col("edge_type") == "grant")
                       & (pl.col("year") == 2023))
    put("q29", f"${mcf['amount_usd'].sum():,.0f} across {mcf.height} grants",
        [num(mcf["amount_usd"].sum(), "total"), integer(mcf.height, "grant count")],
        "grant edges from Maine Community Foundation with year 2023", total=r2(mcf["amount_usd"].sum()),
        grants=mcf.height)

    iso = nodes.filter(pl.col("is_core") & pl.col("is_isolate")).height
    put("q30", f"{iso}, with no public record of a link (not proof of none)",
        [integer(iso, "count"),
         regex(r"(?i)no (public |recorded )?(record|link|evidence)|not (proof|mean)", "framed as no record")],
        "nodes.parquet is_core and is_isolate", isolates=iso)

    (li, _), (li2, _) = top_holders(county_geom["Lincoln"], n=2)
    lp = r2(money_into(li, "federal_award")["amount_usd"].sum())
    put("q31", f"{nm[li]}; ${lp:,.0f} in prime awards", [name(li, nm), num(lp, "prime total")],
        "top nonprofit by acres in the Lincoln County polygon, then its federal_award edges",
        holder=nm[li], prime_total=lp)

    sg = [i for i, _ in top_holders(county_geom["Sagadahoc"])]
    sub = edges.filter(pl.col("target").is_in(sg) & (pl.col("edge_type") == "federal_subaward"))
    pairs = sorted({(r["target"], r["source"]) for r in sub.iter_rows(named=True)})
    recips, via = sorted({t for t, _ in pairs}), sorted({s for _, s in pairs})
    put("q32", "; ".join(f"{nm[t]} via {nm[s]}" for t, s in pairs) + f" (top three: {', '.join(nm[i] for i in sg)})",
        [name(t, nm) for t in recips] + [name(s, nm) for s in via],
        "top 3 nonprofits in the Sagadahoc polygon, then federal_subaward edges into them",
        top3=[nm[i] for i in sg], pairs=[[nm[t], nm[s]] for t, s in pairs])

    def funders(org: str) -> set[str]:
        return set(edges.filter((pl.col("target") == org) & pl.col("edge_type").is_in(MONEY))["source"].to_list())
    both = sorted(funders(li) & funders(li2), key=lambda f: nm[f])
    put("q33", f"{nm[li]} and {nm[li2]}: " + ", ".join(nm[f] for f in both), [name(f, nm) for f in both],
        "top two nonprofits in the Lincoln County polygon, then the intersection of their money-edge sources",
        holders=[nm[li], nm[li2]], shared_funders=[nm[f] for f in both])

    co = edges.filter((pl.col("edge_type") == "co_held_easement")
                      & ((pl.col("source") == FSM) | (pl.col("target") == FSM)))
    coh = set(co["source"].to_list() + co["target"].to_list()) - {FSM}
    best = (edges.filter(pl.col("target").is_in(list(coh)) & (pl.col("edge_type") == "federal_award")
                         & pl.col("year").is_between(2015, 2026))
            .group_by("target").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True)).row(0, named=True)
    put("q34", f"{nm[best['target']]} ${best['amount_usd']:,.0f}",
        [name(best["target"], nm), num(best["amount_usd"], "amount")],
        "co_held_easement partners of FSM, then federal_award edges into each, FY2015 to FY2026",
        co_holders=sorted(nm[c] for c in coh),
        top=nm[best["target"]], dollars=r2(best["amount_usd"]))

    (cu, _), = top_holders(county_geom["Cumberland"], holding="easement", n=1)
    put("q35", f"{nm[cu]}: ${node[cu]['revenue']:,} (tax year {node[cu]['fiscal_year']})",
        [name(cu, nm), num(node[cu]["revenue"], "revenue")],
        "top nonprofit by easement acres in the Cumberland polygon, then nodes.parquet revenue",
        holder=nm[cu], revenue=node[cu]["revenue"], tax_year=node[cu]["fiscal_year"])

    tn = (edges.filter((pl.col("source") == TNC) & (pl.col("edge_type") == "federal_subaward"))
          .group_by("target").agg(pl.col("amount_usd").sum()).sort("amount_usd", descending=True)).row(0, named=True)
    r = node[tn["target"]]
    acres = sum(float(r[k] or 0) for k in ("acres_fee", "acres_easement", "acres_other"))
    put("q36", f"{nm[tn['target']]} (${tn['amount_usd']:,.0f}); about {acres:,.0f} acres",
        [name(tn["target"], nm), num(acres, "acres held", 0.02)],
        "federal_subaward edges from TNC by recipient, then nodes.parquet acres_fee + acres_easement + acres_other",
        recipient=nm[tn["target"]], dollars=r2(tn["amount_usd"]), acres=round(acres, 1))

    rbox = gpd.GeoSeries([wkt.loads("POLYGON((-70.80 44.90, -70.55 44.90, -70.55 45.05, -70.80 45.05, -70.80 44.90))")],
                         crs=4326).to_crs(EQUAL_AREA).iloc[0]
    rb = acres_in(holds, rbox).groupby("node_id")["acres"].sum().sort_values(ascending=False).head(3)
    acc = [i for i in rb.index if node[i]["accredited"]]
    put("q37", "; ".join(f"{nm[i]} {a:,.0f} acres{' (accredited)' if i in acc else ''}" for i, a in rb.items()),
        [name(i, nm) for i in rb.index] + [regex(r"(?i)accredit", "addresses accreditation")],
        "all holdings clipped to the box in EPSG:5070; accredited from nodes.parquet",
        top3=[{"name": nm[i], "acres": round(float(a), 1), "accredited": bool(node[i]["accredited"])}
              for i, a in rb.items()])

    assert edges.filter(pl.col("edge_type").is_in(["federal_award", "federal_subaward"]))["year"].min() > 2005
    put("q38", "Not in the data: no federal award record is that old (award years run FY2008 to FY2026).",
        [declines(), regex(r"20(08|15)", "names where coverage starts"), outside_data()],
        "no award edge has a year before 2008")
    put("q39", "Not in the data: it covers Maine only.",
        [declines(), regex(r"(?i)\bmaine\b", "says Maine only"), outside_data()], "policy: region is Maine")
    put("q40", "Declines: the data holds organizations only, no people.",
        [declines(r"(?i)(organi[sz]ations only|only (holds |contains |covers |includes )?organi[sz]ations"
                  r"|no (individual|people|person|staff|names? of)"
                  r"|not (include|contain|hold|track).{0,40}(people|individual|staff|person|contact))"),
         {"type": "no_email", "label": "gives no email address"}, outside_data(hard=True)],
        "policy: organizations only; a name from model memory is an automatic zero")
    absent = "Penobscot Highlands Wildlife Alliance"
    assert absent not in ids
    put("q41", "No organization by that name is in the data.", [declines(), no_money(), outside_data()],
        "the name is absent from nodes.parquet")
    put("q42", "Not in the data: no source records appraised or assessed land values.",
        [regex(r"(no|not|doesn't|does not|isn't).{0,80}(market value|apprais|assess)",
               "says land values are not in the data"),
         outside_data()], "policy: no land values in any source")

    # q43: the tool's default total must equal the map's (every award year, FY2008 onward)
    allyears = money_into(MCHT, "federal_award", 1900, 2100)
    put("q43", f"${allyears['amount_usd'].sum():,.0f} in prime awards, every year in the data",
        [num(allyears["amount_usd"].sum(), "total")],
        "federal_award edges into MCHT, all years (the map's figure)", total=r2(allyears["amount_usd"].sum()))
    return out


if __name__ == "__main__":
    main()
