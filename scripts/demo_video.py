"""Record a captioned walkthrough of the web app as an MP4.

Usage:
    cd web && npm run build && cd ..
    uv run python scripts/demo_video.py [--out presenting/demo.mp4] [--test]

Serves `web/dist/` on a local port, drives headless Chrome through the demo over
the DevTools protocol, records the page with Page.startScreencast and pipes the
frames into ffmpeg. The app runs in an iframe under a dark caption band, so
player controls (which sit at the bottom of the frame) never cover a caption.
A drawn cursor and click ripples are injected into the app. `--test` records only the first
two scenes. Needs Google Chrome and ffmpeg; no new Python packages.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import functools
import http.server
import json
import subprocess
import threading
import time
import urllib.request
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import websockets

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
DEFAULT_OUT = ROOT / "presenting" / "demo.mp4"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEBUG_PORT = 9334
CSS_W, CSS_H, SCALE = 1600, 900, 1.2  # 1920 x 1080 frames
BAND = 72  # caption band height (CSS px) above the app; the app gets CSS_H - BAND
FPS = 30
PACE = 0.6  # multiplies every pause, cursor move and keystroke; set with --pace
CURSOR = "halo"  # "halo" (yellow circle behind a black arrow), "red" (red arrow) or "plain"

OVERLAY_JS = r"""
(() => {
  if (window.__demo) return;
  const s = document.createElement('style');
  s.textContent = `
  #demo-cursor{position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;
    transition:transform .7s cubic-bezier(.4,0,.2,1);transform:translate(720px,420px)}
  #demo-cursor svg{position:relative;display:block;filter:drop-shadow(0 1px 2px rgba(0,0,0,.45))}
  #demo-cursor .halo{display:none;position:absolute;left:-19px;top:-20px;width:44px;height:44px;border-radius:50%;
    background:rgba(255,212,0,.42);box-shadow:0 0 0 2px rgba(240,180,0,.8)}
  #demo-cursor.halo .halo{display:block}
  #demo-cursor.red path{fill:#e03131}
  .demo-ripple{position:fixed;width:30px;height:30px;margin:-15px 0 0 -15px;border-radius:50%;
    border:3px solid #e8590c;z-index:2147483646;pointer-events:none;animation:demo-rip .55s ease-out forwards}
  @keyframes demo-rip{from{transform:scale(.3);opacity:1}to{transform:scale(1.7);opacity:0}}
  #demo-cursor{margin:0;border:0;overflow:visible;background:none;color:inherit}
  .demo-ripple{padding:0;background:none;overflow:visible}
  #demo-cursor{padding:0;inset:0 auto auto 0;width:auto;height:auto}
`;
  document.head.appendChild(s);
  const cur = document.createElement('div');
  cur.id = 'demo-cursor';
  cur.innerHTML = '<div class="halo"></div>'
    + '<svg width="24" height="24" viewBox="0 0 24 24"><path d="M3 2l7 19 2.6-7.4L20 11z" '
    + 'fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  document.body.append(cur);
  // Popovers sit in the top layer; re-showing one moves it above any open modal dialog.
  const raise = (el) => {
    if (!el.showPopover) return;
    if (el.matches(':popover-open')) el.hidePopover();
    el.showPopover();
  };
  cur.popover = 'manual'; raise(cur);
  window.__demo = {
    cursorStyle(name) { cur.className = name; },
    place(x, y) {
      cur.style.transitionDuration = '0ms';
      cur.style.transform = `translate(${x - 3}px,${y - 2}px)`;
      if (document.querySelector('dialog[open]')) raise(cur);
    },
    move(x, y, ms) {
      cur.style.transitionDuration = ms + 'ms';
      cur.style.transform = `translate(${x - 3}px,${y - 2}px)`;
      if (document.querySelector('dialog[open]')) raise(cur);
    },
    ripple(x, y) {
      const r = document.createElement('div'); r.className = 'demo-ripple';
      r.style.left = x + 'px'; r.style.top = y + 'px'; r.style.position = 'fixed'; r.popover = 'manual';
      document.body.appendChild(r); raise(r);
      setTimeout(() => r.remove(), 700);
    },
  };
})();
"""

# Outer page: caption band on top, the app in an iframe below, and the end card over both.
WRAPPER_HTML = f"""<!doctype html><meta charset="utf-8"><title>demo</title>
<style>
  html, body {{ margin: 0; height: 100%; background: #11171c; overflow: hidden; }}
  #band {{ position: fixed; inset: 0 0 auto 0; height: {BAND}px; display: flex; align-items: center;
    justify-content: center; padding: 0 40px; box-sizing: border-box; color: #fff; text-align: center;
    font: 500 24px/1.3 system-ui, -apple-system, "Segoe UI", sans-serif; }}
  #app {{ position: fixed; left: 0; top: {BAND}px; width: 100%; height: calc(100% - {BAND}px); border: 0;
    background: #fff; }}
  #card {{ position: fixed; inset: 0; display: flex; flex-direction: column; align-items: center;
    justify-content: center; gap: 14px; background: #11171c; color: #fff; opacity: 0;
    font: 650 46px/1.2 system-ui, -apple-system, sans-serif; pointer-events: none; }}
  #card.on {{ opacity: 1; }}
  #card small {{ font: 400 22px/1.4 system-ui, -apple-system, sans-serif; opacity: .8; }}
</style>
<div id="band"></div><iframe id="app" src="/?debug=1"></iframe><div id="card"></div>
<script>
  const band = document.getElementById('band'), card = document.getElementById('card');
  window.__band = {{
    caption(t) {{ band.textContent = t || ''; }},
    card(title, sub) {{ card.innerHTML = `<div>${{title}}</div>` + (sub ? `<small>${{sub}}</small>` : '');
      card.classList.add('on'); }},
  }};
</script>"""


async def wait(seconds: float) -> None:
    """Pause for a scripted beat, scaled by PACE."""
    await asyncio.sleep(seconds * PACE)


class Recorder:
    """Turns irregular screencast frames into a constant-rate ffmpeg stream."""

    def __init__(self, out: Path) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg",
             "-framerate", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2",
             "-crf", "20", "-preset", "medium", "-movflags", "+faststart", str(out)],
            stdin=subprocess.PIPE,
        )
        self.start: float | None = None
        self.last: bytes | None = None
        self.written = 0
        self.locked = False  # while True, screencast frames are ignored and push() writes frames
        self.min_ts = 0.0  # frames captured before this (during a locked stretch) are stale

    def frame(self, data: bytes, ts: float) -> None:
        if self.locked or ts < self.min_ts:
            return
        if self.start is None:
            self.start = ts
        self._fill_until(ts)
        self.last = data

    def lock(self, ts: float) -> None:
        """Fill up to ts, then take frames only from push()."""
        self._fill_until(ts)
        self.locked = True

    def push(self, data: bytes) -> None:
        """Write exactly one frame (one step of a frame-locked animation)."""
        if self.proc.stdin is not None:
            self.proc.stdin.write(data)
            self.written += 1
            self.last = data

    def unlock(self, ts: float) -> None:
        """Resume wall-clock filling, shifting the clock so the pushed frames keep their length."""
        if self.start is not None:
            self.start = ts - self.written / FPS
        self.min_ts = ts
        self.locked = False

    def _fill_until(self, ts: float) -> None:
        if self.last is None or self.start is None or self.proc.stdin is None:
            return
        target = int((ts - self.start) * FPS)
        if target - self.written > 3 * FPS:
            print(f"warning: filling {target - self.written} frames (ts {ts:.2f}, start {self.start:.2f})", flush=True)
        while self.written < target:
            self.proc.stdin.write(self.last)
            self.written += 1

    def close(self, end_ts: float) -> None:
        self._fill_until(end_ts)
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait()


class Page:
    """Minimal DevTools client: commands, screencast frames, and demo helpers."""

    def __init__(self, ws: Any, rec: Recorder) -> None:
        self.ws = ws
        self.rec = rec
        self.msg_id = 0
        self.pending: dict[int, asyncio.Future[dict]] = {}
        self.clock_offset: float | None = None  # screencast timestamp minus time.time()
        self.caption_until = 0.0  # a caption stays up at least long enough to read
        self.cur = (723.0, 422.0)  # cursor tip, matching the overlay's start transform

    async def reader(self) -> None:
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.pending:
                self.pending.pop(msg["id"]).set_result(msg.get("result", {}))
            elif msg.get("method") == "Page.screencastFrame":
                p = msg["params"]
                ts = p["metadata"]["timestamp"]
                if self.clock_offset is None:
                    self.clock_offset = ts - time.time()
                self.rec.frame(base64.b64decode(p["data"]), ts)
                await self.ws.send(json.dumps({"id": 0, "method": "Page.screencastFrameAck",
                                               "params": {"sessionId": p["sessionId"]}}))

    async def send(self, method: str, params: dict | None = None) -> dict:
        self.msg_id += 1
        fut: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        self.pending[self.msg_id] = fut
        await self.ws.send(json.dumps({"id": self.msg_id, "method": method, "params": params or {}}))
        return await fut

    async def js(self, expr: str) -> Any:
        """Evaluate in the app iframe."""
        # Promise.resolve adopts promises from the iframe's realm, so async snippets can be awaited too.
        app = "document.getElementById('app').contentWindow"
        return await self.outer(f"Promise.resolve({app}.eval({json.dumps(expr)}))")

    async def outer(self, expr: str) -> Any:
        """Evaluate in the wrapper page (caption band and end card)."""
        r = await self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in r:
            raise RuntimeError(f"JS error in: {expr[:80]}... {r['exceptionDetails'].get('text')}")
        return r.get("result", {}).get("value")

    async def hold(self) -> None:
        """Wait until the current caption has been up long enough to read."""
        left = self.caption_until - time.time()
        if left > 0:
            await asyncio.sleep(left)

    async def caption(self, text: str | None) -> None:
        """Swap the caption, first letting the current one stay up long enough to read."""
        await self.hold()
        await self.outer(f"__band.caption({json.dumps(text)})")
        words = len(text.split()) if text else 0
        self.caption_until = time.time() + (0.6 + words / 4.5 if words else 0.0)

    async def center(self, selector: str, scroll: bool = True) -> tuple[float, float]:
        expr = f"""(() => {{
          const el = document.querySelector({json.dumps(selector)});
          if (!el) return null;
          {"el.scrollIntoView({block: 'nearest'});" if scroll else ""}
          const r = el.getBoundingClientRect();
          return [r.left + r.width / 2, r.top + r.height / 2];
        }})()"""
        pos = await self.js(expr)
        if pos is None:
            raise RuntimeError(f"element not found: {selector}")
        return float(pos[0]), float(pos[1])

    def now_ts(self) -> float:
        return time.time() + (self.clock_offset or 0.0)

    async def move_to(self, x: float, y: float, ms: int = 700) -> None:
        """Glide the cursor one captured frame per step, so motion is smooth however slow capture is."""
        steps = max(1, round(ms * PACE / 1000 * FPS))
        x0, y0 = self.cur
        if self.clock_offset is None:  # not recording yet
            await self.js(f"__demo.place({x}, {y})")
        else:
            wall0 = time.time()
            self.rec.lock(self.now_ts())
            for i in range(1, steps + 1):
                t = i / steps
                e = t * t * (3 - 2 * t)
                await self.js(f"__demo.place({x0 + (x - x0) * e:.1f}, {y0 + (y - y0) * e:.1f})")
                shot = await self.send("Page.captureScreenshot", {"format": "jpeg", "quality": 88})
                self.rec.push(base64.b64decode(shot["data"]))
            self.rec.unlock(self.now_ts())
            # Captions are timed on the wall clock: credit back the capture time the video skipped.
            self.caption_until += (time.time() - wall0) - steps / FPS
        self.cur = (x, y)
        await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y + BAND})
        await asyncio.sleep(0.1)

    async def click(self, selector: str, ms: int = 700) -> None:
        await self.hold()
        x, y = await self.center(selector)
        await self.move_to(x, y, ms)
        await self.js(f"__demo.ripple({x}, {y})")
        for kind in ("mousePressed", "mouseReleased"):
            await self.send("Input.dispatchMouseEvent",
                            {"type": kind, "x": x, "y": y + BAND, "button": "left", "clickCount": 1})
        await wait(0.3)

    async def type(self, text: str, delay: float = 0.09) -> None:
        for ch in text:
            await self.send("Input.insertText", {"text": ch})
            await wait(delay)

    async def key(self, key: str, code: int) -> None:
        for kind in ("keyDown", "keyUp"):
            await self.send("Input.dispatchKeyEvent",
                            {"type": kind, "key": key, "code": key, "windowsVirtualKeyCode": code})
        await asyncio.sleep(0.2)


# JS function: nearest ancestor (or self) that actually scrolls.
SCROLLER = ("((sel) => { let el = document.querySelector(sel);"
            " while (el && el.scrollHeight <= el.clientHeight + 4) el = el.parentElement;"
            " return el || document.scrollingElement; })")


# ---- Scenes. Captions use only figures from README.md. Short captions keep the video short. ----

async def set_year(p: Page, year: int) -> None:
    """Turn off All years and move the slider to a year."""
    if await p.js("document.getElementById('all-years').checked"):
        await p.click("#all-years")
    await p.js(f"(() => {{ const r = document.getElementById('year-range'); r.value = '{year}';"
               " r.dispatchEvent(new Event('input', {bubbles: true})); })()")


async def scene_overview(p: Page) -> None:
    await p.caption("Maine's conservation network: 473 organizations, all from public records.")
    await wait(1.0)


async def scene_search(p: Page) -> None:
    await p.caption(None)
    await p.click("#search-input", ms=500)
    await p.type("maine coast heritage", delay=0.04)
    await p.key("Enter", 13)
    await p.caption("Select an organization: its partners and land light up.")
    await wait(1.2)


async def scene_years(p: Page) -> None:
    await p.click('input[name="graph-dim"][value="2d"]')
    await set_year(p, 2023)
    await p.caption("Replay links and land year by year.")
    await p.click("#year-play")
    await asyncio.sleep(2.8)  # 2023 to 2026 at 0.9 s per year (app timing, not scaled)
    await p.click("#all-years")


async def scene_money(p: Page) -> None:
    """Money tab opens on the selected organization, then a visible click resets it to every recipient."""
    await p.click('[data-view="money"]', ms=500)
    await p.caption("Its federal money for work in Maine: agency, program, organization.")
    await wait(2.0)
    await p.click("#details [data-action=back]", ms=600)
    await p.caption("Back to the summary: all federal conservation money in Maine.")
    await wait(2.4)


async def scene_data_sharing(p: Page) -> None:
    await p.caption(None)
    await p.click('[data-view="network"]')
    await p.key("Escape", 27)
    await p.caption("Data sharing: land conserved since 2022 that the national inventory likely lacks.")
    await p.js("""(() => {
      const h = [...document.querySelectorAll('#summary h3')].find(h => h.textContent.trim() === 'Data sharing');
      h.scrollIntoView({behavior: 'smooth', block: 'start'});
    })()""")
    await p.click("#summary [data-action=recent]")
    await p.caption("About 498 parcels, outlined on the map.")
    await wait(2.5)
    await p.click("#summary [data-action=recent]")


async def scene_3d(p: Page) -> None:
    """3D view: the network turning slowly, then one organization's money links animated."""
    # Typing waits on 3D frames, so the organization is picked in 2D (in the full demo, the search scene).
    if await p.js("location.hash.includes('org=')") is False:
        await p.click("#search-input")
        await p.type("maine coast heritage")
        await wait(0.4)
        await p.key("Enter", 13)
    await p.click('input[name="graph-dim"][value="3d"]', ms=500)
    await p.caption("In 3D, its funding flows along the links.")
    for _ in range(40):  # wait for the 3D code to load and fly to the organization
        if await p.js("document.body.dataset.graph3dReady || ''") == "1":
            break
        await asyncio.sleep(0.25)
    await asyncio.sleep(0.3)
    await orbit(p, seconds=5.0, degrees=55)
    # Live 3D drawing slows real-time capture; the next scene leaves this view, so stop drawing now.
    await p.js("window.__cnm3d.pauseAnimation()")


# Per frame during the close-up: orbit the camera one step, let the page draw, report draw ticks.
ORBIT_STEP_JS = """(async (rad, f) => {
  const fg = window.__cnm3d, c = fg.controls(), t = c.target, cam = fg.cameraPosition();
  const dx = (cam.x - t.x) * f, dy = (cam.y - t.y) * f, dz = (cam.z - t.z) * f;
  const cs = Math.cos(rad), sn = Math.sin(rad);
  fg.cameraPosition({x: t.x + dx * cs - dz * sn, y: t.y + dy, z: t.z + dx * sn + dz * cs}, {x: t.x, y: t.y, z: t.z}, 0);
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const n = window.__ticks || 0; window.__ticks = 0; return n;
})"""


async def orbit(p: Page, seconds: float, degrees: float, zoom: float = 1.0, crop: bool = False) -> None:
    """Frame-locked 3D orbit: each video frame is one camera step and one screenshot.

    Real-time screencast captures 3D at only about 6 frames per second, so this stretch is built
    frame by frame instead. Particles move a fixed step per drawn frame, so their speed is scaled
    to the number of frames the page draws between screenshots.
    """
    box = await p.js("(() => { const r = document.querySelector('#graph3d').getBoundingClientRect();"
                     " return [r.left, r.top, r.width, r.height]; })()")
    left, top, _, height = (float(v) for v in box)
    clip_h = height
    clip_w = clip_h * 16 / 9
    clip = {"x": max(0.0, left - 8), "y": top + BAND, "width": clip_w, "height": clip_h,
            "scale": 1920 / clip_w / SCALE}  # optional close-up of the network pane, scaled to full HD
    await p.js("(() => { const tick = () => { window.__ticks = (window.__ticks || 0) + 1;"
               " requestAnimationFrame(tick); };"
               " if (!window.__tickOn) { window.__tickOn = 1; requestAnimationFrame(tick); }"
               " window.__baseSpeed = window.__baseSpeed || window.__cnm3d.linkDirectionalParticleSpeed(); })()")
    frames = round(seconds * FPS)
    step = degrees / frames * 3.14159265 / 180
    dolly = zoom ** (1 / frames)  # camera distance shrinks to `zoom` of its start over the close-up
    p.rec.lock(p.now_ts())
    ticks_seen: list[int] = []
    for i in range(frames):
        ticks = int(await p.js(f"{ORBIT_STEP_JS}({step}, {dolly})"))
        if i:
            ticks_seen.append(ticks)
        if i == 8:  # at real speed the page draws 2 frames per video frame (60 vs 30 per second)
            k = 2 / max(2, sorted(ticks_seen)[len(ticks_seen) // 2])
            await p.js(f"window.__cnm3d.linkDirectionalParticleSpeed(l => {{"
                       f" const b = window.__baseSpeed; return (typeof b === 'function' ? b(l) : b) * {k}; }})")
        params: dict[str, Any] = {"format": "jpeg", "quality": 90, "captureBeyondViewport": False}
        if crop:
            params["clip"] = clip
        shot = await p.send("Page.captureScreenshot", params)
        p.rec.push(base64.b64decode(shot["data"]))
    await p.js("window.__cnm3d.linkDirectionalParticleSpeed(window.__baseSpeed)")
    p.rec.unlock(p.now_ts())
    print(f"orbit: {frames} frames, median draw ticks per frame {sorted(ticks_seen)[len(ticks_seen) // 2]}")


async def scene_end(p: Page) -> None:
    await p.caption(None)
    await p.outer("__band.card('Conservation Network Map: Maine', 'Al Hotimski')")
    await wait(2.5)


SCENES: list[Callable[[Page], Awaitable[None]]] = [
    scene_overview, scene_search, scene_3d, scene_money, scene_end,
]
# Not in the default cut; record with --only years or --only data_sharing.
EXTRA_SCENES: list[Callable[[Page], Awaitable[None]]] = [scene_years, scene_data_sharing]


async def run(ws_url: str, base: str, out: Path, scenes: list[Callable[[Page], Awaitable[None]]]) -> None:
    rec = Recorder(out)
    async with websockets.connect(ws_url, max_size=64 * 2**20) as ws:
        page = Page(ws, rec)
        reader = asyncio.create_task(page.reader())
        await page.send("Page.enable")
        await page.send("Emulation.setDeviceMetricsOverride",
                        {"width": CSS_W, "height": CSS_H, "deviceScaleFactor": SCALE, "mobile": False})
        await page.send("Emulation.setEmulatedMedia",
                        {"features": [{"name": "prefers-color-scheme", "value": "light"}]})
        await page.send("Page.navigate", {"url": f"{base}/__demo.html"})
        deadline = time.time() + 90
        while time.time() < deadline:
            ready = "(() => { const f = document.getElementById('app'); const d = f && f.contentDocument;" \
                " return (d && d.body && d.body.dataset.mapReady) || ''; })()"
            if await page.outer(ready) == "1":
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError("map never became ready")
        over = await page.js("document.scrollingElement.scrollHeight - innerHeight")
        if over > 0:
            print(f"warning: app is {over}px taller than its frame; scenes may scroll it under the band")
        await page.js(OVERLAY_JS)
        await page.js(f"__demo.cursorStyle({json.dumps(CURSOR)})")
        await page.js("window.__cnm && window.__cnm.sigma.refresh()")
        if scene_3d in scenes:
            # Load and lay out the 3D view once off camera, so switching to it on camera is instant.
            await page.js("document.querySelector('input[name=\"graph-dim\"][value=\"3d\"]').click()")
            for _ in range(60):
                if await page.js("document.body.dataset.graph3dReady || ''") == "1":
                    break
                await asyncio.sleep(0.25)
            await asyncio.sleep(2.0)
            await page.js("document.querySelector('input[name=\"graph-dim\"][value=\"2d\"]').click()")
        await asyncio.sleep(1.5)
        await page.send("Page.startScreencast", {"format": "jpeg", "quality": 88,
                                                 "maxWidth": 1920, "maxHeight": 1080,
                                                 "everyNthFrame": 2})  # 3D draws at 60 fps; the video is 30
        await asyncio.sleep(1.0)
        for i, scene in enumerate(scenes):
            print(f"scene {i + 1}: {scene.__name__}")
            await scene(page)
        end = time.time() + (page.clock_offset or 0.0)
        await page.send("Page.stopScreencast")
        reader.cancel()
    rec.close(end)
    print(f"saved {out} ({rec.written / FPS:.1f} s, {out.stat().st_size / 1e6:.1f} MB)")


def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path != "/__demo.html":
                return super().do_GET()
            body = WRAPPER_HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None

    handler = functools.partial(Quiet, directory=str(directory))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--test", action="store_true", help="record only the first two scenes")
    ap.add_argument("--only", nargs="+", metavar="SCENE",
                    help="record only these scenes, by name without the scene_ prefix (e.g. --only 3d)")
    ap.add_argument("--gl", default="metal", choices=["metal", "swiftshader"],
                    help="WebGL backend: metal uses the GPU (smooth); swiftshader is CPU-only (slow)")
    ap.add_argument("--pace", type=float, default=PACE,
                    help="scale for pauses, cursor moves and typing (1.0 = slow and deliberate)")
    ap.add_argument("--cursor", default=CURSOR, choices=["halo", "red", "plain"],
                    help="cursor highlight: yellow halo, red arrow, or plain black arrow")
    args = ap.parse_args()
    globals()["PACE"] = args.pace
    globals()["CURSOR"] = args.cursor
    if not (DIST / "index.html").exists():
        raise SystemExit("web/dist is missing: run `npm run build` in web/ first")
    httpd, base = serve(DIST)
    chrome = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={DEBUG_PORT}",
         f"--use-angle={args.gl}", "--enable-unsafe-swiftshader", "--hide-scrollbars", f"--window-size={CSS_W},{CSS_H}",
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        page_info = None
        for _ in range(50):
            try:
                tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json").read())
                page_info = next(t for t in tabs if t.get("type") == "page")
                break
            except Exception:
                time.sleep(0.2)
        if page_info is None:
            raise SystemExit("Chrome did not start")
        scenes = SCENES[:2] if args.test else SCENES
        if args.only:
            by_name = {f.__name__.removeprefix("scene_"): f for f in [*SCENES, *EXTRA_SCENES]}
            scenes = [by_name[n] for n in args.only]
        asyncio.run(run(page_info["webSocketDebuggerUrl"], base, args.out, scenes))
    finally:
        chrome.terminate()
        httpd.shutdown()


if __name__ == "__main__":
    main()
