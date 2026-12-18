# Phase 3: Knowledge Graph Schema Diagram

This diagram shows the four core entity types and the auxiliary provenance records used during import and spatial calculations. The full prepared data is loaded, and Phase 5 materialized the designed spatial relationship types, including fire/county intersections.

```mermaid
flowchart LR
    Tower["Tower"]
    Facility["HealthcareFacility"]
    Fire["FirePerimeter"]
    StormEvent["StormEvent"]
    County["County"]
    Geometry["GeometryDataset"]
    Calculation["Calculation"]

    Tower -->|LOCATED_IN| County
    Facility -->|LOCATED_IN| County
    Fire -->|INTERSECTS| County
    StormEvent -->|AFFECTED_COUNTY, CZ_TYPE=C| County
    Tower -->|EXPOSED_TO or NEAR| Fire
    Facility -->|EXPOSED_TO or NEAR| Fire
    Tower -->|NEAR| Tower
    Facility -->|NEAR| Tower
    Fire -.->|geometry_dataset_id| Geometry
    Tower -.->|calculation_id on derived links and density| Calculation
    Facility -.->|calculation_id on derived links and density| Calculation
    StormEvent -.->|calculation_id| Calculation
```

The arrow on `Tower` → `Tower` represents links between **different** tower records. A single link is stored for each nearby pair; queries can follow it in either direction.

## What the labels mean

- **LOCATED_IN:** a tower or facility is assigned to a county based on its location; some facilities use a flagged nearest-county assignment.
- **INTERSECTS:** a fire perimeter overlaps or touches a county boundary.
- **EXPOSED_TO:** a tower or facility is inside or on a fire perimeter.
- **NEAR:** two records are within a selected distance. For a fire, the point must be outside its perimeter.
- **AFFECTED_COUNTY:** NOAA explicitly coded the storm-event location as a county; this is not a tower-level exposure relationship.

The importer materializes the `LOCATED_IN` edges from the prepared county assignments. Phase 5 also calculates fire/county intersections, tower-to-fire exposure/3-mile proximity, tower-to-tower/5-mile proximity, facility-to-tower/5-mile proximity, and facility-to-fire exposure/3-mile proximity. Phase 8 adds NOAA county associations only for California records with `CZ_TYPE=C`; zone and marine records are excluded. These relationships describe geographic position or source-coded county association, not actual damage, outages, or service availability. Fire polygons remain in spatial files, referenced by the graph as described in the [geometry storage design](phase3_keys_types_and_locations.md#fire-polygon-storage-design).

For details, see the [node definitions](phase3_node_labels.md) and [relationship definitions](phase3_relationships.md).

Dashed arrows indicate property references to provenance records, not additional Neo4j relationships.
