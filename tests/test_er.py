from __future__ import annotations

import polars as pl
import pytest

from cnm.er.index import OrgIndex, Query, build_norm_table
from cnm.er.normalize import dba_alias, normalize
from cnm.er.resolve import AgencyTable, Resolver, looks_like_person


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("The Conservation Fund", "Conservation Fund, A Nonprofit Corporation"),
        ("Society for the Protection of NH Forests", "Society for the Protection of New Hampshire Forests"),
        ("The Forest Society of Maine", "FOREST SOCIETY OF MAINE"),
        ("Little Compton Ag. Conservancy Trust", "Little Compton Agricultural Conservancy Trust"),
        ("Kittery Land Trust, Inc.", "Kittery Land Trust"),
    ],
)
def test_normalize_collapses_variants(a: str, b: str) -> None:
    assert normalize(a) == normalize(b)


def test_dba_alias() -> None:
    assert dba_alias("Coastal Rivers Inc d/b/a Coastal Rivers Conservation Trust") == "Coastal Rivers Conservation Trust"
    assert dba_alias("Kennebec Land Trust") is None


def test_person_heuristic() -> None:
    assert looks_like_person("Jane Q. Doe")
    assert not looks_like_person("Bangor Land Trust")
    assert not looks_like_person("Maine Audubon")


def _bmf() -> pl.DataFrame:
    rows = [
        ("010000001", "KENNEBUNK LAND TRUST", None, "KENNEBUNK", "ME", "04043"),
        ("010000002", "KITTERY LAND TRUST INC", None, "KITTERY", "ME", "03904"),
        ("010000003", "FOREST SOCIETY OF MAINE", None, "BANGOR", "ME", "04401"),
        ("010000004", "THE CONSERVATION FUND A NONPROFIT CORPORATION", None, "ARLINGTON", "VA", "22209"),
        ("010000005", "SAVE THE DUNES CONSERVATION FUND INC", None, "MICHIGAN CITY", "IN", "46360"),
        ("010000006", "COASTAL RIVERS INC", "COASTAL RIVERS CONSERVATION TRUST", "DAMARISCOTTA", "ME", "04543"),
    ] + [(f"02{i:07d}", f"TOWN {i} LAND TRUST", None, "X", "MA", "01000") for i in range(200)]
    return pl.DataFrame(
        rows, schema=["ein", "name", "sort_name", "city", "state", "zip"], orient="row"
    ).with_columns(subsection=pl.lit("03"), retrieved_at=pl.lit("t"))


@pytest.fixture(scope="module")
def resolver() -> Resolver:
    index = OrgIndex(build_norm_table(_bmf()))
    agencies = AgencyTable(
        {
            "federal": [{"id": "agency:usfws", "name": "U.S. Fish and Wildlife Service",
                         "aliases": ["US Fish and Wildlife Service"]}],
            "state_local": [{"id": "gov:me-bpl", "name": "Maine Bureau of Parks and Lands"}],
            "ignore": ["Maine Minor Civil Division"],
            "patterns": [{"regex": r"\bwater district\b", "type": "state_local_agency", "prefix": "gov:me-"}],
        }
    )
    return Resolver(index, agencies, aliases={normalize("Kennebunk LT"): "ein:010000001"})


def test_generic_words_do_not_match(resolver: Resolver) -> None:
    res = resolver.resolve("Kennebunk Land Trust", "test", state="ME")
    assert res.node_id == "ein:010000001" and res.band == "auto"
    assert resolver.index.query(Query("Kittery Land Trust", "ME"))[0].ein == "010000002"
    other = resolver.resolve("Wells Land Trust", "test", state="ME")
    assert other.band == "reject"


def test_variants_and_aliases(resolver: Resolver) -> None:
    assert resolver.resolve("The Forest Society of Maine", "t", state="ME").node_id == "ein:010000003"
    assert resolver.resolve("Conservation Fund, The", "t", state="ME").node_id == "ein:010000004"
    assert resolver.resolve("Coastal Rivers Conservation Trust", "t", state="ME").node_id == "ein:010000006"
    assert resolver.resolve("Kennebunk LT", "t").method == "alias"


def test_public_bodies(resolver: Resolver) -> None:
    assert resolver.resolve("Us Fish And Wildlife Service", "t").node_id == "agency:usfws"
    assert resolver.resolve("Maine Minor Civil Division", "t").band == "dropped"
    assert resolver.resolve("Portland Water District", "t").node_id == "gov:me-portland-water-district"


def test_person_names_never_auto_matched(resolver: Resolver) -> None:
    res = resolver.resolve("Jane Q. Doe", "t", state="ME")
    assert res.node_id is None and res.person_like
    assert "Jane" not in res.public_raw()


def test_clean_org_name_drops_person_tails() -> None:
    from cnm.er.normalize import clean_org_name

    assert clean_org_name("LIBRA FOUNDATION OWEN W WELLS TRUSTEE") == "LIBRA FOUNDATION"
    assert clean_org_name("Smith Family Trust FBO Jane Doe") == "Smith Family Trust"
    assert clean_org_name("Example Charitable Trust Bank of America NA Trustee") == \
        "Example Charitable Trust Bank of America NA Trustee"
    assert clean_org_name("Maine Coast Heritage Trust") == "Maine Coast Heritage Trust"
