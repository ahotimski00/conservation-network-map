"""Candidate retrieval and scoring against the IRS BMF.

Retrieval: an inverted index from normalized tokens to BMF rows. A query starts
from its rarest token (by document frequency) and intersects with the next
rarest until the candidate set is small, so "Kennebunk Land Trust" is looked up
by "kennebunk", not by "land" or "trust".

Scoring (0 to about 100, plus a location adjustment):
  0.40 x rarity-weighted overlap (weighted Jaccard; tokens align when equal or
         when 5+ letters long and at least 85% similar, which absorbs typos)
  0.20 x query coverage (share of the query's rarity weight found in the candidate;
         helps truncated IRS names such as "... MOUSAM WAY LAND TR")
  0.20 x character similarity with spaces removed ("Downeast" vs "Down East")
  0.20 x rapidfuzz token_sort_ratio
Location: +8 same ZIP, +6 same city, +3 same state, and -5 (soft state hint) or
-10 (known address) for a different state.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import polars as pl
from rapidfuzz import fuzz, process

from cnm.er.normalize import dba_alias, looks_like_person, normalize

MAX_CANDIDATES = 4000
TOKEN_SIM = 85


@dataclass(frozen=True)
class Candidate:
    ein: str
    name: str
    city: str | None
    state: str | None
    score: float
    name_score: float
    location: float
    matched_on: str


@dataclass
class Query:
    name: str
    state: str | None = None
    city: str | None = None
    zip: str | None = None
    state_is_hint: bool = True  # soft hint (e.g. "this source is about Maine")
    extra: dict[str, str] = field(default_factory=dict)


def build_norm_table(bmf: pl.DataFrame, cache: Path | None = None) -> pl.DataFrame:
    """One row per (BMF row, name variant) with its normalized form."""
    if cache is not None and cache.exists():
        cached = pl.read_parquet(cache)
        if cached.height and cached["retrieved_at"][0] == bmf["retrieved_at"][0] and \
                cached["norm_version"][0] == NORM_VERSION:
            return cached
    base = bmf.select("ein", "name", "sort_name", "city", "state", "zip", "subsection", "retrieved_at")
    # SORT_NAME sometimes holds a trustee's or sole member's name; never use those.
    person_sort = {
        n for n in base["sort_name"].drop_nulls().unique().to_list()
        if looks_like_person(n) or re.search(r"\b(TTEE|TRUSTEE|MBR|C/O)\b|%", n)
    }
    base = base.with_columns(
        sort_name=pl.when(pl.col("sort_name").is_in(list(person_sort))).then(None).otherwise(pl.col("sort_name"))
    )
    uniq = pl.concat([base["name"], base["sort_name"].drop_nulls()]).unique().to_list()
    norm_map = {n: normalize(n) for n in uniq}
    legal = base.with_columns(variant=pl.col("name"), norm=pl.col("name").replace_strict(norm_map, default=""))
    alt = base.filter(pl.col("sort_name").is_not_null()).with_columns(
        variant=pl.col("sort_name"), norm=pl.col("sort_name").replace_strict(norm_map, default="")
    )
    frames = [legal, alt]
    dbas = [(e, d) for e, n in zip(base["ein"], base["name"], strict=True) if n and (d := dba_alias(n))]
    if dbas:
        dba_df = (
            pl.DataFrame(dbas, schema=["ein", "variant"], orient="row")
            .join(base, on="ein", how="left")
            .with_columns(norm=pl.col("variant").map_elements(normalize, return_dtype=pl.Utf8))
        )
        frames.append(dba_df.select(legal.columns))
    out = (
        pl.concat([f.select(legal.columns) for f in frames])
        .filter(pl.col("norm") != "")
        .unique(subset=["ein", "norm"])
        .with_row_index("row")
        .with_columns(norm_version=pl.lit(NORM_VERSION))
    )
    if cache is not None:
        out.write_parquet(cache)
    return out


NORM_VERSION = 3


def _join_compounds(a: list[str], b: list[str]) -> list[str]:
    """Rewrite a's adjacent pairs as one token when b has that joined token ('down east' -> 'downeast')."""
    joined = set(b)
    out: list[str] = []
    i = 0
    while i < len(a):
        if i + 1 < len(a) and a[i] + a[i + 1] in joined:
            out.append(a[i] + a[i + 1])
            i += 2
        else:
            out.append(a[i])
            i += 1
    return out


class OrgIndex:
    def __init__(self, table: pl.DataFrame) -> None:
        self.table = table
        self.ein = table["ein"].to_list()
        self.name = table["name"].to_list()
        self.city = [c.lower() if c else None for c in table["city"].to_list()]
        self.state = table["state"].to_list()
        self.zip = table["zip"].to_list()
        self.norm = table["norm"].to_list()
        self.c3 = (table["subsection"] == "03").to_list()
        exploded = table.select("row", tok=pl.col("norm").str.split(" ")).explode("tok").unique()
        n_docs = table.height
        grouped = exploded.group_by("tok").agg(pl.col("row"))
        self.postings: dict[str, np.ndarray] = {
            t: np.sort(np.asarray(rows, dtype=np.int32)) for t, rows in grouped.iter_rows()
        }
        self.idf = {t: math.log((n_docs + 1) / (len(r) + 0.5)) for t, r in self.postings.items()}
        self.max_idf = math.log(n_docs + 1)

    def weight(self, tok: str) -> float:
        return self.idf.get(tok, self.max_idf)

    def overlap(self, q: list[str], c: list[str]) -> tuple[float, float]:
        """(weighted Jaccard, query coverage), both 0..1, with fuzzy token alignment."""
        q, c = _join_compounds(q, c), _join_compounds(c, q)
        qs, cs = list(dict.fromkeys(q)), list(dict.fromkeys(c))
        free = set(cs)
        inter = 0.0
        for t in qs:
            if t in free:
                free.discard(t)
                inter += self.weight(t)
                continue
            if len(t) >= 5:
                best = max(
                    ((fuzz.ratio(t, u), u) for u in free if len(u) >= 5), default=(0.0, "")
                )
                if best[0] >= TOKEN_SIM:
                    free.discard(best[1])
                    inter += min(self.weight(t), self.weight(best[1]))
        wq = sum(self.weight(t) for t in qs)
        wc = sum(self.weight(t) for t in cs)
        union = wq + wc - inter
        return (inter / union if union else 0.0, inter / wq if wq else 0.0)

    def name_score(self, q_norm: str, c_norm: str) -> float:
        wj, cov = self.overlap(q_norm.split(), c_norm.split())
        char = fuzz.ratio(q_norm.replace(" ", ""), c_norm.replace(" ", ""))
        sort = fuzz.token_sort_ratio(q_norm, c_norm)
        return 40.0 * wj + 20.0 * cov + 0.2 * char + 0.2 * sort

    def _candidates(self, toks: list[str], state: str | None) -> np.ndarray:
        known = sorted((t for t in set(toks) if t in self.postings), key=lambda t: len(self.postings[t]))
        if not known:
            return np.empty(0, dtype=np.int32)
        cand = self.postings[known[0]]
        for t in known[1:]:
            if len(cand) <= MAX_CANDIDATES:
                break
            narrowed = np.intersect1d(cand, self.postings[t], assume_unique=True)
            if len(narrowed):
                cand = narrowed
        if len(known) > 1 and state:
            # The next-rarest token, within the hinted state, catches a typo in the rarest one.
            for t in known[1:3]:
                post = self.postings[t]
                if len(post) < 250_000:
                    in_state = post[[self.state[i] == state for i in post]]
                    cand = np.union1d(cand, in_state)
        if len(cand) > MAX_CANDIDATES and state:
            same = cand[[self.state[i] == state for i in cand]]
            cand = same if len(same) else cand[:MAX_CANDIDATES]
        return cand[: MAX_CANDIDATES * 3]

    def query(self, q: Query, k: int = 5) -> list[Candidate]:
        norm = normalize(q.name)
        toks = norm.split()
        if not toks:
            return []
        cand = self._candidates(toks, q.state)
        if not len(cand):
            return []
        choices = {int(i): self.norm[i] for i in cand}
        top = process.extract(norm, choices, scorer=fuzz.token_set_ratio, limit=80)
        city = (q.city or "").lower() or None
        scored: list[Candidate] = []
        for _choice, _s, i in top:
            name_score = self.name_score(norm, self.norm[i])
            loc = 0.0
            if q.zip and self.zip[i] == q.zip:
                loc = 8.0
            elif city and self.city[i] == city:
                loc = 6.0
            elif q.state and self.state[i] == q.state:
                loc = 3.0
            elif q.state and self.state[i] != q.state:
                loc = -5.0 if q.state_is_hint else -10.0
            if self.c3[i]:
                loc += 0.5
            scored.append(
                Candidate(self.ein[i], self.name[i], self.city[i], self.state[i],
                          name_score + loc, name_score, loc, self.norm[i])
            )
        best: dict[str, Candidate] = {}
        for c in sorted(scored, key=lambda c: -c.score):
            best.setdefault(c.ein, c)
        return list(best.values())[:k]
