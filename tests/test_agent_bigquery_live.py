"""Live: the agent's tools on BigQuery, as the read-only service account, and that account cannot write.

Runs the eval oracle tests and the tool tests against the BigQueryStore, then checks that IAM itself
(not just the Store's SELECT-only guard) refuses writes, and that the bytes-billed cap is enforced.
Needs the dataset loaded by `cnm load-bq` and the account from scripts/bq_reader_setup.sh:
    CNM_BQ_PROJECT=cnm-sandbox CNM_BQ_SERVICE_ACCOUNT=cnm-agent-reader@cnm-sandbox.iam.gserviceaccount.com \\
        uv run pytest -m bigquery tests/test_agent_bigquery_live.py
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

import pytest

# The DuckDB tests, collected again here with the BigQuery Store as their `s` fixture.
from test_agent_tools import (  # noqa: F401
    err,
    t,
    test_about_data,
    test_ambiguous_name_lists_candidates,
    test_area_by_county,
    test_area_by_polygon_matches_county_when_box_covers_it,
    test_area_errors,
    test_empty_name,
    test_explain_edge_by_link_and_record,
    test_federal_awards_for_agency,
    test_federal_awards_prime_and_sub_apart,
    test_get_organization,
    test_get_partners_counts_match_links,
    test_get_partners_filters,
    test_only_organizations_are_nodes,
    test_resolve_by_id_name_and_variant,
    test_search_filters,
    test_search_ranks_exact_first,
    test_shared_funders,
    test_unknown_name,
)
from test_eval_oracle import *  # noqa: F403

from cnm import db

PROJECT = os.environ.get("CNM_BQ_PROJECT")
SERVICE_ACCOUNT = os.environ.get("CNM_BQ_SERVICE_ACCOUNT")
pytestmark = [
    pytest.mark.bigquery,
    pytest.mark.skipif(not (PROJECT and SERVICE_ACCOUNT),
                       reason="set CNM_BQ_PROJECT and CNM_BQ_SERVICE_ACCOUNT to run the live agent tests"),
    pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first"),
]


@pytest.fixture(scope="module")
def s():  # type: ignore[no-untyped-def]
    pytest.importorskip("google.cloud.bigquery")
    from cnm.agent.bq_store import BigQueryStore

    return BigQueryStore.from_env()


def test_runs_as_the_service_account(s) -> None:  # type: ignore[no-untyped-def]
    assert s.client._credentials.service_account_email == SERVICE_ACCOUNT


def test_iam_refuses_writes(s) -> None:  # type: ignore[no-untyped-def]
    """Sent straight through the client, past the Store's own SELECT-only guard."""
    from google.api_core.exceptions import Forbidden

    ds = f"`{s.project}.{s.dataset}`"
    probe = f"{s.project}.{s.dataset}.agent_write_probe"
    attempts = [
        f"DELETE FROM {ds}.known_gaps WHERE FALSE",
        f"INSERT INTO {ds}.known_gaps (key, text) SELECT key, text FROM {ds}.known_gaps WHERE FALSE",
        f"CREATE TABLE `{probe}` AS SELECT 1 AS x",
    ]
    try:
        for sql in attempts:
            with pytest.raises(Forbidden):
                s.client.query(sql, location=s.location).result()
        with pytest.raises(Forbidden):
            s.client.create_dataset(f"{s.project}.agent_write_probe")
    finally:  # only matters if a write wrongly succeeded
        with contextlib.suppress(Exception):
            s.client.delete_table(probe, not_found_ok=True)
        with contextlib.suppress(Exception):
            s.client.delete_dataset(f"{s.project}.agent_write_probe", not_found_ok=True)


def test_bytes_billed_cap_is_enforced(s) -> None:  # type: ignore[no-untyped-def]
    from google.api_core.exceptions import GoogleAPICallError

    cfg: Any = s.job_config([])
    cfg.maximum_bytes_billed = 1
    cfg.use_query_cache = False  # a cached result bills nothing and would pass the cap
    # Read a real column: a bare COUNT(*) is answered from table metadata, bills
    # 0 bytes and so never reaches any cap.
    sql = "SELECT MAX(LENGTH(source_name)) FROM evidence"
    with pytest.raises(GoogleAPICallError, match="bytes billed"):
        s.client.query(sql, job_config=cfg, location=s.location).result()
