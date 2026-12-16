"""Compare the processed tables on disk with the committed versions (git HEAD by default).

Answers "did a rebuild change any data, or only row order and timestamps?" Prints a compact
report: row counts, rows only on one side, and per-column value differences for matched keys.

    uv run python scripts/compare_build_to_git.py [--rev HEAD]
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[1]
TABLES = {"nodes": "node_id", "edges": "edge_id", "edges_agg": "agg_id"}
JSON_FILES = ["data/processed/er_metrics.json"]
SKIP_KEYS = {"generated", "retrieved"}


def git_bytes(rev: str, path: str) -> bytes:
    return subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, capture_output=True, check=True).stdout


def compare_table(rev: str, name: str, key: str) -> None:
    path = f"data/processed/{name}.parquet"
    old = pl.read_parquet(io.BytesIO(git_bytes(rev, path)))
    new = pl.read_parquet(ROOT / path)
    print(f"{name}: {old.height} rows at {rev}, {new.height} now")
    only_old = old.join(new, on=key, how="anti").height
    only_new = new.join(old, on=key, how="anti").height
    if only_old or only_new:
        print(f"  keys only at {rev}: {only_old}; only now: {only_new}")
    cols = [c for c in old.columns if c in new.columns and c != key]
    j = old.join(new, on=key, how="inner", suffix="__new")
    changed = []
    for c in cols:
        a, b = j[c], j[f"{c}__new"]
        if a.dtype.is_float():
            diff = ((a - b).abs() > 1e-6 * (a.abs() + 1)) | (a.is_null() != b.is_null())
        elif isinstance(a.dtype, pl.List):
            diff = pl.Series([x != y for x, y in zip(a.to_list(), b.to_list(), strict=True)])
        else:
            diff = a.cast(pl.Utf8) != b.cast(pl.Utf8)
            diff = diff.fill_null(True) & ~(a.is_null() & b.is_null())
        n = int(diff.sum())
        if n:
            changed.append(f"{c} ({n})")
    print("  columns with different values: " + (", ".join(changed) if changed else "none"))
    if changed and name == "nodes":
        first = changed[0].split(" ")[0]
        rows = j.filter(j[first].cast(pl.Utf8) != j[f"{first}__new"].cast(pl.Utf8))
        print("  e.g. " + ", ".join(f"{r[key]}" for r in rows.select(key).head(3).iter_rows(named=True)))


def flatten(d: object, prefix: str = "") -> dict[str, object]:
    if isinstance(d, dict):
        out: dict[str, object] = {}
        for k, v in d.items():
            if k not in SKIP_KEYS:
                out |= flatten(v, f"{prefix}{k}.")
        return out
    if isinstance(d, list):
        out = {}
        for i, v in enumerate(d):
            out |= flatten(v, f"{prefix}{i}.")
        return out
    return {prefix.rstrip("."): d}


def compare_json(rev: str, path: str) -> None:
    old = flatten(json.loads(git_bytes(rev, path)))
    new = flatten(json.loads((ROOT / path).read_text()))
    diffs = [k for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
    print(f"{path}: {len(diffs)} differing values")
    for k in diffs[:8]:
        print(f"  {k}: {old.get(k)} -> {new.get(k)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", default="HEAD")
    rev = ap.parse_args().rev
    for name, key in TABLES.items():
        compare_table(rev, name, key)
    for path in JSON_FILES:
        compare_json(rev, path)


if __name__ == "__main__":
    main()
