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
- Review "owner review pending" aliases and `review/er_labels.csv`. 2026-12-17: Al resolved the 5 "unsure"
  labels as matches (labeled_by Al); auto band now 99 of 100, review band 18 of 25. The other 120 rows are still
  first-pass labels. Rebuilt summary.json and the store (nodes/edges unchanged); the site needs a redeploy.
- parcel-lineage scoring compared on the 125 labels (`scripts/compare_parcel_lineage_scoring.py`, run with
  `uv run --with ../parcel-lineage`): better separation on chosen pairs (AUC 0.946 vs 0.903) but no rare-word
  weighting ("Friends of Nature" vs "Nature Friends" scores 90.3), so not a replacement; candidate second-opinion
  check on auto matches. Copied into `src/cnm/er/second_opinion.py` (no new dependency), tested, not wired into
  banding. DCC is already caught by the acronym guard. Over all 1,456 named auto pairs
  (`scripts/second_opinion_auto_matches.py`), 26 score below 50: about 9 look wrong (local group matched to a
  national parent or unrelated org), about 17 are acronyms or dba names. List for Al:
  `outputs/second_opinion_flags_to_review.csv`.
- `scripts/verify_flagged_matches.py` checks those 26 against grant addresses and the BMF record (ZIP, city,
  sort name, legal name before "dba"). Result: 20 correct (group-exemption units carry the parent's name in
  NAME and the local unit in SORT_NAME, so "Boy Scouts of America" is Pine Tree Council's own EIN), 5 wrong,
  all with the BMF record in another state (Richmond HS -> MI booster, REGION 2 -> FL aeronautics, Woodlawn
  -> VA Ruritan, EMMC -> TX trust, Access Health -> MI), 1 unsure (MaineHealth dba Pen Bay Waldo Healthcare
  Foundation). None of the 5 wrong ones is a map node. The 5 are now `drop` lines in `config/aliases.yml`.
- State-agreement rule measured (`scripts/measure_state_rule.py`): of 6,741 auto fuzzy mentions with a source
  address, 160 (83 pairs) disagree with the BMF state. All 13 pairs on map nodes are correct (national orgs
  registered elsewhere: TNC VA, TPL CA, NFWF DC; and Brunswick-Topsham Land Trust, whose only BMF record has a
  Des Moines, IA mailing address, so its panel shows Des Moines). Off-map pairs mix wrong (Watershed School ->
  CO, Poland High School -> OH, Cumberland County Fair -> KY) and right. Not adopted as an automatic rule; kept
  as a check. Grants to off-map recipients do not change the map.
- Verify `presenting/findings-to-verify.md`. Google Form IDs set in `web/public/config.json` (2026-12-23; form published, no email collected).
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
- Evals `evals/`: 42 questions (11 lookup, 15 aggregation, 9 multi-hop, 7 refuse), typed `checks` from
  `ground_truth.py`, oracle tests pass for every answerable question, `run_agent_eval.py` (`headless` takes
  `CLAUDE_BIN`, `--jobs`, `--only`; runs from an empty folder with `--setting-sources local`).
  **Round 2026-12-17 (Opus 5.5): 40.5 of 42.** Misses: q39 and q40 refused, then answered from model memory
  (q40 named a person; redacted in the run file). Seven scorer errors found by reading misses, fixed.
  Proposed fixes in `evals/FAILURES.md`: answer-only-from-tools instruction, federal window (100 pre-FY2015
  awards, $79.8M, in the site total but outside the tool default), `get_partners` totals and paging.
  Desktop app's CLI: `~/Library/Application Support/Claude/claude-code/<ver>/<hash>/claude.app/Contents/MacOS/claude`.
- `cnm load-bq` (src/cnm/bq.py, `bq` extra = google-cloud-bigquery): scripted export, load, load.sql and 19 checks
  against DuckDB. Offline tests (tests/test_bq_load.py, stand-in client) and a live test
  (tests/test_bigquery_live.py, `-m bigquery`, needs CNM_BQ_PROJECT) both pass; live run 2026-12-20 passed 19 of
  19 in a throwaway dataset. Google Cloud CLI at ~/google-cloud-sdk (user-level); ADC login is a separate personal Google account (not in the repo).
  My sandboxed shell cannot read Google credentials, so live runs happen in Al's terminal.
- `cnm export-bq` + `sql/bigquery/`: 2026-12-20, four tables uploaded to a BigQuery sandbox (dataset named
  `my_parquet_dataset`, not `cnm`) and the four non-spatial queries matched DuckDB exactly
  (`scripts/bq_expected_results.py --compare outputs/bq_actual`). Same day: parcels and counties uploaded,
  `load.sql` ran (10,451 parcels, 16 counties, no empty geometries), polygon query matched DuckDB's 16 holders,
  total acres -0.2% (sphere vs EPSG:5070). The project is on Google Cloud's free trial (billing account with
  trial credit), not the no-billing sandbox; nothing is charged unless Al upgrades. Run with
  `--dataset my_parquet_dataset` to regenerate the pasteable SQL.
- Map: `web/src/mapDeck.ts` deck.gl overlay (holder dots at land centroids, money arcs), "Money arcs" box in
  the map legend, `arcs=1` in the URL. Node export adds `ax`/`ay`.
- Docs: `customer_brief.md` (placeholders for consortium, date, targets), `architecture.md`,
  `delivery_report.md` (template).
- Data changes to review: Merryspring now uses its TY2025 990; README PAD-US-missing figure corrected to 13
  holders, about 12,300 acres.
- Agent on BigQuery (2026-12-20): `CNM_BACKEND=bigquery` -> `src/cnm/agent/bq_store.py`, impersonating
  `cnm-agent-reader` (Data Viewer on the dataset, Job User on the project; `scripts/bq_reader_setup.sh`). No key
  file; refuses to start without `CNM_BQ_SERVICE_ACCOUNT`; SELECT-only guard; 1 GB bytes-billed cap. Tools' SQL
  now uses `GROUP BY` positions, `s.in_list()` for array params and `POLYGON_AREA`/`POLYGON_INFO` per dialect, plus
  tie-breakers in ORDER BY so output is deterministic. `load-bq` loads 11 tables + `awards` view, 30 checks.
  Offline: tools match DuckDB answer for answer. Live (2026-12-20/21): load-bq 30/30; setup script created
  `cnm-agent-reader`; `tests/test_agent_bigquery_live.py` 44/44 (oracle + tool tests + IAM write refusal + byte
  cap). Byte-cap test first used `COUNT(*)`, which BigQuery answers from metadata (0 bytes billed), so it never
  hit the cap; now reads a column (`scripts/bq_cap_probe.py` shows the server-side numbers). Token Creator took
  >10 min to propagate. Committed and pushed 2026-12-21 (b8771e3).
Eval fixes 2026-12-21: answer-only-from-tools instructions, federal window FY2008 to FY2026, get_partners totals and paging, q43, scorer negation fix; targeted rerun 20 of 20 (see evals/FAILURES.md). Committed 1d468cb, sources-table label a7fad2d; both pushed and deployed.
2026-12-22: `load-bq` geography check also requires zero empty geometries (`ST_ISEMPTY`); polygon summary states "1% or 0.5 acre" and the largest gap in acres. Live run 30/30 (ec8f5e8, 2d9fbf8, pushed).
Suggestion form live 2026-12-23 (00c8c3e, deployed); a test submission from the live site reached the response sheet. ($581M wording in presenting/ fixed to "since 2008" on 2026-12-21; scripts/federal_total_by_window.py has the split.)

## PAD-US spatial check (2026-12-24, branch `padus-overlay` from master, Maine only)
- `scripts/padus_overlay.py` measures each Maine Conserved Lands parcel's PAD-US 4.1 coverage (Fee, Easement,
  Other; EPSG:5070; overlaps unioned). Classes: covered >= 0.9, partly 0.1 to 0.9, missing < 0.1.
  Results: 11,571 covered, 390 partly, 888 missing; about 174,000 acres outside PAD-US in missing and partly
  covered parcels; 44 parcels conserved after 2021 are already in PAD-US; about 34,000 uncovered acres are on
  2021-or-earlier parcels. Write-up: `docs/padus-overlay.md`; README bullet in the data-sharing section.
- `scripts/check_padus_overlay.py` spot-checks against the live PAD-US service: 0 of 40 missing parcels
  have a protection record inside; 40 of 40 covered parcels do.
- Outputs (untracked): `outputs/me_padus_overlay.parquet`, `outputs/me_parcels_not_in_padus.gpkg` (1,278).
- On the map: `scripts/padus_overlay.py --web` writes `web/public/data/padus_gap.json` (tracked, 24 KB).
  Legend toggle `#gap-toggle` (state `showGap`) adds layers `fp-gap` (solid, missing) and `fp-gap-part`
  (dotted, partly covered) in `--gap` amber (#946b00 light, 4.3:1 on the page; #e8c037 dark). Popup line
  "PAD-US 4.1: ...", plus a measured paragraph in the Data sharing panel. The file is optional: the map
  works without it. Checked in the dev preview, light and dark, with no console errors.
- Touching parcels (`scripts/padus_touching.py`, reads the overlay gpkg): of 254 missing parcels at 0 m
  from PAD-US, 151 (57,786 ac) touch PAD-US land with the same holder (76 conserved before 2022), 10 are
  enclosed (contact share >= 0.5, other holder), 93 are plain neighbors. 193 have a small overlap, 61 an edge
  only. Same holder is a lower bound (181 of 592 neighbor records have no matched name). Output
  `outputs/me_padus_touching.gpkg`. Top same-holder orgs: Midcoast Conservancy 19, Greater Lovell Land Trust
  11, Maine Coast Heritage Trust 10, Coastal Rivers 10.
- The New England work stays parked on branch `new-england` (VT fd498bc, NH 759732c).
