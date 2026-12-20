"""Live BigQuery load: export, load into a throwaway dataset, check everything against DuckDB, delete it.

Runs only with CNM_BQ_PROJECT set and Google application default credentials
(`gcloud auth application-default login`):
    CNM_BQ_PROJECT=cnm-sandbox uv run pytest -m bigquery
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cnm import db

PROJECT = os.environ.get("CNM_BQ_PROJECT")
pytestmark = [
    pytest.mark.bigquery,
    pytest.mark.skipif(not PROJECT, reason="set CNM_BQ_PROJECT to run the live BigQuery test"),
    pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first"),
]


def test_live_load_matches_duckdb(tmp_path: Path) -> None:
    bigquery = pytest.importorskip("google.cloud.bigquery")
    from cnm import bq

    assert PROJECT
    dataset = f"cnm_test_{datetime.now(UTC):%Y%m%d_%H%M%S}"
    client = bigquery.Client(project=PROJECT, location="US")
    try:
        checks = bq.run(PROJECT, dataset, "US", client=client, files=tmp_path)
        for c in checks:
            print(f"{'PASS' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
        assert all(c.ok for c in checks), [c for c in checks if not c.ok]
    finally:
        client.delete_dataset(f"{PROJECT}.{dataset}", delete_contents=True, not_found_ok=True)
