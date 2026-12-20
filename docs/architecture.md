# Architecture

Two paths come out of one pipeline: a DuckDB file that Claude queries through an MCP server, and static files that a web app reads. Both are rebuilt by one command from cached public downloads, so they always describe the same snapshot.

```mermaid
flowchart LR
  subgraph sources["Public sources (cached in data/raw)"]
    BMF["IRS Business Master File"]
    F990["IRS 990 e-file XML<br/>(range reads)"]
    USA["USAspending awards<br/>and subawards"]
    MCL["Maine Conserved Lands"]
    PAD["PAD-US 4.1"]
    DIR["MLTN and LTAC directories"]
  end

  subgraph pipeline["Python pipeline: cnm (polars, geopandas, rapidfuzz, networkx)"]
    PARSE["parse-irs<br/>allow-list parser"]
    ER["resolve<br/>entity matching"]
    EVAL["evaluate<br/>precision report"]
    BUILD["build<br/>graph, metrics, exports"]
  end

  sources --> PARSE --> ER --> EVAL --> BUILD
  ER -.-> REVIEW["review/<br/>uncertain matches,<br/>labeled check set"]

  BUILD --> PQ["data/processed<br/>Parquet and GeoParquet"]
  BUILD --> WEB["web/public/data<br/>JSON and GeoJSON"]

  PQ --> DB[("cnm.duckdb<br/>spatial extension")]
  DB --> MCP["MCP server<br/>8 read-only tools"]
  MCP --> LOG["logs/tool_calls.jsonl"]
  MCP <--> CLAUDE["Claude Desktop<br/>or Claude Code"]
  DB -.-> BQ["BigQuery sandbox<br/>(optional export)"]

  WEB --> SITE["Static site<br/>Vite, sigma.js, MapLibre,<br/>deck.gl, d3-sankey"]
  SITE --> PAGES["GitHub Pages"]
  SITE -.-> FORM["Suggestion form"] -.-> QUEUE["Review queue"] -.-> BUILD
```

## Data to DuckDB

1. **Fetch.** One command per source downloads into `data/raw/`, with a JSON note beside each file recording the URL and when it was retrieved. IRS 990s come out of multi-gigabyte monthly zips by reading only the bytes for each filing (HTTP range requests), so the whole IRS pull is a few hundred megabytes.
2. **Parse.** The 990 parser reads an allow-list of XML elements: finances, Schedule I grants, Schedule R related organizations. It never reads officer, compensation or individual-grant sections.
3. **Match.** Federal awards, parcels and directories carry names, not tax IDs. Each name is normalized (legal suffixes, abbreviations, plurals), compared with likely candidates from the national IRS file, and scored on name similarity weighted by how rare each word is, plus location. High scores are accepted, a middle band is held for review and never published, the rest are rejected. Precision is measured two ways: against 1,902 grant recipients whose tax ID the filer reported (97.4% at the auto-accept threshold) and against a hand-labeled sample (99 of 100).
4. **Build.** Evidence rows (one per record) roll up into links between organizations; networkx computes partners, betweenness and clusters; exports go to Parquet and to the web's JSON.
5. **Store.** `cnm db` loads the Parquet files, the parcel geometry and the build's metadata into `data/processed/cnm.duckdb` with the spatial extension. Areas are computed in an equal-area projection (EPSG:5070). Invalid parcel shapes are repaired and counted.

`cnm rebuild` runs steps 1 to 5 with downloads switched off: every request must be in the cache, and a miss stops the run with the URL it wanted. It takes about 3 minutes. Tests pin the key counts (485 nodes, 3,969 evidence records, 1,264 links, 10,451 mapped parcels) and check that the store, the web files and the README agree.

## DuckDB to MCP tools to Claude

The MCP server is a small Python program that Claude starts on your machine. It opens the DuckDB file read-only and offers eight tools: search for an organization, get its profile, list its partners, find funders two organizations share, list land holders in a county or polygon, summarize federal money, explain the records behind a link, and describe the data's sources and gaps.

Each tool runs fixed SQL with parameters; there is no tool that takes free-form SQL, so every answer comes from a query someone wrote and tested. When a name matches several organizations, the tool returns the candidates instead of guessing. Every call is appended to `logs/tool_calls.jsonl` with its arguments, the SQL it ran, row counts, timing and the result, so a number in Claude's answer can be traced back to the query and, through `explain_edge`, to the public record.

The eval set in `evals/` checks this path: 15 questions, expected answers computed separately with polars and geopandas, oracle tests showing the tools can answer each one, and a scorer for Claude's answers.

Optionally, `cnm export-bq` writes the same tables as Parquet with geometry as text, plus the load and query SQL for the BigQuery sandbox, so the queries can run in a cloud warehouse.

## Data to web app

The build also writes small JSON files (organizations, links, evidence, Sankey rows, summary) and a simplified parcel GeoJSON into `web/public/data/`. The site is plain TypeScript built with Vite, with no server:

- **Network:** sigma.js draws the graph from layout positions computed in the build; a 3D view loads on demand.
- **Map:** MapLibre draws the relief basemap, counties and parcels (hatched easements, holder colors, selection outlines). A deck.gl overlay, loaded only when switched on, adds a point per land-holding organization and arcs for grants and federal money between them.
- **Money:** d3-sankey draws federal prime awards from agency to program to recipient, with a per-organization focus.
- **Shared state:** one state object, mirrored in the URL, links all views, so selecting an organization highlights it everywhere and any view can be shared as a link.

`npm run build` produces a static folder that GitHub Pages serves. The suggestion form posts to a Google Form; responses wait in a sheet until reviewed, and `cnm suggestions-import` brings approved rows back into the pipeline.
