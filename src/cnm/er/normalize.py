"""Name normalization shared by every matcher.

Goal: two spellings of the same organization normalize to the same string,
while distinctive words survive. "The Conservation Fund" and "Conservation
Fund, A Nonprofit Corporation" both become "conservation fund";
"Society for the Protection of NH Forests" and "Society for the Protection of
New Hampshire Forests" both become "society protection new hampshire forests".
"""

from __future__ import annotations

import re
import unicodedata

# Whole-phrase boilerplate removed before tokenizing.
_PHRASES = [
    r"\ba (?:non ?profit|not for profit) corp(?:oration)?\b",
    r"\ba (?:maine|massachusetts|new hampshire|vermont|delaware|new york) (?:non ?profit )?corp(?:oration)?\b",
    r"\bnon ?profit corp(?:oration)?\b",
    r"\bd ?b ?a\b.*$",  # keep the legal name; the d/b/a name is added as an alias elsewhere
]

ABBREVIATIONS = {
    "assn": "association",
    "assoc": "association",
    "ag": "agricultural",
    "cons": "conservation",
    "conserv": "conservation",
    "consv": "conservation",
    "dept": "department",
    "fdn": "foundation",
    "fndn": "foundation",
    "fnd": "foundation",
    "ctr": "center",
    "intl": "international",
    "mt": "mount",
    "mtn": "mountain",
    "natl": "national",
    "soc": "society",
    "svc": "service",
    "svcs": "services",
    "tr": "trust",
    "wtrshd": "watershed",
    "wildlif": "wildlife",
    "nh": "new hampshire",
    "vt": "vermont",
    "ma": "massachusetts",
    "me": "maine",
    "ny": "new york",
    "us": "united states",
    "usa": "united states",
    "u s": "united states",
    "st": "saint",
    "ifw": "inland fisheries wildlife",
    "mdifw": "maine inland fisheries wildlife",
    "usfws": "united states fish wildlife service",
}

LEGAL = {"inc", "incorporated", "corp", "corporation", "co", "company", "llc", "ltd", "limited", "the"}
STOP = {"of", "for", "and", "a", "an", "at", "in", "on", "to", "&"}

_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")
_SPACES = re.compile(r"\s+")


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def stem(tok: str) -> str:
    """Light plural folding: rivers -> river, lakes -> lake (not 'ss' words)."""
    if len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def normalize(name: str | None) -> str:
    if not name:
        return ""
    s = _ascii(name).lower()
    s = re.sub(r"\((?:formerly|fka|f/k/a|aka|a/k/a)[^)]*\)?", " ", s)
    s = re.sub(r"\bformerly\b.*$", " ", s)
    s = s.replace("&", " and ").replace("'", "").replace("’", "")
    s = _NON_ALNUM.sub(" ", s)
    s = _SPACES.sub(" ", s).strip()
    s = re.sub(r"\bu s\b", "us", s)
    for pat in _PHRASES:
        s = re.sub(pat, " ", s)
    out: list[str] = []
    for tok in s.split():
        tok = ABBREVIATIONS.get(tok, tok)
        out.extend(tok.split())
    return " ".join(stem(t) for t in out if t not in LEGAL and t not in STOP)


def tokens(name: str | None) -> list[str]:
    return normalize(name).split()


def dba_alias(name: str | None) -> str | None:
    """The 'doing business as' part of a name, if any."""
    if not name:
        return None
    m = re.search(r"\bd\s*/?\s*b\s*/?\s*a\b\s*:?\s*(.+)$", name, flags=re.IGNORECASE)
    return m.group(1).strip() if m else None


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




_TRUSTEE_WORD = re.compile(r"^(?:co-)?(?:trustees?|ttees?|tr)\.?$", re.IGNORECASE)
_FBO_TAIL = re.compile(r"\s+(?:f/?b/?o|u/?w|u/?a|for the benefit of)\b.*$", re.IGNORECASE)


def clean_org_name(name: str | None) -> str | None:
    """Drop person-name tails that some IRS legal names carry.

    'Libra Foundation Owen W Wells Trustee' -> 'Libra Foundation';
    'Smith Family Trust FBO Jane Doe' -> 'Smith Family Trust'. Bank trustees
    ('... Bank of America NA Trustee') are organizations and are kept.
    """
    if not name:
        return name
    out = _FBO_TAIL.sub("", name).strip()
    toks = out.split()
    if len(toks) > 2 and _TRUSTEE_WORD.match(toks[-1]):
        for k in (4, 3, 2):
            seg = toks[-1 - k : -1]
            before = toks[-2 - k].lower() if len(toks) - 2 - k >= 0 else ""
            bankish = {w.lower().strip(".") for w in seg} & {"na", "n.a", "bank", "co", "company", "fsb"}
            if before in {"of", "the", "and"} or bankish:
                continue
            if len(seg) == k and len(toks) - 1 - k >= 1 and looks_like_person(" ".join(seg)):
                out = " ".join(toks[: -1 - k])
                break
    return out or name
