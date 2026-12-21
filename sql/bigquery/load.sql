-- Run once after uploading the Parquet files from outputs/bq/ into a dataset named cnm.
-- Turns WKT text into GEOGRAPHY; make_valid repairs rings that are valid in planar terms but not on the sphere.
CREATE OR REPLACE TABLE cnm.parcels_geo AS
SELECT * EXCEPT (geom_wkt), ST_GEOGFROMTEXT(geom_wkt, make_valid => TRUE) AS geom
FROM cnm.parcels;

CREATE OR REPLACE TABLE cnm.counties_geo AS
SELECT name, ST_GEOGFROMTEXT(geom_wkt, make_valid => TRUE) AS geom
FROM cnm.counties;

-- The agent's federal_awards tool reads this view (same definition as the DuckDB store's).
CREATE OR REPLACE VIEW cnm.awards AS
SELECT e.edge_id, e.agg_id, e.edge_type, e.source AS payer_id, sp.name AS payer,
       e.target AS recipient_id, rc.name AS recipient, e.year AS fiscal_year, e.amount_usd,
       e.program, e.place, e.source_name, e.source_url, e.source_record_id
FROM cnm.evidence e
JOIN cnm.organizations sp ON sp.node_id = e.source
JOIN cnm.organizations rc ON rc.node_id = e.target
WHERE e.edge_type IN ('federal_award', 'federal_subaward');
