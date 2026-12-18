# Local Neo4j setup

The project has a local, portable installation of Neo4j Community Edition 2026.10.2 and Azul Zulu JDK 21 under `.local/`. No Windows service or system-wide Java installation was added. The full prepared datasets are loaded: 1,079 towers, all 58 counties, 8,878 fires, and 14,876 healthcare facilities. Tower-to-fire, tower-to-tower, facility proximity, and fire/county intersections are loaded.

The local Neo4j configuration binds HTTP and Bolt to `127.0.0.1`, requires authentication, and disables Neo4j usage reporting and fleet discovery. The `.local/` directory, which contains the database, configuration, and local credentials, is ignored by Git. The local credentials file is `.local/neo4j-credentials.env`; its Windows ACL is restricted to the current user, Administrators, and SYSTEM. Git ignore is not access control; on a shared computer, ensure your Windows account and project folder permissions are appropriately restricted.

## Start the database

Open PowerShell in the project folder and run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start_neo4j.ps1
```

Keep that window open. Wait until the console says `Started`, then open `http://localhost:7474/browser/`. Bolt is available at `bolt://localhost:7687`. To stop Neo4j, press **Ctrl+C** in the PowerShell window; database files remain in `.local/`.

The execution-policy option applies only to this PowerShell process; it does not change the system policy. If either port is already in use, stop or reconfigure the conflicting application before starting Neo4j.

## First login and credentials

The initial `neo4j` password was changed during setup, and an authenticated `RETURN 1 AS value` query succeeded. A randomly generated password is stored only in `.local/neo4j-credentials.env`; it is not included in source-controlled files or this documentation.

To connect later, start Neo4j, open `http://localhost:7474/browser/`, and use username `neo4j` with the password in the local credentials file. Keep the password private; do not paste it into chat or command history. You can practice changing it after connecting by running `ALTER CURRENT USER SET PASSWORD FROM 'current-password' TO 'new-password';` in Neo4j Browser, then updating the password entry in `.local/neo4j-credentials.env`.

For future application code, provide credentials via environment variables such as `NEO4J_URI`, `NEO4J_USER`, and `NEO4J_PASSWORD`, or a locally protected ignored file. Never commit credentials. Restrict access to any file containing credentials; `.gitignore` alone does not protect it from other local users.

## Apply graph constraints and indexes

Start Neo4j, open a second PowerShell window in the project folder, and run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply_schema.ps1
```

The script reads the password from the protected local credentials file without displaying it, then applies the idempotent definitions in `scripts/schema.cypher`. Six uniqueness constraints protect the four entity keys and the `Calculation` and `GeometryDataset` provenance records. Neo4j automatically creates backing indexes for these constraints; additional indexes cover fire year, facility group/type, and tower/facility point locations used by filtering and spatial lookups.

To inspect the resulting schema in Neo4j Browser, run `SHOW CONSTRAINTS;` and `SHOW INDEXES;`. Wait for index state `ONLINE` before relying on indexed queries.

## Import the prepared data

The importer validates all four processed GeoPackages, checks the raw-source checksums against `data/raw/manifest.json`, and uses the protected local credentials file. First validate without changing Neo4j:

```powershell
python .\scripts\import_graph.py --validate-only
```

The initial sample was loaded with the following command; it can be rerun safely to upsert the same sample:

```powershell
python .\scripts\import_graph.py --limit-per-label 25
```

This keeps every county and imports at most 25 towers, fires, and facilities. The limited sample takes the first rows in each prepared file, not a random or statistically representative sample. It was inspected: 135 total nodes, including the calculation and geometry-dataset provenance records, and 50 `LOCATED_IN` links. Each sample tower and facility has one link to its matching county; source file/checksum metadata is present, and all fire geometry references resolve to the external fire GeoPackage record. Repeating the sample import left the counts unchanged. To load or refresh the complete snapshot after reviewing the sample, run `python .\scripts\import_graph.py`. The full import is complete: it validated 24,891 source rows and upserted 24,893 nodes (including two provenance records) and 15,955 `LOCATED_IN` links. No records were rejected and the importer emitted no warnings. `MERGE` uses each documented stable key; each batch is transactional, and rerunning converges on the same nodes and `LOCATED_IN` links. Missing optional properties are cleared on update. The importer treats the GeoPackage date sentinel `NaT` as missing; other malformed dates fail validation. This is an upsert, not a deletion of records removed from a later source snapshot; reconcile source-version changes before treating older nodes as current.

The initial import materializes county assignments already stored in the cleaned files, with `method`, `calculation_id`, and nearest-county distance where applicable. Tower-to-fire, tower-to-tower, facility, and fire/county relationships are calculated separately using the prepared geometries. Fire polygons remain outside Neo4j; each fire node references a content-addressed `GeometryDataset` record.

## Calculate tower-to-fire relationships

The Phase 5 script reads the full tower points and fire polygons from the processed GeoPackages, verifies their source IDs and geometry dataset reference against Neo4j, and projects them to EPSG:3310 for distance calculations. It creates `EXPOSED_TO` when a tower point is inside or on a fire polygon, and `NEAR` when the point is outside but no more than 3 miles from the polygon. The 3-mile threshold applies to tower-to-fire relationships; it does not set thresholds for other proximity analyses.

With Neo4j running, execute:

```powershell
python .\scripts\compute_tower_fire.py
```

Each relationship records its method, calculation ID, distance in miles, and source tower/fire IDs. `NEAR` also records `threshold_mi`; `EXPOSED_TO` has distance zero and counts boundary points as exposed. The calculation record stores input checksums, the fire geometry dataset reference, CRS, threshold, boundary rule, software versions, and completion counts. Rerunning recomputes these tower-to-fire relationship types for each tower, replacing stale links without duplicating them.

The completed calculation produced 147 `EXPOSED_TO` and 3,327 `NEAR` relationships across 1,079 towers and 8,878 fires. It uses EPSG:3310 for distances. Neo4j verification found no `NEAR` distance above its threshold, no nonzero `EXPOSED_TO` distance, no duplicate tower/fire pairs, and no missing calculation or source-ID properties. A repeat run preserved the relationship counts.

## Calculate nearby towers and density

The Phase 5 tower-neighbor script reads and validates the full tower dataset, then projects points to EPSG:3310 and measures point-to-point distances. It uses the approved inclusive threshold of 5 miles.

With Neo4j running, execute:

```powershell
python .\scripts\compute_tower_neighbors.py
```

For each unordered pair of different tower records within 5 miles, the script stores one `NEAR` relationship directed from the lexicographically smaller `tower_id` to the larger one. Relationship properties include the method, exact distance, threshold, calculation ID, and both source IDs.

Each tower also stores `nearby_tower_count`, the number of distinct other tower records within the threshold. This count includes both incoming and outgoing `NEAR` links and is zero for towers without neighbors; it does not count the tower itself. Different records at identical coordinates remain separate neighbors and may have distance zero. The count stores its threshold, method, and calculation ID as well.

The completed calculation created 824 canonical pairs. Of 1,079 towers, 746 have at least one neighbor and 333 have none; the maximum count is 9. The sum of per-tower counts is 1,648, exactly twice the 824 undirected pairs. Rerunning the script preserves the relationship and density counts.

Example query for one tower's persisted density:

```cypher
MATCH (tower:Tower {tower_id: "11518-1"})
RETURN tower.tower_id, tower.nearby_tower_count, tower.nearby_tower_threshold_mi
```

After the tower calculations and before facility proximity was added, the graph had 24,896 nodes and 20,253 relationships. It retained the Phase 4 county-assignment calculation, two completed tower-to-fire calculation records, one tower-neighbor calculation record, and the fire geometry dataset record.

## Calculate facility proximity to towers and fires

The facility-proximity script validates the 14,876 prepared facilities by their stable `facility_id` key; it does not expect a `source_objectid` field for facilities. It also checks the prepared tower/fire datasets and verifies that the complete facility, tower, and fire snapshots and fire geometry reference match Neo4j before changing relationships.

With Neo4j running, execute:

```powershell
python .\scripts\compute_facility_proximity.py
```

The script uses EPSG:3310 and stores a `NEAR` link from each facility to every tower record within the inclusive 5-mile threshold. Each facility stores `nearby_tower_count`, the number of distinct nearby tower records, including zero, together with the threshold, method, and calculation ID. These links include both exposed and unexposed towers, so a query can follow a facility-to-tower link and then inspect the tower's fire links.

It also uses the cleaned fire polygons to store facility `EXPOSED_TO` links for points inside or on a perimeter and `NEAR` links for outside points within 3 miles. Relationship properties include the method, distance, calculation ID, and source endpoint IDs. `source_facility_id` is the facility's stable `facility_id`; `source_hcai_id` is included when present. Fire relationships include `source_fire_objectid`; tower relationships include `source_tower_objectid`. The calculation node records the checksums, thresholds, CRS, boundary rule, software versions, and completion counts. Reruns reconcile facility links in scope and refresh all facility nearby-tower counts.

The completed calculation created 14,371 facility-to-tower `NEAR`, 49 facility-to-fire `EXPOSED_TO`, and 33,524 facility-to-fire `NEAR` relationships. Of 14,876 facilities, 7,898 have at least one nearby tower and the maximum count is 11. Verification found no duplicate facility/tower pairs, missing or invalid provenance/distance properties, or facility density mismatches. Repeating the calculation preserved the relationship counts.

Example multi-hop query for facilities near towers that are inside a historical fire perimeter:

```cypher
MATCH (facility:HealthcareFacility)-[:NEAR]->(tower:Tower)-[:EXPOSED_TO]->(fire:FirePerimeter)
RETURN facility.facility_id, facility.name, tower.tower_id, fire.fire_name, fire.year
LIMIT 20
```

Before fire/county intersections were added, the graph had 24,898 nodes and 68,197 relationships: 15,955 `LOCATED_IN`, 196 `EXPOSED_TO`, and 52,046 `NEAR`. It contained two completed facility-proximity calculation records from successive script versions; the current version's rerun preserved all relationship counts.

## Calculate fire-perimeter/county intersections

The fire/county script validates the complete prepared fire and county polygon layers and checks that their IDs, source checksums, and the fire-geometry reference agree with Neo4j. It uses the cleaned polygons in EPSG:4326 and the spatial `intersects` predicate. Overlapping polygons and polygons that only touch at a shared boundary both receive a link; there is no distance threshold.

With Neo4j running, execute:

```powershell
python .\scripts\compute_fire_counties.py
```

The script stores directed `(:FirePerimeter)-[:INTERSECTS]->(:County)` relationships. Each one records the `polygon_intersection` method, calculation ID, and source endpoint IDs. A calculation record stores both processed-file checksums, the source-manifest checksum, script checksum, geometry-dataset reference, CRS, software versions, run time, and completion counts. Each fire's existing `INTERSECTS` links to counties are reconciled inside the same transaction that writes the new links, and stable endpoint keys are used with `MERGE`.

The verified run created 9,300 links: all 8,878 prepared fires intersect at least one of 57 counties. Graph endpoint pairs exactly matched the pair set computed from the cleaned geometries before writing to Neo4j; there were no missing or unexpected pairs, duplicate pairs, or source/provenance mismatches. A second run preserved the same total and completed calculation record. This verifies the graph load and rerun behavior, not Phase 6's independent spatial validation.

Example query for the counties touched by the 2017 Thomas Fire:

```cypher
MATCH (fire:FirePerimeter {fire_id: "CALFIRE-3293"})-[:INTERSECTS]->(county:County)
RETURN fire.fire_name, county.county_name
ORDER BY county.county_name
```

It returns Santa Barbara and Ventura counties. The graph currently has 24,900 nodes and 77,497 relationships: 15,955 `LOCATED_IN`, 9,300 `INTERSECTS`, 196 `EXPOSED_TO`, and 52,046 `NEAR`. The nodes include 24,891 source-backed entities, eight calculation records, and one fire-geometry dataset record. A current tower-to-fire script version added a distinct calculation-provenance record; repeating that version did not add further nodes or relationships. See [Phase 6 idempotency validation](phase6_idempotency_validation.md) for the before/after counts and duplicate checks.

## Run the competency-question queries

The five parameterized Cypher queries, including the multi-hop facility-to-nearby-towers-to-fire analysis, are in `queries/competency_questions.cypher`. Set `fire_id` in Neo4j Browser, then run one numbered query section at a time:

```cypher
:param fire_id => 'CALFIRE-3293'
:param max_unexposed_count => 0
```

The query guide explains each result, the optional Question 4 filter, and checked example outputs for the 2017 Thomas Fire. These queries require completed calculation records and include source IDs, distances, and county-assignment caveats. County summaries use point `LOCATED_IN` assignments; use fire/county `INTERSECTS` when asking which county polygons a fire perimeter touches.

## Verification and limitations

- The Neo4j download was verified against its published SHA-256 checksum. The Java archive came from Azul's official download service; a separate checksum was not available during setup.
- Startup and Browser access were tested, ports 7474 and 7687 were observed listening on `127.0.0.1`, the initial password was changed, and an authenticated `RETURN 1 AS value` query succeeded. The six uniqueness constraints and five secondary indexes were applied and verified `ONLINE`. The full import and spatial calculations were verified with 24,900 nodes and 77,497 relationships; every tower and facility has one link to its matching county, and all 8,878 fire geometry references resolve to the external dataset record.
- Neo4j startup logged two security warnings that X-Forward headers accept any source and hostname. These are separate from the import; the database's HTTP and Bolt listeners remain bound to `127.0.0.1`.
- During the first empty-database startup, Neo4j's default usage reporting and local fleet discovery were enabled. Both were subsequently disabled in the local configuration before any project data was loaded.
- The database and its data live inside `.local/`. Back up that directory before replacing or removing the installation; it is not tracked by Git.

## If the local installation is missing

Reinstall Neo4j Community 2026.10.2 and a supported JDK 21 using the official [Neo4j Windows installation guide](https://neo4j.com/docs/operations-manual/current/installation/windows/) and [Azul downloads](https://www.azul.com/downloads/). The startup script expects the versioned folder names described above. Restore the local-only and reporting settings above, and do not overwrite an existing database or its credentials.
