# National scope: plan for extending the network beyond Maine

Author: Al Hotimski
**Status: on hold as of 2026-12-15. Maine stays the focus; this plan is kept for later.**
Nothing has been downloaded in bulk or run at national scale.

Counts marked **(measured)** come from `scripts/estimate_national_scope.py`, which reads the BMF and
IRS index files the Maine build already cached and sends a few count-only queries to USAspending and
the PAD-US feature service (no records downloaded). Its output is in `outputs/national_scope_estimates.json`.
Runtimes are estimates with the assumption stated; the pilot states (phase B) will measure them.

---

## 1. Summary

- **Organizations:** 15,925 core conservation 501(c)(3)s nationally (NTEE C30 to C36, D30 to D34),
  against 287 in Maine. Median state: 193. Largest: CA 1,684, FL 986, NY 830, TX 713 **(measured)**.
- **The heavy sources are IRS 990 XML and footprints.** USAspending, the BMF, LTAC and NCED are small or already national.
- **Two Maine-only sources** (Maine Conserved Lands, Maine Land Trust Network) have no national equivalent.
  PAD-US 4.1 becomes the footprint source everywhere; coalition links become curated per state or are dropped.
- **Recommendation:** make the pipeline take a state parameter first (Maine must reproduce today's totals exactly),
  run 2 or 3 pilot states, then build national as the union of state builds, with a national overview in the
  web app that drills into per-state views. One 25,000-node graph in the browser is not readable.

---

## 2. Sources at national scale

| Source | Maine build | National | Download size | Runtime (estimate) |
|---|---|---|---|---|
| **IRS BMF** | Already loads all four national files (1,984,891 rows) | No change | None new | None new |
| **IRS 990 XML** (range reads) | 1,985 filings | 122,063 filings from 22,493 EINs, index years 2020 to 2026: 41,841 990, 11,543 990-EZ, 68,679 990-PF **(measured)** | About **1.3 GB transferred** (compressed, measured from cached zip directories for 113,183 of the filings); **11.5 GB if every XML is kept on disk** as today | **3 to 6 hours**, assuming 0.5 to 1 s per range read with 6 parallel workers |
| **USAspending** prime awards | 1,561 grants with Maine place of performance | 97,137 grants, same agencies and FY2015 to FY2026 **(measured)** | A few hundred MB of JSON responses | 1 to 2 hours at 100 rows per page (about 1,500 pages, more with the per-state recipient and place-of-performance passes) |
| **USAspending** subawards | 426 | 53,884 **(measured)** | Included above | Included above |
| **PAD-US 4.1** | Attribute query for ME (12,572 Fee and Easement records) | 632,939 Fee and Easement records; 126,682 NGO-owned or NGO/joint-held **(measured)** | Attributes by feature service: a few hundred MB of JSON. Geometry: national GDB **1.52 GB** (ScienceBase), or state GDBs (ME 238 MB, MA 308 MB; all states together would exceed the national file) | Attribute pull 10 to 30 min; GDB read and simplify 10 to 20 min |
| **NCED** | Not used directly (frozen since January 2025; its records reach us through PAD-US) | No change | None | None |
| **LTAC accreditation directory** | Fetched once, filtered to ME | Same fetch, drop the state filter (about 480 accredited land trusts in 46 states and territories) | Under 1 MB | Seconds |
| **Maine Conserved Lands** | Primary footprint source, 12,851 parcels | **Maine only.** See below | | |
| **Maine Land Trust Network** | Coalition links for about 80 land trusts | **Maine only.** See below | | |
| **Census county boundaries** | ME counties (0.17 MB) | National 1:20M or 1:5M county file, a few MB | Under 10 MB | Seconds |

**What the IRS numbers mean.** 990-PF filings are more than half of the total because the target rules
include every private foundation with $10M or more in assets (11,843 nationally). Their grants list
recipients by name and address only, so they are also the largest entity-resolution load. Option for the
national build: keep 990-PF parsing for foundations that the pilot shows actually fund conservation
(for example, any foundation with at least one grant to a core organization in a pilot state), and skip the rest.
That would cut the IRS work roughly in half; the exact cut needs the pilot.

**What replaces the Maine-only sources.**
- *Maine Conserved Lands* gave fresher dates (2026 vs PAD-US 2025 with older sources), separate co-holder
  fields (`HOLD1`/`HOLD2`), acquisition years and Land for Maine's Future project agreements.
  Nationally, PAD-US 4.1 is the default footprint source. Losses: co-holders come only from the comma-joined
  `EsmtHldr` text and `EHoldTyp = JNT`; acquisition year is sparse (`Date_Est`), so the map's year slider
  is weaker; easements withheld from PAD-US stay missing. Several states publish their own protected-lands
  layers with holder fields (candidates, not yet checked: MassGIS open space, NH GRANIT conservation lands,
  Vermont protected lands, California CPAD and CCED, Colorado COMaP). The pipeline should accept a
  per-state layer as an optional plug-in, with PAD-US as the fallback; Maine keeps its layer.
- *Maine Land Trust Network* has no national counterpart. Many states have a land trust coalition with a
  public member list, each formatted differently. Options: curate a few states by hand (one small parser
  each, as MLTN is now), or drop coalition links outside curated states and say so in the About panel.
  A national member list from the Land Trust Alliance would need its terms checked first.

---

## 3. Maine-specific parts of the pipeline and how to generalize them

| Where | What is Maine-specific | Change |
|---|---|---|
| `config/region.yml` | `state: ME`, `arcgis.maine_conserved_lands` | `--state XX` on the CLI (config keeps a default); optional per-state footprint layer in a new `config/states/XX.yml` |
| `config/agencies.yml` | 12 Maine state bodies under `state_local` | One file per state (`config/agencies/XX.yml`), federal list shared. Seed each state's list from PAD-US owner and manager names where `Own_Type = STAT`, then review |
| `config/aliases.yml` | Raw string to node id, global | Add an optional `state` key, so "Washington County Land Trust" can mean different organizations in different states |
| `config/datasets.yml` | Maine Conserved Lands dataset and rule | Per-state dataset rules; national PAD-US rules stay shared |
| `config/funders.yml` | Curated funders relevant to Maine | Keep as a national list; add per state as pilots find them |
| `sources/footprints.py` | MCL fetch, `padus_me.parquet` | Footprint source interface: PAD-US always, state layer when configured; paths per state |
| `sources/directories.py` | `fetch_mltn`, LTAC filtered by state | MLTN becomes one entry in a per-state coalition registry; LTAC fetched once nationally |
| `sources/boundaries.py` | FIPS table for 7 states | Full FIPS table, or one national county file |
| `sources/irs_pipeline.py`, `usaspending.py` | Target and award queries filtered by state | Unchanged logic; shared national caches so a second state reuses everything already fetched |
| `graph/build.py` | MCL footprints, MLTN node and the hard-coded "MLTN is a program of MCHT" edge, "in region" tie rules | Driven by the state config; the MLTN edge moves to the coalition registry |
| `graph/datasharing.py` | `SNAPSHOT_YEAR = 2021` for the Maine layer inside PAD-US | Per-state snapshot year from config where a state layer exists. Without one, show PAD-US source dates per state (how stale each state's contribution is), which works everywhere |
| `er/resolve.py`, `graph/build.py` | `GOV_GENERIC` includes "maine"; name-casing list has a few state codes | Use all state names and codes |
| `graph/export.py`, web app | Source list and title name Maine and MLTN; map starts on Maine | Read from the state config and `summary.json` |
| Outputs | `data/processed/*`, `web/public/data/*` | `data/processed/XX/` and `web/public/data/XX/`, plus a national folder |

**State parameter vs one national graph.** Build per state, then merge. Each state build is the current
pipeline with a different `--state`, sharing national caches (BMF, IRS index and XML, USAspending, PAD-US).
The national graph is the union of the state evidence tables, deduplicated on `source_record_id`, with
metrics computed once on the union. This keeps every state view reproducible, keeps Maine as a regression
test, and lets the work stop after any number of states.

---

## 4. Entity resolution at national scale

- **Name collisions across states.** The index is already built on the national BMF with national token
  rarity, so the matcher itself does not change. What changes is how often a name is ambiguous: county
  names repeat (Washington, Franklin, Lake), "Friends of the X River" repeats, and national groups have
  chapters (Audubon, Trout Unlimited, Ducks Unlimited) while The Nature Conservancy's state programs all
  share one EIN. Today a different state costs -5 (hint) or -10 (known address). For national runs, every
  name-only mention must carry the state it came from (PAD-US `State_Nm`, USAspending addresses, 990-PF
  recipient addresses), and a name that scores within a few points of a same-named organization in
  another state goes to review instead of auto-accept.
- **Runtime.** Resolution is cached per distinct (name, state, city, ZIP), so cost grows with distinct
  strings, not records. Maine's run is quick; nationally the distinct strings will be in the tens of
  thousands (990-PF recipients dominate). At 5 to 50 ms per lookup, that is minutes to about half an hour;
  the pilot will measure it. Building the normalized BMF table is a one-time cost already paid.
- **Precision checks.** `cnm evaluate` part A (name-only lookups of organizations whose EIN is known) is
  automatic and scales for free; report it per state. Part B (hand-labeled sample) cannot cover the nation
  by hand. Proposal: 50 labels per pilot state plus a national stratified sample of about 300, with a new
  stratum for cross-state collisions (same normalized name, different states). Review-band matches stay
  off the map as now; at national scale, review only the ones that carry money or acreage above a threshold.
- **Aliases.** Maine's aliases keep working; new ones need the optional `state` key (section 3).

---

## 5. Web app at national scale

Maine draws 473 nodes and 1,099 links. Nationally the graph would hold roughly **20,000 to 30,000 nodes**
(15,925 core organizations plus funders, agencies and out-of-state partners, which overlap between states)
and tens of thousands of links. sigma.js can render that, but labels, legends and the 3D view would not be readable.

**Proposal: national overview plus per-state views.**
1. **National overview (new default).** A state map (choropleth of organizations, acres, federal dollars or
   links) beside an aggregated network: 50 state nodes plus the few hundred organizations, funders and agencies
   that link to three or more states (TNC, TPL, NFWF, The Conservation Fund, the federal agencies). Edges between
   states are summed. This shows how the national players tie regions together, which a per-state view cannot.
2. **Per-state view.** The current app unchanged, loading `data/XX/`. Clicking a state opens it;
   `#state=ME` in the URL keeps links shareable.
3. **National search.** A small index of every node (name, state, node id), about 2 MB as JSON before
   compression, so searching an organization jumps to its state view.
4. **Isolates** (organizations with no recorded link) stay in the table but are hidden from the graph by default nationally.
5. **Metrics:** exact betweenness on a 25,000-node graph with networkx could run for hours; use sampled
   betweenness (a few hundred source nodes) for the national graph and keep exact values per state.

**Footprints.** Maine's `footprints.geojson` is 5.2 MB for 12,851 parcels. Nationally there are about ten
times as many NGO-related PAD-US records (126,682), so one file would be about 50 MB or more: too large to load.
- Phase B: one GeoJSON per state, loaded when the state view opens (most states will be under Maine's size; CA, MA and NY larger).
- National overview: no parcels, only the state choropleth and headquarters points.
- Later, if parcels are wanted on the national map: PMTiles (one tiled file a static host can serve), which
  needs `tippecanoe`, a system install. I will ask before installing it.

---

## 6. Phased path

**Phase A: any single state (no new downloads).**
Add `--state`, per-state config and output folders, the footprint source interface, per-state agencies and
coalition registry, state-scoped aliases, and the web app's state parameter. Done when `cnm all --state ME`
reproduces today's totals (443 organizations, 473 with public bodies, 1,099 links, 12,851 parcels, $581M)
and the tests pass.

**Phase B: 2 or 3 pilot states.**
NH and VT first: they share partners with Maine, have no state layer in the pipeline yet (tests the PAD-US-only
path), and Vermont tests the single-hub problem (Vermont Land Trust holds most of the state's easements).
Optionally a third, larger state in a different region (Al's choice; Colorado and Oregon are candidates).
Measure per-filing fetch time, resolution time, precision per state, and footprint file size. Each pilot state
is roughly 2,000 to 5,000 new filings and well under 1 GB.

**Phase C: national.**
Run all states against the shared caches, build the national union graph and the overview view. Decide the
990-PF scope from the pilot first.

**First concrete step (after your OK):** phase A's CLI and config change: thread a `--state` option through
`config.py` and the commands, move outputs to `data/processed/ME/` and `web/public/data/ME/`, and confirm Maine's
totals are unchanged. No downloads.

---

## 7. Large downloads and long runs (each needs your go-ahead when we get there)

| Item | Phase | Size | Time |
|---|---|---|---|
| IRS 990 XML, all national targets | C | 1.3 GB transferred; **11.5 GB on disk if raw XML is cached as today**. Proposal: parse while fetching and keep only parsed rows (or keep the compressed bytes), so disk stays near 1.3 GB or less | 3 to 6 hours |
| IRS 990-PF subset only (if scoped down) | C | Roughly half of the above | Roughly half |
| PAD-US 4.1 national GDB (geometry) | C | 1.52 GB, just under the 2 GB line | 10 to 20 min to read and simplify |
| PAD-US attribute pull, national | C | A few hundred MB of JSON | 10 to 30 min |
| USAspending prime awards and subawards, national | C | A few hundred MB of JSON | 1 to 2 hours |
| Entity resolution, national | C | None | Minutes to about half an hour (to be measured) |
| Sampled betweenness and layout, national graph | C | None | Minutes; exact betweenness could take hours, so it is not proposed |
| Each pilot state (phase B) | B | Under 1 GB | Under an hour each with warm national caches (Maine cold: about 30 minutes) |

Nothing over 2 GB is required if the IRS XML is parsed in-stream instead of cached raw. Given the limited free
disk on this Mac, that change should come before phase C.

---

## 8. Data retention

After each source is extracted, the pipeline keeps what it needs to rebuild the map and deletes the bulky raw download.

1. **Record a source manifest** (`data/manifests/<source>.json`): dataset version (for example "PAD-US 4.1",
   "IRS index 2026", "BMF 2026-11"), download date, URL or API query, file size and SHA-256 checksum of what was
   downloaded, and the paths of the extracted tables made from it. The manifest is small and is kept for good.
2. **Keep only the extracted tables** (Parquet: filings, grants, related organizations, awards, holder records)
   and the **simplified per-state geometries** (GeoParquet and the web GeoJSON).
3. **Delete the raw download** once its extract and manifest are written and the build has run: the PAD-US
   national file, raw 990 XML, USAspending response pages, the BMF CSVs, the county shapefile zip.
   The small IRS zip central directories (the index of where each return sits inside each archive) are kept,
   because they make any later range read cheap.

**Exception: Maine Conserved Lands.** It is a live, continuously edited service with no published old versions,
so a deleted copy could never be fetched again as it was. Its extract (parcels, holders, acquisition years,
geometry) is kept as downloaded, with its manifest.

**Re-download cost if a rebuild needs the raw files again** (the manifest says exactly what to fetch):

| Source | Maine | National | Notes |
|---|---|---|---|
| IRS BMF | Four regional CSVs, minutes | Same files | Monthly refresh; an old month is not republished, so the manifest checksum is the record of what was used |
| IRS 990 XML (range reads) | About 2,000 filings, minutes | About 1.3 GB, 3 to 6 hours | Archives are stable once posted; the kept central directories avoid re-reading them |
| PAD-US 4.1 | Feature service query, minutes | 1.52 GB GDB, 10 to 20 min plus processing | Versioned (DOI), so the same release can be fetched again |
| USAspending | Paged API, minutes | 1 to 2 hours | Award records can be revised after the fact, so a re-download may not match the checksum exactly |
| Census county boundaries | One zip, seconds | Same zip | Versioned by year (2024) |
| LTAC directory | One request, seconds | Same | Live directory; the extracted accredited flags are kept |
| Maine Conserved Lands | Not deleted | n/a | No old versions published (see the exception above) |
