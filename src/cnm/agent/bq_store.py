"""The agent's Store over BigQuery, running as a read-only service account.

The agent never uses your own Google login for queries. It impersonates a service account (borrows its
identity through short-lived tokens that your login is allowed to request), so no key file exists. That
account holds only BigQuery Data Viewer on the one dataset and Job User on the project: IAM refuses any
write, and tests/test_agent_bigquery_live.py checks that it does. On top of that, this Store sends only
SELECT statements and caps the bytes each query may bill.

Settings (environment):
    CNM_BACKEND=bigquery            pick this Store (cnm.agent.store.open_store)
    CNM_BQ_PROJECT                  Google Cloud project id
    CNM_BQ_SERVICE_ACCOUNT          the read-only account's email; required, there is no fallback
    CNM_BQ_DATASET                  dataset loaded by `cnm load-bq` (default cnm)
    CNM_BQ_LOCATION                 default US
    CNM_BQ_MAX_BYTES                per-query billing cap in bytes (default 1 GB)

Setup: scripts/bq_reader_setup.sh, then `cnm load-bq`. Needs the `bq` extra.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, ClassVar

from cnm.agent.store import QueryTrace, Store

BQ_SCOPE = "https://www.googleapis.com/auth/bigquery"
DEFAULT_MAX_BYTES = 1_000_000_000  # 1 GB: under one US cent per query at on-demand prices
SELECT_ONLY = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
SA_EMAIL = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z0-9-]+\.iam\.gserviceaccount\.com$")


def impersonated_client(project: str, service_account: str, location: str = "US") -> Any:
    """A BigQuery client whose every request runs as `service_account`, via your application default login."""
    import google.auth
    from google.auth import impersonated_credentials
    from google.cloud import bigquery

    if not SA_EMAIL.match(service_account):
        raise RuntimeError(
            f"'{service_account}' is not a service account email (name@project.iam.gserviceaccount.com).")
    source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds = impersonated_credentials.Credentials(
        source_credentials=source, target_principal=service_account, target_scopes=[BQ_SCOPE], lifetime=3600)
    return bigquery.Client(project=project, credentials=creds, location=location)


def _param(value: Any) -> Any:
    from google.cloud import bigquery

    def kind(v: Any) -> str:
        if isinstance(v, bool):
            return "BOOL"
        if isinstance(v, int):
            return "INT64"
        if isinstance(v, float):
            return "FLOAT64"
        return "STRING"

    if isinstance(value, list | tuple):
        return bigquery.ArrayQueryParameter(None, kind(value[0]) if value else "STRING", list(value))
    return bigquery.ScalarQueryParameter(None, kind(value), value)


@dataclass
class BigQueryStore(Store):
    """Same interface as the DuckDB Store; queries go to `project.dataset` as the service account."""

    project: str = ""
    dataset: str = "cnm"
    service_account: str = ""
    location: str = "US"
    max_bytes_billed: int = DEFAULT_MAX_BYTES
    client: Any = None  # built from the settings above when not passed in (tests pass a stand-in)

    dialect: ClassVar[str] = "bigquery"

    @classmethod
    def from_env(cls) -> BigQueryStore:
        project = os.environ.get("CNM_BQ_PROJECT", "").strip()
        sa = os.environ.get("CNM_BQ_SERVICE_ACCOUNT", "").strip()
        if not project:
            raise RuntimeError("CNM_BACKEND=bigquery needs CNM_BQ_PROJECT (the Google Cloud project id).")
        if not sa:
            raise RuntimeError("CNM_BACKEND=bigquery needs CNM_BQ_SERVICE_ACCOUNT. The agent queries BigQuery only "
                               "as the read-only service account, never as your own login.")
        return cls(project=project, service_account=sa,
                   dataset=os.environ.get("CNM_BQ_DATASET", "cnm").strip() or "cnm",
                   location=os.environ.get("CNM_BQ_LOCATION", "US").strip() or "US",
                   max_bytes_billed=int(os.environ.get("CNM_BQ_MAX_BYTES", DEFAULT_MAX_BYTES)))

    def __post_init__(self) -> None:
        if not self.project:
            raise RuntimeError("BigQueryStore needs a project.")
        if self.client is None:
            if not self.service_account:
                raise RuntimeError("BigQueryStore needs service_account; it never runs as your own login.")
            self.client = impersonated_client(self.project, self.service_account, self.location)
        rows = self.rows("SELECT node_id, name FROM organizations")
        self._load_names([(r["node_id"], r["name"]) for r in rows])
        self.trace.clear()  # start-up is not part of any tool call

    def in_list(self, expr: str) -> str:
        return f"{expr} IN UNNEST(?)"

    def job_config(self, params: list[Any]) -> Any:
        from google.cloud import bigquery

        return bigquery.QueryJobConfig(
            default_dataset=f"{self.project}.{self.dataset}",
            query_parameters=[_param(v) for v in params],
            maximum_bytes_billed=self.max_bytes_billed,
            labels={"app": "cnm-agent"},
        )

    def rows(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        if not SELECT_ONLY.match(sql):
            raise PermissionError("The agent's BigQuery Store runs only SELECT queries.")
        params = params or []
        with self._lock:
            t0 = time.perf_counter()
            result = self.client.query(sql, job_config=self.job_config(params), location=self.location).result()
            out = [dict(r.items()) for r in result]
            self.trace.append(QueryTrace(" ".join(sql.split()), params, len(out), (time.perf_counter() - t0) * 1000))
        return out

    def build_info(self) -> dict[str, Any]:
        return {r["key"]: json.loads(r["value"]) for r in self.rows("SELECT key, value FROM build_info")}
