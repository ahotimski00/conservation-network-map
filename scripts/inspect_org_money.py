"""Summarize one organization's federal money in the web data (prime awards and subawards)."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = [ROOT / "web/public/data", ROOT / "web/public/data/ME"]


def data_dir() -> Path:
    """The folder holding the web build's JSON (flat or per-state layout)."""
    for d in CANDIDATES:
        if (d / "sankey.json").exists():
            return d
    raise SystemExit("no sankey.json found")


def load(name: str) -> list[dict]:
    obj = json.loads((data_dir() / name).read_text())
    if isinstance(obj, dict):
        obj = next(v for v in obj.values() if isinstance(v, list))
    return obj


def main(query: str) -> None:
    nodes = load("nodes.json")
    hits = [n for n in nodes if query.lower() in n["name"].lower()]
    print(f"node fields: {sorted(nodes[0])[:14]}")
    for n in hits[:3]:
        print("match:", n["id"], n["name"], n.get("type"))
    if not hits:
        return
    nid = hits[0]["id"]
    sk = load("sankey.json")
    print(f"sankey rows: {len(sk)}; fields {sorted(sk[0])}")
    mine = [r for r in sk if r["r"] == nid]
    print(f"prime rows for {nid}: {len(mine)}, total ${sum(r['amt'] for r in mine):,.0f}")
    print("  by agency:", Counter({r['an']: 0 for r in mine}).keys().__len__(), "agencies;",
          "years", sorted({r['y'] for r in mine if r['y']})[:3], "...", sorted({r['y'] for r in mine if r['y']})[-2:])
    edges = load("edges.json")
    print(f"edge fields: {sorted(edges[0])}")
    types = Counter(e.get("type") for e in edges)
    print("edge types:", dict(types))
    for t in ("federal_award", "federal_subaward"):
        out_ = [e for e in edges if e.get("type") == t and e.get("s") == nid]
        in_ = [e for e in edges if e.get("type") == t and e.get("t") == nid]
        print(f"{t}: out {len(out_)}, in {len(in_)}")
        for e in (out_ + in_)[:3]:
            print("   sample:", {k: v for k, v in e.items() if k not in ("ev",)})



def subaward_overview() -> None:
    """Who passes federal money on (subawards), and how prime-heavy recipients look."""
    edges = load("edges.json")
    names = {n["id"]: n["name"] for n in load("nodes.json")}
    sub = [e for e in edges if e.get("type") == "federal_subaward"]
    by_src = Counter()
    for e in sub:
        by_src[e["s"]] += e.get("amt") or 0
    print("top subaward passers:", [(names.get(k, k)[:30], round(v)) for k, v in by_src.most_common(5)])
    sk = load("sankey.json")
    rec = Counter()
    for r in sk:
        rec[r["rn"]] += r["amt"]
    print("prime recipients:", len(rec), "top:", [(k[:28], round(v)) for k, v in rec.most_common(4)])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "Nature Conservancy")
    subaward_overview()


def rank_maine_orgs(top: int = 8) -> None:
    """Maine nonprofits with the most federal money flows (prime + subawards in and out)."""
    nodes = {n["id"]: n for n in load("nodes.json")}
    sk = load("sankey.json")
    sub = [e for e in load("edges.json") if e.get("type") == "federal_subaward"]
    score: Counter = Counter()
    parts: dict[str, list[int]] = {}
    for r in sk:
        if nodes.get(r["r"], {}).get("type") == "nonprofit":
            score[r["r"]] += r["amt"]
            parts.setdefault(r["r"], [0, 0, 0])[0] += 1
    for e in sub:
        for end, i in ((e["t"], 1), (e["s"], 2)):
            if nodes.get(end, {}).get("type") == "nonprofit":
                score[end] += e.get("amt") or 0
                parts.setdefault(end, [0, 0, 0])[i] += 1
    for nid, v in score.most_common(top):
        print(f"{nodes[nid]['name'][:40]:40} ${v / 1e6:6.1f}M  prime/subin/subout rows {parts[nid]}")
