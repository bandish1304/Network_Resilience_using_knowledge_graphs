# Phase 6, Step 5: Rerun and Idempotency Validation

Verified on 2026-12-03 against the local Neo4j database. I recorded graph counts and duplicate checks, then ran the full entity importer and all four spatial loaders twice in sequence:

```powershell
python .\scripts\import_graph.py
python .\scripts\compute_tower_fire.py
python .\scripts\compute_tower_neighbors.py
python .\scripts\compute_facility_proximity.py
python .\scripts\compute_fire_counties.py
```

## Results

| Graph count | Before reruns | After first full sequence | After second identical sequence |
| --- | ---: | ---: | ---: |
| `Tower` nodes | 1,079 | 1,079 | 1,079 |
| `County` nodes | 58 | 58 | 58 |
| `FirePerimeter` nodes | 8,878 | 8,878 | 8,878 |
| `HealthcareFacility` nodes | 14,876 | 14,876 | 14,876 |
| `Calculation` nodes | 7 | 8 | 8 |
| `GeometryDataset` nodes | 1 | 1 | 1 |
| **Total nodes** | **24,899** | **24,900** | **24,900** |
| `LOCATED_IN` relationships | 15,955 | 15,955 | 15,955 |
| `EXPOSED_TO` relationships | 196 | 196 | 196 |
| `NEAR` relationships | 52,046 | 52,046 | 52,046 |
| `INTERSECTS` relationships | 9,300 | 9,300 | 9,300 |
| **Total relationships** | **77,497** | **77,497** | **77,497** |

The first run added one `Calculation` node, but no entity nodes or relationships. The new tower-to-fire calculation ID is derived from the calculation inputs and script hash; the current script version therefore has a distinct provenance ID from the two older tower-to-fire runs already recorded in the graph. The second run reused that same ID. This is versioned calculation provenance, not a duplicate entity or relationship.

After both runs, checks found:

- No null or duplicate stable keys among `Tower`, `County`, `FirePerimeter`, `HealthcareFacility`, `Calculation`, or `GeometryDataset` nodes.
- No duplicate relationships with the same type and start/end nodes.
- Every tower and healthcare-facility node has exactly one `LOCATED_IN` link to a county.
- The source-row counts, spatial-link counts, and total relationship count remained unchanged across the repeated current-version run.

The database was stopped after verification. Neo4j's durable `MERGE` keys and relationship reconciliation behavior are documented in [Neo4j setup](neo4j_setup.md). This validation covers the current local snapshot; it does not imply that importing a later source snapshot automatically deletes entities removed from that source.
