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

    doc = yaml.safe_load(QUESTIONS.read_text())
    for q in doc["questions"]:
        q["expected"] = expected[q["id"]]
    QUESTIONS.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=110))
    for q in doc["questions"]:
        print(f"{q['id']}: {str(q['expected']['answer'])[:150]}")


if __name__ == "__main__":
    main()
