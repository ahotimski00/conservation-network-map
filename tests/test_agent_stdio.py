"""End to end: start the MCP server over stdio, as Claude does, and call tools through the official client."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from cnm import db

pytestmark = pytest.mark.skipif(not db.DB_PATH.exists(), reason="run `uv run cnm db` first")


def test_stdio_round_trip(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    log = tmp_path / "calls.jsonl"
    env = {**os.environ, "CNM_LOG_PATH": str(log), "CNM_RUN_TAG": "test/stdio"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "cnm.agent.server"], env=env)

    async def session() -> dict[str, object]:
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            init = await s.initialize()
            tools = await s.list_tools()
            ok = await s.call_tool("federal_awards", {"org": "Maine Rivers"})
            bad = await s.call_tool("get_organization", {"org": "Land Trust"})
            return {"init": init, "tools": tools, "ok": ok, "bad": bad}

    out = asyncio.run(asyncio.wait_for(session(), 90))
    assert out["init"].server_info.name == "conservation-network"  # type: ignore[attr-defined]
    assert "organizations only" in (out["init"].instructions or "")  # type: ignore[attr-defined]
    assert len(out["tools"].tools) == 8  # type: ignore[attr-defined]
    ok, bad = out["ok"], out["bad"]
    assert not ok.is_error  # type: ignore[attr-defined]
    body = ok.structured_content or json.loads(ok.content[0].text)  # type: ignore[attr-defined]
    assert body["prime_awards_received"]["total_usd"] > 1e7
    assert bad.is_error and "ambiguous" in bad.content[0].text  # type: ignore[attr-defined]

    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["tool"] for x in lines] == ["federal_awards", "get_organization"]
    assert all(x["run_tag"] == "test/stdio" for x in lines)
