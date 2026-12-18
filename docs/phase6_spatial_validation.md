# Phase 6: Spatial Validation (Steps 2 and 3)

This check compares selected graph relationships with fresh, direct GeoPandas/Shapely calculations. It reads Neo4j and the processed GeoPackages but does not change the graph.

## Run it

Start Neo4j, then run this from the project folder:

```powershell
python .\scripts\validate_spatial_results.py
```

The script validates the processed layers and raw-data manifest, then projects point and fire geometries to EPSG:3310 for distances. It calculates results by directly calling Shapely `covers` and `distance` for the selected point/fire cases and by checking every tower against one selected tower and one selected facility. It does not call the production STRtree calculation functions. Graph distances are accepted only within `0.00000001` miles of the independently computed value.

## Sample and results

Run on 2026-12-03. All checks passed:

| Sample | Independent result | Graph comparison |
| --- | --- | --- |
| Thomas Fire `CALFIRE-3293`, tower `11835-14` | `EXPOSED_TO`, 0 miles | Relationship type and distance match |
| Thomas Fire, tower `12050-24` | `NEAR`, 1.575815 miles | Relationship type, distance, source IDs, and 3-mile threshold match |
| Thomas Fire, tower `11518-1` | No link; 218.803474 miles away | No graph relationship, as expected |
| Thomas Fire, facility `050000041` | `EXPOSED_TO`, 0 miles | Relationship type and distance match |
| Thomas Fire, facility `050000014` | `NEAR`, 0.530899 miles | Relationship type, distance, source IDs, and 3-mile threshold match |
| Thomas Fire, facility `010000001` | No link; 306.502058 miles away | No graph relationship, as expected |
| Tower `13068-13` | 9 other towers within 5 miles | Complete neighbor set, distances, source IDs, threshold, and stored count match |
| Facility `040000224` | 11 towers within 5 miles | Complete facility-to-tower set, distances, source IDs, threshold, and stored count match |
| Thomas Fire county links | Counties `06083` and `06111` | Graph `INTERSECTS` set matches direct polygon-intersection checks |

This is a representative sample, not a validation of every spatial relationship in the graph. The selected tower and facility neighborhood comparisons check all their candidate pairs, including pairs with no link.

## Step 3: Positive, negative, and near-threshold cases

The same script also checks real graph pairs immediately on both sides of each distance cutoff. For each family, it recomputes distance directly from the processed geometries, verifies the relationship just inside the inclusive threshold, and verifies that the just-outside pair has no graph link. All eight pairs are within 0.01 miles of their cutoff; the two 3-mile cases are within 0.0001 miles.

| Relationship family | Just inside: pair and distance | Graph | Just outside: pair and distance | Graph |
| --- | --- | --- | --- | --- |
| Tower/fire (3 mi) | `13005-7` / `CALFIRE-7118`: 2.999548270 mi | `NEAR` | `12270-3` / `CALFIRE-5449`: 3.000329335 mi | No link |
| Facility/fire (3 mi) | `630019115` / `CALFIRE-5923`: 2.999908308 mi | `NEAR` | `630027003` / `CALFIRE-2026`: 3.000093052 mi | No link |
| Tower/tower (5 mi) | `13068-13` / `13068-14`: 4.999427630 mi | `NEAR` | `11940-37` / `12738-4`: 5.009645749 mi | No link |
| Facility/tower (5 mi) | `630025143` / `12546-156`: 4.999557614 mi | `NEAR` | `630028435` / `12449-39`: 5.000050447 mi | No link |

The linked cases also have the expected method, threshold, and source endpoint IDs. Earlier in this check, exposed and far-outside no-link cases were confirmed for both towers and facilities. These manual samples support the inclusive cutoff rules; they do not prove every graph relationship is correct. Phase 6's count reconciliation, rerun verification, and limitations documentation are complete; see [count reconciliation](phase6_count_reconciliation.md), [idempotency validation](phase6_idempotency_validation.md), and [known limitations](phase6_limitations.md).
