"""Paged queries against public ArcGIS feature services, cached per page."""

from __future__ import annotations

import json
from typing import Any

import geopandas as gpd
import polars as pl

from cnm.http import Fetcher


def query_pages(
    fetcher: Fetcher,
    layer_url: str,
    where: str,
    out_fields: list[str],
    *,
    geometry: bool,
    page_size: int = 2000,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Return every page's JSON (GeoJSON when geometry=True) for a layer query."""
    pages = []
    offset = 0
    while True:
        params = {
            "where": where,
            "outFields": ",".join(out_fields),
            "returnGeometry": str(geometry).lower(),
            "orderByFields": "OBJECTID",
            "resultOffset": offset,
            "resultRecordCount": page_size,
            "f": "geojson" if geometry else "json",
        }
        if geometry:
            params |= {"outSR": 4326, "geometryPrecision": 6}
        data = fetcher.get_json(f"{layer_url}/query", params, refresh=refresh)
        if "error" in data:
            raise RuntimeError(f"ArcGIS error from {layer_url}: {data['error']}")
        features = data.get("features", [])
        pages.append(data)
        exceeded = data.get("exceededTransferLimit") or data.get("properties", {}).get(
            "exceededTransferLimit"
        )
        if not features or (len(features) < page_size and not exceeded):
            break
        offset += len(features)
    return pages


def to_geodataframe(pages: list[dict[str, Any]]) -> gpd.GeoDataFrame:
    features = [f for p in pages for f in p.get("features", [])]
    return gpd.GeoDataFrame.from_features({"type": "FeatureCollection", "features": features}, crs=4326)


def to_frame(pages: list[dict[str, Any]]) -> pl.DataFrame:
    rows = [f["attributes"] for p in pages for f in p.get("features", [])]
    return pl.DataFrame(rows, infer_schema_length=None)


def layer_info(fetcher: Fetcher, layer_url: str, refresh: bool = True) -> dict[str, Any]:
    info = fetcher.get_json(layer_url, {"f": "json"}, refresh=refresh)
    return info if isinstance(info, dict) else json.loads(info)
