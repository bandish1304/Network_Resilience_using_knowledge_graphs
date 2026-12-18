// Read-only historical screening, not an outage prediction or failover recommendation.
// In Neo4j Browser set:
// :param fire_id => 'CALFIRE-3293'
// Run query 1 first, then set :param tower_id => '<tower_id from query 1>'
// and run query 2. Run each query separately.

// 1. Rank towers for the selected fire: inside/on first, then outside within 3 miles;
// within each group, fewer nearby records outside the 3-mile fire screen comes first.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {method: 'tower_fire_exposure_and_proximity', status: 'completed'})
}
AND NOT EXISTS {
    MATCH (:Calculation {method: 'tower_fire_exposure_and_proximity', status: 'running'})
}
AND EXISTS {
    MATCH (:Calculation {method: 'tower_neighbor_count', status: 'completed'})
}
AND NOT EXISTS {
    MATCH (:Calculation {method: 'tower_neighbor_count', status: 'running'})
}
MATCH (tower:Tower)-[impact:EXPOSED_TO|NEAR]->(fire)
OPTIONAL MATCH (tower)-[:NEAR]-(candidate:Tower)
WHERE candidate <> tower
WITH fire, tower, impact,
     count(DISTINCT candidate) AS nearby_tower_records,
     count(DISTINCT CASE
         WHEN candidate IS NOT NULL AND NOT EXISTS {
             MATCH (candidate)-[:EXPOSED_TO|NEAR]->(fire)
         } THEN candidate
     END) AS candidates_outside_fire_screen
RETURN fire.fire_id AS fire_id, fire.fire_name AS fire_name, fire.year AS fire_year,
       tower.tower_id AS tower_id, type(impact) AS fire_classification,
       impact.distance_mi AS distance_from_fire_mi,
       nearby_tower_records, candidates_outside_fire_screen
ORDER BY CASE fire_classification WHEN 'EXPOSED_TO' THEN 0 ELSE 1 END,
         candidates_outside_fire_screen, distance_from_fire_mi, tower_id;

// 2. Graph view for one tower in the ranking. The selected tower is only assumed
// unavailable; every candidate is a nearby record, not a confirmed replacement.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {method: 'tower_fire_exposure_and_proximity', status: 'completed'})
}
AND NOT EXISTS {
    MATCH (:Calculation {method: 'tower_fire_exposure_and_proximity', status: 'running'})
}
AND EXISTS {
    MATCH (:Calculation {method: 'tower_neighbor_count', status: 'completed'})
}
AND NOT EXISTS {
    MATCH (:Calculation {method: 'tower_neighbor_count', status: 'running'})
}
MATCH (selected:Tower {tower_id: $tower_id})-[impact:EXPOSED_TO|NEAR]->(fire)
OPTIONAL MATCH (selected)-[proximity:NEAR]-(candidate:Tower)
WHERE candidate <> selected
OPTIONAL MATCH (candidate)-[candidate_impact:EXPOSED_TO|NEAR]->(fire)
RETURN fire, impact, selected, proximity, candidate, candidate_impact,
       CASE
           WHEN candidate IS NULL THEN 'no nearby tower record'
           WHEN candidate_impact IS NULL THEN 'outside selected fire 3-mile screen'
           WHEN type(candidate_impact) = 'EXPOSED_TO' THEN 'inside/on selected fire'
           ELSE 'within 3 miles outside selected fire'
       END AS candidate_fire_screen
ORDER BY CASE
             WHEN candidate IS NULL THEN 3
             WHEN candidate_impact IS NULL THEN 0
             WHEN type(candidate_impact) = 'NEAR' THEN 1
             ELSE 2
         END, proximity.distance_mi, candidate.tower_id;
