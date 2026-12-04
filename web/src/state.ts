import type { EdgeType } from "./data";

export type View = "network" | "money" | "table";

export interface AppState {
  selected: string | null;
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
  showLabels: boolean;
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
  showLabels: readLabelPref(),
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

// Shareable URL state: #org=ein:123&view=money&year=2020&single=1&ego=1
function writeHash(): void {
  const p = new URLSearchParams();
  if (state.selected) p.set("org", state.selected);
  if (state.view !== "network") p.set("view", state.view);
  if (!state.allYears) p.set("year", String(state.yearTo));
  if (state.singleYear && !state.allYears) p.set("single", "1");
  if (state.ego) p.set("ego", String(state.ego));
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
  return out;
}
