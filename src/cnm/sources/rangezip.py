"""Read single members out of a remote zip archive with HTTP range requests.

The IRS publishes 990 e-file XML only as monthly zips of 70 MB to 3.7 GB. The
server honors `Range` headers, so we read the zip's central directory once
(a few MB, cached), then fetch each wanted member's bytes directly. A typical
990 costs one request of tens of kilobytes instead of a multi-gigabyte download.
"""

from __future__ import annotations

import io
import struct
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

import httpx
import polars as pl

from cnm.http import require_online

LOCAL_HEADER = struct.Struct("<IHHHHHIIIHH")
LOCAL_SIG = 0x04034B50
DEFLATE64 = 9  # some IRS archives are written with Deflate64 ("enhanced deflate")


@dataclass(frozen=True)
class Entry:
    name: str
    header_offset: int
    compress_size: int
    file_size: int
    compress_type: int


class HttpRangeFile(io.RawIOBase):
    """Seekable, read-only file object backed by HTTP range requests."""

    def __init__(self, url: str, client: httpx.Client) -> None:
        super().__init__()
        self.url = url
        self.client = client
        self.pos = 0
        self.requests = 0
        self.bytes_read = 0
        head = client.head(url)
        head.raise_for_status()
        self.size = int(head.headers["Content-Length"])

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        else:
            self.pos = self.size + offset
        return self.pos

    def read_range(self, start: int, end_inclusive: int) -> bytes:
        resp = self.client.get(self.url, headers={"Range": f"bytes={start}-{end_inclusive}"})
        if resp.status_code != 206:
            raise OSError(f"server ignored range request ({resp.status_code}) for {self.url}")
        self.requests += 1
        self.bytes_read += len(resp.content)
        return resp.content

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        n = len(buffer)
        if n == 0 or self.pos >= self.size:
            return 0
        end = min(self.pos + n, self.size) - 1
        data = self.read_range(self.pos, end)
        buffer[: len(data)] = data
        self.pos += len(data)
        return len(data)


def read_directory(url: str, client: httpx.Client) -> list[Entry]:
    """Read a remote zip's central directory."""
    raw = HttpRangeFile(url, client)
    with zipfile.ZipFile(io.BufferedReader(raw, buffer_size=1 << 20)) as zf:
        return [
            Entry(i.filename, i.header_offset, i.compress_size, i.file_size, i.compress_type)
            for i in zf.infolist()
        ]


def cached_directory(url: str, client: httpx.Client, cache_dir: Path) -> pl.DataFrame:
    """Central directory as a DataFrame, cached as parquet next to other raw files."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / (url.rstrip("/").split("/")[-1] + ".parquet")
    if path.exists():
        return pl.read_parquet(path)
    require_online(f"zip central directory {url}")
    entries = read_directory(url, client)
    df = pl.DataFrame(
        {
            "name": [e.name for e in entries],
            "header_offset": [e.header_offset for e in entries],
            "compress_size": [e.compress_size for e in entries],
            "file_size": [e.file_size for e in entries],
            "compress_type": [e.compress_type for e in entries],
        },
        schema={
            "name": pl.Utf8,
            "header_offset": pl.Int64,
            "compress_size": pl.Int64,
            "file_size": pl.Int64,
            "compress_type": pl.Int64,
        },
    ).with_columns(zip_url=pl.lit(url))
    df.write_parquet(path)
    return df


def _get_range(client: httpx.Client, url: str, start: int, end: int, tries: int = 4) -> bytes:
    """GET a byte range with retries on timeouts and transient server errors."""
    for attempt in range(tries):
        try:
            resp = client.get(url, headers={"Range": f"bytes={start}-{end}"})
            if resp.status_code == 206:
                return resp.content
            if resp.status_code not in (429, 500, 502, 503, 504):
                raise OSError(f"server ignored range request ({resp.status_code}) for {url}")
        except httpx.TransportError:
            if attempt == tries - 1:
                raise
        time.sleep(2.0 * (attempt + 1))
    raise OSError(f"range request failed after {tries} tries for {url}")


def read_member(url: str, entry: Entry, client: httpx.Client, slack: int = 512) -> bytes:
    """Fetch and decompress one member using its central-directory entry."""
    name_len = len(entry.name.encode("utf-8"))
    start = entry.header_offset
    want = LOCAL_HEADER.size + name_len + slack + entry.compress_size
    blob = _get_range(client, url, start, start + want - 1)
    sig, *_rest, fn_len, extra_len = LOCAL_HEADER.unpack_from(blob, 0)
    if sig != LOCAL_SIG:
        raise ValueError(f"bad local header signature for {entry.name}")
    data_start = LOCAL_HEADER.size + fn_len + extra_len
    data_end = data_start + entry.compress_size
    if data_end > len(blob):
        blob += _get_range(client, url, start + len(blob), start + data_end - 1)
    payload = blob[data_start:data_end]
    if entry.compress_type == zipfile.ZIP_STORED:
        return payload
    if entry.compress_type == zipfile.ZIP_DEFLATED:
        return zlib.decompressobj(-15).decompress(payload)
    if entry.compress_type == DEFLATE64:
        import inflate64

        return inflate64.Inflater().inflate(payload)
    raise ValueError(f"unsupported compression {entry.compress_type} for {entry.name}")
