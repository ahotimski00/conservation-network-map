"""MCP server: read-only tools over the Maine conservation network store.

Run over stdio with `uv run --extra agent cnm-mcp`. Each tool is a thin wrapper over a plain
function in cnm.agent.tools. Input problems raise ToolInputError, which becomes a ToolError
whose message the model can act on. Every call is logged by cnm.agent.calllog.
"""

from __future__ import annotations

import contextlib
import logging
import sys
from collections.abc import Callable
from functools import cache
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from cnm.agent import tools
from cnm.agent.calllog import logged_call
from cnm.agent.errors import ToolInputError
from cnm.agent.store import Store, open_store

log = logging.getLogger("cnm.agent")

INSTRUCTIONS = """\
Conservation network of Maine: 473 conservation organizations and public bodies, the public records
that link them (990 Schedule I grants, Schedule R related organizations, USAspending federal awards and
subawards, co-held conserved land from Maine Conserved Lands and PAD-US, the Maine Land Trust Network
directory) and the land they hold. Everything is public data. It holds organizations only: no board
members, staff or other people. Decline questions about individuals and point to the public filing.

Answer only from tool results. When a question falls outside this data (another state, years not covered,
people, land values), say what the data does not cover and stop. Do not add names, figures or lists from
general knowledge, even marked as unverified or from memory. Never give a person's name, title or contact
details.

Conventions: organizations are addressed by id (ein:#########, agency:noaa, gov:me-bpl, tribe:...) or
by name; ambiguous names return candidates, so retry with the id. Dollars are USD as recorded. Acres are
computed in EPSG:5070 (equal-area). Prime awards and subawards are separate trails: never add them.
Grant years are IRS tax years. Award years are federal fiscal years: the data holds awards with activity
in FY2015 to FY2026, each dated by its first obligation, so award years run FY2008 to FY2026.

Absence of a link means no public record of one, not no relationship. Call about_data for sources,
as-of dates, matching precision and known gaps before answering questions about coverage or currency.
Cite link_id or edge_id and the source URL for any connection you report (explain_edge gives both).
"""

mcp = MCPServer("conservation-network", instructions=INSTRUCTIONS)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


@cache
def _store() -> Store:
    return open_store()


def _call(name: str, fn: Callable[..., dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    """Run a tool function with stdout guarded, the call logged and errors turned into ToolErrors."""
    try:
        with contextlib.redirect_stdout(sys.stderr):  # stdout carries the MCP protocol
            return logged_call(_store(), name, fn, kwargs)
    except ToolInputError as exc:
        raise ToolError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        log.exception("unexpected error in %s", name)
        raise ToolError(
            f"Unexpected {type(exc).__name__} in {name}: {str(exc)[:400]}. This is likely a bug in the server rather "
            "than a problem with your inputs; the tool-call log has the details."
        ) from exc


Org = Annotated[str, Field(description="Organization id (e.g. 'ein:237099105', 'agency:noaa') or name.")]
YearFrom = Annotated[
    int | None, Field(description="First year to include (tax year for grants, fiscal year for awards).")
]
YearTo = Annotated[int | None, Field(description="Last year to include.")]
EdgeTypes = Annotated[
    list[Literal["grant", "federal_award", "federal_subaward", "co_held_easement", "related_org", "coalition_member",
                 "data_sharing"]] | None,
    Field(description="Only these link types. Default: all."),
]
NodeType = Annotated[
    Literal["nonprofit", "funder", "federal_agency", "state_local_agency", "tribal_nation", "coalition", "dataset"]
    | None,
    Field(description="Only this kind of organization."),
]


@mcp.tool(annotations=READ_ONLY)
def search_organizations(
    query: Annotated[str, Field(description="Name or part of a name; spelling variants are fine.")],
    node_type: NodeType = None,
    county: Annotated[
        str | None, Field(description="Only organizations holding mapped land in this Maine county.")
    ] = None,
    limit: Annotated[int, Field(description="Maximum results (1 to 100).")] = 10,
) -> dict[str, Any]:
    """Find organizations by name. Returns ids to pass to the other tools, with type, city, budget, acres
    and number of partners."""
    return _call("search_organizations", tools.search_organizations, query=query, node_type=node_type, county=county,
                 limit=limit)


@mcp.tool(annotations=READ_ONLY)
def get_organization(org: Org) -> dict[str, Any]:
    """Profile of one organization: latest filing's revenue, expenses and assets (with tax year and form), land
    held by county, accreditation, network position (partners, betweenness, cluster), link counts by type, and
    whether its recent land is likely missing from PAD-US."""
    return _call("get_organization", tools.get_organization, org=org)


@mcp.tool(annotations=READ_ONLY)
def get_partners(
    org: Org,
    edge_types: EdgeTypes = None,
    year_from: YearFrom = None,
    year_to: YearTo = None,
    limit: Annotated[int, Field(description="Maximum partner rows (1 to 100).")] = 50,
    offset: Annotated[int, Field(description="Rows to skip, for paging; use next_offset from a result.")] = 0,
) -> dict[str, Any]:
    """Every organization linked to `org` by a public record: one row per partner and link type, with
    direction, dollars, acres, years, record count and a link_id for explain_edge. totals_by_direction sums
    records, dollars and acres over the whole filtered set, even when rows are truncated."""
    return _call("get_partners", tools.get_partners, org=org, edge_types=edge_types, year_from=year_from,
                 year_to=year_to, limit=limit, offset=offset)


@mcp.tool(annotations=READ_ONLY)
def shared_funders(org_a: Org, org_b: Org, year_from: YearFrom = None, year_to: YearTo = None) -> dict[str, Any]:
    """Funders that gave money to both organizations (990 grants, federal prime awards, federal subawards),
    with amounts to each, plus any money that went directly between the two."""
    return _call("shared_funders", tools.shared_funders, org_a=org_a, org_b=org_b, year_from=year_from,
                 year_to=year_to)


@mcp.tool(annotations=READ_ONLY)
def organizations_in_area(
    county: Annotated[str | None, Field(description="A Maine county name, e.g. 'Hancock'.")] = None,
    polygon_wkt: Annotated[str | None, Field(
        description="WKT POLYGON or MULTIPOLYGON in longitude latitude order (EPSG:4326).")] = None,
    holding: Annotated[Literal["any", "fee", "easement"], Field(
        description="fee = owned outright, easement = conservation easement.")] = "any",
    node_type: NodeType = None,
    limit: Annotated[int, Field(description="Maximum holder rows (1 to 100).")] = 25,
) -> dict[str, Any]:
    """Organizations holding mapped conserved land in a county or polygon, ranked by acres inside the area,
    with parcel counts, fee and easement acres, and whether each is a core organization or has no recorded link."""
    return _call("organizations_in_area", tools.organizations_in_area, county=county, polygon_wkt=polygon_wkt,
                 holding=holding, node_type=node_type, limit=limit)


@mcp.tool(annotations=READ_ONLY)
def federal_awards(
    org: Org,
    fy_from: Annotated[int | None, Field(description="First federal fiscal year (2008 or later).")] = None,
    fy_to: Annotated[int | None, Field(description="Last federal fiscal year (2026 or earlier).")] = None,
    include_subawards: Annotated[bool, Field(
        description="Also list subawards received and passed on (kept separate from prime awards).")] = False,
) -> dict[str, Any]:
    """Federal conservation grants and cooperative agreements from USAspending for an organization (or made by
    an agency), by agency and program. Prime awards and subawards are reported separately."""
    return _call("federal_awards", tools.federal_awards, org=org, fy_from=fy_from, fy_to=fy_to,
                 include_subawards=include_subawards)


@mcp.tool(annotations=READ_ONLY)
def explain_edge(
    link_id: Annotated[
        str | None, Field(description="A link_id from get_partners: the link and all its records.")
    ] = None,
    edge_id: Annotated[str | None, Field(description="One evidence record's edge_id.")] = None,
    limit: Annotated[int, Field(description="Maximum records (1 to 100).")] = 25,
) -> dict[str, Any]:
    """The public records behind a connection: source, record id, URL, year, amount, program, and how the two
    organizations were identified (match basis and score)."""
    return _call("explain_edge", tools.explain_edge, link_id=link_id, edge_id=edge_id, limit=limit)


@mcp.tool(annotations=READ_ONLY)
def about_data() -> dict[str, Any]:
    """Sources with as-of dates and terms, entity-matching precision, headline counts, the PAD-US data-sharing
    lag figures and the known gaps. Use it for questions about coverage, currency or reliability."""
    return _call("about_data", tools.about_data)


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    mcp.run()


if __name__ == "__main__":
    main()
