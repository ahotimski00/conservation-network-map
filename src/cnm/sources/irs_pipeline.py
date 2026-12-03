"""Choose which organizations' 990s to fetch, then fetch and parse them."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import polars as pl

from cnm.config import INTERIM, load_yaml, settings
from cnm.sources import bmf, irs990
from cnm.sources.irs990_parse import parse

TARGETS_PATH = INTERIM / "irs_targets.parquet"
FILINGS_PATH = INTERIM / "irs_filings.parquet"
GRANTS_PATH = INTERIM / "irs_grants.parquet"
RELATED_PATH = INTERIM / "irs_related.parquet"
# Written by the entity-resolution step: in-region EINs found in other sources.
LINKED_EINS_PATH = INTERIM / "linked_eins.parquet"


def curated_funders() -> list[dict[str, str]]:
    raw = load_yaml("funders.yml") or []
    assert isinstance(raw, list)
    return [{k: str(v) for k, v in item.items()} for item in raw]


def targets() -> pl.DataFrame:
    """EINs whose filings we parse, with the reason each is included."""
    s = settings()
    b = bmf.load()
    state = s.region.state
    parts = [
        bmf.core_universe(b, state, s.irs.core_ntee_prefixes).select("ein").with_columns(reason=pl.lit("core")),
        bmf.regional_funders(b, state, s.irs.regional_funder_ntee_prefixes)
        .select("ein")
        .with_columns(reason=pl.lit("regional_public_foundation")),
        b.filter(
            (pl.col("state") == state)
            & pl.col("foundation").is_in(["03", "04"])
            & (pl.col("asset_amt").fill_null(0) >= 10_000_000)
        )
        .select("ein")
        .with_columns(reason=pl.lit("regional_private_foundation")),
        pl.DataFrame({"ein": [f["ein"] for f in curated_funders()]}).with_columns(
            reason=pl.lit("curated_funder")
        ),
    ]
    if LINKED_EINS_PATH.exists():
        parts.append(pl.read_parquet(LINKED_EINS_PATH).select("ein").with_columns(reason=pl.lit("linked")))
    out = pl.concat(parts).unique(subset="ein", keep="first")
    out.write_parquet(TARGETS_PATH)
    return out


def fetch(years: list[int] | None = None) -> pl.DataFrame:
    s = settings()
    years = years or s.irs.index_years
    index = (
        pl.read_parquet(irs990.FILINGS_INDEX)
        if irs990.FILINGS_INDEX.exists()
        and set(pl.read_parquet(irs990.FILINGS_INDEX)["index_year"].unique()) >= set(years)
        else irs990.fetch_index(years)
    )
    t = targets()
    wanted = irs990.latest_per_period(index, t["ein"].to_list())
    print(f"{t.height} target EINs, {wanted.height} filings across index years {years[0]}-{years[-1]}")
    return irs990.fetch_filings(wanted, workers=s.irs.workers)


def parse_all() -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    """Parse every cached filing for the current targets into three tables."""
    index = pl.read_parquet(irs990.FILINGS_INDEX)
    t = pl.read_parquet(TARGETS_PATH)
    wanted = irs990.latest_per_period(index, t["ein"].to_list())
    filings: list[dict[str, object]] = []
    grants: list[dict[str, object]] = []
    related: list[dict[str, object]] = []
    for row in wanted.iter_rows(named=True):
        path = Path(irs990.XML_DIR / f"{row['object_id']}.xml")
        if not path.exists():
            continue
        try:
            p = parse(path.read_bytes(), row["object_id"])
        except Exception as exc:  # malformed returns are rare; skip and report
            print(f"skip {row['object_id']}: {exc}")
            continue
        rec = asdict(p.filing)
        rec["index_year"] = row["index_year"]
        filings.append(rec)
        grants.extend(asdict(g) for g in p.grants)
        related.extend(asdict(r) for r in p.related)
    f = pl.DataFrame(filings, infer_schema_length=None)
    g = pl.DataFrame(grants, infer_schema_length=None)
    r = pl.DataFrame(related, infer_schema_length=None)
    f.write_parquet(FILINGS_PATH)
    g.write_parquet(GRANTS_PATH)
    r.write_parquet(RELATED_PATH)
    return f, g, r
