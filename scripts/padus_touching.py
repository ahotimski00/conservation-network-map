"""Look closer at Maine Conserved Lands parcels that PAD-US misses but that touch PAD-US land.

Reads the gap file from scripts/padus_overlay.py (missing parcels at 0 m from PAD-US) and, for each one, finds
the PAD-US 4.1 protection polygons it touches. It reports:

- contact_share: share of the parcel's boundary that runs along those PAD-US polygons (within 1 m)
- same_holder: whether a holder of the parcel is also named in a touching PAD-US record (owner, manager or
  easement holder), using the pipeline's existing PAD-US name matches (exact and auto bands only)
- group: "same holder" (likely an addition to protected land already in PAD-US), "enclosed" (half or more of
  the boundary along PAD-US, other holder) or "neighbor" (the rest)

Writes outputs/me_padus_touching.gpkg with layers `parcels` and `padus_neighbors` (PAD-US type codes only,
no owner or manager names) and prints a short summary.
"""

from __future__ import annotations

import argparse

import geopandas as gpd
import pandas as pd
import polars as pl
import shapely
from padus_overlay import OUT, padus_polygons, prepare

from cnm.config import PROCESSED
from cnm.er.pipeline import MENTIONS_PATH
from cnm.sources import footprints

GAPS = OUT / "me_parcels_not_in_padus.gpkg"
TOUCH_M = 1.0  # boundary within this distance of PAD-US counts as shared
ENCLOSED = 0.5  # contact share at or above this, with no shared holder, is "enclosed"
NEIGHBOR_FIELDS = ["OBJECTID", "Category", "Own_Type", "Mang_Type", "GAP_Sts", "Date_Est", "Agg_Src"]


def padus_holders() -> pd.Series:
    """PAD-US record OBJECTID -> set of network node ids named in it (owner, manager or easement holder)."""
    m = pl.read_parquet(MENTIONS_PATH).filter(
        (pl.col("source") == "padus") & pl.col("band").is_in(["exact", "auto"]) & pl.col("node_id").is_not_null()
    )
    m = m.select(pl.col("record_id").cast(pl.Int64).alias("OBJECTID"), "node_id").to_pandas()
    return m.groupby("OBJECTID")["node_id"].agg(set)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("MINX", "MINY", "MAXX", "MAXY"))
    args = ap.parse_args()

    gaps = gpd.read_file(GAPS, layer="not_in_padus")
    touch = gaps[(gaps["padus_class"] == "missing") & (gaps["nearest_padus_m"] == 0)].copy()
    if args.bbox:
        touch = touch.cx[args.bbox[0] : args.bbox[2], args.bbox[1] : args.bbox[3]]
    print(f"touching missing parcels: {len(touch):,} ({touch['acres'].sum():,.0f} acres)")
    touch = prepare(touch, "parcels")
    padus = prepare(padus_polygons(), "PAD-US")

    # PAD-US polygons within TOUCH_M of each parcel.
    pairs = gpd.sjoin(
        touch[["OBJECTID", "geometry"]].assign(geometry=touch.buffer(TOUCH_M)),
        padus[["OBJECTID", "geometry"]],
        predicate="intersects",
        lsuffix="mcl",
        rsuffix="padus",
    )
    print(f"parcel/PAD-US neighbor pairs: {len(pairs):,}; parcels with a neighbor: {pairs['OBJECTID_mcl'].nunique():,}")

    # Shared boundary: the parcel outline inside a 1 m buffer of its PAD-US neighbors.
    nb = padus.set_index("OBJECTID").geometry
    near = pairs.groupby("OBJECTID_mcl")["OBJECTID_padus"].agg(
        lambda ids: shapely.union_all(nb.loc[ids].values).buffer(TOUCH_M)
    )
    geom = touch.set_index("OBJECTID").geometry
    edge = geom.loc[near.index].boundary
    shared = shapely.length(shapely.intersection(edge.values, near.values)) / edge.length.values
    touch["contact_share"] = (
        touch["OBJECTID"]
        .map(pd.Series(shared, index=near.index))
        .fillna(0)
        .clip(upper=1)
        .round(3)
    )

    # Same holder: the parcel's holders (network node ids) also named in a touching PAD-US record.
    fp = pd.read_parquet(PROCESSED / "footprints.parquet", columns=["mcl_objectid", "h1", "h2"])
    mine = fp.set_index("mcl_objectid")[["h1", "h2"]].apply(lambda r: {h for h in r if isinstance(h, str)}, axis=1)
    named = padus_holders()
    print(
        f"PAD-US neighbors with a matched holder name: {pairs['OBJECTID_padus'].isin(named.index).sum():,}"
        f" of {len(pairs):,}"
    )
    pairs["shared"] = [
        bool(mine.get(a, set()) & named.get(b, set()))
        for a, b in zip(pairs["OBJECTID_mcl"], pairs["OBJECTID_padus"], strict=True)
    ]
    touch["same_holder"] = touch["OBJECTID"].map(pairs.groupby("OBJECTID_mcl")["shared"].any()).fillna(False)

    attrs = pd.read_parquet(footprints.PADUS_PATH, columns=NEIGHBOR_FIELDS)
    cat = pairs.merge(attrs[["OBJECTID", "Category"]], left_on="OBJECTID_padus", right_on="OBJECTID", how="left")
    touch["neighbor_category"] = touch["OBJECTID"].map(
        cat.groupby("OBJECTID_mcl")["Category"].agg(lambda c: "/".join(sorted(set(c.dropna()))) or "Other")
    )
    touch["group"] = "neighbor"
    touch.loc[touch["contact_share"] >= ENCLOSED, "group"] = "enclosed"
    touch.loc[touch["same_holder"], "group"] = "same holder"
    touch["since_2022"] = (touch["acq_year"] > 2021).fillna(False).astype(bool)
    touch["overlap"] = touch["padus_share"] > 0

    print("\nparcels by group and acquisition (True = conserved since 2022):")
    print(pd.crosstab(touch["group"], touch["since_2022"], margins=True).to_string())
    print("\nacres by group:", touch.groupby("group")["acres"].sum().round(0).astype(int).to_dict())
    print("small overlap (0 < PAD-US share < 0.1) vs edge only:", touch["overlap"].value_counts().to_dict())
    print("contact share quartiles:", touch["contact_share"].quantile([0.25, 0.5, 0.75]).round(2).tolist())
    print("parcel interest x neighbor category (same holder only):")
    sh = touch[touch["same_holder"]]
    print(pd.crosstab(sh["CONS1_TYPE"], sh["neighbor_category"]).to_string())
    print("\ntop holders by group (parcels):")
    for g, d in touch.groupby("group"):
        print(f"  {g}: {d['holder1'].fillna(d['holder2']).value_counts().head(4).to_dict()}")

    suffix = "_bbox" if args.bbox else ""
    path = OUT / f"me_padus_touching{suffix}.gpkg"
    touch.to_crs(4326).to_file(path, layer="parcels", driver="GPKG")
    neighbors = padus[padus["OBJECTID"].isin(pairs["OBJECTID_padus"])][["OBJECTID", "geometry"]].merge(
        attrs, on="OBJECTID", how="left"
    )
    neighbors.to_crs(4326).to_file(path, layer="padus_neighbors", driver="GPKG")
    print(f"\nwrote {path} (parcels: {len(touch):,}, padus_neighbors: {len(neighbors):,})")


if __name__ == "__main__":
    main()
