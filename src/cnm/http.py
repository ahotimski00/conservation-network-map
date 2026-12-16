"""Polite HTTP client with an on-disk cache for raw downloads.

Every response body is stored under data/raw/<namespace>/ with a JSON sidecar
recording the URL, request body and retrieval time, so a rerun is offline and
every number in the outputs can be traced to the exact response it came from.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from cnm.config import RAW

USER_AGENT = "conservation-network-map/0.1 (public-data research)"
_TIMEOUT = httpx.Timeout(120.0, connect=30.0)
OFFLINE_ENV = "CNM_OFFLINE"


class CacheMiss(RuntimeError):
    """Raised in offline mode when a request is not in the cache."""


def offline() -> bool:
    """True when $CNM_OFFLINE is set: every request must come from data/raw/."""
    return os.environ.get(OFFLINE_ENV, "") not in ("", "0", "false")


def require_online(what: str) -> None:
    """Raise CacheMiss naming `what` when running offline."""
    if offline():
        raise CacheMiss(f"offline mode ({OFFLINE_ENV}=1) and not cached: {what}")


@dataclass(frozen=True)
class Cached:
    body: bytes
    path: Path
    retrieved_at: str
    from_cache: bool


class _RateLimiter:
    """Minimum interval between requests to the same host."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, url: str) -> None:
        host = urlparse(url).netloc
        with self._lock:
            now = time.monotonic()
            due = self._last.get(host, 0.0) + self.min_interval
            delay = max(0.0, due - now)
            self._last[host] = max(now, due)
        if delay:
            time.sleep(delay)


class Fetcher:
    def __init__(self, namespace: str, min_interval: float = 0.25, root: Path = RAW) -> None:
        self.dir = root / namespace
        self.dir.mkdir(parents=True, exist_ok=True)
        self.limiter = _RateLimiter(min_interval)
        self.client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=_TIMEOUT,
            follow_redirects=True,
            transport=httpx.HTTPTransport(retries=3),
        )

    def _key(self, method: str, url: str, params: dict[str, Any] | None, body: Any) -> str:
        blob = json.dumps([method, url, params or {}, body], sort_keys=True, default=str)
        return hashlib.sha1(blob.encode()).hexdigest()

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        name: str | None = None,
        refresh: bool = False,
        suffix: str = ".bin",
    ) -> Cached:
        key = name or self._key(method, url, params, json_body)
        path = self.dir / f"{key}{suffix}"
        meta_path = path.with_suffix(path.suffix + ".json")
        if path.exists() and meta_path.exists() and (not refresh or offline()):  # offline serves even refresh=True
            meta = json.loads(meta_path.read_text())
            return Cached(path.read_bytes(), path, meta["retrieved_at"], True)
        require_online(f"{method} {url} -> {path}")
        last_exc: Exception | None = None
        for attempt in range(4):
            self.limiter.wait(url)
            try:
                resp = self.client.request(method, url, params=params, json=json_body)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError("retryable", request=resp.request, response=resp)
                resp.raise_for_status()
                break
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and status not in (429, 500, 502, 503, 504):
                    raise
                time.sleep(2.0 * (attempt + 1))
        else:
            raise RuntimeError(f"giving up on {url}") from last_exc
        retrieved = datetime.now(UTC).isoformat(timespec="seconds")
        path.write_bytes(resp.content)
        full_url = url + ("?" + urlencode(params) if params else "")
        meta_path.write_text(
            json.dumps({"url": full_url, "method": method, "body": json_body, "retrieved_at": retrieved},
                       indent=1)
        )
        return Cached(resp.content, path, retrieved, False)

    def get(self, url: str, params: dict[str, Any] | None = None, **kw: Any) -> Cached:
        return self._request("GET", url, params=params, **kw)

    def post_json(self, url: str, body: Any, **kw: Any) -> Cached:
        return self._request("POST", url, json_body=body, **kw)

    def get_json(self, url: str, params: dict[str, Any] | None = None, **kw: Any) -> Any:
        return json.loads(self.get(url, params, suffix=".json", **kw).body)

    def post_for_json(self, url: str, body: Any, **kw: Any) -> Any:
        return json.loads(self.post_json(url, body, suffix=".json", **kw).body)
