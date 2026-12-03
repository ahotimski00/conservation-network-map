"""IRS Exempt Organizations Business Master File (EO BMF).

The BMF is the universe of registered exempt organizations: EIN, legal name,
address, subsection, NTEE code and the latest reported asset/income/revenue
amounts. We load the four national regional files so out-of-state partners can
be resolved too. The `ICO` ("in care of") column often holds a person's name and
is dropped on load.
"""

from __future__ import annotations

import io

import polars as pl

from cnm.config import INTERIM
from cnm.http import Fetcher

BMF_URL = "https://www.irs.gov/pub/irs-soi/{part}.csv"
REGIONAL_PARTS = ("eo1", "eo2", "eo3", "eo4")

KEEP = {
    "EIN": "ein",
    "NAME": "name",
    "SORT_NAME": "sort_name",
    "STREET": "street",
    "CITY": "city",
    "STATE": "state",
    "ZIP": "zip",
    "SUBSECTION": "subsection",
    "FOUNDATION": "foundation",
    "RULING": "ruling",
    "FILING_REQ_CD": "filing_req_cd",
    "ASSET_AMT": "asset_amt",
    "INCOME_AMT": "income_amt",
    "REVENUE_AMT": "revenue_amt",
    "NTEE_CD": "ntee",
    "TAX_PERIOD": "tax_period",
}

BMF_PATH = INTERIM / "bmf.parquet"


def fetch(refresh: bool = False) -> pl.DataFrame:
    """Download (or reuse cached) national BMF files and write a tidy parquet."""
    fetcher = Fetcher("bmf", min_interval=1.0)
    frames = []
    retrieved = []
    for part in REGIONAL_PARTS:
        cached = fetcher.get(BMF_URL.format(part=part), name=part, suffix=".csv", refresh=refresh)
        retrieved.append(cached.retrieved_at)
        frames.append(_parse(cached.body))
    df = pl.concat(frames).unique(subset="ein", keep="first")
    df = df.with_columns(retrieved_at=pl.lit(max(retrieved)))
    BMF_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(BMF_PATH)
    return df


def _parse(body: bytes) -> pl.DataFrame:
    df = pl.read_csv(
        io.BytesIO(body),
        infer_schema=False,
        encoding="utf8-lossy",
        columns=list(KEEP),
    ).rename(KEEP)
    money = ["asset_amt", "income_amt", "revenue_amt"]
    return df.with_columns(
        [pl.col(c).cast(pl.Int64, strict=False) for c in money]
        + [
            pl.col("ein").str.zfill(9),
            pl.col("ntee").str.strip_chars().replace("", None),
            pl.col("sort_name").str.strip_chars().replace("", None),
            pl.col("zip").str.slice(0, 5),
        ]
    )


def load() -> pl.DataFrame:
    if not BMF_PATH.exists():
        return fetch()
    return pl.read_parquet(BMF_PATH)


def core_universe(bmf: pl.DataFrame, state: str, ntee_prefixes: list[str]) -> pl.DataFrame:
    """501(c)(3)s in `state` whose NTEE code starts with one of `ntee_prefixes`."""
    pattern = "^(" + "|".join(ntee_prefixes) + ")"
    return bmf.filter(
        (pl.col("state") == state)
        & (pl.col("subsection") == "03")
        & pl.col("ntee").str.contains(pattern)
    )


def regional_funders(bmf: pl.DataFrame, state: str, ntee_prefixes: list[str]) -> pl.DataFrame:
    """Public foundations in `state` (they file a full 990 with Schedule I)."""
    pattern = "^(" + "|".join(ntee_prefixes) + ")"
    return bmf.filter(
        (pl.col("state") == state)
        & (pl.col("subsection") == "03")
        & pl.col("ntee").str.contains(pattern)
        & (pl.col("revenue_amt").fill_null(0) > 250_000)
    )
