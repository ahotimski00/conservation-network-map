"""Extract named partner organizations from public documents with Claude (stretch).

Inputs: config/extract_sources.yml lists public pages (annual reports, press
releases, project pages) per organization. Each page is fetched (cached), reduced
to text, and sent to Claude with a JSON schema for the answer.

Guards, in order:
- organizations only: the prompt asks for organizations, person-like names are
  dropped, and person-like names inside quotes are redacted to "[name]";
- every extracted link needs a quote found verbatim in the page text, or it is
  discarded (this catches paraphrase and invention);
- partner names go through the same entity resolver as every other source;
- results land in review/extracted_partners.csv with an empty `review` column.
  They show in the app as "from text, unverified" until reviewed; rows marked
  `reject` are dropped and rows marked `accept` become reviewed links.

Needs the `extract` extra (`uv sync --extra extract`) and ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, Literal

import polars as pl
from pydantic import BaseModel, Field

from cnm.config import REVIEW, load_yaml
from cnm.er.normalize import ORG_WORDS, looks_like_person
from cnm.http import Fetcher

MODEL = "claude-opus-5-5"
OUT_PATH = REVIEW / "extracted_partners.csv"
REPORT_PATH = REVIEW / "extraction_report.md"
CHUNK_CHARS = 60_000

Relationship = Literal[
    "co-owned or co-held land", "grant or funding", "joint project", "coalition or network", "other"
]


class Partner(BaseModel):
    name: str = Field(description="Organization name exactly as written in the document")
    relationship: Relationship
    quote: str = Field(description="One sentence copied verbatim from the document that supports the link")


class Extraction(BaseModel):
    partners: list[Partner]


SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "partners": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "relationship": {"type": "string", "enum": list(Relationship.__args__)},  # type: ignore[attr-defined]
                    "quote": {"type": "string"},
                },
                "required": ["name", "relationship", "quote"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["partners"],
    "additionalProperties": False,
}

SYSTEM = """You read public documents published by or about a conservation organization and list the \
other organizations it worked with.

Include an organization only when the document says it worked with the subject organization on something \
specific: owning or holding land or an easement together, a grant or other funding in either direction, a \
joint project or program, or membership in the same coalition or network. Organizations include nonprofits, \
land trusts, foundations, companies, tribal nations, and government agencies. Mentions in a donor list, a \
sponsor logo wall, or a list of links are not partnerships; skip them.

Never list a person. For each organization, copy one sentence from the document word for word as the quote. \
Choose a sentence that does not contain any person's name; if every supporting sentence names a person, \
use an empty string for the quote. If the document names no partners, return an empty list."""


@dataclass
class Row:
    source_org: str
    source_url: str
    partner_raw: str
    relationship: str
    quote: str
    quote_verified: bool
    partner_node: str | None
    match_band: str
    match_score: float
    model: str
    extracted_at: str
    review: str = ""

    @property
    def row_id(self) -> str:
        return hashlib.sha1(f"{self.source_url}|{self.partner_raw}".encode()).hexdigest()[:12]


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "nav", "footer", "header"):
            self._skip += 1
        if tag in ("p", "br", "li", "h1", "h2", "h3", "h4", "tr", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "nav", "footer", "header") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    p = _Text()
    p.feed(raw)
    text = html.unescape("".join(p.parts))
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("“", '"').replace("”", '"')).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    q = _squash(quote)
    return bool(q) and len(q) >= 20 and q in _squash(text)


_CAP_RUN = re.compile(r"\b(?:[A-Z][a-z'.-]+|[A-Z]\.)(?:\s+(?:[A-Z][a-z'.-]+|[A-Z]\.)){1,3}\b")


def redact_people(quote: str) -> str:
    """Replace capitalized runs that look like a person's name with [name]."""
    def repl(m: re.Match[str]) -> str:
        s = m.group(0)
        if set(w.lower().strip(".") for w in s.split()) & ORG_WORDS:
            return s
        return "[name]" if looks_like_person(s) else s
    return _CAP_RUN.sub(repl, quote)


def chunks(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Split on paragraph boundaries; never drops text."""
    if len(text) <= size:
        return [text]
    out, cur = [], ""
    for para in text.split("\n"):
        if cur and len(cur) + len(para) + 1 > size:
            out.append(cur)
            cur = ""
        cur += para + "\n"
    if cur:
        out.append(cur)
    return out


def ask_claude(client: Any, org_name: str, url: str, text: str) -> list[Partner]:
    """One structured-output request per chunk. Refusals return no partners."""
    found: list[Partner] = []
    for i, part in enumerate(chunks(text)):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{
                "role": "user",
                "content": f"Subject organization: {org_name}\nSource: {url} (part {i + 1})\n\n<document>\n{part}\n</document>",
            }],
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            continue
        body = next((b.text for b in response.content if b.type == "text"), "")
        try:
            found.extend(Extraction.model_validate_json(body).partners)
        except ValueError:
            continue
    return found


def run(limit: int | None = None, client: Any = None) -> pl.DataFrame:
    from cnm.er.pipeline import build_resolver

    cfg = load_yaml("extract_sources.yml") or []
    assert isinstance(cfg, list)
    if client is None:
        import anthropic  # optional dependency: uv sync --extra extract

        client = anthropic.Anthropic()
    resolver = build_resolver()
    fetcher = Fetcher("extract", min_interval=2.0)
    done = set(pl.read_csv(OUT_PATH, infer_schema=False)["source_url"].to_list()) if OUT_PATH.exists() else set()
    rows: list[Row] = []
    for item in cfg[:limit]:
        url, org_id, org_name = item["url"], item["org"], item.get("name", item["org"])
        if url in done:
            continue
        text = html_to_text(fetcher.get(url, suffix=".html").body.decode("utf-8", errors="replace"))
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        for p in ask_claude(client, org_name, url, text):
            if looks_like_person(p.name):
                continue
            res = resolver.resolve(p.name, "text", state=None)
            rows.append(Row(org_id, url, p.name, p.relationship, redact_people(p.quote),
                            quote_in_text(p.quote, text), res.node_id, res.band, res.score, MODEL, stamp))
    new = pl.DataFrame([asdict(r) | {"row_id": r.row_id} for r in rows], infer_schema_length=None)
    if OUT_PATH.exists() and new.height:
        new = pl.concat([pl.read_csv(OUT_PATH, infer_schema=False), new.cast(pl.Utf8)], how="diagonal")
    elif OUT_PATH.exists():
        new = pl.read_csv(OUT_PATH, infer_schema=False)
    if new.height:
        new.write_csv(OUT_PATH)
    return new


def usable(df: pl.DataFrame) -> pl.DataFrame:
    """Rows that become graph links: verified quote, resolved partner, not rejected."""
    return df.filter(
        (pl.col("quote_verified").cast(pl.Utf8).str.to_lowercase() == "true")
        & pl.col("partner_node").is_not_null()
        & (pl.col("partner_node") != "")
        & pl.col("match_band").is_in(["exact", "auto"])
        & (pl.col("review").fill_null("").str.to_lowercase() != "reject")
    )


def report() -> dict[str, Any]:
    """Precision on the reviewed sample (accept / (accept + reject))."""
    if not OUT_PATH.exists():
        return {}
    df = pl.read_csv(OUT_PATH, infer_schema=False)
    rev = df.filter(pl.col("review").fill_null("").str.to_lowercase().is_in(["accept", "reject"]))
    acc = rev.filter(pl.col("review").str.to_lowercase() == "accept").height
    m = {
        "extracted": df.height,
        "quote_verified": df.filter(pl.col("quote_verified").str.to_lowercase() == "true").height,
        "usable": usable(df).height,
        "reviewed": rev.height,
        "accepted": acc,
        "precision": round(acc / rev.height, 3) if rev.height else None,
    }
    REPORT_PATH.write_text(
        "# Text extraction report\n\n" + "\n".join(f"- {k}: {v}" for k, v in m.items())
        + "\n\nPrecision = accepted / reviewed, on rows reviewed in review/extracted_partners.csv.\n"
    )
    return m


__all__ = ["Extraction", "Partner", "chunks", "html_to_text", "quote_in_text", "redact_people", "report", "run",
           "usable", "json"]
