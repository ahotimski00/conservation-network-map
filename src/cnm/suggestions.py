"""Import reviewed "suggest a missing connection" answers.

The web form posts to a Google Form whose responses land in a Google Sheet.
Download the sheet as CSV, mark the rows you have checked against a public
source with `yes` in an `Approved` column, and run `cnm suggestions-import`.
Only approved rows are kept, only organization names, kind and source link are
written (free-text notes are not), and both names must resolve to known nodes.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

from cnm.config import REVIEW

APPROVED_PATH = REVIEW / "suggestions_approved.csv"
COLUMNS = {
    "org_a": ["org_a", "First organization"],
    "org_b": ["org_b", "Second organization"],
    "kind": ["kind", "Kind of connection"],
    "source_url": ["source_url", "Public source (link)"],
    "approved": ["approved", "Approved"],
}


def _pick(df: pl.DataFrame, names: list[str]) -> str | None:
    lower = {c.lower(): c for c in df.columns}
    for n in names:
        if n.lower() in lower:
            return lower[n.lower()]
    return None


def import_csv(path: Path) -> pl.DataFrame:
    from cnm.er.pipeline import build_resolver

    raw = pl.read_csv(path, infer_schema=False)
    cols = {k: _pick(raw, v) for k, v in COLUMNS.items()}
    missing = [k for k, v in cols.items() if v is None]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    df = raw.select(**{k: pl.col(v) for k, v in cols.items() if v}).filter(
        pl.col("approved").fill_null("").str.strip_chars().str.to_lowercase().is_in(["yes", "y", "true", "x", "approved"])
    )
    resolver = build_resolver()
    rows = []
    for r in df.iter_rows(named=True):
        a = resolver.resolve(r["org_a"] or "", "suggestion")
        b = resolver.resolve(r["org_b"] or "", "suggestion")
        if a.band not in ("exact", "auto") or b.band not in ("exact", "auto") or a.node_id == b.node_id:
            print(f"skipped (names did not resolve): {r['org_a']!r} / {r['org_b']!r}")
            continue
        rows.append({"source": a.node_id, "target": b.node_id, "org_a": r["org_a"], "org_b": r["org_b"],
                     "kind": r["kind"], "source_url": r["source_url"]})
    out = pl.DataFrame(rows, schema=["source", "target", "org_a", "org_b", "kind", "source_url"])
    out.write_csv(APPROVED_PATH)
    return out
