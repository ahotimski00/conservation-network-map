"""Capture README screenshots of the web app with headless Chrome (DevTools protocol).

Usage: uv run python scripts/screenshots.py [base_url]
Waits for the app's map-ready flag before each capture, so WebGL layers are drawn.
"""

from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import websockets

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
SHOTS = [
    # name, hash, setup script, width, height, color scheme
    ("overview", "", "", 1440, 900, "light"),
    ("selected-org", "#org=ein:237099105", "", 1440, 900, "light"),
    ("ego-view", "#org=ein:237099105&ego=1", "", 1440, 900, "light"),
    ("federal-money", "#view=money", "", 1440, 900, "light"),
    ("year-2012", "#year=2012", "", 1440, 900, "light"),
    ("data-sharing", "", "document.getElementById('recent-toggle').click();"
     " [...document.querySelectorAll('#summary h3')].find(h => h.textContent === 'Data sharing').scrollIntoView()",
     1440, 900, "light"),
    ("table", "#view=table", "", 1440, 900, "light"),
    ("about", "", "document.getElementById('about-open').click()", 1440, 900, "light"),
    ("overview-dark", "", "", 1440, 900, "dark"),
    ("mobile", "", "", 390, 844, "light"),
]


async def capture(ws_url: str, base: str) -> None:
    async with websockets.connect(ws_url, max_size=64 * 2**20) as ws:
        msg_id = 0

        async def send(method: str, params: dict | None = None) -> dict:
            nonlocal msg_id
            msg_id += 1
            await ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
            while True:
                reply = json.loads(await ws.recv())
                if reply.get("id") == msg_id:
                    return reply.get("result", {})

        await send("Page.enable")
        for name, hash_, setup, w, h, scheme in SHOTS:
            await send("Emulation.setDeviceMetricsOverride",
                       {"width": w, "height": h, "deviceScaleFactor": 2, "mobile": w < 600})
            await send("Emulation.setEmulatedMedia",
                       {"features": [{"name": "prefers-color-scheme", "value": scheme}]})
            await send("Page.navigate", {"url": f"{base}/?debug=1&shot={name}{hash_}"})
            deadline = time.time() + 60
            while time.time() < deadline:
                r = await send("Runtime.evaluate", {"expression": "document.body.dataset.mapReady || ''", "returnByValue": True})
                if r.get("result", {}).get("value") == "1":
                    break
                await asyncio.sleep(0.5)
            if setup:
                await send("Runtime.evaluate", {"expression": setup})
            await asyncio.sleep(1.5)
            # Force one graph frame right before capture (headless can skip the first one).
            await send("Runtime.evaluate", {"expression": "window.__cnm && window.__cnm.sigma.refresh()"})
            await asyncio.sleep(1.0)
            shot = await send("Page.captureScreenshot", {"format": "png"})
            (OUT / f"{name}.png").write_bytes(base64.b64decode(shot["data"]))
            print("saved", name)


def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:4173"
    OUT.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--remote-debugging-port=9333", "--use-angle=swiftshader",
         "--enable-unsafe-swiftshader", "--hide-scrollbars", "--window-size=1440,900", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                tabs = json.loads(urllib.request.urlopen("http://127.0.0.1:9333/json").read())
                page = next(t for t in tabs if t.get("type") == "page")
                break
            except Exception:
                time.sleep(0.2)
        asyncio.run(capture(page["webSocketDebuggerUrl"], base))
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
