# Phase 7, Step 1: Setup and Run Guide

This guide covers the Windows PowerShell workflow for preparing the data, loading the Neo4j graph, running the project queries, and testing the code. Run commands from the project root (the folder containing `README.md`). The project was developed with Python 3.12; install the packages in `requirements.txt` in the same Python environment used to run its scripts.

The local Neo4j and JDK installation lives under `.local/` and is not included in source control. If `.local/neo4j-community-2026.10.2` and `.local/zulu21.54.201-ca-jdk21.0.13.1-win_x64` are not present, follow [Neo4j setup](neo4j_setup.md), including the installation and local credentials steps, before starting the database. Do not copy credentials into source files or share them.

## 1. Create a Python environment

In PowerShell at the project root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If the Python launcher is unavailable, use `python -m venv .venv` instead. If PowerShell blocks activation, run the environment's Python directly, for example:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\scripts\profile_data.py
```

Run subsequent `python` commands with the activated environment, or replace `python` with `.\.venv\Scripts\python.exe`.

## 2. Prepare the data

The scripts expect the raw source files and `data/raw/manifest.json`.

If the raw files are already available, keep them unchanged and go to the identifier/profile checks below. To download fresh source copies and regenerate the manifest, run:

```powershell
python .\scripts\download_data.py
```

This contacts the live data providers and overwrites the corresponding raw files and manifest entries. New source snapshots may have different records and checksums, so do not refresh them if you need to reproduce the documented counts without first reviewing the changes.

Profile the raw data, check its stable identifiers, then clean it into `data/processed/` and regenerate the cleaning summary:

```powershell
python .\scripts\profile_data.py
python .\scripts\check_identifiers.py
python .\scripts\clean_data.py
```

The cleaning script keeps California towers, California fires from 2000 onward, facilities with usable California locations, and California's 58 counties. It repairs invalid fire geometries, records exclusions and county-assignment caveats, and writes four GeoPackages. See the [Phase 2 cleaning summary](phase2_cleaning_summary.md) for the decisions and resulting counts.

Validate the prepared files and source checksums before connecting to Neo4j:

```powershell
python .\scripts\import_graph.py --validate-only
```

The expected prepared rows for the documented source snapshot are 1,079 towers, 58 counties, 8,878 fires, and 14,876 facilities. `--validate-only` does not modify Neo4j.

## 3. Start Neo4j and load the graph

Open a PowerShell window at the project root and start Neo4j:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start_neo4j.ps1
```

Keep that window open while running the graph commands. In a second PowerShell window at the project root, apply the schema and import the entities and county assignments:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply_schema.ps1
python .\scripts\import_graph.py
```

Then calculate and load the spatial relationships. Run these sequentially, in the listed order:

```powershell
python .\scripts\compute_tower_fire.py
python .\scripts\compute_tower_neighbors.py
python .\scripts\compute_facility_proximity.py
python .\scripts\compute_fire_counties.py
```

The scripts verify their source and processed inputs against checksums and verify the corresponding graph snapshot before writing. They use stable entity keys, `MERGE`, and in-scope relationship reconciliation for safe same-snapshot reruns. This is an upsert workflow: it does not automatically delete graph entities removed from a later source snapshot. Review [idempotency validation](phase6_idempotency_validation.md) and [count reconciliation](phase6_count_reconciliation.md) before refreshing source data.

The earlier core-only snapshot contained 24,900 nodes and 77,497 relationships, including historical calculation provenance. The existing graph also contains NOAA events and the reviewed Thomas report; its verified total is 37,048 nodes and 89,641 relationships. A fresh rebuild has fewer historical calculation records. Counts can vary when source files, preprocessing, or calculation scripts change; see the [project plan](../PROJECT_PLAN.md) and [limitations](phase6_limitations.md).

## 4. Run the competency queries

Open Neo4j Browser at `http://localhost:7474/browser/` and sign in using the local credentials described in [Neo4j setup](neo4j_setup.md). Set the query parameters:

```cypher
:param fire_id => 'CALFIRE-3293'
:param max_unexposed_count => 0
```

Open [`queries/competency_questions.cypher`](../queries/competency_questions.cypher) and run one numbered query section at a time in Neo4j Browser. The selected ID is the 2017 Thomas Fire. Change `fire_id` to another prepared fire ID to examine a different perimeter. Question 4 uses `max_unexposed_count`; set it to `null` to return all facilities in its scope or to `0` to find facilities with no nearby tower records outside the selected fire.

For the meaning and interpretation of each result, checked Thomas Fire output, and caveats, see the [Phase 5 query guide](phase5_cypher_queries.md). A geographic link or nearby tower record is not evidence of damage, outage, network coverage, or service availability.

For a separate read-only historical tower screening and what-if graph view, see the [tower screening and demo guide](tower_screening_and_demo.md). It includes a checked fire example, query parameters, integration test command, and presentation steps. Nearby towers are candidates for further assessment, not confirmed network replacements.

## 5. Run tests and spatial validation

The test suite uses Python's built-in `unittest`; pytest is not required by `requirements.txt`. Run it from the project root:

```powershell
python -m unittest discover -s tests -v
```

The documented suite covers focused cleaning, identifier/import validation, coordinate and geometry rules, spatial thresholds, stable relationship behavior, and NOAA county filtering. The tests do not require a live Neo4j database.

For the independent representative comparison against the live graph, start Neo4j with the populated graph and run:

```powershell
python .\scripts\validate_spatial_results.py
```

This validator is read-only and requires Neo4j, the matching raw manifest, and processed GeoPackages. It independently checks selected point/fire relationships, complete tower neighborhoods for one tower and one facility, one fire's county intersections, and real pairs near each distance threshold. These checks are representative, not an exhaustive audit. See [Phase 6 spatial validation](phase6_spatial_validation.md).

Stop Neo4j by pressing **Ctrl+C** in the window running `start_neo4j.ps1`. The graph data remains in `.local/`.

## 6. Add NOAA Storm Events (optional Phase 8 extension)

After the core graph is loaded and Neo4j is running, download and import NOAA's latest available annual details files:

```powershell
python .\scripts\download_noaa_storm_events.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply_schema.ps1
python .\scripts\import_noaa_storm_events.py
```

The importer includes California records explicitly coded as counties (`CZ_TYPE=C`) from 2000 onward, of all event types present at that precision. It excludes forecast-zone (`Z`) and marine (`M`) records rather than treating those codes as county FIPS. It creates `StormEvent` nodes and county-level `AFFECTED_COUNTY` relationships only; it does not create tower-level exposure. NOAA source versions, checksums, coverage, query example, and limitations are documented in the [Phase 8 NOAA guide](phase8_noaa_storm_events.md). Re-run `python -m unittest discover -s tests -v` to run the full suite.

## 7. Run the minimal fire dashboard

Install or update the requirements, including Streamlit and PyDeck:

```powershell
python -m pip install -r requirements.txt
```

Start Neo4j as in section 3 and keep it running. With the core data imported and the tower-to-fire and facility-proximity calculations completed, run the dashboard in another PowerShell window:

```powershell
python -m streamlit run app.py
```

Open the local URL printed by Streamlit, usually `http://localhost:8501`. Select a fire (the default is the 2017 Thomas Fire if it exists). The map uses the graph's linked tower and facility records plus the corresponding fire perimeter from `data/processed/fires.gpkg`; it verifies the file checksum against that fire's graph geometry reference. Map basemap tiles require internet access. If Neo4j is unavailable, the geometry file does not match, or a required calculation is missing/running, the page displays an error rather than showing incomplete results as zero.

The legend distinguishes fire perimeter, towers, and facilities inside/on or near the fire. `EXPOSED_TO` means inside/on; `NEAR` means outside and within the relationship's stored threshold (3 miles for the documented fire calculations). Counts and the table refer only to linked records. Locations are snapshots and geographic relationships do not prove damage, service loss, network coverage, or operational resilience. The dashboard selects fires only and does not display NOAA storm events; NOAA's separate county-level query is described in the [NOAA guide](phase8_noaa_storm_events.md).

For the validated snapshot, Thomas Fire displays 8 towers inside/on and 1 near, plus 2 facilities inside/on and 111 near. A separate fire with no matching links displays zeros and an explanatory message. These are counts of source records, not confirmed outage counts.

Stop Streamlit with **Ctrl+C** in its PowerShell window, then stop Neo4j with **Ctrl+C** in its own window.

## 8. Demonstrate the existing snapshot

The existing graph and matching processed files can be demonstrated without downloading, cleaning, importing, or using Gemini again. From the project root:

1. Start Neo4j as in section 3 and wait for `Started`. In a second PowerShell window, run `python -m streamlit run app.py` and open the URL it prints.
2. Select **2017 — Thomas (CALFIRE-3293)**. After the page finishes running, point out the legend and the linked-record table. The current snapshot shows 8 towers inside/on, 1 tower near, 2 facilities inside/on, and 111 facilities near.
3. Optionally select **2025 — Boggs (CALFIRE-100)** to show the no-link case: the four counts are zero and the page explains that no links were found in the completed calculations. Wait for the page to finish running after changing the selection before interpreting the displayed counts.
4. To show the graph queries, open Neo4j Browser and use section 4's Thomas Fire parameters with the numbered queries in [`competency_questions.cypher`](../queries/competency_questions.cypher). Question 4 demonstrates the facility → nearby tower → same-fire analysis; a nearby tower record is not proof of working coverage.
5. Optionally run either query in [`noaa_storm_events.cypher`](../queries/noaa_storm_events.cypher) to show county-coded events, or run [`reported_facts.cypher`](../queries/reported_facts.cypher) to show the seven reviewed Thomas report-derived facts and their source excerpts. NOAA records are county-level only. Report facts are separate from the spatial graph; no Gemini key is needed to read the saved facts.

The map uses the original processed fire GeoPackage, which must match the graph's recorded checksum; basemap tiles require internet. If Neo4j is unavailable or the geometry does not match, the dashboard displays an error rather than interpreting missing data as zero. Geographic overlap and proximity do not establish an outage, damage, coverage, or service availability. Source dates do not establish that the infrastructure existed during a historical fire. Source terms and the hosted tower dataset's acceptability remain to be confirmed before publication or submission as applicable. A presentation and screening demo script is available in the [tower screening and demo guide](tower_screening_and_demo.md).
