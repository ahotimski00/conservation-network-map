"""Project paths and the region configuration."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel


def find_root() -> Path:
    """Repository root: $CNM_ROOT, else the nearest parent holding pyproject.toml."""
    env = os.environ.get("CNM_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


ROOT = find_root()
CONFIG_DIR = ROOT / "config"
DATA = ROOT / "data"
RAW = DATA / "raw"
INTERIM = DATA / "interim"
PROCESSED = DATA / "processed"
REVIEW = ROOT / "review"
WEB_DATA = ROOT / "web" / "public" / "data"


class Region(BaseModel):
    state: str
    name: str


class IrsSettings(BaseModel):
    index_years: list[int]
    core_ntee_prefixes: list[str]
    funder_ntee_prefixes: list[str]
    regional_funder_ntee_prefixes: list[str]
    workers: int = 6


class UsaSpendingSettings(BaseModel):
    fy_start: int
    fy_end: int
    award_type_codes: list[str]
    subagencies: list[str]
    toptier_agencies: list[str]
    epa_aln_include: list[str] = []
    aln_exclude: list[str] = []


class ArcgisSettings(BaseModel):
    maine_conserved_lands: str
    padus: str


class ErSettings(BaseModel):
    auto_accept: float
    review_floor: float


class Settings(BaseModel):
    region: Region
    irs: IrsSettings
    usaspending: UsaSpendingSettings
    arcgis: ArcgisSettings
    entity_resolution: ErSettings


@lru_cache(maxsize=1)
def settings() -> Settings:
    with open(CONFIG_DIR / "region.yml", encoding="utf-8") as fh:
        return Settings.model_validate(yaml.safe_load(fh))


def load_yaml(name: str) -> object:
    """Load a YAML file from config/, returning None when it doesn't exist."""
    path = CONFIG_DIR / name
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def ensure_dirs() -> None:
    for d in (RAW, INTERIM, PROCESSED, REVIEW, WEB_DATA):
        d.mkdir(parents=True, exist_ok=True)
