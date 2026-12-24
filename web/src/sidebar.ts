import type { EdgeRec, EdgeType, Evidence, NodeRec, Summary } from "./data";
import { EDGE_LABELS, STATUS_LABELS, TYPE_LABELS, loadEvidence, loadPadusGap } from "./data";
import type { PadusGap } from "./data";
import { acres, esc, int, money, typeVar } from "./format";
import { edgeInWindow, state, subscribe, update } from "./state";

let nodes = new Map<string, NodeRec>();
let byNode = new Map<string, EdgeRec[]>();
let summary: Summary;
let padusGap: PadusGap | null = null;

const EDGE_ORDER: EdgeType[] = [
  "grant", "federal_award", "federal_subaward", "co_held_easement", "partnership", "related_org", "coalition_member",
  "data_sharing",
];

export function initSidebar(nodeList: NodeRec[], edges: EdgeRec[], s: Summary): void {
  nodes = new Map(nodeList.map((n) => [n.id, n]));
  summary = s;
  byNode = new Map();
  for (const e of edges) {
    for (const id of [e.s, e.t]) {
      if (!byNode.has(id)) byNode.set(id, []);
      byNode.get(id)!.push(e);
    }
  }
  renderSummary();
  void loadPadusGap().then((g) => {
    padusGap = g;
    if (g) renderSummary();
  });
  const root = document.getElementById("sidebar")!;
  root.addEventListener("click", (ev) => {
    const t = ev.target as HTMLElement;
    const b = t.closest("[data-node]") as HTMLElement | null;
    if (b) {
      update({ selected: b.dataset.node!, view: state.view === "table" ? "network" : state.view });
      return;
    }
    const act = t.closest("[data-action]") as HTMLElement | null;
    if (!act) return;
    const a = act.dataset.action;
    if (a === "back") update({ selected: null, ego: 0 });
    if (a === "ego1") update({ ego: state.ego === 1 ? 0 : 1 });
    if (a === "ego2") update({ ego: state.ego === 2 ? 0 : 2 });
    if (a === "recent") update({ showRecent: !state.showRecent, view: "network" });
    if (a === "gap") update({ showGap: !state.showGap, view: "network" });
  });
  subscribe((st, changed) => {
    if (changed.has("showGap")) {
      document.querySelectorAll<HTMLButtonElement>("[data-action=gap]").forEach((b) => {
        b.textContent = `${st.showGap ? "Hide" : "Outline"} it on the map`;
      });
    }
    if (changed.has("showRecent")) {
      document.querySelectorAll<HTMLButtonElement>("[data-action=recent]").forEach((b) => {
        b.textContent = `${st.showRecent ? "Hide" : "Outline"} this land on the map`;
      });
    }
    if (changed.has("selected") || changed.has("ego") || changed.has("yearTo") || changed.has("allYears") ||
        changed.has("singleYear") || changed.has("edgeTypes")) {
      void renderDetails(st.selected);
    }
  });
}

export function partnersOf(id: string): string[] {
  const out = new Set<string>();
  for (const e of byNode.get(id) ?? []) {
    if (!state.edgeTypes.has(e.type) || !edgeInWindow(e.yrs)) continue;
    out.add(e.s === id ? e.t : e.s);
  }
  return [...out];
}

function dot(n: NodeRec | undefined): string {
  if (!n) return "";
  return `<span class="type-dot" style="background:var(${typeVar(n.type)})" aria-hidden="true"></span>`;
}

function rankList(items: { node_id: string; name: string; [k: string]: unknown }[], valueKey: string, fmt: (v: number) => string): string {
  return `<ol class="list">${items
    .map((i) => `<li>${dot(nodes.get(i.node_id))}<button type="button" class="link" data-node="${esc(i.node_id)}">${esc(i.name)}</button>
      <span class="num">${fmt(Number(i[valueKey]))}</span></li>`)
    .join("")}</ol>`;
}

function renderSummary(): void {
  const s = summary;
  const c = s.counts;
  const orgCount = (c.nodes_by_type.nonprofit ?? 0) + (c.nodes_by_type.funder ?? 0);
  const comms = s.communities
    .filter((x) => x.size >= 4)
    .slice(0, 8)
    .map((x) => `<li><span class="num">${x.size}</span>
      <span>${x.top.slice(0, 3).map((id) => `<button type="button" class="link" data-node="${esc(id)}">${esc(nodes.get(id)?.name ?? id)}</button>`).join(", ")}</span></li>`)
    .join("");
  const iso = s.isolates
    .slice(0, 60)
    .map((i) => `<li><button type="button" class="link" data-node="${esc(i.node_id)}">${esc(i.name)}</button>
      <span class="num">${i.form_type === "990-N" ? "990-N" : ""}</span></li>`)
    .join("");
  document.getElementById("summary")!.innerHTML = `
    <h2>${esc(s.region.name)} at a glance</h2>
    <div class="stat-row">
      <div class="stat"><div class="v">${int(orgCount)}</div><div class="k">organizations</div></div>
      <div class="stat"><div class="v">${int(s.graph.edges)}</div><div class="k">recorded links</div></div>
      <div class="stat"><div class="v">${int(c.isolates)}</div><div class="k">with no recorded link</div></div>
    </div>
    <p class="note">Every link is a public record: a grant on a 990, a federal award, a jointly held parcel, a related-organization filing. Absence of a link means no public record, not no relationship.</p>
    <h3>Most connected</h3>${rankList(s.top_degree.slice(0, 8), "degree", (v) => `${v} partners`)}
    <h3>Bridges between clusters</h3>
    <p class="note">High betweenness (sits on many shortest paths) and ties into several clusters.</p>
    ${rankList(s.bridges.slice(0, 8), "bridge_score", (v) => v.toFixed(3))}
    ${dataSharingHTML()}
    <h3>Clusters</h3>
    <p class="note">Groups more linked to each other than to the rest (Louvain communities); largest first, with their best-connected members.</p>
    <ol class="list">${comms}</ol>
    <h3>No recorded links (${int(c.isolates)})</h3>
    <p class="note">Maine conservation organizations with no grant, award, co-held parcel or filing link in these sources. Many are small all-volunteer groups that file a 990-N postcard.</p>
    <ul class="list">${iso}</ul>
    ${s.isolates.length > 60 ? `<p class="note">…and ${s.isolates.length - 60} more in the table view.</p>` : ""}`;
}

function dataSharingHTML(): string {
  const ds = summary.data_sharing;
  if (!ds) return "";
  const r = ds.recent;
  const np = r.by_type.nonprofit;
  const prov = ds.provenance
    .slice(0, 6)
    .map((p) => `<li><span>${esc(p.dataset)}</span><span class="num">${int(p.records)} records · ${p.oldest ?? "?"}${p.newest && p.newest !== p.oldest ? ` to ${p.newest}` : ""}</span></li>`)
    .join("");
  const top = r.top
    .slice(0, 6)
    .map((t) => `<li>${dot(nodes.get(t.node_id))}<button type="button" class="link" data-node="${esc(t.node_id)}">${esc(t.name)}</button>
      <span class="num">${t.parcels} parcels · ${acres(t.acres)}</span></li>`)
    .join("");
  const miss = ds.missing_from_padus.list
    .slice(0, 6)
    .map((t) => `<li>${dot(nodes.get(t.node_id))}<button type="button" class="link" data-node="${esc(t.node_id)}">${esc(t.name)}</button>
      <span class="num">${acres(t.acres)}</span></li>`)
    .join("");
  return `<h3>Data sharing</h3>
    <p class="note">The national inventory (PAD-US 4.1) is assembled from datasets that organizations and agencies share. In Maine its records come from:</p>
    <ul class="list">${prov}</ul>
    <p><strong>${int(r.parcels)} parcels (${acres(r.acres)})</strong> conserved since ${ds.snapshot_year + 1} are in the state layer but likely not yet in PAD-US, which uses the state's ${ds.snapshot_year} snapshot${np ? `; ${int(np.parcels)} of them are held by nonprofits` : ""}. A few may arrive through other contributors' newer extracts.</p>
    <p><button type="button" class="ghost" data-action="recent">${state.showRecent ? "Hide" : "Outline"} this land on the map</button></p>
    <ol class="list">${top}</ol>
    ${gapHTML()}
    <p class="note">${int(ds.missing_from_padus.orgs)} of ${int(ds.missing_from_padus.of_orgs)} organizations holding land in the state layer are not named as a holder anywhere in PAD-US (${acres(ds.missing_from_padus.acres)}; a name-level comparison):</p>
    <ul class="list">${miss}</ul>`;
}

/** The measured check: how much of each parcel PAD-US actually covers. */
function gapHTML(): string {
  const g = padusGap;
  if (!g) return "";
  const m = g.by_class.missing;
  const p = g.by_class["partly covered"];
  return `<p>Measured parcel by parcel instead of by date: <strong>${int(m.parcels)} parcels</strong> have almost no PAD-US
    coverage and <strong>${int(p.parcels)}</strong> have some, ${acres(m.acres_outside + p.acres_outside)} outside PAD-US in all.
    ${int(g.after_snapshot.covered)} of the ${int(g.after_snapshot.parcels)} parcels conserved since ${g.snapshot_year + 1} are already in it,
    and ${acres(g.earlier_acres_outside)} of the missing land is on older parcels a date filter cannot find.</p>
    <p><button type="button" class="ghost" data-action="gap">${state.showGap ? "Hide" : "Outline"} it on the map</button></p>`;
}

async function renderDetails(id: string | null): Promise<void> {
  const box = document.getElementById("details")!;
  const sum = document.getElementById("summary")!;
  if (!id || !nodes.has(id)) {
    box.hidden = true;
    sum.hidden = false;
    return;
  }
  const n = nodes.get(id)!;
  box.hidden = false;
  sum.hidden = true;
  const edges = (byNode.get(id) ?? []).filter((e) => state.edgeTypes.has(e.type) && edgeInWindow(e.yrs));
  const groups = new Map<EdgeType, EdgeRec[]>();
  for (const e of edges) {
    if (!groups.has(e.type)) groups.set(e.type, []);
    groups.get(e.type)!.push(e);
  }
  const partnerCount = new Set(edges.map((e) => (e.s === id ? e.t : e.s))).size;
  const badges = [
    n.acc ? `<span class="badge">Accredited land trust${n.acc_since ? ` since ${esc(n.acc_since.slice(-4))}` : ""}</span>` : "",
    n.noein ? `<span class="badge warn">Not found in current IRS records (dissolved, merged or unregistered)</span>` : "",
    n.form === "990-N" ? `<span class="badge warn">Files a 990-N postcard: no financial detail</span>` : "",
    n.form === "990EZ" ? `<span class="badge warn">Files a 990-EZ: grants it makes are not itemized</span>` : "",
    n.iso ? `<span class="badge warn">No recorded links in these sources</span>` : "",
    n.new22 ? `<span class="badge">${n.new22} parcel${n.new22 > 1 ? "s" : ""} (${acres(n.new22ac)}) conserved since ${summary.data_sharing.snapshot_year + 1}: likely not yet in the national inventory</span>` : "",
    n.nopad ? `<span class="badge warn">Holds land in the state layer but isn't named in PAD-US</span>` : "",
  ].join("");
  const sizeRows = n.type === "nonprofit" || n.type === "funder"
    ? `<dt>Annual budget</dt><dd>${n.budget ? money(n.budget) : "unknown"}</dd>
       <dt>Basis</dt><dd>${esc(n.basis ?? "")}</dd>`
    : "";
  const land = (n.fee ?? 0) + (n.esmt ?? 0) + (n.oth ?? 0);
  box.innerHTML = `
    <button type="button" class="back" data-action="back">← Summary</button>
    <h2>${dot(n)}${esc(n.name)}</h2>
    <div class="muted">${esc(TYPE_LABELS[n.type])}${n.city ? ` · ${esc(n.city)}, ${esc(n.st ?? "")}` : ""}${n.ein ? ` · EIN ${esc(n.ein.slice(0, 2))}-${esc(n.ein.slice(2))}` : ""}</div>
    <div class="badges">${badges}</div>
    <dl class="kv">
      ${sizeRows}
      <dt>Partners shown</dt><dd>${partnerCount}</dd>
      ${n["in$"] ? `<dt>Money in (this network)</dt><dd>${money(n["in$"])}</dd>` : ""}
      ${n["out$"] ? `<dt>Money out (this network)</dt><dd>${money(n["out$"])}</dd>` : ""}
      ${land ? `<dt>Mapped land in Maine</dt><dd>${acres(land)}</dd>
        <dt>Owned / easement</dt><dd>${acres(n.fee)} / ${acres(n.esmt)}</dd>` : ""}
      ${n.btw ? `<dt>Betweenness</dt><dd>${n.btw.toFixed(4)}</dd>` : ""}
    </dl>
    <div class="actions-row">
      <button type="button" class="ghost" data-action="ego1" aria-pressed="${state.ego === 1}">Ego view</button>
      <button type="button" class="ghost" data-action="ego2" aria-pressed="${state.ego === 2}">+ 2nd ring</button>
      ${n.url ? `<a class="ghost" href="${esc(n.url)}" target="_blank" rel="noopener">IRS filings ↗</a>` : ""}
      ${n.web ? `<a class="ghost" href="${esc(n.web.startsWith("http") ? n.web : "https://" + n.web)}" target="_blank" rel="noopener">Website ↗</a>` : ""}
    </div>
    <div id="edge-groups">${EDGE_ORDER.filter((t) => groups.has(t)).map((t) => groupHTML(id, t, groups.get(t)!, null)).join("")}</div>
    ${edges.length === 0 ? `<p class="note">No links in the current filters and years.</p>` : ""}`;
  document.getElementById("announce")!.textContent = `${n.name} selected. ${partnerCount} partners shown.`;
  const ev = await loadEvidence();
  if (state.selected !== id) return;
  const wrap = document.getElementById("edge-groups");
  if (wrap) wrap.innerHTML = EDGE_ORDER.filter((t) => groups.has(t)).map((t) => groupHTML(id, t, groups.get(t)!, ev)).join("");
}

function groupHTML(id: string, type: EdgeType, list: EdgeRec[], ev: Record<string, Evidence[]> | null): string {
  const sorted = [...list].sort((a, b) => (b.amt ?? 0) - (a.amt ?? 0) || b.n - a.n);
  const total = sorted.reduce((s, e) => s + (e.amt ?? 0), 0);
  const items = sorted.slice(0, 60).map((e) => {
    const other = e.s === id ? e.t : e.s;
    const o = nodes.get(other);
    const dir = e.dir ? (e.s === id ? "to" : "from") : "with";
    const val = e.amt ? money(e.amt) : e.ac ? acres(e.ac) : `${e.n} record${e.n > 1 ? "s" : ""}`;
    const years = e.y0 ? (e.y0 === e.y1 ? ` · ${e.y0}` : ` · ${e.y0} to ${e.y1}`) : "";
    const evid = ev?.[e.id]
      ?.slice(0, 6)
      .map((x) => `<li>${x[3] ? `<a href="${esc(x[3])}" target="_blank" rel="noopener">${esc(x[0])}</a>` : esc(x[0])}${x[1] ? `, ${x[1]}` : ""}${x[2] ? `, ${money(x[2])}` : ""}${x[5] ? `, ${esc(x[5])}` : ""}${x[6] ? `, ${acres(x[6])}` : ""}${x[8] ? `: <q>${esc(x[8])}</q>` : ""} <span class="muted">(${esc(STATUS_LABELS[x[4]] ?? x[4])})</span></li>`)
      .join("");
    return `<li>${dot(o)}<span class="muted">${dir}</span>
      <button type="button" class="link" data-node="${esc(other)}">${esc(o?.name ?? other)}</button>
      <span class="num">${val}${years}</span></li>
      ${evid ? `<ul class="evidence">${evid}${(ev?.[e.id]?.length ?? 0) > 6 ? `<li>…${ev![e.id]!.length - 6} more records</li>` : ""}</ul>` : ""}`;
  }).join("");
  return `<details class="edge-group" open><summary><strong>${EDGE_LABELS[type]}</strong>
    <span class="muted">${list.length}${total ? ` · ${money(total)}` : ""}</span></summary>
    <ul class="list">${items}</ul>${list.length > 60 ? `<p class="note">${list.length - 60} more in the table view.</p>` : ""}</details>`;
}
