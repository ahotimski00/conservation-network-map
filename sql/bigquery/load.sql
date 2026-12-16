-- Run once after uploading the Parquet files from outputs/bq/ into a dataset named cnm.
-- Turns WKT text into GEOGRAPHY; make_valid repairs rings that are valid in planar terms but not on the sphere.
CREATE OR REPLACE TABLE cnm.parcels_geo AS
SELECT * EXCEPT (geom_wkt), ST_GEOGFROMTEXT(geom_wkt, make_valid => TRUE) AS geom
FROM cnm.parcels;

CREATE OR REPLACE TABLE cnm.counties_geo AS
SELECT name, ST_GEOGFROMTEXT(geom_wkt, make_valid => TRUE) AS geom
FROM cnm.counties;
