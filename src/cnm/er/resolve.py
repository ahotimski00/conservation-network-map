"""Resolve raw names from any source to a node id.

Order of precedence (first hit wins):
1. A source-provided EIN (Schedule I recipients, IRS index).
2. Manual overrides in config/aliases.yml (raw name -> node id, or "drop").
3. The ignore list and the public-body authority table in config/agencies.yml.
4. Pattern rules for other public bodies (water districts, conservation districts).
5. Fuzzy matching against the IRS BMF (see cnm.er.index), banded into
   auto-accept, review and reject by the thresholds in config/region.yml.

Names that look like a person's name are never logged or stored; only a hash
of the string is kept, so the review files can't leak private landowners.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from cnm.config import load_yaml, settings
from cnm.er.index import Candidate, OrgIndex, Query
from cnm.er.normalize import normalize

GOV_GENERIC = {"maine", "department", "state", "united", "states", "bureau", "office", "division"}

ORG_WORDS = {
    "trust", "conservancy", "conservation", "association", "society", "foundation", "club",
    "council", "alliance", "fund", "land", "lands", "preserve", "district", "department",
    "service", "nation", "tribe", "band", "company", "partnership", "center", "institute",
    "network", "commission", "authority", "university", "college", "school", "church",
    "friends", "audubon", "watershed", "river", "lake", "lakes", "forest", "forests",
    "wildlife", "heritage", "coalition", "federation", "initiative", "project", "inc",
    "corp", "corporation", "llc", "ltd", "town", "city", "county", "board", "agency",
    "program", "partners", "farm", "farms", "museum", "garden", "gardens", "estate",
}


def looks_like_person(raw: str) -> bool:
    """Heuristic: 2 to 4 alphabetic words with no organization word (e.g. 'Jane Q. Doe')."""
    words = re.findall(r"[A-Za-z][A-Za-z'.-]*", raw)
    if not 2 <= len(words) <= 4:
        return False
    lowered = {w.lower().strip(".") for w in words}
    if lowered & ORG_WORDS:
        return False
    return all(w[0].isupper() for w in words if len(w) > 1)


def name_hash(raw: str) -> str:
    return hashlib.sha1(raw.strip().lower().encode()).hexdigest()[:12]


@dataclass
class Resolution:
    raw: str
    source: str
    node_id: str | None
    method: str  # ein | alias | agency | pattern | fuzzy | ignored | none
    band: str  # exact | auto | review | reject | dropped
    score: float
    candidates: list[Candidate] = field(default_factory=list)
    person_like: bool = False

    def public_raw(self) -> str:
        return f"[private name {name_hash(self.raw)}]" if self.person_like else self.raw


@dataclass(frozen=True)
class PublicBody:
    node_id: str
    name: str
    type: str
    parent: str | None
    usaspending: str | None


class AgencyTable:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.bodies: dict[str, PublicBody] = {}
        self.alias_norm: dict[str, str] = {}
        kinds = {"federal": "federal_agency", "state_local": "state_local_agency", "tribal": "tribal_nation"}
        for section, kind in kinds.items():
            for item in raw.get(section, []) or []:
                body = PublicBody(item["id"], item["name"], kind, item.get("parent"), item.get("usaspending"))
                self.bodies[body.node_id] = body
                for alias in [item["name"], *(item.get("aliases") or [])]:
                    self.alias_norm[normalize(alias)] = body.node_id
                if body.usaspending:
                    self.alias_norm[normalize(body.usaspending)] = body.node_id
        self.ignore = {normalize(x) for x in raw.get("ignore", []) or []}
        self.patterns = [
            (re.compile(p["regex"], re.IGNORECASE), p["type"], p["prefix"]) for p in raw.get("patterns", []) or []
        ]
        self.pattern_bodies: dict[str, PublicBody] = {}

    @staticmethod
    def _core(norm: str) -> set[str]:
        return set(norm.split()) - GOV_GENERIC

    def match(self, raw: str) -> tuple[str | None, float, str]:
        norm = normalize(raw)
        if norm in self.ignore:
            return None, 100.0, "ignored"
        if norm in self.alias_norm:
            return self.alias_norm[norm], 100.0, "agency"
        core = self._core(norm)
        best: tuple[str | None, float] = (None, 0.0)
        if core:
            for alias, node_id in self.alias_norm.items():
                acore = self._core(alias)
                if not acore:
                    continue
                score = fuzz.token_sort_ratio(" ".join(sorted(core)), " ".join(sorted(acore)))
                if score > best[1]:
                    best = (node_id, score)
        if best[0] and best[1] >= 92:
            return best[0], best[1], "agency"
        for regex, kind, prefix in self.patterns:
            if regex.search(raw):
                slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
                node_id = f"{prefix}{slug}"
                self.pattern_bodies.setdefault(node_id, PublicBody(node_id, raw.strip(), kind, None, None))
                return node_id, 95.0, "pattern"
        return None, 0.0, "none"

    def get(self, node_id: str) -> PublicBody | None:
        return self.bodies.get(node_id) or self.pattern_bodies.get(node_id)


def load_aliases() -> dict[str, str]:
    raw = load_yaml("aliases.yml") or {}
    assert isinstance(raw, dict)
    return {normalize(k): str(v) for k, v in raw.items()}


class Resolver:
    def __init__(self, index: OrgIndex, agencies: AgencyTable, aliases: dict[str, str] | None = None) -> None:
        er = settings().entity_resolution
        self.index = index
        self.agencies = agencies
        self.aliases = aliases if aliases is not None else load_aliases()
        self.auto = er.auto_accept
        self.floor = er.review_floor
        self._cache: dict[tuple[Any, ...], Resolution] = {}

    def resolve(
        self,
        raw: str,
        source: str,
        *,
        ein: str | None = None,
        state: str | None = None,
        city: str | None = None,
        zip_code: str | None = None,
        state_is_hint: bool = True,
        public_body: bool | None = None,
    ) -> Resolution:
        key = (raw, ein, state, city, zip_code, state_is_hint, public_body)
        if key in self._cache:
            cached = self._cache[key]
            return Resolution(raw, source, cached.node_id, cached.method, cached.band, cached.score,
                              cached.candidates, cached.person_like)
        res = self._resolve(raw, source, ein, state, city, zip_code, state_is_hint, public_body)
        self._cache[key] = res
        return res

    def _resolve(
        self, raw: str, source: str, ein: str | None, state: str | None, city: str | None,
        zip_code: str | None, state_is_hint: bool, public_body: bool | None,
    ) -> Resolution:
        if ein:
            return Resolution(raw, source, f"ein:{ein.zfill(9)}", "ein", "exact", 100.0)
        norm = normalize(raw)
        if not norm:
            return Resolution(raw, source, None, "none", "dropped", 0.0)
        if norm in self.aliases:
            target = self.aliases[norm]
            if target == "drop":
                return Resolution(raw, source, None, "alias", "dropped", 100.0)
            return Resolution(raw, source, target, "alias", "exact", 100.0)
        node_id, score, method = self.agencies.match(raw)
        if method == "ignored":
            return Resolution(raw, source, None, "ignored", "dropped", 100.0)
        if node_id:
            return Resolution(raw, source, node_id, method, "exact" if score >= 99 else "auto", score)
        if public_body:
            # A named public body we don't track (e.g. a town or an unrelated agency).
            return Resolution(raw, source, None, "none", "dropped", 0.0)
        person = looks_like_person(raw)
        cands = self.index.query(Query(raw, state, city, zip_code, state_is_hint))
        if not cands:
            return Resolution(raw, source, None, "fuzzy", "reject", 0.0, [], person)
        top = cands[0]
        band = "auto" if top.score >= self.auto else "review" if top.score >= self.floor else "reject"
        if band == "auto" and len(cands) > 1:
            second = cands[1]
            if second.score >= self.auto and top.score - second.score < 3 and top.location <= second.location:
                band = "review"  # two near-identical candidates and no location to break the tie
        if person and band != "auto":
            band = "reject"
        return Resolution(raw, source, f"ein:{top.ein}" if band != "reject" else None, "fuzzy", band,
                          round(top.score, 1), cands[:3], person)
