import { sankey, sankeyLinkHorizontal, type SankeyGraph } from "d3-sankey";
import { select } from "d3-selection";
import type { NodeRec, SankeyRow } from "./data";
import { loadSankey } from "./data";
import { cssVar, esc, money, typeVar } from "./format";
import { state, subscribe, update, yearWindow } from "./state";

type SNode = { id: string; label: string; col: number; nodeId?: string; color: string };
type SLink = { source: string; target: string; value: number };

const TOP_RECIPIENTS = 24;
const TOP_PROGRAMS = 14;
let rows: SankeyRow[] = [];
let nodeById = new Map<string, NodeRec>();

export async function initSankey(nodes: NodeRec[]): Promise<void> {
  nodeById = new Map(nodes.map((n) => [n.id, n]));
  rows = await loadSankey();
  const box = document.getElementById("sankey")!;
  const other = document.getElementById("sankey-other") as HTMLInputElement;
  other.addEventListener("change", draw);
  document.getElementById("sankey-np")?.addEventListener("change", draw);
  subscribe((s, changed) => {
    if (s.view === "money" && (changed.has("view") || changed.has("yearTo") || changed.has("allYears") || changed.has("singleYear") || changed.has("selected"))) draw();
  });
  new ResizeObserver(() => state.view === "money" && draw()).observe(box);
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

function build(): { nodes: SNode[]; links: SLink[]; total: number; shown: number } {
  const group = (document.getElementById("sankey-other") as HTMLInputElement).checked;
  const npOnly = (document.getElementById("sankey-np") as HTMLInputElement | null)?.checked ?? false;
  const data = rows.filter((r) => inWindow(r.y) && (!npOnly || !/^(gov|tribe|agency):/.test(r.r)));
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

function draw(): void {
  const box = document.getElementById("sankey")!;
  const note = document.getElementById("sankey-note")!;
  const { nodes, links, total, shown } = build();
  const w = box.clientWidth || 900;
  const h = Math.max(box.clientHeight || 560, 560);
  box.innerHTML = "";
  if (!links.length) {
    note.textContent = "No federal awards in the selected years.";
    return;
  }
  const w0 = yearWindow();
  note.textContent = `${money(total)} in ${shown.toLocaleString()} prime award rows${w0 ? (state.singleYear ? `, fiscal year ${state.yearTo}` : `, through fiscal year ${state.yearTo}`) : ", FY2015 to FY2026"}. ` +
    "Prime awards only (subawards would double count). Award totals are dated by their first obligation. Click a recipient to select it.";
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
    .style("cursor", (d) => (d.nodeId && d.col === 2 ? "pointer" : "default"))
    .on("click", (_ev, d) => d.nodeId && d.col === 2 && update({ selected: d.nodeId, view: "network" }))
    .on("mousemove", (ev: MouseEvent, d) => showTip(ev, `<strong>${esc(d.label)}</strong>${money(d.value ?? 0)}`))
    .on("mouseleave", () => (tip.hidden = true));
  g.filter((d) => ((d.y1 ?? 0) - (d.y0 ?? 0)) > 7 || d.col === 0)
    .append("text")
    .attr("x", (d) => (d.col === 3 ? (d.x0 ?? 0) - 6 : (d.x1 ?? 0) + 6))
    .attr("y", (d) => ((d.y0 ?? 0) + (d.y1 ?? 0)) / 2)
    .attr("dy", "0.35em")
    .attr("text-anchor", (d) => (d.col === 3 ? "end" : "start"))
    .attr("paint-order", "stroke")
    .attr("stroke", cssVar("--surface"))
    .attr("stroke-width", 3)
    .text((d) => `${d.label.length > 42 ? d.label.slice(0, 40) + "…" : d.label}  ${money(d.value ?? 0)}`);
}
