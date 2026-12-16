"""Assemble nodes, evidence-level edges and footprints from the resolved sources.

Every edge row is one piece of evidence (one grant, one award, one co-held
parcel, one directory listing) with its source, year, dollars where there are
any, and a link back to the public record. Aggregation happens at export time.

Scope rule: an organization becomes a node when it is conservation-relevant
(conservation NTEE code, holds mapped land, appears in a conservation directory,
receives conservation-program federal money, or is a curated funder). Grants are
kept only when the recipient is conservation-relevant, so a foundation becomes a
"funder" node through its conservation grants, not its other giving.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

import geopandas as gpd
import polars as pl

from cnm.config import INTERIM, load_yaml, settings
from cnm.er.normalize import ORG_WORDS, clean_org_name, normalize
from cnm.er.pipeline import MENTIONS_PATH
from cnm.sources import bmf, directories, footprints, irs_pipeline, usaspending

PROPUBLICA_ORG = "https://projects.propublica.org/nonprofits/organizations/{ein}"
USASPENDING_AWARD = "https://www.usaspending.gov/award/{key}"
MLTN_ABOUT = "https://www.mltn.org/about/"

FEE_TYPES = {"Fee", "Fee Owned", " Fee"}
EASEMENT_TYPES = {"Easement", "Conservation Easement", "Third Party Easement", "Public Access Easement",
                  "Easement Enforcer", "Access Easement"}


@dataclass
class Graph:
    nodes: pl.DataFrame
    edges: pl.DataFrame
    parcels: gpd.GeoDataFrame
    datasets: list[dict[str, Any]]


def _eid(*parts: Any) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalize(s)).strip("-")


@functools.cache
def _mention_map() -> dict[tuple[str, str, str], list[tuple[str, float, str]]]:
    """(source, record_id, role) -> [(node_id, score, band)], including name-only org nodes."""
    m = pl.read_parquet(MENTIONS_PATH)
    org_like = pl.col("raw").map_elements(
        lambda r: bool(set(normalize(r).split()) & ORG_WORDS) and len(normalize(r).split()) >= 2,
        return_dtype=pl.Boolean,
    )
    name_only = (
        pl.col("source").is_in(["mcl", "padus", "mltn", "ltac"])
        & pl.col("band").is_in(["reject"])
        & ~pl.col("person_like")
        & pl.col("node_id").is_null()
        & pl.col("method").str.starts_with("fuzzy")
    )
    m = m.with_columns(
        node_id=pl.when(name_only & org_like)
        .then(pl.lit("org:") + pl.col("raw").map_elements(_slug, return_dtype=pl.Utf8))
        .otherwise(pl.col("node_id")),
        band=pl.when(name_only & org_like).then(pl.lit("name_only")).otherwise(pl.col("band")),
    ).filter(pl.col("node_id").is_not_null() & pl.col("band").is_in(["exact", "auto", "name_only"]))
    out: dict[tuple[str, str, str], list[tuple[str, float, str]]] = {}
    for r in m.iter_rows(named=True):
        out.setdefault((r["source"], r["record_id"], r["role"]), []).append((r["node_id"], r["score"], r["band"]))
    return out


def _name_only_names() -> dict[str, str]:
    m = pl.read_parquet(MENTIONS_PATH).filter(
        pl.col("source").is_in(["mcl", "padus", "mltn", "ltac"]) & (pl.col("band") == "reject") & ~pl.col("person_like")
    )
    out: dict[str, str] = {}
    for raw in sorted(m["raw"].unique().to_list()):  # sorted: the same spelling wins on every run
        out.setdefault("org:" + _slug(raw), raw)
    return out


def _status(*bands: str) -> str:
    if all(b == "exact" for b in bands):
        return "verified_record"
    if "name_only" in bands:
        return "name_only"
    return "auto_matched"


def _edge(src: str, dst: str, etype: str, *, subtype: str | None = None, directed: bool = True,
          evidence: str, source_name: str, url: str | None, record: str, year: int | None,
          amount: float | None = None, program: str | None = None, acres: float | None = None,
          score: float = 100.0, status: str = "verified_record", place: str | None = None,
          quote: str | None = None) -> dict[str, Any]:
    return {
        "edge_id": _eid(src, dst, etype, record),
        "source": src, "target": dst, "edge_type": etype, "subtype": subtype, "directed": directed,
        "evidence_type": evidence, "source_name": source_name, "source_url": url, "source_record_id": record,
        "year": year, "amount_usd": amount, "program": program, "acres": acres,
        "match_score": score, "review_status": status, "place": place, "quote": quote,
    }


def _aln_ok(aln: str | None, subagency: str | None) -> bool:
    us = settings().usaspending
    if not aln:
        return False
    if subagency == "Environmental Protection Agency":
        return aln in us.epa_aln_include
    return aln not in us.aln_exclude


def build() -> Graph:
    s = settings()
    st = s.region.state
    b = bmf.load()
    mm = _mention_map()
    edges: list[dict[str, Any]] = []

    def one(source: str, rid: str, role: str) -> tuple[str, float, str] | None:
        hits = mm.get((source, rid, role))
        return hits[0] if hits else None

    # --- Grants (990 Schedule I, 990-PF) ---------------------------------
    grants = pl.read_parquet(irs_pipeline.GRANTS_PATH)
    regional = set(b.filter(pl.col("state") == st)["ein"].to_list())
    for i, g in enumerate(grants.iter_rows(named=True)):
        if not (g["state"] == st or (g["grantor_ein"] in regional and g["recipient_ein"])):
            continue
        rid = f"{g['object_id']}:{i}"
        rec = one("irs_grant", rid, "recipient")
        if rec is None:
            continue
        src = f"ein:{g['grantor_ein']}"
        if rec[0] == src:
            continue
        form = "990 Schedule I" if g["form"] == "990-I" else "990-PF grants paid"
        edges.append(_edge(src, rec[0], "grant", evidence="filing", source_name=f"IRS Form {form}",
                           url=PROPUBLICA_ORG.format(ein=g["grantor_ein"]), record=f"irs:{g['object_id']}",
                           year=g["tax_year"], amount=float(g["cash"] + g["noncash"]),
                           score=rec[1], status=_status("exact", rec[2])))

    # --- Related organizations (Schedule R) ------------------------------
    related = pl.read_parquet(irs_pipeline.RELATED_PATH)
    for r in related.iter_rows(named=True):
        edges.append(_edge(f"ein:{r['filer_ein']}", f"ein:{r['related_ein']}", "related_org",
                           subtype="schedule_r", directed=False, evidence="filing",
                           source_name="IRS Form 990 Schedule R", url=PROPUBLICA_ORG.format(ein=r["filer_ein"]),
                           record=f"irs:{r['object_id']}", year=r["tax_year"]))

    # --- Federal awards and subawards -------------------------------------
    raw_agencies = load_yaml("agencies.yml")
    assert isinstance(raw_agencies, dict)
    by_usa = {a["usaspending"]: a["id"] for a in raw_agencies.get("federal", []) if a.get("usaspending")}
    prime = pl.read_parquet(usaspending.PRIME_PATH)
    for r in prime.iter_rows(named=True):
        if not _aln_ok(r["aln"], r["subagency"]):
            continue
        rec = one("usa_prime", r["award_key"], "recipient")
        agency = by_usa.get(r["subagency"])
        if rec is None or agency is None or not r["amount"]:
            continue
        edges.append(_edge(agency, rec[0], "federal_award", subtype=r["recipient_kind"], evidence="federal_award",
                           source_name="USAspending.gov (prime award)",
                           url=USASPENDING_AWARD.format(key=r["award_key"]), record=f"usa:{r['award_key']}",
                           year=r["fy"], amount=float(r["amount"]),
                           program=f"{r['aln']} {r['aln_title'] or ''}".strip(),
                           score=rec[1], status=_status(rec[2]), place=r["pop_state"] or r["state"]))
    sub = pl.read_parquet(usaspending.SUB_PATH)
    prime_total = {r["award_key"]: r["amount"] for r in prime.iter_rows(named=True)}
    for i, r in enumerate(sub.iter_rows(named=True)):
        if not _aln_ok(r["aln"], r["subagency"]):
            continue
        rid = f"{r['prime_award_id']}:{r['sub_id']}:{i}"
        p, c = one("usa_sub", rid, "prime"), one("usa_sub", rid, "subrecipient")
        if p is None or c is None or p[0] == c[0] or not r["amount"]:
            continue
        agency = by_usa.get(r["subagency"], r["subagency"])
        # Data-quality rule: a subaward can't exceed its prime award. When it does (a known
        # reporting error), keep the link but drop the dollar figure.
        cap = prime_total.get(r["prime_key"])
        bad_amount = cap is not None and r["amount"] > cap * 1.05
        edges.append(_edge(p[0], c[0], "federal_subaward", subtype=agency, evidence="federal_subaward",
                           source_name="USAspending.gov (subaward)" + (
                               f"; reported amount ${r['amount']:,.0f} exceeds the ${cap:,.0f} prime award and is withheld"
                               if bad_amount else ""),
                           url=USASPENDING_AWARD.format(key=r["prime_key"]) if r["prime_key"] else None,
                           record=f"usasub:{rid}", year=r["fy"], amount=None if bad_amount else float(r["amount"]),
                           program=f"{r['aln']} {r['aln_title'] or ''}".strip(),
                           score=min(p[1], c[1]), status=_status(p[2], c[2]), place=r["pop_state"] or r["state"]))

    # --- Footprints: Maine Conserved Lands parcels ------------------------
    mcl = gpd.read_parquet(footprints.MCL_PATH)
    mcl_url = s.arcgis.maine_conserved_lands
    h1, h2 = [], []
    for oid in mcl["OBJECTID"].astype(str):
        a, c = one("mcl", oid, "holder1"), one("mcl", oid, "holder2")
        h1.append(a[0] if a else None)
        h2.append(c[0] if c else None)
    mcl["h1"], mcl["h2"] = h1, h2
    pairs_seen: set[tuple[str, str]] = set()
    for row in mcl.itertuples(index=False):
        if isinstance(row.h1, str) and isinstance(row.h2, str) and row.h1 != row.h2:
            h_a, h_b = sorted([row.h1, row.h2])
            pairs_seen.add((h_a, h_b))
            subtype = "project_agreement" if row.CONS2_TYPE == "Project Agreement" else "co_held"
            year = int(row.acq_year) if row.acq_year is not None and str(row.acq_year) != "<NA>" else None
            s1 = one("mcl", str(row.OBJECTID), "holder1")
            s2 = one("mcl", str(row.OBJECTID), "holder2")
            edges.append(_edge(h_a, h_b, "co_held_easement", subtype=subtype, directed=False,
                               evidence="geospatial_record", source_name="Maine Conserved Lands",
                               url=f"{mcl_url}/query?where=OBJECTID%3D{row.OBJECTID}&outFields=*&f=html",
                               record=f"mcl:{row.OBJECTID}", year=year, acres=float(row.gis_acres),
                               score=min(s1[1], s2[1]) if s1 and s2 else 0.0,
                               status=_status(s1[2], s2[2]) if s1 and s2 else "auto_matched"))

    # --- PAD-US joint holders not already seen in the state layer ---------
    pad = pl.read_parquet(footprints.PADUS_PATH)
    for r in pad.iter_rows(named=True):
        hits = mm.get(("padus", str(r["OBJECTID"]), "holder"), [])
        ids = sorted({h[0] for h in hits})
        if len(ids) < 2:
            continue
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                if (ids[x], ids[y]) in pairs_seen:
                    continue
                edges.append(_edge(ids[x], ids[y], "co_held_easement", subtype="co_held", directed=False,
                                   evidence="geospatial_record", source_name="PAD-US 4.1 (joint holder)",
                                   url=f"{s.arcgis.padus}/query?where=OBJECTID%3D{r['OBJECTID']}&outFields=*&f=html",
                                   record=f"padus:{r['OBJECTID']}", year=None, acres=r.get("GIS_Acres"),
                                   score=min(h[1] for h in hits), status=_status(*[h[2] for h in hits])))

    # --- Coalition: Maine Land Trust Network listing ----------------------
    mltn = pl.read_parquet(directories.MLTN_PATH)
    for i, r in enumerate(mltn.iter_rows(named=True)):
        rec = one("mltn", str(i), "listed")
        if rec:
            edges.append(_edge(rec[0], "coalition:mltn", "coalition_member", evidence="directory_listing",
                               source_name="Maine Land Trust Network directory (listing)", url=r["url"],
                               record=f"mltn:{i}", year=None, score=rec[1], status=_status(rec[2])))
    edges.append(_edge("ein:237099105", "coalition:mltn", "related_org", subtype="hosts", evidence="directory_listing",
                       source_name="MLTN: a program of Maine Coast Heritage Trust", url=MLTN_ABOUT,
                       record="mltn:about", year=None))

    # --- Partnerships: reviewed suggestions and text extraction ------------
    from cnm import extract, suggestions

    if suggestions.APPROVED_PATH.exists():
        for i, r in enumerate(pl.read_csv(suggestions.APPROVED_PATH, infer_schema=False).iter_rows(named=True)):
            edges.append(_edge(r["source"], r["target"], "partnership", subtype=r["kind"], directed=False,
                               evidence="user_suggestion", source_name="Suggested on the map, checked by hand",
                               url=r["source_url"] or None, record=f"suggest:{i}", year=None,
                               status="user_suggestion"))
    if extract.OUT_PATH.exists():
        for r in extract.usable(pl.read_csv(extract.OUT_PATH, infer_schema=False)).iter_rows(named=True):
            accepted = (r["review"] or "").lower() == "accept"
            edges.append(_edge(r["source_org"], r["partner_node"], "partnership", subtype=r["relationship"],
                               directed=False, evidence="text_extraction",
                               source_name="Public page, " + ("reviewed" if accepted else "from text, unverified"),
                               url=r["source_url"], record=f"text:{r['row_id']}", year=None,
                               score=float(r["match_score"] or 0), quote=r["quote"] or None,
                               status="reviewed_text" if accepted else "unverified_text"))

    # --- Public-body hierarchy (authority table) --------------------------
    bodies = pl.read_parquet(INTERIM / "public_bodies.parquet")
    for r in bodies.filter(pl.col("parent").is_not_null()).iter_rows(named=True):
        edges.append(_edge(r["node_id"], r["parent"], "related_org", subtype="part_of", directed=True,
                           evidence="authority_table", source_name="Agency structure (config/agencies.yml)",
                           url=None, record=f"authority:{r['node_id']}", year=None))

    # --- Data sharing: PAD-US aggregation sources -------------------------
    edges_ds, datasets = _dataset_edges(pad, len(mcl))
    edges.extend(edges_ds)

    e = pl.DataFrame(edges, infer_schema_length=None).unique(subset="edge_id")
    nodes, relevant = _nodes(e, mcl, b, bodies, datasets)
    keep = set(nodes["node_id"].to_list())
    e = e.filter(pl.col("source").is_in(keep) & pl.col("target").is_in(keep))
    # A grantor that is a node (because it funds conservation) doesn't bring its own
    # unrelated incoming grants along: grants count only into conservation-relevant orgs.
    e = e.filter((pl.col("edge_type") != "grant") | pl.col("target").is_in(list(relevant)))
    return Graph(nodes, e, mcl, datasets)


def _dataset_edges(pad: pl.DataFrame, mcl_records: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cfg = load_yaml("datasets.yml")
    assert isinstance(cfg, dict)
    padus = cfg["padus"]
    datasets: dict[str, dict[str, Any]] = {
        padus["id"]: {"node_id": padus["id"], "name": padus["name"], "url": padus.get("url"), "records": pad.height},
        cfg["maine_conserved_lands"]["id"]: {
            "node_id": cfg["maine_conserved_lands"]["id"], "name": cfg["maine_conserved_lands"]["name"],
            "url": cfg["maine_conserved_lands"].get("url"), "records": mcl_records,
        },
    }
    publishers: dict[str, list[str]] = {
        padus["id"]: padus.get("publishers", []),
        cfg["maine_conserved_lands"]["id"]: cfg["maine_conserved_lands"].get("publishers", []),
    }
    counts: dict[str, int] = {}
    for src, n in pad.group_by("Agg_Src").len().iter_rows():
        for rule in cfg["rules"]:
            if src and re.search(rule["match"], src):
                did = rule["id"]
                counts[did] = counts.get(did, 0) + n
                if did not in datasets:
                    datasets[did] = {"node_id": did, "name": rule.get("name", did), "url": rule.get("url"), "records": 0}
                    publishers[did] = rule.get("publishers", [])
                break
    out = []
    for did, n in counts.items():
        datasets[did]["padus_records"] = n
        out.append(_edge(did, padus["id"], "data_sharing", subtype="aggregated_into", evidence="data_provenance",
                         source_name="PAD-US 4.1 aggregation source (Agg_Src)", url=padus.get("url"),
                         record=f"aggsrc:{did}", year=None, amount=None, program=f"{n} records in region"))
    for did, pubs in publishers.items():
        for p in pubs:
            out.append(_edge(p, did, "data_sharing", subtype="publishes", evidence="data_provenance",
                             source_name="Dataset publisher (config/datasets.yml)", url=datasets[did].get("url"),
                             record=f"publisher:{did}:{p}", year=None))
    return out, list(datasets.values())


def _nodes(e: pl.DataFrame, mcl: gpd.GeoDataFrame, b: pl.DataFrame, bodies: pl.DataFrame,
           datasets: list[dict[str, Any]]) -> tuple[pl.DataFrame, set[str]]:
    s = settings()
    st = s.region.state
    funders = {f"ein:{f['ein']}": f for f in irs_pipeline.curated_funders()}
    core = set(
        ("ein:" + bmf.core_universe(b, st, s.irs.core_ntee_prefixes)["ein"]).to_list()
    )
    bmf_by = {f"ein:{r['ein']}": r for r in b.iter_rows(named=True)}

    holders = {h for h in [*mcl["h1"], *mcl["h2"]] if isinstance(h, str)}
    pad_holders = {
        h[0] for (src, _rid, _role), hits in _mention_map().items() if src == "padus" for h in hits
    }
    listed = set(e.filter(pl.col("edge_type") == "coalition_member")["source"].to_list())
    fed_e = e.filter(pl.col("edge_type").is_in(["federal_award", "federal_subaward"]))
    fed = set(fed_e["source"].to_list()) | set(fed_e["target"].to_list())
    # In the region: conservation NTEE (land, water, wildlife, environmental education,
    # alliances and research) counts. Out of the region, only a direct tie to Maine
    # land, Maine federal work, a Maine directory, or the curated funder list counts.
    conservation_ntee = {
        k for k, r in bmf_by.items()
        if r["ntee"] and re.match(r"^(C0|C3|C6|C9|D3)", r["ntee"]) and r["state"] == st
    }
    def fed_ok(n: str) -> bool:
        if not n.startswith("ein:") or n in holders or n in pad_holders:
            return True
        r = bmf_by.get(n) or {}
        # Federal conservation money alone admits only organizations whose NTEE code fits
        # (environment, animals, agriculture and farmland, recreation, science, public benefit,
        # philanthropy).
        ntee = r.get("ntee") or ""
        ntee_ok = not ntee or ntee[0] in "CDNUWT" or ntee.startswith("K2")  # K2: agriculture, farmland
        return r.get("state") == st and ntee_ok

    in_region_fed = {n for n in fed if fed_ok(n)}
    relevant = core | holders | pad_holders | listed | in_region_fed | set(funders) | conservation_ntee
    # Grants only count toward relevance on the recipient side.
    grants = e.filter(pl.col("edge_type") == "grant")
    grant_ok = grants.filter(pl.col("target").is_in(list(relevant)))
    grantors = set(grant_ok["source"].to_list())
    related = e.filter((pl.col("edge_type") == "related_org") & (pl.col("subtype") == "schedule_r"))
    rel_nodes = {
        t for t in related.filter(pl.col("source").is_in(list(relevant)))["target"].to_list()
        if (bmf_by.get(t) or {}).get("state") == st
    }

    ids = set()
    for col in ("source", "target"):
        ids |= set(e[col].to_list())
    non_org = {i for i in ids if not i.startswith(("ein:", "org:"))}
    org_ids = {i for i in ids if i.startswith(("ein:", "org:"))} & (relevant | grantors | rel_nodes)
    org_ids |= {c for c in core}
    all_ids = org_ids | non_org

    # Latest filing per EIN: newest tax year; within it the earliest period end (a second return in the
    # same tax year is usually a short period after a fiscal-year change), then the latest-processed return.
    # Fully ordered so a rebuild always picks the same filing.
    filings = pl.read_parquet(irs_pipeline.FILINGS_PATH).sort(
        ["tax_year", "tax_period_end", "object_id"], descending=[True, False, True], nulls_last=True,
        maintain_order=True,
    )
    latest = {f"ein:{r['ein']}": r for r in filings.unique(subset="ein", keep="first").iter_rows(named=True)}
    ltac = pl.read_parquet(directories.LTAC_PATH)
    mm = _mention_map()
    accredited: dict[str, str] = {}
    for i, r in enumerate(ltac.iter_rows(named=True)):
        hit = mm.get(("ltac", str(i), "accredited"))
        if hit and r["status"] == "Accredited":
            accredited[hit[0][0]] = r["first_accredited"]
    body_by = {r["node_id"]: r for r in bodies.iter_rows(named=True)}
    ds_by = {d["node_id"]: d for d in datasets}
    name_only = _name_only_names()

    rows = []
    for nid in sorted(all_ids):
        row: dict[str, Any] = {"node_id": nid, "ein": None, "name": nid, "node_type": "nonprofit", "state": None,
                               "city": None, "ntee": None, "form_type": None, "fiscal_year": None, "revenue": None,
                               "expenses": None, "assets": None, "size_basis": "unknown", "website": None,
                               "in_region": False, "is_core": nid in core, "accredited": nid in accredited,
                               "first_accredited": accredited.get(nid), "no_ein": False, "url": None}
        if nid.startswith("ein:"):
            ein = nid[4:]
            r: dict[str, Any] | None = bmf_by.get(nid)  # type: ignore[no-redef]
            f = latest.get(nid)
            row["ein"] = ein
            row["url"] = PROPUBLICA_ORG.format(ein=ein)
            if r:
                row.update(name=_title(r["name"]), state=r["state"], city=_title(r["city"]), ntee=r["ntee"])
            if f:
                row.update(form_type=f["return_type"], fiscal_year=f["tax_year"], revenue=f["revenue"],
                           expenses=f["expenses"], assets=f["assets"], website=f["website"],
                           size_basis=f"IRS Form {f['return_type']} TY{f['tax_year']}")
                if not r:
                    row.update(name=_title(f["name"]), state=f["state"], city=_title(f["city"]))
            elif r:
                if r["filing_req_cd"] == "02":
                    row.update(form_type="990-N", size_basis="990-N: receipts normally $50,000 or less")
                elif r["revenue_amt"]:
                    row.update(revenue=r["revenue_amt"], assets=r["asset_amt"], size_basis="IRS BMF (latest return)")
            if funders.get(nid, {}).get("name"):
                row["name"] = funders[nid]["name"]  # curated display name ("The Conservation Fund", not the legal name)
            row["in_region"] = row["state"] == st
            is_pf = bool(r and r["foundation"] == "04")  # non-operating private foundation
            is_t = bool(r and r["ntee"] and r["ntee"].startswith("T"))
            kind = funders.get(nid, {}).get("kind")
            row["node_type"] = "funder" if (kind == "funder" or (kind is None and (is_pf or is_t))) else "nonprofit"
        elif nid.startswith("org:"):
            row.update(name=name_only.get(nid, nid[4:]), no_ein=True, in_region=True, size_basis="not in IRS records")
        elif nid in body_by:
            bd = body_by[nid]
            row.update(name=bd["name"], node_type=bd["type"], in_region=not nid.startswith("agency:"))
        elif nid.startswith("coalition:"):
            row.update(name="Maine Land Trust Network", node_type="coalition", in_region=True, url=MLTN_ABOUT)
        elif nid in ds_by:
            row.update(name=ds_by[nid]["name"], node_type="dataset", url=ds_by[nid].get("url"))
        rows.append(row)
    return pl.DataFrame(rows, infer_schema_length=None), relevant | non_org


_SMALL = {"of", "and", "the", "for", "in", "at", "on", "to", "a"}
_UPPER = {"usa", "us", "nh", "me", "vt", "ma", "ny", "ii", "iii", "llc", "nrcs", "noaa", "amc", "ymca"}


def _title(s: str | None) -> str | None:
    """'MAINE COAST HERITAGE TRUST' -> 'Maine Coast Heritage Trust' (mixed-case input is kept).

    Person-name tails ('... John Q Doe Trustee', '... FBO ...') are removed first.
    """
    s = clean_org_name(s)
    if not s:
        return s
    if not s.isupper():
        return s
    words = s.lower().split()
    out = []
    for i, w in enumerate(words):
        if w in _UPPER:
            out.append(w.upper())
        elif i and w in _SMALL:
            out.append(w)
        else:
            out.append("-".join(part[:1].upper() + part[1:] for part in w.split("-")))
    if out and out[-1] in ("Tr", "Tr."):
        out[-1] = "Trust"
    return " ".join(out)


def as_json(df: pl.DataFrame) -> list[dict[str, Any]]:
    return json.loads(df.write_json())
