"""Measure entity-resolution precision.

Two check sets:

A. Automatic gold set: Schedule I grant recipients in the region for which the
   filer reported the recipient's EIN. We hide the EIN, match on the name (with
   the reported address, and again with only a state hint, which is what
   footprint sources give us), and compare. Thousands of pairs, no labeling.

B. Hand-labeled set (review/er_labels.csv): a stratified sample of matches from
   the name-only sources (parcels, PAD-US, USAspending, directories), each
   labeled correct / incorrect / unsure with a short evidence note.

Writes review/er_report.md and data/processed/er_metrics.json.
"""

from __future__ import annotations

import json
from typing import Any

import polars as pl

from cnm.config import PROCESSED, REVIEW, settings
from cnm.er.index import OrgIndex, Query
from cnm.sources import bmf, irs_pipeline

LABELS_PATH = REVIEW / "er_labels.csv"
REPORT_PATH = REVIEW / "er_report.md"
METRICS_PATH = PROCESSED / "er_metrics.json"
THRESHOLDS = [70, 75, 80, 82, 85, 88, 90, 92, 95]


def gold_set() -> pl.DataFrame:
    st = settings().region.state
    in_bmf = bmf.load().select("ein")
    g = pl.read_parquet(irs_pipeline.GRANTS_PATH).filter(
        (pl.col("state") == st) & pl.col("recipient_ein").is_not_null()
    )
    pairs = g.select("recipient_name", "recipient_ein", "city", "state", "zip").unique(
        subset=["recipient_name", "recipient_ein"]
    )
    ntee = bmf.load().select("ein", "ntee")
    return (
        pairs.join(in_bmf, left_on="recipient_ein", right_on="ein", how="semi")
        .join(ntee, left_on="recipient_ein", right_on="ein", how="left")
        .with_columns(conservation=pl.col("ntee").str.contains("^(C|D)").fill_null(False))
    )


def run_gold(index: OrgIndex, pairs: pl.DataFrame, with_address: bool) -> pl.DataFrame:
    rows = []
    for r in pairs.iter_rows(named=True):
        q = Query(r["recipient_name"], r["state"], r["city"] if with_address else None,
                  r["zip"] if with_address else None, state_is_hint=not with_address)
        cands = index.query(q, k=2)
        top = cands[0] if cands else None
        second = cands[1] if len(cands) > 1 else None
        # Same tie rule as the resolver: near-equal top two with no location edge -> review.
        tie = bool(top and second and top.score - second.score < 3 and top.location <= second.location)
        rows.append({
            "name": r["recipient_name"],
            "true_ein": r["recipient_ein"],
            "pred_ein": top.ein if top else None,
            "score": top.score if top else 0.0,
            "tie": tie,
            "conservation": r["conservation"],
        })
    return pl.DataFrame(rows).with_columns(correct=pl.col("pred_ein") == pl.col("true_ein"))


def curve(results: pl.DataFrame) -> list[dict[str, Any]]:
    out = []
    n = results.height
    for t in THRESHOLDS:
        accepted = results.filter((pl.col("score") >= t) & ~pl.col("tie"))
        out.append({
            "threshold": t,
            "accepted": accepted.height,
            "coverage": round(accepted.height / n, 3) if n else 0.0,
            "precision": round(accepted["correct"].cast(pl.Float64).sum() / accepted.height, 4) if accepted.height else None,
        })
    return out


def labeled_metrics() -> dict[str, Any] | None:
    if not LABELS_PATH.exists():
        return None
    lab = pl.read_csv(LABELS_PATH).filter(pl.col("label").is_in(["correct", "incorrect"]))
    if lab.is_empty():
        return None
    by = (
        lab.group_by("band", "source")
        .agg(n=pl.len(), correct=(pl.col("label") == "correct").sum())
        .with_columns(precision=(pl.col("correct") / pl.col("n")).round(3))
        .sort("band", "source")
    )
    overall = lab.group_by("band").agg(n=pl.len(), correct=(pl.col("label") == "correct").sum()).with_columns(
        precision=(pl.col("correct") / pl.col("n")).round(3)
    ).sort("band")
    return {"by_band_source": by.to_dicts(), "by_band": overall.to_dicts(), "n": lab.height}


def report(index: OrgIndex) -> dict[str, Any]:
    pairs = gold_set()
    with_addr = run_gold(index, pairs, with_address=True)
    hint_only = run_gold(index, pairs, with_address=False)
    er = settings().entity_resolution
    metrics: dict[str, Any] = {
        "gold_pairs": pairs.height,
        "auto_accept": er.auto_accept,
        "review_floor": er.review_floor,
        "conservation_pairs": int(pairs["conservation"].sum()),
        "with_address": curve(with_addr),
        "state_hint_only": curve(hint_only),
        "state_hint_only_conservation": curve(hint_only.filter(pl.col("conservation"))),
        "labeled": labeled_metrics(),
    }
    PROCESSED.mkdir(parents=True, exist_ok=True)
    METRICS_PATH.write_text(json.dumps(metrics, indent=1))
    misses = hint_only.filter(
        ~pl.col("correct") & ~pl.col("tie") & (pl.col("score") >= er.auto_accept)
    ).sort("score", descending=True)
    _write_report(metrics, misses)
    return metrics


def _table(rows: list[dict[str, Any]]) -> str:
    lines = ["| Threshold | Accepted | Coverage | Precision |", "|---:|---:|---:|---:|"]
    for r in rows:
        p = "n/a" if r["precision"] is None else f"{r['precision']:.1%}"
        lines.append(f"| {r['threshold']} | {r['accepted']} | {r['coverage']:.1%} | {p} |")
    return "\n".join(lines)


def _write_report(m: dict[str, Any], misses: pl.DataFrame) -> None:
    parts = [
        "# Entity resolution report",
        "",
        "Generated by `cnm evaluate`. Thresholds in use: auto-accept >= "
        f"{m['auto_accept']}, review >= {m['review_floor']}.",
        "",
        "## A. Automatic gold set (Schedule I recipients with a reported EIN)",
        "",
        f"{m['gold_pairs']} distinct recipient name / EIN pairs in the region. The EIN is hidden "
        "and the name is matched against the national IRS Business Master File.",
        "",
        "### With the reported address (like USAspending and 990-PF records)",
        "",
        _table(m["with_address"]),
        "",
        "### With only a state hint (like parcel holders and directory names)",
        "",
        _table(m["state_hint_only"]),
        "",
        f"### Conservation recipients only (NTEE C or D; {m['conservation_pairs']} pairs), state hint only",
        "",
        _table(m["state_hint_only_conservation"]),
        "",
        "Accepted = score at or above the threshold and not a tie between two near-identical "
        "candidates (ties go to review, as in the pipeline). Some \"errors\" are filer mistakes "
        "(a wrong or transposed EIN on the return) or several IRS entities sharing one name "
        "(university systems, chapters), so these numbers are a conservative lower bound.",
        "",
    ]
    if len(misses):
        parts += ["### Highest-scoring disagreements (state hint only)", "",
                  "| Name in filing | Reported EIN | Matched EIN | Score |", "|---|---|---|---:|"]
        for r in misses.head(15).iter_rows(named=True):
            parts.append(f"| {r['name']} | {r['true_ein']} | {r['pred_ein']} | {r['score']:.1f} |")
        parts.append("")
    lab = m.get("labeled")
    parts += ["## B. Hand-labeled check set", ""]
    if lab:
        parts += [f"{lab['n']} labeled matches from name-only sources (`review/er_labels.csv`).", "",
                  "| Band | Source | Labeled | Correct | Precision |", "|---|---|---:|---:|---:|"]
        for r in lab["by_band_source"]:
            parts.append(f"| {r['band']} | {r['source']} | {r['n']} | {r['correct']} | {r['precision']:.1%} |")
        parts.append("")
        for r in lab["by_band"]:
            parts.append(f"- **{r['band']}** overall: {r['correct']}/{r['n']} correct ({r['precision']:.1%})")
    else:
        parts.append("No labels yet. Run `cnm sample-labels` and fill in `review/er_labels.csv`.")
    REPORT_PATH.write_text("\n".join(parts) + "\n")


def sample_labels(n_auto: int = 100, n_review: int = 40, seed: int = 7) -> pl.DataFrame:
    """Stratified sample of fuzzy matches from name-only sources for hand labeling.

    Writes review/er_labels.csv with an empty `label` column (correct / incorrect /
    unsure) and a `note` column for the evidence used. Existing labels are kept.
    """
    from cnm.er.pipeline import MENTIONS_PATH

    m = pl.read_parquet(MENTIONS_PATH).filter(
        pl.col("source").is_in(["mcl", "padus", "usa_prime", "usa_sub", "mltn", "ltac"])
        & pl.col("method").str.starts_with("fuzzy")
        & pl.col("band").is_in(["auto", "review"])
        & ~pl.col("person_like")
    )
    uniq = m.group_by("raw", "band").agg(pl.col("source").first(), pl.col("score").first(), pl.col("candidates").first())
    parts = []
    for band, n in (("auto", n_auto), ("review", n_review)):
        sub = uniq.filter(pl.col("band") == band)
        parts.append(sub.sample(n=min(n, sub.height), seed=seed, shuffle=True))
    rows = []
    for r in pl.concat(parts).iter_rows(named=True):
        c = (json.loads(r["candidates"]) or [{}])[0]
        rows.append({"source": r["source"], "band": r["band"], "score": r["score"], "raw_name": r["raw"],
                     "matched_ein": c.get("ein"), "matched_name": c.get("name"),
                     "matched_place": f"{c.get('city') or ''}, {c.get('state') or ''}", "label": "", "note": ""})
    out = pl.DataFrame(rows)
    if LABELS_PATH.exists():
        old = pl.read_csv(LABELS_PATH, infer_schema=False).select("raw_name", "label", "note")
        out = out.drop("label", "note").join(old, on="raw_name", how="left").with_columns(
            pl.col("label").fill_null(""), pl.col("note").fill_null(""))
    out.write_csv(LABELS_PATH)
    return out
