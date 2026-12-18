# Phase 5: Competency-question Cypher queries

The reusable, parameterized queries are in [`queries/competency_questions.cypher`](../queries/competency_questions.cypher). They answer the five core questions in the [Phase 3 competency-question list](phase3_competency_questions.md) using the loaded graph relationships.

## Run the queries

Start Neo4j as described in the [local setup guide](neo4j_setup.md), open Neo4j Browser, then set the parameters. `CALFIRE-3293` is the Thomas Fire (2017), used for the checked example below; replace it with any prepared `fire_id`.

```cypher
:param fire_id => 'CALFIRE-3293'
:param max_unexposed_count => 0
```

Run one numbered section at a time from `queries/competency_questions.cypher`. Question 4 uses `max_unexposed_count`; set it to `null` to return every facility inside or near the selected fire, or use an integer such as `0` to find facilities with no nearby tower records outside that fire perimeter.

Each query checks for a completed calculation and no calculation of the relevant type currently marked `running`. This prevents a missing relationship during an incomplete run from being presented as a negative result. Completion is not the same as independent validation; Phase 6 completed representative comparisons with source geometries, but did not exhaustively recheck every relationship. The queries return the stable IDs and applicable source IDs; fire proximity results include the measured distance, and `NEAR` results include their threshold. Tower and facility queries also show county assignment methods and mismatch flags where relevant. See the [Phase 6 spatial validation](phase6_spatial_validation.md) and [limitations](phase6_limitations.md).

## What each query returns

1. **Towers for a selected fire:** inside (`EXPOSED_TO`) or outside but within 3 miles (`NEAR`), with county assignment and source IDs.
2. **Tower neighbors for towers inside a selected fire:** distinct other tower records within 5 miles, counting incoming and outgoing canonical `NEAR` edges and retaining zero-neighbor towers.
3. **Facilities for a selected fire:** inside or outside but within 3 miles, with facility type, county assignment, distances, and source identifiers.
4. **Facilities with few outside towers:** facilities inside or near the selected fire, linked to their nearby towers. It counts only towers with no `EXPOSED_TO` relationship to that same fire. Such a tower may still be `NEAR` the fire; the result does not imply it is safe, operational, or able to provide service.
5. **Inside-fire assets by county:** counts towers and facilities linked to the selected fire with `EXPOSED_TO`, grouped by their prepared `LOCATED_IN` county. It starts from all counties, so counties with zero counts are included. These are point-record county assignments, not fire-perimeter/county intersections.

## Checked example: Thomas Fire, 2017

All five queries were run against the current Neo4j graph with `fire_id = 'CALFIRE-3293'`. None returned an empty result or duplicate result keys.

- Query 1 returned **9 towers**: 8 inside/on the perimeter and 1 outside within 3 miles.
- Query 2 returned **8 exposed towers**, including towers with zero nearby towers; the observed neighbor counts ranged from 0 to 4.
- Query 3 returned **113 facilities**: 2 inside/on the perimeter and 111 outside within 3 miles.
- Query 4 returned **113 facilities** when filtered with `max_unexposed_count = 2`; the observed maximum was 1. Of these, **71** had zero nearby towers outside the selected perimeter and **42** had one. Setting `max_unexposed_count` to `0` returned the 71 zero-count facilities.
- Query 5 returned all **58 counties**, with totals of 8 exposed towers and 2 exposed facilities. Ventura County had 7 towers and 2 facilities; Santa Barbara County had 1 tower and 0 facilities.

These are historical geographic comparisons against the prepared tower and facility snapshots. They do not prove that an entity existed at the time of the fire, experienced damage, or had or lacked communications service.
