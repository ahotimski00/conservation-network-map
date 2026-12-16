import { setMode } from "./graph3d";
import type { NodeRec } from "./data";
import { TYPE_LABELS } from "./data";
import { esc, typeVar } from "./format";
import { YEAR_MAX, YEAR_MIN, saveLabelPref, state, subscribe, update } from "./state";

/** Accessible search combobox (WAI-ARIA combobox with listbox popup). */
export function initSearch(nodes: NodeRec[]): void {
  const input = document.getElementById("search-input") as HTMLInputElement;
  const list = document.getElementById("search-list") as HTMLUListElement;
  const sorted = [...nodes].sort((a, b) => (b.deg ?? 0) - (a.deg ?? 0));
  let results: NodeRec[] = [];
  let active = -1;

  const close = () => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  };
  const render = () => {
    list.innerHTML = results
      .map((n, i) => `<li role="option" id="opt-${i}" aria-selected="${i === active}" data-node="${esc(n.id)}">
        <span class="type-dot" style="background:var(${typeVar(n.type)})" aria-hidden="true"></span>${esc(n.name)}
        <span class="meta">${esc(TYPE_LABELS[n.type])}${n.city ? ` · ${esc(n.city)}` : ""}</span></li>`)
      .join("");
    list.hidden = results.length === 0;
    input.setAttribute("aria-expanded", String(!list.hidden));
    if (active >= 0) input.setAttribute("aria-activedescendant", `opt-${active}`);
  };
  const choose = (id: string) => {
    update({ selected: id, view: state.view === "table" ? "network" : state.view });
    input.value = "";
    close();
  };
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    if (q.length < 2) {
      results = [];
      close();
      return;
    }
    const words = q.split(/\s+/);
    results = sorted.filter((n) => words.every((w) => n.name.toLowerCase().includes(w))).slice(0, 12);
    active = results.length ? 0 : -1;
    render();
  });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" && results.length) {
      active = (active + 1) % results.length;
      render();
      ev.preventDefault();
    } else if (ev.key === "ArrowUp" && results.length) {
      active = (active - 1 + results.length) % results.length;
      render();
      ev.preventDefault();
    } else if (ev.key === "Enter" && active >= 0) {
      choose(results[active]!.id);
      ev.preventDefault();
    } else if (ev.key === "Escape") {
      input.value = "";
      close();
    }
  });
  list.addEventListener("mousedown", (ev) => {
    const li = (ev.target as HTMLElement).closest("li[data-node]") as HTMLElement | null;
    if (li) {
      ev.preventDefault();
      choose(li.dataset.node!);
    }
  });
  input.addEventListener("blur", () => setTimeout(close, 120));
  document.addEventListener("keydown", (ev) => {
    const tag = (ev.target as HTMLElement).tagName;
    if (ev.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(tag)) {
      input.focus();
      ev.preventDefault();
    } else if (ev.key === "Escape" && state.selected && !["INPUT", "TEXTAREA"].includes(tag)) {
      update({ selected: null, ego: 0 });
    }
  });
}

export function initTimebar(): void {
  const all = document.getElementById("all-years") as HTMLInputElement;
  const range = document.getElementById("year-range") as HTMLInputElement;
  const single = document.getElementById("single-year") as HTMLInputElement;
  const label = document.getElementById("year-label") as HTMLOutputElement;
  const play = document.getElementById("year-play") as HTMLButtonElement;
  range.min = String(YEAR_MIN);
  range.max = String(YEAR_MAX);
  let timer: number | null = null;

  const sync = () => {
    all.checked = state.allYears;
    range.disabled = single.disabled = play.disabled = state.allYears;
    range.value = String(state.yearTo);
    single.checked = state.singleYear;
    label.value = state.allYears ? "All years" : state.singleYear ? `${state.yearTo} only` : `Through ${state.yearTo}`;
    range.setAttribute("aria-valuetext", label.value);
  };
  all.addEventListener("change", () => update({ allYears: all.checked }));
  range.addEventListener("input", () => update({ yearTo: Number(range.value) }));
  single.addEventListener("change", () => update({ singleYear: single.checked }));
  play.addEventListener("click", () => {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
      play.textContent = "▶";
      play.setAttribute("aria-label", "Play years");
      return;
    }
    let y = state.yearTo >= YEAR_MAX ? 2005 : state.yearTo;
    update({ yearTo: y });
    play.textContent = "❚❚";
    play.setAttribute("aria-label", "Pause");
    timer = window.setInterval(() => {
      y += 1;
      if (y > YEAR_MAX) {
        clearInterval(timer!);
        timer = null;
        play.textContent = "▶";
        play.setAttribute("aria-label", "Play years");
        return;
      }
      update({ yearTo: y });
    }, 900);
  });
  subscribe((_s, changed) => {
    if (changed.has("allYears") || changed.has("yearTo") || changed.has("singleYear")) sync();
  });
  sync();
}

export function initViews(onChange: () => void): void {
  const buttons = document.querySelectorAll<HTMLButtonElement>("[data-view]");
  buttons.forEach((b) => b.addEventListener("click", () => update({ view: b.dataset.view as never })));
  document.querySelectorAll<HTMLAnchorElement>("[data-view-link]").forEach((a) =>
    a.addEventListener("click", () => update({ view: a.dataset.viewLink as never })),
  );
  const apply = () => {
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === state.view)));
    document.getElementById("network-view")!.hidden = state.view !== "network";
    document.getElementById("money-view")!.hidden = state.view !== "money";
    document.getElementById("table-view")!.hidden = state.view !== "table";
    onChange();
  };
  subscribe((_s, changed) => {
    if (changed.has("view")) apply();
  });
  apply();
}

export function initSizeToggle(): void {
  document.querySelectorAll<HTMLInputElement>("input[name=size-mode]").forEach((r) =>
    r.addEventListener("change", () => r.checked && update({ sizeMode: r.value as "budget" | "network" })),
  );
}

export function initLabelToggle(): void {
  const box = document.getElementById("labels-toggle") as HTMLInputElement;
  box.checked = state.showLabels;
  box.addEventListener("change", () => {
    saveLabelPref(box.checked);
    update({ showLabels: box.checked });
  });
}

/** 2D/3D switch for the network pane. 3D loads on first use; without WebGL it falls back to 2D. */
export function initDimToggle(): void {
  const radios = [...document.querySelectorAll<HTMLInputElement>('input[name="graph-dim"]')];
  const sync = () => radios.forEach((r) => (r.checked = (r.value === "3d") === state.graph3d));
  radios.forEach((r) => r.addEventListener("change", () => r.checked && update({ graph3d: r.value === "3d" })));
  subscribe((s, changed) => {
    if (!changed.has("graph3d")) return;
    sync();
    document.body.dataset.graphMode = s.graph3d ? "3d" : "2d";
    void setMode(s.graph3d).then((ok) => {
      if (ok) return;
      update({ graph3d: false });
      const sub = document.getElementById("brand-sub");
      if (sub) sub.dataset.note = "3D view needs WebGL, which this browser has turned off.";
      alert("The 3D view needs WebGL, which is not available in this browser. Showing the 2D graph.");
    });
  });
  sync();
}
