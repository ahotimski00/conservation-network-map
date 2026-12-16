/**
 * 3D network view: the same nodes, links, filters and selection as the 2D graph, drawn with
 * 3d-force-graph (three.js). Loaded on demand the first time 3D is switched on, so the 2D page
 * stays light. Drag to orbit, scroll to zoom, click an organization to fly to it.
 */
import type { ForceGraph3DInstance } from "3d-force-graph";
import type { EdgeRec, NodeRec } from "./data";
import { mix } from "./format";
import {
  baseNodeSize, catShown, colorFor, edgeVisible, egoMembers, getGraph, selectedNeighbors, tooltipHTML,
} from "./graph";
import { state, subscribe, update } from "./state";

type Label = { visible: boolean };
type N = {
  id: string; rec: NodeRec; x?: number; y?: number; z?: number; fx?: number; fy?: number; fz?: number; lab?: Label;
  vx?: number; vy?: number; vz?: number;
};
type L = { id: string; source: string | N; target: string | N; rec: EdgeRec };
type Vec = { x: number; y: number; z: number };
type Controls = {
  autoRotate: boolean; autoRotateSpeed: number; target: Vec & { setLength(l: number): void };
  maxDistance: number; addEventListener(ev: "change", fn: () => void): void;
};

const BG = "#0d0e1c"; // near-black navy
const EDGE = "rgba(130,150,190,0.20)";
const EDGE_UNVERIFIED = "rgba(130,150,190,0.07)";
const EDGE_DIM = "rgba(130,150,190,0.04)";
const EDGE_HI = "rgba(190,200,220,0.55)"; // matte: no glow, no bright white
const SPREAD = 260; // 2D layout units (about -1.3 to 1.3) to scene units
const SHELL_GAP = 1.3; // outer shell for organizations with no links, relative to the linked core's radius
const MONEY = new Set(["grant", "federal_award", "federal_subaward"]);
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let fg: ForceGraph3DInstance<N, L> | null = null;
let host: HTMLElement | null = null;
let loading: Promise<boolean> | null = null;
let rotating = !reduceMotion;
let settled = false;
let interacted = false; // the visitor has moved the camera: stop re-framing for them
let isolates: N[] = [];
const nodes = new Map<string, N>();

/** Switch the network pane between 2D and 3D. Returns false if 3D could not start (no WebGL). */
export async function setMode(on: boolean): Promise<boolean> {
  const g2 = document.getElementById("graph")!;
  host ??= document.getElementById("graph3d")!;
  if (!on) {
    host.hidden = true;
    g2.hidden = false;
    fg?.pauseAnimation();
    return true;
  }
  const ok = await ensure();
  if (!ok) return false;
  g2.hidden = true;
  host.hidden = false;
  resize3D();
  fg!.resumeAnimation();
  restyle();
  if (settled && state.selected) flyTo(state.selected, 0);
  return true;
}

function ensure(): Promise<boolean> {
  loading ??= build().catch((err: unknown) => {
    console.warn("3D view unavailable", err);
    loading = null;
    return false;
  });
  return loading;
}

async function build(): Promise<boolean> {
  const [{ default: ForceGraph3D }, { CSS2DRenderer, CSS2DObject }] = await Promise.all([
    import("3d-force-graph"),
    import("three/examples/jsm/renderers/CSS2DRenderer.js"),
  ]);
  const el = host!;
  const graph = getGraph();

  // Start from the 2D layout so the 3D picture is recognizably the same network; communities get
  // their own depth band, and organizations with no links sit on a fixed outer shell.
  const iso: N[] = [];
  graph.forEachNode((id, a) => {
    const r = a.rec;
    const n: N = { id, rec: r, x: r.x * SPREAD, y: r.y * SPREAD, z: zFor(r) };
    if (r.iso) iso.push(n);
    nodes.set(id, n);
  });
  isolates = iso;
  placeOnShell(260);
  const links: L[] = [];
  graph.forEachEdge((id, a, s, t) => links.push({ id, source: s, target: t, rec: a.rec }));

  const instance = new ForceGraph3D(el, {
    controlType: "orbit",
    rendererConfig: { antialias: true, alpha: false, preserveDrawingBuffer: true },
    extraRenderers: [new CSS2DRenderer() as never],
  }) as unknown as ForceGraph3DInstance<N, L>;
  fg = instance;

  instance
    .backgroundColor(BG)
    .showNavInfo(false)
    .nodeId("id")
    .nodeLabel(() => "") // tooltips use the app's own panel
    .nodeRelSize(0.55)
    .nodeVal((n) => Math.pow(baseNodeSize(n.rec), 3))
    .nodeResolution(14)
    .nodeOpacity(0.92)
    .nodeThreeObjectExtend(true)
    .nodeThreeObject((n) => {
      const div = document.createElement("div");
      div.className = "g3-label";
      div.textContent = n.rec.name;
      const obj = new CSS2DObject(div);
      obj.position.set(0, baseNodeSize(n.rec) * 0.55 + 4, 0);
      obj.visible = false;
      n.lab = obj as unknown as Label;
      return obj as never;
    })
    .linkSource("source")
    .linkTarget("target")
    .linkOpacity(1)
    .linkDirectionalParticleSpeed((l) => 0.004 + 0.004 * Math.min(1, (l.rec.amt ?? 0) / 5e6))
    .linkDirectionalParticleWidth(1.6)
    .d3VelocityDecay(0.35)
    .warmupTicks(reduceMotion ? 300 : 160) // most of the layout runs before the first frame
    .cooldownTicks(reduceMotion ? 0 : 120)
    .onEngineTick(settle)
    .onEngineStop(() => {
      settle();
      if (!interacted && !state.selected && !egoMembers()) fit();
    })
    .onNodeClick((n) => {
      stopRotate();
      update({ selected: n.id });
    })
    .onBackgroundClick(() => {
      if (state.selected) update({ selected: null, ego: 0 });
    })
    .onNodeHover((n) => {
      el.style.cursor = n ? "pointer" : "";
      const tip = document.getElementById("graph-tip")!;
      if (n) {
        tip.innerHTML = tooltipHTML(n.rec, n.id);
        tip.hidden = false;
      } else tip.hidden = true;
      update({ hovered: n ? n.id : null });
    })
    .graphData({ nodes: [...nodes.values()], links });

  const charge = instance.d3Force("charge") as { strength(v: number): unknown } | undefined;
  charge?.strength(-70);
  const link = instance.d3Force("link") as { distance(v: number): unknown } | undefined;
  link?.distance(42);
  // Gentle pull toward the center so small linked groups don't drift off into the distance.
  let simNodes: N[] = [];
  const gravity = Object.assign(
    (alpha: number) => {
      for (const n of simNodes) {
        if (n.fx !== undefined) continue;
        const k = 0.035 * alpha;
        n.vx = (n.vx ?? 0) - (n.x ?? 0) * k;
        n.vy = (n.vy ?? 0) - (n.y ?? 0) * k;
        n.vz = (n.vz ?? 0) - (n.z ?? 0) * k;
      }
    },
    { initialize: (ns: N[]) => (simNodes = ns) },
  );
  instance.d3Force("gravity", gravity as never);

  const controls = instance.controls() as Controls;
  controls.autoRotate = rotating;
  controls.autoRotateSpeed = 0.35;
  const touched = () => {
    interacted = true;
    stopRotate();
  };
  el.addEventListener("pointerdown", touched, { once: true });
  el.addEventListener("wheel", touched, { once: true, passive: true });
  el.addEventListener("mousemove", (ev) => {
    const tip = document.getElementById("graph-tip")!;
    if (tip.hidden) return;
    const box = el.parentElement!.getBoundingClientRect();
    tip.style.left = `${Math.min(ev.clientX - box.left + 14, box.width - 310)}px`;
    tip.style.top = `${ev.clientY - box.top + 14}px`;
  });
  el.addEventListener("mouseleave", () => {
    document.getElementById("graph-tip")!.hidden = true;
  });

  // Same buttons as 2D: zoom moves the camera along its line of sight; reset frames what is visible.
  const zoom = (k: number) => () => {
    if (!state.graph3d || !fg) return;
    stopRotate();
    const cam = fg.cameraPosition();
    const t = controls.target;
    fg.cameraPosition(
      { x: t.x + (cam.x - t.x) * k, y: t.y + (cam.y - t.y) * k, z: t.z + (cam.z - t.z) * k },
      undefined,
      reduceMotion ? 0 : 300,
    );
  };
  document.getElementById("zoom-in")!.addEventListener("click", zoom(0.7));
  document.getElementById("zoom-out")!.addEventListener("click", zoom(1 / 0.7));
  document.getElementById("zoom-reset")!.addEventListener("click", () => {
    if (state.graph3d) fit();
  });

  new ResizeObserver(() => resize3D()).observe(el);
  subscribe((s, changed) => {
    if (!fg) return;
    if (changed.has("view")) {
      if (s.view === "network" && s.graph3d) fg.resumeAnimation();
      else fg.pauseAnimation();
    }
    if (!s.graph3d) return;
    if (changed.has("sizeMode")) fg.nodeVal(fg.nodeVal());
    restyle();
    if (changed.has("selected") && s.selected && !s.ego) flyTo(s.selected);
    if (changed.has("ego") || (changed.has("selected") && s.ego)) setTimeout(fit, 50);
  });

  if (location.search.includes("debug")) (window as unknown as Record<string, unknown>).__cnm3d = instance;
  document.body.dataset.graph3dReady = "1";
  return true;
}

function zFor(r: NodeRec): number {
  // Spread communities through depth so the 3D view has layers, with a little jitter inside each.
  const band = r.comm === undefined ? 0 : ((r.comm * 7) % 9) - 4;
  return band * 38 + (hash(r.id) - 0.5) * 50;
}

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return ((h >>> 0) % 10000) / 10000;
}

/** After the warm-up layout: size the outer shell to the linked core, then frame the view. */
function settle(): void {
  if (settled || !fg) return;
  settled = true;
  const radii = [...nodes.values()]
    .filter((n) => !n.rec.iso)
    .map((n) => Math.hypot(n.x ?? 0, n.y ?? 0, n.z ?? 0))
    .sort((a, b) => a - b);
  const core = radii[Math.floor(radii.length * 0.92)] ?? 200;
  placeOnShell(core * SHELL_GAP);
  // Limits: the camera can back away to about twice the whole-network view, and its pivot point
  // stays inside the outer shell, so the network can't be panned or zoomed out of sight.
  const shell = core * SHELL_GAP;
  const cam = fg.camera() as unknown as { fov: number };
  const controls = fg.controls() as Controls;
  controls.maxDistance = (shell / Math.sin((cam.fov * Math.PI) / 360)) * 2;
  controls.addEventListener("change", () => {
    const t = controls.target;
    if (Math.hypot(t.x, t.y, t.z) > shell) t.setLength(shell);
  });
  if (state.selected && nodes.has(state.selected)) flyTo(state.selected, 0);
  else {
    fit(0);
    // Slow devices may take a while to finish the layout: re-frame once more if nobody has moved the camera.
    setTimeout(() => {
      if (!interacted && !state.selected && !egoMembers()) fit();
    }, 3000);
  }
}

/** Fibonacci sphere: even spacing for the organizations with no recorded links. */
function placeOnShell(radius: number): void {
  const ns = [...isolates].sort((a, b) => a.rec.name.localeCompare(b.rec.name));
  const golden = Math.PI * (3 - Math.sqrt(5));
  ns.forEach((n, i) => {
    const y = 1 - (2 * (i + 0.5)) / ns.length;
    const r = Math.sqrt(1 - y * y);
    const th = golden * i;
    n.fx = n.x = Math.cos(th) * r * radius;
    n.fy = n.y = y * radius;
    n.fz = n.z = Math.sin(th) * r * radius;
  });
}

function nodeShown(n: N): boolean {
  const ego = egoMembers();
  if (ego && !ego.has(n.id)) return false;
  if (!state.showIsolates && n.rec.iso && n.id !== state.selected) return false;
  return catShown(n.id);
}

function linkEnds(l: L): [string, string] {
  const s = typeof l.source === "string" ? l.source : l.source.id;
  const t = typeof l.target === "string" ? l.target : l.target.id;
  return [s, t];
}

function linkShown(l: L): boolean {
  if (!edgeVisible(l.rec)) return false;
  const ego = egoMembers();
  if (!ego) return true;
  const [s, t] = linkEnds(l);
  return ego.has(s) && ego.has(t);
}

function focusOf(): { id: string | null; nb: Set<string> } {
  const sel = state.selected;
  if (sel) return { id: sel, nb: selectedNeighbors() };
  const hov = state.hovered;
  if (!hov) return { id: null, nb: new Set() };
  const g = getGraph();
  return { id: hov, nb: g.hasNode(hov) ? new Set(g.neighbors(hov)) : new Set() };
}

/** Re-apply colors, visibility, highlighted links, particles and labels from the shared state. */
function restyle(): void {
  if (!fg) return;
  const f = focusOf();
  const touches = (l: L) => {
    const [s, t] = linkEnds(l);
    return f.id !== null && (s === f.id || t === f.id);
  };
  fg.nodeVisibility(nodeShown)
    .linkVisibility(linkShown)
    .nodeColor((n) => {
      const base = colorFor(n.rec.type);
      const unknownSize = (n.rec.type === "nonprofit" || n.rec.type === "funder") && !n.rec.budget;
      const c = unknownSize ? mix(base, BG, 0.5) : base;
      if (!f.id || n.id === f.id || f.nb.has(n.id)) return c;
      return mix(c, BG, 0.82);
    })
    .linkColor((l) => {
      if (f.id) return touches(l) ? EDGE_HI : EDGE_DIM;
      return l.rec.status === "unverified_text" ? EDGE_UNVERIFIED : EDGE;
    })
    .linkWidth((l) => (touches(l) ? 0.5 : 0))
    .linkDirectionalParticles((l) => (!reduceMotion && state.selected && touches(l) && MONEY.has(l.rec.type) ? 3 : 0))
    .linkDirectionalParticleColor((l) => {
      const src = nodes.get(linkEnds(l)[0]);
      return src ? colorFor(src.rec.type) : "#ffffff";
    });

  // Names: off unless "Show names" is on; then the focused organization and its partners, or the
  // largest organizations when nothing is selected, so the scene never fills with text.
  for (const n of nodes.values()) {
    if (!n.lab) continue;
    let on = false;
    if (state.showLabels && nodeShown(n)) {
      if (f.id) on = n.id === f.id || (state.selected !== null && f.nb.size <= 40 && f.nb.has(n.id));
      else on = baseNodeSize(n.rec) >= 12;
    }
    n.lab.visible = on;
  }
}

function flyTo(id: string, ms = reduceMotion ? 0 : 1200): void {
  const n = nodes.get(id);
  if (!fg || !n || n.x === undefined) return;
  const x = n.x ?? 0;
  const y = n.y ?? 0;
  const z = n.z ?? 0;
  const dist = 110 + 10 * baseNodeSize(n.rec);
  const r = Math.hypot(x, y, z);
  const pos = r < 1 ? { x, y, z: z + dist } : { x: x * (1 + dist / r), y: y * (1 + dist / r), z: z * (1 + dist / r) };
  stopRotate();
  fg.cameraPosition(pos, { x, y, z }, ms);
}

/** Frame every visible node: aim at their center and back the camera off along its current line of sight. */
function fit(ms = reduceMotion ? 0 : 700): void {
  if (!fg) return;
  // Frame the linked core (the outer shell of unlinked organizations may run past the edges);
  // in ego view, frame everything that is left.
  const ego = egoMembers() !== null;
  const shown = [...nodes.values()].filter((n) => nodeShown(n) && n.x !== undefined && (ego || !n.rec.iso));
  if (!shown.length) return;
  const c = { x: 0, y: 0, z: 0 };
  for (const n of shown) {
    c.x += n.x! / shown.length;
    c.y += n.y! / shown.length;
    c.z += n.z! / shown.length;
  }
  // 96th percentile distance, so a few far-flung small groups don't shrink the whole picture.
  const ds = shown.map((n) => Math.hypot(n.x! - c.x, n.y! - c.y, n.z! - c.z)).sort((x, y) => x - y);
  const radius = Math.max(40, ds[Math.min(ds.length - 1, Math.floor(ds.length * 0.96))] ?? 40);
  const cam = fg.camera() as unknown as { fov: number; aspect: number; position: { x: number; y: number; z: number } };
  const half = (Math.min(cam.fov, cam.fov * (cam.aspect || 1)) * Math.PI) / 360;
  const dist = (radius / Math.sin(half)) * 1.02;
  const p = cam.position;
  let d = { x: p.x - c.x, y: p.y - c.y, z: p.z - c.z };
  const len = Math.hypot(d.x, d.y, d.z);
  d = len > 1 ? { x: d.x / len, y: d.y / len, z: d.z / len } : { x: 0, y: 0, z: 1 };
  fg.cameraPosition({ x: c.x + d.x * dist, y: c.y + d.y * dist, z: c.z + d.z * dist }, c, ms);
}

function stopRotate(): void {
  if (!rotating || !fg) return;
  rotating = false;
  (fg.controls() as Controls).autoRotate = false;
}

function resize3D(): void {
  if (!fg || !host || host.hidden) return;
  const w = host.clientWidth;
  const h = host.clientHeight;
  if (w && h) fg.width(w).height(h);
}
