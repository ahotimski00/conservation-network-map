"""Public directories: Maine Land Trust Network listing and LTAC accreditation.

- MLTN (a program of Maine Coast Heritage Trust) lists Maine land trusts on one
  public page. Being listed is recorded as `coalition_member` evidence with the
  label "listed in MLTN directory", not as proof of formal membership.
- The Land Trust Accreditation Commission directory is used only for a yes/no
  "accredited" attribute plus the first-accredited date, with a link back. The
  list itself is not republished.
"""

from __future__ import annotations

import html
import json
import re

import polars as pl

from cnm.config import INTERIM
from cnm.http import Fetcher

MLTN_URL = "https://www.mltn.org/trusts/alphabetical/"
LTAC_API = "https://landtrustaccreditation.org/api/directory"
LTAC_PAGE = "https://landtrustaccreditation.org/directory"
MLTN_PATH = INTERIM / "mltn.parquet"
LTAC_PATH = INTERIM / "ltac.parquet"

_ITEM = re.compile(r'<li class="listing-item[^"]*"><a class="title" href="([^"]+)">([^<]+)</a></li>')


def parse_mltn(page: str) -> list[dict[str, str]]:
    return [
        {"name": html.unescape(name).replace("\u2013", "-").strip(), "url": url}
        for url, name in _ITEM.findall(page)
    ]


def fetch_mltn(refresh: bool = False) -> pl.DataFrame:
    """Parse the MLTN alphabetical listing.

    The site sometimes answers scripted clients with 403. In that case save the
    page from a browser as data/raw/directories/mltn_alphabetical.html (with a
    .html.json sidecar holding "retrieved_at") and rerun; the cached copy is used.
    """
    # robots.txt asks for a 10 s crawl delay; this is a single request.
    fetcher = Fetcher("directories", min_interval=10.0)
    snapshot = fetcher.dir / "mltn_alphabetical.html"
    if snapshot.exists() and not refresh:
        meta = json.loads(snapshot.with_suffix(".html.json").read_text())
        body, retrieved = snapshot.read_bytes(), meta["retrieved_at"]
    else:
        cached = fetcher.get(MLTN_URL, name="mltn_alphabetical", suffix=".html", refresh=refresh)
        body, retrieved = cached.body, cached.retrieved_at
    rows = parse_mltn(body.decode("utf-8", errors="replace"))
    df = pl.DataFrame(rows).with_columns(retrieved_at=pl.lit(retrieved), source_url=pl.lit(MLTN_URL))
    df.write_parquet(MLTN_PATH)
    return df


def fetch_ltac(state: str, refresh: bool = False) -> pl.DataFrame:
    cached = Fetcher("directories", min_interval=2.0).get(
        LTAC_API, name="ltac_directory", suffix=".json", refresh=refresh
    )
    items = json.loads(cached.body)
    rows = [
        {
            "name": i.get("name"),
            "state": i.get("state"),
            "status": i.get("accreditationStatus"),
            "first_accredited": i.get("firstAccredited"),
            "website": i.get("website"),
            "alliance_profile": i.get("faltLink"),
        }
        for i in items
        if i.get("state") == state
    ]
    df = pl.DataFrame(rows).with_columns(retrieved_at=pl.lit(cached.retrieved_at), source_url=pl.lit(LTAC_PAGE))
    df.write_parquet(LTAC_PATH)
    return df
