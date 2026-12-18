// County-only NOAA Storm Events. This does not imply tower-level exposure.
MATCH (calculation:Calculation {
    method: 'noaa_storm_event_county_import',
    status: 'completed'
})
MATCH (event:StormEvent {calculation_id: calculation.calculation_id})
      -[link:AFFECTED_COUNTY]->(county:County)
WHERE event.event_year >= 2000
RETURN county.county_geoid AS county_geoid,
       county.county_name AS county_name,
       event.event_year AS event_year,
       event.event_type AS event_type,
       count(DISTINCT event) AS event_count
ORDER BY event_count DESC, county_name, event_year, event_type;

// Inspect the source location precision and provenance for selected events.
MATCH (calculation:Calculation {
    method: 'noaa_storm_event_county_import',
    status: 'completed'
})
MATCH (event:StormEvent {calculation_id: calculation.calculation_id})
      -[link:AFFECTED_COUNTY]->(county:County)
RETURN event.noaa_event_id AS noaa_event_id,
       event.event_type AS event_type,
       event.event_year AS event_year,
       event.begin_date_time AS begin_date_time_local,
       event.county_timezone AS county_timezone,
       event.source_cz_type AS source_cz_type,
       county.county_name AS graph_county,
       link.source_county_name AS source_county,
       link.source_cz_type AS relationship_source_cz_type,
       link.location_precision AS location_precision,
       event.source_file AS source_file,
       event.source_sha256 AS source_sha256
ORDER BY event.event_year DESC, event.event_type, county.county_name
LIMIT 100;
