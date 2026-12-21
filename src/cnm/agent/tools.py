"""The agent's tools as plain functions over a Store, so they are testable without MCP.

Every function is read-only, returns a JSON-ready dict, caps list lengths (with `truncated`),
and raises ToolInputError with a fixable message when the input is wrong. Dollar amounts are
USD as recorded; areas are acres computed in EPSG:5070 (equal-area) unless a field says otherwise.
SQL is written once for both backends; where DuckDB and BigQuery differ the Store's `dialect` picks the
variant (GROUP BY uses column positions, which both accept).
"""

from __future__ import annotations

import re
from typing import Any

from cnm.agent.errors import ToolInputError
from cnm.agent.store import Store

EDGE_TYPES = ("grant", "federal_award", "federal_subaward", "co_held_easement", "related_org", "coalition_member",
              "data_sharing")
MONEY_TYPES = ("grant", "federal_award", "federal_subaward")
NODE_TYPES = ("nonprofit", "funder", "federal_agency", "state_local_agency", "tribal_nation", "coalition", "dataset")
HOLDINGS = ("any", "fee", "easement")
# Award years: awards with activity in FY2015 to FY2026, dated by first obligation (tests pin this to the data).
FY_MIN, FY_MAX = 2008, 2026
MAX_LIMIT = 100
MAX_POLYGON_VERTICES = 2000

ORG_FIELDS = ["node_id", "name", "node_type", "ein", "city", "state", "ntee", "form_type", "fiscal_year", "revenue",
              "expenses", "assets", "size_basis", "accredited", "first_accredited", "is_core", "in_region",
              "acres_fee", "acres_easement", "acres_other", "parcels", "new_parcels", "new_acres", "not_in_padus",
              "degree", "betweenness", "community", "bridge_score", "is_isolate", "dollars_in", "dollars_out",
              "in_region_dollars", "website", "url"]


# Parcels inside a lon/lat polygon, with the acres of each inside it. DuckDB measures in EPSG:5070 (equal-area);
# BigQuery measures GEOGRAPHY on the sphere, about 0.2% apart for Maine (checked by `cnm load-bq`).
POLYGON_AREA = {
    "duckdb": """
        SELECT p.parcel_id,
               ST_Area(ST_Transform(ST_Intersection(p.geom, a.g), 'EPSG:4326', 'EPSG:5070', always_xy := true))
                 / 4046.8564224 AS acres_in_area
        FROM parcels p, (SELECT ST_GeomFromText(?) AS g) a
        WHERE ST_Intersects(p.geom, a.g)
    """,
    "bigquery": """
        SELECT p.parcel_id, ST_AREA(ST_INTERSECTION(p.geom, a.g)) / 4046.8564224 AS acres_in_area
        FROM parcels_geo p, (SELECT ST_GEOGFROMTEXT(?) AS g) a
        WHERE ST_INTERSECTS(p.geom, a.g)
    """,
}
# Validity, size, bounds and overlap with Maine of a user's polygon. BigQuery has no ST_IsValid: an invalid
# ring makes SAFE.ST_GEOGFROMTEXT return NULL instead.
POLYGON_INFO = {
    "duckdb": """
        SELECT ST_IsValid(g) AS valid,
               ST_Area(ST_Transform(g, 'EPSG:4326', 'EPSG:5070', always_xy := true)) / 4046.8564224 AS acres,
               ST_XMin(g) AS xmin, ST_YMin(g) AS ymin, ST_XMax(g) AS xmax, ST_YMax(g) AS ymax,
               (SELECT bool_or(ST_Intersects(g, geom)) FROM counties) AS touches_maine
        FROM (SELECT ST_GeomFromText(?) AS g)
    """,
    "bigquery": """
        SELECT g IS NOT NULL AS valid, ST_AREA(g) / 4046.8564224 AS acres,
               ST_BOUNDINGBOX(g).xmin AS xmin, ST_BOUNDINGBOX(g).ymin AS ymin,
               ST_BOUNDINGBOX(g).xmax AS xmax, ST_BOUNDINGBOX(g).ymax AS ymax,
               EXISTS (SELECT 1 FROM counties_geo c WHERE ST_INTERSECTS(c.geom, g)) AS touches_maine
        FROM (SELECT SAFE.ST_GEOGFROMTEXT(?) AS g)
    """,
}


def _clean(v: Any) -> Any:
    if isinstance(v, float):
        return None if v != v else round(v, 2)  # NaN -> None
    return v


def _clean_row(r: dict[str, Any]) -> dict[str, Any]:
    return {k: _clean(v) for k, v in r.items()}


def _limit(limit: int) -> int:
    if limit < 1:
        raise ToolInputError("limit must be at least 1.")
    return min(limit, MAX_LIMIT)


def _capped(rows: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], bool]:
    return [_clean_row(r) for r in rows[:limit]], len(rows) > limit


def _years(year_from: int | None, year_to: int | None) -> tuple[int, int]:
    lo, hi = year_from or 1900, year_to or 2100
    if lo > hi:
        raise ToolInputError(f"year_from ({lo}) is after year_to ({hi}).")
    return lo, hi


def _edge_types(edge_types: list[str] | None) -> list[str]:
    if not edge_types:
        return list(EDGE_TYPES)
    bad = [t for t in edge_types if t not in EDGE_TYPES]
    if bad:
        raise ToolInputError(f"Unknown edge type(s) {bad}. Use any of: {', '.join(EDGE_TYPES)}.")
    return edge_types


def _ref(s: Store, node_id: str) -> dict[str, str]:
    return {"id": node_id, "name": s.name(node_id)}


# ---------------------------------------------------------------------------------------- tools
def search_organizations(s: Store, query: str, node_type: str | None = None, county: str | None = None,
                         limit: int = 10) -> dict[str, Any]:
    """Find organizations by name, optionally only one type or only those holding land in a county."""
    limit = _limit(limit)
    if node_type and node_type not in NODE_TYPES:
        raise ToolInputError(f"Unknown node_type '{node_type}'. Use one of: {', '.join(NODE_TYPES)}.")
    county_name = _county(s, county) if county else None
    ranked = s.candidates(query, limit=200) if query.strip() else [(k, 100.0) for k in s._names]
    ids = [k for k, score in ranked if score >= 60]
    if not ids:
        return {"query": query, "results": [], "note": "No organization name is close to this query."}
    sql = f"""
        SELECT node_id, name, node_type, city, state, form_type, revenue, acres_fee + acres_easement AS acres,
               degree
        FROM organizations
        WHERE {s.in_list("node_id")}
          {"AND node_type = ?" if node_type else ""}
          {"AND node_id IN (SELECT h.node_id FROM parcel_holders h JOIN parcel_counties c USING (parcel_id) "
           "WHERE c.county = ?)" if county_name else ""}
    """
    params: list[Any] = [ids] + ([node_type] if node_type else []) + ([county_name] if county_name else [])
    found = {r["node_id"]: r for r in s.rows(sql, params)}
    score = dict(ranked)
    ordered = sorted(found.values(), key=lambda r: (-score[r["node_id"]], r["node_id"]))
    for r in ordered:
        r["match_score"] = round(score[r["node_id"]], 1)
    results, truncated = _capped(ordered, limit)
    return {"query": query, "results": results, "truncated": truncated}


def get_organization(s: Store, org: str) -> dict[str, Any]:
    """Profile of one organization: size, land, accreditation, network position and link counts."""
    row = s.resolve(org)
    nid = row["node_id"]
    links = s.rows("""
        SELECT edge_type, count(*) AS records,
               count(DISTINCT CASE WHEN source = ? THEN target ELSE source END) AS partners,
               sum(amount_usd) AS dollars
        FROM evidence WHERE source = ? OR target = ? GROUP BY edge_type ORDER BY records DESC, edge_type
    """, [nid, nid, nid])
    counties = s.rows("""
        SELECT c.county, count(*) AS parcels, sum(c.acres_in_county) AS acres
        FROM parcel_holders h JOIN parcel_counties c USING (parcel_id)
        WHERE h.node_id = ? GROUP BY c.county ORDER BY acres DESC, c.county
    """, [nid])
    profile = _clean_row({k: row.get(k) for k in ORG_FIELDS})
    notes = []
    if row.get("is_isolate"):
        notes.append("No recorded link in any source: no public record of a connection, not proof of none.")
    if row.get("form_type") == "990N":
        notes.append("Files the 990-N postcard, so finances are not reported.")
    return {
        "organization": profile,
        "links_by_type": [_clean_row(r) for r in links],
        "land_by_county": [_clean_row(r) for r in counties],
        "notes": notes,
    }


def _direction_totals(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Rows, records, dollars and acres per direction, over every row (not just one page)."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = out.setdefault(r["direction"], {"rows": 0, "records": 0, "dollars": 0.0, "acres": 0.0})
        d["rows"] += 1
        d["records"] += r["records"]
        d["dollars"] += r["dollars"] or 0
        d["acres"] += r["acres"] or 0
    for d in out.values():
        d["dollars"], d["acres"] = round(d["dollars"], 2), round(d["acres"], 1)
    return out


def get_partners(s: Store, org: str, edge_types: list[str] | None = None, year_from: int | None = None,
                 year_to: int | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Every organization linked to `org`, one row per partner and link type, with dollars and record counts.

    Totals cover the whole filtered set; `offset` pages through the rows."""
    row = s.resolve(org)
    nid = row["node_id"]
    types = _edge_types(edge_types)
    lo, hi = _years(year_from, year_to)
    limit = _limit(limit)
    if offset < 0:
        raise ToolInputError("offset must be 0 or more.")
    dated = year_from is not None or year_to is not None
    rows = s.rows(f"""
        SELECT CASE WHEN e.source = ? THEN e.target ELSE e.source END AS partner_id,
               e.edge_type,
               CASE WHEN NOT e.directed THEN 'shared' WHEN e.source = ? THEN 'outgoing' ELSE 'incoming' END
                 AS direction,
               count(*) AS records, sum(e.amount_usd) AS dollars, sum(e.acres) AS acres,
               min(e.year) AS year_min, max(e.year) AS year_max, any_value(e.agg_id) AS link_id
        FROM evidence e
        WHERE (e.source = ? OR e.target = ?) AND {s.in_list("e.edge_type")}
          {"AND e.year BETWEEN ? AND ?" if dated else ""}
        GROUP BY 1, 2, 3
        ORDER BY dollars DESC NULLS LAST, records DESC, partner_id, edge_type, direction
    """, [nid, nid, nid, nid, types] + ([lo, hi] if dated else []))
    for r in rows:
        r["partner"] = s.name(r["partner_id"])
    partners, truncated = _capped(rows[offset:], limit)
    out: dict[str, Any] = {
        "organization": _ref(s, nid),
        "partner_count": len({r["partner_id"] for r in rows}),
        "totals_by_direction": _direction_totals(rows),
        "rows_total": len(rows),
        "offset": offset,
        "partners": partners,
        "truncated": truncated,
        "next_offset": offset + limit if truncated else None,
        "how_to_read": "direction: outgoing means money or a relation from this organization to the partner; "
                       "shared means co-held land. totals_by_direction covers every row, not only this page; "
                       "pass next_offset as offset for more rows. Pass link_id to explain_edge for the "
                       "records behind a row.",
    }
    if dated:
        out["note"] = "Year filter applied; co-held land and directory listings often have no year and drop out."
    return out


def shared_funders(s: Store, org_a: str, org_b: str, year_from: int | None = None,
                   year_to: int | None = None) -> dict[str, Any]:
    """Funders (grants, federal awards, federal subawards) that gave to both organizations."""
    a, b = s.resolve(org_a)["node_id"], s.resolve(org_b)["node_id"]
    if a == b:
        raise ToolInputError("org_a and org_b are the same organization.")
    lo, hi = _years(year_from, year_to)
    rows = s.rows("""
        WITH money AS (
            SELECT source AS funder_id, target AS recipient_id, edge_type, amount_usd, year
            FROM evidence
            WHERE edge_type IN ('grant', 'federal_award', 'federal_subaward')
              AND target IN (?, ?) AND coalesce(year, 0) BETWEEN ? AND ?
        )
        SELECT funder_id, recipient_id, edge_type, count(*) AS records, sum(amount_usd) AS dollars,
               min(year) AS year_min, max(year) AS year_max
        FROM money GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
    """, [a, b, lo if year_from else 0, hi])
    by_funder: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for r in rows:
        by_funder.setdefault(r["funder_id"], {a: [], b: []})[r["recipient_id"]].append(
            _clean_row({k: r[k] for k in ("edge_type", "records", "dollars", "year_min", "year_max")}))
    shared: list[dict[str, Any]] = [
        {"funder": _ref(s, f), "to_a": v[a], "to_b": v[b]}
        for f, v in by_funder.items() if v[a] and v[b]
    ]
    shared.sort(key=lambda x: -sum(float(g["dollars"] or 0) for g in [*x["to_a"], *x["to_b"]]))
    direct = s.rows("""
        SELECT source, target, edge_type, sum(amount_usd) AS dollars, count(*) AS records FROM evidence
        WHERE edge_type IN ('grant', 'federal_subaward')
          AND ((source = ? AND target = ?) OR (source = ? AND target = ?))
        GROUP BY 1, 2, 3
    """, [a, b, b, a])
    return {
        "org_a": _ref(s, a), "org_b": _ref(s, b),
        "shared_funders": shared,
        "funders_of_a_only": sum(1 for v in by_funder.values() if v[a] and not v[b]),
        "funders_of_b_only": sum(1 for v in by_funder.values() if v[b] and not v[a]),
        "direct_money_between_them": [_clean_row(r) for r in direct],
        "note": "Prime awards and subawards are listed separately and never added together. Grants come from "
                "990 Schedule I (over $5,000, full 990 filers only).",
    }


def _county(s: Store, county: str) -> str:
    name = re.sub(r"\s+county$", "", county.strip(), flags=re.IGNORECASE)
    names = [r["name"] for r in s.rows("SELECT name FROM counties ORDER BY name")]
    for n in names:
        if n.lower() == name.lower():
            return str(n)
    raise ToolInputError(f"'{county}' is not a Maine county. Use one of: {', '.join(names)}.")


def organizations_in_area(s: Store, county: str | None = None, polygon_wkt: str | None = None,
                          holding: str = "any", node_type: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Holders of mapped conserved land inside a Maine county or a WKT polygon (lon/lat, EPSG:4326)."""
    if bool(county) == bool(polygon_wkt):
        raise ToolInputError("Give exactly one of county or polygon_wkt.")
    if holding not in HOLDINGS:
        raise ToolInputError(f"holding must be one of {', '.join(HOLDINGS)}.")
    if node_type and node_type not in NODE_TYPES:
        raise ToolInputError(f"Unknown node_type '{node_type}'. Use one of: {', '.join(NODE_TYPES)}.")
    limit = _limit(limit)
    hold_sql = "" if holding == "any" else "AND h.holding = ?"
    hold_p: list[Any] = [] if holding == "any" else [holding]
    type_sql = "AND o.node_type = ?" if node_type else ""
    type_p: list[Any] = [node_type] if node_type else []

    if county:
        area = _county(s, county)
        area_cte = "SELECT parcel_id, acres_in_county AS acres_in_area FROM parcel_counties WHERE county = ?"
        area_p: list[Any] = [area]
        area_label: dict[str, Any] = {"county": area}
    else:
        area_label = _check_polygon(s, str(polygon_wkt))
        area_cte = POLYGON_AREA[s.dialect]
        area_p = [polygon_wkt]
    rows = s.rows(f"""
        WITH area AS ({area_cte})
        SELECT o.node_id, o.name, o.node_type, o.is_core, o.is_isolate,
               count(DISTINCT h.parcel_id) AS parcels,
               sum(a.acres_in_area) AS acres,
               sum(CASE WHEN h.holding = 'fee' THEN a.acres_in_area END) AS acres_fee,
               sum(CASE WHEN h.holding = 'easement' THEN a.acres_in_area END) AS acres_easement
        FROM area a
        JOIN parcel_holders h USING (parcel_id)
        JOIN organizations o USING (node_id)
        WHERE TRUE {hold_sql} {type_sql}
        GROUP BY 1, 2, 3, 4, 5
        ORDER BY acres DESC, node_id
    """, area_p + hold_p + type_p)
    total = s.one(f"WITH area AS ({area_cte}) SELECT count(*) AS parcels, sum(acres_in_area) AS acres FROM area",
                  area_p) or {}
    holders, truncated = _capped(rows, limit)
    return {
        "area": area_label,
        "holding": holding,
        "holder_count": len(rows),
        "holders": holders,
        "truncated": truncated,
        "area_totals": _clean_row(total),
        "note": ("Acres are clipped to the area in " + ("EPSG:5070" if county or s.dialect == "duckdb" else
                 "BigQuery's spherical geography (about 0.2% from EPSG:5070)")
                 + ". A co-held parcel counts toward each holder, so holder acres can sum to more than the area "
                 "total. Only parcels held by organizations in the network are included; towns are anonymized "
                 "in the state layer."),
    }


def _check_polygon(s: Store, wkt: str) -> dict[str, Any]:
    if not re.match(r"^\s*(MULTI)?POLYGON\s*\(", wkt, re.IGNORECASE):
        raise ToolInputError("polygon_wkt must be WKT POLYGON or MULTIPOLYGON in longitude latitude order (EPSG:4326).")
    if wkt.count(",") + 1 > MAX_POLYGON_VERTICES:
        raise ToolInputError(f"polygon_wkt has more than {MAX_POLYGON_VERTICES} vertices; simplify it.")
    try:
        info = s.one(POLYGON_INFO[s.dialect], [wkt])
    except Exception as exc:  # DuckDB parse error text is useful to the caller
        raise ToolInputError(f"polygon_wkt could not be read: {str(exc)[:200]}") from exc
    assert info is not None
    if not info["valid"]:
        raise ToolInputError("polygon_wkt is not a valid polygon (self-intersecting or unclosed ring).")
    if not (-180 <= info["xmin"] <= 180 and -90 <= info["ymin"] <= 90):
        raise ToolInputError("polygon_wkt coordinates look projected; give longitude latitude degrees.")
    if not info["touches_maine"]:
        raise ToolInputError(
            f"The polygon (lon {info['xmin']:.3f} to {info['xmax']:.3f}, lat {info['ymin']:.3f} to "
            f"{info['ymax']:.3f}) does not overlap Maine. Check that coordinates are longitude first."
        )
    return {"polygon_acres": round(info["acres"], 1),
            "bbox": [round(info[k], 5) for k in ("xmin", "ymin", "xmax", "ymax")]}


def federal_awards(s: Store, org: str, fy_from: int | None = None, fy_to: int | None = None,
                   include_subawards: bool = False) -> dict[str, Any]:
    """Federal conservation money for an organization (or from an agency), prime awards and subawards apart."""
    row = s.resolve(org)
    nid = row["node_id"]
    lo, hi = fy_from or FY_MIN, fy_to or FY_MAX
    if lo > hi or lo < FY_MIN or hi > FY_MAX:
        raise ToolInputError(f"Fiscal years must fall within FY{FY_MIN} to FY{FY_MAX} with fy_from <= fy_to.")

    def grouped(where: str, params: list[Any], by: str) -> list[dict[str, Any]]:
        return [_clean_row(r) for r in s.rows(f"""
            SELECT {by}, sum(amount_usd) AS dollars, count(*) AS awards, min(fiscal_year) AS fy_min,
                   max(fiscal_year) AS fy_max
            FROM awards WHERE {where} AND fiscal_year BETWEEN ? AND ?
            GROUP BY {", ".join(str(i + 1) for i in range(by.count(",") + 1))} ORDER BY dollars DESC NULLS LAST, 1, 2
        """, [*params, lo, hi])]

    def total(rows: list[dict[str, Any]]) -> float:
        return round(sum(r["dollars"] or 0 for r in rows), 2)

    out: dict[str, Any] = {"organization": _ref(s, nid), "fiscal_years": [lo, hi]}
    prime_in = grouped("edge_type = 'federal_award' AND recipient_id = ?", [nid], "payer AS agency, program")
    prime_out = grouped("edge_type = 'federal_award' AND payer_id = ?", [nid], "recipient, recipient_id")
    out["prime_awards_received"] = {"total_usd": total(prime_in), "by_agency_program": prime_in}
    if prime_out:
        out["prime_awards_made"] = {"total_usd": total(prime_out), "by_recipient": prime_out[:50],
                                    "truncated": len(prime_out) > 50}
    if include_subawards:
        sub_in = grouped("edge_type = 'federal_subaward' AND recipient_id = ?", [nid],
                         "payer AS passed_through, payer_id, program")
        sub_out = grouped("edge_type = 'federal_subaward' AND payer_id = ?", [nid], "recipient, recipient_id, program")
        out["subawards_received"] = {"total_usd": total(sub_in), "by_prime": sub_in}
        out["subawards_made"] = {"total_usd": total(sub_out), "by_recipient": sub_out[:50],
                                 "truncated": len(sub_out) > 50}
    out["note"] = ("Prime awards and subawards are separate money trails and must not be added together. Subaward "
                   "reporting is incomplete. Amounts are obligations as reported to USAspending; some are negative "
                   "(later reductions).")
    if not include_subawards:
        out["note"] += " Pass include_subawards=true to see money passed through other organizations."
    return out


def explain_edge(s: Store, edge_id: str | None = None, link_id: str | None = None, limit: int = 25) -> dict[str, Any]:
    """The records behind one link (link_id, from get_partners) or one evidence row (edge_id)."""
    if bool(edge_id) == bool(link_id):
        raise ToolInputError("Give exactly one of edge_id (one record) or link_id (a link and all its records).")
    limit = _limit(limit)
    if link_id:
        link = s.one("SELECT * FROM links WHERE agg_id = ?", [link_id])
        if not link:
            raise ToolInputError(f"No link with link_id '{link_id}'. Link ids come from get_partners.")
        ev = s.rows("SELECT * FROM evidence WHERE agg_id = ? "
                    "ORDER BY year DESC NULLS LAST, amount_usd DESC NULLS LAST, edge_id", [link_id])
        header = {"link_id": link_id, "source": _ref(s, link["source"]), "target": _ref(s, link["target"]),
                  "edge_type": link["edge_type"], "directed": link["directed"], "records": link["count"],
                  "dollars": _clean(link["amount"]), "acres": _clean(link["acres"]),
                  "years": [link["year_min"], link["year_max"]]}
    else:
        ev = s.rows("SELECT * FROM evidence WHERE edge_id = ?", [edge_id])
        if not ev:
            raise ToolInputError(f"No evidence row with edge_id '{edge_id}'.")
        header = {"edge_id": edge_id, "source": _ref(s, ev[0]["source"]), "target": _ref(s, ev[0]["target"]),
                  "edge_type": ev[0]["edge_type"], "link_id": ev[0]["agg_id"]}
    keep = ["edge_id", "year", "amount_usd", "acres", "program", "subtype", "source_name", "source_url",
            "source_record_id", "match_basis", "match_score", "review_status"]
    records, truncated = _capped([{k: r.get(k) for k in keep} for r in ev], limit)
    return {**header, "evidence": records, "truncated": truncated,
            "note": "match_basis says how both ends were identified; name-matched links carry a small error rate "
                    "(see about_data)."}


def about_data(s: Store) -> dict[str, Any]:
    """Sources and as-of dates, matching precision, known gaps and headline counts."""
    er = s.fact("entity_resolution") or {}

    def at_threshold(key: str) -> dict[str, Any] | None:
        for r in er.get(key, []):
            if r.get("threshold") == er.get("auto_accept"):
                return {"precision": r["precision"], "coverage": r["coverage"], "pairs": er.get("gold_pairs")}
        return None

    labeled = {b["band"]: b for b in (er.get("labeled") or {}).get("by_band", [])}
    sharing = s.fact("data_sharing") or {}
    info = s.build_info()
    return {
        "region": "Maine",
        "backend": s.dialect,
        "built_at": info.get("built_at"),
        "counts": {
            "graph": s.fact("graph"),
            "evidence_by_type": (s.fact("counts") or {}).get("evidence_by_type"),
            "mapped_parcels_with_network_holder": info.get("row_counts", {}).get("parcels"),
            "state_layer_parcels": info.get("state_layer_parcels"),
            "core_orgs": (s.fact("counts") or {}).get("core_orgs"),
            "core_orgs_without_any_link": (s.fact("counts") or {}).get("isolates"),
        },
        "sources": s.rows("SELECT * FROM sources"),
        "matching_precision": {
            "auto_accept_threshold": er.get("auto_accept"),
            "irs_recipients_name_and_address": at_threshold("with_address"),
            "irs_recipients_state_hint_only": at_threshold("state_hint_only"),
            "conservation_orgs_state_hint_only": at_threshold("state_hint_only_conservation"),
            "hand_labeled_auto_band": labeled.get("auto"),
            "hand_labeled_review_band": labeled.get("review"),
            "policy": "Only auto-accepted and hand-reviewed matches are published; the review band is not.",
        },
        "data_sharing": {
            "padus_state_snapshot_year": sharing.get("snapshot_year"),
            "conserved_since_snapshot_likely_missing_from_padus": sharing.get("recent", {}) and {
                k: sharing["recent"].get(k) for k in ("parcels", "acres", "by_type")},
            "holders_missing_from_padus": sharing.get("missing_from_padus"),
        },
        "known_gaps": s.rows("SELECT key, text FROM known_gaps"),
    }
