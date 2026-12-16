"""IRS Form 990 e-file XML: index, archive lookup and single-filing fetches.

Layout on apps.irs.gov/pub/epostcard/990/xml/{year}/:
- index_{year}.csv lists every return processed that year (EIN, tax period,
  return type, OBJECT_ID; from 2024 on also XML_BATCH_ID = the zip holding it).
- One or more zips per year. For years without XML_BATCH_ID we read every zip's
  central directory (cached) to map OBJECT_ID to its archive.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
import polars as pl

from cnm.config import INTERIM, RAW
from cnm.http import USER_AGENT, Fetcher, offline
from cnm.sources.rangezip import Entry, cached_directory, read_member

BASE = "https://apps.irs.gov/pub/epostcard/990/xml"
DOWNLOADS_PAGE = "https://www.irs.gov/charities-non-profits/form-990-series-downloads"
RETURN_TYPES = ("990", "990EZ", "990PF")
XML_DIR = RAW / "irs990" / "xml"
CD_DIR = RAW / "irs990" / "central_directory"
FILINGS_INDEX = INTERIM / "irs_index.parquet"


def _client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(180.0, connect=30.0),
        transport=httpx.HTTPTransport(retries=3),
    )


def zip_urls(refresh: bool = False) -> dict[int, list[str]]:
    """Zip archive URLs per year, read from the IRS downloads page."""
    page = Fetcher("irs990", min_interval=1.0).get(
        DOWNLOADS_PAGE, name="downloads_page", suffix=".html", refresh=refresh
    )
    links = sorted(set(re.findall(rb'href="(https://apps\.irs\.gov[^"]+\.zip)"', page.body)))
    out: dict[int, list[str]] = {}
    for raw in links:
        url = raw.decode()
        year = int(url.rstrip("/").split("/")[-2])
        out.setdefault(year, []).append(url)
    return out


def fetch_index(years: Iterable[int], refresh: bool = False) -> pl.DataFrame:
    """Load the yearly indexes (cached) into one frame of 990/990-EZ/990-PF filings."""
    fetcher = Fetcher("irs990/index", min_interval=1.0)
    frames = []
    for year in years:
        cached = fetcher.get(
            f"{BASE}/{year}/index_{year}.csv", name=f"index_{year}", suffix=".csv", refresh=refresh
        )
        df = pl.read_csv(io.BytesIO(cached.body), infer_schema=False, encoding="utf8-lossy")
        if "XML_BATCH_ID" not in df.columns:
            df = df.with_columns(XML_BATCH_ID=pl.lit(None, dtype=pl.Utf8))
        frames.append(
            df.select(
                pl.col("EIN").str.zfill(9).alias("ein"),
                pl.col("TAX_PERIOD").alias("tax_period"),
                pl.col("RETURN_TYPE").alias("return_type"),
                pl.col("OBJECT_ID").alias("object_id"),
                pl.col("XML_BATCH_ID").alias("batch_id"),
                pl.col("TAXPAYER_NAME").alias("taxpayer_name"),
                pl.lit(year).alias("index_year"),
            ).filter(pl.col("return_type").is_in(RETURN_TYPES))
        )
    out = pl.concat(frames)
    FILINGS_INDEX.parent.mkdir(parents=True, exist_ok=True)
    out.write_parquet(FILINGS_INDEX)
    return out


def latest_per_period(index: pl.DataFrame, eins: Iterable[str]) -> pl.DataFrame:
    """One filing per (EIN, tax period): the most recently processed, i.e. amendments win."""
    wanted = pl.Series(list(set(eins)), dtype=pl.Utf8)
    return (
        index.filter(pl.col("ein").is_in(wanted))
        .sort(["ein", "tax_period", "object_id"])
        .unique(subset=["ein", "tax_period"], keep="last")
    )


def _batch_prefix(batch_id: str) -> str:
    """'2024_TEOS_XML_05a' -> '2024_TEOS_XML_05' (batches can span sibling zips 05A, 05B)."""
    return re.sub(r"[A-Za-z]$", "", batch_id).upper()


def _directories(urls: Iterable[str], client: httpx.Client) -> pl.DataFrame:
    frames = [cached_directory(u, client, CD_DIR) for u in sorted(set(urls))]
    if not frames:
        return pl.DataFrame()
    return pl.concat(frames).with_columns(object_id=pl.col("name").str.extract(r"(\d{18})", 1))


def _locate(filings: pl.DataFrame, zips: dict[int, list[str]], client: httpx.Client) -> pl.DataFrame:
    """Attach zip_url and central-directory entry fields to each filing.

    Order of search: the zips named by the batch ID (any letter suffix), then
    every zip of the index year, then the neighboring years' zips (a few
    filings are indexed in one year but archived in the next).
    """
    located: list[pl.DataFrame] = []
    remaining = filings
    for stage in ("batch", "year", "neighbors"):
        if remaining.is_empty():
            break
        urls: set[str] = set()
        for (year,), group in remaining.group_by(["index_year"]):
            y = int(str(year))
            if stage == "batch":
                prefixes = {_batch_prefix(b) for b in group["batch_id"].drop_nulls()}
                urls |= {
                    u for u in zips.get(y, [])
                    if any(u.rsplit("/", 1)[-1].upper().startswith(p) for p in prefixes)
                }
            elif stage == "year":
                urls |= set(zips.get(y, []))
            else:
                urls |= set(zips.get(y - 1, [])) | set(zips.get(y + 1, []))
        cd = _directories(urls, client)
        if cd.is_empty():
            continue
        found = remaining.join(cd, on="object_id", how="inner").unique(subset="object_id")
        located.append(found)
        remaining = remaining.join(found.select("object_id"), on="object_id", how="anti")
    if not located:
        return filings.head(0)
    return pl.concat(located, how="diagonal")


def fetch_filings(filings: pl.DataFrame, workers: int = 6) -> pl.DataFrame:
    """Fetch the XML for each filing (cached per OBJECT_ID). Returns filings with xml_path."""
    XML_DIR.mkdir(parents=True, exist_ok=True)
    todo = filings.filter(
        ~pl.col("object_id").map_elements(lambda o: (XML_DIR / f"{o}.xml").exists(), return_dtype=pl.Boolean)
    )
    client = _client()
    if todo.height and offline():
        print(f"offline: {todo.height} filings not in the cache were skipped")
    elif todo.height:
        zips = zip_urls()
        located = _locate(todo, zips, client)
        missing = todo.height - located.height
        if missing:
            print(f"warning: {missing} filings not found in any archive")

        def work(row: dict[str, object]) -> str:
            entry = Entry(
                str(row["name"]),
                int(row["header_offset"]),  # type: ignore[call-overload]
                int(row["compress_size"]),  # type: ignore[call-overload]
                int(row["file_size"]),  # type: ignore[call-overload]
                int(row["compress_type"]),  # type: ignore[call-overload]
            )
            data = read_member(str(row["zip_url"]), entry, client)
            path = XML_DIR / f"{row['object_id']}.xml"
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.rename(path)
            return str(row["object_id"])

        done = failed = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(work, row) for row in located.iter_rows(named=True)]
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception as exc:  # one bad member must not stop the run
                    failed += 1
                    print(f"  failed: {exc}")
                done += 1
                if done % 100 == 0:
                    print(f"  fetched {done}/{len(futures)} filings ({failed} failed)", flush=True)
    return filings.with_columns(
        xml_path=pl.col("object_id").map_elements(lambda o: str(XML_DIR / f"{o}.xml"), return_dtype=pl.Utf8)
    ).filter(pl.col("xml_path").map_elements(lambda p: Path(p).exists(), return_dtype=pl.Boolean))
