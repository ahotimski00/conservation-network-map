"""Read-only access to the DuckDB store, with a trace of every query for the call log.

`open_store()` picks the backend from CNM_BACKEND: `duckdb` (default, the local file) or `bigquery`
(cnm.agent.bq_store, as a read-only service account).
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

import duckdb
from rapidfuzz import fuzz, process

from cnm import db
from cnm.agent.errors import ToolInputError
from cnm.er.normalize import normalize

# Words too common in conservation names to identify an organization on their own (normalized forms).
GENERIC = {
    "land", "lands", "trust", "conservation", "conservancy", "maine", "foundation", "fund", "association",
    "society", "council", "alliance", "friend", "friends", "preserve", "watershed", "river", "rivers", "lake",
    "lakes", "forest", "region", "regional", "heritage", "network", "partnership", "coalition", "center", "inc",
    "national", "service", "department", "united", "states", "us", "of", "the", "and", "for",
}


@dataclass
class QueryTrace:
    sql: str
    params: list[Any]
    rows: int
    ms: float


@dataclass
class Store:
    """One read-only connection. Tools call `rows()`; every query is traced for the log.

    `dialect` tells the tools which SQL to send where DuckDB and BigQuery differ (array parameters and
    spatial functions); the rest of their SQL runs unchanged on both.
    """

    dialect: ClassVar[str] = "duckdb"

    path: Path = db.DB_PATH
    con: duckdb.DuckDBPyConnection = field(init=False)
    trace: list[QueryTrace] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _names: dict[str, str] = field(default_factory=dict, init=False)  # node_id -> normalized name
    _display: dict[str, str] = field(default_factory=dict, init=False)  # node_id -> name

    def __post_init__(self) -> None:
        self.con = db.connect(self.path, read_only=True)
        self._load_names(self.con.execute("SELECT node_id, name FROM organizations").fetchall())

    def _load_names(self, pairs: list[tuple[str, str]]) -> None:
        """Names are matched in Python, so they are read once at start-up."""
        for node_id, name in pairs:
            self._names[node_id] = normalize(name) or name.lower()
            self._display[node_id] = name

    def in_list(self, expr: str) -> str:
        """SQL testing `expr` against one array parameter."""
        return f"{expr} IN (SELECT unnest(?))"

    def rows(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        import time

        params = params or []
        with self._lock:
            t0 = time.perf_counter()
            cur = self.con.execute(sql, params)
            cols = [d[0] for d in cur.description or []]
            out = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
            self.trace.append(QueryTrace(" ".join(sql.split()), params, len(out), (time.perf_counter() - t0) * 1000))
        return out

    def one(self, sql: str, params: list[Any] | None = None) -> dict[str, Any] | None:
        r = self.rows(sql, params)
        return r[0] if r else None

    def fact(self, key: str, table: str = "facts") -> Any:
        r = self.one(f"SELECT value FROM {table} WHERE key = ?", [key])
        return json.loads(r["value"]) if r else None

    # ------------------------------------------------------------------ organizations
    def candidates(self, query: str, limit: int = 10) -> list[tuple[str, float]]:
        """Node ids ranked by name similarity to `query`.

        rapidfuzz WRatio on normalized names, halved when the query has distinctive words (not generic
        ones like "land" or "trust") and none of them appears, even misspelled, in the candidate's name.
        This keeps "Zzyzx Foundation" from matching every foundation on the shared word.
        """
        q = normalize(query) or query.lower()
        distinct = [w for w in q.split() if w not in GENERIC]
        hits = process.extract(q, self._names, scorer=fuzz.WRatio, limit=max(limit * 5, 50))
        out = []
        for _name, score, key in hits:
            words = self._names[key].split()
            if distinct and not any(fuzz.ratio(d, w) >= 85 for d in distinct for w in words):
                score *= 0.5
            out.append((key, float(score)))
        out.sort(key=lambda x: -x[1])
        return out[:limit]

    def resolve(self, org: str) -> dict[str, Any]:
        """Turn a node id or a name into one organization row, or raise with the candidates."""
        org = (org or "").strip()
        if not org:
            raise ToolInputError("Give an organization name or id (for example 'ein:237099105').")
        row = self.one("SELECT * FROM organizations WHERE node_id = ?", [org])
        if row:
            return row
        exact = self.rows("SELECT * FROM organizations WHERE lower(name) = lower(?)", [org])
        if len(exact) == 1:
            return exact[0]
        q = normalize(org) or org.lower()
        same_norm = [k for k, v in self._names.items() if v == q]
        if len(same_norm) == 1:
            return self.resolve(same_norm[0])
        ranked = self.candidates(org, limit=5)
        if ranked and ranked[0][1] >= 95 and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= 5):
            return self.resolve(ranked[0][0])
        listing = "; ".join(f"{self.name(k)} ({k}, score {s:.0f})" for k, s in ranked if s >= 60)
        if not listing:
            raise ToolInputError(
                f"No organization matches '{org}'. Try search_organizations with a shorter name or a distinctive word."
            )
        raise ToolInputError(
            f"'{org}' is ambiguous or inexact. Closest matches: {listing}. Call again with the id of the one you mean."
        )

    def name(self, node_id: str) -> str:
        return self._display.get(node_id, node_id)

    def build_info(self) -> dict[str, Any]:
        return {k: json.loads(v) for k, v in self.con.execute("SELECT key, value FROM build_info").fetchall()}


def open_store() -> Store:
    """The Store for CNM_BACKEND: `duckdb` (default) or `bigquery` (see cnm.agent.bq_store)."""
    backend = os.environ.get("CNM_BACKEND", "duckdb").strip().lower()
    if backend == "duckdb":
        return Store()
    if backend == "bigquery":
        from cnm.agent.bq_store import BigQueryStore

        return BigQueryStore.from_env()
    raise RuntimeError(f"CNM_BACKEND must be 'duckdb' or 'bigquery', not '{backend}'.")
