"""Print a compact health check of data/processed/cnm.duckdb: build info, geometry repairs,
anchors, county coverage and acreage agreement. Run after `uv run cnm db`."""

from __future__ import annotations

from cnm import db


def main() -> None:
    con = db.connect()
    for key, value in con.execute("SELECT key, value FROM build_info ORDER BY key").fetchall():
        print(f"{key:24} {value}")
    print()
    checks = {
        "organizations with land anchor": "SELECT count(anchor_lon) FROM organizations",
        "evidence rows without a link id": "SELECT count(*) FROM evidence WHERE agg_id IS NULL",
        "parcels with no county overlap": """SELECT count(*) FROM parcels p
            WHERE NOT EXISTS (SELECT 1 FROM parcel_counties c WHERE c.parcel_id = p.parcel_id)""",
        "acres in parcels with no county": """SELECT round(sum(acres)) FROM parcels p
            WHERE NOT EXISTS (SELECT 1 FROM parcel_counties c WHERE c.parcel_id = p.parcel_id)""",
        "acres total (EPSG:5070)": "SELECT round(sum(acres)) FROM parcels",
        "acres total (layer GIS_ACRES)": "SELECT round(sum(gis_acres)) FROM parcels",
        "acres split across counties": "SELECT round(sum(acres_in_county)) FROM parcel_counties",
        "parcels in 2+ counties": """SELECT count(*) FROM (SELECT parcel_id FROM parcel_counties
            GROUP BY 1 HAVING count(*) > 1)""",
    }
    for label, sql in checks.items():
        row = con.execute(sql).fetchone()
        print(f"{label:34} {row[0] if row else None}")


if __name__ == "__main__":
    main()
