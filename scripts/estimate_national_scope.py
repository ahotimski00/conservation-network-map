"""Estimate the size of a national build from cached files plus a few count-only queries.

Offline part (uses files the Maine build already cached):
- IRS BMF (national): core conservation 501(c)(3)s and funders per state.
- IRS 990 indexes (national, 2020 to 2026): filings those organizations would need,
  and their compressed size, measured from the zip central directories already cached.

Online part (count-only requests, no records downloaded; skip with --offline):
- USAspending: number of prime awards and subawards from the same agencies, national vs Maine.
- PAD-US 4.1 feature service: Fee and Easement record counts, national vs Maine.

Prints a compact summary and writes outputs/national_scope_estimates.json.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from cnm.config import settings
from cnm.sources import bmf, irs990
from cnm.sources.irs_pipeline import TARGETS_PATH, curated_funders

OUT = Path(__file__).resolve().parents[1] / "outputs" / "national_scope_estimates.json"
USA_API = "https://api.usaspending.gov/api/v2/search/spending_by_award_count/"


def national_targets(b: pl.DataFrame) -> pl.DataFrame:
    """Same target rules as irs_pipeline.targets(), with the state filter removed."""
    s = settings().irs
    core_pat = "^(" + "|".join(s.core_ntee_prefixes) + ")"
    fund_pat = "^(" + "|".join(s.regional_funder_ntee_prefixes) + ")"
    c3 = b.filter(pl.col("subsection") == "03")
    parts = [
        c3.filter(pl.col("ntee").str.contains(core_pat)).select("ein", "state").with_columns(reason=pl.lit("core")),
        c3.filter(pl.col("ntee").str.contains(fund_pat) & (pl.col("revenue_amt").fill_null(0) > 250_000))
        .select("ein", "state").with_columns(reason=pl.lit("public_foundation")),
        b.filter(pl.col("foundation").is_in(["03", "04"]) & (pl.col("asset_amt").fill_null(0) >= 10_000_000))
        .select("ein", "state").with_columns(reason=pl.lit("private_foundation_10m")),
        pl.DataFrame({"ein": [f["ein"] for f in curated_funders()]})
        .join(b.select("ein", "state"), on="ein", how="left").with_columns(reason=pl.lit("curated_funder")),
    ]
    return pl.concat(parts).unique(subset="ein", keep="first")


def filing_sizes(wanted: pl.DataFrame) -> pl.DataFrame:
    """Compressed and uncompressed bytes per filing, for filings found in cached central directories."""
    files = sorted(irs990.CD_DIR.glob("*.parquet"))
    if not files:
        return pl.DataFrame()
    cd = pl.concat([pl.read_parquet(f, columns=["name", "compress_size", "file_size"]) for f in files])
    cd = cd.with_columns(object_id=pl.col("name").str.extract(r"(\d{18})", 1)).unique(subset="object_id")
    return wanted.join(cd.select("object_id", "compress_size", "file_size"), on="object_id", how="inner")


def usaspending_counts(state: str | None) -> dict[str, Any]:
    s = settings()
    agencies = [{"type": "awarding", "tier": "subtier", "name": n} for n in s.usaspending.subagencies] + [
        {"type": "awarding", "tier": "toptier", "name": n} for n in s.usaspending.toptier_agencies
    ]
    filters: dict[str, Any] = {
        "award_type_codes": s.usaspending.award_type_codes,
        "agencies": agencies,
        "recipient_type_names": ["nonprofit", "government"],
        "time_period": [{"start_date": f"{s.usaspending.fy_start - 1}-10-01",
                         "end_date": f"{s.usaspending.fy_end}-09-30"}],
    }
    if state:
        filters["place_of_performance_locations"] = [{"country": "USA", "state": state}]
    out: dict[str, Any] = {}
    with httpx.Client(timeout=120) as c:
        for sub in (False, True):
            r = c.post(USA_API, json={"filters": filters, "subawards": sub})
            r.raise_for_status()
            out["subawards" if sub else "prime"] = r.json().get("results")
    return out


def padus_count(where: str) -> int:
    url = settings().arcgis.padus.rstrip("/") + "/query"
    r = httpx.get(url, params={"where": where, "returnCountOnly": "true", "f": "json"}, timeout=120)
    r.raise_for_status()
    return int(r.json()["count"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--offline", action="store_true", help="skip the count-only web queries")
    args = ap.parse_args()
    res: dict[str, Any] = {}

    b = bmf.load()
    t = national_targets(b)
    per_state = t.filter(pl.col("reason") == "core").group_by("state").len().sort("len", descending=True)
    res["bmf_rows"] = b.height
    res["targets_by_reason"] = dict(t.group_by("reason").len().iter_rows())
    res["core_per_state_top10"] = per_state.head(10).rows()
    res["core_per_state_median"] = float(per_state["len"].median() or 0)
    res["core_maine"] = int(per_state.filter(pl.col("state") == "ME")["len"].sum())
    print(f"BMF rows (national): {b.height:,}")
    print(f"National targets: {t.height:,} EINs {res['targets_by_reason']}")
    print(f"Core orgs per state: median {res['core_per_state_median']:.0f}, ME {res['core_maine']}, "
          f"top 10 {per_state.head(10).rows()}")

    index = pl.read_parquet(irs990.FILINGS_INDEX)
    years = sorted(index["index_year"].unique().to_list())
    wanted = irs990.latest_per_period(index, t["ein"].to_list())
    by_type = dict(wanted.group_by("return_type").len().iter_rows())
    res["index_years"] = years
    res["national_filings"] = wanted.height
    res["national_filings_by_type"] = by_type
    res["national_filers"] = wanted["ein"].n_unique()
    print(f"IRS index years {years[0]}-{years[-1]}: {wanted.height:,} filings from "
          f"{res['national_filers']:,} EINs {by_type}")

    sized = filing_sizes(wanted)
    if sized.height:
        stats = sized.group_by("return_type").agg(
            n=pl.len(), mean_zip=pl.col("compress_size").mean(), mean_xml=pl.col("file_size").mean()
        )
        mean = {r["return_type"]: (r["mean_zip"], r["mean_xml"]) for r in stats.iter_rows(named=True)}
        overall = (sized["compress_size"].mean(), sized["file_size"].mean())
        gb_zip = sum(n * mean.get(rt, overall)[0] for rt, n in by_type.items()) / 1e9
        gb_xml = sum(n * mean.get(rt, overall)[1] for rt, n in by_type.items()) / 1e9
        res["filings_sized_from_cache"] = sized.height
        res["est_transfer_gb"] = round(gb_zip, 2)
        res["est_xml_on_disk_gb"] = round(gb_xml, 2)
        print(f"Sized {sized.height:,} of them from cached zip directories; estimated transfer "
              f"{gb_zip:.1f} GB compressed, {gb_xml:.1f} GB as XML on disk")
    if TARGETS_PATH.exists():
        me = irs990.latest_per_period(index, pl.read_parquet(TARGETS_PATH)["ein"].to_list())
        res["maine_build_filings"] = me.height
        print(f"Maine build for comparison: {me.height:,} filings")

    if not args.offline:
        res["usaspending_national"] = usaspending_counts(None)
        res["usaspending_maine_pop"] = usaspending_counts("ME")
        print(f"USAspending awards, national: {res['usaspending_national']}")
        print(f"USAspending awards, Maine place of performance: {res['usaspending_maine_pop']}")
        fe = "Category IN ('Fee','Easement')"
        res["padus_fee_easement_national"] = padus_count(fe)
        res["padus_fee_easement_maine"] = padus_count(f"State_Nm='ME' AND {fe}")
        res["padus_ngo_national"] = padus_count(f"{fe} AND (Own_Type='NGO' OR EHoldTyp='NGO' OR EHoldTyp='JNT')")
        print(f"PAD-US Fee+Easement records: national {res['padus_fee_easement_national']:,}, "
              f"ME {res['padus_fee_easement_maine']:,}; NGO-owned or NGO/joint-held "
              f"{res['padus_ngo_national']:,}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=str))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
