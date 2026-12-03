"""Where organizations work: Maine Conserved Lands (primary) and PAD-US 4.1.

Maine Conserved Lands gives parcel polygons with up to two holders per parcel
(HOLD1/HOLD2), the kind of interest each holds and the acquisition year.
PAD-US gives a national cross-check: holder text (co-holders concatenated in
EsmtHldr), joint-holder flags and the aggregation source of every record.

Parcel name, project name, editor, notes and tax-map fields are never kept:
they can identify private landowners.
"""

from __future__ import annotations

from datetime import UTC, datetime

import geopandas as gpd
import polars as pl

from cnm.config import INTERIM, settings
from cnm.http import Fetcher
from cnm.sources.arcgis import layer_info, query_pages, to_frame, to_geodataframe

MCL_PATH = INTERIM / "mcl_parcels.parquet"
PADUS_PATH = INTERIM / "padus_me.parquet"
META_PATH = INTERIM / "footprints_meta.json"

MCL_FIELDS = [
    "OBJECTID", "CL_UNIQUEID", "HOLD1_NAME", "HOLD1_TYPE", "CONS1_TYPE",
    "HOLD2_NAME", "HOLD2_TYPE", "CONS2_TYPE", "DESIGNATION", "ACQ_YEAR",
    "RPT_AC", "CALC_AC", "GAP_STATUS", "PUB_ACCESS", "LMF_ID", "ECO_RESERVE",
]
PADUS_FIELDS = [
    "OBJECTID", "Category", "Own_Type", "Loc_Own", "Mang_Type", "Loc_Mang",
    "EsmtHldr", "EHoldTyp", "Agg_Src", "Src_Date", "GIS_Acres", "GAP_Sts",
    "Pub_Access", "Date_Est", "Des_Tp",
]


def fetch_mcl(refresh: bool = False) -> gpd.GeoDataFrame:
    url = settings().arcgis.maine_conserved_lands
    fetcher = Fetcher("arcgis/mcl", min_interval=0.5)
    pages = query_pages(fetcher, url, "1=1", MCL_FIELDS, geometry=True, refresh=refresh)
    gdf = to_geodataframe(pages)
    for col in ("HOLD1_NAME", "HOLD2_NAME", "HOLD1_TYPE", "HOLD2_TYPE", "CONS1_TYPE", "CONS2_TYPE"):
        gdf[col] = gdf[col].astype("string").str.strip().replace({"": None})
    gdf["acq_year"] = gdf["ACQ_YEAR"].astype("string").str.extract(r"(\d{4})", expand=False).astype("Int64")
    # Areas computed in UTM 19N so every parcel has acres, even where RPT_AC is blank.
    gdf["gis_acres"] = gdf.to_crs(26919).area / 4046.8564224
    info = layer_info(fetcher, url)
    edited = info.get("editingInfo", {}).get("lastEditDate")
    _write_meta(
        "maine_conserved_lands",
        url,
        datetime.fromtimestamp(edited / 1000, UTC).date().isoformat() if edited else None,
        len(gdf),
    )
    gdf.to_parquet(MCL_PATH)
    return gdf


def fetch_padus(refresh: bool = False) -> pl.DataFrame:
    s = settings()
    fetcher = Fetcher("arcgis/padus", min_interval=0.5)
    where = f"State_Nm='{s.region.state}' AND Category IN ('Fee','Easement')"
    pages = query_pages(fetcher, s.arcgis.padus, where, PADUS_FIELDS, geometry=False, refresh=refresh)
    df = to_frame(pages)
    df.write_parquet(PADUS_PATH)
    _write_meta("padus", s.arcgis.padus, "2025-03-31", df.height)
    return df


def _write_meta(key: str, url: str, as_of: str | None, n: int) -> None:
    import json

    meta = json.loads(META_PATH.read_text()) if META_PATH.exists() else {}
    meta[key] = {
        "url": url,
        "as_of": as_of,
        "records": n,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    META_PATH.write_text(json.dumps(meta, indent=1))
