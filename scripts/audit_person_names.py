"""Flag names in published files that look like individual people rather than organizations."""
import csv
import json
import re
from pathlib import Path

ORG = re.compile(r"\b(trust|conserv|land|fund|foundation|society|association|assoc|club|council|inc|corp|co\b|company|llc|lp\b|ltd|"
                 r"town|city|county|state|department|dept|bureau|service|agency|commission|district|authority|university|college|"
                 r"school|church|nature|wildlife|forest|river|lake|pond|watershed|alliance|coalition|network|partners|partnership|"
                 r"institute|center|centre|cooperative|coop|group|project|national|federal|maine|united states|us\b|u\.s\.|"
                 r"heritage|preserve|audubon|appalachian|mountain|island|bay|harbor|museum|library|tribe|nation|band|penobscot|"
                 r"passamaquoddy|maliseet|micmac|mi'kmaq|wabanaki|park|garden|farm|farms|timber|timberlands|woodlands|lumber|paper|"
                 r"energy|power|hydro|holdings|properties|realty|estate|associates|federation|initiative|program|board|office|"
                 r"academy|camp|camps|ymca|ywca|scouts|grange|legion|hospital|army|navy|air force|guard|railroad|rail|water|sewer|"
                 r"utility|utilities|cemetery|historical|trails?|sportsman|sportsmen|rod and gun|fish|game|club|research|lab|bank)",
                 re.I)


def names() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for n in json.loads(Path("web/public/data/nodes.json").read_text()):
        out.append(("nodes.json", n.get("name", "")))
    for f in ("review/er_labels.csv", "review/uncertain_matches.csv"):
        for r in csv.DictReader(open(f, newline="")):
            out.append((f, r.get("raw_name", "")))
    return out


def main() -> None:
    allnames = names()
    flagged = sorted({(f, n) for f, n in allnames if n and not ORG.search(n)})
    print(f"names checked: {len(allnames)}; without an organization word: {len(flagged)}")
    for f, n in flagged[:40]:
        print(f"  {f}: {n}")


if __name__ == "__main__":
    main()
