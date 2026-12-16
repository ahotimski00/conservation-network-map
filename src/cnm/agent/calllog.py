"""One JSON line per tool call: inputs, SQL, outputs, timing and errors, so every answer is auditable.

The log goes to logs/tool_calls.jsonl (override with $CNM_LOG_PATH). $CNM_RUN_TAG, set in the MCP
client config or by the eval runner, tags every call so a run's calls can be pulled out later.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cnm.agent.store import Store
from cnm.config import ROOT

MAX_RESULT_CHARS = 20_000
SESSION = uuid.uuid4().hex[:8]


def log_path() -> Path:
    return Path(os.environ.get("CNM_LOG_PATH", ROOT / "logs" / "tool_calls.jsonl"))


def run_tag() -> str | None:
    return os.environ.get("CNM_RUN_TAG") or None


def logged_call(store: Store, tool: str, fn: Callable[..., dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
    """Run fn(store, **args), append the log line, and add call_id and as_of to the result."""
    call_id = f"{SESSION}-{uuid.uuid4().hex[:8]}"
    store.trace.clear()
    t0 = time.perf_counter()
    result: dict[str, Any] | None = None
    error: str | None = None
    try:
        result = fn(store, **args)
        result = {"call_id": call_id, **result}
        return result
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        text = json.dumps(result, default=str) if result is not None else None
        line = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "call_id": call_id,
            "session": SESSION,
            "run_tag": run_tag(),
            "tool": tool,
            "args": args,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
            "queries": [{"sql": q.sql, "params": q.params, "rows": q.rows, "ms": round(q.ms, 1)} for q in store.trace],
            "error": error,
            "result_sha1": hashlib.sha1(text.encode()).hexdigest() if text else None,
            "result_chars": len(text) if text else 0,
            "result": (json.loads(text) if text and len(text) <= MAX_RESULT_CHARS
                       else (text[:MAX_RESULT_CHARS] + " [truncated]" if text else None)),
        }
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, default=str) + "\n")


def read_log(path: Path | None = None, run: str | None = None) -> list[dict[str, Any]]:
    """Log lines, optionally only those whose run_tag equals or starts with `run`."""
    p = path or log_path()
    if not p.exists():
        return []
    out = []
    for raw in p.read_text(encoding="utf-8").splitlines():
        rec = json.loads(raw)
        if run is None or (rec.get("run_tag") or "").startswith(run):
            out.append(rec)
    return out
