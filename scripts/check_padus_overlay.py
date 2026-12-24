"""Spot-check the PAD-US overlay against the live PAD-US service.

For a random sample of parcels the overlay classed as missing (or another class with --cls), ask the PAD-US feature service directly
which records (any category) contain a point inside the parcel. A protection record (Fee, Easement,
Other) there would contradict the overlay; boundary records (Designation, Proclamation) are expected
and listed separately.

Usage: python scripts/check_padus_overlay.py [--n 40] [--seed 7] [--cls missing|covered]
Reads outputs/me_padus_overlay.parquet and data/interim/mcl_parcels.parquet.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter

import geopandas as gpd
import httpx
import pandas as pd

from cnm.config import ROOT, settings
from cnm.sources import footprints

PROTECTION = {"Fee", "Easement", "Other"}


def categories_at(url: str, x: float, y: float) -> list[str]:
    """PAD-US categories of the records containing a lon/lat point."""
    r = httpx.get(
        f"{url}/query",
        timeout=60,
        params={
            "geometry": json.dumps({"x": x, "y": y, "spatialReference": {"wkid": 4326}}),
            "geometryType": "esriGeometryPoint",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "Category",
            "returnGeometry": "false",
            "f": "json",
        },
    )
    r.raise_for_status()
    return [f["attributes"]["Category"] for f in r.json()["features"]]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--cls", default="missing", help="overlay class to sample (\"covered\" checks the method)")
    args = ap.parse_args()

    res = pd.read_parquet(ROOT / "outputs" / "me_padus_overlay.parquet")
    sample = res[res["padus_class"] == args.cls].sample(args.n, random_state=args.seed)
    parcels = gpd.read_parquet(footprints.MCL_PATH).set_index("OBJECTID")
    pts = parcels.loc[sample["OBJECTID"]].geometry.representative_point()  # always inside the polygon
    url = settings().arcgis.padus
    hits, boundary = [], Counter()
    for oid, pt in pts.items():
        cats = categories_at(url, pt.x, pt.y)
        boundary.update(c for c in cats if c not in PROTECTION)
        if PROTECTION & set(cats):
            hits.append((oid, sorted(set(cats))))
    print(f"sampled {args.n} '{args.cls}' parcels; PAD-US protection record at an interior point: {len(hits)}")
    print(f"boundary records seen (not counted as coverage): {dict(boundary)}")
    for oid, cats in hits[:10]:
        print(f"  OBJECTID {oid}: {cats}")


if __name__ == "__main__":
    main()
