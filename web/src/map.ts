import {
  Map as MLMap,
  NavigationControl,
  Popup,
  setWorkerUrl,
  type ExpressionSpecification,
  type FilterSpecification,
  type MapMouseEvent,
  type StyleSpecification,
} from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
// Bundle MapLibre's worker (with its shared chunk) so it loads from the built site too.
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";

setWorkerUrl(workerUrl);
import { type EdgeRec, type NodeRec, loadPadusGap } from "./data";
import { acres, cssVar, esc } from "./format";
import {
  MAP_HOLDERS, MAP_KINDS, type MapHolder, type MapKind, soloToggle, state, subscribe, update, yearWindow,
} from "./state";

type Feature = { type: "Feature"; properties: Record<string, unknown>; geometry: { type: string; coordinates: unknown } };
type FC = { type: "FeatureCollection"; features: Feature[] };

let map: MLMap;
let data: FC | null = null;
let nodeById = new Map<string, NodeRec>();
let allNodes: NodeRec[] = [];
let allEdges: EdgeRec[] = [];
let deck: typeof import("./mapDeck") | null = null;
let deckOn = false;
let layersReady = false; // set once the parcel layers exist (map.loaded() also waits for tiles)
let partnersOf: (id: string) => string[] = () => [];
const SECTOR_OF: Record<string, string> = {
  nonprofit: "n", funder: "f", federal_agency: "g", state_local_agency: "g", tribal_nation: "g",
  coalition: "x", dataset: "x",
};
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
/** The whole state, as framed on load and by the home button. */
const MAINE: [[number, number], [number, number]] = [[-71.2, 42.95], [-66.8, 47.5]];
/** Panning stops a little beyond Maine (Gulf of Maine, New Hampshire, the Canadian border). */
const PAN_LIMIT: [[number, number], [number, number]] = [[-74.5, 41.5], [-63.5, 48.9]];

/** Map button that zooms back to the whole state. */
class HomeControl {
  private el?: HTMLDivElement;
  onAdd(m: MLMap): HTMLElement {
    const el = document.createElement("div");
    el.className = "maplibregl-ctrl maplibregl-ctrl-group";
    el.innerHTML = `<button type="button" class="map-home" aria-label="Zoom to all of Maine" title="Zoom to all of Maine">
      <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M3 10 10 3.5 17 10M5.5 8v8.5h3.5v-5h2v5h3.5V8"
      fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg></button>`;
    el.querySelector("button")!.addEventListener("click", () =>
      m.fitBounds(MAINE, { padding: 16, duration: reduceMotion ? 0 : 600 }));
    this.el = el;
    return el;
  }
  onRemove(): void {
    this.el?.remove();
  }
}

function colors() {
  return {
    n: cssVar("--nonprofit"), f: cssVar("--funder"), g: cssVar("--public"), x: cssVar("--neutral"),
    surface: cssVar("--surface"), ink: cssVar("--ink"), ink2: cssVar("--ink-2"), hair: cssVar("--hair"),
    axis: cssVar("--axis"), page: cssVar("--page"), gap: cssVar("--gap"),
  };
}

function hatch(color: string): ImageData {
  const s = 8;
  const c = document.createElement("canvas");
  c.width = c.height = s;
  const g = c.getContext("2d")!;
  g.strokeStyle = color;
  g.lineWidth = 1.6;
  g.beginPath();
  for (let o = -s; o <= s; o += 4) {
    g.moveTo(o, s);
    g.lineTo(o + s, 0);
  }
  g.stroke();
  return g.getImageData(0, 0, s, s);
}

function addPatterns(): void {
  const c = colors();
  for (const k of ["n", "f", "g", "x"] as const) {
    const id = `hatch-${k}`;
    if (map.hasImage(id)) map.removeImage(id);
    map.addImage(id, hatch(c[k]), { pixelRatio: 2 });
  }
}

function style(): StyleSpecification {
  const c = colors();
  return {
    version: 8,
    sources: {
      relief: {
        type: "raster",
        tiles: ["https://basemap.nationalmap.gov/arcgis/rest/services/USGSShadedReliefOnly/MapServer/tile/{z}/{y}/{x}"],
        tileSize: 256,
        maxzoom: 16,
        attribution: "Relief: USGS The National Map",
      },
      counties: { type: "geojson", data: new URL("data/counties.geojson", location.href).href, attribution: "Boundaries: U.S. Census Bureau" },
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": c.page } },
      { id: "relief", type: "raster", source: "relief", paint: { "raster-opacity": 0.32, "raster-saturation": -1, "raster-contrast": -0.15 } },
      { id: "counties-fill", type: "fill", source: "counties", paint: { "fill-color": c.surface, "fill-opacity": 0.35 } },
      { id: "counties-line", type: "line", source: "counties", paint: { "line-color": c.axis, "line-width": 0.8 } },
    ],
  };
}

function sectorExpr(slot: "s1" | "s2"): ExpressionSpecification {
  const c = colors();
  return ["match", ["get", slot], "n", c.n, "f", c.f, "g", c.g, c.x];
}

function yearFilter(): FilterSpecification {
  const w = yearWindow();
  if (!w) return ["boolean", true];
  return ["any", ["!", ["has", "y"]], ["all", [">=", ["get", "y"], w[0]], ["<=", ["get", "y"], w[1]]]];
}

function holderIn(ids: string[]): FilterSpecification {
  return ["any", ["in", ["get", "h1"], ["literal", ids]], ["in", ["get", "h2"], ["literal", ids]]];
}

function addFootprintLayers(): void {
  if (!data) return;
  if (!map.getSource("fp")) map.addSource("fp", { type: "geojson", data: data as never, attribution: "Parcels: Maine Conserved Lands (DACF/MEGIS)" });
  addPatterns();
  const c = colors();
  const isEasement: ExpressionSpecification = ["==", ["get", "k1"], "easement"];
  map.addLayer({ id: "fp-fee", type: "fill", source: "fp", filter: ["!", isEasement] as FilterSpecification,
    paint: { "fill-color": sectorExpr("s1"), "fill-opacity": 0.55 } });
  map.addLayer({ id: "fp-esmt", type: "fill", source: "fp", filter: isEasement as FilterSpecification,
    paint: { "fill-pattern": ["concat", "hatch-", ["get", "s1"]], "fill-opacity": 0.85 } });
  map.addLayer({ id: "fp-line", type: "line", source: "fp", minzoom: 9,
    paint: { "line-color": sectorExpr("s1"), "line-width": 0.6, "line-opacity": 0.6 } });
  map.addLayer({ id: "fp-partner", type: "line", source: "fp", filter: ["boolean", false],
    paint: { "line-color": c.ink2, "line-width": 1.2 } });
  map.addLayer({ id: "fp-recent", type: "line", source: "fp", filter: ["boolean", false],
    paint: { "line-color": c.ink, "line-width": ["interpolate", ["linear"], ["zoom"], 6, 1.4, 12, 2.6], "line-dasharray": [2, 1] } });
  const gapWidth: ExpressionSpecification = ["interpolate", ["linear"], ["zoom"], 6, 1.2, 12, 2.4];
  map.addLayer({ id: "fp-gap", type: "line", source: "fp", filter: ["boolean", false],
    paint: { "line-color": c.gap, "line-width": gapWidth } });
  map.addLayer({ id: "fp-gap-part", type: "line", source: "fp", filter: ["boolean", false],
    paint: { "line-color": c.gap, "line-width": gapWidth, "line-dasharray": [0.6, 1.6] } });
  map.addLayer({ id: "fp-sel", type: "line", source: "fp", filter: ["boolean", false],
    paint: { "line-color": c.ink, "line-width": ["interpolate", ["linear"], ["zoom"], 6, 1.2, 12, 2.4] } });
  applyFilters();
}

export function initMap(
  container: HTMLElement, nodes: NodeRec[], partners: (id: string) => string[], edges: EdgeRec[] = [],
): void {
  nodeById = new Map(nodes.map((n) => [n.id, n]));
  allNodes = nodes;
  allEdges = edges;
  partnersOf = partners;
  map = new MLMap({
    container,
    style: style(),
    bounds: MAINE,
    maxBounds: PAN_LIMIT,
    minZoom: 4.5,
    fitBoundsOptions: { padding: 16 },
    attributionControl: { compact: true },
    cooperativeGestures: false,
    dragRotate: false,
    pitchWithRotate: false,
  });
  map.addControl(new NavigationControl({ showCompass: false }), "top-right");
  map.addControl(new HomeControl(), "top-right");
  if (import.meta.env.DEV || location.search.includes("debug")) (window as unknown as Record<string, unknown>).__map = map;
  map.on("error", (ev: { error?: { message?: string } }) => {
    // The relief basemap is optional; failures (offline) leave the county base in place.
    if (String(ev.error?.message ?? "").includes("nationalmap")) return;
    console.warn(ev.error);
  });
  map.on("load", async () => {
    const res = await fetch("data/footprints.geojson");
    data = (await res.json()) as FC;
    const gap = await loadPadusGap();
    for (const f of data.features) {
      const p = f.properties;
      p.s1 = SECTOR_OF[nodeById.get(String(p.h1))?.type ?? ""] ?? (p.h2 ? SECTOR_OF[nodeById.get(String(p.h2))?.type ?? ""] : "x") ?? "x";
      if (!p.h1 && p.h2) p.k1 = p.k2;
      if (gap) {
        const g = gap.gap[String(p.id)];
        p.pg = g ? g[0] : "c";
        if (g) p.ps = g[1];
      }
    }
    addFootprintLayers();
    layersReady = true;
    void syncDeck();
    if (state.selected) fitTo(state.selected);
    map.once("idle", () => (document.body.dataset.mapReady = "1"));
  });
  map.on("click", (ev: MapMouseEvent) => {
    const hits = map.queryRenderedFeatures(ev.point, { layers: ["fp-fee", "fp-esmt"] });
    if (!hits.length) return;
    const p = hits[0]!.properties as Record<string, unknown>;
    const holders = [p.h1, p.h2].filter(Boolean).map(String);
    // Clicking a parcel selects its holder in the network (the first holder, or the one already selected).
    const known = holders.filter((h) => nodeById.has(h));
    const pick = known.includes(state.selected ?? "") ? state.selected! : known[0];
    if (pick) selectFromMap(pick);
    const render = (): string => {
      const items = holders
        .map((h) => `<li><button type="button" class="link" data-node="${esc(h)}"${h === state.selected ? ' aria-current="true"' : ""}>${esc(nodeById.get(h)?.name ?? h)}</button>
          <span class="num">${esc(h === p.h1 ? p.k1 ?? "" : p.k2 ?? "")}</span></li>`)
        .join("");
      const hint = known.length > 1 ? `<div class="note">Co-held: pick a holder to select it instead.</div>` : "";
      return `<ul class="list">${items}</ul>${hint}
        <div class="note">${acres(Number(p.ac))}${p.y ? ` · acquired ${p.y}` : ""}${p.lmf ? " · Land for Maine's Future" : ""}</div>
        ${p.pg ? `<div class="note">PAD-US 4.1: ${p.pg === "m" ? "not in it" : p.pg === "p" ? `covers ${Math.round(Number(p.ps) * 100)}%` : "in it"}</div>` : ""}`;
    };
    const popup = new Popup({ closeButton: true, maxWidth: "280px" }).setLngLat(ev.lngLat).setHTML(render()).addTo(map);
    popup.getElement().addEventListener("click", (e: MouseEvent) => {
      const b = (e.target as HTMLElement).closest("button[data-node]") as HTMLButtonElement | null;
      if (b && nodeById.has(b.dataset.node!)) {
        selectFromMap(b.dataset.node!);
        // Move the "selected" mark in place, so the popup (and its close button) stay as they are.
        popup.getElement().querySelectorAll<HTMLButtonElement>("button[data-node]").forEach((btn) => {
          if (btn.dataset.node === state.selected) btn.setAttribute("aria-current", "true");
          else btn.removeAttribute("aria-current");
        });
      }
    });
  });
  for (const layer of ["fp-fee", "fp-esmt"]) {
    map.on("mouseenter", layer, () => (map.getCanvas().style.cursor = "pointer"));
    map.on("mouseleave", layer, () => (map.getCanvas().style.cursor = ""));
  }
  subscribe((s, changed) => {
    if (changed.has("selected") || changed.has("allYears") || changed.has("yearTo") || changed.has("singleYear") ||
        changed.has("edgeTypes") || changed.has("showRecent") || changed.has("showGap") || changed.has("mapKinds") ||
        changed.has("mapHolders")) {
      applyFilters();
    }
    if (changed.has("showArcs")) void syncDeck();
    else if (deckOn && (changed.has("selected") || changed.has("allYears") || changed.has("yearTo") ||
        changed.has("singleYear") || changed.has("edgeTypes") || changed.has("mapHolders"))) deck?.render();
    if (changed.has("selected") && s.selected && fitOnSelect) fitTo(s.selected);
    if (changed.has("view") && s.view === "network") setTimeout(() => map.resize(), 0);
  });
}

/** Load deck.gl on first use and add or remove its overlay to match state.showArcs. */
async function syncDeck(): Promise<void> {
  if (!layersReady || state.showArcs === deckOn) return;
  deckOn = state.showArcs;
  if (deckOn) {
    deck ??= await import("./mapDeck");
    if (!state.showArcs) return; // switched off while loading
    deck.initDeck(map, allNodes, allEdges);
  } else if (deck) deck.removeDeck(map);
}

function applyFilters(): void {
  if (!map.getLayer("fp-fee")) return;
  const yf = yearFilter();
  const sel = state.selected;
  const isEasement: FilterSpecification = ["==", ["get", "k1"], "easement"];
  // Legend filters: how the land is held, and the first holder's sector.
  const kinds = state.mapKinds;
  const kindF: FilterSpecification = kinds.size === MAP_KINDS.length ? ["boolean", true]
    : kinds.has("easement") ? isEasement : (["!", isEasement] as FilterSpecification);
  const holderF: FilterSpecification = state.mapHolders.size === MAP_HOLDERS.length ? ["boolean", true]
    : (["in", ["get", "s1"], ["literal", [...state.mapHolders]]] as FilterSpecification);
  const cf = ["all", yf, kindF, holderF] as FilterSpecification;
  map.setFilter("fp-fee", kinds.has("fee") ? (["all", ["!", isEasement], cf] as FilterSpecification) : ["boolean", false]);
  map.setFilter("fp-esmt", kinds.has("easement") ? (["all", isEasement, cf] as FilterSpecification) : ["boolean", false]);
  map.setFilter("fp-line", cf);
  // Land conserved after the state snapshot that PAD-US 4.1 uses (dashed outline).
  map.setFilter("fp-recent", state.showRecent ? (["all", ["has", "y"], [">", ["get", "y"], 2021], cf] as FilterSpecification) : ["boolean", false]);
  // Land PAD-US 4.1 misses, measured by the overlay: solid outline missing, dotted partly covered.
  const gapF = (cls: string): FilterSpecification =>
    state.showGap ? (["all", ["==", ["get", "pg"], cls], cf] as FilterSpecification) : ["boolean", false];
  map.setFilter("fp-gap", gapF("m"));
  map.setFilter("fp-gap-part", gapF("p"));
  if (sel) {
    const partners = partnersOf(sel);
    const dim: ExpressionSpecification = ["case", holderIn([sel]) as ExpressionSpecification, 0.85,
      holderIn(partners) as ExpressionSpecification, 0.45, 0.07];
    map.setPaintProperty("fp-fee", "fill-opacity", dim);
    map.setPaintProperty("fp-esmt", "fill-opacity", ["case", holderIn([sel]) as ExpressionSpecification, 1,
      holderIn(partners) as ExpressionSpecification, 0.6, 0.1]);
    map.setFilter("fp-sel", ["all", holderIn([sel]), cf] as FilterSpecification);
    map.setFilter("fp-partner", ["all", holderIn(partners), cf] as FilterSpecification);
  } else {
    map.setPaintProperty("fp-fee", "fill-opacity", 0.55);
    map.setPaintProperty("fp-esmt", "fill-opacity", 0.85);
    map.setFilter("fp-sel", ["boolean", false]);
    map.setFilter("fp-partner", ["boolean", false]);
  }
}

/** Select an organization from a map click: the map stays where the person clicked instead of zooming
 * out to all of that organization's land. */
let fitOnSelect = true;
function selectFromMap(id: string): void {
  fitOnSelect = false;
  try {
    update({ selected: id });
  } finally {
    fitOnSelect = true;
  }
}

function fitTo(id: string): void {
  if (!data) return;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  let found = false;
  const visit = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === "number") {
      const [x, y] = c as [number, number];
      minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y);
    } else if (Array.isArray(c)) c.forEach(visit);
  };
  for (const f of data.features) {
    const p = f.properties;
    if (p.h1 === id || p.h2 === id) {
      found = true;
      visit(f.geometry.coordinates);
    }
  }
  if (found) {
    map.fitBounds([[minX, minY], [maxX, maxY]], { padding: 40, maxZoom: 11, duration: reduceMotion ? 0 : 700 });
  } else {
    map.fitBounds([[-71.2, 42.95], [-66.8, 47.5]], { padding: 16, duration: reduceMotion ? 0 : 500 });
  }
}

export function setRelief(on: boolean): void {
  if (map.getLayer("relief")) map.setLayoutProperty("relief", "visibility", on ? "visible" : "none");
}

export function retheme(): void {
  if (!map) return;
  const c = colors();
  map.setPaintProperty("bg", "background-color", c.page);
  map.setPaintProperty("counties-fill", "fill-color", c.surface);
  map.setPaintProperty("counties-line", "line-color", c.axis);
  if (map.getLayer("fp-fee")) {
    addPatterns();
    map.setPaintProperty("fp-fee", "fill-color", sectorExpr("s1"));
    map.setPaintProperty("fp-line", "line-color", sectorExpr("s1"));
    map.setPaintProperty("fp-sel", "line-color", c.ink);
    map.setPaintProperty("fp-partner", "line-color", c.ink2);
    map.setPaintProperty("fp-recent", "line-color", c.ink);
    map.setPaintProperty("fp-gap", "line-color", c.gap);
    map.setPaintProperty("fp-gap-part", "line-color", c.gap);
  }
  if (deckOn) deck?.rethemeDeck();
}

const KIND_LABELS: [MapKind, string, string][] = [
  ["fee", "Owned (fee)", '<span class="swatch sq" style="background:var(--ink-2)"></span>'],
  ["easement", "Easement", '<span class="swatch hatch" style="color:var(--ink-2)"></span>'],
];
const HOLDER_LABELS: [MapHolder, string, string][] = [
  ["n", "Nonprofit holder", "--nonprofit"], ["g", "Public holder", "--public"], ["f", "Funder holder", "--funder"],
];
const TIP = "Click to show only this; click others to add them back";

export function legendHTML(): string {
  const kind = KIND_LABELS.map(([k, label, sw]) =>
    `<button type="button" class="item cat" data-kind="${k}" aria-pressed="true" title="${TIP}">${sw}${label}</button>`).join("");
  const holder = HOLDER_LABELS.map(([h, label, v]) =>
    `<button type="button" class="item cat" data-holder="${h}" aria-pressed="true" title="${TIP}"><span class="swatch sq" style="background:var(${v})"></span>${label}</button>`).join("");
  return `
    <div class="group" role="group" aria-label="Show land by how it is held">${kind}</div>
    <div class="group" role="group" aria-label="Show land by holder type">${holder}
      <button type="button" class="cat-reset" hidden>Show all</button></div>
    <label class="item"><input type="checkbox" id="recent-toggle" /> Dashed: conserved since 2022, likely not yet in PAD-US</label>
    <label class="item"><input type="checkbox" id="gap-toggle" /> Amber outline: land PAD-US misses, measured parcel by parcel (solid: not in PAD-US; dotted: partly covered)</label>
    <label class="item"><input type="checkbox" id="arcs-toggle" /> Money arcs: grants and federal money between land holders (dot at the center of each holder's land)</label>
    <span class="note">Selected org: dark outline · partners: gray outline. Click a parcel to see its holders.</span>`;
}

/** Clicks on the map legend's categories (same rule as the network legend). */
export function bindMapLegend(root: HTMLElement): void {
  root.addEventListener("click", (ev) => {
    const btn = (ev.target as HTMLElement).closest("button");
    if (!btn) return;
    if (btn.classList.contains("cat-reset")) update({ mapKinds: new Set(MAP_KINDS), mapHolders: new Set(MAP_HOLDERS) });
    else if (btn.dataset.kind) update({ mapKinds: soloToggle(state.mapKinds, MAP_KINDS, btn.dataset.kind as MapKind) });
    else if (btn.dataset.holder) {
      update({ mapHolders: soloToggle(state.mapHolders, MAP_HOLDERS, btn.dataset.holder as MapHolder) });
    }
  });
  const arcs = root.querySelector<HTMLInputElement>("#arcs-toggle")!;
  arcs.checked = state.showArcs;
  arcs.addEventListener("change", () => update({ showArcs: arcs.checked }));
  const gapBox = root.querySelector<HTMLInputElement>("#gap-toggle")!;
  gapBox.checked = state.showGap;
  gapBox.addEventListener("change", () => update({ showGap: gapBox.checked }));
  subscribe((s, changed) => {
    if (changed.has("showArcs")) arcs.checked = s.showArcs;
    if (changed.has("showGap")) gapBox.checked = s.showGap;
    if (!changed.has("mapKinds") && !changed.has("mapHolders")) return;
    root.querySelectorAll<HTMLButtonElement>("button[data-kind]").forEach((b) =>
      b.setAttribute("aria-pressed", String(s.mapKinds.has(b.dataset.kind as MapKind))));
    root.querySelectorAll<HTMLButtonElement>("button[data-holder]").forEach((b) =>
      b.setAttribute("aria-pressed", String(s.mapHolders.has(b.dataset.holder as MapHolder))));
    root.querySelector<HTMLButtonElement>(".cat-reset")!.hidden =
      s.mapKinds.size === MAP_KINDS.length && s.mapHolders.size === MAP_HOLDERS.length;
  });
}

export function resizeMap(): void {
  map?.resize();
}
