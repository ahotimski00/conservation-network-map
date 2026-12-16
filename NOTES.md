# NOTES

## Current goal
Polish the web app's look: 3D network view first (done 2026-12-15), then visual polish
(dark theme, hero stats strip, curved links, typography), pending approval.

## Decisions
- 3D view uses 3d-force-graph 1.80.3 on three.js 0.187 (both MIT), loaded on demand from
  `web/src/graph3d.ts`; the 2D sigma graph and the table stay the accessible default.
- 3D shares state with 2D (selection, hover, year window, link types, isolates, ego view,
  Show names, size mode); `#g=3d` in the URL opens it.
- 3D layout starts from the 2D layout, communities get depth bands, unlinked organizations sit
  on a fixed outer shell sized to the linked core.
- 3D is always dark (`BG` in `graph3d.ts`). No post-processing passes: a glow pass was tried and
  removed; adding one back would also need the background color compensated.
- `web/src/three-shim.d.ts` declares the few three.js types used, instead of adding @types/three.
- Phones (860 px and below): stacked panes size to content, so the graph and its legend are
  no longer clipped (this also fixed the 2D graph on phones).
- 3D glow removed at the owner's request (2026-12-15): matte nodes, muted highlight lines.
- 2D overlap removal (`spreadOut` in `web/src/graph.ts`): pushes discs apart as drawn for the
  current pane, starting from the pipeline layout each time; 235 overlapping pairs to 0.
- Duplicate check (`scripts/find_duplicate_nodes.py`) found 3 name-only duplicates (The
  Conservation Fund, AMC Maine Woods Initiative, Western Mountains Foundation / Maine Huts &
  Trails), now aliases. 14 remaining pairs looked like distinct organizations (e.g. Kennebec
  Land Trust vs Kennebec Estuary Land Trust); not hand-verified.
- Pinned organizations in `config/funders.yml` now display their curated name.
- Size bug: one organization has negative net federal dollars (an award later reduced), which
  made its "$ in network" size NaN and silently disabled overlap removal; sizes now clamp at 0.
- Legend filters: `nodeCats` (graph, 2D and 3D) and `mapKinds` / `mapHolders` (map) in
  `web/src/state.ts`, all using `soloToggle` (first click solos, later clicks add or remove).
- Limits: map `maxBounds` and home button (`MAINE` / `PAN_LIMIT` in `map.ts`); sigma
  `cameraPanBoundaries` and `maxCameraRatio` 1.6; 3D `maxDistance` and pivot kept inside the shell.
- Money tab focus: `buildFocus` in `web/src/sankey.ts` (prime rows plus `federal_subaward` edges, per-year
  amounts from `yrs`); `moneyAll` state (`money=all` in the URL) shows every recipient while one is selected.
- Phase A of the national plan was started by mistake and fully undone on 2026-12-15; Maine rebuilt to the
  same totals afterwards (485 nodes, 1,264 links).
- National expansion scoped in `docs/national-scope.md`; on hold, Maine stays the focus.
- Totals after the merge: 443 organizations, 473 with public bodies, 1,099 links.

## Checking
- `npm run build` in `web/`, then the "conservation-network-dist" preview on port 4173.
- `uv run python scripts/screenshots.py network-3d network-3d-selected network-3d-mobile`
  captures named shots only (headless Chrome) and prints page errors per shot.

## Open items (owner)
- Repo made public and the site deployed on 2026-12-16 (https://ahotimski00.github.io/conservation-network-map/),
  from the `gh-pages` branch via `scripts/deploy_pages.sh`. GitHub never registered
  `.github/workflows/pages.yml` (0 workflows), so it is unused. Deployed before the state replied about
  Maine Conserved Lands reuse terms. The About panel carries the state's disclaimer; a question to the
  Maine GeoLibrary Board about republishing the parcel outlines is pending. If they object, drop
  `footprints.geojson` from the site.
- Review "owner review pending" aliases and `review/er_labels.csv`.
- Verify `presenting/findings-to-verify.md`; set Google Form IDs in `web/public/config.json`.
- Demo video (`scripts/demo_video.py`, 2026-12-16): 22 s, five scenes (overview, 2D select, 3D orbit,
  money tab focus then reset, end card). The 3D orbit is recorded frame by frame (`orbit`), because
  real-time capture of the live 3D view only reaches about 6 frames per second. Output in `presenting/`.

## Store, MCP server, evals, map overlay (2026-12-16, uncommitted)
Phase 1 plan kept locally, not committed. Done:
- `cnm rebuild`: whole pipeline offline from `data/raw/` (`CNM_OFFLINE=1`, cache miss stops the run), about
  3 min, then `cnm db`. `scripts/compare_build_to_git.py` diffs a rebuild against HEAD. Fixed four sources of
  nondeterminism (filing choice, name-only display names, band order, uncertain-match order).
- DuckDB store `data/processed/cnm.duckdb` (`src/cnm/db.py`), spatial extension in `.duckdb_extensions/`.
  `tests/test_db.py` pins counts (485 / 3,969 / 1,264 / 10,451) and checks README figures.
- MCP server `src/cnm/agent/` (8 read-only tools, call log `logs/tool_calls.jsonl`), README section on
  Claude Desktop and Claude Code. `tests/test_agent_tools.py`, `tests/test_agent_stdio.py`.
- Evals `evals/`: 15 questions, `ground_truth.py`, oracle tests (14 pass), `run_agent_eval.py`
  (`next` by hand, `headless` needs the `claude` CLI, `score`). **No agent round run yet.**
- `cnm export-bq` + `sql/bigquery/`: not run against a live sandbox.
- Map: `web/src/mapDeck.ts` deck.gl overlay (holder dots at land centroids, money arcs), "Money arcs" box in
  the map legend, `arcs=1` in the URL. Node export adds `ax`/`ay`.
- Docs: `customer_brief.md` (placeholders for consortium, date, targets), `architecture.md`,
  `delivery_report.md` (template).
- Data changes to review: Merryspring now uses its TY2025 990; README PAD-US-missing figure corrected to 13
  holders, about 12,300 acres.
Next: run one eval round, set Google Form IDs, decide how to host the live demo, commit.
