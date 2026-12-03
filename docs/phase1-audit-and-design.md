# Conservation Network Map: Phase 1 data audit and design

Author: Al Hotimski
Sources checked live on 2026-12-03. Every count below comes from a query run that day unless marked otherwise.
Status: design only. No pipeline code until this is approved.

---

## 0. Summary

**Recommended first region: Maine.** About 290 conservation-coded 501(c)(3)s, of which 130 file returns with financial data. Edges pull in another 50 to 100 funders, agencies and coalitions, so the graph should land at 200 to 300 nodes.

**Recommended stack:** a Python ETL (uv, polars/DuckDB, geopandas, rapidfuzz, networkx) feeding a static Vite + TypeScript site that uses sigma.js 4 + graphology for the network, MapLibre GL JS 6 for the map, and d3-sankey for federal money flows. It needs no backend and can be hosted on GitHub Pages.

**Four findings that change the plan from what we'd assume from memory:**

1. **NCED is frozen.** The National Conservation Easement Database says it has not been updated since January 2025 because of lost funding, and it now points users to PAD-US. Easements should come from PAD-US 4.1 (published 2025-03-31). For Maine, the state's own **Maine Conserved Lands** layer is better: it was updated mid-2026, records acquisitions through 2026, and has explicit `HOLD1_NAME` / `HOLD2_NAME` co-holder fields.
2. **Federal award data has no EIN.** USAspending keys recipients by UEI (Unique Entity ID, the SAM.gov registration number), and the public SAM extract does not publish tax IDs. Every federal-award edge needs name + address entity resolution to reach an EIN, so that is where most of the matching effort goes.
3. **IRS 990 XML only comes in large monthly zips** (71 to 513 MB each, roughly 3 to 4 GB per year). ProPublica's per-filing XML links return HTTP 403 to scripts. However, the IRS server honors HTTP range requests (asking for only part of a file), and a test pulled one return out of a 278 MB zip by downloading 4.4 MB. No download over 2 GB is needed.
4. **ProPublica's API is CC BY-NC-ND 3.0** (no derivatives). Use it for discovery and as "view filing" links, but take the published numbers from IRS XML, which is public domain.

---

## 1. Source audit

Legend for verdicts: **MVP** = in the first build, **Stretch** = after MVP, **Fallback** = only if the primary route breaks, **Skip**.

### 1.1 Organizations and finances

| Source | What we get | Access (verified 2026-12-03) | License / terms | Freshness and lag | Join key | Verdict |
|---|---|---|---|---|---|---|
| **IRS Exempt Organizations Business Master File (EO BMF)** | Every registered exempt org: EIN, name, address, subsection (501(c)(3) etc.), NTEE code, asset/income/revenue amounts, filing requirement, foundation code | State CSVs at `irs.gov/pub/irs-soi/eo_{st}.csv` (Maine: 1.8 MB). Also 4 regional files for the national universe | US government work, public domain | `eo_me.csv` last modified 2026-11-09; refreshed monthly. Dollar fields reflect the latest processed return, usually 1 to 2 years old | **EIN** | **MVP** (node universe, NTEE, size class, addresses for matching) |
| **IRS Form 990 e-file XML** | Full 990, 990-EZ and 990-PF returns as XML: financials, Schedule I grants, Schedule R related orgs, 990-PF grants paid | `apps.irs.gov/pub/epostcard/990/xml/{year}/`: monthly zips (2026 has batches 01A through 10A; 10A posted 2026-11-18) plus `index_{year}.csv` (64 to 93 MB) with EIN, tax period, return type, OBJECT_ID, batch ID. **Range requests work (HTTP 206)**, so single returns can be pulled out of a remote zip | Public domain | Kennebunk Land Trust's tax-year-2024 990 was filed Feb 2026. Newest *complete* tax year is effectively **2024**. Tax-year-2025 returns keep arriving through late 2026 | **EIN** + OBJECT_ID | **MVP** |
| **ProPublica Nonprofit Explorer API v2** | Search by name/state/NTEE; per-org filing history with ~60 extracted financial fields; PDF links | `projects.propublica.org/nonprofits/api/v2/`, no key. Works for JSON. Per-filing `download-xml` links returned **403** to a script | **CC BY-NC-ND 3.0 US** per ProPublica's API page, plus their Data Terms of Use. Commercial use may carry fees | Org record updated 2026-11-20; includes TY2024 data | EIN | **MVP for discovery and outbound links only.** Don't redistribute its derived numbers |
| **GivingTuesday 990 Data Lake** | Mirror of IRS XML on AWS S3, parsed data marts, an API by EIN | Requires a free AWS account | Check the terms before use | Synced from IRS releases | EIN | **Fallback** if IRS range reads break |
| **NTEE codes** | Cause category (C34 = land resources conservation, C32 = water, C36 = forest, D3x = wildlife preservation, and so on) | In the BMF `NTEE_CD` column; also on ProPublica | Public domain | Assigned at IRS determination time and rarely updated, so some codes are stale or wrong | EIN | **MVP** as a seed filter only. Orgs reached through edges are included whatever their code (for example Appalachian Mountain Club, Atlantic Salmon Federation, Gulf of Maine Research Institute) |
| **Land Trust Accreditation Commission directory** | Accredited land trusts (site says 480 in 46 states and territories), filterable by state, with a "Download CSV" button | `landtrustaccreditation.org/directory`. Rows load by script; the CSV URL needs to be confirmed in a browser | No terms-of-use page; footer says "All rights reserved" | Live directory | Name + state (no EIN) → entity resolution | **MVP as a yes/no "accredited" attribute with a link back**, not republished as a list |

**Form coverage matters for honesty later:**
- **990** (larger orgs): financials plus Schedule I (grants over $5,000 to organizations) and Schedule R (related organizations), both with EINs.
- **990-EZ** (gross receipts under $200k and assets under $500k): financials but **no Schedule I or R**.
- **990-N e-Postcard** (gross receipts normally $50,000 or less): no financials at all and no XML.
- **990-PF** (private foundations): grants paid are listed with recipient **name and address but no EIN**, and recipients can be individuals.

**Verified sample (Maine Coast Heritage Trust, TY2024 990, pulled by range request):** revenue $21.98M, grants paid $3.66M, 17 Schedule I rows, 15 of them with recipient EIN (Biddeford Pool Land Trust $1.21M, Downeast Salmon Federation $349k, The Forest Society of Maine $200k, and others). Schedule R lists its disregarded entities and related trusts.

### 1.2 Where they work (footprints)

| Source | What we get | Access | License / terms | Freshness | Join key | Verdict |
|---|---|---|---|---|---|---|
| **Maine Conserved Lands** (Maine DACF / MEGIS; not on the original list, recommended) | 12,851 conserved parcels with `HOLD1_NAME/TYPE`, `HOLD2_NAME/TYPE`, `CONS1_TYPE`/`CONS2_TYPE` (Fee, Easement, Project Agreement), `ACQ_YEAR`, `LMF_ID` (Land for Maine's Future funding), acres, GAP status. **1,334 parcels have a second holder** | Public ArcGIS feature service `Maine_Conserved_Lands_All` (queryable, no login) | State public data. Item carries a disclaimer ("not legal boundaries", "access not implied") but no explicit license. **Confirm reuse terms with the Maine GeoLibrary before publishing** | Service modified around 2026-06-30; acquisitions recorded through 2026 | Holder names → entity resolution | **MVP, primary footprint source for Maine** |
| **PAD-US 4.1** (USGS) | Fee, Easement, Designation, Proclamation and Marine features; `Category`, `Own_Type`, `Loc_Own`, `Mang_Type`, `Loc_Mang`, `EsmtHldr`, `EHoldTyp` (includes **JNT = joint holders**), `Agg_Src`, `GIS_Src`, `Src_Date`, `GIS_Acres`, `GAP_Sts`, `Pub_Access`, `Date_Est` | ScienceBase: national GDB 1.52 GB; state GDB+KMZ zips (ME 238 MB, NH 189 MB, VT 103 MB, MA 308 MB). USGS-hosted feature services support attribute statistics queries (used for the counts below) | **Public domain** (ScienceBase rights statement) | Published 2025-03-31 (DOI 10.5066/P96WBCHS). No newer version announced on the USGS download page. Maine records include sources dated back to 2014. USGS warns against diffing versions to infer change | Names in `Loc_Own` / `Loc_Mang` / `EsmtHldr` (no EIN). `Own_Name`/`Mang_Name` are coded ("NGO"), so the real name is in the `Loc_` fields | **MVP** as cross-check, for orgs missing from the state layer, and for NH/VT later |
| **NCED** | Easements and holders | Site says: "as of January 2025, the National Conservation Easement Database is no longer being actively updated and supported." Shows 221,256 easements. Points to PAD-US. A 2022 snapshot is on Data Basin | Sensitive easements are withheld from downloads and from PAD-US | Frozen January 2025 | Names | **Skip as a direct source.** Its data reaches us through PAD-US (2,707 Maine records have `Agg_Src` = NCED, July 2023) |

**Maine numbers from PAD-US 4.1:** 6,230 easement records covering 5.08M acres, with 186 distinct holder strings and 171 joint-holder records; 2,420 NGO-owned fee records with 129 distinct owner names.

**Co-holders are encoded as text, not fields,** in PAD-US: for example `"Vermont Land Trust, VHCB, VAAFM"` or `"Androscoggin Land Trust, Maine Department of Agriculture, Conservation and Forestry"`. Splitting on commas breaks names like `"Conservation Trust of Brooksville, Castine, and Penobscot"`, so splitting is part of entity resolution (section 3.4). Maine Conserved Lands avoids most of this with separate holder fields.

### 1.3 Collaboration edges

| Source | Edge it gives | Access | License | Freshness | Join key | Verdict |
|---|---|---|---|---|---|---|
| **990 Schedule I** | Grantmaker → recipient org, cash amount, purpose, tax year | IRS XML (above) | Public domain | Through TY2024 complete | **EIN on both ends** (15 of 17 rows in the sample) | **MVP** |
| **990 Schedule R** | Related orgs, parents/subsidiaries, disregarded entities | IRS XML | Public domain | Same | EIN | **MVP** (low edge count, but high confidence) |
| **990-PF grants paid** | Private foundation → recipient | IRS XML | Public domain | Same | Recipient **name + address only** | **Stretch** (largest entity-resolution load; must drop individual recipients) |
| **USAspending.gov prime awards** | Federal agency → recipient: obligated amount, Assistance Listing (ALN, formerly CFDA program number), dates, place of performance | API v2 `POST /api/v2/search/spending_by_award/` works. A Maine test (grants and cooperative agreements, ALNs 10.932 RCPP, 15.623 NAWCA, 10.676 Forest Legacy, 11.463 NOAA Habitat Conservation, 15.631 Partners for Fish and Wildlife, 10.912 EQIP) returned Maine Rivers $13.5M (NOAA), Downeast Salmon Federation $9.1M (NOAA), Atlantic Salmon Federation $7.6M, Downeast Lakes Land Trust $1.5M (USFWS), Maine Coast Heritage Trust $1.4M (USFWS). Bulk downloads are also available | Public domain | Agencies report assistance awards at least twice a month, so lag is weeks. FPDS (the contracts system) was decommissioned 2026-02-24 and its data now flows through SAM.gov/USAspending; this doesn't affect grants | **UEI**, no EIN → name + address matching | **MVP** |
| **USAspending subawards** | Prime → subrecipient with the federal agency attached, which gives chains such as NOAA → NFWF → Kennebec Estuary Land Trust, or DOI → The Nature Conservancy → Forest Society of Maine ($820k) | Same endpoint with `"subawards": true` (tested) | Public domain | Reported by primes and **often late or incomplete** | Names (+ UEI) | **MVP** (labeled as under-reported) |
| **NFWF Grants Library** | NFWF → grantee org, amount, year, program, location text | `nfwf.org/grants/grants-library`: about 1,990 pages × 10 rows (about 19,900 grants, 1985 to 2026); filters by year and program only; **no export or API**; detail pages add project ID and location | No terms-of-use page found (privacy policy only). Scrape politely, follow robots.txt, cache | Current through 2026 | Org name → entity resolution | **Stretch** (scrape rows whose location mentions Maine; overlaps with USAspending subawards when the money is federal, so deduplicate) |
| **Co-held easements** | Holder ↔ holder, with count, acres, acquisition year | Maine Conserved Lands HOLD1/HOLD2 (1,334 parcels); PAD-US `EHoldTyp = 'JNT'` (171 in ME) | As above | As above | Names | **MVP** |
| **State funding agreements** | `CONS2_TYPE = 'Project Agreement'` marks state program interests (often Land for Maine's Future), for example Western Foothills Land Trust + Maine Bureau of Parks and Lands, 2026 | Maine Conserved Lands | As above | Through 2026 | Names | **MVP** as a subtype of co-holding |
| **Regional Conservation Partnerships (RCPs)** | Org → coalition membership | Hosted by Highstead; about 43 to 50 RCPs from the Hudson Valley to Downeast Maine. The official map is an ArcGIS StoryMap; **no public feature service or member download found**; `rcpnetwork.org` failed a TLS certificate check from our fetcher. Member lists live on each RCP's own site | Per-site terms | Varies | Names | **Stretch: hand-curated** for Maine RCPs (about 10 to 15), each membership with URL and access date |
| **Maine Land Trust Network (MLTN)** | Org → coalition. MLTN is a program of Maine Coast Heritage Trust; its directory lists about 80 Maine land trusts | `mltn.org/trusts/alphabetical/` (web page) | Site terms | Live | Names | **MVP**, labeled "listed in MLTN directory" (a listing, not proof of formal membership) |
| **NRCS RCPP projects** (the federal *Regional Conservation Partnership Program*, a different "RCP") | Lead partner ↔ NRCS; contributing partners sometimes listed. Example: FY2024 "Working Forests for Wildlife and Climate in Western Maine", lead partner New England Forestry Foundation | NRCS project pages and PDFs | Public domain | FY2026 selections page live | Names | **Stretch** for partner lists. Funded agreements already show up in USAspending under ALN 10.932 |

### 1.4 Data and tech edges

| Source | Edge it gives | Finding | Verdict |
|---|---|---|---|
| **PAD-US `Agg_Src` / `GIS_Src`** | Org or agency → dataset ("contributed records to") | Maine records come from Maine DACF Conserved Lands (4,499), TNC Northeast Secured Areas (4,494), NCED (2,707), TPL ParkServe (336), TNC Lands (162 fee + 84 easement), NRCS easements (54) | **MVP**: the strongest data-sharing evidence, and it ties the map to the data community |
| **ArcGIS Online public search** (`arcgis.com/sharing/rest/search`) | Org → hosted dataset/hub ("publishes open data") | Works without login. Found the state's Maine Conserved Lands services quickly; land-trust searches return many unrelated hits, so expect manual review | **Stretch** (a "publishes public GIS data" attribute plus links) |
| **GitHub organizations** | Org → repo | Search API: only 22 orgs match "land trust" nationally (for example landtrustalliance, tplgis, ColumbiaLandTrust); **0** match conservation + Maine | **Skip** for Maine (too sparse to show anything) |
| **data.gov / ScienceBase catalogs** | Agency → dataset | Federal publishers only; little regional nonprofit signal | **Skip** in MVP |

---

## 2. Region recommendation: Maine

Counts of 501(c)(3)s from the IRS BMF (2026-11 files). "Core" means NTEE C30 to C36 or D30 to D34 (land, water and forest conservation; wildlife preservation). Footprint columns come from PAD-US 4.1.

| State | C34 land trusts | Core orgs | Core with revenue > 0 | ≥ $250k | ≥ $1M | PAD-US easement records | NGO-owned fee records | Joint-holder easements |
|---|---|---|---|---|---|---|---|---|
| **ME** | 62 | 287 | 130 | 72 | 34 | 6,230 | 2,420 | 171 |
| NH | 19 | 158 | 63 | 33 | 16 | 11,699 | 846 | 313 |
| VT | 33 | 148 | 61 | 34 | 11 | 17,684 | 413 | 261 |
| MA | 126 | 560 | 253 | 125 | 59 | 22,529 | 4,659 | 429 |
| CT | 85 | 275 | 111 | 51 | 21 | 4,505 | 3,445 | 12 |
| RI | 19 | 85 | 39 | 20 | 7 | 2,728 | 732 | 92 |
| NY | 119 | 830 | 342 | 158 | 91 | 6,859 | 1,964 | 125 |

**Why Maine:**
- **Right size.** About 130 orgs with financial data plus about 160 small 990-N filers, plus 50 to 100 nodes pulled in by edges. MA (560 core) and NY (830) are too large for a readable first graph.
- **The best footprint data in the region.** The state layer is fresher than PAD-US, has real co-holder fields and acquisition years, and so supports the year slider on the map, not just on edges.
- **Varied, real edges.** Large NOAA and USFWS awards to salmon and land orgs; NFWF and TNC subawards; a major in-state regranter (MCHT) filing Schedule I with EINs; state Land for Maine's Future project agreements; Forest Legacy.
- **Not a single hub.** In Vermont, "Vermont Land Trust" alone is the holder string on 10,688 of 17,684 easement records, plus thousands more where it is a co-holder, so the graph would be a star, not a network.
- **A clear extension path.** NH and VT share RCPs, funders and federal programs, so "Northern New England" is a natural stretch goal.

**Caveat on counts:** NTEE undercounts (several major Maine players carry other codes) and overcounts (some coded orgs are dormant). The build will seed from NTEE, then add any org that appears in an edge or holds land.

---

## 3. Data model

### 3.1 Node types

| `node_type` | Examples | Key |
|---|---|---|
| `nonprofit` | Land trusts, watershed and wildlife orgs | `ein:<9 digits>` |
| `funder` | Private foundations (990-PF), NFWF, community foundations | `ein:` |
| `federal_agency` | NRCS, USFWS, USFS, NOAA, NPS (at sub-agency level, from USAspending agency codes) | `agency:<toptier>-<subtier>` |
| `state_local_agency` (**proposed addition**) | Maine Bureau of Parks and Lands, Inland Fisheries and Wildlife, DACF, municipalities | `gov:<state>-<slug>` |
| `coalition` | MLTN, each RCP | `coalition:<slug>` |
| `dataset` | PAD-US, Maine Conserved Lands, TNC Secured Areas | `dataset:<slug>` |

I propose adding `state_local_agency` because Maine state agencies are among the most frequent co-holders. Folding them into "federal agency" would be wrong, and leaving them out would orphan hundreds of co-held parcels.

Nodes also carry `roles[]` flags (`grantmaker`, `easement_holder`, `fee_owner`, `federal_prime`, `federal_subrecipient`, `data_contributor`), so an org like MCHT can be colored as a nonprofit but still filtered as a grantmaker.

**Node columns (`nodes.parquet`):** `node_id`, `node_type`, `roles[]`, `name`, `aliases[]` (each raw spelling with its source), `ein`, `uei`, `ntee`, `subsection`, `state`, `city`, `hq_lon`, `hq_lat` (Census geocoder, public domain), `form_type` (990 / 990-EZ / 990-N / 990-PF / none), `fiscal_year`, `revenue`, `expenses`, `assets`, `size_basis` (for example "990 TY2024" or "unknown: 990-N"), `in_region_dollars` (sum of in-graph money edges), `acres_fee`, `acres_easement`, `n_parcels`, `accredited`, `mltn_listed`, `degree`, `weighted_degree`, `betweenness`, `community`, `is_isolate`, `source_urls[]`.

### 3.2 Edge types

| `edge_type` | Direction | Source | Amount |
|---|---|---|---|
| `grant` | funder → recipient | 990 Schedule I, 990-PF (stretch), NFWF library (stretch) | Cash grant, USD |
| `federal_award` | agency → prime recipient | USAspending | Obligated, USD |
| `federal_subaward` | prime → subrecipient (agency kept as an attribute) | USAspending subawards | Subaward, USD |
| `co_held_easement` | undirected | Maine Conserved Lands HOLD1/HOLD2, PAD-US JNT | Parcel count and acres; `subtype` = `easement` / `project_agreement` |
| `related_org` | parent → child where stated, else undirected | 990 Schedule R | none |
| `coalition_member` | org → coalition | MLTN directory, RCP pages | none |
| `data_sharing` | org/agency → dataset | PAD-US `Agg_Src`/`GIS_Src`, AGOL (stretch) | Record count |
| `partnership_from_text` | undirected | LLM extraction (stretch) | none |

**Edge columns (`edges.parquet`):** `edge_id`, `source`, `target`, `edge_type`, `subtype`, `directed`, `evidence_type` (`filing`, `federal_award`, `federal_subaward`, `geospatial_record`, `directory_listing`, `data_provenance`, `text_extraction`, `user_suggestion`), `source_name`, `source_url`, `source_record_id` (IRS OBJECT_ID, award ID, parcel ID, NFWF project ID), `year`, `date_start`, `date_end`, `amount_usd` (nullable), `amount_basis`, `program` (ALN or NFWF program), `match_score` (the lower endpoint score from entity resolution), `review_status` (`verified_record`, `auto_matched`, `pending_review`, `unverified_text`), `quote` (text edges only), `retrieved_at`.

The web app gets a pre-aggregated `edges_agg.json`, one row per (source, target, edge_type) with total dollars, count, `years[]`, and pointers back to the raw evidence rows.

### 3.3 Privacy rule built into the model

Only organizations and government bodies become nodes. This is enforced in code, not left to judgment:
- 990 parsing uses an **allow-list of XPaths** (XML element paths). Part VII, Schedule J and Schedule L (officers, compensation, interested persons) are never read.
- 990-PF and Schedule I recipients that are people (`RecipientPersonNm`) are dropped at parse time.
- Footprint holder or owner strings that don't resolve to an EIN or a known agency (for example private landowners in `HOLD1_TYPE = Private`) are **not stored**. The parcel geometry is kept and attributed only to the resolved organization.
- Free text (LLM quotes, form submissions) is scanned for person names before display.

### 3.4 Entity resolution (deciding which differently spelled names are the same organization)

**EIN is the master key.** Pipeline, in order:

1. **Exact keys first.** Schedule I/R recipient EINs, IRS index EINs. No fuzzy step.
2. **Normalize names.** Casefold; `&` → "and"; strip punctuation; drop legal boilerplate ("Inc", "Corp", "Co", "A Nonprofit Corporation", "Trust Inc", a leading "The"); expand known abbreviations (NH → New Hampshire, Assn → Association, Cons → Conservation, Ag → Agricultural, Dept → Department, IF&W → Inland Fisheries and Wildlife); split "d/b/a" into two aliases. With this, "The Conservation Fund" and "Conservation Fund, A Nonprofit Corp" both normalize to `conservation fund`.
3. **Block** candidates by state plus rare-token overlap (and ZIP when the source has an address, as USAspending does), against the full national BMF, because many partners are out of state.
4. **Score** with rapidfuzz (`token_set_ratio`, `WRatio`) on normalized names, **weighted by token rarity** so that generic words ("land", "trust", "conservation", "maine") don't make "Kennebunk Land Trust" match "Kittery Land Trust". Add features for same city/ZIP, NTEE plausibility, and active status.
5. **Three bands:** auto-accept (high score plus location agreement); review (logged to `review/uncertain_matches.csv` with the top 3 candidates and their features); reject.
6. **Multi-holder strings** (PAD-US `EsmtHldr`): try the whole string first; if nothing matches confidently, split on commas and "and" and match each part, then log the split.
7. **Government authority table:** a hand-built YAML for agencies and their abbreviations (BPL, IF&W, DACF, VHCB, VAAFM, USFWS / "US Fish and Wildlife Service").
8. **Manual overrides win.** `config/aliases.yml` (raw string → node_id) is checked in, reviewed by hand, and applied before scoring.
9. **Evaluation.** A hand-labeled set of about 200 name pairs, stratified by source (USAspending, PAD-US, Maine Conserved Lands, Schedule I without EIN, NFWF, 990-PF) and including hard negatives (similar land trusts in neighboring towns). The report gives precision and recall at the chosen threshold, overall and per source.

**Real variants seen in today's checks:** "The Forest Society of Maine" (Schedule I) / "Forest Society of Maine" (PAD-US) / "FOREST SOCIETY OF MAINE" (USAspending). "Society for the Protection of NH Forests" (896 PAD-US records) vs "Society for the Protection of New Hampshire Forests" (830). "Department of Agricultural Resources" vs "Massachusetts Department of Agricultural Resources". "Little Compton Ag. Conservancy Trust, Private" vs "Little Compton Agricultural Conservancy Trust".

**Reuse option:** `parcel-lineage` already has suffix-insensitive owner clustering and a `resolve_owners` step that fuzzy-matches against a canonical table and flags low-confidence matches. In evening 1 I'll check whether it fits as a dependency (with the BMF as the canonical table), or whether a standalone matcher is cleaner.

---

## 4. Visualization design and stack

### 4.1 Layout

```
+------------------------------------------------------------------------------+
| Conservation Network: Maine     [Search org...]   [Year: 2015 ====o==== 2026] |
|  View: (Network+Map) (Money flows) (Table)                 [About the data]   |
+-----------------------------------+------------------------------------------+
|                                   |                                          |
|   NETWORK (sigma.js)              |   MAP (MapLibre)                         |
|   size = budget (area-true)       |   fee = solid, easement = hatched        |
|   color = node type               |   selected org's footprint highlighted   |
|   edge width = log $ or # links   |   partners' footprints at lower opacity  |
|   solid = record, dashed = text   |   HQ points for orgs with no footprint   |
|                                   |                                          |
+-----------------------------------+------------------------------------------+
| SELECTED: Maine Coast Heritage Trust (EIN 23-7099105)   [Ego view] [Filing]  |
| Revenue $22.0M (990 TY2024) | n easements, n acres | Accredited | MLTN       |
| Links: n grants out, n federal awards, n co-held parcels ... (each cited)    |
+------------------------------------------------------------------------------+
| SUMMARY: Most connected | Bridges (betweenness) | Clusters | No recorded links|
+------------------------------------------------------------------------------+
```

### 4.2 Views

1. **Linked network + map.** Clicking or keyboard-selecting an org highlights its footprint on the map, its partners in the graph, and lists every edge with its source link. Clicking a parcel selects its holder(s). State lives in the URL hash (`#org=ein:237099105&year=2024`) so demo moments are shareable links.
2. **Encodings.** Node area is proportional to total expenses, with a toggle between **national budget** and **in-region dollars**. Without that toggle, national orgs (TNC, TPL, NFWF) would dwarf every Maine org on budgets that are mostly spent elsewhere. Unknown size (990-N) is drawn as a hollow node, not a tiny one. Color is node type, using a colorblind-safe palette plus a shape cue. Edge width is log dollars for money edges and link count for others; line style marks evidence (solid = record, dashed = from text, unverified).
3. **Sankey of federal money** (a flow diagram where band width is dollars): agency → program (ALN) → recipient org → state of performance. A toggle adds subawards as a second hop and labels it clearly, so prime and subaward dollars are never added together.
4. **Year slider** with a play button. It filters grants by tax year, awards by fiscal year, and co-holdings and footprints by acquisition year, with a cumulative vs single-year toggle.
5. **Ego view** (one org and its direct neighbors): a radial layout of 1-hop and optional 2-hop neighbors, with an evidence table.
6. **Summary panel.** Most connected (degree and dollar-weighted degree). Bridges: high betweenness, a score for how often an org sits on the shortest path between others. Clusters: Louvain communities, groups of orgs more linked to each other than to the rest, labeled by their largest members. "No recorded links": isolates, worded as *no public record of a connection*, not *no connections*.
7. **Table view.** Sortable, keyboard-navigable tables of orgs and edges, with CSV download, so all of the data is reachable without the canvas.
8. **About the data** panel with per-source "as of" dates, methods, entity-resolution precision, and known gaps (section 5).

### 4.3 Recommended stack (versions checked on npm 2026-12-03)

| Layer | Choice | Why |
|---|---|---|
| Build | **Vite 8.4** + TypeScript, static output to GitHub Pages | No backend; one `dist/` folder |
| Graph | **sigma.js 4.0.6** + **graphology 0.26** (both MIT), **graphology-communities-louvain** | WebGL rendering is smooth at this scale; mature hover, label and reducer APIs for highlight and ego views; graphology gives in-browser metrics for the ego view |
| Layout | Precomputed ForceAtlas2 positions in the build step, stored in `nodes.json` | Instant load and a stable layout between demo runs |
| Map | **MapLibre GL JS 6.20** (BSD-3) | Vector rendering, feature-state highlighting, no API key. Basemap: a keyless open style (OpenFreeMap / Protomaps) or USGS National Map tiles, to confirm in phase 2 |
| Sankey | **d3-sankey 0.12.3** (BSD-3) | Old but stable and small |
| Footprints | Simplified GeoJSON: one overview file plus one file per org loaded on click. Switch to **PMTiles** (single-file map tiles a static host can serve) if the overview exceeds about 5 MB | PMTiles needs tippecanoe, a system install, so I'll ask before using it |
| Data in browser | Plain JSON (nodes and edges well under 1 MB) | DuckDB-WASM is overkill at this size |

**Not recommended:**
- **Cosmograph:** `@cosmograph/cosmograph` 2.6.1 is **CC-BY-NC-4.0** (non-commercial), which clashes with an MIT repo. Its MIT engine `@cosmos.gl/graph` is built for 100k+ node GPU simulations, which we don't need, and it lacks sigma's label and interaction tooling.
- **deck.gl 9.4** (MIT): excellent, but MapLibre alone covers this scale. Keep it for a stretch "money arcs" layer (HQ-to-HQ flow arcs on the map).

### 4.4 Pipeline stack

Python 3.12 project managed with **uv** (project-local virtual environment, nothing installed system-wide). Libraries: `httpx` (with a cache), `polars` + `duckdb`, `pyarrow`, `geopandas` + `pyogrio` + `shapely`, `rapidfuzz`, `networkx` (betweenness, Louvain), `pydantic` (typed records), `typer` (one CLI command per source), `pytest` + `ruff` + `mypy`, and `anthropic` (stretch extraction). Raw downloads are cached under `data/raw/<source>/<date>/` and never committed.

---

## 5. Known gaps and how the app shows them

| Gap | Size of the problem | How the app is honest about it |
|---|---|---|
| Unrecorded partnerships | Most collaboration never appears in a filing or dataset | Isolates are listed as "no public record of a connection". The About panel says the graph is a lower bound. The suggestion form invites corrections |
| 990-N filers | About 160 of 287 core Maine orgs report no financials | Hollow nodes labeled "size unknown (990-N: gross receipts normally ≤ $50,000)" |
| 990-EZ filers | No Schedule I/R, so their grants are invisible | Badge "grants not reported on this form" |
| Schedule I threshold | Only grants over $5,000 from full 990 filers | Noted in the legend and About panel |
| Filing lag | Newest complete tax year is 2024; TY2025 is partial | Per-source "as of" badges; the year slider shades incomplete years |
| PAD-US / NCED vintage | PAD-US 4.1 (March 2025) has sources back to 2014; NCED frozen January 2025 | Maine Conserved Lands (2026) used first; each parcel shows its source and date |
| Withheld easements | Sensitive easements excluded from NCED/PAD-US; reporting is voluntary | Stated plainly; acreage totals labeled "publicly mapped" |
| Federal money via states | Forest Legacy and similar funds go to state agencies first; subawards often unreported | Sankey labels subaward coverage as partial; state agencies appear as nodes |
| Entity-resolution errors | Unavoidable for name-only sources | Only auto-accepted and hand-reviewed matches are published; precision is reported in the About panel; each edge shows how it was matched |
| National-org scale | National budgets distort a regional view | In-region size toggle; tooltips show both numbers |
| NTEE misclassification | Some orgs coded wrong or stale | Inclusion is by NTEE **or** by evidence of an edge or land |
| Text-extracted edges | LLM can misread | Dashed, labeled "from text, unverified", hidden by default until reviewed, with quote and URL shown |

---

## 6. MVP and stretch (8 to 10 evenings)

### MVP

| Evening | Deliverable |
|---|---|
| 1 | Repo scaffold (uv, ruff, pytest, typer CLI, cache layout, MIT license); BMF fetch; Maine org universe; decide on parcel-lineage reuse |
| 2 | IRS index + range-read fetcher; parse financials, Schedule I, Schedule R with the allow-list parser; tests on fixture XML |
| 3 | Footprints: Maine Conserved Lands + PAD-US easements/fee; holder extraction; simplified GeoJSON and GeoParquet |
| 4 | USAspending prime awards + subawards for Maine conservation ALNs; agency authority table |
| 5 | Entity resolution: normalizer, blocking, rapidfuzz scoring, aliases.yml, uncertain-match log, labeled set, precision report |
| 6 | Graph build: nodes/edges Parquet + JSON, MLTN coalition, PAD-US provenance edges, LTAC flag, metrics (degree, betweenness, Louvain, isolates), ForceAtlas2 layout |
| 7 | Web: linked network + map, selection and highlight, ego view, encodings, URL state |
| 8 | Web: year slider, summary panel, table view, About the data, keyboard and contrast pass |
| 9 | Sankey; suggestion form (see below); README with sources, licenses, dates, method, ER results, screenshots |
| 10 | Buffer; hand-verify findings; demo script, blurb, LinkedIn draft |

**Suggestion form:** a static site can't store answers, so the plan is a Google Form → Google Sheet (plus a QR code for the event). It asks only for organization names, the kind of link, and a public source URL, and says "please don't name individuals". A pipeline command pulls only rows you've marked `approved` into edges with `evidence_type = user_suggestion`. Nothing publishes automatically.

### Stretch (rough priority order)

1. LLM partner extraction from public annual reports and press releases (Anthropic API, key from an environment variable): every edge keeps URL + quote, is labeled "from text, unverified", and precision is measured on a labeled sample.
2. NFWF grants library (Maine rows), deduplicated against USAspending subawards.
3. Hand-curated Maine RCP memberships.
4. 990-PF private foundation grants.
5. NRCS RCPP partner lists.
6. Extend to NH + VT ("Northern New England").
7. deck.gl money arcs; PMTiles footprints.
8. ArcGIS Online "publishes public GIS data" attribute.

---

## 7. Open decisions

1. Region: **Maine** (alternatives: NH for a smaller first pass, or ME+NH+VT from the start).
2. Add the `state_local_agency` node type?
3. Use Maine Conserved Lands as the primary footprint source, with PAD-US as the cross-check?
4. ProPublica only for discovery and links, with numbers from IRS XML?
5. Suggestion form via Google Form → Sheet?
6. Default node size: national budget or in-region dollars?
7. Tooling: uv project environment only; ask before any system install (tippecanoe, GDAL CLI).

---

## Sources checked

- IRS EO BMF: https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf
- IRS Form 990 series downloads: https://www.irs.gov/charities-non-profits/form-990-series-downloads
- ProPublica Nonprofit Explorer API: https://projects.propublica.org/nonprofits/api and terms: https://www.propublica.org/datastore/api/nonprofit-explorer-api
- GivingTuesday 990 Data Infrastructure: https://990data.givingtuesday.org/
- Land Trust Accreditation Commission directory: https://landtrustaccreditation.org/directory
- PAD-US download (4.1): https://www.usgs.gov/programs/gap-analysis-project/science/pad-us-data-download ; state downloads: https://www.sciencebase.gov/catalog/item/6759abcfd34edfeb8710a004
- PAD-US 4.1 feature service (USGS): https://services.arcgis.com/v01gqwM5QqNysAAi/arcgis/rest/services/Protection_Mechanism_Category_PADUS/FeatureServer
- NCED status and FAQ: https://conservationeasement.us/ , https://conservationeasement.us/about/faqs/
- Maine Conserved Lands: https://services1.arcgis.com/RbMX0mRVOFNTdLzd/arcgis/rest/services/Maine_Conserved_Lands_All/FeatureServer
- USAspending API: https://api.usaspending.gov/docs/endpoints
- FPDS decommissioning notice: https://content.govdelivery.com/accounts/USGSA/bulletins/408f942
- NFWF Grants Library: https://www.nfwf.org/grants/grants-library
- RCP Network StoryMap: https://storymaps.arcgis.com/stories/557daa8d2f3e41c9a2257cbe62516327 ; Highstead: https://highstead.net/regional-conservation-partnerships-in-new-england
- Maine Land Trust Network: https://www.mltn.org/trusts/alphabetical/
- NRCS RCPP Maine project example: https://www.nrcs.usda.gov/state-offices/maine/working-forests-for-wildlife-and-climate-in-western-maine
- GitHub search API, ArcGIS Online search API, npm registry (library versions and licenses)
