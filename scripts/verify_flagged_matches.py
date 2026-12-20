"""Check flagged name matches against the details behind them, not the names alone.

For each pair in outputs/second_opinion_flags_to_review.csv (a grant recipient's name as a funder
wrote it, and the IRS organization the resolver matched it to), this lines up:
  - the grant records: recipient city, state and ZIP as the funder wrote them, purpose, funder, year
  - the matched organization in the IRS Business Master File: city, state, ZIP, sort name (often a
    "doing business as" name), NTEE code
and scores the evidence: same ZIP, same city, the grant name matching the sort name, and the legal
name appearing before "(dba" or "(fka" in the grant name.

    uv run python scripts/verify_flagged_matches.py
Writes outputs/flagged_match_evidence.csv; prints one block per pair.
"""

from __future__ import annotations

import re
from pathlib import Path

import polars as pl

from cnm.er.normalize import looks_like_person
from cnm.er.pipeline import MENTIONS_PATH
from cnm.er.second_opinion import name_score
from cnm.sources.bmf import BMF_PATH
from cnm.sources.irs_pipeline import GRANTS_PATH

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ROOT / "outputs" / "second_opinion_flags_to_review.csv"
OUT = ROOT / "outputs" / "flagged_match_evidence.csv"
ALIAS_NOTE = re.compile(r"\((?:dba|fka|d/b/a|formerly)\b", re.I)


def grants_with_ids() -> pl.DataFrame:
    """Grant rows keyed the way the resolver keys them: '<object_id>:<row number>'."""
    g = pl.read_parquet(GRANTS_PATH).with_row_index("i")
    return g.with_columns(pl.concat_str([pl.col("object_id"), pl.lit(":"), pl.col("i").cast(pl.String)])
                          .alias("record_id"))


def legal_name_before_note(raw: str, legal: str) -> bool:
    """'Peregrine Corporation (dba PSL Services)' -> does 'Peregrine Corporation' match the IRS name?"""
    m = ALIAS_NOTE.search(raw)
    return bool(m) and name_score(raw[: m.start()], legal) >= 85


def main() -> None:
    flags = pl.read_csv(FLAGS)
    bmf = pl.read_parquet(BMF_PATH).with_columns(("ein:" + pl.col("ein")).alias("node_id"))
    funders = bmf.select(pl.col("ein").alias("grantor_ein"), pl.col("name").alias("funder"))
    mentions = pl.read_parquet(MENTIONS_PATH).filter(
        (pl.col("source") == "irs_grant") & (pl.col("role") == "recipient"))
    grants = grants_with_ids().join(funders, on="grantor_ein", how="left")

    rows = []
    for f in flags.iter_rows(named=True):
        org = bmf.filter(pl.col("node_id") == f["node_id"]).row(0, named=True)
        sort_name = org["sort_name"] if org["sort_name"] and not looks_like_person(org["sort_name"]) else None
        ids = mentions.filter((pl.col("raw") == f["raw"]) & (pl.col("node_id") == f["node_id"]))["record_id"]
        gr = grants.filter(pl.col("record_id").is_in(ids.to_list()))
        zips = {str(z)[:5] for z in gr["zip"].drop_nulls().to_list()}
        cities = {c.strip().lower() for c in gr["city"].drop_nulls().to_list()}
        ev = {
            "same_zip": str(org["zip"] or "")[:5] in zips,
            "same_city": (org["city"] or "").strip().lower() in cities,
            "sort_name_matches": bool(sort_name) and name_score(f["raw"], sort_name) >= 80,
            "legal_name_before_dba": legal_name_before_note(f["raw"], org["name"]),
        }
        rows.append({
            "raw": f["raw"], "matched_name": org["name"], "node_id": f["node_id"], "irs_sort_name": sort_name,
            "irs_place": f"{org['city']}, {org['state']} {str(org['zip'] or '')[:5]}", "irs_ntee": org["ntee"],
            "grant_places": "; ".join(sorted({f"{r['city']}, {r['state']} {str(r['zip'] or '')[:5]}"
                                              for r in gr.iter_rows(named=True)})),
            "purposes": "; ".join(sorted({(p or "")[:50] for p in gr["purpose"].to_list()}))[:160],
            "funders": "; ".join(sorted({p or "?" for p in gr["funder"].to_list()}))[:120],
            "years": ",".join(sorted({str(y) for y in gr["tax_year"].to_list()})),
            **ev, "evidence": sum(ev.values()),
        })
    out = pl.DataFrame(rows).sort("evidence", descending=True)
    OUT.parent.mkdir(exist_ok=True)
    out.write_csv(OUT)
    for r in out.iter_rows(named=True):
        tags = [k for k in ("same_zip", "same_city", "sort_name_matches", "legal_name_before_dba") if r[k]]
        print(f"[{r['evidence']}] {r['raw'][:48]} -> {r['matched_name'][:44]}")
        print(f"     IRS: {r['irs_place']}, NTEE {r['irs_ntee']}, sort name: {r['irs_sort_name'] or '-'}")
        print(f"     grant: {r['grant_places'][:70]} | {r['purposes'][:60]}")
        print(f"     evidence: {', '.join(tags) or 'none'}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
