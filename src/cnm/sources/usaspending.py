"""Federal assistance awards and subawards from the USAspending.gov API (v2).

Prime awards: grants and cooperative agreements (types 02 to 05) from the
conservation sub-agencies in config/region.yml, to nonprofit and government
recipients located in the region or performing work there.
Subawards: the same filters with `subawards: true`, which yields chains such as
NOAA -> National Fish and Wildlife Foundation -> a local land trust.

Recipients are keyed by UEI; there is no EIN, so recipient name and address
are kept for entity resolution. Award descriptions are kept in the interim
tables only and are never published (link to the award page instead).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl

from cnm.config import INTERIM, settings
from cnm.http import Fetcher

API = "https://api.usaspending.gov/api/v2"
PRIME_PATH = INTERIM / "usa_prime.parquet"
SUB_PATH = INTERIM / "usa_sub.parquet"
RECIPIENTS_PATH = INTERIM / "usa_recipients.parquet"

PRIME_FIELDS = [
    "Award ID", "Recipient Name", "Recipient UEI", "recipient_id", "Award Amount",
    "Total Outlays", "Description", "Awarding Agency", "Awarding Sub Agency", "Start Date",
    "End Date", "Base Obligation Date", "Assistance Listings", "Place of Performance State Code",
    "Recipient Location", "generated_internal_id",
]
SUB_FIELDS = [
    "Sub-Award ID", "Sub-Award Type", "Sub-Awardee Name", "Sub-Recipient UEI", "Sub-Award Date",
    "Sub-Award Amount", "Awarding Agency", "Awarding Sub Agency", "Prime Award ID",
    "Prime Recipient Name", "prime_award_recipient_id", "Prime Award Recipient UEI",
    "Sub-Award Description", "Sub-Recipient Location", "Sub-Award Primary Place of Performance",
    "prime_award_generated_internal_id", "Assistance Listing",
]


def fiscal_year(d: str | None) -> int | None:
    if not d:
        return None
    y, m = int(d[:4]), int(d[5:7])
    return y + 1 if m >= 10 else y


def _agencies() -> list[dict[str, str]]:
    s = settings().usaspending
    return [{"type": "awarding", "tier": "subtier", "name": n} for n in s.subagencies] + [
        {"type": "awarding", "tier": "toptier", "name": n} for n in s.toptier_agencies
    ]


def _search(fetcher: Fetcher, body: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        data = fetcher.post_for_json(f"{API}/search/spending_by_award/", body | {"page": page})
        if "results" not in data:
            raise RuntimeError(f"USAspending error: {data}")
        rows.extend(data["results"])
        if not data.get("page_metadata", {}).get("hasNext"):
            return rows
        page += 1


def _fy_period(fy: int) -> list[dict[str, str]]:
    return [{"start_date": f"{fy - 1}-10-01", "end_date": f"{fy}-09-30"}]


def fetch_prime() -> pl.DataFrame:
    s = settings()
    st = s.region.state
    fetcher = Fetcher("usaspending/prime", min_interval=0.4)
    seen: dict[str, dict[str, Any]] = {}
    for fy in range(s.usaspending.fy_start, min(s.usaspending.fy_end, date.today().year + 1) + 1):
        for kind in ("nonprofit", "government"):
            for loc_key in ("recipient_locations", "place_of_performance_locations"):
                body = {
                    "filters": {
                        "award_type_codes": s.usaspending.award_type_codes,
                        "agencies": _agencies(),
                        "recipient_type_names": [kind],
                        loc_key: [{"country": "USA", "state": st}],
                        "time_period": _fy_period(fy),
                    },
                    "fields": PRIME_FIELDS,
                    "limit": 100,
                    "sort": "Award Amount",
                    "order": "desc",
                }
                for r in _search(fetcher, body):
                    key = r["generated_internal_id"]
                    if key not in seen:
                        seen[key] = _prime_row(r, kind)
        print(f"  FY{fy}: {len(seen):,} prime awards so far")
    df = pl.DataFrame(list(seen.values()), infer_schema_length=None)
    df.write_parquet(PRIME_PATH)
    return df


def _prime_row(r: dict[str, Any], kind: str) -> dict[str, Any]:
    loc = r.get("Recipient Location") or {}
    listings = r.get("Assistance Listings") or []
    first = listings[0] if listings else {}
    obligated = r.get("Base Obligation Date") or r.get("Start Date")
    return {
        "award_key": r["generated_internal_id"],
        "award_id": r.get("Award ID"),
        "recipient_name": r.get("Recipient Name"),
        "uei": r.get("Recipient UEI"),
        "recipient_id": r.get("recipient_id"),
        "recipient_kind": kind,
        "amount": r.get("Award Amount"),
        "outlays": r.get("Total Outlays"),
        "agency": r.get("Awarding Agency"),
        "subagency": r.get("Awarding Sub Agency"),
        "start_date": r.get("Start Date"),
        "end_date": r.get("End Date"),
        "obligation_date": obligated,
        "fy": fiscal_year(obligated),
        "aln": first.get("cfda_number"),
        "aln_title": first.get("cfda_program_title"),
        "pop_state": r.get("Place of Performance State Code"),
        "address": loc.get("address_line1"),
        "city": loc.get("city_name"),
        "state": loc.get("state_code"),
        "zip": loc.get("zip5"),
        "county": loc.get("county_name"),
        "description": r.get("Description"),
    }


def fetch_sub() -> pl.DataFrame:
    s = settings()
    st = s.region.state
    fetcher = Fetcher("usaspending/sub", min_interval=0.4)
    seen: dict[tuple[str, str, str], dict[str, Any]] = {}
    for fy in range(s.usaspending.fy_start, min(s.usaspending.fy_end, date.today().year + 1) + 1):
        for loc_key in ("recipient_locations", "place_of_performance_locations"):
            body = {
                "subawards": True,
                "filters": {
                    "award_type_codes": s.usaspending.award_type_codes,
                    "agencies": _agencies(),
                    loc_key: [{"country": "USA", "state": st}],
                    "time_period": _fy_period(fy),
                },
                "fields": SUB_FIELDS,
                "limit": 100,
                "sort": "Sub-Award Amount",
                "order": "desc",
            }
            for r in _search(fetcher, body):
                key = (str(r.get("Sub-Award ID")), str(r.get("Prime Award ID")), str(r.get("Sub-Award Date")))
                if key not in seen:
                    seen[key] = _sub_row(r)
        print(f"  FY{fy}: {len(seen):,} subawards so far")
    df = pl.DataFrame(list(seen.values()), infer_schema_length=None)
    df.write_parquet(SUB_PATH)
    return df


def _sub_row(r: dict[str, Any]) -> dict[str, Any]:
    loc = r.get("Sub-Recipient Location") or {}
    pop = r.get("Sub-Award Primary Place of Performance") or {}
    listing = r.get("Assistance Listing") or {}
    return {
        "sub_id": r.get("Sub-Award ID"),
        "sub_type": r.get("Sub-Award Type"),
        "sub_name": r.get("Sub-Awardee Name"),
        "sub_uei": r.get("Sub-Recipient UEI"),
        "sub_date": r.get("Sub-Award Date"),
        "fy": fiscal_year(r.get("Sub-Award Date")),
        "amount": r.get("Sub-Award Amount"),
        "agency": r.get("Awarding Agency"),
        "subagency": r.get("Awarding Sub Agency"),
        "prime_award_id": r.get("Prime Award ID"),
        "prime_key": r.get("prime_award_generated_internal_id"),
        "prime_name": r.get("Prime Recipient Name"),
        "prime_uei": r.get("Prime Award Recipient UEI"),
        "prime_recipient_id": r.get("prime_award_recipient_id"),
        "aln": listing.get("cfda_number"),
        "aln_title": listing.get("cfda_program_title"),
        "address": loc.get("address_line1"),
        "city": loc.get("city_name"),
        "state": loc.get("state_code"),
        "zip": loc.get("zip5"),
        "pop_state": pop.get("state_code"),
        "description": r.get("Sub-Award Description"),
    }


def fetch_prime_recipients(sub: pl.DataFrame) -> pl.DataFrame:
    """Addresses for subaward primes (needed to match out-of-state primes)."""
    fetcher = Fetcher("usaspending/recipient", min_interval=0.4)
    rows = []
    for rid in sub["prime_recipient_id"].drop_nulls().unique().to_list():
        data = fetcher.get_json(f"{API}/recipient/{rid}/")
        loc = data.get("location") or {}
        rows.append({
            "recipient_id": rid,
            "name": data.get("name"),
            "uei": data.get("uei"),
            "address": loc.get("address_line1"),
            "city": loc.get("city_name"),
            "state": loc.get("state_code"),
            "zip": loc.get("zip"),
        })
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(RECIPIENTS_PATH)
    return df
