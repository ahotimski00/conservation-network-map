"""Flag names in published files that look like individual people rather than organizations."""
import csv
import json
import re
from pathlib import Path

ORG_WORDS = (
    r"trust|conserv|land|fund|foundation|society|association|assoc|club|council|inc|corp|co\b|company|"
    r"llc|lp\b|ltd|town|city|county|state|department|dept|bureau|service|agency|commission|district|"
    r"authority|university|college|school|church|nature|wildlife|forest|river|lake|pond|watershed|"
    r"alliance|coalition|network|partners|partnership|institute|center|centre|cooperative|coop|group|"
    r"project|national|federal|maine|united states|us\b|u\.s\.|heritage|preserve|audubon|appalachian|"
    r"mountain|island|bay|harbor|museum|library|tribe|nation|band|penobscot|passamaquoddy|maliseet|"
    r"micmac|mi'kmaq|wabanaki|park|garden|farm|farms|timber|timberlands|woodlands|lumber|paper|energy|"
    r"power|hydro|holdings|properties|realty|estate|associates|federation|initiative|program|board|"
    r"office|academy|camp|camps|ymca|ywca|scouts|grange|legion|hospital|army|navy|air force|guard|"
    r"railroad|rail|water|sewer|utility|utilities|cemetery|historical|trails?|sportsman|sportsmen|"
    r"rod and gun|fish|game|club|research|lab|bank"
)
ORG = re.compile(rf"\b({ORG_WORDS})", re.I)


def names() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for n in json.loads(Path("web/public/data/nodes.json").read_text()):
        out.append(("nodes.json", n.get("name", "")))
    for f in ("review/er_labels.csv", "review/uncertain_matches.csv"):
        with open(f, newline="") as fh:
            out.extend((f, r.get("raw_name", "")) for r in csv.DictReader(fh))
    return out


def main() -> None:
    allnames = names()
    flagged = sorted({(f, n) for f, n in allnames if n and not ORG.search(n)})
    print(f"names checked: {len(allnames)}; without an organization word: {len(flagged)}")
    for f, n in flagged[:40]:
        print(f"  {f}: {n}")


if __name__ == "__main__":
    main()
