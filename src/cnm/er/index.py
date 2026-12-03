"""Candidate retrieval and scoring against the IRS BMF.

Retrieval: an inverted index from normalized tokens to BMF rows. A query starts
from its rarest token (by document frequency) and intersects with the next
rarest until the candidate set is small, so "Kennebunk Land Trust" is looked up
by "kennebunk", not by "land" or "trust".

Scoring (0 to 100): 0.5 x rarity-weighted token overlap (weighted Jaccard with
IDF weights, so shared generic words count for little) + 0.3 x rapidfuzz
token_sort_ratio + 0.2 x token_set_ratio, plus small location adjustments
(same ZIP or city, same state, or a soft penalty for a different state).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import polars as pl
from rapidfuzz import fuzz, process

from cnm.er.normalize import dba_alias, normalize

MAX_CANDIDATES = 4000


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
        if cached.height and cached["retrieved_at"][0] == bmf["retrieved_at"][0]:
            return cached
    base = bmf.select("ein", "name", "sort_name", "city", "state", "zip", "subsection", "retrieved_at")
    uniq = pl.concat([base["name"], base["sort_name"].drop_nulls()]).unique()
    norm_map = {n: normalize(n) for n in uniq.to_list()}
    dba_map = {n: dba_alias(n) for n in uniq.to_list()}
    legal = base.with_columns(
        variant=pl.col("name"),
        norm=pl.col("name").replace_strict(norm_map, default=""),
    )
    alt = base.filter(pl.col("sort_name").is_not_null()).with_columns(
        variant=pl.col("sort_name"),
        norm=pl.col("sort_name").replace_strict(norm_map, default=""),
    )
    dbas = [
        (row["ein"], d) for row in base.select("ein", "name").iter_rows(named=True)
        if (d := dba_map.get(row["name"]))
    ]
    frames = [legal, alt]
    if dbas:
        dba_df = pl.DataFrame(dbas, schema=["ein", "variant"], orient="row").join(
            base, on="ein", how="left"
        ).with_columns(norm=pl.col("variant").map_elements(normalize, return_dtype=pl.Utf8))
        frames.append(dba_df.select(legal.columns))
    out = pl.concat([f.select(legal.columns) for f in frames]).filter(pl.col("norm") != "")
    out = out.unique(subset=["ein", "norm"]).with_row_index("row")
    if cache is not None:
        out.write_parquet(cache)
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
        exploded = (
            table.select("row", tok=pl.col("norm").str.split(" "))
            .explode("tok")
            .unique()
        )
        n_docs = table.height
        grouped = exploded.group_by("tok").agg(pl.col("row"))
        self.postings: dict[str, np.ndarray] = {
            t: np.asarray(rows, dtype=np.int32) for t, rows in grouped.iter_rows()
        }
        self.idf = {t: math.log((n_docs + 1) / (len(r) + 0.5)) for t, r in self.postings.items()}
        self.max_idf = math.log(n_docs + 1)

    def _weight(self, tok: str) -> float:
        return self.idf.get(tok, self.max_idf)

    def weighted_jaccard(self, a: Iterable[str], b: Iterable[str]) -> float:
        sa, sb = set(a), set(b)
        union = sum(self._weight(t) for t in sa | sb)
        if union == 0:
            return 0.0
        return 100.0 * sum(self._weight(t) for t in sa & sb) / union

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
        if len(known) > 1:
            # Second-rarest token restricted to the hinted state catches a typo in the rarest one.
            second = self.postings[known[1]]
            if state and len(second) < 200_000:
                in_state = second[[self.state[i] == state for i in second]]
                cand = np.union1d(cand, in_state)
        if len(cand) > MAX_CANDIDATES and state:
            same = cand[[self.state[i] == state for i in cand]]
            cand = same if len(same) else cand[:MAX_CANDIDATES]
        return cand[:MAX_CANDIDATES * 3]

    def query(self, q: Query, k: int = 5) -> list[Candidate]:
        norm = normalize(q.name)
        toks = norm.split()
        if not toks:
            return []
        cand = self._candidates(toks, q.state)
        if not len(cand):
            return []
        choices = {int(i): self.norm[i] for i in cand}
        top = process.extract(norm, choices, scorer=fuzz.token_sort_ratio, limit=60)
        city = (q.city or "").lower() or None
        scored: list[Candidate] = []
        for _choice, sort_score, i in top:
            ctoks = self.norm[i].split()
            wj = self.weighted_jaccard(toks, ctoks)
            set_score = fuzz.token_set_ratio(norm, self.norm[i])
            name_score = 0.5 * wj + 0.3 * sort_score + 0.2 * set_score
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
                          min(100.0, name_score + loc), name_score, loc, self.norm[i])
            )
        best: dict[str, Candidate] = {}
        for c in sorted(scored, key=lambda c: -c.score):
            best.setdefault(c.ein, c)
        return list(best.values())[:k]
