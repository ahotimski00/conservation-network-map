"""Expected results for the BigQuery queries, computed in DuckDB, and a check of BigQuery's answers.

The four non-spatial queries in sql/bigquery/queries.sql run unchanged in DuckDB (the store's catalog
is named `cnm`, like the BigQuery dataset). The polygon query uses BigQuery GEOGRAPHY functions, so its
expected answer comes from the same intersection done in DuckDB, measured in EPSG:5070 (equal-area), as
the MCP tool does. This script writes, for each query:
  outputs/bq_expected/<query>.csv   the DuckDB result (the expected answer)
  outputs/bq_expected/<query>.sql   the BigQuery query with its parameters filled in, ready to paste
and outputs/bq_expected/load.sql (sql/bigquery/load.sql for your dataset name).

Step 1, before BigQuery (pass --dataset if your dataset is not named cnm):
    uv run python scripts/bq_expected_results.py --dataset my_parquet_dataset
Step 2, in the BigQuery console: run load.sql once (needs the parcels and counties tables), then each
<query>.sql; Save results > CSV (local file) as <query>.csv in one folder (for example outputs/bq_actual/).
Step 3, compare:
    uv run python scripts/bq_expected_results.py --compare outputs/bq_actual

Non-spatial rows are compared as sets (ORDER BY ties and NULL ordering differ between engines) and
numbers must agree to 6 significant digits. Polygon rows are matched by holder and holding type, and
acres must agree within 1% (or 0.5 acre): BigQuery measures area on the sphere, DuckDB in EPSG:5070.
"""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
from typing import Any

from cnm import db

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql" / "bigquery"
SQL_FILE = SQL_DIR / "queries.sql"
OUT = ROOT / "outputs" / "bq_expected"
# Same parameters as tests/test_bigquery_sql.py: Forest Society of Maine; Downeast Salmon Federation and
# Atlantic Salmon Federation; Hancock County. The polygon is the box around Mount Desert Island used by
# eval question q08.
PARAMS = {"org": "ein:020413555", "org_a": "ein:010532938", "org_b": "ein:132618801", "county": "Hancock",
          "wkt": "POLYGON((-68.45 44.22, -68.17 44.22, -68.17 44.45, -68.45 44.45, -68.45 44.22))"}
POLYGON = "organizations_in_area_polygon"
# DuckDB version of the polygon query: same intersection, area in EPSG:5070 (as the MCP tool measures it).
POLYGON_DUCKDB = """
SELECT o.name, h.holding,
       SUM(ST_Area(ST_Transform(ST_Intersection(p.geom, ST_GeomFromText($wkt)), 'EPSG:4326', 'EPSG:5070',
                                always_xy := true))) / 4046.8564224 AS acres
FROM parcels p
JOIN parcel_holders h USING (parcel_id)
JOIN organizations o USING (node_id)
WHERE ST_Intersects(p.geom, ST_GeomFromText($wkt))
GROUP BY 1, 2
ORDER BY acres DESC
"""
ACRE_TOL, ACRE_ABS = 0.01, 0.5


def statements() -> dict[str, str]:
    """Every named statement in queries.sql; the name comes from the '-- name: ...' line above each."""
    out: dict[str, str] = {}
    for chunk in SQL_FILE.read_text().split(";"):
        lines = chunk.strip().splitlines()
        # The comment line nearest the query names it (the file's own header comes earlier in the first chunk).
        header = next((ln for ln in reversed(lines) if re.match(r"-- \w[\w ()]*: ", ln)), None)
        body = "\n".join(ln for ln in lines if not ln.strip().startswith("--")).strip()
        if body and header is not None:
            out[re.sub(r"[^a-z0-9]+", "_", header[3:].split(":")[0].lower()).strip("_")] = body
    return out


def queries() -> dict[str, str]:
    """The non-spatial statements, which run unchanged in DuckDB."""
    return {k: v for k, v in statements().items() if "ST_" not in v and "GEOGRAPHY" not in v}


def fill(sql: str, dataset: str = "cnm") -> str:
    """Replace @params with quoted literals and the cnm dataset with `dataset` (for pasting into BigQuery)."""
    sql = re.sub(r"\bcnm\.", f"{dataset}.", sql)
    return re.sub(r"@(\w+)", lambda m: "'" + PARAMS[m.group(1)].replace("'", "''") + "'", sql)


def norm(value: Any) -> str:
    """One comparable spelling per value: numbers to 6 significant digits, empty for NULL."""
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.6g}"
    except (TypeError, ValueError):
        return str(value)


def write_csv(path: Path, cols: list[str], rows: list[Any]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerows(rows)


def run_expected(dataset: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = db.connect(read_only=True)
    try:
        for name, sql in queries().items():
            used = sorted(set(re.findall(r"@(\w+)", sql)))
            cur = con.execute(re.sub(r"@(\w+)", r"$\1", sql), {k: PARAMS[k] for k in used})
            cols, rows = [d[0] for d in cur.description], cur.fetchall()
            write_csv(OUT / f"{name}.csv", cols, rows)
            (OUT / f"{name}.sql").write_text(fill(sql, dataset) + ";\n")
            print(f"{name}: {len(rows)} rows, columns {', '.join(cols)}")
        cur = con.execute(POLYGON_DUCKDB, {"wkt": PARAMS["wkt"]})
        cols, rows = [d[0] for d in cur.description], cur.fetchall()
        write_csv(OUT / f"{POLYGON}.csv", cols, rows)
        (OUT / f"{POLYGON}.sql").write_text(fill(statements()[POLYGON], dataset) + ";\n")
        print(f"{POLYGON}: {len(rows)} rows (acres in EPSG:5070), columns {', '.join(cols)}")
    finally:
        con.close()
    (OUT / "load.sql").write_text(fill((SQL_DIR / "load.sql").read_text(), dataset))
    print(f"wrote {OUT}/<query>.csv (expected), <query>.sql and load.sql for dataset '{dataset}'")


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        raise SystemExit(f"{path} is empty; save the BigQuery result again with its header row.")
    return rows[0], rows[1:]


def compare_exact(name: str, exp_path: Path, act_path: Path) -> bool:
    exp_cols, exp_rows = read_csv(exp_path)
    act_cols, act_rows = read_csv(act_path)
    exp = sorted(tuple(norm(v) for v in r) for r in exp_rows)
    act = sorted(tuple(norm(v) for v in r) for r in act_rows)
    if exp_cols != act_cols:
        print(f"{name}: FAIL columns differ: expected {exp_cols}, got {act_cols}")
        return False
    if exp != act:
        only_exp, only_act = sorted(set(exp) - set(act)), sorted(set(act) - set(exp))
        print(f"{name}: FAIL {len(exp)} rows expected, {len(act)} from BigQuery; "
              f"{len(only_exp)} only in DuckDB, {len(only_act)} only in BigQuery")
        for r in only_exp[:3]:
            print(f"    DuckDB only:   {r}")
        for r in only_act[:3]:
            print(f"    BigQuery only: {r}")
        return False
    print(f"{name}: PASS ({len(exp)} rows match)")
    return True


def compare_polygon(exp_path: Path, act_path: Path) -> bool:
    """Same holders and holding types; acres within ACRE_TOL (sphere vs EPSG:5070)."""
    _, exp_rows = read_csv(exp_path)
    _, act_rows = read_csv(act_path)
    exp = {(r[0], r[1]): float(r[2]) for r in exp_rows}
    act = {(r[0], r[1]): float(r[2]) for r in act_rows}
    if set(exp) != set(act):
        print(f"{POLYGON}: FAIL holders differ; only in DuckDB {sorted(set(exp) - set(act))[:3]}, "
              f"only in BigQuery {sorted(set(act) - set(exp))[:3]}")
        return False
    worst = max(exp, key=lambda k: abs(act[k] - exp[k]) / max(exp[k], 1e-9))
    rel = abs(act[worst] - exp[worst]) / max(exp[worst], 1e-9)
    off = [k for k in exp if abs(act[k] - exp[k]) > max(ACRE_TOL * exp[k], ACRE_ABS)]
    total_e, total_a = sum(exp.values()), sum(act.values())
    detail = (f"{len(exp)} holder rows; total {total_a:,.1f} acres in BigQuery vs {total_e:,.1f} in DuckDB "
              f"({(total_a - total_e) / total_e:+.3%}); largest difference {rel:.3%} ({worst[0]}, {worst[1]})")
    if off:
        print(f"{POLYGON}: FAIL {len(off)} rows outside {ACRE_TOL:.0%}: {detail}")
        return False
    print(f"{POLYGON}: PASS within {ACRE_TOL:.0%}: {detail}")
    return True


def compare(actual_dir: Path) -> None:
    names = [*queries(), POLYGON]
    failures = 0
    for name in names:
        exp_path, act_path = OUT / f"{name}.csv", actual_dir / f"{name}.csv"
        if not exp_path.exists():
            raise SystemExit("Run without --compare first to write the expected results.")
        if not act_path.exists():
            print(f"{name}: MISSING {act_path}")
            failures += 1
            continue
        ok = compare_polygon(exp_path, act_path) if name == POLYGON else compare_exact(name, exp_path, act_path)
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
