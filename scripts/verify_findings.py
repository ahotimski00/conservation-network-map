"""Recompute the ten presenting findings from the current DuckDB store, so stale numbers show up."""

from __future__ import annotations

from cnm.db import connect


def node(con, pattern: str) -> tuple[str, str]:
    """Return (node_id, name) of the organization whose name matches pattern, preferring the most connected."""
    return con.execute(
        "SELECT node_id, name FROM organizations WHERE name ILIKE ? ORDER BY degree DESC NULLS LAST LIMIT 1", [pattern]
    ).fetchone()


def q(con, sql: str, params: list | None = None) -> list[tuple]:
    return con.execute(sql, params or []).fetchall()


def main() -> None:
    con = connect()
    mcf, _ = node(con, "Maine Community Foundation%")
    n, usd, y0, y1 = q(
        con,
        "SELECT count(DISTINCT target), sum(amount_usd), min(year), max(year) FROM evidence "
        "WHERE edge_type='grant' AND source=?",
        [mcf],
    )[0]
    print(f"1. MCF grants: {n} recipients, ${usd / 1e6:.1f}M, TY{y0} to TY{y1}")
    top = q(con, "SELECT name, node_type, degree FROM organizations ORDER BY degree DESC LIMIT 5")
    print("   top 5 by degree: " + "; ".join(f"{a} ({t}, {d})" for a, t, d in top))
    big = q(
        con,
        "SELECT o.name, sum(e.amount_usd) s FROM evidence e JOIN organizations o ON o.node_id=e.target "
        "WHERE e.edge_type='grant' AND e.source=? GROUP BY 1 ORDER BY s DESC LIMIT 1",
        [mcf],
    )[0]
    print(f"   largest flow: ${big[1] / 1e6:.1f}M to {big[0]}")

    mcht, _ = node(con, "Maine Coast Heritage Trust%")
    bplt, _ = node(con, "Biddeford Pool Land Trust%")
    rows = q(
        con,
        "SELECT year, sum(amount_usd) FROM evidence WHERE edge_type='grant' AND source=? AND target=? "
        "GROUP BY 1 ORDER BY 1",
        [mcht, bplt],
    )
    print(
        "2. MCHT to Biddeford Pool LT: "
        + ", ".join(f"TY{y} ${a / 1e6:.2f}M" for y, a in rows)
        + f"; total ${sum(a for _, a in rows) / 1e6:.2f}M"
    )

    acc = q(
        con,
        "SELECT accredited, count(*), median(degree), count(*) FILTER (WHERE degree = 0) "
        "FROM organizations WHERE is_core GROUP BY 1 ORDER BY 1",
    )
    print(
        "3. core orgs by accredited: "
        + "; ".join(f"accredited={a}: {c} orgs, median degree {m}, {z} with 0" for a, c, m, z in acc)
    )

    core, iso, n990n = q(
        con,
        "SELECT count(*), count(*) FILTER (WHERE is_isolate), "
        "count(*) FILTER (WHERE is_isolate AND form_type ILIKE '%990N%') "
        "FROM organizations WHERE is_core",
    )[0]
    print(f"4. core: {core}; no recorded link: {iso} ({iso / core:.0%}); of those 990-N only: {n990n}")

    tot = q(con, "SELECT sum(amount_usd) FROM evidence WHERE edge_type='federal_award'")[0][0]
    shares = q(
        con,
        "SELECT o.node_type, sum(e.amount_usd) FROM evidence e JOIN organizations o ON o.node_id=e.target "
        "WHERE e.edge_type='federal_award' GROUP BY 1 ORDER BY 2 DESC",
    )
    tribes = q(
        con,
        "SELECT o.name, sum(e.amount_usd) FROM evidence e JOIN organizations o ON o.node_id=e.target "
        "WHERE e.edge_type='federal_award' AND o.node_type='tribal_nation' GROUP BY 1 ORDER BY 2 DESC",
    )
    print("5. federal shares: " + ", ".join(f"{t} {v / tot:.1%}" for t, v in shares))
    print("   tribal: " + ", ".join(f"{a} ${v / 1e6:.1f}M" for a, v in tribes))

    top_award = q(
        con,
        "SELECT o.name, o.node_type, e.amount_usd, e.year, e.program FROM evidence e "
        "JOIN organizations o ON o.node_id=e.target WHERE e.edge_type='federal_award' "
        "AND o.node_type IN ('nonprofit','funder') ORDER BY e.amount_usd DESC LIMIT 2",
    )
    print(
        "6. largest non-government awards: "
        + "; ".join(f"{a} ({t}) ${v / 1e6:.1f}M FY{y} {str(p)[:50]}" for a, t, v, y, p in top_award)
    )

    bpl, _ = node(con, "Maine Bureau of Parks and Lands%")
    for pat in ("New England Forestry Foundation%", "Forest Society of Maine%"):
        org, name = node(con, pat)
        c, ac, gis = q(
            con,
            "SELECT count(*), sum(p.acres), sum(p.gis_acres) FROM parcels p WHERE parcel_id IN "
            "(SELECT parcel_id FROM parcel_holders WHERE node_id=?) AND parcel_id IN "
            "(SELECT parcel_id FROM parcel_holders WHERE node_id=?)",
            [org, bpl],
        )[0]
        print(f"7. {name} + Bureau: {c} parcels, {ac:,.0f} acres (polygons), {gis:,.0f} (layer gis_acres)")

    nb = q(
        con,
        "SELECT name, round(betweenness, 3), degree, round(acres_fee), round(acres_easement), dollars_out "
        "FROM organizations WHERE node_type='nonprofit' ORDER BY betweenness DESC LIMIT 3",
    )
    for i, (a, b, d, f, e, o) in enumerate(nb, 1):
        print(
            f"8. #{i} {a}: betweenness {b}, {d} partners, {f:,.0f} fee / {e:,.0f} easement acres, "
            f"${(o or 0) / 1e6:.2f}M out"
        )
    smcc, _ = node(con, "Southern Maine Conservation Collaborative%")
    r = q(
        con,
        "SELECT count(*), count(DISTINCT target), sum(amount_usd), min(year), max(year) FROM evidence "
        "WHERE edge_type='grant' AND source=?",
        [smcc],
    )[0]
    print(f"   SMCC grants: {r[0]} records to {r[1]} orgs, ${r[2] / 1e6:.2f}M, TY{r[3]} to TY{r[4]}")

    sub = q(
        con,
        "SELECT amount_usd, year, review_status, source_record_id FROM evidence "
        "WHERE edge_type='federal_subaward' AND (source_record_id ILIKE '%F14AP00066%' "
        "OR program ILIKE '%F14AP00066%' OR quote ILIKE '%57979312%' OR quote ILIKE '%57,979,312%')",
    )
    print(f"9. F14AP00066 subawards: {len(sub)} rows; amounts {[s[0] for s in sub]}; years {[s[1] for s in sub]}")

    # Count each parcel once, by its first-listed holder, as the site's data-sharing summary does.
    np, na, nn = q(
        con,
        "WITH prim AS (SELECT DISTINCT ON (h.parcel_id) h.parcel_id, o.node_type FROM parcel_holders h "
        "JOIN organizations o ON o.node_id=h.node_id ORDER BY h.parcel_id, h.holder_rank) "
        "SELECT count(*), sum(p.gis_acres), count(*) FILTER (WHERE prim.node_type='nonprofit') "
        "FROM parcels p JOIN prim USING (parcel_id) WHERE p.acq_year > 2021",
    )[0]
    lead = q(con, "SELECT name FROM organizations WHERE node_type='nonprofit' ORDER BY new_parcels DESC LIMIT 4")
    holders, missing, missing_ac = q(
        con,
        "SELECT count(*) FILTER (WHERE parcels > 0), count(*) FILTER (WHERE parcels > 0 AND not_in_padus), "
        "sum(acres_fee + acres_easement + acres_other) FILTER (WHERE parcels > 0 AND not_in_padus) "
        "FROM organizations WHERE node_type IN ('nonprofit', 'funder')",
    )[0]
    sw = q(
        con,
        "SELECT name, parcels, not_in_padus, round(acres_fee + acres_easement + acres_other) "
        "FROM organizations WHERE name ILIKE 'Sweet Water%'",
    )
    print(
        f"10. new since 2022: {np} parcels, {na:,.0f} acres, {nn} nonprofit; leaders: {', '.join(a for (a,) in lead)}"
    )
    print(f"    holders not in PAD-US: {missing} of {holders} ({missing_ac:,.0f} acres); Sweet Water: {sw}")


if __name__ == "__main__":
    main()
