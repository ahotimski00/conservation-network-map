"""Expected results for the BigQuery queries, computed in DuckDB, and a check of BigQuery's answers.

The four non-spatial queries in sql/bigquery/queries.sql run unchanged in DuckDB (the store's catalog
is named `cnm`, like the BigQuery dataset). This script runs them with fixed parameters and writes,
for each query:
  outputs/bq_expected/<query>.csv   the DuckDB result (the expected answer)
  outputs/bq_expected/<query>.sql   the same query with the parameters filled in, ready to paste
                                    into the BigQuery console (no query parameters to set)

Step 1, before BigQuery:
    uv run python scripts/bq_expected_results.py
Step 2, in the BigQuery console: run each <query>.sql, then Save results > CSV (local file), and save
the file as <query>.csv in a folder of your choice (for example outputs/bq_actual/).
Step 3, compare:
    uv run python scripts/bq_expected_results.py --compare outputs/bq_actual

Rows are compared as sets (ORDER BY ties and NULL ordering differ between engines); numbers must agree
to 6 significant digits. The spatial polygon query is skipped: BigQuery measures area on the sphere,
DuckDB in EPSG:5070, so its acres differ by design.
"""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
from typing import Any

from cnm import db

ROOT = Path(__file__).resolve().parents[1]
SQL_FILE = ROOT / "sql" / "bigquery" / "queries.sql"
OUT = ROOT / "outputs" / "bq_expected"
# Same parameters as tests/test_bigquery_sql.py: Forest Society of Maine; Downeast Salmon Federation and
# Atlantic Salmon Federation; Hancock County.
PARAMS = {"org": "ein:020413555", "org_a": "ein:010532938", "org_b": "ein:132618801", "county": "Hancock"}


def queries() -> dict[str, str]:
    """Named non-spatial statements from queries.sql; the name comes from the '-- name: ...' line above each."""
    out: dict[str, str] = {}
    for chunk in SQL_FILE.read_text().split(";"):
        lines = chunk.strip().splitlines()
        # The comment line nearest the query names it (the file's own header comes earlier in the first chunk).
        header = next((ln for ln in reversed(lines) if re.match(r"-- \w[\w ()]*: ", ln)), None)
        body = "\n".join(ln for ln in lines if not ln.strip().startswith("--")).strip()
        if not body or header is None or "ST_" in body or "GEOGRAPHY" in body:
            continue
        name = re.sub(r"[^a-z0-9]+", "_", header[3:].split(":")[0].lower()).strip("_")
        out[name] = body
    return out


def fill(sql: str) -> str:
    """Replace @params with quoted literals (for pasting into BigQuery)."""
    return re.sub(r"@(\w+)", lambda m: "'" + PARAMS[m.group(1)].replace("'", "''") + "'", sql)


def norm(value: Any) -> str:
    """One comparable spelling per value: numbers to 6 significant digits, empty for NULL."""
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.6g}"
    except (TypeError, ValueError):
        return str(value)


def run_expected() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = db.connect(read_only=True)
    try:
        for name, sql in queries().items():
            used = sorted(set(re.findall(r"@(\w+)", sql)))
            cur = con.execute(re.sub(r"@(\w+)", r"$\1", sql), {k: PARAMS[k] for k in used})
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
            with (OUT / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(cols)
                w.writerows(rows)
            (OUT / f"{name}.sql").write_text(fill(sql) + ";\n")
            print(f"{name}: {len(rows)} rows, columns {', '.join(cols)}")
    finally:
        con.close()
    print(f"wrote {OUT}/<query>.csv (expected) and <query>.sql (paste into BigQuery)")


def read_rows(path: Path) -> tuple[list[str], list[tuple[str, ...]]]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        raise SystemExit(f"{path} is empty; save the BigQuery result again with its header row.")
    return rows[0], sorted(tuple(norm(v) for v in r) for r in rows[1:])


def compare(actual_dir: Path) -> None:
    failures = 0
    for name in queries():
        exp_path, act_path = OUT / f"{name}.csv", actual_dir / f"{name}.csv"
        if not exp_path.exists():
            raise SystemExit("Run without --compare first to write the expected results.")
        if not act_path.exists():
            print(f"{name}: MISSING {act_path}")
            failures += 1
            continue
        exp_cols, exp = read_rows(exp_path)
        act_cols, act = read_rows(act_path)
        if exp_cols != act_cols:
            print(f"{name}: FAIL columns differ: expected {exp_cols}, got {act_cols}")
            failures += 1
        elif exp != act:
            only_exp, only_act = sorted(set(exp) - set(act)), sorted(set(act) - set(exp))
            print(f"{name}: FAIL {len(exp)} rows expected, {len(act)} from BigQuery; "
                  f"{len(only_exp)} only in DuckDB, {len(only_act)} only in BigQuery")
            for r in only_exp[:3]:
                print(f"    DuckDB only:   {r}")
            for r in only_act[:3]:
                print(f"    BigQuery only: {r}")
            failures += 1
        else:
            print(f"{name}: PASS ({len(exp)} rows match)")
    print("All queries match." if not failures else f"{failures} of {len(queries())} queries did not match.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--compare", type=Path, help="folder of CSVs saved from BigQuery, one per query")
    args = ap.parse_args()
    if args.compare:
        compare(args.compare)
    else:
        run_expected()


if __name__ == "__main__":
    main()
