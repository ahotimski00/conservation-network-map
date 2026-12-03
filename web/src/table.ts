import type { EdgeRec, NodeRec } from "./data";
import { EDGE_LABELS, STATUS_LABELS, TYPE_LABELS } from "./data";
import { esc, money } from "./format";
import { state, subscribe, update } from "./state";

type Col<T> = { key: string; label: string; num?: boolean; get: (r: T) => string | number | null | undefined; fmt?: (v: never) => string };

let nodes: NodeRec[] = [];
let edges: EdgeRec[] = [];
let nameOf = new Map<string, string>();
let kind: "nodes" | "edges" = "nodes";
let sortKey = "deg";
let sortDesc = true;
let filter = "";

const nodeCols: Col<NodeRec>[] = [
  { key: "name", label: "Organization", get: (r) => r.name },
  { key: "type", label: "Type", get: (r) => TYPE_LABELS[r.type] },
  { key: "city", label: "City", get: (r) => (r.city ? `${r.city}, ${r.st ?? ""}` : "") },
  { key: "budget", label: "Budget", num: true, get: (r) => r.budget ?? null, fmt: (v: number | null) => (v === null ? "unknown" : money(v)) },
  { key: "form", label: "Form", get: (r) => r.form ?? "" },
  { key: "deg", label: "Partners", num: true, get: (r) => r.deg ?? 0 },
  { key: "btw", label: "Betweenness", num: true, get: (r) => r.btw ?? 0, fmt: (v: number) => v.toFixed(4) },
  { key: "in", label: "$ in", num: true, get: (r) => r["in$"] ?? 0, fmt: (v: number) => (v ? money(v) : "") },
  { key: "out", label: "$ out", num: true, get: (r) => r["out$"] ?? 0, fmt: (v: number) => (v ? money(v) : "") },
  { key: "land", label: "Mapped acres", num: true, get: (r) => Math.round((r.fee ?? 0) + (r.esmt ?? 0) + (r.oth ?? 0)), fmt: (v: number) => (v ? v.toLocaleString() : "") },
  { key: "acc", label: "Accredited", get: (r) => (r.acc ? "yes" : "") },
  { key: "ein", label: "EIN", get: (r) => r.ein ?? (r.noein ? "not found" : "") },
];

const edgeCols: Col<EdgeRec>[] = [
  { key: "s", label: "From / with", get: (r) => nameOf.get(r.s) ?? r.s },
  { key: "t", label: "To / with", get: (r) => nameOf.get(r.t) ?? r.t },
  { key: "type", label: "Link type", get: (r) => EDGE_LABELS[r.type] },
  { key: "n", label: "Records", num: true, get: (r) => r.n },
  { key: "amt", label: "Dollars", num: true, get: (r) => r.amt ?? 0, fmt: (v: number) => (v ? money(v) : "") },
  { key: "ac", label: "Acres", num: true, get: (r) => r.ac ?? 0, fmt: (v: number) => (v ? Math.round(v).toLocaleString() : "") },
  { key: "years", label: "Years", get: (r) => (r.y0 ? (r.y0 === r.y1 ? String(r.y0) : `${r.y0} to ${r.y1}`) : "undated") },
  { key: "status", label: "Evidence", get: (r) => STATUS_LABELS[r.status] ?? r.status },
];

export function initTable(n: NodeRec[], e: EdgeRec[]): void {
  nodes = n.filter((x) => x.type !== "dataset");
  edges = e;
  nameOf = new Map(n.map((x) => [x.id, x.name]));
  const input = document.getElementById("table-filter") as HTMLInputElement;
  input.addEventListener("input", () => {
    filter = input.value.trim().toLowerCase();
    render();
  });
  document.querySelectorAll<HTMLInputElement>("input[name=table-kind]").forEach((r) =>
    r.addEventListener("change", () => {
      if (!r.checked) return;
      kind = r.value as "nodes" | "edges";
      sortKey = kind === "nodes" ? "deg" : "amt";
      sortDesc = true;
      render();
    }),
  );
  document.getElementById("table-csv")!.addEventListener("click", downloadCSV);
  const wrap = document.getElementById("table-wrap")!;
  wrap.addEventListener("click", (ev) => {
    const t = ev.target as HTMLElement;
    const sortBtn = t.closest("button[data-sort]") as HTMLButtonElement | null;
    if (sortBtn) {
      const k = sortBtn.dataset.sort!;
      sortDesc = k === sortKey ? !sortDesc : true;
      sortKey = k;
      render();
      (document.querySelector(`button[data-sort="${k}"]`) as HTMLButtonElement | null)?.focus();
      return;
    }
    const nodeBtn = t.closest("button[data-node]") as HTMLButtonElement | null;
    if (nodeBtn) update({ selected: nodeBtn.dataset.node!, view: "network" });
  });
  subscribe((s, changed) => {
    if (changed.has("view") && s.view === "table") render();
  });
  if (state.view === "table") render();
}

function rowsAndCols(): { cols: Col<never>[]; rows: never[] } {
  const cols = (kind === "nodes" ? nodeCols : edgeCols) as Col<never>[];
  let rows = (kind === "nodes" ? nodes : edges) as never[];
  if (filter) rows = rows.filter((r) => cols.some((c) => String(c.get(r) ?? "").toLowerCase().includes(filter)));
  const col = cols.find((c) => c.key === sortKey) ?? cols[0]!;
  rows = [...rows].sort((a, b) => {
    const va = col.get(a);
    const vb = col.get(b);
    const cmp = typeof va === "number" || typeof vb === "number"
      ? (Number(va ?? -1) - Number(vb ?? -1))
      : String(va ?? "").localeCompare(String(vb ?? ""));
    return sortDesc ? -cmp : cmp;
  });
  return { cols, rows };
}

function render(): void {
  const { cols, rows } = rowsAndCols();
  const shown = rows.slice(0, 1500);
  const head = cols
    .map((c) => `<th scope="col" class="${c.num ? "num" : ""}" aria-sort="${c.key === sortKey ? (sortDesc ? "descending" : "ascending") : "none"}">
      <button type="button" data-sort="${c.key}">${esc(c.label)}${c.key === sortKey ? (sortDesc ? " ↓" : " ↑") : ""}</button></th>`)
    .join("");
  const body = shown
    .map((r) => {
      const cells = cols.map((c, i) => {
        const v = c.get(r);
        const text = c.fmt ? c.fmt(v as never) : String(v ?? "");
        if (i === 0 && kind === "nodes") {
          return `<th scope="row"><button type="button" class="link" data-node="${esc((r as NodeRec).id)}">${esc(text)}</button></th>`;
        }
        if (kind === "edges" && (c.key === "s" || c.key === "t")) {
          const id = c.key === "s" ? (r as EdgeRec).s : (r as EdgeRec).t;
          return `<td><button type="button" class="link" data-node="${esc(id)}">${esc(text)}</button></td>`;
        }
        return `<td class="${c.num ? "num" : ""}">${esc(text)}</td>`;
      });
      return `<tr>${cells.join("")}</tr>`;
    })
    .join("");
  document.getElementById("table-wrap")!.innerHTML = `
    <table><caption class="visually-hidden">${kind === "nodes" ? "Organizations" : "Connections"}; ${rows.length} rows</caption>
    <thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>
    ${rows.length > shown.length ? `<p class="note">Showing ${shown.length} of ${rows.length} rows. Filter or download the CSV for all of them.</p>` : ""}`;
}

function downloadCSV(): void {
  const { cols, rows } = rowsAndCols();
  const q = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [cols.map((c) => q(c.label)).join(",")];
  for (const r of rows) lines.push(cols.map((c) => q(c.get(r))).join(","));
  const blob = new Blob([lines.join("\n")], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = kind === "nodes" ? "conservation-network-organizations.csv" : "conservation-network-connections.csv";
  a.click();
  URL.revokeObjectURL(a.href);
}
