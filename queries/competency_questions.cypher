// Set $fire_id to a prepared fire key before running.
// Query 4 also accepts $max_unexposed_count; use null to return every facility inside/near the fire.
// Queries require completed calculations and return no rows while a relevant run is in progress.

// Question 1: Towers inside or near a selected fire.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'completed'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'running'
    })
}
MATCH (tower:Tower)-[impact:EXPOSED_TO|NEAR]->(fire)
OPTIONAL MATCH (tower)-[:LOCATED_IN]->(county:County)
RETURN fire.fire_id AS fire_id,
       fire.fire_name AS fire_name,
       fire.year AS fire_year,
       type(impact) AS classification,
       tower.tower_id AS tower_id,
       tower.source_objectid AS source_tower_objectid,
       county.county_geoid AS county_geoid,
       county.county_name AS county_name,
       tower.county_recorded AS source_county,
       tower.county_source AS county_assignment_method,
       tower.county_mismatch AS county_mismatch,
       impact.distance_mi AS distance_mi,
       impact.threshold_mi AS threshold_mi,
       impact.source_fire_objectid AS source_fire_objectid
ORDER BY classification, county_name, tower_id;

// Question 2: Distinct nearby tower records for every tower inside a selected fire.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'completed'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'running'
    })
}
AND EXISTS {
    MATCH (:Calculation {
        method: 'tower_neighbor_count',
        status: 'completed'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'tower_neighbor_count',
        status: 'running'
    })
}
MATCH (inside:Tower)-[:EXPOSED_TO]->(fire)
OPTIONAL MATCH (inside)-[:NEAR]-(neighbor:Tower)
WHERE neighbor <> inside
WITH fire, inside, count(DISTINCT neighbor) AS nearby_tower_count,
     collect(DISTINCT neighbor.tower_id) AS nearby_tower_ids,
     collect(DISTINCT neighbor.source_objectid) AS nearby_tower_source_objectids
OPTIONAL MATCH (inside)-[:LOCATED_IN]->(county:County)
RETURN fire.fire_id AS fire_id,
       fire.fire_name AS fire_name,
       fire.year AS fire_year,
       inside.tower_id AS exposed_tower_id,
       inside.source_objectid AS source_tower_objectid,
       county.county_geoid AS county_geoid,
       county.county_name AS county_name,
       inside.county_recorded AS source_county,
       inside.county_source AS county_assignment_method,
       inside.county_mismatch AS county_mismatch,
       nearby_tower_count,
       nearby_tower_ids,
       nearby_tower_source_objectids
ORDER BY nearby_tower_count, county_name, exposed_tower_id;

// Question 3: Healthcare facilities inside or near a selected fire.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {
        method: 'healthcare_facility_proximity',
        status: 'completed'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'healthcare_facility_proximity',
        status: 'running'
    })
}
MATCH (facility:HealthcareFacility)-[impact:EXPOSED_TO|NEAR]->(fire)
OPTIONAL MATCH (facility)-[:LOCATED_IN]->(county:County)
RETURN fire.fire_id AS fire_id,
       fire.fire_name AS fire_name,
       fire.year AS fire_year,
       type(impact) AS classification,
       facility.facility_id AS facility_id,
       facility.hcai_id AS hcai_id,
       facility.name AS facility_name,
       facility.type_code AS facility_type,
       county.county_geoid AS county_geoid,
       county.county_name AS county_name,
       facility.county_recorded AS source_county,
       facility.county_source AS county_assignment_method,
       facility.county_mismatch AS county_mismatch,
       facility.miles_outside_county AS miles_outside_assigned_county,
       impact.distance_mi AS distance_mi,
       impact.threshold_mi AS threshold_mi,
       impact.source_fire_objectid AS source_fire_objectid
ORDER BY classification, county_name, facility_name, facility_id;

// Question 4: Facilities inside/near a fire with few or no nearby towers outside that perimeter.
// "Outside" means the tower has no EXPOSED_TO link to this fire; it may still be NEAR this fire.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'completed'
    })
}
AND EXISTS {
    MATCH (:Calculation {
        method: 'healthcare_facility_proximity',
        status: 'completed'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'running'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'healthcare_facility_proximity',
        status: 'running'
    })
}
MATCH (facility:HealthcareFacility)-[facility_impact:EXPOSED_TO|NEAR]->(fire)
OPTIONAL MATCH (facility)-[:NEAR]->(tower:Tower)
WITH fire, facility, facility_impact,
     count(DISTINCT CASE
         WHEN tower IS NOT NULL
          AND NOT EXISTS {
              MATCH (tower)-[:EXPOSED_TO]->(fire)
          }
         THEN tower.tower_id
     END) AS unexposed_nearby_tower_count,
     collect(DISTINCT CASE
         WHEN tower IS NOT NULL
          AND NOT EXISTS {
              MATCH (tower)-[:EXPOSED_TO]->(fire)
          }
         THEN tower.tower_id
     END) AS unexposed_nearby_tower_ids,
     collect(DISTINCT CASE
         WHEN tower IS NOT NULL
          AND NOT EXISTS {
              MATCH (tower)-[:EXPOSED_TO]->(fire)
          }
         THEN tower.source_objectid
     END) AS unexposed_nearby_tower_source_objectids
WHERE $max_unexposed_count IS NULL
   OR unexposed_nearby_tower_count <= $max_unexposed_count
OPTIONAL MATCH (facility)-[:LOCATED_IN]->(county:County)
RETURN fire.fire_id AS fire_id,
       fire.fire_name AS fire_name,
       fire.year AS fire_year,
       type(facility_impact) AS facility_fire_classification,
       facility.facility_id AS facility_id,
       facility.hcai_id AS hcai_id,
       facility.name AS facility_name,
       county.county_geoid AS county_geoid,
       county.county_name AS county_name,
       facility.county_recorded AS source_county,
       facility.county_source AS county_assignment_method,
       facility.county_mismatch AS county_mismatch,
       facility.miles_outside_county AS miles_outside_assigned_county,
       facility.nearby_tower_count AS all_nearby_tower_count,
       facility.nearby_tower_threshold_mi AS facility_tower_threshold_mi,
       facility_impact.distance_mi AS facility_fire_distance_mi,
       facility_impact.threshold_mi AS facility_fire_threshold_mi,
       unexposed_nearby_tower_count,
       unexposed_nearby_tower_ids,
       unexposed_nearby_tower_source_objectids
ORDER BY unexposed_nearby_tower_count, county_name, facility_name, facility_id;

// Question 5: Inside-fire tower/facility counts by assigned county, retaining zero-count counties.
MATCH (fire:FirePerimeter {fire_id: $fire_id})
WHERE EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'completed'
    })
}
AND EXISTS {
    MATCH (:Calculation {
        method: 'healthcare_facility_proximity',
        status: 'completed'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'tower_fire_exposure_and_proximity',
        status: 'running'
    })
}
AND NOT EXISTS {
    MATCH (:Calculation {
        method: 'healthcare_facility_proximity',
        status: 'running'
    })
}
MATCH (county:County)
CALL (fire, county) {
    MATCH (tower:Tower)-[:EXPOSED_TO]->(fire)
    MATCH (tower)-[:LOCATED_IN]->(county)
    RETURN count(DISTINCT tower) AS exposed_tower_count
}
CALL (fire, county) {
    MATCH (facility:HealthcareFacility)-[:EXPOSED_TO]->(fire)
    MATCH (facility)-[:LOCATED_IN]->(county)
    RETURN count(DISTINCT facility) AS exposed_facility_count
}
RETURN fire.fire_id AS fire_id,
       fire.fire_name AS fire_name,
       fire.year AS fire_year,
       county.county_geoid AS county_geoid,
       county.county_name AS county_name,
       exposed_tower_count,
       exposed_facility_count
ORDER BY exposed_tower_count DESC, exposed_facility_count DESC, county_name;
