import { sankey, sankeyLinkHorizontal, type SankeyGraph } from "d3-sankey";
import { select } from "d3-selection";
import type { EdgeRec, NodeRec, SankeyRow } from "./data";
import { loadSankey } from "./data";
import { cssVar, esc, money, typeVar } from "./format";
import { state, subscribe, update, yearWindow } from "./state";

type SNode = { id: string; label: string; col: number; nodeId?: string; color: string };
type SLink = { source: string; target: string; value: number };

const TOP_RECIPIENTS = 24;
const TOP_PROGRAMS = 14;
let rows: SankeyRow[] = [];
let nodeById = new Map<string, NodeRec>();
let subawards: EdgeRec[] = [];

export async function initSankey(nodes: NodeRec[], edges: EdgeRec[]): Promise<void> {
  nodeById = new Map(nodes.map((n) => [n.id, n]));
  subawards = edges.filter((e) => e.type === "federal_subaward");
  rows = await loadSankey();
  const box = document.getElementById("sankey")!;
  const other = document.getElementById("sankey-other") as HTMLInputElement;
  other.addEventListener("change", draw);
  document.getElementById("sankey-np")?.addEventListener("change", draw);
  subscribe((s, changed) => {
    if (s.view === "money" && (changed.has("view") || changed.has("yearTo") || changed.has("allYears") || changed.has("singleYear") || changed.has("selected") || changed.has("moneyAll"))) draw();
  });
  new ResizeObserver(() => state.view === "money" && draw()).observe(box);
  if (state.view === "money") draw();
}

/** Redraw with the current theme's colors (node fills are read from CSS when drawn). */
export function retheme(): void {
  if (state.view === "money") draw();
}

function inWindow(y: number | null): boolean {
  const w = yearWindow();
  if (!w || y === null) return true;
  return y >= w[0] && y <= w[1];
}

function titleCase(s: string): string {
  if (s !== s.toUpperCase()) return s;
  const small = new Set(["of", "and", "the", "for", "in", "to", "a", "on"]);
  return s.toLowerCase().split(" ").map((w, i) => (i && small.has(w) ? w : w.charAt(0).toUpperCase() + w.slice(1))).join(" ");
}

/** Dollars on an edge inside the year window (per-year amounts when the edge has them). */
function edgeAmt(e: EdgeRec): number {
  const w = yearWindow();
  if (!w) return e.amt ?? 0;
  if (e.yrs) return Object.entries(e.yrs).reduce((s, [y, v]) => s + (+y >= w[0] && +y <= w[1] ? v[1] : 0), 0);
  return inWindow(e.y0 ?? null) ? (e.amt ?? 0) : 0;
}

/** The organization the money tab is focused on, or null for the all-recipients view. */
function focusId(): string | null {
  return state.selected && !state.moneyAll ? state.selected : null;
}

type Built = { nodes: SNode[]; links: SLink[]; total: number; shown: number; sums?: { prime: number; subIn: number; subOut: number } };

function nameOf(id: string): string {
  return nodeById.get(id)?.name ?? id;
}

function colorOf(id: string): string {
  const n = nodeById.get(id);
  return n ? cssVar(typeVar(n.type)) : cssVar("--neutral");
}

/**
 * One organization's federal money: agency -> program -> organization for its own awards,
 * agency -> "via" prime recipient -> organization for subawards it received,
 * and organization -> subrecipient for subawards it passed on.
 */
function buildFocus(id: string): Built {
  const prime = rows.filter((r) => r.r === id && inWindow(r.y));
  const subIn = subawards.map((e) => [e, edgeAmt(e)] as const).filter(([e, v]) => e.t === id && v > 0);
  const subOut = subawards.map((e) => [e, edgeAmt(e)] as const).filter(([e, v]) => e.s === id && v > 0);
  const nodes = new Map<string, SNode>();
  const links = new Map<string, SLink>();
  const add = (k: string, label: string, col: number, color: string, nodeId?: string) => {
    if (!nodes.has(k)) nodes.set(k, { id: k, label, col, color, nodeId });
  };
  const link = (a: string, b: string, v: number) => {
    const k = `${a}>${b}`;
    const l = links.get(k);
    if (l) l.value += v;
    else links.set(k, { source: a, target: b, value: v });
  };
  const pub = cssVar("--public");
  const me = `o:${id}`;
  add(me, nameOf(id), 2, colorOf(id), id);
  for (const r of prime) {
    add(`a:${r.a}`, r.an, 0, pub, r.a);
    add(`p:${r.p}`, titleCase(r.p.replace(/^\d+\.\d+\s*/, "")), 1, cssVar("--neutral"));
    link(`a:${r.a}`, `p:${r.p}`, r.amt);
    link(`p:${r.p}`, me, r.amt);
  }
  for (const [e, v] of subIn) {
    const ag = e.sub?.[0];
    const via = `v:${e.s}`;
    add(via, `Subaward via ${nameOf(e.s)}`, 1, colorOf(e.s), e.s);
    if (ag) {
      add(`a:${ag}`, nameOf(ag), 0, pub, ag);
      link(`a:${ag}`, via, v);
    }
    link(via, me, v);
  }
  for (const [e, v] of subOut) {
    add(`s:${e.t}`, nameOf(e.t), 3, colorOf(e.t), e.t);
    link(me, `s:${e.t}`, v);
  }
  const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
  const sums = { prime: sum(prime.map((r) => r.amt)), subIn: sum(subIn.map(([, v]) => v)), subOut: sum(subOut.map(([, v]) => v)) };
  return { nodes: [...nodes.values()], links: [...links.values()], total: sums.prime + sums.subIn, shown: prime.length, sums };
}

function build(): Built {
  const f = focusId();
  // An agency in focus keeps the full four-column view, limited to its own awards.
  if (f && !rows.some((r) => r.a === f)) return buildFocus(f);
  const group = (document.getElementById("sankey-other") as HTMLInputElement).checked;
  const npOnly = (document.getElementById("sankey-np") as HTMLInputElement | null)?.checked ?? false;
  const data = rows.filter((r) => inWindow(r.y) && (!npOnly || !/^(gov|tribe|agency):/.test(r.r)) && (!f || r.a === f));
  const total = data.reduce((s, r) => s + r.amt, 0);
  const byRecipient = new Map<string, number>();
  const byProgram = new Map<string, number>();
  for (const r of data) {
    byRecipient.set(r.r, (byRecipient.get(r.r) ?? 0) + r.amt);
    byProgram.set(r.p, (byProgram.get(r.p) ?? 0) + r.amt);
  }
  const topR = new Set([...byRecipient].sort((a, b) => b[1] - a[1]).slice(0, TOP_RECIPIENTS).map(([k]) => k));
  if (state.selected && byRecipient.has(state.selected)) topR.add(state.selected);
  const topP = new Set([...byProgram].sort((a, b) => b[1] - a[1]).slice(0, TOP_PROGRAMS).map(([k]) => k));
  const nodes = new Map<string, SNode>();
  const links = new Map<string, SLink>();
  const pub = cssVar("--public");
  const add = (id: string, label: string, col: number, color: string, nodeId?: string) => {
    if (!nodes.has(id)) nodes.set(id, { id, label, col, color, nodeId });
  };
  const link = (s: string, t: string, v: number) => {
    const k = `${s}>${t}`;
    const l = links.get(k);
    if (l) l.value += v;
    else links.set(k, { source: s, target: t, value: v });
  };
  for (const r of data) {
    const rKey = topR.has(r.r) ? `r:${r.r}` : group ? "r:other" : `r:${r.r}`;
    const pKey = topP.has(r.p) ? `p:${r.p}` : "p:other";
    const plKey = `pl:${r.pl}`;
    add(`a:${r.a}`, r.an, 0, pub, r.a);
    add(pKey, pKey === "p:other" ? "Other programs" : titleCase(r.p.replace(/^\d+\.\d+\s*/, "")), 1, cssVar("--neutral"));
    const rn = nodeById.get(r.r);
    add(rKey, rKey === "r:other" ? "Other recipients" : r.rn, 2, rn ? cssVar(typeVar(rn.type)) : cssVar("--neutral"),
        rKey === "r:other" ? undefined : r.r);
    add(plKey, r.pl === "ME" ? "Maine" : r.pl, 3, cssVar("--neutral"));
    link(`a:${r.a}`, pKey, r.amt);
    link(pKey, rKey, r.amt);
    link(rKey, plKey, r.amt);
  }
  return { nodes: [...nodes.values()], links: [...links.values()], total, shown: data.length };
}

function years(): string {
  const w0 = yearWindow();
  return w0 ? (state.singleYear ? `fiscal year ${state.yearTo}` : `through fiscal year ${state.yearTo}`) : "FY2015 to FY2026";
}

function focusChip(f: string | null): void {
  const chip = document.getElementById("sankey-focus")!;
  const sel = state.selected;
  chip.hidden = !sel;
  if (!sel) return;
  chip.innerHTML = f
    ? `Showing <strong>${esc(nameOf(f))}</strong> <button type="button" class="linkish" data-act="all">Show all recipients</button>`
    : `<button type="button" class="linkish" data-act="focus">Show only ${esc(nameOf(sel))}</button>`;
  chip.querySelector("button")!.addEventListener("click", (ev) =>
    update({ moneyAll: (ev.currentTarget as HTMLElement).dataset.act === "all" }));
}

function draw(): void {
  const box = document.getElementById("sankey")!;
  const note = document.getElementById("sankey-note")!;
  const f = focusId();
  focusChip(f);
  const org = !!f && !rows.some((r) => r.a === f);
  document.querySelector("#money-view h2")!.textContent = org
    ? "Federal money: agency → program or pass-through → organization → passed on to"
    : "Federal money: agency → program → recipient → place of performance";
  for (const id of ["sankey-np", "sankey-other"]) (document.getElementById(id) as HTMLInputElement).disabled = org;
  const { nodes, links, total, shown, sums } = build();
  const w = box.clientWidth || 900;
  const h = Math.max(box.clientHeight || 560, sums ? 420 : 560);
  box.innerHTML = "";
  if (!links.length) {
    note.textContent = f
      ? `No federal awards or subawards recorded for ${nameOf(f)} for work in Maine, ${years()}.`
      : "No federal awards in the selected years.";
    return;
  }
  if (sums && f) {
    const parts: string[] = [];
    if (sums.prime) parts.push(`${money(sums.prime)} in ${shown} direct award${shown === 1 ? "" : "s"}`);
    if (sums.subIn) parts.push(`${money(sums.subIn)} received as subawards`);
    if (sums.subOut) parts.push(`${money(sums.subOut)} passed on as subawards`);
    note.textContent = `${nameOf(f)}, federal money for work in Maine, ${years()}: ${parts.join(", ")}. ` +
      (sums.subOut ? "Money passed on comes out of its own awards, so the two sides need not match. " : "") +
      "Click any organization to follow its money.";
  } else {
    note.textContent = `${money(total)} in ${shown.toLocaleString()} prime award rows for work in Maine, ${years()}${f ? `, from ${nameOf(f)}` : ""}. ` +
      "Prime awards only (subawards would double count). Award totals are dated by their first obligation. Click a recipient to follow its money.";
  }
  const gen = sankey<SNode, SLink>()
    .nodeId((d) => d.id)
    .nodeAlign((d) => (d as unknown as SNode).col)
    .nodeWidth(10)
    .nodePadding(7)
    .nodeSort((a, b) => (b.value ?? 0) - (a.value ?? 0))
    .extent([[8, 8], [w - 8, h - 8]]);
  const graph = gen({ nodes: nodes.map((d) => ({ ...d })), links: links.map((d) => ({ ...d })) } as SankeyGraph<SNode, SLink>);
  const svg = select(box).append("svg").attr("viewBox", `0 0 ${w} ${h}`).attr("role", "img")
    .attr("aria-label", `Sankey diagram of ${money(total)} in federal awards from agencies through programs to recipients`);
  const tip = document.getElementById("sankey-tip")!;
  const showTip = (ev: MouseEvent, html: string) => {
    const r = box.getBoundingClientRect();
    tip.innerHTML = html;
    tip.hidden = false;
    tip.style.left = `${Math.min(ev.clientX - r.left + 12, r.width - 300)}px`;
    tip.style.top = `${ev.clientY - r.top + 40}px`;
  };
  svg.append("g").selectAll("path").data(graph.links).join("path")
    .attr("class", "link")
    .attr("d", sankeyLinkHorizontal())
    .attr("stroke-width", (d) => Math.max(1, d.width ?? 1))
    .on("mousemove", (ev: MouseEvent, d) => showTip(ev, `<strong>${esc((d.source as SNode).label)} → ${esc((d.target as SNode).label)}</strong>${money(d.value)}`))
    .on("mouseleave", () => (tip.hidden = true));
  const g = svg.append("g").selectAll("g").data(graph.nodes).join("g").attr("class", "node");
  g.append("rect")
    .attr("x", (d) => d.x0 ?? 0).attr("y", (d) => d.y0 ?? 0)
    .attr("width", (d) => (d.x1 ?? 0) - (d.x0 ?? 0)).attr("height", (d) => Math.max(1, (d.y1 ?? 0) - (d.y0 ?? 0)))
    .attr("rx", 2)
    .attr("fill", (d) => d.color)
    .attr("stroke", (d) => (d.nodeId && d.nodeId === state.selected ? cssVar("--ink") : "none"))
    .attr("stroke-width", 2)
    .style("cursor", (d) => (d.nodeId && d.nodeId !== f ? "pointer" : "default"))
    .on("click", (_ev, d) => d.nodeId && d.nodeId !== f && update({ selected: d.nodeId, moneyAll: false }))
    .on("mousemove", (ev: MouseEvent, d) => showTip(ev, `<strong>${esc(d.label)}</strong>${money(d.value ?? 0)}`))
    .on("mouseleave", () => (tip.hidden = true));
  g.filter((d) => ((d.y1 ?? 0) - (d.y0 ?? 0)) > 7 || d.col === 0)
    .append("text")
    .attr("x", (d) => (d.col === 3 ? (d.x0 ?? 0) - 6 : (d.x1 ?? 0) + 6))
    .attr("y", (d) => ((d.y0 ?? 0) + (d.y1 ?? 0)) / 2)
    .attr("dy", "0.35em")
    .attr("text-anchor", (d) => (d.col === 3 ? "end" : "start"))
    .text((d) => `${d.label.length > 42 ? d.label.slice(0, 40) + "…" : d.label}  ${money(d.value ?? 0)}`);
}
