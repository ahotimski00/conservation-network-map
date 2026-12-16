"""Run entity resolution over every source and write the mention table.

A "mention" is one appearance of an organization name in one source record
(a grant recipient, a parcel holder, an award recipient, a directory entry).
Every mention gets a node id (or none), the method and band of the match, and
its score. Downstream code joins records to nodes through this table only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import polars as pl

from cnm.config import INTERIM, REVIEW, load_yaml, settings
from cnm.er.index import OrgIndex, build_norm_table
from cnm.er.resolve import AgencyTable, Resolution, Resolver
from cnm.sources import bmf, directories, footprints, irs_pipeline, usaspending

MENTIONS_PATH = INTERIM / "mentions.parquet"
UNCERTAIN_PATH = REVIEW / "uncertain_matches.csv"
NORM_CACHE = INTERIM / "bmf_norm.parquet"

PUBLIC_TYPES_MCL = {"State", "Federal", "Municipal"}
PUBLIC_TYPES_PADUS = {"FED", "STAT", "LOC", "DIST", "TRIB"}


@dataclass
class Mention:
    source: str
    record_id: str
    role: str
    raw: str
    ein: str | None = None
    state: str | None = None
    city: str | None = None
    zip_code: str | None = None
    state_is_hint: bool = True
    public_body: bool | None = None


def split_holders(raw: str) -> list[str]:
    """Split a multi-holder string on ';' or ', ' without breaking 'X, Inc.'."""
    parts = [p.strip() for p in re.split(r";|,\s+", raw) if p.strip()]
    merged: list[str] = []
    for p in parts:
        if merged and re.fullmatch(r"(?i)(inc|incorporated|llc|ltd|corp|the)\.?", p):
            merged[-1] = f"{merged[-1]}, {p}"
        else:
            merged.append(p)
    return merged


def _mentions() -> Iterator[Mention]:
    st = settings().region.state
    # IRS: grantors and related orgs carry EINs; recipients usually do.
    if irs_pipeline.GRANTS_PATH.exists():
        regional = set(bmf.load().filter(pl.col("state") == st)["ein"].to_list())
        for i, g in enumerate(pl.read_parquet(irs_pipeline.GRANTS_PATH).iter_rows(named=True)):
            # Keep grants into the region, and in-region grantors' grants to EIN-identified orgs elsewhere.
            in_region = g["state"] == st or (g["grantor_ein"] in regional and g["recipient_ein"])
            if not in_region:
                continue
            rid = f"{g['object_id']}:{i}"
            yield Mention("irs_grant", rid, "grantor", g["grantor_ein"], ein=g["grantor_ein"])
            yield Mention("irs_grant", rid, "recipient", g["recipient_name"], ein=g["recipient_ein"],
                          state=g["state"], city=g["city"], zip_code=g["zip"], state_is_hint=False)
    if irs_pipeline.RELATED_PATH.exists():
        for i, r in enumerate(pl.read_parquet(irs_pipeline.RELATED_PATH).iter_rows(named=True)):
            rid = f"{r['object_id']}:{i}"
            yield Mention("irs_related", rid, "filer", r["filer_ein"], ein=r["filer_ein"])
            yield Mention("irs_related", rid, "related", r["related_name"], ein=r["related_ein"])
    # Maine Conserved Lands: two holder slots per parcel.
    if footprints.MCL_PATH.exists():
        mcl = pl.read_parquet(footprints.MCL_PATH, columns=["OBJECTID", "HOLD1_NAME", "HOLD1_TYPE",
                                                             "HOLD2_NAME", "HOLD2_TYPE"])
        for row in mcl.iter_rows(named=True):
            for slot in (1, 2):
                name = row[f"HOLD{slot}_NAME"]
                if name is None or not str(name).strip():
                    continue
                htype = row[f"HOLD{slot}_TYPE"]
                public = True if htype in PUBLIC_TYPES_MCL else (False if htype == "Private" else None)
                yield Mention("mcl", str(row["OBJECTID"]), f"holder{slot}", str(name), state=st,
                              public_body=public)
    # PAD-US: easement holders (may list several) and NGO fee owners/managers.
    if footprints.PADUS_PATH.exists():
        for r in pl.read_parquet(footprints.PADUS_PATH).iter_rows(named=True):
            rid = str(r["OBJECTID"])
            holder, htype = r.get("EsmtHldr"), r.get("EHoldTyp")
            if r["Category"] == "Easement" and holder and htype != "PVT":
                public = True if htype in PUBLIC_TYPES_PADUS else None
                yield Mention("padus", rid, "holder", holder, state=st, public_body=public)
            if r["Category"] == "Fee" and r.get("Own_Type") == "NGO" and r.get("Loc_Own"):
                yield Mention("padus", rid, "owner", r["Loc_Own"], state=st, public_body=False)
            if r.get("Mang_Type") == "NGO" and r.get("Loc_Mang") and r.get("Loc_Mang") != r.get("Loc_Own"):
                yield Mention("padus", rid, "manager", r["Loc_Mang"], state=st, public_body=False)
    # USAspending.
    if usaspending.PRIME_PATH.exists():
        for r in pl.read_parquet(usaspending.PRIME_PATH).iter_rows(named=True):
            yield Mention("usa_prime", r["award_key"], "recipient", r["recipient_name"], state=r["state"],
                          city=r["city"], zip_code=r["zip"], state_is_hint=False,
                          public_body=r["recipient_kind"] == "government")
    if usaspending.SUB_PATH.exists():
        primes = (
            pl.read_parquet(usaspending.RECIPIENTS_PATH)
            if usaspending.RECIPIENTS_PATH.exists() else pl.DataFrame({"recipient_id": []})
        )
        addr = {r["recipient_id"]: r for r in primes.iter_rows(named=True)}
        for i, r in enumerate(pl.read_parquet(usaspending.SUB_PATH).iter_rows(named=True)):
            rid = f"{r['prime_award_id']}:{r['sub_id']}:{i}"
            yield Mention("usa_sub", rid, "subrecipient", r["sub_name"], state=r["state"], city=r["city"],
                          zip_code=r["zip"], state_is_hint=False)
            p = addr.get(r["prime_recipient_id"], {})
            yield Mention("usa_sub", rid, "prime", r["prime_name"], state=p.get("state"), city=p.get("city"),
                          zip_code=(p.get("zip") or "")[:5] or None, state_is_hint=p.get("state") is None)
    # Directories.
    if directories.MLTN_PATH.exists():
        for i, r in enumerate(pl.read_parquet(directories.MLTN_PATH).iter_rows(named=True)):
            yield Mention("mltn", str(i), "listed", r["name"], state=st)
    if directories.LTAC_PATH.exists():
        for i, r in enumerate(pl.read_parquet(directories.LTAC_PATH).iter_rows(named=True)):
            yield Mention("ltac", str(i), "accredited", r["name"], state=r["state"])
    # Curated funders, by EIN.
    for f in irs_pipeline.curated_funders():
        yield Mention("config_funders", f["ein"], "funder", f["name"], ein=f["ein"])


def _resolve(resolver: Resolver, m: Mention) -> list[Resolution]:
    res = resolver.resolve(m.raw, m.source, ein=m.ein, state=m.state, city=m.city, zip_code=m.zip_code,
                           state_is_hint=m.state_is_hint, public_body=m.public_body)
    if res.band in ("exact", "auto") or m.source != "padus" or m.role != "holder":
        return [res]
    parts = split_holders(m.raw)
    if len(parts) < 2:
        return [res]
    out = []
    for p in parts:
        if len(p.split()) < 2:
            continue  # fragments like "Castine" from "Trust of Brooksville, Castine, and Penobscot"
        r = resolver.resolve(p, m.source, state=m.state, public_body=None)
        if r.band in ("exact", "auto"):
            r.method = f"{r.method}+split"
            out.append(r)
    return out or [res]


def build_resolver() -> Resolver:
    table = build_norm_table(bmf.load(), cache=NORM_CACHE)
    raw = load_yaml("agencies.yml")
    assert isinstance(raw, dict)
    return Resolver(OrgIndex(table), AgencyTable(raw))


def run() -> pl.DataFrame:
    resolver = build_resolver()
    rows: list[dict[str, Any]] = []
    for m in _mentions():
        for k, res in enumerate(_resolve(resolver, m)):
            rows.append({
                "source": m.source,
                "record_id": m.record_id,
                "role": m.role,
                "part": k,
                "raw": res.public_raw(),
                "person_like": res.person_like,
                "node_id": res.node_id,
                "method": res.method,
                "band": res.band,
                "score": res.score,
                "candidates": json.dumps([
                    {"ein": c.ein, "name": c.name, "city": c.city, "state": c.state, "score": round(c.score, 1)}
                    for c in res.candidates
                ]) if not res.person_like else "[]",
            })
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(MENTIONS_PATH)
    _write_uncertain(df)
    _write_public_bodies(resolver)
    _write_linked_eins(df)
    return df


def _write_uncertain(df: pl.DataFrame) -> None:
    review = (
        df.filter((pl.col("band") == "review") & ~pl.col("person_like"))
        .group_by("raw")
        .agg(
            pl.col("source").unique().sort().str.join(";").alias("sources"),
            pl.len().alias("mentions"),
            pl.col("score").first(),
            pl.col("candidates").first(),
        )
        .sort(["mentions", "raw"], descending=[True, False])  # stable order between runs
    )
    out = []
    for r in review.iter_rows(named=True):
        cands = json.loads(r["candidates"])
        row = {"raw_name": r["raw"], "sources": r["sources"], "mentions": r["mentions"], "score": r["score"]}
        for i in range(3):
            c = cands[i] if i < len(cands) else {}
            row[f"cand{i + 1}"] = f"{c.get('name')} | {c.get('city')}, {c.get('state')} | ein:{c.get('ein')} | {c.get('score')}" if c else ""
        row["suggested_alias"] = f'"{r["raw"]}": ein:{cands[0]["ein"]}' if cands else ""
        out.append(row)
    UNCERTAIN_PATH.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(out, infer_schema_length=None).write_csv(UNCERTAIN_PATH)


def _write_public_bodies(resolver: Resolver) -> None:
    bodies = [
        {"node_id": b.node_id, "name": b.name, "type": b.type, "parent": b.parent, "usaspending": b.usaspending}
        for b in [*resolver.agencies.bodies.values(), *resolver.agencies.pattern_bodies.values()]
    ]
    pl.DataFrame(bodies, infer_schema_length=None).write_parquet(INTERIM / "public_bodies.parquet")


def _write_linked_eins(df: pl.DataFrame) -> None:
    """In-region EINs found outside the IRS seeds, so their 990s get fetched too.

    Only conservation-relevant links count: land holders, federal award
    recipients, directory listings, and grant recipients with a conservation
    NTEE code. Foundations give to many unrelated causes; those recipients
    don't need their own filings.
    """
    st = settings().region.state
    b = bmf.load().select("ein", "state", "ntee")
    linked = df.filter(pl.col("band").is_in(["exact", "auto"]) & pl.col("node_id").str.starts_with("ein:"))
    strong = linked.filter(pl.col("source").is_in(["mcl", "padus", "usa_prime", "usa_sub", "mltn", "ltac"]))
    grants = linked.filter(pl.col("source") == "irs_grant")
    eins = (
        pl.concat([strong.select("node_id", pl.lit(True).alias("strong")),
                   grants.select("node_id", pl.lit(False).alias("strong"))])
        .select(ein=pl.col("node_id").str.slice(4), strong="strong")
        .join(b, on="ein", how="inner")
        .filter((pl.col("state") == st) & (pl.col("strong") | pl.col("ntee").str.contains("^(C|D3)").fill_null(False)))
        .select("ein")
        .unique()
    )
    eins.write_parquet(irs_pipeline.LINKED_EINS_PATH)
