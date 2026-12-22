"""Write processed tables (Parquet, GeoParquet) and the web app's JSON files."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import polars as pl

from cnm import __version__
from cnm.config import INTERIM, PROCESSED, WEB_DATA, settings
from cnm.er.evaluate import METRICS_PATH
from cnm.graph import datasharing, metrics
from cnm.graph.build import EASEMENT_TYPES, FEE_TYPES, Graph
from cnm.sources import bmf, irs990, usaspending

SIMPLIFY_M = 30.0


def _kind(t: object) -> str | None:
    if not isinstance(t, str) or not t.strip():
        return None
    if t in FEE_TYPES:
        return "fee"
    if t in EASEMENT_TYPES:
        return "easement"
    if t == "Project Agreement":
        return "agreement"
    return "other"


def _footprints(graph: Graph, node_ids: set[str]) -> gpd.GeoDataFrame:
    p = graph.parcels.copy()
    p["h1"] = p["h1"].where(p["h1"].isin(node_ids))
    p["h2"] = p["h2"].where(p["h2"].isin(node_ids))
    p = p[(p["h1"].notna() | p["h2"].notna()) & p.geometry.notna()].copy()
    p["k1"] = [_kind(v) for v in p["CONS1_TYPE"].astype(object)]
    p["k2"] = [_kind(v) for v in p["CONS2_TYPE"].astype(object)]
    p["gap"] = p["GAP_STATUS"].astype("string").str.extract(r"^(\d)", expand=False)
    p["lmf"] = p["LMF_ID"].notna() & (p["LMF_ID"].astype("string").str.strip() != "")
    keep = ["OBJECTID", "CL_UNIQUEID", "h1", "k1", "h2", "k2", "acq_year", "gis_acres", "gap", "lmf", "geometry"]
    return p[keep].rename(columns={"OBJECTID": "mcl_objectid", "CL_UNIQUEID": "mcl_id"})


def _web_geojson(fp: gpd.GeoDataFrame, path: Path) -> int:
    g = fp.to_crs(26919)
    g["geometry"] = g.geometry.simplify(SIMPLIFY_M, preserve_topology=True)
    g = g[g.geometry.notna() & ~g.geometry.is_empty].to_crs(4326)
    feats = []
    for row in g.itertuples(index=False):
        ac = float(row.gis_acres)
        props: dict[str, Any] = {"id": int(row.mcl_objectid), "ac": round(ac, 1) if math.isfinite(ac) else 0.0}
        for k in ("h1", "k1", "h2", "k2", "gap"):
            v = getattr(row, k)
            if v is not None and str(v) not in ("nan", "<NA>", "None"):
                props[k] = v
        if row.acq_year is not None and str(row.acq_year) != "<NA>":
            props["y"] = int(row.acq_year)
        if bool(row.lmf):
            props["lmf"] = 1
        feats.append({"type": "Feature", "properties": props,
                      "geometry": _round_geom(row.geometry.__geo_interface__)})
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")))
    return path.stat().st_size


def _round_geom(geom: dict[str, Any], nd: int = 5) -> dict[str, Any]:
    def r(c: Any) -> Any:
        if isinstance(c, (int, float)):
            return round(c, nd)
        return [r(x) for x in c]
    return {"type": geom["type"], "coordinates": r(geom["coordinates"])}


def _sources_meta() -> list[dict[str, Any]]:
    fmeta = json.loads((INTERIM / "footprints_meta.json").read_text())
    bmf_df = bmf.load()
    idx = pl.read_parquet(irs990.FILINGS_INDEX)
    usa_meta = sorted((Path(usaspending.PRIME_PATH).parent.parent / "raw" / "usaspending").rglob("*.json.json"))
    usa_dates = [json.loads(p.read_text())["retrieved_at"] for p in usa_meta[:2000]]
    return [
        {"key": "bmf", "name": "IRS Exempt Organizations Business Master File", "as_of": "2026-11-09",
         "retrieved": bmf_df["retrieved_at"][0], "url": "https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf",
         "license": "Public domain (U.S. government work)"},
        {"key": "irs990", "name": "IRS Form 990 e-file XML (Schedules I and R, 990-PF)",
         "as_of": f"index years {idx['index_year'].min()!s} to {idx['index_year'].max()!s}; newest complete tax year 2024",
         "url": "https://www.irs.gov/charities-non-profits/form-990-series-downloads",
         "license": "Public domain (U.S. government work)"},
        {"key": "mcl", "name": "Maine Conserved Lands (Maine DACF / MEGIS)", "as_of": fmeta["maine_conserved_lands"]["as_of"],
         "retrieved": fmeta["maine_conserved_lands"]["retrieved_at"], "url": fmeta["maine_conserved_lands"]["url"],
         "license": "State public data; publisher disclaimer: not legal boundaries, access not implied"},
        {"key": "padus", "name": "PAD-US 4.1 (USGS)", "as_of": "2025-03-31", "retrieved": fmeta["padus"]["retrieved_at"],
         "url": "https://doi.org/10.5066/P96WBCHS", "license": "Public domain (U.S. government work)"},
        {"key": "usaspending", "name": "USAspending.gov awards and subawards",
         "as_of": "activity in FY2015 to FY2026, dated by first obligation (FY2008 onward)",
         "retrieved": max(usa_dates) if usa_dates else None, "url": "https://api.usaspending.gov/",
         "license": "Public domain (U.S. government work)"},
        {"key": "mltn", "name": "Maine Land Trust Network directory", "as_of": "2026-12-03",
         "url": "https://www.mltn.org/trusts/alphabetical/", "license": "Listing used as evidence of a link only"},
        {"key": "ltac", "name": "Land Trust Accreditation Commission directory", "as_of": "2026-12-03",
         "url": "https://landtrustaccreditation.org/directory",
         "license": "Used for an accredited yes/no attribute only; list not republished"},
        {"key": "propublica", "name": "ProPublica Nonprofit Explorer (links only)", "as_of": "2026-12-03",
         "url": "https://projects.propublica.org/nonprofits/",
         "license": "CC BY-NC-ND 3.0; used for search and outbound links, no data republished"},
    ]


def write(graph: Graph) -> dict[str, Any]:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    WEB_DATA.mkdir(parents=True, exist_ok=True)
    agg = metrics.aggregate(graph.edges)
    nodes, summary = metrics.compute(graph.nodes, agg)
    pos = metrics.layout(nodes, agg)
    nodes = nodes.with_columns(
        x=pl.col("node_id").replace_strict({k: v[0] for k, v in pos.items()}, default=None, return_dtype=pl.Float64),
        y=pl.col("node_id").replace_strict({k: v[1] for k, v in pos.items()}, default=None, return_dtype=pl.Float64),
    )
    fp = _footprints(graph, set(nodes["node_id"].to_list()))
    acres = _acres_by_node(fp)
    nodes = nodes.join(acres, on="node_id", how="left").with_columns(
        pl.col("acres_fee").fill_nan(0.0).fill_null(0.0), pl.col("acres_easement").fill_nan(0.0).fill_null(0.0),
        pl.col("acres_other").fill_nan(0.0).fill_null(0.0), pl.col("parcels").fill_null(0),
    )

    nodes, sharing = datasharing.compute(nodes, fp)
    nodes.write_parquet(PROCESSED / "nodes.parquet")
    graph.edges.write_parquet(PROCESSED / "edges.parquet")
    agg.drop("evidence_ids").write_parquet(PROCESSED / "edges_agg.parquet")
    fp.to_parquet(PROCESSED / "footprints.parquet")

    # Web files
    web_nodes = _web_nodes(nodes, _anchors(fp))
    (WEB_DATA / "nodes.json").write_text(json.dumps(web_nodes, separators=(",", ":")))
    web_edges, evidence = _web_edges(agg, graph.edges)
    (WEB_DATA / "edges.json").write_text(json.dumps(web_edges, separators=(",", ":")))
    (WEB_DATA / "evidence.json").write_text(json.dumps(evidence, separators=(",", ":")))
    (WEB_DATA / "sankey.json").write_text(json.dumps(_sankey(graph.edges, nodes), separators=(",", ":")))
    fp_bytes = _web_geojson(fp, WEB_DATA / "footprints.geojson")

    er_metrics = json.loads(METRICS_PATH.read_text()) if METRICS_PATH.exists() else None
    summary.update(_summary_lists(nodes))
    summary.update({
        "generated": datetime.now(UTC).isoformat(timespec="seconds"),
        "pipeline_version": __version__,
        "region": settings().region.model_dump(),
        "counts": _counts(nodes, graph.edges),
        "sources": _sources_meta(),
        "entity_resolution": er_metrics,
        "datasets": graph.datasets,
        "data_sharing": sharing,
    })
    (WEB_DATA / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    (PROCESSED / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    return {"nodes": nodes.height, "edges": graph.edges.height, "agg_edges": agg.height,
            "footprints_geojson_mb": round(fp_bytes / 1e6, 2)}


def _acres_by_node(fp: gpd.GeoDataFrame) -> pl.DataFrame:
    rows = []
    for row in fp.itertuples(index=False):
        for h, k in ((row.h1, row.k1), (row.h2, row.k2)):
            if isinstance(h, str):
                a = float(row.gis_acres)
                rows.append({"node_id": h, "kind": k or "other", "acres": a if math.isfinite(a) else 0.0})
    df = pl.DataFrame(rows)
    return df.group_by("node_id").agg(
        acres_fee=pl.col("acres").filter(pl.col("kind") == "fee").sum(),
        acres_easement=pl.col("acres").filter(pl.col("kind") == "easement").sum(),
        acres_other=pl.col("acres").filter(~pl.col("kind").is_in(["fee", "easement"])).sum(),
        parcels=pl.len(),
    )


def _anchors(fp: gpd.GeoDataFrame) -> dict[str, tuple[float, float]]:
    """Acre-weighted center of each holder's mapped land (lon, lat): where the map draws its point and arcs.

    The same rule as the `anchor_lon/anchor_lat` columns in the DuckDB store.
    """
    pts = fp.to_crs(5070).representative_point().to_crs(4326)
    rows = []
    for col in ("h1", "h2"):
        held = fp[col].notna()
        rows.append(pl.DataFrame({"node_id": fp.loc[held, col].astype(str).to_list(),
                                  "lon": pts[held].x.to_list(), "lat": pts[held].y.to_list(),
                                  "w": fp.loc[held, "gis_acres"].astype(float).to_list()}))
    df = pl.concat(rows).filter(pl.col("w") > 0)
    agg = df.group_by("node_id").agg(
        ((pl.col("lon") * pl.col("w")).sum() / pl.col("w").sum()).alias("lon"),
        ((pl.col("lat") * pl.col("w")).sum() / pl.col("w").sum()).alias("lat"),
    )
    return {r["node_id"]: (round(r["lon"], 4), round(r["lat"], 4)) for r in agg.iter_rows(named=True)}


def _web_nodes(nodes: pl.DataFrame, anchors: dict[str, tuple[float, float]] | None = None) -> list[dict[str, Any]]:
    anchors = anchors or {}
    out = []
    for r in nodes.iter_rows(named=True):
        size = r["expenses"] if r["expenses"] is not None else r["revenue"]
        d = {
            "id": r["node_id"], "name": r["name"], "type": r["node_type"],
            "x": round(r["x"], 4) if r["x"] is not None else 0.0, "y": round(r["y"], 4) if r["y"] is not None else 0.0,
            "budget": size, "basis": r["size_basis"], "form": r["form_type"], "fy": r["fiscal_year"],
            "rev": r["revenue"], "assets": r["assets"], "ein": r["ein"], "ntee": r["ntee"],
            "city": r["city"], "st": r["state"], "web": r["website"], "url": r["url"],
            "region": r["in_region"], "core": r["is_core"], "acc": r["accredited"], "acc_since": r["first_accredited"],
            "noein": r["no_ein"], "deg": r["degree"], "wdeg": r["weighted_degree"],
            "btw": r["betweenness"], "comm": r["community"], "bridge": r["bridge_score"],
            "iso": r["is_isolate"], "in$": r["dollars_in"], "out$": r["dollars_out"],
            "fee": round(r["acres_fee"]), "esmt": round(r["acres_easement"]), "oth": round(r["acres_other"]),
            "parcels": r["parcels"], "new22": r["new_parcels"], "new22ac": round(r["new_acres"]),
            "nopad": r["not_in_padus"],
        }
        if r["node_id"] in anchors:
            d["ax"], d["ay"] = anchors[r["node_id"]]
        # Drop empty values to keep the file small; numbers (including 0) and True stay.
        out.append({k: v for k, v in d.items() if not (v is None or v is False or v == "")})
    return out


def _web_edges(agg: pl.DataFrame, edges: pl.DataFrame) -> tuple[list[dict[str, Any]], dict[str, list[Any]]]:
    by_id = {r["edge_id"]: r for r in edges.iter_rows(named=True)}
    out = []
    evidence: dict[str, list[Any]] = {}
    for r in agg.iter_rows(named=True):
        years: dict[str, list[float]] = {}
        ev = []
        for eid in r["evidence_ids"]:
            e = by_id[eid]
            if e["year"] is not None:
                y = years.setdefault(str(e["year"]), [0, 0.0])
                y[0] += 1
                y[1] += e["amount_usd"] or 0.0
            ev.append([e["source_name"], e["year"], e["amount_usd"], e["source_url"], e["review_status"],
                       e["program"], round(e["acres"], 1) if e["acres"] else None, e["subtype"], e.get("quote")])
        ev.sort(key=lambda x: (-(x[1] or 0), -(x[2] or 0)))
        evidence[r["agg_id"]] = ev
        out.append({k: v for k, v in {
            "id": r["agg_id"], "s": r["source"], "t": r["target"], "type": r["edge_type"],
            "dir": r["directed"], "n": r["count"], "amt": round(r["amount"], 2) if r["amount"] else None,
            "ac": round(r["acres"], 1) if r["acres"] else None, "y0": r["year_min"], "y1": r["year_max"],
            "yrs": years or None, "status": r["status"], "sub": r["subtypes"] or None,
        }.items() if v is not None})
    return out, evidence


def _sankey(edges: pl.DataFrame, nodes: pl.DataFrame) -> list[dict[str, Any]]:
    """Federal prime awards as flat rows: agency, program, recipient, place, year, dollars."""
    names = dict(zip(nodes["node_id"], nodes["name"], strict=True))
    fed = edges.filter(pl.col("edge_type") == "federal_award")
    rows = (
        fed.group_by("source", "program", "target", "place", "year")
        .agg(amount=pl.col("amount_usd").sum(), n=pl.len())
        .sort("amount", descending=True)
    )
    return [{"a": r["source"], "an": names.get(r["source"], r["source"]), "p": r["program"], "r": r["target"],
             "rn": names.get(r["target"], r["target"]), "pl": r["place"] or "unknown", "y": r["year"],
             "amt": round(r["amount"], 2), "n": r["n"]} for r in rows.iter_rows(named=True)]


def _summary_lists(nodes: pl.DataFrame) -> dict[str, Any]:
    orgs = nodes.filter(~pl.col("node_type").is_in(["dataset", "coalition"]))
    def top(col: str, n: int = 12, frame: pl.DataFrame = orgs) -> list[dict[str, Any]]:
        return frame.filter(pl.col(col) > 0).sort(col, descending=True).head(n).select(
            "node_id", "name", "node_type", col).to_dicts()
    return {
        "top_degree": top("degree"),
        "top_weighted": top("weighted_degree"),
        "top_betweenness": top("betweenness"),
        "bridges": top("bridge_score"),
        "isolates": nodes.filter(pl.col("is_isolate")).sort("name").select("node_id", "name", "form_type").to_dicts(),
    }


def _counts(nodes: pl.DataFrame, edges: pl.DataFrame) -> dict[str, Any]:
    core = nodes.filter(pl.col("is_core") & pl.col("in_region"))
    return {
        "nodes_by_type": dict(nodes.group_by("node_type").len().iter_rows()),
        "evidence_by_type": dict(edges.group_by("edge_type").len().iter_rows()),
        "evidence_by_status": dict(edges.group_by("review_status").len().iter_rows()),
        "core_orgs": core.height,
        "core_990n": core.filter(pl.col("form_type") == "990-N").height,
        "core_990ez": core.filter(pl.col("form_type") == "990EZ").height,
        "core_no_size": core.filter(pl.col("revenue").is_null() & pl.col("expenses").is_null()).height,
        "isolates": nodes.filter(pl.col("is_isolate")).height,
        "name_only_nodes": nodes.filter(pl.col("no_ein")).height,
        "year_min": edges["year"].min(),
        "year_max": edges["year"].max(),
    }
