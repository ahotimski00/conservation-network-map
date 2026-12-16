import type { NodeType } from "./data";

export function money(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "n/a";
  const a = Math.abs(v);
  if (a >= 1e9) return `$${(v / 1e9).toFixed(1)}B`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e3) return `$${(v / 1e3).toFixed(0)}k`;
  return `$${v.toFixed(0)}`;
}

export function acres(v: number | null | undefined): string {
  if (!v) return "0 ac";
  if (v >= 1e6) return `${(v / 1e6).toFixed(2)}M ac`;
  if (v >= 1e4) return `${(v / 1e3).toFixed(0)}k ac`;
  return `${Math.round(v).toLocaleString()} ac`;
}

export function int(v: number | null | undefined): string {
  return v === null || v === undefined ? "n/a" : Math.round(v).toLocaleString();
}

export function pct(v: number | null | undefined, digits = 1): string {
  return v === null || v === undefined ? "n/a" : `${(v * 100).toFixed(digits)}%`;
}

export function esc(s: unknown): string {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

/** CSS variable name for the color of a node type (three sectors, plus yellow for coalition and dataset). */
export function typeVar(t: NodeType): string {
  switch (t) {
    case "nonprofit":
      return "--nonprofit";
    case "funder":
      return "--funder";
    case "federal_agency":
    case "state_local_agency":
    case "tribal_nation":
      return "--public";
    case "coalition":
    case "dataset":
      return "--coalition";
    default:
      return "--neutral";
  }
}

export function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function isPublic(t: NodeType): boolean {
  return t === "federal_agency" || t === "state_local_agency" || t === "tribal_nation";
}

/** Mix a hex color toward another (for de-emphasis) without changing its hue identity. */
export function mix(hexA: string, hexB: string, t: number): string {
  const pa = parse(hexA);
  const pb = parse(hexB);
  if (!pa || !pb) return hexA;
  const m = pa.map((v, i) => Math.round(v + (pb[i]! - v) * t));
  return `#${m.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

function parse(c: string): number[] | null {
  const m = c.trim().match(/^#([0-9a-f]{6})$/i);
  if (!m) return null;
  const n = parseInt(m[1]!, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** Legend categories the graph can be filtered by (the four node colors). */
export type NodeCat = "nonprofit" | "funder" | "public" | "coalition";
export const NODE_CATS: NodeCat[] = ["nonprofit", "funder", "public", "coalition"];

export function nodeCat(t: NodeType): NodeCat {
  const v = typeVar(t).slice(2);
  return v === "nonprofit" || v === "funder" || v === "public" ? v : "coalition";
}
