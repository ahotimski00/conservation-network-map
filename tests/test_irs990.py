from __future__ import annotations

import io
import zipfile
from dataclasses import asdict
from pathlib import Path

import httpx
import pytest

from cnm.sources.irs990_parse import parse
from cnm.sources.rangezip import read_directory, read_member

FIXTURES = Path(__file__).parent / "fixtures"


def _all_strings(obj: object) -> str:
    return repr(obj)


def test_parse_990_financials_and_schedules() -> None:
    p = parse((FIXTURES / "990_sample.xml").read_bytes(), "OBJ1")
    f = p.filing
    assert (f.ein, f.return_type, f.tax_year) == ("011111111", "990", 2024)
    assert (f.revenue, f.expenses, f.assets, f.grants_paid) == (1_250_000, 990_000, 8_000_000, 60_000)
    assert f.zip == "04101" and f.website == "www.example-coast.org"

    assert [g.recipient_name for g in p.grants] == ["Example River Watershed Assn", "Town of Example"]
    assert p.grants[0].recipient_ein == "022222222" and p.grants[0].cash == 50_000
    assert p.grants[1].recipient_ein is None and p.grants[1].noncash == 2_500

    # Only the related tax-exempt org survives: the disregarded entity shares the
    # filer's EIN and the split-interest trust has no EIN.
    assert [(r.related_name, r.related_ein) for r in p.related] == [
        ("Friends of Example Coast", "033333333")
    ]


def test_parser_never_reads_people() -> None:
    p = parse((FIXTURES / "990_sample.xml").read_bytes(), "OBJ1")
    blob = _all_strings([asdict(p.filing), *map(asdict, p.grants), *map(asdict, p.related)])
    assert "Jordan" not in blob and "Executive Director" not in blob


def test_parse_990pf_drops_individual_recipients() -> None:
    p = parse((FIXTURES / "990pf_sample.xml").read_bytes(), "OBJ2")
    assert p.filing.return_type == "990PF" and p.filing.assets == 5_500_000
    assert [g.recipient_name for g in p.grants] == ["Example Coast Land Trust Inc"]
    assert "Casey" not in _all_strings([asdict(g) for g in p.grants])


@pytest.fixture()
def remote_zip() -> tuple[httpx.Client, str, dict[str, bytes]]:
    members = {f"2025000000000000{i:02d}_public.xml": (f"<x>{i}</x>" * 200).encode() for i in range(30)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        zf.writestr("stored.txt", b"plain", compress_type=zipfile.ZIP_STORED)
    blob = buf.getvalue()
    members["stored.txt"] = b"plain"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": str(len(blob))})
        start_s, end_s = request.headers["Range"].removeprefix("bytes=").split("-")
        start, end = int(start_s), min(int(end_s), len(blob) - 1)
        return httpx.Response(206, content=blob[start : end + 1])

    return httpx.Client(transport=httpx.MockTransport(handler)), "https://example.test/a.zip", members


def test_range_reads_match_local_zip(remote_zip: tuple[httpx.Client, str, dict[str, bytes]]) -> None:
    client, url, members = remote_zip
    entries = {e.name: e for e in read_directory(url, client)}
    assert set(entries) == set(members)
    for name in ("202500000000000007_public.xml", "stored.txt"):
        assert read_member(url, entries[name], client) == members[name]
