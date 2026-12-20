"""Expected results for the BigQuery queries, computed in DuckDB, and a check of results saved by hand.

For a scripted load and check, use `uv run cnm load-bq` instead. This script is for running the queries
in the BigQuery console yourself. It writes, for each query in sql/bigquery/queries.sql:
  outputs/bq_expected/<query>.csv   the DuckDB result (the expected answer)
  outputs/bq_expected/<query>.sql   the BigQuery query with its parameters filled in, ready to paste
and outputs/bq_expected/load.sql (sql/bigquery/load.sql for your dataset name).

Step 1 (pass --dataset if your dataset is not named cnm):
    uv run python scripts/bq_expected_results.py --dataset my_parquet_dataset
Step 2, in the BigQuery console: run load.sql once (needs the parcels and counties tables), then each
<query>.sql; Save results > CSV (local file) as <query>.csv in one folder (for example outputs/bq_actual/).
Step 3, compare:
    uv run python scripts/bq_expected_results.py --compare outputs/bq_actual

The comparison rules are in cnm.bq: non-spatial rows must match as sets to 6 significant digits;
polygon rows must match holder for holder, with acres within 1% or 0.5 acre.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

from cnm import bq

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs" / "bq_expected"


def write_csv(path: Path, cols: list[str], rows: list[Any]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerows(rows)


def read_csv(path: Path) -> tuple[list[str], list[tuple[str, ...]]]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        raise SystemExit(f"{path} is empty; save the BigQuery result again with its header row.")
    return rows[0], [tuple(r) for r in rows[1:]]


def run_expected(dataset: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sqls = bq.statements()
    for name, (cols, rows) in bq.expected().items():
        write_csv(OUT / f"{name}.csv", cols, rows)
        (OUT / f"{name}.sql").write_text(bq.fill(sqls[name], dataset) + ";\n")
        print(f"{name}: {len(rows)} rows, columns {', '.join(cols)}")
    (OUT / "load.sql").write_text(bq.with_dataset(bq.LOAD_SQL.read_text(), dataset))
    print(f"wrote {OUT}/<query>.csv (expected), <query>.sql and load.sql for dataset '{dataset}'")


def compare(actual_dir: Path) -> None:
    names = list(bq.statements())
    failures = 0
    for name in names:
        exp_path, act_path = OUT / f"{name}.csv", actual_dir / f"{name}.csv"
        if not exp_path.exists():
            raise SystemExit("Run without --compare first to write the expected results.")
        if not act_path.exists():
            print(f"{name}: MISSING {act_path}")
            failures += 1
            continue
        exp_cols, exp_rows = read_csv(exp_path)
        act_cols, act_rows = read_csv(act_path)
        ok, detail = (bq.compare_polygon(exp_rows, act_rows) if name == bq.POLYGON
                      else bq.compare_exact(exp_cols, exp_rows, act_cols, act_rows))
        print(f"{name}: {'PASS' if ok else 'FAIL'} ({detail})")
        failures += not ok
    print("All queries match." if not failures else f"{failures} of {len(names)} queries did not match.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--compare", type=Path, help="folder of CSVs saved from BigQuery, one per query")
    ap.add_argument("--dataset", default="cnm", help="BigQuery dataset name for the pasteable SQL (default cnm)")
    args = ap.parse_args()
    if args.compare:
        compare(args.compare)
    else:
        run_expected(args.dataset)


if __name__ == "__main__":
    main()
