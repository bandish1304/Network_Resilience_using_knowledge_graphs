# Phase 3, Step 3: Knowledge Graph Relationships

A relationship is a connection between two nodes. The arrows show the stored direction; a query can follow a relationship in either direction. Phase 4 created the computed `LOCATED_IN` links for towers and healthcare facilities. Phase 5 added the fire/county, tower-to-fire, tower-to-tower, and facility-to-tower/fire spatial links.

## County connections

| Relationship | Meaning |
| --- | --- |
| `(:Tower)-[:LOCATED_IN]->(:County)` | The cleaned tower record was assigned to this county using its location. |
| `(:HealthcareFacility)-[:LOCATED_IN]->(:County)` | The cleaned facility record was assigned to this county using its location, or the nearest county for the flagged exceptions. |
| `(:FirePerimeter)-[:INTERSECTS]->(:County)` | The fire perimeter and county boundary intersect spatially; a perimeter can intersect more than one county. |
| `(:StormEvent)-[:AFFECTED_COUNTY]->(:County)` | NOAA explicitly codes the Storm Event record at county/parish resolution; this does not imply a point location or tower-level exposure. |

`INTERSECTS` is created when the cleaned fire and county polygons overlap or touch, including a shared boundary. It has no distance threshold and describes a geographic connection, not necessarily where a fire started. It replaces the plan's example `OCCURRED_IN`, which could suggest a more precise event location than the data supports. For point-to-county relationships, keep the cleaned record's county assignment method and mismatch flags visible; a nearest-county assignment is not the same as being inside that county.

## Fire exposure and proximity

| Relationship | Meaning |
| --- | --- |
| `(:Tower)-[:EXPOSED_TO]->(:FirePerimeter)` | The tower location is inside or on the fire perimeter. |
| `(:HealthcareFacility)-[:EXPOSED_TO]->(:FirePerimeter)` | The facility location is inside or on the fire perimeter. |
| `(:Tower)-[:NEAR]->(:FirePerimeter)` | The tower location is outside the perimeter but within the selected fire-proximity distance. |
| `(:HealthcareFacility)-[:NEAR]->(:FirePerimeter)` | The facility location is outside the perimeter but within the selected fire-proximity distance. |

For these planned relationships, `distance_mi` represents the shortest distance from the point to the perimeter **area**, in miles. It is zero for a point inside or on the boundary. `method` records how the relationship was calculated; the required provenance and property details are specified below. A point inside a perimeter is classified as `EXPOSED_TO`, not also as `NEAR` that same perimeter.

## Nearby infrastructure

| Relationship | Meaning |
| --- | --- |
| `(:Tower)-[:NEAR]->(:Tower)` | Two different tower records are within the selected tower-proximity distance of each other. |
| `(:HealthcareFacility)-[:NEAR]->(:Tower)` | A tower record is within the selected tower-proximity distance of a facility. |

For these links, `distance_mi` is the point-to-point distance in miles, and `method` describes the calculation. Store one `NEAR` relationship per unordered tower pair in a consistent direction; queries must consider both directions and count distinct neighbors, excluding the starting tower. Different records at the same coordinates can be neighbors at distance zero; counts are records, not necessarily distinct physical sites.

Tower-to-tower distance uses EPSG:3310 and an inclusive 5-mile threshold. Store one edge from the lexicographically smaller `tower_id` to the larger one. `Tower.nearby_tower_count` stores the number of distinct other tower records within the threshold; it counts incoming and outgoing `NEAR` edges and includes zero-neighbor towers. The count also stores `nearby_tower_threshold_mi`, `nearby_tower_method`, and `nearby_tower_calculation_id`.

Facility-to-tower proximity also uses EPSG:3310 and an inclusive 5-mile threshold. It links every facility to all tower records within that distance, not just towers already exposed to a fire; graph queries can follow those links and then inspect each tower's fire relationships. `HealthcareFacility.nearby_tower_count` stores its number of distinct nearby tower records, including zero. The count stores the same threshold, method, and calculation ID properties as the tower counts.

## Source data and computed relationships

The source files contain records, coordinates, polygons, and county attributes, but none of the relationships defined above are supplied as ready-made graph links. **All of these planned links are computed:**

| Relationship | Inputs and calculation |
| --- | --- |
| Tower or facility `LOCATED_IN` county | Use the county assignment in the cleaned point record. Phase 2 assigned it using point-in-county polygon matching, with a nearest-county fallback for points outside a polygon. |
| Fire perimeter `INTERSECTS` county | Test the cleaned fire and county polygons for intersection. |
| NOAA Storm Event `AFFECTED_COUNTY` | Preserve the NOAA details row's county code only when `CZ_TYPE=C`; zero-pad `CZ_FIPS` and join to the matching California county GEOID. Do not spatially infer an event point or link the event to towers. |
| Tower or facility `EXPOSED_TO` fire | Test whether the cleaned point is inside or on the cleaned fire polygon. |
| Tower or facility `NEAR` fire | Measure shortest point-to-polygon-area distance; create the link only for points outside the polygon within the selected fire threshold. |
| Tower `NEAR` tower | Measure the distance between two different tower records and compare it with the selected tower threshold. |
| Facility `NEAR` tower | Measure point-to-point distance and compare it with the approved 5-mile facility-to-tower threshold. |

Recorded county names and FIPS codes are source attributes, not the basis for these `LOCATED_IN` links. The cleaned assignment may differ from them; the facility nearest-county fallback is an assignment, not a claim that the point is physically inside the county.

## What computed relationships will store

Each computed relationship should carry the following properties. Imported county-assignment links already have their `method` and `calculation_id`; Phase 5 links will use the same provenance design:

| Property | Meaning |
| --- | --- |
| `method` | A specific calculation rule. `point_within_county` and `nearest_county` are used on imported county-assignment links; `polygon_intersection` is used for fire/county links; other spatial methods are stored on their Phase 5 links. |
| `calculation_id` | Reference to a persisted record describing the calculation and its inputs. |
| `source_*` | Source endpoint identifiers retained by spatial calculations. Fire/county links store `source_fire_objectid` and `source_county_geoid`. |
| `distance_mi` | Measured distance in miles for `NEAR` and `EXPOSED_TO` relationships; also retain the distance to the chosen county for a nearest-county assignment. |
| `threshold_mi` | Actual distance threshold used for a `NEAR` relationship; omit for non-threshold relationships. |

For `LOCATED_IN`, retain the assignment method (`polygon` or `nearest`) and county mismatch information from the cleaned record. Phase 2's polygon assignment used the `within` predicate; its nearest fallback used EPSG:3310 distances and a one-mile facility cutoff. A point on a county boundary is not included by `within` and may use that fallback. Preserve this distinction rather than describing every assignment as point-in-polygon.

For NOAA `AFFECTED_COUNTY`, store `method=noaa_county_location`, the NOAA source event ID and county FIPS/name, `source_cz_type=C`, `location_precision=county`, and the active `calculation_id`. This is a source-coded county association, not a spatial calculation; it has no distance or exposure threshold.

Each `calculation_id` must resolve to a persistent calculation record containing the input dataset names and versions or checksums, source manifest references, cleaning and calculation script/version, software versions, CRS, units, thresholds and boundary rules where applicable, run time, scope, and completion status. The importer records the Phase 2 county-assignment inputs, checksums, manifest, and script in a `Calculation` node; it explicitly notes that the original processing timestamp was not captured. The existing [raw manifest](../data/raw/manifest.json) provides source URLs, retrieval times, and checksums.

For distance calculations, use the cleaned geometries and a documented projected CRS, convert meters to miles, and retain enough precision for threshold comparisons. Fire calculations use the cleaned perimeters, including repairs documented in the [cleaning summary](phase2_cleaning_summary.md). The approved thresholds are 3 miles for tower-to-fire and facility-to-fire `NEAR`, and 5 miles for tower-to-tower and facility-to-tower `NEAR`.

The graph materializes `LOCATED_IN` from cleaned county assignments, fire-to-county `INTERSECTS`, tower-to-fire `EXPOSED_TO`/`NEAR` links, tower-to-tower `NEAR` links, facility-to-tower/fire proximity, and NOAA `AFFECTED_COUNTY` links for rows whose source location type is explicitly county (`CZ_TYPE=C`). NOAA zone (`Z`) and marine (`M`) records are not converted to county links, and NOAA events are never connected to towers by this calculation. The importer and calculation scripts use `MERGE` and reconcile prior links in their scope. Fire/county intersection testing produced 9,300 `INTERSECTS` links: all 8,878 prepared fires intersect at least one of 57 counties. Tower-to-fire uses `point_covered_by_fire` for inside/boundary points and `point_to_fire_distance` for points outside but within 3 miles; it produced 147 `EXPOSED_TO` and 3,327 `NEAR` links. Tower-to-tower uses `point_to_point_distance` with the 5-mile threshold; it produced 824 links. Facility-to-tower uses the same point-to-point method and 5-mile threshold; it produced 14,371 links. Facility-to-fire produced 49 `EXPOSED_TO` and 33,524 `NEAR` links using the 3-mile threshold. Each facility-to-tower count includes all towers in range, with existing tower fire links available for identifying exposed towers. When inputs, thresholds, or methods change, rebuild or reconcile affected relationships so old links cannot silently remain as current results.

## How these connections answer the questions

- **Fire and tower exposure:** follow a tower's `EXPOSED_TO` or `NEAR` relationship to a selected fire.
- **Nearby towers:** follow `NEAR` from an exposed tower to other tower records, in either direction.
- **Facility exposure:** follow a facility's `EXPOSED_TO` or `NEAR` relationship to a fire.
- **Nearby towers outside that fire:** combine facility-to-tower proximity with the tower's location relative to that same fire.
- **County counts:** combine fire-exposure connections with tower or facility county assignments. Start from the county list when including counties with zero matches.

## Important limits and remaining decisions

- A 3-mile threshold is approved for tower-to-fire and facility-to-fire `NEAR` relationships; 5 miles is approved for tower-to-tower and facility-to-tower `NEAR` relationships.
- A missing relationship alone does not prove a tower is outside a fire or that a facility has zero nearby towers. Those conclusions require complete and validated spatial calculations for the selected scope.
- Historical fire perimeters are compared with tower and facility snapshots; the graph cannot establish that the infrastructure existed at the time, was damaged, or lost service. Nearby tower records do not establish coverage or availability.
- The [keys, types, and locations design](phase3_keys_types_and_locations.md) specifies property types. The [Phase 5 Cypher query guide](phase5_cypher_queries.md) documents queries for the competency questions. Phase 6 validation is complete; representative results and known limitations are recorded in the [spatial validation](phase6_spatial_validation.md) and [limitations](phase6_limitations.md) documents.
