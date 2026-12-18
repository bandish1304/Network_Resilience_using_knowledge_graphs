# Project Summary: Network Resilience During Disasters

## Project purpose

This California-focused prototype uses a Neo4j knowledge graph to connect cellular-tower records, historical wildfire perimeters, healthcare-facility records, county boundaries, and NOAA Storm Events reported at county resolution. Its goal is to help explore which mapped infrastructure records are inside or near historical fire perimeters, how many tower records are nearby, which counties intersect a fire perimeter, and which counties NOAA event records identify.

The analysis describes historical geographic overlap and proximity. It does not predict outages or establish damage, service availability, network coverage, or operational resilience.

## Data sources and preparation

| Dataset | Source and scope | Prepared records used |
| --- | --- | ---: |
| Cellular towers | California-filtered, FCC/licensing-derived cellular-tower layer hosted as an ArcGIS FeatureServer copy; source layer edit date 2025-08-25 | 1,079 |
| Fire perimeters | CAL FIRE California Historic Fire Perimeters; downloaded records cover 1950–2025, and the project selects `YEAR_ >= 2000` | 8,878 |
| Healthcare facilities | California Department of Public Health / California Health and Human Services licensed and certified facility listing; data date 2026-11-23 | 14,876 |
| County boundaries | 2023 U.S. Census cartographic county boundaries at 1:500,000 scale; filtered to California | 58 |
| NOAA Storm Events | NOAA NCEI bulk details files; newest correction per year for 2000–2026 | 12,137 California records explicitly coded as counties (`CZ_TYPE=C`); 20 event types |

The NOAA download contains 1,657,168 rows across 27 annual files. It includes 38,286 California rows: 12,137 county-coded events were retained and 26,149 rows coded at forecast-zone or marine precision were excluded. Other-state rows were not imported. NOAA file URLs, correction versions, retrieval time, and checksums are in `data/raw/noaa_storm_events/manifest.json`; core source details remain in `data/raw/manifest.json`.

The four core raw downloads contain 37,239 rows. Preparation keeps 24,891 core entity records and excludes 12,348 rows by scope: 9,169 pre-2000 fires, two facilities (one missing coordinates and one Oregon branch), and 3,177 non-California counties. No prepared entity rows were rejected by the documented full import. Invalid fire geometries in the selected years were repaired; county mismatches and nearest-county assignments were retained with their method and flags. Detailed arithmetic is in the [count reconciliation](phase6_count_reconciliation.md).

## Knowledge graph schema

The graph has four core source-entity labels plus the NOAA `StormEvent` extension:

- **`Tower`** — one cellular licensing-location record, keyed by `tower_id`.
- **`FirePerimeter`** — one prepared CAL FIRE perimeter, keyed by `fire_id`; full polygons stay in the processed GeoPackage and are referenced by content-addressed ID.
- **`HealthcareFacility`** — one prepared facility record, keyed by `facility_id`.
- **`County`** — one California county, keyed by `county_geoid`.
- **`StormEvent`** — one NOAA California event explicitly coded at county resolution, keyed by a namespaced `EVENT_ID`.

Two provenance labels support traceability: **`Calculation`** records methods, input checksums, thresholds, and run status; **`GeometryDataset`** identifies the processed fire polygon file and checksum.

Relationships describe source-record county assignment and computed spatial connections:

| Relationship | Meaning |
| --- | --- |
| `Tower` / `HealthcareFacility` → `LOCATED_IN` → `County` | Prepared point-to-county assignment, with method and relevant mismatch details |
| `FirePerimeter` → `INTERSECTS` → `County` | Fire and county polygons overlap or touch |
| `Tower` / `HealthcareFacility` → `EXPOSED_TO` → `FirePerimeter` | Point is inside or on the fire perimeter |
| `Tower` / `HealthcareFacility` → `NEAR` → `FirePerimeter` | Point is outside and within 3 miles of the perimeter |
| `Tower` → `NEAR` → `Tower` | Other tower record is within 5 miles; stored once per canonical pair |
| `HealthcareFacility` → `NEAR` → `Tower` | Tower record is within 5 miles of the facility |
| `StormEvent` → `AFFECTED_COUNTY` → `County` | NOAA explicitly codes the event at county resolution; not a point location or tower-level exposure |

Distance calculations use EPSG:3310 and report miles. Computed relationships store method, calculation provenance, source endpoint identifiers, and distances and thresholds where applicable. See the [schema and relationship definitions](phase3_relationships.md) and [node labels](phase3_node_labels.md).

After the optional Thomas Fire report import, the verified graph contains **37,048 nodes**: 24,891 core source entities, 12,137 NOAA storm events, 11 calculation records, one geometry-dataset record, one report, and seven report-derived facts. It contains **89,641 relationships**: 15,955 `LOCATED_IN`, 9,300 `INTERSECTS`, 196 `EXPOSED_TO`, 52,046 `NEAR`, 12,137 `AFFECTED_COUNTY`, and seven `HAS_REPORTED_FACT`.

## Example questions and results

Five reusable parameterized Cypher queries are in [`queries/competency_questions.cypher`](../queries/competency_questions.cypher). They answer:

1. Which towers are inside or near a selected fire?
2. How many other tower records are within 5 miles of each exposed tower?
3. Which healthcare facilities are inside or near a selected fire?
4. Which facilities have few or no nearby tower records outside that fire perimeter?
5. How many exposed tower and facility records are assigned to each county?

For the 2017 Thomas Fire (`CALFIRE-3293`), the checked queries returned:

- **9 towers** inside or near the perimeter: 8 inside/on and 1 within 3 miles outside.
- **8 exposed towers** for the neighbor-count query; their nearby-tower counts ranged from 0 to 4.
- **113 facilities** inside or near the perimeter: 2 inside/on and 111 within 3 miles outside.
- Of those 113 facilities, **71** had zero nearby tower records outside the selected perimeter and **42** had one.
- **All 58 counties** in the county summary, including zero-count counties; the results counted 8 exposed towers and 2 exposed facilities.

These are results for prepared geographic records and configured thresholds, not verified outage or coverage findings. Query interpretation and parameters are documented in the [Phase 5 query guide](phase5_cypher_queries.md).

## Validation evidence

- The full Python `unittest` suite passes **41 tests**, covering cleaning, identifiers, import validation, geometry and coordinate rules, threshold boundaries, relationship reconciliation, NOAA county filtering, dashboard data safeguards, and report extraction validation.
- The independent spatial validator recalculates selected point/fire distances and containment directly with Shapely, checks the complete tower-neighbor sets for one tower and one facility, and compares one fire's county intersections. The sampled graph types, distances, source IDs, thresholds, and counts matched.
- Eight real graph pairs just inside or outside the 3-mile and 5-mile cutoffs matched the expected link/no-link outcomes across all four proximity families.
- Source, prepared, and imported counts reconcile. Rerunning the full importer and spatial loaders preserved relationship totals and created no duplicate stable keys or same-type endpoint pairs. A new calculation-script version added one distinct provenance node on its first run; its second run did not add further nodes or relationships.
- On 2026-12-06, an isolated rebuild from the saved raw snapshots matched the existing GeoPackage records and the graph's stable entity and relationship properties. All five Thomas Fire competency-query counts and representative spatial checks matched. Historical calculation records account for the difference between the rebuilt and existing node totals; see the [Phase 9 results](../PROJECT_PLAN.md).

The spatial comparison is representative, not a full independent recomputation of every graph relationship. Full samples and count comparisons are recorded in the [spatial validation](phase6_spatial_validation.md), [count reconciliation](phase6_count_reconciliation.md), and [idempotency validation](phase6_idempotency_validation.md) documents.

The NOAA county summary returned 12,137 `AFFECTED_COUNTY` links across 58 counties and 20 event types. San Bernardino had the most county-coded records (1,472), followed by San Diego (991) and Riverside (823). An idempotent rerun preserved the total graph at 37,040 nodes and 89,634 relationships, with no duplicate NOAA event IDs or event/county pairs and no NOAA-to-tower relationships. These are NOAA-reported county associations, not point-level impact findings. See the [Phase 8 NOAA guide](phase8_noaa_storm_events.md) and [NOAA Cypher queries](../queries/noaa_storm_events.cypher).

The optional Streamlit fire dashboard displays a selected fire perimeter alongside linked tower and facility records and counts. The Thomas Fire page reproduced the 8 inside/on and 1 near towers, plus 2 inside/on and 111 near facilities. The page labels these as geographic screening results, not outages, and verifies that the local fire geometry matches the graph. See the [dashboard run instructions](phase7_run_guide.md#7-run-the-minimal-fire-dashboard).

The optional Gemini workflow extracted seven Thomas Fire facts from a user-saved CAL FIRE incident page. The source excerpts were checked, the user approved the import, and a repeat import produced no duplicate report or fact nodes. These report-derived claims are kept separate from the authoritative spatial graph; more report examples remain pending. See the [LLM extraction guide](phase8_llm_extraction.md).

## Limitations and interpretation

- The 1,079 tower records are not a complete California cell-site inventory; some records share coordinates and do not necessarily represent distinct physical sites.
- NOAA `AFFECTED_COUNTY` links exist only for county-coded records. Forecast-zone and marine records are excluded; the 2026 data year is the current, potentially incomplete year and recently reported events may not yet be present.
- CAL FIRE historical perimeter records may be incomplete. Tower and facility snapshots do not establish that assets existed at the time of a past fire.
- Facility data includes many types beyond hospitals and retains 338 records flagged with inactive license status. Filter facility type and status when the question requires it.
- The analysis uses point locations, mapped perimeters, generalized 2023 county boundaries, and straight-line projected distances. It does not model terrain, radio propagation, service coverage, network topology, backup power, road access, fire intensity, or event progression.
- The 3-mile and 5-mile thresholds are screening rules, not empirically calibrated outage or resilience thresholds. Results close to a threshold may be sensitive to source-location and boundary accuracy.
- Source terms for tower, CAL FIRE, and CDPH data were not verified in the project inventory and should be checked before publication or redistribution.
- The graph describes geography, not damage, outage, redundancy, or available communications service. Absence of a relationship is meaningful only for a complete calculation using matching inputs.

The complete limitation register is in [Phase 6 limitations](phase6_limitations.md). The [Phase 7 run guide](phase7_run_guide.md) includes setup, query and test commands and a [walkthrough for the existing demo](phase7_run_guide.md#8-demonstrate-the-existing-snapshot).
