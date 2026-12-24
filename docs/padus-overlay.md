# Which Maine Conserved Lands parcels are missing from PAD-US? A spatial check

PAD-US 4.1 (March 2025) carries Maine's conserved land mostly from a 2021 snapshot of Maine Conserved Lands
and from TNC Secured Areas 2022. The data-sharing view estimates the gap by acquisition year: parcels
conserved after 2021 are probably missing. This check measures the gap instead, parcel by parcel.

## Method

`scripts/padus_overlay.py`

1. Inputs: Maine Conserved Lands (12,849 parcels with geometry, current) and the PAD-US 4.1 polygons for Maine in the
   Fee, Easement and Other categories (12,839 records). Designation, Proclamation and Marine records are left
   out: they are boundaries, and a proclaimed national forest boundary covers private land inside it.
2. Both layers are reprojected to EPSG:5070 (CONUS Albers, equal area), and invalid polygons are repaired
   with `make_valid` (structure method, polygons only): 186 parcels and 407 PAD-US polygons.
3. Each parcel is intersected with every PAD-US polygon it touches. The overlapping pieces are unioned before
   measuring, so stacked PAD-US records (a fee record under an easement record) are not counted twice.
4. A parcel's PAD-US share is the covered area divided by its area. Parcels are classed as **covered**
   (share of at least 0.9), **partly covered** (0.1 to 0.9) or **missing** (below 0.1). The margins absorb
   small boundary differences between the two datasets.
5. For parcels that are not covered, the distance to the nearest PAD-US polygon is recorded, so a near miss
   (the same land drawn differently) can be told apart from land with no PAD-US record nearby.

Holder names in the output come from the network's organization and agency nodes, never from the raw holder
fields, so no individual's name is written out.

## Results (run 2026-12-24)

| Class | Parcels | Acres | Acres outside PAD-US |
|---|---|---|---|
| Covered | 11,571 | 4,351,728 | 8,670 (edge slivers) |
| Partly covered | 390 | 45,676 | 8,263 |
| Missing | 888 | 166,410 | 165,650 |

| Acquired | Covered | Partly covered | Missing |
|---|---|---|---|
| After 2021 | 44 | 29 | 449 |
| 2021 or earlier, or year unknown | 11,527 | 361 | 439 |

- Parcels conserved after 2021 account for about 140,000 acres outside PAD-US, but 44 of the 522 are already
  in it (carried by other sources, such as NCED or TNC Secured Areas).
- 800 parcels from 2021 or earlier (or with no acquisition year) are missing or partly covered, about 34,000
  acres outside PAD-US. A date filter cannot find these.
- The holders with the most acres outside PAD-US are the Maine Bureau of Parks and Lands (27,226),
  the Appalachian Mountain Club (26,770), the Maine Department of Inland Fisheries and Wildlife (24,586), the
  Forest Society of Maine (16,982) and Frenchman Bay Conservancy (16,444). Co-held acres count for each holder.

## Checks

- **Thresholds.** Moving the cutoffs to 0.05/0.95 or 0.2/0.8 changes the missing count from 888 to 861 or
  910.
- **Near misses.** Of the 888 missing parcels, 254 touch a PAD-US polygon, 106 are within 50 m, 238 are 50 to
  500 m away and 290 are farther. Touching parcels are often additions next to an existing preserve, so
  touching alone does not mean the same land.
- **Against the live service** (`scripts/check_padus_overlay.py`). For 40 random missing parcels, the PAD-US
  feature service has no Fee, Easement or Other record at a point inside any of them (3 fall inside a
  proclamation boundary). For 40 random covered parcels it has one at all 40.

## On the map

`python scripts/padus_overlay.py --web` also writes `web/public/data/padus_gap.json` (24 KB): statewide
totals, plus the class and PAD-US share of each parcel that is not fully covered. In the map legend,
"Amber outline: land PAD-US misses" draws a solid outline around missing parcels and a dotted one around
partly covered parcels. A parcel's popup gives its PAD-US status, and the Data sharing panel summarizes
the result next to the date-based estimate. The map shows only parcels with a holder in the network
(10,451 of 12,849), so some outlined gaps from the full overlay are not drawn.

## Outputs (not committed; rebuild with the script)

- `outputs/me_padus_overlay.parquet`: every parcel with its PAD-US share, class, acres outside PAD-US,
  main PAD-US source and nearest distance.
- `outputs/me_parcels_not_in_padus.gpkg`: the 1,278 missing and partly covered parcels with geometry
  (EPSG:4326), the Maine Conserved Lands ids (`OBJECTID`, `CL_UNIQUEID`), holders, interest type and
  acquisition year, ready to check against PAD-US.

## Limits

- PAD-US is the March 2025 release; records added since are not counted.
- Maine Conserved Lands outlines are not legal boundaries.
- A parcel counts as covered if any PAD-US protection record covers it, whatever that record's holder or
  interest type. A fee parcel covered only by a PAD-US easement record still counts as covered.
