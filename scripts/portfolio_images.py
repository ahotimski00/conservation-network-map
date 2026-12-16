"""Convert app screenshots into the 1600x1000 WebP images used on the portfolio Projects page."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs/screenshots"
SIZE = (1600, 1000)
QUALITY = 80
# screenshot name -> portfolio image name
IMAGES = {
    "overview": "conservation_network_overview",
    "selected-org": "conservation_network_selected_org",
    "network-3d-selected": "conservation_network_3d",
    "money-tnc": "conservation_network_money_focus",
}


def convert(src: Path, dst: Path) -> None:
    """Resize a screenshot to SIZE and save it as WebP."""
    with Image.open(src) as im:
        im.convert("RGB").resize(SIZE, Image.LANCZOS).save(dst, "WEBP", quality=QUALITY, method=6)


def main(out_dir: Path) -> None:
    for shot, name in IMAGES.items():
        dst = out_dir / f"{name}.webp"
        convert(SHOTS / f"{shot}.png", dst)
        print(f"{dst.name}: {dst.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
