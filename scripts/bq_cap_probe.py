"""Show how BigQuery handles the agent's bytes-billed cap.

Runs one small query as the read-only service account with the cap set to
1 byte and the cache off, then prints what the server recorded for the job:
the cap it saw, bytes processed and bytes billed, and any error. Needs
CNM_BQ_PROJECT and CNM_BQ_SERVICE_ACCOUNT, like the live tests.

    uv run python scripts/bq_cap_probe.py
"""

from __future__ import annotations

from typing import Any

from cnm.agent.bq_store import BigQueryStore

QUERIES = [
    "SELECT COUNT(*) FROM evidence",
    "SELECT MAX(LENGTH(source_name)) FROM evidence",
]


def probe(s: BigQueryStore, sql: str, cap: int) -> None:
    """Run sql with the given cap and print the job's server-side numbers."""
    cfg: Any = s.job_config([])
    cfg.maximum_bytes_billed = cap
    cfg.use_query_cache = False
    job = s.client.query(sql, job_config=cfg, location=s.location)
    try:
        job.result()
        outcome = "ran"
    except Exception as exc:  # report whatever the server said
        outcome = f"refused: {type(exc).__name__}: {str(exc)[:160]}"
    print(f"\n{sql}")
    print(f"  cap sent {cap:,}; cap on job {job.maximum_bytes_billed}")
    print(f"  processed {job.total_bytes_processed}; billed {job.total_bytes_billed}")
    print(f"  cache hit {job.cache_hit}; {outcome}")


def main() -> None:
    s = BigQueryStore.from_env()
    print(f"running as {s.client._credentials.service_account_email}")
    for sql in QUERIES:
        probe(s, sql, 1)


if __name__ == "__main__":
    main()
