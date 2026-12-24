import type { EdgeType } from "./data";
import { NODE_CATS, type NodeCat } from "./format";

export type View = "network" | "money" | "table";

export interface AppState {
  selected: string | null;
  /** Federal money tab: show every recipient even though an organization is selected. */
  moneyAll: boolean;
  hovered: string | null;
  view: View;
  allYears: boolean;
  yearTo: number;
  singleYear: boolean;
  ego: 0 | 1 | 2;
  sizeMode: "budget" | "network";
  edgeTypes: Set<EdgeType>;
  showIsolates: boolean;
  showRecent: boolean;
  /** Outline parcels PAD-US misses (measured overlay): solid missing, dotted partly covered. */
  showGap: boolean;
  /** Map overlay (deck.gl): holder points and money arcs between land holders. */
  showArcs: boolean;
  showLabels: boolean;
  graph3d: boolean;
  nodeCats: Set<NodeCat>;
  mapKinds: Set<MapKind>;
  mapHolders: Set<MapHolder>;
}

/** Map legend categories: how land is held, and the holder's sector (n nonprofit, g public, f funder, x other). */
export type MapKind = "fee" | "easement";
export type MapHolder = "n" | "g" | "f" | "x";
export const MAP_KINDS: MapKind[] = ["fee", "easement"];
// Every mapped parcel has a nonprofit, public or funder first holder, so "x" (other) has no button.
export const MAP_HOLDERS: MapHolder[] = ["n", "g", "f"];

/**
 * Legend click rule shared by the graph and map legends: with everything shown, a click shows only
 * that category; after that each click adds or removes one, and removing the last shows all again.
 */
export function soloToggle<T>(cur: Set<T>, all: readonly T[], c: T): Set<T> {
  if (cur.size === all.length) return new Set([c]);
  const next = new Set(cur);
  if (next.has(c)) next.delete(c);
  else next.add(c);
  return next.size ? next : new Set(all);
}

type Listener = (s: AppState, changed: Set<keyof AppState>) => void;

const ALL_EDGE_TYPES: EdgeType[] = [
  "grant", "federal_award", "federal_subaward", "co_held_easement", "related_org", "coalition_member", "data_sharing",
  "partnership",
];

export const YEAR_MIN = 1990;
export const YEAR_MAX = 2026;

export const state: AppState = {
  selected: null,
  moneyAll: false,
  hovered: null,
  view: "network",
  allYears: true,
  yearTo: YEAR_MAX,
  singleYear: false,
  ego: 0,
  sizeMode: "budget",
  edgeTypes: new Set(ALL_EDGE_TYPES),
  showIsolates: true,
  showRecent: false,
  showGap: false,
  showArcs: false,
  showLabels: readLabelPref(),
  graph3d: false,
  nodeCats: new Set(NODE_CATS),
  mapKinds: new Set(MAP_KINDS),
  mapHolders: new Set(MAP_HOLDERS),
};

/** Names on the graph default off (clean graph); the choice is remembered per browser. */
function readLabelPref(): boolean {
  try {
    return localStorage.getItem("cnm-labels") === "on";
  } catch {
    return false;
  }
}

export function saveLabelPref(on: boolean): void {
  try {
    localStorage.setItem("cnm-labels", on ? "on" : "off");
  } catch {
    /* private mode: the setting still applies for this visit */
  }
}

const listeners: Listener[] = [];

export function subscribe(fn: Listener): void {
  listeners.push(fn);
}

export function update(patch: Partial<AppState>): void {
  const changed = new Set<keyof AppState>();
  for (const [k, v] of Object.entries(patch) as [keyof AppState, unknown][]) {
    if ((state as unknown as Record<string, unknown>)[k] !== v) {
      (state as unknown as Record<string, unknown>)[k] = v;
      changed.add(k);
    }
  }
  // Picking another organization focuses the federal money tab on it again.
  if (changed.has("selected") && state.selected && state.moneyAll && !("moneyAll" in patch)) {
    state.moneyAll = false;
    changed.add("moneyAll");
  }
  if (changed.size) {
    writeHash();
    for (const fn of listeners) fn(state, changed);
  }
}

/** Year window for filtering, or null when all years are shown. */
export function yearWindow(): [number, number] | null {
  if (state.allYears) return null;
  return state.singleYear ? [state.yearTo, state.yearTo] : [YEAR_MIN - 300, state.yearTo];
}

export function edgeInWindow(yrs: Record<string, [number, number]> | undefined): { n: number; amt: number } | null {
  const w = yearWindow();
  if (!yrs) return { n: -1, amt: 0 }; // undated: always visible, weight from totals
  if (!w) return { n: -1, amt: 0 };
  let n = 0;
  let amt = 0;
  for (const [y, [c, a]] of Object.entries(yrs)) {
    const yy = Number(y);
    if (yy >= w[0] && yy <= w[1]) {
      n += c;
      amt += a;
    }
  }
  return n > 0 ? { n, amt } : null;
}

// Shareable URL state: #org=ein:123&view=money&year=2020&single=1&ego=1&g=3d&arcs=1
function writeHash(): void {
  const p = new URLSearchParams();
  if (state.selected) p.set("org", state.selected);
  if (state.view !== "network") p.set("view", state.view);
  if (!state.allYears) p.set("year", String(state.yearTo));
  if (state.singleYear && !state.allYears) p.set("single", "1");
  if (state.ego) p.set("ego", String(state.ego));
  if (state.graph3d) p.set("g", "3d");
  if (state.moneyAll && state.selected) p.set("money", "all");
  if (state.showArcs) p.set("arcs", "1");
  const h = p.toString();
  history.replaceState(null, "", h ? `#${h}` : location.pathname + location.search);
}

export function readHash(): Partial<AppState> {
  const p = new URLSearchParams(location.hash.slice(1));
  const out: Partial<AppState> = {};
  const org = p.get("org");
  if (org) out.selected = org;
  const view = p.get("view");
  if (view === "money" || view === "table") out.view = view;
  const year = Number(p.get("year"));
  if (year >= YEAR_MIN && year <= YEAR_MAX) {
    out.allYears = false;
    out.yearTo = year;
    out.singleYear = p.get("single") === "1";
  }
  const ego = Number(p.get("ego"));
  if (ego === 1 || ego === 2) out.ego = ego;
  if (p.get("g") === "3d") out.graph3d = true;
  if (p.get("money") === "all") out.moneyAll = true;
  if (p.get("arcs") === "1") out.showArcs = true;
  return out;
}
