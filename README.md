# Network Resilience During Disasters

This project uses a Neo4j knowledge graph to explore the locations of California cellular towers, healthcare facilities, and historical wildfire perimeters. It asks which towers and facilities are inside or near past fire areas, and how close facilities are to tower records.

The results describe geographic proximity, not service availability. They do not predict outages or establish that a tower or facility was damaged or lost service.

## Project status

| Phase | Work | Status |
| --- | --- | --- |
| 1 | Define scope and download sources | Done |
| 2 | Profile and clean the data | Done |
| 3 | Design the questions and graph schema | Done |
| 4 | Build and populate the graph | Done |
| 5 | Add spatial relationships and queries | Done |
| 6 | Test and validate the graph | Done |
| 7 | Prepare documentation and demo | Run guide, summary, and demo script complete; no separate report |
| 8 | Explore NOAA, mapping, and LLM extensions | NOAA county extension and fire dashboard complete; LLM workflow optional |
| 9 | Final checks | Isolated rebuild and demo checked; source and requirements questions remain |

## Running the project

Start with the [run guide](docs/phase7_run_guide.md) for Windows setup, data preparation, Neo4j import, spatial calculations, queries, and tests. The [Neo4j setup guide](docs/neo4j_setup.md) covers installation and credentials.

For a walkthrough using the existing graph, see the [demo instructions](docs/phase7_run_guide.md#8-demonstrate-the-existing-snapshot) and [tower screening guide](docs/tower_screening_and_demo.md). The [project summary](docs/phase7_project_summary.md) brings together the datasets, schema, Thomas Fire examples, validation, and limitations.

The optional [LLM extraction workflow](docs/phase8_llm_extraction.md) uses Gemini to stage source-cited report facts for manual review before import as separate graph nodes. Seven Thomas Fire facts have been reviewed and imported; the remaining example reports are pending. The dashboard and spatial analysis do not require this workflow.

### Fire dashboard

Install the requirements and start Neo4j using the [run guide](docs/phase7_run_guide.md). Then open another PowerShell window at the project root and run:

    python -m streamlit run app.py

Select a fire to see its perimeter, linked towers and facilities, and counts. The red outline marks the fire perimeter. The legend distinguishes points inside or on the perimeter from those outside but within the recorded proximity threshold.

The dashboard requires completed spatial calculations and checks that the processed fire GeoPackage matches the geometry reference in the graph. It does not display NOAA events or establish storm exposure, damage, or outages. Basemap tiles need internet access; the local database and application do not.

## Data preparation

### Source files

The original downloads are stored in [data/raw](data/raw/), alongside a manifest recording source URLs, download dates, and checksums. The [Phase 1 inventory](docs/phase1_scope_and_data_inventory.md) describes the sources and their limitations.

To download fresh copies, run:

    python scripts/download_data.py

This overwrites the corresponding raw snapshots and manifest entries. Review the consequences first: current source data may differ from the snapshot documented here.

### Cleaning

The cleaning script leaves the raw files alone and writes separate files to [data/processed](data/processed/). It keeps California records and fires from 2000 onward, standardizes names and dates, assigns counties from locations, and retains source identifiers. It also repairs invalid fire geometries, marks missing or placeholder values as null, and excludes one facility without coordinates and one located in Oregon. Source county values are retained even when they differ from the geographic assignment.

The [data profile](docs/phase2_data_profile.md), [identifier notes](docs/phase2_identifiers.md), and [cleaning summary](docs/phase2_cleaning_summary.md) provide the details. The saved layers are checked for unique IDs, valid geometries, and a consistent coordinate reference system.

| Processed file | Records | Contents |
| --- | ---: | --- |
| [towers.gpkg](data/processed/towers.gpkg) | 1,079 | Tower records and locations |
| [fires.gpkg](data/processed/fires.gpkg) | 8,878 | Fire perimeters from 2000 onward |
| [facilities.gpkg](data/processed/facilities.gpkg) | 14,876 | Geocoded healthcare facilities |
| [counties.gpkg](data/processed/counties.gpkg) | 58 | California county boundaries |

Each GeoPackage has a matching CSV in the same folder. The CSVs open directly in VS Code and contain the attribute tables without geometry. Use the GeoPackages for maps and spatial analysis. When importing a CSV, read identifiers such as county codes as text to preserve leading zeroes.

To refresh the CSVs from the existing GeoPackages without rebuilding them:

    python scripts/clean_data.py --export-csv-only

To rerun the full cleaning process and regenerate the summary and CSVs:

    python scripts/clean_data.py

The full cleaning process overwrites the GeoPackages. This may change the fire geometry checksum stored in the graph, so follow the [run guide](docs/phase7_run_guide.md) to rebuild the graph consistently rather than running it just to start the demo.

## Graph design and import

The [competency questions](docs/phase3_competency_questions.md) guided the schema: they cover towers and healthcare facilities inside or near a selected fire, nearby tower counts, and county summaries. The design is documented in the [node definitions](docs/phase3_node_labels.md), [relationship definitions](docs/phase3_relationships.md), [keys and locations notes](docs/phase3_keys_types_and_locations.md), and [schema diagram](docs/phase3_schema_diagram.md).

Neo4j runs locally, with credentials kept in an ignored local file. The graph uses six uniqueness constraints for entity and provenance IDs, plus five indexes for commonly searched values. The [importer](scripts/import_graph.py) checks source checksums and prepared data and uses stable IDs so reruns update existing nodes rather than creating duplicates.

A small sample was tested before the full import. That test revealed a bug in the tower and facility county links; it was fixed and covered by a regression test. The full import then loaded 1,079 towers, 58 counties, 8,878 fires, and 14,876 facilities: 24,891 source records in total.

At the end of Phase 4, the graph contained 24,893 nodes, including two provenance records, and 15,955 LOCATED_IN relationships. Every tower and facility had an assigned county, and all fire records referred to the stored geometry dataset. The importer reported no rejected records or warnings, and the seven focused Python tests passed.

For example, this query finds a tower's assigned county:

    MATCH (t:Tower {tower_id: "11518-1"})-[:LOCATED_IN]->(c:County)
    RETURN t.tower_id, c.county_name

That county assignment does not establish whether the tower was affected by a fire. Neo4j also displayed two startup security warnings about X-Forward headers; those were separate from the import, and the database listeners are bound to the local computer.

## Spatial relationships and queries

The spatial calculations use the cleaned points and fire perimeters. Their results describe locations and distances, not damage, outages, or coverage.

- A tower inside or on a fire boundary receives an EXPOSED_TO relationship; one outside but within 3 miles receives a NEAR relationship. The graph has 147 tower EXPOSED_TO and 3,327 tower NEAR fire relationships.
- Tower pairs within 5 miles receive one NEAR relationship per pair. Of the 1,079 tower records, 746 have at least one nearby record, 333 have none, and the maximum nearby count is 9. These are counts of records, not necessarily distinct physical sites.
- Facilities are linked to tower records within 5 miles, whether or not a tower is exposed to a fire. There are 14,371 such links; 7,898 facilities have at least one nearby tower, and the maximum count is 11.
- Facilities inside or on a fire boundary, or outside but within 3 miles, have 49 EXPOSED_TO and 33,524 NEAR fire relationships.
- Fire polygons that overlap or touch a county polygon receive an INTERSECTS relationship. The [calculation script](scripts/compute_fire_counties.py) created 9,300 such links. All 8,878 prepared fires intersect one or more of 57 counties; a shared boundary counts as an intersection.

The [competency queries](queries/competency_questions.cypher) cover these relationships, including facilities with few or no nearby towers outside a selected fire. The [query guide](docs/phase5_cypher_queries.md) explains how to run and interpret them. In that particular query, “outside” means a tower has no EXPOSED_TO link to the selected fire; it may still be NEAR the fire and does not necessarily provide service.

For example, this query finds facilities connected to towers inside the 2017 Thomas Fire perimeter:

    MATCH (facility:HealthcareFacility)-[:NEAR]->(tower:Tower)-[:EXPOSED_TO]->(fire:FirePerimeter {fire_id: "CALFIRE-3293"})
    RETURN facility.facility_id, facility.name, tower.tower_id, fire.fire_name
    LIMIT 10

This query finds the counties touched by the same perimeter:

    MATCH (fire:FirePerimeter {fire_id: "CALFIRE-3293"})-[:INTERSECTS]->(county:County)
    RETURN fire.fire_name, county.county_name
    ORDER BY county.county_name

It returns Santa Barbara and Ventura counties. All five competency queries were run for the Thomas Fire and returned nonempty results with unique result keys: 9 towers (8 inside or on the perimeter and 1 near), 113 facilities (2 inside or on and 111 near), and counts for all 58 counties, including zeros.

The earlier core-only graph had 24,900 nodes and 77,497 relationships, including the 9,300 fire/county links. Later NOAA and report additions are described in the [project summary](docs/phase7_project_summary.md). A newer tower-to-fire calculation added a provenance node; the [idempotency validation](docs/phase6_idempotency_validation.md) explains the count comparison.

## Validation

The six validation steps covered focused tests, representative spatial comparisons, near-threshold cases, source-to-import counts, repeat runs, and documented limitations. The count review found 12,348 scope exclusions and no prepared records rejected by the full import. Repeat runs produced stable entity and relationship counts without duplicate keys or endpoint pairs.

See the [spatial validation](docs/phase6_spatial_validation.md), [count reconciliation](docs/phase6_count_reconciliation.md), [idempotency validation](docs/phase6_idempotency_validation.md), and [limitations](docs/phase6_limitations.md).

## Datasets

The source files are in [data/raw](data/raw/). They are public datasets, not simulated data; the manifest records their download sources and times.

### Cellular towers

The tower dataset contains 1,079 California locations from FCC licensing records, including coordinates, licensee, county, and structure type. The proposal refers to it as HIFLD Cellular Towers. The project uses a hosted copy rather than an official government page, so its acceptability should be confirmed with the course instructor.

Source file: [cellular_towers_CA.geojson](data/raw/towers/cellular_towers_CA.geojson)

This is not a complete list of California cell sites or antennas. A tower's UniqSysID alone is not unique: the source has 67 distinct values for 1,079 records. The project uses UniqSysID together with LocNum as its key.

### CAL FIRE historical fire perimeters

The source contains 18,047 fire perimeters from 1950 through 2025, with names, years, causes, and acres burned. The processed dataset keeps fires from 2000 onward.

Source file: [calfire_perimeters_CA.geojson](data/raw/fires/calfire_perimeters_CA.geojson)

CAL FIRE notes that some historical fires are missing. The tower data is a 2025 snapshot, so the dates do not necessarily match the fires being examined.

### Healthcare facilities

The California Department of Public Health source contains 14,878 licensed or certified facilities, including hospitals, nursing facilities, clinics, and home health agencies, with names, types, addresses, counties, and coordinates. Many records are not hospitals; the cleaned data retains and groups the facility types.

Source file: [health_facility_locations.csv](data/raw/facilities/health_facility_locations.csv)

### County boundaries

The US Census file contains national county boundaries. The cleaning process keeps California's 58 counties, which are used to assign towers and facilities and identify the counties touched by fires.

Source file: [cb_2023_us_county_500k.zip](data/raw/counties/cb_2023_us_county_500k.zip)

### NOAA Storm Events

The optional NOAA extension downloads the newest corrected annual details files from 2000 onward. It keeps California events only when NOAA identifies their location as a county (CZ_TYPE=C). In the current snapshot, 12,137 county-coded events and county links were imported across 20 event types. Another 26,149 of the 38,286 California source rows represented forecast-zone or marine locations and were excluded rather than mapped to counties without evidence.

The graph does not link storm events to towers or claim tower-level exposure. See the [NOAA guide](docs/phase8_noaa_storm_events.md) for the download and import commands, source precision, queries, and limitations.

## Remaining work

The core graph, NOAA county extension, and fire dashboard are complete, and an isolated rebuild of the saved snapshot was checked. The optional LLM workflow has one reviewed report, with two examples pending. Before publication or submission, check the CAL FIRE, CDPH, and tower-source licence terms and confirm whether the hosted tower source is acceptable.

## Folder layout

| Folder | Contents |
| --- | --- |
| [data/raw](data/raw/) | Unmodified downloaded data and manifest |
| [data/processed](data/processed/) | Cleaned GeoPackages and CSV attribute tables |
| [scripts](scripts/) | Data processing, Neo4j schema, and import scripts |
| [queries](queries/) | Reusable Cypher queries |
| [docs](docs/) | Guides, phase notes, and validation details |
| [tests](tests/) | Focused importer and spatial tests |
