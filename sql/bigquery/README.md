# Running the queries in the BigQuery sandbox

The BigQuery sandbox is free and needs only a Google account: no billing account, 10 GB of storage, 1 TB of queries a month. Tables in the sandbox expire after 60 days, so reload them when you need them again. These steps have not been run against a live sandbox yet.

1. `uv run cnm db && uv run cnm export-bq` writes one Parquet file per table to `outputs/bq/` (about 10 MB in all). Geometry is WKT text in a `geom_wkt` column.
2. In the BigQuery console, create a dataset named `cnm` (location US).
3. For each file in `outputs/bq/`: the dataset's menu, Create table, Source "Upload", format Parquet, table name = file name without `.parquet`. Every file is under the console's 100 MB upload limit.
4. Run [load.sql](load.sql) once to turn the WKT columns into `GEOGRAPHY`.
5. Run any query in [queries.sql](queries.sql). Set the query parameters in the console's Query settings, or replace `@org` and the others with literal values.

## What carries over and what doesn't

The non-spatial queries are the same SQL the MCP tools run against DuckDB, with table names prefixed by the dataset. County acreage is precomputed in `parcel_counties`, so it carries over as is. Ad hoc polygon queries differ: DuckDB projects to EPSG:5070 (equal-area) and measures there, while BigQuery's `GEOGRAPHY` measures area on the sphere. Expect small differences in acres; the parcel table's `acres` column (EPSG:5070) is the reference.
