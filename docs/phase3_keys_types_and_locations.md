# Phase 3: Keys, Property Types, Missing Values, and Locations

This document defines the graph representation and its data rules. The corresponding constraints are installed, and Phase 4 imported the prepared nodes and county assignments. Phase 5 has since materialized the designed spatial relationships, including fire/county intersections.

## Unique node keys

| Label | Key | Example | Important detail |
| --- | --- | --- | --- |
| `Tower` | `tower_id` | `11518-1` | Combines the source license ID and location number. |
| `County` | `county_geoid` | `06037` | Store as text so the leading zero is preserved. |
| `FirePerimeter` | `fire_id` | `CALFIRE-2364` | Based on the source `OBJECTID`, which could change if the layer is republished. |
| `HealthcareFacility` | `facility_id` | `010000001` | Store the source `FACID` as text so leading zeroes are preserved. |

Within each label, the key must be present, nonblank, and unique. The local Neo4j schema has a uniqueness constraint for each key. The importer must still validate presence and format because a uniqueness constraint alone does not require every node to have the property. Import by label and key so re-importing the same snapshot updates the existing node instead of creating a duplicate.

Fire IDs and fingerprints are snapshot-dependent: a changed source ID, attributes, or geometry can require reconciliation before a later import. Neither should be assumed to provide permanent cross-version identity.

## Node property types

The following are planned Neo4j types. Source field names match the cleaned GeoPackages unless stated otherwise. The lists cover the key properties selected in [node labels and key properties](phase3_node_labels.md).

| Label | Type | Properties |
| --- | --- | --- |
| `Tower` | String | `tower_id`, `callsign`, `licensee`, `structure_type`, `license_status`, `county_recorded`, `county_source`, `nearby_tower_method`, `nearby_tower_calculation_id` |
| `Tower` | Integer | `uniq_sys_id`, `loc_num`, `source_objectid`, `nearby_tower_count` |
| `Tower` | Float | `nearby_tower_threshold_mi` |
| `Tower` | Boolean | `county_mismatch` |
| `Tower` | Point | `location` |
| `County` | String | `county_geoid`, `county_name`, `county_label` |
| `FirePerimeter` | String | `fire_id`, `geometry_dataset_id`, `fingerprint`, `fire_name`, `agency`, `unit_id`, `inc_num`, `irwin_id` |
| `FirePerimeter` | Integer | `source_objectid`, `year`, `cause_code` |
| `FirePerimeter` | Float | `gis_acres` |
| `FirePerimeter` | Date | `alarm_date`, `containment_date` |
| `HealthcareFacility` | String | `facility_id`, `name`, `type_code`, `facility_group`, `county_recorded`, `county_fips_recorded`, `county_source`, `licensed_certified`, `license_status` |
| `HealthcareFacility` | String | `nearby_tower_method`, `nearby_tower_calculation_id` |
| `HealthcareFacility` | Integer | `capacity`, `nearby_tower_count` |
| `HealthcareFacility` | Float | `nearby_tower_threshold_mi`, `miles_outside_county` |
| `HealthcareFacility` | Boolean | `is_core_type`, `county_mismatch` |
| `HealthcareFacility` | Float | `miles_outside_county` |
| `HealthcareFacility` | Date | `data_date` |
| `HealthcareFacility` | Point | `location` |

`location` is a new graph property built from the cleaned point geometry; the cleaned `lat` and `lon` columns are not required as separate graph properties. Project-derived fields such as `facility_group` and `is_core_type` must not be presented as source classifications. Date strings from the cleaned files must be parsed as dates, not stored as arbitrary text.

## Relationship property types and identity

| Property | Type | Applies to |
| --- | --- | --- |
| `method` | String | Every computed relationship |
| `calculation_id` | String | Every computed relationship; refers to a persisted calculation record |
| `distance_mi` | Float | `NEAR`, `EXPOSED_TO`, and nearest-county assignments |
| `threshold_mi` | Float | `NEAR`, using the actual threshold for that calculation |

The methods and provenance requirements are described in [relationship definitions](phase3_relationships.md#what-computed-relationships-will-store). County assignment and mismatch details remain available on the point node, and the relationship method distinguishes polygon matching from nearest-county assignment.

For a given current dataset and rule, identify a relationship by its type and endpoint keys. For tower-to-tower `NEAR`, use one canonical endpoint order and query in both directions. Re-imports must not add duplicates. When rules, thresholds, or inputs change, reconcile or rebuild affected links so stale relationships are not treated as current; retain calculation records for traceability. The implementation and validation of this behavior are later work.

## Missing and invalid values

- **Required key or point location missing:** do not create or merge the node; report the record and reason in the import results. Do not invent identifiers or coordinates.
- **Optional value missing or deliberately cleared by cleaning:** omit that property from the Neo4j node or relationship. Neo4j does not store a property with a `null` value. On re-import, remove a previously stored optional property when the new snapshot says it is missing, so stale values do not remain.
- Preserve `false` and numeric zero as actual values; they are not missing. Do not write strings such as `"null"` or `"unknown"` in place of missing data.
- Reject and report malformed IDs, non-finite/out-of-range coordinates, invalid dates, and values incompatible with their declared types rather than silently converting them. The cleaned files remain available for investigation.
- A missing relationship or property does not by itself mean no exposure, no nearby tower, or zero distance. Zero-count answers require a completed and validated calculation for the selected scope.

## Location representation

- For each tower and facility, build `location` as a WGS84 Neo4j point from the full-precision cleaned geometry's longitude and latitude, for example `point({longitude: ..., latitude: ...})`. Do not use the rounded display columns for spatial analysis.
- Check that coordinates are finite and valid longitude/latitude values before import. The cleaned point geometries use EPSG:4326; the Neo4j point stores geographical coordinates, not miles.
- For point-to-perimeter and other project spatial calculations, use the cleaned geometries and the documented projected CRS EPSG:3310, then convert meters to miles. The tower-to-fire and facility-to-fire `NEAR` thresholds are 3 miles; tower-to-tower and facility-to-tower `NEAR` thresholds are 5 miles.
- County and fire polygon geometry remains in the cleaned spatial files for these calculations. Fire geometry references are specified below; the county geometry representation remains to be finalized.

## Fire polygon storage design

The graph stores fire attributes and a **geometry reference**, not the full polygon. The importer creates a content-addressed `GeometryDataset` record with the processed file path, layer, CRS, and SHA-256; each `FirePerimeter` references its `dataset_id` through `geometry_dataset_id`. The full cleaned polygons remain in `data/processed/fires.gpkg`, layer `fires`, in EPSG:4326. The current layer contains 8,878 rows with unique, nonmissing `fire_id` values and no null, empty, or invalid geometries.

| Fire node property | Type | Purpose |
| --- | --- | --- |
| `fire_id` | String | Identifies the fire record within the selected geometry dataset. |
| `geometry_dataset_id` | String | Identifies a persisted dataset record containing the geometry file location, layer name, CRS, and a checksum or version of the processed file. |

During spatial analysis, resolve `geometry_dataset_id` to its dataset record, open the referenced GeoPackage layer, and select the **single** geometry with the node's `fire_id`. The dataset record identifies the exact processed file, including its checksum; the path alone is insufficient because cleaning can overwrite the file. The raw source file and checksum are retained on each fire node.

Before using a geometry, verify the dataset version or checksum, layer, CRS, and that exactly one valid, nonempty geometry matches the fire ID. If the file is missing, has changed, or the match is missing or ambiguous, report an error and do not produce a spatial result. Do not silently use a different geometry or an older relationship. If a cleaned dataset changes, create a new dataset record, reconcile fire IDs, and recompute affected relationships.

GeoPandas/Shapely will use the full cleaned geometry for intersection and distance calculations, with the calculation provenance described in [relationship definitions](phase3_relationships.md#what-computed-relationships-will-store). A bounding box or simplified shape, if added later for display or candidate filtering, is not a substitute for the full polygon when determining exposure.

## Next implementation steps

The uniqueness constraints and query indexes are applied, and the importer has loaded the prepared nodes and county assignments with provenance. In Phase 5, calculate the remaining spatial relationships and store their `method`, `calculation_id`, distances, and thresholds as applicable; validate the resulting graph and calculation records in Phase 6.
