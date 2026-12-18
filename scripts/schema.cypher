CREATE CONSTRAINT tower_id_unique IF NOT EXISTS
FOR (node:Tower)
REQUIRE node.tower_id IS UNIQUE;

CREATE CONSTRAINT county_geoid_unique IF NOT EXISTS
FOR (node:County)
REQUIRE node.county_geoid IS UNIQUE;

CREATE CONSTRAINT fire_id_unique IF NOT EXISTS
FOR (node:FirePerimeter)
REQUIRE node.fire_id IS UNIQUE;

CREATE CONSTRAINT facility_id_unique IF NOT EXISTS
FOR (node:HealthcareFacility)
REQUIRE node.facility_id IS UNIQUE;

CREATE CONSTRAINT calculation_id_unique IF NOT EXISTS
FOR (node:Calculation)
REQUIRE node.calculation_id IS UNIQUE;

CREATE CONSTRAINT geometry_dataset_id_unique IF NOT EXISTS
FOR (node:GeometryDataset)
REQUIRE node.dataset_id IS UNIQUE;

CREATE CONSTRAINT storm_event_id_unique IF NOT EXISTS
FOR (node:StormEvent)
REQUIRE node.event_id IS UNIQUE;

CREATE CONSTRAINT disaster_report_id_unique IF NOT EXISTS
FOR (node:DisasterReport)
REQUIRE node.report_id IS UNIQUE;

CREATE CONSTRAINT reported_fact_id_unique IF NOT EXISTS
FOR (node:ReportedFact)
REQUIRE node.fact_id IS UNIQUE;

CREATE INDEX fire_year_index IF NOT EXISTS
FOR (node:FirePerimeter)
ON (node.year);

CREATE INDEX storm_event_year_index IF NOT EXISTS
FOR (node:StormEvent)
ON (node.event_year);

CREATE INDEX storm_event_type_index IF NOT EXISTS
FOR (node:StormEvent)
ON (node.event_type);

CREATE INDEX facility_group_index IF NOT EXISTS
FOR (node:HealthcareFacility)
ON (node.facility_group);

CREATE INDEX facility_type_code_index IF NOT EXISTS
FOR (node:HealthcareFacility)
ON (node.type_code);

CREATE POINT INDEX tower_location_index IF NOT EXISTS
FOR (node:Tower)
ON (node.location);

CREATE POINT INDEX facility_location_index IF NOT EXISTS
FOR (node:HealthcareFacility)
ON (node.location);
