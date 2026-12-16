-- Queries matching the MCP tools, in BigQuery SQL. Parameters: @org, @org_a, @org_b (node ids such as
-- 'ein:237099105'), @county ('Hancock'), @wkt (a POLYGON in longitude latitude order).

-- get_partners: every organization linked to @org, by link type
SELECT
  IF(e.source = @org, e.target, e.source) AS partner_id,
  o.name AS partner,
  e.edge_type,
  CASE WHEN NOT e.directed THEN 'shared' WHEN e.source = @org THEN 'outgoing' ELSE 'incoming' END AS direction,
  COUNT(*) AS records, SUM(e.amount_usd) AS dollars, MIN(e.year) AS year_min, MAX(e.year) AS year_max,
  ANY_VALUE(e.agg_id) AS link_id
FROM cnm.evidence e
JOIN cnm.organizations o ON o.node_id = IF(e.source = @org, e.target, e.source)
WHERE e.source = @org OR e.target = @org
GROUP BY 1, 2, 3, 4
ORDER BY dollars DESC;

-- shared_funders: money sources (grants, federal awards, subawards) that reached both organizations
WITH money AS (
  SELECT source AS funder_id, target AS recipient_id, amount_usd
  FROM cnm.evidence
  WHERE edge_type IN ('grant', 'federal_award', 'federal_subaward') AND target IN (@org_a, @org_b)
)
SELECT f.name AS funder,
       SUM(IF(recipient_id = @org_a, amount_usd, 0)) AS to_a,
       SUM(IF(recipient_id = @org_b, amount_usd, 0)) AS to_b
FROM money JOIN cnm.organizations f ON f.node_id = money.funder_id
GROUP BY funder
HAVING COUNTIF(recipient_id = @org_a) > 0 AND COUNTIF(recipient_id = @org_b) > 0
ORDER BY to_a + to_b DESC;

-- organizations_in_area (county): acres precomputed in EPSG:5070 by cnm db
SELECT o.name, o.node_type, COUNT(DISTINCT h.parcel_id) AS parcels, SUM(c.acres_in_county) AS acres
FROM cnm.parcel_counties c
JOIN cnm.parcel_holders h USING (parcel_id)
JOIN cnm.organizations o USING (node_id)
WHERE c.county = @county
GROUP BY 1, 2
ORDER BY acres DESC
LIMIT 25;

-- organizations_in_area (polygon): geodesic area on the sphere, so acres differ slightly from DuckDB's EPSG:5070
SELECT o.name, h.holding,
       SUM(ST_AREA(ST_INTERSECTION(p.geom, ST_GEOGFROMTEXT(@wkt)))) / 4046.8564224 AS acres
FROM cnm.parcels_geo p
JOIN cnm.parcel_holders h USING (parcel_id)
JOIN cnm.organizations o USING (node_id)
WHERE ST_INTERSECTS(p.geom, ST_GEOGFROMTEXT(@wkt))
GROUP BY 1, 2
ORDER BY acres DESC;

-- federal_awards: prime awards received by @org, by agency and program (subawards are a separate query)
SELECT a.name AS agency, e.program, SUM(e.amount_usd) AS dollars, COUNT(*) AS awards
FROM cnm.evidence e JOIN cnm.organizations a ON a.node_id = e.source
WHERE e.edge_type = 'federal_award' AND e.target = @org
GROUP BY 1, 2
ORDER BY dollars DESC;
