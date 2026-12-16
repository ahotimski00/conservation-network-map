// deck.gl layers drawn over the MapLibre map: a point per land-holding organization (at the acre-weighted
// center of its mapped land) and arcs for money between two land holders. Loaded on demand from map.ts
// when "Money arcs" is switched on, so the base map never pays for deck.gl.
import { MapboxOverlay } from "@deck.gl/mapbox";
import { ArcLayer, ScatterplotLayer } from "@deck.gl/layers";
import type { PickingInfo } from "@deck.gl/core";
import type { Map as MLMap } from "maplibre-gl";
import type { EdgeRec, NodeRec } from "./data";
import { acres, cssVar, esc, money } from "./format";
import { edgeInWindow, state, update } from "./state";

type RGBA = [number, number, number, number];
interface Point { id: string; name: string; pos: [number, number]; acres: number; sector: string }
interface Arc { id: string; s: Point; t: Point; type: EdgeRec["type"]; amt: number; n: number }

const MONEY: EdgeRec["type"][] = ["grant", "federal_award", "federal_subaward"];
const SECTOR_OF: Record<string, string> = {
  nonprofit: "n", funder: "f", federal_agency: "g", state_local_agency: "g", tribal_nation: "g",
};
const TYPE_LABEL: Record<string, string> = {
  grant: "Grant (990 Schedule I)", federal_award: "Federal award", federal_subaward: "Federal subaward",
};

let overlay: MapboxOverlay | null = null;
let points: Point[] = [];
let pointById = new Map<string, Point>();
let moneyEdges: EdgeRec[] = [];

function rgb(css: string, alpha = 255): RGBA {
  const probe = document.createElement("span");
  probe.style.color = css;
  document.body.appendChild(probe);
  const m = getComputedStyle(probe).color.match(/\d+(\.\d+)?/g) ?? ["0", "0", "0"];
  probe.remove();
  return [Number(m[0]), Number(m[1]), Number(m[2]), alpha];
}

function palette() {
  return {
    n: rgb(cssVar("--nonprofit")), f: rgb(cssVar("--funder")), g: rgb(cssVar("--public")),
    x: rgb(cssVar("--neutral")), ink: rgb(cssVar("--ink")), surface: rgb(cssVar("--surface")),
  };
}

export function initDeck(map: MLMap, nodes: NodeRec[], edges: EdgeRec[]): void {
  points = nodes
    .filter((n) => n.ax !== undefined && n.ay !== undefined && SECTOR_OF[n.type])
    .map((n) => ({
      id: n.id, name: n.name, pos: [n.ax!, n.ay!] as [number, number],
      acres: (n.fee ?? 0) + (n.esmt ?? 0) + (n.oth ?? 0), sector: SECTOR_OF[n.type]!,
    }));
  pointById = new Map(points.map((p) => [p.id, p]));
  moneyEdges = edges.filter((e) => MONEY.includes(e.type) && pointById.has(e.s) && pointById.has(e.t) && e.s !== e.t);
  overlay = new MapboxOverlay({ interleaved: false, layers: [], getTooltip: tooltip });
  map.addControl(overlay);
  render();
}

export function removeDeck(map: MLMap): void {
  if (overlay) map.removeControl(overlay);
  overlay = null;
}

function arcs(): Arc[] {
  const sel = state.selected;
  const out: Arc[] = [];
  for (const e of moneyEdges) {
    if (!state.edgeTypes.has(e.type)) continue;
    if (sel && e.s !== sel && e.t !== sel) continue;
    const w = edgeInWindow(e.yrs);
    if (!w) continue;
    const amt = w.n === -1 ? e.amt ?? 0 : w.amt;
    if (amt <= 0) continue;
    out.push({ id: e.id, s: pointById.get(e.s)!, t: pointById.get(e.t)!, type: e.type, amt, n: w.n === -1 ? e.n : w.n });
  }
  return out;
}

/** Redraw from the current state: selection, year window, link types and holder legend. */
export function render(): void {
  if (!overlay) return;
  const c = palette();
  const sel = state.selected;
  const shown = arcs();
  const linked = new Set(shown.flatMap((a) => [a.s.id, a.t.id]));
  const visiblePts = points.filter((p) => state.mapHolders.has(p.sector as never));
  const width = (amt: number) => Math.max(1, Math.log10(Math.max(amt, 1)) - 3);
  overlay.setProps({
    layers: [
      new ArcLayer<Arc>({
        id: "money-arcs",
        data: shown,
        getSourcePosition: (a) => a.s.pos,
        getTargetPosition: (a) => a.t.pos,
        getSourceColor: (a) => [...c[a.s.sector as "n"].slice(0, 3), 200] as RGBA,
        getTargetColor: (a) => [...c[a.t.sector as "n"].slice(0, 3), 200] as RGBA,
        getWidth: (a) => width(a.amt),
        getHeight: 0.5,
        getTilt: 20, // the map is seen from straight above; tilting the arc plane shows the curve
        greatCircle: false,
        pickable: true,
        autoHighlight: true,
        highlightColor: c.ink,
      }),
      new ScatterplotLayer<Point>({
        id: "holder-points",
        data: visiblePts,
        getPosition: (p) => p.pos,
        getRadius: (p) => Math.sqrt(Math.max(p.acres, 1)) * 12,
        radiusMinPixels: 3,
        radiusMaxPixels: 26,
        getFillColor: (p) => {
          const base = c[p.sector as "n"];
          const on = !sel || p.id === sel || linked.has(p.id);
          return [base[0], base[1], base[2], on ? 220 : 50];
        },
        getLineColor: (p) => (p.id === sel ? c.ink : [...c.surface.slice(0, 3), 230] as RGBA),
        getLineWidth: (p) => (p.id === sel ? 2.5 : 1),
        lineWidthUnits: "pixels",
        stroked: true,
        pickable: true,
        onClick: (info: PickingInfo<Point>) => {
          if (info.object) update({ selected: info.object.id });
          return true;
        },
        updateTriggers: { getFillColor: [sel, shown.length], getLineColor: sel, getLineWidth: sel },
      }),
    ],
  });
}

const TIP_STYLE = {
  background: "var(--surface)", color: "var(--ink)", borderRadius: "8px", boxShadow: "var(--shadow)",
  fontSize: "12.5px", padding: "6px 8px", maxWidth: "260px", lineHeight: "1.35",
};

function tooltip(info: PickingInfo): { html: string; className: string; style: Record<string, string> } | null {
  const o = info.object as (Arc | Point | undefined);
  if (!o) return null;
  if ("s" in o) {
    const yrs = o.n > 0 ? `${o.n} record${o.n === 1 ? "" : "s"}` : "";
    return { className: "deck-tip", style: TIP_STYLE, html: `<strong>${esc(o.s.name)}</strong> to <strong>${esc(o.t.name)}</strong><br>
      ${esc(TYPE_LABEL[o.type] ?? o.type)}: ${money(o.amt)}${yrs ? ` · ${yrs}` : ""}` };
  }
  return { className: "deck-tip", style: TIP_STYLE, html: `<strong>${esc(o.name)}</strong><br>${acres(o.acres)} mapped · click to select` };
}

export function rethemeDeck(): void {
  render();
}
