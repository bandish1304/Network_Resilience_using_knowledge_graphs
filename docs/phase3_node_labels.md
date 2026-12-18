# Phase 3, Step 2: Node Labels and Key Properties

These node types define the Knowledge Graph. A **node** represents one record; its **label** says what kind of record it is, and its **properties** describe it. Phase 4 loaded the four core entity labels and the `Calculation` and `GeometryDataset` provenance labels into Neo4j. Phase 8 adds county-coded NOAA `StormEvent` records.

Property names below match the cleaned files unless noted otherwise. The selected identifiers and their limitations are documented in [Phase 2 identifiers](phase2_identifiers.md).

## Tower

One `Tower` node represents one cellular licensing-location record, not necessarily a distinct physical tower or an operating cell site.

| Key property | Meaning |
| --- | --- |
| `tower_id` | Identifier built from `uniq_sys_id` and `loc_num` |
| `uniq_sys_id`, `loc_num` | Source license and location identifiers |
| `callsign`, `licensee` | Source license information |
| `structure_type`, `license_status` | Source structure and license attributes, when present |
| `location` | WGS84 Neo4j point from the full-precision cleaned geometry |
| `county_geoid`, `county_name` | Assigned county identifier and name |
| `county_recorded`, `county_source`, `county_mismatch` | Recorded county and details of the computed county assignment |
| `nearby_tower_count` | Computed count of distinct other tower records within 5 miles; includes zero-neighbor towers |
| `nearby_tower_threshold_mi`, `nearby_tower_method`, `nearby_tower_calculation_id` | Threshold and calculation provenance for the stored neighbor count |
| `source_objectid` | Source layer record ID for traceability |
| `source_file`, `source_sha256` | Raw source file and its manifest checksum |

These properties identify towers and their locations for fire exposure and nearby-tower questions. Multiple records can share coordinates; they are separate records and can have zero-distance `NEAR` links.

## County

One `County` node represents one California county in the Census boundary dataset.

| Key property | Meaning |
| --- | --- |
| `county_geoid` | Five-character Census county identifier, including the state code |
| `county_name`, `county_label` | County name and display label |
| `land_area_m2`, `water_area_m2` | Source county area attributes |
| `source_file`, `source_sha256` | Raw source file and its manifest checksum |

County nodes allow results to be grouped by county, including counties with zero matching towers or facilities.

## FirePerimeter

One `FirePerimeter` node represents one CAL FIRE perimeter record from 2000 onward. It does not by itself prove a tower or facility was damaged.

| Key property | Meaning |
| --- | --- |
| `fire_id` | Identifier built from `CALFIRE-` and `source_objectid` |
| `source_objectid` | Source layer record ID |
| `fingerprint` | Content fingerprint retained to help compare source records after a re-download |
| `fire_name`, `year` | Fire name when available and recorded year |
| `alarm_date`, `containment_date` | Available source dates after cleaning |
| `agency`, `unit_id` | Source agency and unit |
| `gis_acres` | Source-reported perimeter area in acres |
| `inc_num`, `irwin_id` | Source incident identifiers when available |
| `cause_code` | Source cause code |
| `geometry_dataset_id` | Content-addressed reference to the external fire geometry dataset |
| `source_file`, `source_sha256` | Raw source file and its manifest checksum |

The source `OBJECTID` may change if the service republishes its data; the fingerprint can also change when source attributes or geometry change, so neither should be assumed to provide permanent cross-version identity. Fire polygons remain in the cleaned spatial data; see the [geometry storage design](phase3_keys_types_and_locations.md#fire-polygon-storage-design). Cause labels require verification against CAL FIRE documentation before use.

## HealthcareFacility

One `HealthcareFacility` node represents one facility record from the cleaned CDPH dataset.

| Key property | Meaning |
| --- | --- |
| `facility_id` | Source facility ID; preserve it as text to keep leading zeroes |
| `name`, `type_code` | Facility name and source facility type |
| `facility_group`, `is_core_type` | Project-derived grouping and core-type flag, not source classifications |
| `location` | WGS84 Neo4j point from the full-precision cleaned geometry |
| `county_recorded`, `county_fips_recorded` | County values recorded by the source |
| `county_source`, `county_mismatch`, `miles_outside_county` | Details and limitations of the computed county assignment |
| `nearby_tower_count` | Computed number of distinct tower records within 5 miles; includes zero-neighbor facilities |
| `nearby_tower_threshold_mi`, `nearby_tower_method`, `nearby_tower_calculation_id` | Threshold and calculation provenance for the stored count |
| `licensed_certified`, `license_status`, `data_date` | Source licensing information and snapshot date |
| `source_file`, `source_sha256` | Raw source file and its manifest checksum |

These properties support finding facility types inside or near fire perimeters and comparing their locations with nearby tower records. A facility record is not proof of service availability.

The prepared facility dataset does not contain `source_objectid`. For derived relationships, use `facility_id` as the facility source ID and retain `hcai_id` as an additional source identifier when present.

## StormEvent

One `StormEvent` node represents one NOAA Storm Events details record for California whose location type is explicitly county (`CZ_TYPE=C`). Forecast-zone (`Z`) and marine (`M`) records are excluded rather than being interpreted as county FIPS or assigned to tower coordinates.

| Key property | Meaning |
| --- | --- |
| `event_id` | Stable graph key formed from NOAA's `EVENT_ID` |
| `noaa_event_id`, `episode_id` | NOAA event identifier and associated episode identifier |
| `event_type`, `event_year` | NOAA event classification and data year |
| `begin_date_time`, `end_date_time` | Local event clock values represented as ISO-like text; may be absent for end time |
| `county_name_source`, `county_timezone` | NOAA county name and local time zone |
| `location_precision` | Always `county` for imported records |
| `source_file`, `source_sha256` | Selected annual NOAA details file and its checksum |
| `calculation_id`, `source_snapshot_id` | Import provenance and source-snapshot identity |

`StormEvent` nodes connect to `County` nodes through `AFFECTED_COUNTY`. This is a county association as coded by NOAA, not a point location, a fire-perimeter intersection, or evidence that any tower or facility was impacted.

## Provenance records

`GeometryDataset` stores the processed fire GeoPackage path, layer, CRS, and content checksum. Fire nodes reference it through `geometry_dataset_id`; full polygons stay outside Neo4j.

`Calculation` stores the exact processed inputs, their checksums, the source-manifest checksum, and the cleaning-script checksum for the imported Phase 2 county assignments. It also records NOAA source files, checksums, scope, location precision, row counts, and import status. Its `calculation_id` is stored on imported/derived relationships. The original Phase 2 execution timestamp was not retained, so the import records that limitation rather than inventing it.

## Common provenance and next steps

- Imported entity nodes retain their stable source identifiers plus `source_file` and `source_sha256`; the raw-data manifest contains the corresponding source URL and retrieval time.
- Names are descriptive properties, not identifiers. Missing source values should not be invented.
- The [keys, types, and locations design](phase3_keys_types_and_locations.md) specifies how these properties are represented. The local schema has uniqueness constraints for entity and provenance keys, and the full prepared datasets have been imported. Phase 5 materialized the wildfire spatial relationships; Phase 8 adds the NOAA county association and a separate [county-level NOAA query](../queries/noaa_storm_events.cypher).
