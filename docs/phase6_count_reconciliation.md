# Phase 6, Step 4: Source-to-Graph Count Reconciliation

Reconciled on 2026-12-03 from the downloaded raw files, prepared GeoPackages, the raw-data manifest, and the documented full Neo4j import. The raw and processed row counts were checked directly; `python .\scripts\import_graph.py --validate-only` also passed and reported the prepared counts. That command does not modify Neo4j. The full-import counts below are from the previously verified import recorded in [Neo4j setup](neo4j_setup.md).

## Record counts by dataset

| Dataset | Downloaded raw rows | Phase 2 processed rows | Full-import entity rows | Excluded before import | Reconciliation |
| --- | ---: | ---: | ---: | ---: | --- |
| Cellular towers | 1,079 | 1,079 | 1,079 | 0 | The downloaded layer was already filtered to California; all rows were retained. |
| CAL FIRE fires | 18,047 | 8,878 | 8,878 | 9,169 | All downloaded rows are California records; 9,169 fires before 2000 were outside the selected period. |
| Healthcare facilities | 14,878 | 14,876 | 14,876 | 2 | One row has no coordinates; one Oregon branch is more than one mile from any California county. |
| County boundaries | 3,235 | 58 | 58 | 3,177 | The raw Census archive covers the United States; only California's 58 counties are used. |
| **Total rows** | **37,239** | **24,891** | **24,891** | **12,348** | **37,239 - 12,348 = 24,891; every prepared entity row was included in the documented full import.** |

The total combines different geographic scopes: the Census input is a nationwide archive, while the tower and fire downloads were already filtered to California. It is an accounting total, not a count of one homogeneous source population.

## Why counts differ

- **Towers:** the source layer had 24,148 records nationally, but the download request filtered it to `LocState='CA'`, leaving 1,079 raw rows. Phase 2 did not exclude any of those downloaded rows.
- **Fires:** the downloaded CAL FIRE layer was filtered to `STATE='CA'` and contained 18,047 rows. The project retains `YEAR_ >= 2000`, so 9,169 earlier fires are excluded and 8,878 remain. The 492 invalid geometries reported for the selected period were repaired; no selected fire rows were dropped. The profile's 549 invalid geometries counts the entire 1950+ raw file, which explains the different invalid-geometry totals.
- **Healthcare facilities:** the 14,878 raw rows include one facility without a usable coordinate pair and one Oregon branch 5.6 miles from the nearest California county. Both are excluded; the other 14,876 are retained. The two retained points assigned to their nearest county are within the one-mile allowance and are not exclusions.
- **Counties:** 3,177 of the 3,235 US Census county rows are outside California. Filtering to `STATEFP='06'` leaves all 58 California counties.
- **Imported graph nodes:** 24,891 is the count of source-backed entity rows. The Phase 4 import also created two technical provenance nodes, so its documented total was 24,893 nodes. Later spatial calculations added calculation/provenance nodes and derived relationships; these are not additional source records. The final graph totals documented in [Neo4j setup](neo4j_setup.md) therefore should not be compared directly to the 24,891 source-entity count.

## Import outcome

The full importer reported 1,079 towers, 58 counties, 8,878 fires, and 14,876 facilities upserted, totaling 24,891 source-backed entity rows. It reported no rejected records or warnings. The initial import also created 15,955 `LOCATED_IN` relationships: one for each tower and facility (1,079 + 14,876). Spatial relationships are derived outputs and are counted separately from source rows.

This reconciles the recorded full-import result with the prepared files; it does not rerun or query the stopped Neo4j database. The later live rerun and current-graph checks are documented in [Phase 6 idempotency validation](phase6_idempotency_validation.md).
