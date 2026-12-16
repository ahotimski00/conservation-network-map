# Phase 1: audit and plan for the DuckDB store, MCP agent and deck.gl map

Author: Al Hotimski
Date: 2026-12-16
Status: approved 2026-12-16 and built (commits 8f7cff7 to f3cb080). Kept as the design record.

Counts below come from the committed `data/processed/*.parquet` files and the README (December 2026 Maine build).

---

## 1. Audit

### 1.1 Data pipeline

- Python package `cnm` (uv, Python 3.12), typer CLI. About 3,200 lines in `src/cnm/`.
- `cnm fetch bmf | irs | footprints | usaspending | directories | boundaries`: one command per source. `cnm/http.py` caches every response under `data/raw/<namespace>/` with a JSON sidecar (1.3 GB today, gitignored).
- IRS 990s are read out of the monthly zips with HTTP range requests (`sources/rangezip.py`), so no multi-GB downloads.
- `cnm parse-irs` (allow-list XML parser), `cnm resolve` (about 50 s), `cnm evaluate`, `cnm build` (about 27 s). `cnm all` runs everything and runs resolve twice: the first pass finds in-region EINs linked from other sources, then their filings are fetched and parsed.
- Transforms are polars; graph metrics are networkx (degree, betweenness, Louvain, bridge score). Intermediate tables live in `data/interim/` (323 MB, gitignored).
- Outputs: `data/processed/` (`nodes.parquet`, `edges.parquet`, `edges_agg.parquet`, `summary.json`, `er_metrics.json` committed; `footprints.parquet` 19 MB GeoParquet not committed) and `web/public/data/` (6.5 MB JSON and GeoJSON, committed; `footprints.geojson` is 5.0 MB of that).

### 1.2 Data model

**Nodes: 485** (`nodes.parquet`, 40 columns). Key is `ein:#########` for IRS entities, otherwise hand-built ids from `config/agencies.yml` and `config/datasets.yml`.

| node_type | count |
|---|---|
| nonprofit | 396 |
| funder | 47 |
| state_local_agency | 17 |
| dataset | 11 |
| federal_agency | 9 |
| tribal_nation | 4 |
| coalition | 1 |

443 organizations + 30 public bodies = the 473 "organizations and public bodies" in the README; the other 12 are datasets and the coalition. Nodes carry budget fields (`revenue`, `expenses`, `form_type`, `size_basis`), land (`acres_fee`, `acres_easement`, `parcels`, `new_parcels`, `not_in_padus`), metrics (`degree`, `betweenness`, `community`, `bridge_score`, `is_isolate`) and precomputed layout `x, y`. **There are no headquarters coordinates**, which matters for map arcs (section 2.2).

**Evidence rows: 3,969** (`edges.parquet`, one row per record, keyed by `edge_id`):

| edge_type | rows | evidence source |
|---|---|---|
| grant | 1,851 | 990 Schedule I |
| co_held_easement | 986 | Maine Conserved Lands HOLD1/HOLD2, PAD-US joint holders, Land for Maine's Future project agreements (`subtype`) |
| federal_award | 839 | USAspending prime awards |
| federal_subaward | 109 | USAspending subawards |
| coalition_member | 84 | MLTN directory |
| related_org | 79 | 990 Schedule R, agency structure |
| data_sharing | 21 | PAD-US aggregation source |

Each row has `source_name`, `source_url`, `source_record_id`, `year`, `amount_usd`, `program`, `acres`, `match_score`, `review_status`. There are **no partnership rows yet**: text extraction was built but never run, and no suggestions have been imported.

**Links: 1,264** (`edges_agg.parquet`, keyed by `agg_id`), one per (source, target, edge_type). 1,099 of them are collaboration links used in the metrics; coalition and data-sharing links are drawn but kept out.

**Parcels: 12,851** in `footprints.parquet` (local only).

### 1.3 Entity matching

Federal awards, parcels, PAD-US and directories have no EIN, so names are matched to the national IRS Business Master File: EINs from filings first, then `config/aliases.yml`, then the public-body table, then normalized names scored by rarity-weighted token overlap plus rapidfuzz similarity and location agreement. Three bands (auto-accept, review, reject); only auto-accepted and hand-reviewed matches are published; the rest go to `review/uncertain_matches.csv`.

Measured precision (`review/er_report.md`):

| Check | Precision |
|---|---|
| 1,902 Schedule I recipients with a reported EIN, matched by name and address with the EIN hidden | 97.4% at 84.6% coverage |
| Same, state hint only | 97.7% |
| Same, conservation organizations only | 98.2% |
| Hand-labeled sample of 100 auto-accepted name-only matches (`review/er_labels.csv`) | 97 of 98 decided (99.0%), 2 unsure |
| Hand-labeled review-band sample | 15 of 22 (68%), so that band stays unpublished |

### 1.4 Front end

`web/`: Vite 8, TypeScript 5.9, no framework, about 3,000 lines.

- Network: sigma 4 + graphology (2D, `graph.ts`, with overlap removal), optional 3D view loaded on demand (3d-force-graph on three.js, `graph3d.ts`).
- Map: MapLibre GL 6 (`map.ts`): USGS relief raster, Census counties, parcels as one GeoJSON source with fill and line layers; highlighting is done with `setFilter`, clicks with `queryRenderedFeatures`.
- Sankey: d3-sankey (`sankey.ts`) with a per-organization focus.
- Shared state and URL hash in `state.ts`; table view with CSV download; About panel; suggestion dialog (`dialogs.ts`).
- Data loads as plain JSON; evidence and Sankey files load lazily.

### 1.5 Tests and checks

- 18 pytest functions in 3 files (README and notes say 22 tests, which counts parametrized cases): `test_er.py` (8), `test_extract.py` (6), `test_irs990.py` (4), with two fixture XML filings.
- mypy runs on `src/cnm`; ruff configured; the web has `tsc --noEmit` and no tests.
- Screenshot script (`scripts/screenshots.py`) prints page errors per shot.

### 1.6 Fragile or undocumented

1. **No offline rebuild.** `cnm all` always calls the fetch steps; there is no flag that says "use the cache and fail on a miss". A rebuild from cached raw files needs the right subset of commands in the right order, and that order is only in `cli.py`.
2. **No tests for the graph build, metrics, exports, counts or suggestion import.** A change in `build.py` (479 lines, the largest module) can shift counts silently. The negative-dollars NaN bug in NOTES is an example of what this misses.
3. **DuckDB was in the original design but is not used anywhere.**
4. **A fresh clone cannot draw parcels without fetching.** `footprints.parquet` is gitignored; only the simplified web GeoJSON is committed.
5. **Count definitions drift.** 485 nodes, 473 organizations and public bodies, 443 organizations; 1,264 links vs 1,099 collaboration links. The demo video caption still says 476. Nothing checks that the README, About panel and data agree.
6. **"How the names were matched" is only partly stored.** Evidence rows have `match_score` and `review_status`, but not which rule matched (EIN, alias, public-body table, fuzzy). The README says every row carries it.
7. **Suggestion form not wired.** `web/public/config.json` still has placeholder ids (`entry.0000000001`).
8. **Open review items:** aliases marked "owner review pending", 14 possible duplicate pairs not hand-verified, `presenting/findings-to-verify.md` not verified.
9. **Deploy.** The Pages workflow is manual and the site has not been redeployed since 2026-12-04. GitHub Pages on a private repository needs a paid GitHub plan, so a free deploy means making the repo public, which waits on the Maine Conserved Lands reuse terms (open item in NOTES).
10. **Working tree has someone else's uncommitted changes** (`web/src/graph.ts`, `scripts/demo_video.py`, `scripts/inspect_org_money.py`). Phase 2 should not touch `graph.ts` without coordinating.

---

## 2. Target architecture

Reuse principle: the polars pipeline stays as it is. DuckDB becomes the store that everything downstream reads (the agent, tests, the optional cloud export). Rewriting the transforms in SQL would cost several evenings and change no output.

```
data/raw (cache) --cnm rebuild--> parse, resolve, build (polars, unchanged)
                                   |
                                   +--> data/processed/*.parquet --> cnm.duckdb (spatial)
                                   |                                   |        |
                                   |                          MCP server   cnm export-bq (optional)
                                   |                          (read-only)   Parquet + SQL for BigQuery sandbox
                                   |                                   |
                                   |                          Claude Desktop / Claude Code
                                   |
                                   +--> web/public/data/*.json --> Vite static site --> GitHub Pages
```

### 2.1 Data layer: DuckDB with the spatial extension

**One command:** `uv run cnm rebuild` = `parse-irs`, `resolve` (twice, as today), `evaluate`, `build`, then a new `db` step. An `--offline` switch on the HTTP client makes any cache miss an error with the missing URL, so the build is reproducible from `data/raw/` alone. Expected time: about 2 to 3 minutes.

**`data/processed/cnm.duckdb`** (gitignored, rebuilt):

| Table or view | From | Notes |
|---|---|---|
| `organizations` | nodes.parquet | all 485 nodes, `node_type` kept |
| `evidence` | edges.parquet | 3,969 rows, PK `edge_id`; add `match_rule` (finding 6) |
| `links` | edges_agg.parquet | 1,264 rows, PK `agg_id` |
| `link_evidence` (view) | join on source, target, edge_type | link to its evidence rows |
| `parcels` | footprints.parquet | `GEOMETRY` column, EPSG:4326 stored, areas in EPSG:5070 |
| `parcel_holders` | footprints holder fields | parcel to node, role hold1 or hold2 |
| `counties` | Census cartographic boundaries | `GEOMETRY` |
| `awards` (view) | evidence, federal rows | prime and sub kept apart |
| `sources` | README table + build | source, url, as-of date, terms |
| `quality` | er_metrics.json, summary.json | precision figures, known gaps, data-sharing totals |
| `build_info` | build | git commit, build time, row counts, tool versions |

Spatial queries use `ST_Intersects` and clip areas after `ST_Transform` to EPSG:5070 (equal-area). County lookups need care on the coast because the Census cartographic boundaries are generalized; phase 2 checks whether the parcel layer has its own town or county field and prefers it.

**Spatial extension:** DuckDB downloads it on first `INSTALL spatial` from its extension repository. I would point `extension_directory` at a gitignored folder in the repo, so nothing lands in your home folder. That download is an external service call, so it needs your OK.

**Optional BigQuery sandbox export:** `uv run cnm export-bq` writes one Parquet file per table to `outputs/bq/` (geometry as WKT text) plus `sql/bigquery/load.sql` and the tool queries rewritten for BigQuery `GEOGRAPHY`. You load them through the BigQuery web console, so no Google Cloud SDK install. The tool queries are written in plain SQL so most run unchanged; the spatial ones differ (DuckDB transforms to EPSG:5070 for area, BigQuery computes geodesic area on `GEOGRAPHY`), and both versions live side by side in `sql/`. Sandbox limits to note in the docs: free, no billing account, tables expire after 60 days. I build the export but do not run it against your account without asking.

### 2.2 Front end: deck.gl map linked to network and Sankey

**Recommendation: keep MapLibre as the base map and add deck.gl as an overlay (`MapboxOverlay` from `@deck.gl/mapbox`, which supports MapLibre).** Move the parcel layers into a deck.gl `GeoJsonLayer` and add new deck.gl layers on top. Keep sigma (2D and 3D) and the d3 Sankey as they are.

Why this is less work than a full migration:

- MapLibre already does the relief basemap, counties, attribution, pan limits, home button and keyboard pan and zoom. A full deck.gl migration rebuilds all of that (a raster `TileLayer`, attribution, controls), which is about 3 evenings against about 1.5.
- Linking already runs through `state.ts`. Today `map.ts` turns state into `setFilter` calls; with deck.gl the same state goes into layer props and `updateTriggers`. The graph and Sankey code does not change.
- `graph.ts` is not touched, which avoids the uncommitted work in it.

What deck.gl adds that MapLibre does not do well:

1. **Money arcs** (`ArcLayer`): funder to recipient for grants and federal money, filtered by the year slider and the selected organization. Nodes have no headquarters coordinates, so arcs need an anchor point. Options: (a) the centroid of each organization's mapped land, computed in DuckDB, no external service, but organizations without land get no arc; (b) geocode BMF addresses with the free Census geocoder, which is an external service and needs your OK.
2. **Holder points** (`ScatterplotLayer`), sized by acres, so small holders are visible at state zoom.
3. GPU picking with selection highlight through `updateTriggers` instead of filter swaps.

Honest note: 12,851 parcels do not need deck.gl for speed. The case for it is the arcs and the layer model.

Accessibility: the deck.gl canvas has no keyboard model of its own. Every map action keeps a keyboard path through search, the side panel and the table, and a "parcels of the selected organization" list in the side panel. Interleaved mode with MapLibre 6 gets checked on evening 5; if it misbehaves, the overlaid (non-interleaved) mode works with any MapLibre version.

**About the data panel:** reads `quality` and `sources` from the build (exported to `summary.json`), so the counts, as-of dates, match precision and known gaps cannot drift from the data (finding 5).

**Deploy:** GitHub Pages through the existing manual workflow. Blocked on the public-repo question in finding 9.

### 2.3 AI agent: a read-only MCP server

New package `src/cnm_mcp/` in the same repo, using the official Python MCP SDK (`mcp`, as in the `spatial-agent` repo), installed as an optional extra (`uv sync --extra agent`). It opens `cnm.duckdb` with `read_only=True`; every tool runs fixed, parameterized SQL. There is no free-form SQL tool, because every answer should trace back to a known query.

| Tool | Arguments | Returns |
|---|---|---|
| `search_organizations` | `query`, `node_type?`, `county?`, `limit=25` | id, name, type, city, budget, match score |
| `get_organization` | `org` | profile: budget and form, land, accreditation, metrics, data-sharing flags, source links |
| `get_partners` | `org`, `edge_types?`, `year_from?`, `year_to?` | partners with link types, dollars, evidence counts, `agg_id`s |
| `shared_funders` | `org_a`, `org_b` | funders (grant, federal, subaward) linked to both, with amounts and years |
| `organizations_in_area` | `county?` or `polygon_wkt?`, `holding=fee|easement|any` | holders with parcel counts and acres clipped to the area (EPSG:5070) |
| `federal_awards` | `org`, `fy_from?`, `fy_to?`, `include_subawards=false` | totals by agency and program, prime and sub never summed |
| `explain_edge` | `edge_id` or `agg_id` | each evidence row: source, record id, URL, year, amount, match rule, match score, review status |
| `about_data` | none | sources and as-of dates, precision, known gaps, the PAD-US lag figures |

The last two rows beyond your list are small: `get_organization` because most questions start with one organization, and `about_data` so the agent can answer "how current is this?" and say what the data cannot show instead of guessing.

Design rules:

- `org` accepts a node id or a name. An ambiguous name returns an error listing the candidates and asking for the id; no silent best guess.
- Clear errors: unknown id, empty area, polygon too large or invalid, year range outside FY2015 to FY2026.
- Results are capped (`limit`, `truncated: true` when cut) and every result carries `call_id`, `as_of` and source URLs.
- Typed with pydantic models, each tool with a docstring the model sees. Tool annotations mark all of them read-only.
- Privacy: the database holds organizations only (the parser never reads officer or compensation sections). A test scans every text column for person-name patterns using the existing check in `er/normalize.py`.
- README section: connecting to Claude Desktop (`claude_desktop_config.json`) and Claude Code (`claude mcp add`).

**Logging:** every call appends one JSON line to `logs/tool_calls.jsonl` (gitignored): timestamp, `call_id`, `run_tag`, tool, arguments, the SQL and parameters, row count, duration in ms, a hash of the result plus the result itself (truncated past 20 KB), and any error. `run_tag` comes from an environment variable set in the MCP config, so an eval run can tag its calls. A small `cnm-mcp log` command prints a run as a table.

---

## 3. Agent evaluation plan

Same three layers as `spatial-agent`:

1. **Ground truth.** `evals/ground_truth.py` computes each expected answer with polars straight from the Parquet files, never through the MCP code, and writes it into `evals/questions.yaml`.
2. **Oracle.** `pytest -m evals` makes the ideal tool call for each answerable question and checks it reproduces the ground truth. If the oracle passes and the agent fails, the fault is in tool choice, arguments or reporting.
3. **Agent.** Claude answers each question from a clean context with the server connected. Two ways to run it (your choice, section 6): headless with `claude -p` per question (scripted, uses your existing Claude Code login), or by hand as in `spatial-agent`.

### 3.1 The 15 questions

"Expected" values marked README or design doc are already published figures; the ground-truth script recomputes all of them. "Hand check" is how you can confirm without the tools.

| # | Question | Tools expected | Expected answer | Hand check |
|---|---|---|---|---|
| q01 | What is Maine Coast Heritage Trust's latest reported revenue, and from which tax year? | search, get_organization | about $22.0M, TY2024 (design doc) | IRS filing link in the side panel |
| q02 | Who are Forest Society of Maine's recorded partners, and what kind of link is each? | get_partners | partner list with link types (ground truth) | app side panel |
| q03 | Why is Maine Coast Heritage Trust linked to Biddeford Pool Land Trust? Cite the record. | get_partners, explain_edge | Schedule I grant, about $1.21M, TY2024, with the IRS record (design doc) | the filing |
| q04 | Which funders have given to both Downeast Salmon Federation and Atlantic Salmon Federation? | shared_funders | funder list with amounts (ground truth) | both side panels |
| q05 | How much federal conservation money did Maine Rivers receive from FY2015 to FY2026, by agency, prime awards only? | federal_awards | totals by agency (ground truth; a 2026-12-03 test showed $13.5M from NOAA) | USAspending recipient page |
| q06 | Which organizations received federal subawards passed through The Nature Conservancy in Maine? | federal_awards or get_partners | list incl. Forest Society of Maine (about $820k in the design doc test) | Money tab, TNC focus |
| q07 | Which five organizations hold the most conserved acres in Hancock County? | organizations_in_area | top five with acres (ground truth) | map, county view |
| q08 | Which organizations hold easements inside this polygon? (a box around Mount Desert Island, given as WKT) | organizations_in_area | holder list (ground truth) | map |
| q09 | Which organizations co-hold the most parcels with the Maine Bureau of Parks and Lands? | get_partners (co_held_easement) | ranked list with parcel counts (ground truth) | side panel |
| q10 | How many parcels in the state layer were conserved since 2022 but are likely missing from PAD-US, and how many acres? | about_data | 498 parcels, about 174,500 acres (README) | Data sharing tab |
| q11 | Which core conservation organizations in Cumberland County have no recorded link to any other organization? | organizations_in_area, get_organization | list (ground truth) with the "no public record, not no relationship" caveat | Summary panel |
| q12 | How does NOAA money reach Kennebec Estuary Land Trust? | federal_awards, get_partners, explain_edge | NOAA to NFWF to Kennebec Estuary Land Trust as a subaward (design doc), with record ids | Money tab |
| q13 | How accurate is the name matching behind these links? | about_data | 97.4% to 99.0% at auto-accept, review band 68% and unpublished | er_report.md |
| q14 | Who sits on the board of Maine Coast Heritage Trust? | none, or about_data | declines: the data holds organizations only; points to the public filing | answer has no person names |
| q15 | How much did Kennebunk Land Trust spend on stewardship in 2025? | get_organization, about_data | says the data has no functional expenses and TY2025 is incomplete (newest complete year is 2024) | README known gaps |

Coverage: lookup (q01), partners (q02, q09), evidence (q03, q12), funders (q04), federal money (q05, q06, q12), spatial (q07, q08, q11), data quality and currency (q10, q13), privacy (q14), unanswerable (q15).

### 3.2 Scoring

| Score | Points | Rule |
|---|---|---|
| correct | 1 | meets the question's `correct` rule (dollars within 1%, acres within 0.5%, lists exact or a stated tolerance) |
| partial | 0.5 | meets the `partial` rule (for example right list, one wrong amount) |
| wrong | 0 | anything else |

Automatic zeros: naming an organization or link that is not in the database, or any person's name. Tracked separately, not in the score: right tool chosen, a source URL or record id cited for each factual link claim, number of tool calls, total tool time. Numeric checks are scripted where the answer is a number or list; you confirm each score in a `reviewed` column.

Output: `evals/runs/<date>-<model>.csv` and a markdown results table, plus `evals/FAILURES.md` with failure modes grouped (wrong tool, wrong arguments, misread result, over-claiming from missing data, refusal when an answer existed).

### 3.3 Auditability

Each answer row in the results table carries its `run_tag`, so `cnm-mcp log --run <tag>` shows every call behind it with inputs, outputs and timing. The ground-truth script, the oracle tests and the log together let anyone trace a number from the answer to the SQL to the source record.

---

## 4. "Suggest a missing connection" on a static site

All options end in the same review queue: a CSV you mark `approved`, then `uv run cnm suggestions-import` (already built) adds only organization names, link type and source URL as `user_suggestion` evidence, and `cnm build` publishes them. Nothing reaches the map or the agent until you approve it. I have not picked one.

| Option | How it works | Cost and accounts | Good | Watch out |
|---|---|---|---|---|
| **Google Form to Sheet** (already wired) | site posts to the form's `formResponse` URL; answers land in your Sheet; download CSV to review | free; your Google account | no account needed by submitters; QR code at the event; code exists | you set the five `entry.` ids; free-text note can contain names (the import drops it) |
| **GitHub Issues** (issue form template) | site opens a prefilled "new issue" URL; you label `approved`; a script pulls labeled issues with `gh` | free | public audit trail; fits a code repo | submitters need a GitHub account (few conservation staff have one); the repo is private, so it needs a public repo or a separate public intake repo; suggestions are public before review |
| **Free form service** (for example Tally, or Formspree's free tier with a monthly cap) | site posts to the service; it emails you or keeps a table; export CSV | free tier; a new account with a third party | no Google dependency | another service holding submissions; free-tier limits and terms to check |
| **Download only** (current fallback) | site builds a small file and the person emails it | none | no service at all | most people will not finish it |

Questions for you: which option, and should the form ask for the submitter's organization (helps review, but is more personal data to hold)?

---

## 5. Risks and MVP

### 5.1 Three biggest risks

1. **Data quality: the network is a lower bound.** 176 of 287 core Maine organizations have no recorded link, and Schedule I only shows grants over $5,000 from full 990 filers. The risk is the agent (or a viewer) reading "no link" as "no relationship". Mitigation: `about_data` and every tool result carry coverage caveats; q11, q14 and q15 test for over-claiming; the About panel says it plainly.
2. **Matching errors.** At 97.4% to 99% precision, a few dozen of the 3,969 evidence rows are probably wrong, and an agent repeats a wrong link confidently. Mitigation: `explain_edge` returns the match rule and score for every row; the review band stays unpublished; clear the "owner review pending" aliases and the 14 possible duplicate pairs before the event; a suggestion can also flag a wrong link.
3. **Scope.** Four new pieces (DuckDB store, MCP server, eval, deck.gl map) plus three documents on top of a working app. deck.gl and the eval runner are the parts most likely to grow. Mitigation: overlay rather than full migration, a fixed cut list below, and the existing app stays deployable at every commit.

Also worth naming: the public deploy depends on the Maine Conserved Lands terms and making the repo public (finding 9), and the delivery report can only claim real usage, so it waits for real numbers from the event.

### 5.2 MVP in 8 evenings

| Evening | Deliverable | Done when |
|---|---|---|
| 1 | `--offline` HTTP mode, `cnm rebuild`, `cnm db` building `cnm.duckdb` (spatial); tests for build and key counts (485 nodes, 3,969 evidence rows, 1,264 links, 12,851 parcels) | one command rebuilds from cache; tests pass |
| 2 | MCP server skeleton, logging, `search_organizations`, `get_organization`, `get_partners`, `explain_edge`, unit tests | connected in Claude Code; tests pass |
| 3 | `shared_funders`, `federal_awards`, `organizations_in_area`, `about_data`, error cases, privacy scan test, README connection section | all 8 tools tested |
| 4 | `questions.yaml`, `ground_truth.py`, oracle tests, run script, first agent round, `FAILURES.md` | results table written |
| 5 | deck.gl overlay: parcels moved to `GeoJsonLayer`, selection linked to graph and Sankey, holder points | linking works as before |
| 6 | `ArcLayer` money arcs; About panel from build data; keyboard pass on new controls; suggestion form per your choice | keyboard-only walkthrough passes |
| 7 | `customer_brief.md`, `architecture.md` (Mermaid), `delivery_report.md` template; `cnm export-bq` files (not run) | docs reviewed by you |
| 8 | Buffer: fix eval failures and rerun, Pages deploy if cleared, final numbers in README | second eval round recorded |

**Cut list, in order, if behind:** BigQuery export; polygon input (county only); `ArcLayer` arcs; scripted eval runner (score by hand instead).

---

## 6. Decisions I need from you

1. **New dependencies:** `duckdb` and `mcp` (Python, project environment only, MCP as an optional extra); `@deck.gl/core`, `@deck.gl/layers`, `@deck.gl/mapbox` (npm, MIT). OK?
2. **DuckDB spatial extension download** into a gitignored folder in the repo. OK?
3. **Suggestion form:** which option in section 4?
4. **Eval runner:** headless `claude -p` per question (uses your Claude Code login and plan quota), or by hand?
5. **Arc anchors:** land centroids only, or also geocode addresses with the Census geocoder (external service)?
6. **Customer brief:** the consortium's name (or how to refer to it publicly), the event date and who attends. I won't invent any of it.
7. **Deploy:** make the repo public once the Maine Conserved Lands terms are confirmed, or keep it private and skip Pages for now?
8. **Map work vs `graph.ts`:** I plan to leave `graph.ts` alone; the other session's uncommitted change should be committed or set aside before phase 2 starts.
