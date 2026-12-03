"""County boundaries for the region (U.S. Census Bureau cartographic boundaries, public domain).

Bundled with the web app so the map still has a base when there is no network.
"""

from __future__ import annotations

import json

import geopandas as gpd
import pyogrio

from cnm.config import RAW, WEB_DATA, settings
from cnm.http import Fetcher

URL = "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip"
STATE_FIPS = {"ME": "23", "NH": "33", "VT": "50", "MA": "25", "CT": "09", "RI": "44", "NY": "36"}


def fetch(refresh: bool = False) -> int:
    cached = Fetcher("boundaries", min_interval=1.0).get(URL, name="cb_2024_us_county_500k", suffix=".zip",
                                                         refresh=refresh)
    fips = STATE_FIPS[settings().region.state]
    gdf = pyogrio.read_dataframe(f"/vsizip/{cached.path}", where=f"STATEFP = '{fips}'")
    gdf = gpd.GeoDataFrame(gdf, geometry="geometry").to_crs(26919)
    gdf["geometry"] = gdf.geometry.simplify(120)
    gdf = gdf.to_crs(4326)[["NAME", "geometry"]].rename(columns={"NAME": "name"})
    out = WEB_DATA / "counties.geojson"
    out.write_text(json.dumps(json.loads(gdf.to_json(drop_id=True)), separators=(",", ":")))
    return len(gdf)


__all__ = ["RAW", "fetch"]
