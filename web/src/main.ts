import "./style.css";
import { loadConfig, loadCore } from "./data";
import { initAbout, initSuggest } from "./dialogs";
import { initDimToggle, initLabelToggle, initSearch, initSizeToggle, initTimebar, initViews } from "./controls";
import { bindLegend, initGraph, legendHTML, resizeGraph, retheme as rethemeGraph } from "./graph";
import { bindMapLegend, initMap, legendHTML as mapLegend, resizeMap, retheme as rethemeMap, setRelief } from "./map";
import { initSankey, retheme as rethemeSankey } from "./sankey";
import { initSidebar, partnersOf } from "./sidebar";
import { readHash, state, subscribe, update } from "./state";
import { initTable } from "./table";
import { int } from "./format";

function initTheme(): void {
  const btn = document.getElementById("theme-toggle")!;
  const stored = (() => {
    try {
      return localStorage.getItem("cnm-theme");
    } catch {
      return null;
    }
  })();
  if (stored === "dark" || stored === "light") document.documentElement.dataset.theme = stored;
  btn.addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme
      ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("cnm-theme", next);
    } catch {
      /* private mode: theme still applies for this visit */
    }
    rethemeGraph();
    rethemeMap();
    rethemeSankey();
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    rethemeGraph();
    rethemeMap();
    rethemeSankey();
  });
}

async function main(): Promise<void> {
  initTheme();
  const [[nodes, edges, summary], config] = await Promise.all([loadCore(), loadConfig()]);
  const c = summary.counts;
  const orgs = (c.nodes_by_type.nonprofit ?? 0) + (c.nodes_by_type.funder ?? 0);
  document.getElementById("brand-sub")!.textContent =
    `${int(orgs)} organizations · ${int(summary.graph.edges)} recorded links · public records only (IRS, USAspending, Maine Conserved Lands, PAD-US)`;

  initSidebar(nodes, edges, summary);
  initGraph(document.getElementById("graph")!, nodes, edges);
  const legend = document.getElementById("graph-legend")!;
  legend.innerHTML = legendHTML();
  bindLegend(legend);
  initMap(document.getElementById("map")!, nodes, partnersOf, edges);
  document.getElementById("map-legend")!.innerHTML = mapLegend();
  bindMapLegend(document.getElementById("map-legend")!);
  const recentToggle = document.getElementById("recent-toggle") as HTMLInputElement;
  recentToggle.addEventListener("change", () => update({ showRecent: recentToggle.checked }));
  subscribe((s, changed) => {
    if (changed.has("showRecent")) recentToggle.checked = s.showRecent;
  });
  (document.getElementById("relief-toggle") as HTMLInputElement).addEventListener("change", (ev) =>
    setRelief((ev.target as HTMLInputElement).checked),
  );
  initSearch(nodes);
  initTimebar();
  initSizeToggle();
  initLabelToggle();
  initDimToggle();
  initTable(nodes, edges);
  initAbout(summary);
  initSuggest(nodes, config);
  void initSankey(nodes, edges);
  initViews(() => {
    resizeGraph();
    resizeMap();
    if (state.view === "table") document.getElementById("table-view")!.focus();
  });
  const fromHash = readHash();
  if (Object.keys(fromHash).length) update(fromHash);
}

main().catch((err: unknown) => {
  document.getElementById("brand-sub")!.textContent = `Could not load data: ${String(err)}`;
  console.error(err);
});
