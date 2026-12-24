"""How much of each Maine Conserved Lands parcel does PAD-US 4.1 cover? A spatial check.

The data-sharing view dates the PAD-US gap by acquisition year (parcels conserved after the 2021 snapshot
PAD-US used). This script measures it instead: for every parcel it intersects PAD-US fee, easement and
"other" protection polygons in an equal-area CRS (EPSG:5070) and reports the share of the parcel's area
that any PAD-US record covers. For parcels not fully covered it also reports the distance to the nearest
PAD-US polygon, since a near miss can be the same land drawn differently. Parcels are classed as covered
(share >= 0.9), partly covered (0.1 to 0.9) or missing (< 0.1); the thresholds absorb small boundary
differences between the two datasets.

Usage:
    python scripts/padus_overlay.py                          # statewide
    python scripts/padus_overlay.py --bbox -68.9 44.2 -68.2 44.6   # test area (lon/lat)

Writes outputs/me_padus_overlay.parquet (every parcel, no geometry) and
outputs/me_parcels_not_in_padus.gpkg (missing and partly covered parcels, with geometry), and prints a
short summary. PAD-US polygons are cached in data/interim/padus_me_polygons.parquet. With --web it also
writes web/public/data/padus_gap.json (totals, plus class and share for each parcel not fully covered) for
the map's "land PAD-US misses" outline.
"""

from __future__ import annotations

import argparse
import json

import geopandas as gpd
import pandas as pd
import shapely

from cnm.config import INTERIM, PROCESSED, ROOT, settings
from cnm.http import Fetcher
from cnm.sources import footprints
from cnm.sources.arcgis import query_pages, to_geodataframe

CRS = 5070  # CONUS Albers, equal area
COVERED, MISSING = 0.9, 0.1  # share of parcel area covered by PAD-US
# Protection records only. Designation, Proclamation and Marine are boundaries (a proclaimed national forest
# boundary covers private land inside it), so they would mark unprotected parcels as covered.
PADUS_CATEGORIES = ("Fee", "Easement", "Other")
PADUS_POLYS = INTERIM / "padus_me_polygons.parquet"
PADUS_FIELDS = ["OBJECTID", "Category", "Agg_Src", "Src_Date"]
OUT = ROOT / "outputs"
SQM_PER_ACRE = 4046.8564224


def padus_polygons(refresh: bool = False) -> gpd.GeoDataFrame:
    """Maine PAD-US 4.1 fee, easement and other protection polygons (cached)."""
    if PADUS_POLYS.exists() and not refresh:
        return gpd.read_parquet(PADUS_POLYS)
    s = settings()
    cats = ",".join(f"'{c}'" for c in PADUS_CATEGORIES)
    where = f"State_Nm='{s.region.state}' AND Category IN ({cats})"
    pages = query_pages(
        Fetcher("arcgis/padus", min_interval=0.5), s.arcgis.padus, where, PADUS_FIELDS, geometry=True, refresh=refresh
    )
    gdf = to_geodataframe(pages)
    gdf.to_parquet(PADUS_POLYS)
    return gdf


def prepare(gdf: gpd.GeoDataFrame, label: str) -> gpd.GeoDataFrame:
    """Reproject to the equal-area CRS and repair invalid geometries; report counts."""
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].to_crs(CRS)
    bad = ~gdf.geometry.is_valid
    # "structure" keeps only polygonal area, so a self-touching ring cannot turn into stray lines.
    fixed = shapely.make_valid(gdf.loc[bad, "geometry"].values, method="structure", keep_collapsed=False)
    gdf.loc[bad, "geometry"] = fixed
    print(f"{label}: {len(gdf):,} polygons in EPSG:{CRS}, {int(bad.sum())} repaired with make_valid")
    return gdf


def coverage(parcels: gpd.GeoDataFrame, padus: gpd.GeoDataFrame) -> pd.DataFrame:
    """Covered area per parcel (overlapping PAD-US records are unioned first, so nothing counts twice)."""
    pairs = gpd.sjoin(parcels[["pid", "geometry"]], padus[["Agg_Src", "geometry"]], predicate="intersects")
    print(f"candidate parcel/PAD-US pairs: {len(pairs):,} across {pairs['pid'].nunique():,} parcels")
    other = padus.geometry.values[pairs["index_right"].to_numpy()]
    pieces = shapely.intersection(pairs.geometry.values, other)
    pairs = pairs.assign(piece=pieces, piece_m2=shapely.area(pieces))
    covered = pairs.groupby("pid")["piece"].agg(lambda g: shapely.union_all(g.to_numpy()).area)
    # The PAD-US source that covers the most of each parcel (which aggregator carried it in).
    top = pairs.sort_values("piece_m2", ascending=False).drop_duplicates("pid").set_index("pid")["Agg_Src"]
    return pd.DataFrame({"covered_m2": covered, "main_padus_source": top})


def holder_names(parcels: gpd.GeoDataFrame) -> pd.DataFrame:
    """Holder names for parcels whose holders resolved to organizations or agencies in the network.

    Names come from the network's nodes, never from the raw holder fields, so no individual's name
    can reach the output.
    """
    fp = pd.read_parquet(PROCESSED / "footprints.parquet", columns=["mcl_objectid", "h1", "h2"])
    names = pd.read_parquet(PROCESSED / "nodes.parquet", columns=["node_id", "name"]).set_index("node_id")["name"]
    fp = fp.assign(holder1=fp["h1"].map(names), holder2=fp["h2"].map(names))
    return fp.rename(columns={"mcl_objectid": "OBJECTID"})[["OBJECTID", "holder1", "holder2"]]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("MINX", "MINY", "MAXX", "MAXY"))
    ap.add_argument("--refresh", action="store_true", help="download PAD-US polygons again")
    ap.add_argument("--web", action="store_true", help="also write web/public/data/padus_gap.json")
    args = ap.parse_args()

    parcels = gpd.read_parquet(footprints.MCL_PATH)
    padus = padus_polygons(args.refresh)
    if args.bbox:
        parcels = parcels.cx[args.bbox[0] : args.bbox[2], args.bbox[1] : args.bbox[3]]
        padus = padus.cx[args.bbox[0] : args.bbox[2], args.bbox[1] : args.bbox[3]]
    print(f"input CRS: parcels EPSG:{parcels.crs.to_epsg()}, PAD-US EPSG:{padus.crs.to_epsg()}")
    parcels = prepare(parcels, "Maine Conserved Lands").reset_index(drop=True)
    padus = prepare(padus, "PAD-US 4.1 fee + easement + other").reset_index(drop=True)
    parcels["pid"] = parcels.index

    cov = coverage(parcels, padus)
    res = parcels.join(cov, on="pid")
    res["area_m2"] = res.geometry.area
    res["covered_m2"] = res["covered_m2"].fillna(0.0)
    res["padus_share"] = (res["covered_m2"] / res["area_m2"]).clip(upper=1.0).round(3)
    res["padus_class"] = pd.cut(
        res["padus_share"], [-1, MISSING, COVERED, 2], right=False, labels=["missing", "partly covered", "covered"]
    ).astype(str)
    res["acres"] = (res["area_m2"] / SQM_PER_ACRE).round(2)
    res["acres_not_in_padus"] = ((res["area_m2"] - res["covered_m2"]).clip(lower=0) / SQM_PER_ACRE).round(2)
    res = res.merge(holder_names(res), on="OBJECTID", how="left")
    snapshot = 2021
    res["after_snapshot"] = (res["acq_year"] > snapshot).fillna(False).astype(bool)

    print(f"\nparcels: {len(res):,}; by class (parcels, acres, acres not in PAD-US):")
    print(
        res.groupby("padus_class")[["acres", "acres_not_in_padus"]]
        .agg(["count", "sum"])
        .iloc[:, [0, 1, 3]]
        .round(0)
        .to_string()
    )
    when = res["after_snapshot"].map({True: f"after {snapshot}", False: "earlier or unknown"})
    print(f"\nacquired after the {snapshot} snapshot vs class (parcels / acres not in PAD-US):")
    print(pd.crosstab(when, res["padus_class"]).to_string())
    print(pd.crosstab(when, res["padus_class"], values=res["acres_not_in_padus"], aggfunc="sum").round(0).to_string())
    top = res.melt(id_vars=["acres_not_in_padus"], value_vars=["holder1", "holder2"], value_name="holder")
    top = top.dropna(subset=["holder"]).groupby("holder")["acres_not_in_padus"].sum().nlargest(6).round(0)
    print("\nholders with the most acres not in PAD-US (co-held acres count for each holder):")
    print(top.to_string())
    print(f"\nacres not in PAD-US: {res['acres_not_in_padus'].sum():,.0f} of {res['acres'].sum():,.0f}")
    for lo, hi in ((0.05, 0.95), (0.2, 0.8)):
        print(f"thresholds {lo}/{hi}: missing {int((res['padus_share'] < lo).sum()):,}, "
              f"covered {int((res['padus_share'] >= hi).sum()):,}")

    # Distance from each parcel that is not fully covered to the nearest PAD-US polygon.
    gap = res[res["padus_class"] != "covered"]
    near = gpd.sjoin_nearest(gap[["pid", "geometry"]], padus[["geometry"]], distance_col="d")
    res["nearest_padus_m"] = res["pid"].map(near.groupby("pid")["d"].min()).round(0)
    missing = res[res["padus_class"] == "missing"]
    bands = pd.cut(missing["nearest_padus_m"], [-1, 0, 50, 500, float("inf")],
                   labels=["touching", "1-50 m", "50-500 m", "over 500 m"])
    print("missing parcels by distance to nearest PAD-US polygon:", bands.value_counts().sort_index().to_dict())

    OUT.mkdir(exist_ok=True)
    keep = [
        "OBJECTID",
        "CL_UNIQUEID",
        "holder1",
        "holder2",
        "CONS1_TYPE",
        "CONS2_TYPE",
        "DESIGNATION",
        "acq_year",
        "acres",
        "padus_share",
        "acres_not_in_padus",
        "padus_class",
        "main_padus_source",
        "nearest_padus_m",
    ]
    tag = "_bbox" if args.bbox else ""
    table = OUT / f"me_padus_overlay{tag}.parquet"
    pd.DataFrame(res[keep]).to_parquet(table)
    gaps = res[res["padus_class"] != "covered"][[*keep, "geometry"]].to_crs(4326)
    gpkg = OUT / f"me_parcels_not_in_padus{tag}.gpkg"
    gaps.to_file(gpkg, layer="not_in_padus", driver="GPKG")
    print(f"\nwrote {table}\nwrote {gpkg} ({len(gaps):,} parcels)")
    if args.web and not args.bbox:
        write_web(res, snapshot)


def write_web(res: pd.DataFrame, snapshot: int) -> None:
    """Small JSON for the web map: statewide totals and, per parcel not fully covered, its class and share."""
    by = res.groupby("padus_class")
    after = res[res["after_snapshot"]]
    gap = res[res["padus_class"] != "covered"]
    out = {
        "padus_release": "PAD-US 4.1 (2025-03-31)",
        "thresholds": {"missing_below": MISSING, "covered_from": COVERED},
        "snapshot_year": snapshot,
        "parcels": len(res),
        "by_class": {k: {"parcels": len(g), "acres_outside": round(float(g["acres_not_in_padus"].sum()))}
                     for k, g in by},
        "after_snapshot": {"parcels": len(after), "covered": int((after["padus_class"] == "covered").sum())},
        "earlier_acres_outside": round(float(gap.loc[~gap["after_snapshot"], "acres_not_in_padus"].sum())),
        # OBJECTID -> ["m" missing | "p" partly covered, share of the parcel PAD-US covers]
        "gap": {str(int(r.OBJECTID)): ["m" if r.padus_class == "missing" else "p", float(r.padus_share)]
                for r in gap.itertuples()},
    }
    path = ROOT / "web" / "public" / "data" / "padus_gap.json"
    path.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {path} ({path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
