# Running the queries in the BigQuery sandbox

## Scripted load (recommended)

```bash
uv sync --extra bq
gcloud auth application-default login
gcloud auth application-default set-quota-project YOUR_PROJECT
uv run cnm load-bq --project YOUR_PROJECT            # dataset cnm, location US by default
```

`cnm load-bq` (code in `src/cnm/bq.py`) exports the store, creates the dataset if missing, loads `organizations`, `evidence`, `parcel_holders`, `parcel_counties`, `parcels` and `counties` as Parquet with each table replaced, runs `load.sql`, and runs 19 checks: rows loaded and queryable for each table, the two `GEOGRAPHY` tables complete with no empty geometries, the four non-spatial queries matching DuckDB exactly, and the polygon query matching holder for holder with acres within 1%. It exits with an error if any check fails. The live test does the same in a throwaway dataset and deletes it afterward:

```bash
CNM_BQ_PROJECT=YOUR_PROJECT uv run pytest -m bigquery tests/test_bigquery_live.py -q -s
```

Last run 2026-12-20: 19 of 19 checks passed.

## By hand in the console

The BigQuery sandbox is free and needs only a Google account: no billing account, 10 GB of storage, 1 TB of queries a month. Tables in the sandbox expire after 60 days, so reload them when you need them again. Run on 2026-12-20 in a free-trial project (dataset named `my_parquet_dataset`): steps 1 to 5 for `organizations`, `evidence`, `parcel_holders`, `parcel_counties`, `parcels` and `counties`. `load.sql` built `parcels_geo` (10,451 parcels) and `counties_geo` (16 counties) with no empty geometries, the same counts as DuckDB. The four non-spatial queries matched DuckDB exactly, and the polygon query returned the same 16 holder rows with total acres 0.2% lower (sphere versus EPSG:5070; largest gap 0.09 acre on a 4-acre row). See below.

1. `uv run cnm db && uv run cnm export-bq` writes one Parquet file per table to `outputs/bq/` (about 10 MB in all). Geometry is WKT text in a `geom_wkt` column.
2. In the BigQuery console, create a dataset named `cnm` (location US).
3. For each file in `outputs/bq/`: the dataset's menu, Create table, Source "Upload", format Parquet, table name = file name without `.parquet`. Every file is under the console's 100 MB upload limit.
4. Run [load.sql](load.sql) once to turn the WKT columns into `GEOGRAPHY`.
5. Run any query in [queries.sql](queries.sql). Set the query parameters in the console's Query settings, or replace `@org` and the others with literal values.

## Check the results against DuckDB

`scripts/bq_expected_results.py` runs the four non-spatial queries in DuckDB, and the polygon query's intersection in DuckDB measured in EPSG:5070, and writes for each one the expected result (`outputs/bq_expected/<query>.csv`) and the query with its parameters filled in (`<query>.sql`), ready to paste into the console, plus `load.sql`. Pass `--dataset NAME` if your dataset isn't named `cnm`. The four non-spatial queries need only the `organizations`, `evidence`, `parcel_holders` and `parcel_counties` tables; the polygon query also needs `parcels` and `load.sql`.

```bash
uv run python scripts/bq_expected_results.py
```

Run each `<query>.sql` in BigQuery, save the result with Save results, CSV (local file), as `<query>.csv` in one folder, then:

```bash
uv run python scripts/bq_expected_results.py --compare outputs/bq_actual
```

Non-spatial rows are compared as sets (row order and NULL ordering differ between engines), and numbers must agree to 6 significant digits. Polygon rows are matched by holder and holding type, and acres must agree within 1% or 0.5 acre.

## What carries over and what doesn't

The non-spatial queries are the same SQL the MCP tools run against DuckDB, with table names prefixed by the dataset. County acreage is precomputed in `parcel_counties`, so it carries over as is. Ad hoc polygon queries differ: DuckDB projects to EPSG:5070 (equal-area) and measures there, while BigQuery's `GEOGRAPHY` measures area on the sphere. Expect small differences in acres; the parcel table's `acres` column (EPSG:5070) is the reference.
