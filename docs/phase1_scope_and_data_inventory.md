# Phase 1 — Scope, Data Inventory, and Risks

Completed: 2026-11-25 (core sources); NOAA extension refreshed 2026-12-04. Core raw-file checksums and retrieval times are in `data/raw/manifest.json`; NOAA details-file versions and checksums are in `data/raw/noaa_storm_events/manifest.json`. Re-create core sources with `python scripts/download_data.py` and NOAA sources with `python scripts/download_noaa_storm_events.py`.

## 1. Data inventory

| Dataset | Source | Raw file | Records | Last updated (per source) | Format / CRS | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Cellular towers | ArcGIS FeatureServer `Cellular_Towers_in_the_United_States` (account `Federal_User_Community`), filter `LocState='CA'` | `data/raw/towers/cellular_towers_CA.geojson` | 1,079 (of 24,148 national) | Layer edited 2025-08-25 | GeoJSON points, WGS84 | Downloaded |
| CAL FIRE fire perimeters | CAL FIRE ArcGIS layer `California_Historic_Fire_Perimeters` (California Fire Perimeters 1950+), filter `STATE='CA'` | `data/raw/fires/calfire_perimeters_CA.geojson` | 18,047 (years 1950–2025) | Layer edited 2026-05-22 | GeoJSON polygons, WGS84 (served as EPSG:3857) | Downloaded |
| Healthcare facilities | CDPH/CHHS "Licensed and Certified Healthcare Facility Listing" (`data.chhs.ca.gov`) | `data/raw/facilities/health_facility_locations.csv` | 14,878 | `DATA_DATE` 2026-11-23 | CSV with `LATITUDE`/`LONGITUDE` | Downloaded |
| County boundaries | US Census cartographic boundary file, 2023, 1:500k | `data/raw/counties/cb_2023_us_county_500k.zip` | National; filter to California (`STATEFP=06`) in Phase 2 | 2023 | Shapefile | Downloaded |
| NOAA Storm Events (stretch) | NOAA NCEI bulk CSV details: `https://www.ncei.noaa.gov/pub/data/swdi/stormevents/csvfiles/` | `data/raw/noaa_storm_events/StormEvents_details-ftp_v1.0_dYYYY_cYYYYMMDD.csv.gz` | 1,657,168 rows in 27 annual files; 12,137 California county-coded events retained | Current correction selected per year; latest data year 2026; retrieved 2026-12-04 | Gzipped CSV; county code joined by FIPS | Downloaded and imported; only explicit county records (`CZ_TYPE=C`) retained |

## 2. Findings that affect the design

1. **Tower identifier.** `UniqSysID` is *not* unique (67 values for 1,079 towers). `(UniqSysID, LocNum)` and `(Callsign, LocNum)` are each unique across all 1,079 rows, as is `OBJECTID`. Use a composite key such as `UniqSysID` + `LocNum` for `Tower` nodes, and keep `OBJECTID` only as a source reference.
2. **Tower coverage is limited.** Only 1,079 California records from 67 licensee systems, all with active licence status. This looks like FCC cellular-licence locations, not a full inventory of all cell sites. Describe the dataset exactly this way in the report, and do not claim it represents all California cellular infrastructure.
3. **Tower source provenance.** The layer is hosted by the `Federal_User_Community` account and not by an obviously official HIFLD page. The proposal names HIFLD Cellular Towers; cite this layer as a hosted copy of that dataset and confirm with the professor that it is acceptable.
4. **Time mismatch.** Fire perimeters span 1950–2025 but the tower layer is a 2025 snapshot, so old fires may predate current towers. **Decision: use fires from 2000 onward (`YEAR_ >= 2000`).** The raw file keeps all years; the filter is applied in Phase 2.
5. **Fire data limitation.** CAL FIRE notes that some perimeters are missing (lost records, size cutoffs, fires not yet incorporated), so counts are not complete statistics.
6. **Facilities.** 14,878 records; 14,877 have valid California coordinates; `FACID` is unique. Types include home health agencies (4,064), hospices, skilled nursing, and 414 general acute care hospitals (`GACH`). Many are administrative or service offices, so Phase 2 should select the facility types that matter for resilience (for example `GACH`, `SNF`, `FQHC`).
7. **Counties.** Towers carry a county name, facilities carry county name and FIPS, and fires have no county field. Compute fire-to-county relationships spatially using the Census boundaries.
8. **Large raw file.** The fire GeoJSON is about 285 MB. Phase 2 should simplify or subset it for processing.

## 3. Proposed operational definitions (please confirm)

These are defaults chosen before analysis. Change them now, not after seeing results.

| Term | Proposed definition |
| --- | --- |
| **Exposed (tower or facility)** | Point lies inside a fire perimeter (distance 0) for a fire in the selected period |
| **Near a fire** | Point lies outside the perimeter but within **3 miles** of it (the cutoff for the `NEAR` relationship to a fire) |
| **Nearby towers** | Other towers within **5 miles** |
| **Tower density** | Count of towers within 5 miles of a point |
| **Spatial method** | Reproject to California Albers (EPSG:3310, units in meters) to measure distances and buffers, convert to miles (1 mile = 1,609.344 m), and store and report distances in miles |

## 4. Scope decisions

- **Core datasets:** towers, fire perimeters, healthcare facilities, county boundaries.
- **Stretch:** NOAA storm events, minimal UI, small LLM extension (after the Phase 6 validation gate).
- **Out of scope:** predicting outages or failures. No outage data is available in these datasets, so results describe geographic exposure only.

## 5. Risks and open items

| Item | Status / action |
| --- | --- |
| Licence/terms | Census data is public. The CAL FIRE, CDPH, and tower layers do not state a licence in the metadata I retrieved. Check the source pages before publishing and cite all sources |
| Tower source acceptability | Confirm with the professor that this hosted HIFLD-derived layer is acceptable |
| Course rubric and deadline | Not provided to me; confirm with the professor |
| Small tower count | Acceptable for the project if described honestly; mention it as a limitation |
| Threshold choices | Confirm the proposed definitions above |

## 6. Questions for you

1. Are the proposed thresholds (inside perimeter, 3 miles near a fire, 5 miles nearby towers) acceptable?
2. ~~Which fire period should the project use?~~ **Decided: 2000 onward.**
3. Do you want to confirm the tower data source with your professor, given the limited coverage?
