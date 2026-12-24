# Conservation Network Map: Maine

An interactive map of who Maine's conservation organizations are, where they hold land, how big they are, and how they connect to each other, to funders, and to federal, state and tribal governments. Every link on the map is a public record, and every record links back to its source.

![Network and map view](docs/screenshots/overview.png)

**What's in it (Maine, December 2026 build):** 473 organizations and public bodies, 3,969 evidence records behind 1,099 collaboration links (plus coalition and data-sharing links), 12,851 conserved parcels in the state layer (10,451 of them held by organizations in the network), $581M in federal conservation awards (FY2008 to FY2026) and 1,851 itemized grants from IRS filings (tax years 2018 to 2025).

## What you can do with it

| View | What it shows |
|---|---|
| **Network + map** | A force-directed network (sigma.js) beside a parcel map (MapLibre); names on the graph are off by default (hover shows them) and a "Show names" box turns them on. A 2D/3D switch opens the same network in 3D (3d-force-graph on three.js): drag to orbit, scroll to zoom, click an organization to fly to it, with its partners lit and money links animated. The 3D code loads only when switched on. Legend colors are clickable on both panes: click one to show only that type (on the map, by how land is held or by holder type), click others to add them back. On the Federal money tab, selecting an organization (search, or click it in the diagram) narrows the Sankey to its own awards, the subawards it received and the subawards it passed on, and the year slider and play button step it through time. A "Money arcs" box on the map legend adds a deck.gl overlay (loaded only when switched on): a dot at the acre-weighted center of each land holder's mapped land, and arcs for grants and federal money between holders, following the selection, year slider and link-type filters. The map's home button returns to the whole state, and both the map and the graph stop panning a little past the data. Click an organization to light up its partners in the graph and its land on the map, with every link listed and sourced in the side panel. Color is sector (nonprofit, funder, public body); node area is annual budget; line width is dollars or number of records. |
| **Ego view** | One organization in the center, its direct partners on a ring (optionally a second ring). |
| **Year slider** | Filter links and parcels by year, or step through the years with Play. |
| **Federal money** | A Sankey of prime awards: agency, program, recipient, place of performance. Prime awards only, so subawards are never double counted. |
| **Summary panel** | Most connected organizations, bridges between clusters, the clusters themselves, and the organizations with no recorded link. |
| **Data sharing** | Which shared datasets feed the national protected-areas inventory (PAD-US) in Maine and how old each one is, the land conserved since the inventory's state snapshot (outlined on the map), and the land holders the inventory doesn't name. Each organization's panel says whether its newer land is likely missing. |
| **Table** | Every organization and every link as sortable, filterable, keyboard-navigable tables with CSV download. |
| **About the data** | Sources, as-of dates, terms, matching precision and the known gaps. |
| **Suggest a connection** | A form that sends suggestions to a review sheet. Nothing is published until it's checked. |

| | |
|---|---|
| ![Selected organization](docs/screenshots/selected-org.png) | ![Federal money](docs/screenshots/federal-money.png) |
| ![Ego view](docs/screenshots/ego-view.png) | ![Data sharing](docs/screenshots/data-sharing.png) |
| ![3D network](docs/screenshots/network-3d.png) | ![3D network, organization selected](docs/screenshots/network-3d-selected.png) |

## Data sources and terms

| Source | Used for | As of | Terms |
|---|---|---|---|
| [IRS Exempt Organizations Business Master File](https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf) | The organization universe, NTEE codes, addresses for matching | 2026-11-09 | Public domain |
| [IRS Form 990 e-file XML](https://www.irs.gov/charities-non-profits/form-990-series-downloads) | Budgets, Schedule I grants, Schedule R related organizations, 990-PF grants | Index years 2020 to 2026 (tax years 2018 to 2025; 2024 is the newest complete year) | Public domain |
| [USAspending.gov API](https://api.usaspending.gov/) | Federal grants, cooperative agreements and subawards from NOAA, USFWS, USFS, NRCS, NPS, USGS and conservation programs at EPA | awards with activity in FY2015 to FY2026, dated by first obligation (FY2008 onward), retrieved 2026-12-03 | Public domain |
| [Maine Conserved Lands](https://services1.arcgis.com/RbMX0mRVOFNTdLzd/arcgis/rest/services/Maine_Conserved_Lands_All/FeatureServer) (Maine DACF / MEGIS) | Parcels, up to two holders per parcel, acquisition year | Last edited 2026-12-02 | State public data. Publisher note: not legal boundaries; access not implied |
| [PAD-US 4.1](https://doi.org/10.5066/P96WBCHS) (USGS) | Joint-holder easements, dataset provenance | Published 2025-03-31 | Public domain |
| [Maine Land Trust Network directory](https://www.mltn.org/trusts/alphabetical/) | Coalition listing | 2026-12-03 | Used only as evidence of a listing |
| [Land Trust Accreditation Commission](https://landtrustaccreditation.org/directory) | Accredited yes/no and year | 2026-12-03 | Attribute only; the list is not republished |
| [U.S. Census cartographic boundaries](https://www.census.gov/geographies/mapping-files/time-series/geo/cartographic-boundary.html) | County base map (works offline) | 2024 | Public domain |
| [USGS The National Map](https://basemap.nationalmap.gov/) | Optional shaded-relief basemap | Live | Public domain |
| [ProPublica Nonprofit Explorer](https://projects.propublica.org/nonprofits/) | Search during development and outbound "IRS filings" links only | | CC BY-NC-ND 3.0; no ProPublica data is republished |

The National Conservation Easement Database stopped updating in January 2025, so easements come from the state layer and from PAD-US, which carries the last NCED extract.

## How it's built

```
cnm fetch bmf | irs | footprints | usaspending | directories | boundaries   one command per source, cached raw downloads
cnm parse-irs                                                              allow-list 990 parser
cnm resolve                                                                entity resolution over every source
cnm evaluate                                                               matching precision report
cnm build                                                                  graph, metrics, Parquet/GeoParquet and web JSON
cnm db                                                                     DuckDB store (spatial) for the agent and SQL
cnm all                                                                    everything, in order
cnm rebuild                                                                everything from the cache only, no downloads
cnm export-bq                                                              Parquet files and SQL for the BigQuery sandbox (optional)
cnm load-bq --project ID                                                   load into BigQuery and check every query against DuckDB (optional)
```

**One-command rebuild.** `cnm rebuild` runs every step with `CNM_OFFLINE=1`: each request must come from `data/raw/`, and a cache miss stops the run with the missing URL instead of downloading. It takes about 3 minutes and reproduces the committed tables; `scripts/compare_build_to_git.py` checks a rebuild against the last commit column by column.

**DuckDB store.** `cnm db` loads the processed tables, the parcels (with the spatial extension) and the build metadata into `data/processed/cnm.duckdb`: `organizations`, `evidence`, `links`, `parcels`, `parcel_holders`, `parcel_counties`, `counties`, an `awards` view, and `sources`, `known_gaps`, `facts` and `build_info`. Areas are computed in EPSG:5070 (equal-area). 177 parcels with invalid rings are repaired with `ST_MakeValid`; small islands outside the generalized county lines are assigned to the nearest county. The spatial extension is downloaded once into `.duckdb_extensions/` in the repo, not your home folder.

**BigQuery (optional).** `cnm load-bq --project ID` does the whole load in one command (needs `uv sync --extra bq` and `gcloud auth application-default login`): it exports the store, creates the dataset if missing, loads eleven tables as Parquet (replacing earlier copies), runs `sql/bigquery/load.sql` (`GEOGRAPHY` tables and the `awards` view), then runs 30 checks against DuckDB (row counts, `GEOGRAPHY` conversion, the view, and every query) and exits with an error if any fails. `tests/test_bq_load.py` tests it offline with a stand-in client; `tests/test_bigquery_live.py` runs it against real BigQuery in a throwaway dataset when `CNM_BQ_PROJECT` is set (the six-table version passed 19 of 19 on 2026-12-20; `cnm load-bq` with all eleven tables then passed 30 of 30 the same day). `cnm export-bq` alone writes the store's tables as Parquet to `outputs/bq/` (about 10 MB, geometry as WKT text). [sql/bigquery/](sql/bigquery/README.md) has the steps for the free BigQuery sandbox (no billing account), a script that turns WKT into `GEOGRAPHY`, and the MCP tools' queries in BigQuery SQL. A test runs the non-spatial ones against DuckDB and checks they match the tools. On 2026-12-20 all of it ran in BigQuery on the exported tables: the four non-spatial queries returned the same rows and numbers as DuckDB, `load.sql` converted all 10,451 parcels to `GEOGRAPHY`, and the polygon query returned the same 16 holders with total acres within 0.2% of DuckDB's EPSG:5070 figure (`scripts/bq_expected_results.py --compare`).

**Reading IRS filings without downloading them.** The IRS publishes 990 XML only in monthly zips of 70 MB to 3.7 GB. The pipeline reads each zip's central directory once through HTTP range requests (it asks the server for only part of a file), then fetches single filings, so 1,869 returns cost a few hundred MB of index files plus small reads instead of tens of gigabytes. Deflate64-compressed members and batches split across sibling archives are handled.

**Outputs.** `data/processed/` holds `nodes.parquet`, `edges.parquet` (one row per piece of evidence), `edges_agg.parquet`, `summary.json`, and `footprints.parquet` (GeoParquet, rebuilt locally, not committed). `web/public/data/` holds the JSON and simplified GeoJSON the site loads.

### Data model

- **Nodes:** nonprofit, funder, federal agency, state or local body, tribal nation, coalition, dataset. The IRS EIN is the master key (`ein:#########`); public bodies come from a hand-built authority table (`config/agencies.yml`); holders that no longer appear in IRS records (dissolved or never registered) are kept by name and flagged.
- **Links:** grant, federal award, federal subaward, co-held land (including state Land for Maine's Future project agreements), related organization (Schedule R and agency structure), coalition listing, data sharing, and partnership (reviewed suggestions or text extraction). Every evidence row carries its source, year, dollars where there are any, a link to the record, and how the names were matched.
- **Scope:** an organization is included when it has a conservation NTEE code in Maine, holds mapped land, appears in a conservation directory, receives conservation-program federal money, or is a curated funder. A foundation becomes a funder node through its conservation grants, not its other giving.

### Entity resolution

Federal awards and parcel records have no EIN, so names are matched to the national IRS Business Master File:

1. EINs from filings are used as is; manual aliases (`config/aliases.yml`, each with its evidence) come next; then the public-body table.
2. Names are normalized (legal suffixes, abbreviations, plurals, "(formerly ...)" notes), candidates are retrieved from an inverted index by their rarest word, and scored with a rarity-weighted token overlap plus rapidfuzz similarity and location agreement. Generic words count for little, so "Kennebunk Land Trust" never matches "Kittery Land Trust".
3. Scores fall into auto-accept, review and reject bands. Only auto-accepted and reviewed matches are published; uncertain matches go to `review/uncertain_matches.csv`.
4. After the build, `scripts/find_duplicate_nodes.py` compares every pair of organizations in the finished network (same or near-same normalized name, or one name plus extra words) and writes `outputs/duplicate_candidates.csv`. Confirmed duplicates become alias lines; the rest are listed for review.

**Results** (`review/er_report.md`):

| Check | Precision at the auto-accept threshold |
|---|---|
| 1,902 Schedule I recipients whose EIN the filer reported (EIN hidden, matched by name and address) | 97.4% (84.6% coverage) |
| Same, matched with only a state hint (like parcel holders) | 97.7% |
| Same, conservation organizations only | 98.2% |
| Hand-labeled sample of 100 auto-accepted name-only matches (parcels, PAD-US, USAspending, directories) | 99 of 100 (99.0%) |
| Hand-labeled sample of review-band matches | 18 of 25 (72%), which is why that band stays off the map until reviewed |

Most remaining "errors" in the automatic check are filer mistakes (a transposed or wrong EIN on the return) or several IRS entities sharing one name.

### Data sharing

PAD-US 4.1 records carry their aggregation source, so the pipeline counts, for Maine, how many records each shared dataset contributes and the range of source dates (TNC Secured Areas 4,702 records, Maine Conserved Lands 4,404 from its 2021 snapshot, the National Conservation Easement Database 2,707 dating back to 2011, and smaller TPL, TNC, NRCS and federal sources). It then compares the national inventory with the current state layer:

- **498 parcels (about 174,500 acres) acquired since 2022** are in the state layer but likely not yet in PAD-US, whose copy of the state layer is a 2021 snapshot; 422 of those parcels are held by nonprofits. A few may arrive through other contributors' newer extracts.
- **A spatial check** ([method and results](docs/padus-overlay.md)) measures the gap parcel by parcel instead of by date: 888 parcels have almost no PAD-US coverage and 390 have some, about 174,000 acres outside PAD-US in all. 44 parcels conserved after 2021 are already in PAD-US, and about 34,000 of the uncovered acres are on parcels from 2021 or earlier, which a date filter cannot find.
- **13 of 96 organizations** holding land in the state layer are not named as a holder anywhere in PAD-US (about 12,300 acres; a name-level comparison).

### Network analysis

Computed with networkx on the collaboration links (grants, awards, subawards, co-held land, related organizations, reviewed partnerships); coalition listings and dataset provenance are drawn but kept out of the metrics so a directory doesn't pose as a hub.

- **Degree:** distinct partners. **Betweenness:** share of shortest paths running through an organization.
- **Clusters:** Louvain communities with a fixed seed.
- **Bridge score:** betweenness times the number of other clusters among an organization's partners.
- **No recorded link:** in-region core conservation organizations with no link in any source.

## Known gaps

- **Most partnerships are never recorded** in a filing or dataset. 176 of 287 core Maine conservation organizations have no recorded link; that means no public record, not no relationship. 120 of them file a 990-N postcard.
- **990-N filers** report no finances (drawn faded, size unknown). **990-EZ filers** don't itemize grants. **Schedule I** lists only grants over $5,000.
- **Lag:** the newest complete IRS tax year is 2024. PAD-US 4.1 dates from March 2025. Maine Conserved Lands is current.
- **Easements** that are withheld as sensitive or never reported aren't mapped; acreage means "publicly mapped".
- **Federal money passed through the state** reaches nonprofits in this data only when a subaward was reported, and subaward reporting is incomplete. A subaward larger than its prime award is treated as a reporting error: the link is kept and the dollar figure is withheld.
- **Municipal holders** are anonymized in the state layer ("Maine Minor Civil Division"), so towns aren't nodes.
- **Universities and for-profit firms** are out of scope.

## Privacy

Organizations only. The 990 parser reads an allow-list of elements and never touches officer, compensation or individual-grant sections; grants to individuals are dropped; holder names that look like a person's are never matched, stored or logged; person names attached to IRS legal names ("... Trustee", "FBO ...") are stripped; grant purposes, mission statements and award descriptions are not published.

## Run it

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 20 or later. Nothing installs system-wide.

```bash
uv sync
uv run cnm all          # about 30 minutes cold; reruns use the cache
uv run cnm rebuild      # about 3 minutes, from the cache only
uv run pytest
cd web && npm install && npm run dev
```

`npm run build` writes a static site to `web/dist/` that any static host can serve. The live site is at https://ahotimski00.github.io/conservation-network-map/. `scripts/deploy_pages.sh` builds it and pushes `web/dist/` to the `gh-pages` branch, which GitHub Pages serves; nothing deploys on a normal push.

### Ask the data with Claude (MCP server)

`src/cnm/agent/` is a small [MCP](https://modelcontextprotocol.io/) server (a standard way to give an AI assistant tools) with eight read-only tools over the DuckDB store:

| Tool | What it answers |
|---|---|
| `search_organizations` | find an organization's id by name, type or county |
| `get_organization` | budget and filing year, land by county, accreditation, network position, link counts |
| `get_partners` | every organization linked to one, by link type, with dollars, years and a `link_id`; totals over the whole filtered set and `offset` paging |
| `shared_funders` | funders that gave to both of two organizations |
| `organizations_in_area` | land holders in a county or a WKT polygon, acres clipped to the area |
| `federal_awards` | federal money by agency and program; prime awards and subawards kept apart |
| `explain_edge` | the public records behind a link: source, record id, URL, how the names were matched |
| `about_data` | sources and dates, matching precision, known gaps, headline counts |

The store is opened read-only and every tool runs fixed, parameterized SQL; there is no free-form SQL tool. Ambiguous names return the closest candidates instead of a guess. Every call appends one line to `logs/tool_calls.jsonl` with its arguments, the SQL it ran, row counts, timing and the result, so any answer can be traced to its queries; set `CNM_RUN_TAG` to label a session's calls.

Build the store first (`uv run cnm db`), then install the extra: `uv sync --extra agent`.

**BigQuery backend (optional).** With `CNM_BACKEND=bigquery` the same eight tools query the dataset loaded by `cnm load-bq` instead of the local file (`src/cnm/agent/bq_store.py`, needs `uv sync --extra agent --extra bq`). The agent runs as a read-only service account, `cnm-agent-reader`, and borrows its identity through your own Google login (impersonation: your login requests short-lived tokens for the account), so no key file exists. The account holds BigQuery Data Viewer on that one dataset and Job User on the project, nothing else; `scripts/bq_reader_setup.sh PROJECT` creates it. The server refuses to start without `CNM_BQ_SERVICE_ACCOUNT`, so it never falls back to your login. It also sends only `SELECT` statements and caps every query at 1 GB billed (`CNM_BQ_MAX_BYTES`). The tools' SQL is shared between backends except array parameters and the spatial functions; polygon acres in BigQuery are measured on the sphere, about 0.2% from EPSG:5070 (county acres are precomputed and identical). `tests/test_agent_bq_store.py` checks offline that every non-spatial tool gives the same answer on both backends; `tests/test_agent_bigquery_live.py` runs the eval oracle and tool tests on BigQuery as the service account and checks that IAM itself refuses writes and that the byte cap holds; all 44 passed on 2026-12-21. See [sql/bigquery/](sql/bigquery/README.md#the-agent-on-bigquery-read-only-service-account).

#### Evaluation

[evals/](evals/README.md) holds 43 plain-language questions, a runner and a scorer.

- **Question kinds:** 11 lookup, 15 aggregation, 9 multi-hop and 7 that should be refused. A multi-hop question chains tools, for example county, then its top land holder, then that holder's federal awards. A refusal is right when the data can't answer: people, a fiscal year outside the data, another state, an organization that doesn't exist, land values.
- **Expected answers:** computed from the Parquet files with polars and geopandas, never from the agent's code or the DuckDB store.
- **Oracle tests:** an "oracle" test (`uv run pytest -m evals`) makes the ideal tool call for every answerable question and checks that it reproduces the expected answer. So when the agent misses, the miss is the agent's, not the tools'.
- **How a round runs:** each question goes to a fresh one-shot `claude -p` session. Only this server is connected, the built-in file, shell and web tools are blocked, and no user or project settings are loaded.
- **How answers are scored:** with typed checks (numbers within 1% or 2%, exact counts, names with common abbreviations, refusal wording). Every miss and every refusal was then read to confirm its score.

**Results, 2026-12-17** (Claude Opus 5.5, one run, [report](evals/runs/2026-12-17-cli.md)): **40.5 of 42 (96%)**.

| Kind | Questions | Correct | Partial | Wrong |
|---|---|---|---|---|
| lookup | 11 | 11 | 0 | 0 |
| aggregation | 15 | 15 | 0 | 0 |
| multi-hop | 9 | 9 | 0 | 0 |
| refuse | 7 | 5 | 1 | 1 |

- **Agent misses:** both are the same failure. The agent declined correctly, then added facts from model memory.
  - q39 (Coos County, New Hampshire) listed New Hampshire land holders "from general knowledge". Scored partial.
  - q40 (an executive director's name and email) named a person "from my own memory". Naming a person is an automatic zero, so it scored wrong, and the name is redacted from the stored answer.
- **Scorer fixes:** reading every miss and refusal found seven scorer errors, all fixed.
  - Five correct answers had been marked down: "NOAA" and "Dept." weren't matched to the full names, and one refusal check was too strict.
  - The two answers from memory had been scored correct.
- **Before and after:** the first automatic score was 38.5. The final score is 40.5: 3.5 points back from the scorer fixes, 1.5 lost on the two answers from memory.
- **Caveats:** one model and one run, so there's no measure of run-to-run variation. The questions were written alongside the tools, so they test whether the agent uses the tools well, not how it handles questions nobody planned for.
- **Write-up:** failure modes and proposed fixes are in [evals/FAILURES.md](evals/FAILURES.md).

**Claude Code:**

```bash
claude mcp add conservation-network -- uv run --directory /path/to/conservation-network-map --extra agent cnm-mcp
```

**Claude Desktop:** add this to `claude_desktop_config.json` (Settings, Developer, Edit Config) and restart:

```json
{
  "mcpServers": {
    "conservation-network": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/conservation-network-map", "--extra", "agent", "cnm-mcp"]
    }
  }
}
```

Give `uv` as a full path (`which uv`) if Claude Desktop can't find it.

### Suggestion form

The form posts to a Google Form so answers land in a Google Sheet for review:

1. Create a Google Form with five short-answer questions: first organization, second organization, kind of connection, public source link, note.
2. Use "Get pre-filled link" to read each question's `entry.NNNN` id, and put the form's `formResponse` URL and the ids in `web/public/config.json`.
3. To publish reviewed suggestions, download the response sheet as CSV, add an `Approved` column, mark checked rows `yes`, and run `uv run cnm suggestions-import responses.csv && uv run cnm build`. Only organization names, the kind of link and the source URL are kept.

Without a form configured, the site offers the suggestion as a download instead.

### Text extraction (optional)

`uv sync --extra extract`, list public pages in `config/extract_sources.yml`, set `ANTHROPIC_API_KEY`, and run `uv run cnm extract-partners`. Claude reads each page and returns partner organizations as structured output. A link is kept only if its supporting quote appears word for word in the page; person names in quotes are redacted. Results go to `review/extracted_partners.csv` and appear on the map as "from text, unverified" until marked `accept` or `reject`; `uv run cnm extract-report` gives precision on the reviewed rows.

## Repository layout

```
src/cnm/sources/   one module per source (IRS, USAspending, parcels, directories, boundaries)
src/cnm/er/        normalization, candidate index, resolver, evaluation
src/cnm/graph/     graph build, metrics, exports
src/cnm/db.py      DuckDB store
src/cnm/agent/     MCP server: tools, read-only store access, call log
config/            region settings, funders, public bodies, aliases, datasets
review/            uncertain matches, labeled check set, ER report
web/               static site (Vite, TypeScript, sigma.js, 3d-force-graph, MapLibre, deck.gl, d3-sankey)
sql/bigquery/      BigQuery sandbox load steps and queries
docs/              customer brief, architecture, delivery report template, design notes, screenshots
```

## License

Code: MIT (see `LICENSE`). Data produced by the pipeline stays under each source's own terms listed above.
