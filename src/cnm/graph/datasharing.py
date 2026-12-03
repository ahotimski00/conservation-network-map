"""Data-sharing view: who feeds the national inventory, how current it is, and what's missing.

Compares the state's conserved-lands layer (current) with PAD-US 4.1 (published
March 2025, built from the state's 2021 snapshot plus other aggregators):

- dataset provenance: PAD-US records in the region by aggregation source, with the
  range of source dates;
- recency gap: parcels in the state layer acquired after the state snapshot that
  PAD-US used (likely not in the national inventory yet);
- holders absent from PAD-US: organizations holding land in the state layer that
  no PAD-US record names (name-level comparison, so approximate).
"""

from __future__ import annotations

import re
from typing import Any

import geopandas as gpd
import polars as pl

from cnm.config import load_yaml
from cnm.er.pipeline import MENTIONS_PATH
from cnm.sources import footprints

SNAPSHOT_YEAR = 2021  # Src_Date of the Maine Conserved Lands records inside PAD-US 4.1


def compute(nodes: pl.DataFrame, fp: gpd.GeoDataFrame) -> tuple[pl.DataFrame, dict[str, Any]]:
    pad = pl.read_parquet(footprints.PADUS_PATH).with_columns(src_year=pl.col("Src_Date").str.slice(0, 4).cast(pl.Int32, strict=False))
    cfg = load_yaml("datasets.yml")
    assert isinstance(cfg, dict)

    def dataset_of(src: str | None) -> str:
        for rule in cfg["rules"]:
            if src and re.search(rule["match"], src):
                return rule.get("name") or cfg["maine_conserved_lands"]["name"]
        return "Other sources"

    prov = (
        pad.with_columns(dataset=pl.col("Agg_Src").map_elements(dataset_of, return_dtype=pl.Utf8))
        .group_by("dataset")
        .agg(records=pl.len(), oldest=pl.col("src_year").min(), newest=pl.col("src_year").max(),
             acres=pl.col("GIS_Acres").sum())
        .sort("records", descending=True)
    )

    rows = []
    for r in fp.itertuples(index=False):
        y = None if r.acq_year is None or str(r.acq_year) == "<NA>" else int(r.acq_year)
        a = float(r.gis_acres) if r.gis_acres == r.gis_acres else 0.0
        for h in (r.h1, r.h2):
            if isinstance(h, str):
                rows.append((h, y, a))
    parcels = pl.DataFrame(rows, schema=["node_id", "y", "acres"], orient="row")
    primary = []
    for r in fp.itertuples(index=False):
        y = None if r.acq_year is None or str(r.acq_year) == "<NA>" else int(r.acq_year)
        a = float(r.gis_acres) if r.gis_acres == r.gis_acres else 0.0
        h = r.h1 if isinstance(r.h1, str) else r.h2
        primary.append((h, y, a))
    prim = pl.DataFrame(primary, schema=["node_id", "y", "acres"], orient="row")
    recent_all = prim.filter(pl.col("y") > SNAPSHOT_YEAR)

    names = dict(zip(nodes["node_id"], nodes["name"], strict=True))
    types = dict(zip(nodes["node_id"], nodes["node_type"], strict=True))
    per_node_recent = parcels.filter(pl.col("y") > SNAPSHOT_YEAR).group_by("node_id").agg(
        new_parcels=pl.len(), new_acres=pl.col("acres").sum())

    m = pl.read_parquet(MENTIONS_PATH).filter((pl.col("source") == "padus") & pl.col("band").is_in(["exact", "auto"]))
    in_padus = set(m["node_id"].drop_nulls().to_list())
    holders = parcels.group_by("node_id").agg(parcels=pl.len(), acres=pl.col("acres").sum())
    org_holders = holders.filter(pl.col("node_id").map_elements(
        lambda n: types.get(n) in ("nonprofit", "funder"), return_dtype=pl.Boolean))
    missing = org_holders.filter(~pl.col("node_id").is_in(list(in_padus))).sort("acres", descending=True)

    nodes = nodes.join(per_node_recent, on="node_id", how="left").with_columns(
        pl.col("new_parcels").fill_null(0), pl.col("new_acres").fill_null(0.0),
        not_in_padus=pl.col("node_id").is_in(missing["node_id"].to_list()),
    )
    by_type = recent_all.with_columns(t=pl.col("node_id").replace_strict(types, default="other")).group_by("t").agg(
        parcels=pl.len(), acres=pl.col("acres").sum())
    top_recent = (
        per_node_recent.sort("new_parcels", descending=True).head(12)
        .with_columns(name=pl.col("node_id").replace_strict(names, default=None))
    )
    summary = {
        "snapshot_year": SNAPSHOT_YEAR,
        "provenance": [{**r, "acres": round(r["acres"] or 0)} for r in prov.to_dicts()],
        "recent": {
            "parcels": recent_all.height,
            "acres": round(recent_all["acres"].sum()),
            "by_type": {r["t"]: {"parcels": r["parcels"], "acres": round(r["acres"])} for r in by_type.to_dicts()},
            "top": [{"node_id": r["node_id"], "name": r["name"], "parcels": r["new_parcels"],
                     "acres": round(r["new_acres"])} for r in top_recent.to_dicts()],
        },
        "missing_from_padus": {
            "orgs": missing.height,
            "of_orgs": org_holders.height,
            "acres": round(missing["acres"].sum()),
            "list": [{"node_id": r["node_id"], "name": names.get(r["node_id"]), "parcels": r["parcels"],
                      "acres": round(r["acres"])} for r in missing.head(15).to_dicts()],
        },
    }
    return nodes, summary
