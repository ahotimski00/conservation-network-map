import Graph from "graphology";
import Sigma, { DEFAULT_STYLES } from "sigma";
import type { EdgeRec, NodeRec, NodeType } from "./data";
import { EDGE_LABELS, TYPE_LABELS } from "./data";
import { NODE_CATS, type NodeCat, cssVar, esc, isPublic, mix, money, nodeCat, typeVar } from "./format";
import { edgeInWindow, soloToggle, state, subscribe, update } from "./state";

type NodeAttrs = {
  x: number; y: number; bx: number; by: number; size: number; color: string; fillColor: string; label: string;
  borderColor: string; borderSize: number; rec: NodeRec;
};
type EdgeAttrs = { rec: EdgeRec; size: number; color: string };

const BUDGET_CAP = 25e6;
const NETWORK_CAP = 10e6;
const EDGE_AMT_CAP = 5e6;

type CameraLike = {
  getState(): { x: number; y: number; ratio: number };
  setState(s: object): void;
  animate(s: object, o?: object): Promise<void>;
  zoomIn(o?: object): Promise<void>;
  zoomOut(o?: object): Promise<void>;
  reset(o?: object): Promise<void>;
};
type SigmaLike = {
  on(ev: string, fn: (p: { node: string }) => void): void;
  refresh(): void;
  resize(): void;
  getCamera(): CameraLike;
  getNodeDisplayData(k: string): { x: number; y: number } | undefined;
};

let sigma: SigmaLike | null = null;
let graph: Graph<NodeAttrs, EdgeAttrs>;
let palette: Record<string, string> = {};
let neighborSet = new Set<string>();
let egoSet: Set<string> | null = null;
let animating = 0;
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function getGraph(): Graph<NodeAttrs, EdgeAttrs> {
  return graph;
}

/** Shared with the 3D view: partners of the selected node, and the ego-view node set (null when off). */
export function selectedNeighbors(): Set<string> {
  return neighborSet;
}

export function egoMembers(): Set<string> | null {
  return egoSet;
}

/** True while the 3D view owns the network pane (2D camera controls stand down). */
export function is3D(): boolean {
  return state.graph3d;
}

function readPalette(): void {
  palette = {
    surface: cssVar("--surface"), ink: cssVar("--ink"), ink2: cssVar("--ink-2"), muted: cssVar("--muted"),
    nonprofit: cssVar("--nonprofit"), funder: cssVar("--funder"), public: cssVar("--public"),
    neutral: cssVar("--neutral"), coalition: cssVar("--coalition"), edge: cssVar("--edge"), edgeHi: cssVar("--edge-hi"),
  };
}

export function colorFor(t: NodeType): string {
  const v = typeVar(t).slice(2);
  return palette[v] ?? palette.neutral!;
}

/** Scale node sizes with the pane so phones don't get oversized discs. */
let sizeScale = 1;
function updateSizeScale(container: HTMLElement): void {
  sizeScale = Math.min(1.15, Math.max(0.6, container.clientWidth / 560));
}

function nodeSize(r: NodeRec): number {
  return baseNodeSize(r) * sizeScale;
}

export function baseNodeSize(r: NodeRec): number {
  if (r.type === "coalition" || r.type === "dataset") return 6;
  // Net dollars can be negative (an award later reduced); treat that as zero so sizes stay valid.
  const net = Math.max(0, (r["in$"] ?? 0) + (r["out$"] ?? 0));
  if (isPublic(r.type)) {
    return 6 + 10 * Math.sqrt(Math.min(net, 50e6) / 50e6);
  }
  if (state.sizeMode === "network") {
    return net ? 3 + 14 * Math.sqrt(Math.min(net, NETWORK_CAP) / NETWORK_CAP) : 2.5;
  }
  if (!r.budget) return 3.2;
  return 3 + 15 * Math.sqrt(Math.min(Math.max(r.budget, 0), BUDGET_CAP) / BUDGET_CAP);
}

/** Fill color: sector color; faded when the organization's size is unknown (990-N or no IRS record). */
function ring(r: NodeRec): { borderColor: string; borderSize: number; fill: string } {
  const c = colorFor(r.type);
  const unknownSize = (r.type === "nonprofit" || r.type === "funder") && !r.budget;
  return { borderColor: c, borderSize: 0, fill: unknownSize ? mix(c, palette.surface!, 0.55) : c };
}

function edgeBaseSize(e: EdgeRec, amt: number, n: number): number {
  if (e.type === "grant" || e.type === "federal_award" || e.type === "federal_subaward") {
    const a = Math.min(Math.max(amt, 0), EDGE_AMT_CAP);
    return 0.5 + 3.2 * (Math.log10(1 + a / 1e3) / Math.log10(1 + EDGE_AMT_CAP / 1e3));
  }
  return 0.5 + 0.8 * Math.log2(1 + Math.max(n, 1));
}

export function initGraph(container: HTMLElement, nodes: NodeRec[], edges: EdgeRec[]): void {
  readPalette();
  updateSizeScale(container);
  graph = new Graph<NodeAttrs, EdgeAttrs>({ multi: true, type: "mixed" });
  for (const r of nodes) {
    const rg = ring(r);
    graph.addNode(r.id, {
      x: r.x, y: r.y, bx: r.x, by: r.y, size: nodeSize(r), color: rg.fill, fillColor: rg.fill, label: r.name,
      borderColor: rg.borderColor, borderSize: rg.borderSize, rec: r,
    });
  }
  for (const e of edges) {
    if (!graph.hasNode(e.s) || !graph.hasNode(e.t)) continue;
    const attrs = { rec: e, size: edgeBaseSize(e, e.amt ?? 0, e.n), color: palette.edge! };
    if (e.dir) graph.addDirectedEdgeWithKey(e.id, e.s, e.t, attrs);
    else graph.addUndirectedEdgeWithKey(e.id, e.s, e.t, attrs);
  }

  sigma = new Sigma(graph, container, {
    styles: {
      // Layer on top of sigma's defaults (x, y, size, color, label bindings and hover states).
      nodes: [DEFAULT_STYLES.nodes, {
        // Functions, so a theme switch (retheme reads a new palette, then refreshes) recolors them.
        labelColor: () => palette.ink!,
        labelFont: "system-ui, -apple-system, Segoe UI, sans-serif",
        labelSize: 12,
        backdropColor: () => palette.surface!,
        backdropShadowColor: "rgba(0,0,0,0.25)",
        labelBackgroundColor: "rgba(0,0,0,0)",
      }],
      edges: DEFAULT_STYLES.edges,
    },
    settings: {
      itemSizesReference: "screen",
      allowInvalidContainer: true,
      zoomToSizeRatioFunction: (ratio: number) => Math.sqrt(ratio),
      labelRenderedSizeThreshold: 9,
      labelDensity: 0.6,
      hideEdgesOnMove: false,
      minCameraRatio: 0.04,
      maxCameraRatio: 1.6, // zooming out stops a little past the whole network
      cameraPanBoundaries: { tolerance: 80 }, // panning stops before the network leaves the pane
      stagePadding: 24,
    },
    nodeReducer: (key: string, data: Record<string, unknown>, attrs: NodeAttrs) => reduceNode(key, data, attrs),
    edgeReducer: (key: string, data: Record<string, unknown>, attrs: EdgeAttrs) => reduceEdge(key, data, attrs),
  } as never) as unknown as SigmaLike;
  const sg = sigma;
  spreadOut(container, false);
  if (import.meta.env.DEV || location.search.includes("debug")) (window as unknown as Record<string, unknown>).__cnm = { sigma: sg, graph };

  sg.on("clickNode", ({ node }: { node: string }) => update({ selected: node }));
  sg.on("clickStage", () => {
    if (state.selected) update({ selected: null, ego: 0 });
  });
  const tip = document.getElementById("graph-tip")!;
  sg.on("enterNode", ({ node }: { node: string }) => {
    update({ hovered: node });
    const r = graph.getNodeAttribute(node, "rec");
    tip.innerHTML = tooltipHTML(r, node);
    tip.hidden = false;
  });
  sg.on("leaveNode", () => {
    update({ hovered: null });
    tip.hidden = true;
  });
  container.addEventListener("mousemove", (ev) => {
    if (tip.hidden) return;
    const box = container.parentElement!.getBoundingClientRect();
    const x = Math.min(ev.clientX - box.left + 14, box.width - 310);
    tip.style.left = `${x}px`;
    tip.style.top = `${ev.clientY - box.top + 14}px`;
  });

  const cam2d = (fn: (c: CameraLike) => void) => () => {
    if (!state.graph3d) fn(sg.getCamera());
  };
  document.getElementById("zoom-in")!.addEventListener("click", cam2d((c) => c.zoomIn({ duration: 250 })));
  document.getElementById("zoom-out")!.addEventListener("click", cam2d((c) => c.zoomOut({ duration: 250 })));
  document.getElementById("zoom-reset")!.addEventListener("click", cam2d((c) => c.reset({ duration: 300 })));

  subscribe((s, changed) => {
    if (changed.has("selected") || changed.has("edgeTypes") || changed.has("allYears") || changed.has("yearTo") ||
        changed.has("singleYear") || changed.has("nodeCats")) {
      computeNeighbors();
    }
    if (changed.has("sizeMode")) {
      graph.forEachNode((n, a) => graph.setNodeAttribute(n, "size", nodeSize(a.rec)));
      spreadOut(container, !egoSet);
    }
    if (changed.has("ego") || (changed.has("selected") && s.ego)) applyEgo();
    if (changed.has("selected") && s.selected && !s.ego && !s.graph3d) focusNode(s.selected);
    if ((changed.has("view") && s.view === "network") || (changed.has("graph3d") && !s.graph3d)) {
      // Resizing clears the canvases; redraw at once so the pane is never blank.
      setTimeout(() => {
        sigma?.resize();
        sigma?.refresh();
      }, 0);
    }
    sigma?.refresh();
  });
  computeNeighbors();
}

export function tooltipHTML(r: NodeRec, node: string): string {
  const partners = graph.neighbors(node).length;
  const size = r.budget ? `${money(r.budget)} <span class="muted">(${esc(r.basis ?? "")})</span>` : "size unknown";
  return `<strong>${esc(r.name)}</strong>
    <div class="row"><span>${esc(TYPE_LABELS[r.type])}</span><span>${r.city ? esc(r.city) + ", " + esc(r.st ?? "") : ""}</span></div>
    ${r.type === "nonprofit" || r.type === "funder" ? `<div class="row"><span>Budget</span><span>${size}</span></div>` : ""}
    <div class="row"><span>Linked organizations</span><span>${partners}</span></div>
    ${(r.fee ?? 0) + (r.esmt ?? 0) > 0 ? `<div class="row"><span>Mapped land</span><span>${Math.round((r.fee ?? 0) + (r.esmt ?? 0)).toLocaleString()} ac</span></div>` : ""}`;
}

/** False when the node's legend category is switched off (the selected node always stays). */
export function catShown(id: string): boolean {
  if (state.nodeCats.size === NODE_CATS.length || id === state.selected || !graph.hasNode(id)) return true;
  return state.nodeCats.has(nodeCat(graph.getNodeAttribute(id, "rec").type));
}

export function edgeVisible(e: EdgeRec): { n: number; amt: number } | null {
  if (!state.edgeTypes.has(e.type)) return null;
  if (!catShown(e.s) || !catShown(e.t)) return null;
  return edgeInWindow(e.yrs);
}

function computeNeighbors(): void {
  neighborSet = new Set();
  const sel = state.selected;
  if (!sel || !graph.hasNode(sel)) return;
  graph.forEachEdge(sel, (_k, a, src, dst) => {
    if (edgeVisible(a.rec)) neighborSet.add(src === sel ? dst : src);
  });
}

function reduceNode(key: string, data: Record<string, unknown>, a: NodeAttrs): Record<string, unknown> {
  const r = a.rec;
  const out: Record<string, unknown> = { ...data };
  if (egoSet && !egoSet.has(key)) return { ...out, visibility: "hidden", labelVisibility: "hidden" };
  if (!state.showIsolates && r.iso && key !== state.selected) return { ...out, visibility: "hidden" };
  if (!catShown(key)) return { ...out, visibility: "hidden" };
  const sel = state.selected;
  const hov = state.hovered;
  const focus = sel ?? hov;
  if (focus) {
    const isFocus = key === focus;
    const isNb = sel ? neighborSet.has(key) : graph.hasNode(focus) && graph.areNeighbors(focus, key);
    if (isFocus || isNb) {
      out.labelVisibility = isFocus || (sel && neighborSet.size <= 40) ? "visible" : "auto";
      out.zIndex = isFocus ? 3 : 2;
      out.depth = "topNodes";
      if (isFocus) out.size = (a.size as number) * 1.25;
    } else {
      out.color = mix(a.color, palette.surface!, 0.78);
      out.fillColor = mix(a.fillColor, palette.surface!, 0.78);
      out.borderColor = mix(a.borderColor, palette.surface!, 0.78);
      out.labelVisibility = "hidden";
      out.zIndex = 0;
    }
  }
  // Names off: no text on the graph at all (the hover tooltip and side panel still name nodes).
  if (!state.showLabels) out.labelVisibility = "hidden";
  return out;
}

function reduceEdge(_key: string, data: Record<string, unknown>, a: EdgeAttrs): Record<string, unknown> {
  const e = a.rec;
  const vis = edgeVisible(e);
  if (!vis) return { ...data, visibility: "hidden" };
  if (egoSet && !(egoSet.has(e.s) && egoSet.has(e.t))) return { ...data, visibility: "hidden" };
  const out: Record<string, unknown> = { ...data };
  if (vis.n >= 0) out.size = edgeBaseSize(e, vis.amt, vis.n);
  if (e.status === "unverified_text") out.color = "rgba(128,128,128,0.12)"; // from text, not yet reviewed
  const focus = state.selected ?? state.hovered;
  if (focus) {
    if (e.s === focus || e.t === focus) {
      out.color = palette.edgeHi;
      out.depth = "topEdges";
      out.zIndex = 2;
    } else {
      out.color = "rgba(128,128,128,0.05)";
    }
  }
  return out;
}

function focusNode(id: string): void {
  if (!sigma || !graph.hasNode(id)) return;
  const d = sigma.getNodeDisplayData(id);
  if (!d) return;
  const cam = sigma.getCamera();
  const target = { x: d.x, y: d.y, ratio: Math.min(cam.getState().ratio, 0.55) };
  if (reduceMotion) cam.setState(target);
  else cam.animate(target, { duration: 450 });
}

/**
 * Overlap removal. The layout comes from the pipeline in abstract units, but discs are drawn in
 * screen pixels, so big discs in the dense core can land on each other at the default zoom.
 * This converts the layout to pixels for the current pane, pushes overlapping discs apart until
 * each pair has a small gap, converts back, and repeats if the wider layout's new scale
 * re-creates overlaps. It always starts from the original
 * layout, so repeated runs (resize, size toggle) don't drift.
 */
const GAP_PX = 1.5;
let lastPane = "";

function spreadOut(container: HTMLElement, animate: boolean): void {
  const w = container.clientWidth;
  const h = container.clientHeight;
  if (!w || !h) return;
  const key = `${w}x${h}:${state.sizeMode}`;
  if (key === lastPane) return;
  lastPane = key;
  const ids: string[] = [];
  const gxs: number[] = []; // positions in layout units
  const gys: number[] = [];
  const rs: number[] = [];
  graph.forEachNode((n, a) => {
    ids.push(n);
    gxs.push(a.rec.x);
    gys.push(a.rec.y);
    rs.push(Number.isFinite(a.size) ? a.size : 3); // one bad size would break the whole grid
  });
  const count = ids.length;
  const cell = 2 * Math.max(...rs) + GAP_PX;
  // Spreading discs apart widens the layout, and sigma then shrinks it to fit the pane, which can
  // bring discs back together. So repeat against the new scale until a round finds no overlap.
  for (let round = 0; round < 8; round++) {
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (let i = 0; i < count; i++) {
      minX = Math.min(minX, gxs[i]!); maxX = Math.max(maxX, gxs[i]!);
      minY = Math.min(minY, gys[i]!); maxY = Math.max(maxY, gys[i]!);
    }
    // Sigma fits the layout's larger extent into the pane's smaller side, less the stage padding.
    const px = (Math.min(w, h) - 2 * 24) / Math.max(maxX - minX, maxY - minY, 1e-9);
    const xs = gxs.map((v) => v * px);
    const ys = gys.map((v) => v * px);
    let anyMoved = false;
    for (let iter = 0; iter < 400; iter++) { // stops as soon as nothing overlaps
      // Bucket discs into a grid so each disc is only compared with its neighbors.
      const grid = new Map<string, number[]>();
      for (let i = 0; i < count; i++) {
        const k = `${Math.floor(xs[i]! / cell)},${Math.floor(ys[i]! / cell)}`;
        const b = grid.get(k);
        if (b) b.push(i);
        else grid.set(k, [i]);
      }
      let moved = false;
      for (let i = 0; i < count; i++) {
        const cx = Math.floor(xs[i]! / cell);
        const cy = Math.floor(ys[i]! / cell);
        for (let gx = cx - 1; gx <= cx + 1; gx++) {
          for (let gy = cy - 1; gy <= cy + 1; gy++) {
            for (const j of grid.get(`${gx},${gy}`) ?? []) {
              if (j <= i) continue;
              let dx = xs[j]! - xs[i]!;
              let dy = ys[j]! - ys[i]!;
              let d = Math.hypot(dx, dy);
              const need = rs[i]! + rs[j]! + GAP_PX;
              if (d >= need) continue;
              if (d < 1e-6) {
                // Exactly stacked: separate along a fixed direction derived from the index.
                dx = Math.cos(i + j);
                dy = Math.sin(i + j);
                d = 1;
              }
              // Split the push so the smaller disc moves more and hubs stay near their place.
              const push = (need - d) / d;
              const wi = rs[j]! / (rs[i]! + rs[j]!);
              const wj = 1 - wi;
              xs[i] = xs[i]! - dx * push * wi;
              ys[i] = ys[i]! - dy * push * wi;
              xs[j] = xs[j]! + dx * push * wj;
              ys[j] = ys[j]! + dy * push * wj;
              moved = true;
            }
          }
        }
      }
      if (!moved) break;
      anyMoved = true;
    }
    for (let i = 0; i < count; i++) {
      gxs[i] = xs[i]! / px;
      gys[i] = ys[i]! / px;
    }
    if (!anyMoved) break;
  }
  const target = new Map<string, [number, number]>();
  ids.forEach((n, i) => {
    const x = gxs[i]!;
    const y = gys[i]!;
    graph.mergeNodeAttributes(n, { bx: x, by: y });
    target.set(n, [x, y]);
  });
  if (egoSet) return; // ego view keeps its rings; leaving it returns to the new base positions
  if (animate) animateTo((n) => target.get(n)!);
  else graph.forEachNode((n) => graph.mergeNodeAttributes(n, { x: target.get(n)![0], y: target.get(n)![1] }));
}

/** Ego view: the selected node in the center, direct partners on an inner ring, second hop outside. */
function applyEgo(): void {
  const sel = state.selected;
  if (!state.ego || !sel || !graph.hasNode(sel)) {
    egoSet = null;
    animateTo((_n, a) => [a.bx, a.by]);
    return;
  }
  const hop1 = [...neighborSet];
  const hop2 = new Set<string>();
  if (state.ego === 2) {
    for (const n of hop1) {
      graph.forEachEdge(n, (_k, a, src, dst) => {
        const other = src === n ? dst : src;
        if (other !== sel && !neighborSet.has(other) && edgeVisible(a.rec)) hop2.add(other);
      });
    }
  }
  egoSet = new Set([sel, ...hop1, ...hop2]);
  const order = (ids: string[]) =>
    ids.sort((x, y) => {
      const rx = graph.getNodeAttribute(x, "rec");
      const ry = graph.getNodeAttribute(y, "rec");
      return rx.type.localeCompare(ry.type) || rx.name.localeCompare(ry.name);
    });
  const pos = new Map<string, [number, number]>();
  pos.set(sel, [0, 0]);
  const place = (ids: string[], radius: number) =>
    order(ids).forEach((n, i) => {
      const ang = (2 * Math.PI * i) / Math.max(ids.length, 1) - Math.PI / 2;
      pos.set(n, [radius * Math.cos(ang), radius * Math.sin(ang)]);
    });
  place(hop1, 0.55);
  place([...hop2], 1.05);
  animateTo((n, a) => pos.get(n) ?? [a.x, a.y]);
  setTimeout(() => sigma?.getCamera().reset({ duration: reduceMotion ? 0 : 400 }), reduceMotion ? 0 : 650);
}

function animateTo(target: (n: string, a: NodeAttrs) => [number, number]): void {
  const start = new Map<string, [number, number]>();
  const end = new Map<string, [number, number]>();
  graph.forEachNode((n, a) => {
    start.set(n, [a.x, a.y]);
    end.set(n, target(n, a));
  });
  const id = ++animating;
  const t0 = performance.now();
  const dur = reduceMotion ? 0 : 600;
  const step = (now: number) => {
    if (id !== animating) return;
    const t = dur ? Math.min(1, (now - t0) / dur) : 1;
    const k = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2;
    graph.forEachNode((n) => {
      const [sx, sy] = start.get(n)!;
      const [ex, ey] = end.get(n)!;
      graph.mergeNodeAttributes(n, { x: sx + (ex - sx) * k, y: sy + (ey - sy) * k });
    });
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

export function retheme(): void {
  readPalette();
  graph.forEachNode((n, a) => {
    const rg = ring(a.rec);
    graph.mergeNodeAttributes(n, { color: rg.fill, fillColor: rg.fill, borderColor: rg.borderColor, borderSize: rg.borderSize });
  });
  graph.forEachEdge((e) => graph.setEdgeAttribute(e, "color", palette.edge!));
  sigma?.refresh();
}

export function legendHTML(): string {
  const edgeChecks = (Object.keys(EDGE_LABELS) as (keyof typeof EDGE_LABELS)[])
    .map((t) => `<label class="item"><input type="checkbox" data-edge-type="${t}" ${state.edgeTypes.has(t) ? "checked" : ""}/> ${EDGE_LABELS[t]}</label>`)
    .join("");
  return `
    <div class="group" role="group" aria-label="Show organizations by type (click one to show only it)">
      ${CAT_LABELS.map(([c, label]) => `<button type="button" class="item cat" data-cat="${c}" aria-pressed="${state.nodeCats.has(c)}"
        title="Click to show only this type; click others to add them back"><span class="swatch" style="background:var(--${c})"></span>${label}</button>`).join("")}
      <button type="button" class="cat-reset" ${state.nodeCats.size === NODE_CATS.length ? "hidden" : ""}>Show all</button>
      <span class="item"><span class="swatch" style="background:color-mix(in srgb, var(--nonprofit) 45%, var(--surface))"></span>Faded: size unknown (990-N or no IRS record)</span>
    </div>
    <fieldset class="group"><legend>Links</legend>${edgeChecks}
      <label class="item"><input type="checkbox" id="show-isolates" ${state.showIsolates ? "checked" : ""}/> Orgs with no recorded links (outer ring)</label>
    </fieldset>
    <span class="note">Node area ∝ budget (capped at $25M) · line width ∝ dollars or number of records</span>`;
}

const CAT_LABELS: [NodeCat, string][] = [
  ["nonprofit", "Nonprofit"], ["funder", "Funder"], ["public", "Public body (federal, state, tribal)"],
  ["coalition", "Coalition / dataset"],
];

export function bindLegend(root: HTMLElement): void {
  root.addEventListener("click", (ev) => {
    const btn = (ev.target as HTMLElement).closest("button");
    if (!btn) return;
    if (btn.classList.contains("cat-reset")) update({ nodeCats: new Set(NODE_CATS) });
    else if (btn.dataset.cat) update({ nodeCats: soloToggle(state.nodeCats, NODE_CATS, btn.dataset.cat as NodeCat) });
  });
  subscribe((s, changed) => {
    if (!changed.has("nodeCats")) return;
    root.querySelectorAll<HTMLButtonElement>("button.cat").forEach((b) =>
      b.setAttribute("aria-pressed", String(s.nodeCats.has(b.dataset.cat as NodeCat))));
    root.querySelector<HTMLButtonElement>(".cat-reset")!.hidden = s.nodeCats.size === NODE_CATS.length;
  });
  root.addEventListener("change", (ev) => {
    const el = ev.target as HTMLInputElement;
    if (el.dataset.edgeType) {
      const next = new Set(state.edgeTypes);
      if (el.checked) next.add(el.dataset.edgeType as never);
      else next.delete(el.dataset.edgeType as never);
      update({ edgeTypes: next });
    } else if (el.id === "show-isolates") {
      update({ showIsolates: el.checked });
    }
  });
}

export function resizeGraph(): void {
  const el = document.getElementById("graph");
  if (el && el.clientWidth) {
    updateSizeScale(el);
    graph.forEachNode((n, a) => graph.setNodeAttribute(n, "size", nodeSize(a.rec)));
    spreadOut(el, false);
  }
  sigma?.resize();
}
