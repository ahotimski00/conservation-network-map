"""Network metrics and layout.

The collaboration graph is undirected and holds organizations, agencies and
tribal nations, linked by grants, federal awards and subawards, co-held parcels
and Schedule R relationships. Coalition listings and dataset provenance are
drawn in the app but left out of the metrics, so an 80-member directory or a
national dataset doesn't masquerade as a collaboration hub.

- degree: distinct partners; weighted degree: evidence records
- betweenness: share of shortest paths through a node (normalized)
- communities: Louvain (fixed seed for repeatable results)
- bridge score: betweenness x (number of other communities among neighbors)
- isolates: in-region core conservation organizations with no recorded link
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import networkx as nx
import polars as pl

COLLAB_TYPES = ["grant", "federal_award", "federal_subaward", "co_held_easement", "related_org", "partnership"]
SEED = 42


def aggregate(edges: pl.DataFrame) -> pl.DataFrame:
    """One row per (source, target, edge_type) with counts, dollars and years."""
    undirected = ~pl.col("directed")
    e = edges.with_columns(
        s=pl.when(undirected & (pl.col("source") > pl.col("target"))).then(pl.col("target")).otherwise(pl.col("source")),
        t=pl.when(undirected & (pl.col("source") > pl.col("target"))).then(pl.col("source")).otherwise(pl.col("target")),
    )
    return (
        e.group_by("s", "t", "edge_type")
        .agg(
            directed=pl.col("directed").first(),
            count=pl.len(),
            amount=pl.col("amount_usd").sum(),
            acres=pl.col("acres").sum(),
            year_min=pl.col("year").min(),
            year_max=pl.col("year").max(),
            status=pl.col("review_status").sort_by(
                pl.col("review_status").replace_strict(
                    {"verified_record": 0, "user_suggestion": 1, "reviewed_text": 1, "auto_matched": 1, "name_only": 2,
                     "unverified_text": 3}, default=4
                )
            ).last(),
            subtypes=pl.col("subtype").drop_nulls().unique().sort(),
            evidence_ids=pl.col("edge_id"),
        )
        .rename({"s": "source", "t": "target"})
        .with_columns(agg_id=pl.concat_str("source", "target", "edge_type", separator="|").hash().cast(pl.Utf8))
    )


def collaboration_graph(nodes: pl.DataFrame, agg: pl.DataFrame) -> nx.Graph:
    g = nx.Graph()
    eligible = nodes.filter(~pl.col("node_type").is_in(["dataset", "coalition"]))
    g.add_nodes_from(eligible["node_id"].to_list())
    collab = agg.filter(
        pl.col("edge_type").is_in(COLLAB_TYPES)
        & ~((pl.col("edge_type") == "related_org") & pl.col("subtypes").list.contains("hosts"))
        & (pl.col("status") != "unverified_text")  # text-extracted links count only after review
    )
    for r in collab.iter_rows(named=True):
        a, b = r["source"], r["target"]
        if a not in g or b not in g or a == b:
            continue
        if g.has_edge(a, b):
            g[a][b]["count"] += r["count"]
            g[a][b]["amount"] += r["amount"] or 0.0
        else:
            g.add_edge(a, b, count=r["count"], amount=r["amount"] or 0.0)
    for _a, _b, d in g.edges(data=True):
        d["w"] = 1.0 + math.log1p(d["count"])
    return g


def compute(nodes: pl.DataFrame, agg: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, Any]]:
    g = collaboration_graph(nodes, agg)
    connected = g.subgraph([n for n in g if g.degree(n) > 0]).copy()
    btw = nx.betweenness_centrality(connected, normalized=True, seed=SEED) if len(connected) else {}
    comms = nx.community.louvain_communities(connected, weight="w", seed=SEED) if len(connected) else []
    comm_of = {n: i for i, c in enumerate(sorted(comms, key=len, reverse=True)) for n in c}
    articulation = set(nx.articulation_points(connected)) if len(connected) else set()

    money_in: defaultdict[str, float] = defaultdict(float)
    money_out: defaultdict[str, float] = defaultdict(float)
    for r in agg.filter(pl.col("edge_type").is_in(["grant", "federal_award", "federal_subaward"])).iter_rows(named=True):
        money_out[r["source"]] += r["amount"] or 0.0
        money_in[r["target"]] += r["amount"] or 0.0

    rows = []
    for n in nodes["node_id"].to_list():
        nb_comms = {comm_of[m] for m in g.neighbors(n)} - {comm_of.get(n)} if n in g and n in comm_of else set()
        b = btw.get(n, 0.0)
        rows.append({
            "node_id": n,
            "degree": g.degree(n) if n in g else 0,
            "weighted_degree": int(sum(d["count"] for _, _, d in g.edges(n, data=True))) if n in g else 0,
            "betweenness": round(b, 6),
            "community": comm_of.get(n),
            "bridge_score": round(b * len(nb_comms), 6),
            "neighbor_communities": len(nb_comms),
            "articulation": n in articulation,
            "dollars_in": round(money_in[n], 2),
            "dollars_out": round(money_out[n], 2),
        })
    m = pl.DataFrame(rows)
    out = nodes.join(m, on="node_id", how="left")
    out = out.with_columns(
        is_isolate=(pl.col("degree") == 0) & pl.col("is_core") & pl.col("in_region"),
        in_region_dollars=pl.col("dollars_in") + pl.col("dollars_out"),
    )

    names = dict(zip(out["node_id"], out["name"], strict=True))
    communities = []
    for i, c in enumerate(sorted(comms, key=len, reverse=True)):
        members = sorted(c, key=lambda n: (-g.degree(n), names.get(n, n)))
        types = Counter(out.filter(pl.col("node_id").is_in(list(c)))["node_type"].to_list())
        communities.append({
            "id": i,
            "size": len(c),
            "label": " / ".join(names.get(n, n) for n in members[:2]),
            "top": members[:8],
            "types": dict(types),
        })
    summary = {
        "graph": {
            "nodes": g.number_of_nodes(),
            "edges": g.number_of_edges(),
            "connected_nodes": connected.number_of_nodes(),
            "components": nx.number_connected_components(connected) if len(connected) else 0,
            "density": round(nx.density(connected), 5) if len(connected) > 1 else 0.0,
        },
        "communities": communities,
    }
    return out, summary


def layout(nodes: pl.DataFrame, agg: pl.DataFrame) -> dict[str, tuple[float, float]]:
    """ForceAtlas2 for the collaboration graph; satellites placed afterwards.

    Coalition and dataset nodes are not part of the force layout (they would be
    pushed to the edge and squeeze everything else); each sits at the centroid of
    the organizations it links to. Coordinates are scaled by the 2nd-98th
    percentile span and clipped, so a few far-flung nodes don't shrink the core.
    Organizations with no recorded link go on outer rings, grouped by type.
    """
    g = collaboration_graph(nodes, agg)
    connected = g.subgraph([n for n in g if g.degree(n) > 0]).copy()
    pos: dict[str, tuple[float, float]] = {}
    if len(connected):
        raw = nx.forceatlas2_layout(connected, max_iter=2500, scaling_ratio=3.0, gravity=3.0,
                                    weight="w", distributed_action=False, linlog=False, seed=SEED)
        xs = sorted(p[0] for p in raw.values())
        ys = sorted(p[1] for p in raw.values())

        def q(v: list[float], f: float) -> float:
            return v[min(len(v) - 1, max(0, int(f * (len(v) - 1))))]

        cx, cy = (q(xs, 0.02) + q(xs, 0.98)) / 2, (q(ys, 0.02) + q(ys, 0.98)) / 2
        span = max(q(xs, 0.98) - q(xs, 0.02), q(ys, 0.98) - q(ys, 0.02)) / 2 or 1.0
        for n, p in raw.items():
            x, y = (p[0] - cx) / span, (p[1] - cy) / span
            r = math.hypot(x, y)
            if r > 1.12:
                x, y = x / r * 1.12, y / r * 1.12
            pos[n] = (x, y)
    # Satellites: coalition and datasets at the centroid of their linked organizations.
    sat = agg.filter(pl.col("edge_type").is_in(["coalition_member", "data_sharing"]))
    members: dict[str, list[str]] = defaultdict(list)
    type_of = dict(zip(nodes["node_id"], nodes["node_type"], strict=True))
    for row in sat.iter_rows(named=True):
        for sat_id, other in ((row["source"], row["target"]), (row["target"], row["source"])):
            if type_of.get(sat_id) in ("coalition", "dataset"):
                members[sat_id].append(other)
    for i, (n, ms) in enumerate(sorted(members.items())):
        pts = [pos[m] for m in ms if m in pos]
        if pts:
            jitter = 0.05 * ((i % 5) - 2)
            pos[n] = (sum(p[0] for p in pts) / len(pts) + jitter, sum(p[1] for p in pts) / len(pts) - 0.04)
    for _ in range(2):  # datasets linked only to other datasets (PAD-US) follow them
        for n, ms in members.items():
            if n not in pos:
                pts = [pos[m] for m in ms if m in pos]
                if pts:
                    pos[n] = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts) + 0.06)
    isolates = [n for n in nodes["node_id"].to_list() if n not in pos]
    name_of = dict(zip(nodes["node_id"], nodes["name"], strict=True))
    isolates.sort(key=lambda n: (type_of.get(n, ""), name_of.get(n, "")))
    per_ring = 110
    for i, n in enumerate(isolates):
        ring, j = divmod(i, per_ring)
        members_in_ring = min(per_ring, len(isolates) - ring * per_ring)
        radius = 1.2 + 0.08 * ring
        a = 2 * math.pi * j / members_in_ring + ring * 0.03
        pos[n] = (radius * math.cos(a), radius * math.sin(a))
    return pos
