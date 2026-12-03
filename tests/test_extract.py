from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from cnm.extract import ask_claude, chunks, html_to_text, quote_in_text, redact_people

PAGE = """<html><head><style>.x{}</style><script>var a=1;</script></head><body>
<nav>Home | About</nav>
<h1>Annual Report 2024</h1>
<p>This year we closed the Example Brook easement together with the Example River Land Trust,
which will co-hold the easement.</p>
<p>Executive director Jane Q. Doe thanked the Example Family Foundation for its grant.</p>
<p>With support from the Example Family Foundation, we restored 4 miles of trail.</p>
</body></html>"""


def test_html_to_text_drops_scripts_and_nav() -> None:
    text = html_to_text(PAGE)
    assert "var a" not in text and "Home | About" not in text
    assert "Example River Land Trust" in text


def test_quote_must_appear_verbatim() -> None:
    text = html_to_text(PAGE)
    assert quote_in_text("With support from the Example Family Foundation, we restored 4 miles of trail.", text)
    assert not quote_in_text("The Example Family Foundation funded our trail work.", text)
    assert not quote_in_text("short", text)


def test_people_are_redacted_from_quotes() -> None:
    q = "Executive director Jane Q. Doe thanked the Example Family Foundation for its grant."
    out = redact_people(q)
    assert "Jane" not in out and "Example Family Foundation" in out


def test_chunks_keep_all_text() -> None:
    text = "\n".join(f"paragraph {i} " + "x" * 50 for i in range(500))
    parts = chunks(text, size=2000)
    assert len(parts) > 1 and "".join(parts).replace("\n", "") == text.replace("\n", "")


class _FakeMessages:
    def __init__(self, payload: dict[str, Any], stop: str = "end_turn") -> None:
        self.payload = payload
        self.stop = stop
        self.calls: list[dict[str, Any]] = []

    def create(self, **kw: Any) -> Any:
        self.calls.append(kw)
        return SimpleNamespace(stop_reason=self.stop,
                               content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])


def test_ask_claude_parses_structured_output_and_sets_request_shape() -> None:
    payload = {"partners": [{"name": "Example River Land Trust", "relationship": "co-owned or co-held land",
                             "quote": "which will co-hold the easement."}]}
    msgs = _FakeMessages(payload)
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs))
    out = ask_claude(client, "Example Coast Land Trust", "https://example.org/report", html_to_text(PAGE))
    assert [p.name for p in out] == ["Example River Land Trust"]
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in call["betas"]
    assert call["output_config"]["format"]["type"] == "json_schema"


def test_refusals_yield_nothing() -> None:
    msgs = _FakeMessages({"partners": []}, stop="refusal")
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs))
    assert ask_claude(client, "X", "https://example.org", "text") == []
