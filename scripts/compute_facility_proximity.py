"""Compute and load healthcare-facility proximity to towers and fire perimeters.

Usage:
    python scripts/compute_facility_proximity.py
"""
from __future__ import annotations

import hashlib
import json
import math
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
import pyproj
import shapely
from neo4j import GraphDatabase
from shapely.strtree import STRtree

from compute_tower_fire import (
    PROJECTED_CRS,
    compute_point_fire_relationships,
    _validate_graph_snapshot,
    validate_spatial_frame,
)
from import_graph import (
    NODE_SPECS,
    ImportValidationError,
    load_config,
    read_manifest,
    require_schema,
    sha256_file,
    validate_frame,
)

ROOT = Path(__file__).resolve().parents[1]
METERS_PER_MILE = 1609.344
FACILITY_TOWER_THRESHOLD_MI = 5.0
FACILITY_FIRE_THRESHOLD_MI = 3.0
FACILITY_BATCH_SIZE = 200

DELETE_OLD_TOWER_NEAR_QUERY = """
    UNWIND $rows AS row
    MATCH (facility:HealthcareFacility {facility_id: row.facility_id})
    OPTIONAL MATCH (facility)-[old:NEAR]->(:Tower)
    WITH facility, collect(old) AS old_relationships
    FOREACH (relationship IN old_relationships | DELETE relationship)
    RETURN count(facility) AS count
"""
DELETE_OLD_FIRE_LINKS_QUERY = """
    UNWIND $rows AS row
    MATCH (facility:HealthcareFacility {facility_id: row.facility_id})
    OPTIONAL MATCH (facility)-[old:EXPOSED_TO|NEAR]->(:FirePerimeter)
    WITH facility, collect(old) AS old_relationships
    FOREACH (relationship IN old_relationships | DELETE relationship)
    RETURN count(facility) AS count
"""
WRITE_TOWER_NEAR_QUERY = """
    UNWIND $rows AS row
    MATCH (facility:HealthcareFacility {facility_id: row.facility_id})
    MATCH (tower:Tower {tower_id: row.tower_id})
    MERGE (facility)-[relationship:NEAR]->(tower)
    SET relationship += row.properties
    RETURN count(*) AS count
"""
WRITE_FIRE_EXPOSED_QUERY = """
    UNWIND $rows AS row
    MATCH (facility:HealthcareFacility {facility_id: row.facility_id})
    MATCH (fire:FirePerimeter {fire_id: row.fire_id})
    MERGE (facility)-[relationship:EXPOSED_TO]->(fire)
    SET relationship += row.properties
    RETURN count(*) AS count
"""
WRITE_FIRE_NEAR_QUERY = """
    UNWIND $rows AS row
    MATCH (facility:HealthcareFacility {facility_id: row.facility_id})
    MATCH (fire:FirePerimeter {fire_id: row.fire_id})
    MERGE (facility)-[relationship:NEAR]->(fire)
    SET relationship += row.properties
    RETURN count(*) AS count
"""
WRITE_DENSITY_QUERY = """
    UNWIND $rows AS row
    MATCH (facility:HealthcareFacility {facility_id: row.facility_id})
    SET facility.nearby_tower_count = row.neighbor_count,
        facility.nearby_tower_threshold_mi = $threshold_mi,
        facility.nearby_tower_method = 'distinct_tower_records_within_threshold',
        facility.nearby_tower_calculation_id = $calculation_id
    RETURN count(facility) AS count
"""


def _validate_threshold(threshold_mi: float, description: str) -> None:
    if not math.isfinite(threshold_mi) or threshold_mi <= 0:
        raise ValueError(f"The {description} threshold must be a positive finite number of miles.")


def compute_facility_tower_relationships(
    facilities: gpd.GeoDataFrame,
    towers: gpd.GeoDataFrame,
    threshold_mi: float = FACILITY_TOWER_THRESHOLD_MI,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    _validate_threshold(threshold_mi, "facility-to-tower")
    validate_spatial_frame(facilities, "facilities", "facility_id")
    validate_spatial_frame(towers, "towers", "tower_id")

    projected_facilities = facilities.to_crs(PROJECTED_CRS)
    projected_towers = towers.to_crs(PROJECTED_CRS)
    tower_records = projected_towers.to_dict(orient="records")
    tower_tree = STRtree([row["geometry"] for row in tower_records])
    tower_source_ids = {
        row["tower_id"]: int(row["source_objectid"])
        for row in tower_records
    }
    facility_source = {
        row["facility_id"]: row.get("hcai_id")
        for row in facilities.to_dict(orient="records")
    }
    counts = {facility_id: 0 for facility_id in facilities["facility_id"]}
    relationships: list[dict[str, Any]] = []
    threshold_m = threshold_mi * METERS_PER_MILE

    for facility in projected_facilities.to_dict(orient="records"):
        facility_id = facility["facility_id"]
        point = facility["geometry"]
        candidate_indices = tower_tree.query(
            point,
            predicate="dwithin",
            distance=threshold_m,
        )
        for candidate_index in candidate_indices:
            tower = tower_records[int(candidate_index)]
            distance_m = point.distance(tower["geometry"])
            if distance_m > threshold_m:
                continue
            distance_mi = distance_m / METERS_PER_MILE
            properties: dict[str, Any] = {
                "method": "point_to_point_distance",
                "distance_mi": distance_mi,
                "threshold_mi": threshold_mi,
                "calculation_id": "",
                "facility_id": facility_id,
                "tower_id": tower["tower_id"],
                "source_facility_id": facility_id,
                "source_tower_objectid": tower_source_ids[tower["tower_id"]],
            }
            hcai_id = facility_source[facility_id]
            if hcai_id is not None and not pd.isna(hcai_id):
                properties["source_hcai_id"] = str(hcai_id)
            relationships.append(
                {
                    "facility_id": facility_id,
                    "tower_id": tower["tower_id"],
                    "properties": properties,
                }
            )
            counts[facility_id] += 1

    relationships.sort(key=lambda row: (row["facility_id"], row["tower_id"]))
    return relationships, counts


def compute_facility_fire_relationships(
    facilities: gpd.GeoDataFrame,
    fires: gpd.GeoDataFrame,
    threshold_mi: float = FACILITY_FIRE_THRESHOLD_MI,
) -> list[dict[str, Any]]:
    links = compute_point_fire_relationships(
        facilities,
        "facilities",
        "facility_id",
        fires,
        threshold_mi,
    )
    source_fire_ids = {
        row["fire_id"]: int(row["source_objectid"])
        for row in fires[["fire_id", "source_objectid"]].to_dict(orient="records")
    }
    facility_source = {
        row["facility_id"]: row.get("hcai_id")
        for row in facilities.to_dict(orient="records")
    }
    relationships = []
    for link in links:
        facility_id = link["point_id"]
        properties: dict[str, Any] = {
            "method": link["method"],
            "calculation_id": "",
            "distance_mi": link["distance_mi"],
            "facility_id": facility_id,
            "fire_id": link["fire_id"],
            "source_facility_id": facility_id,
            "source_fire_objectid": source_fire_ids[link["fire_id"]],
        }
        hcai_id = facility_source[facility_id]
        if hcai_id is not None and not pd.isna(hcai_id):
            properties["source_hcai_id"] = str(hcai_id)
        if link["type"] == "NEAR":
            properties["threshold_mi"] = threshold_mi
        relationships.append(
            {
                "type": link["type"],
                "facility_id": facility_id,
                "fire_id": link["fire_id"],
                "properties": properties,
            }
        )
    return relationships


def load_facility_inputs(
    root: Path,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, gpd.GeoDataFrame, dict[str, Any]]:
    manifest, manifest_hash = read_manifest(root)
    frames: dict[str, gpd.GeoDataFrame] = {}
    processed_hashes: dict[str, str] = {}
    for name in ("facilities", "towers", "fires"):
        path = root / "data" / "processed" / f"{name}.gpkg"
        if not path.is_file():
            raise ImportValidationError(f"Processed dataset is missing: {path}")
        frame = gpd.read_file(path, layer=name)
        key = {"facilities": "facility_id", "towers": "tower_id", "fires": "fire_id"}[name]
        validate_spatial_frame(frame, name, key)
        spec = next(spec for spec in NODE_SPECS if spec.name == name)
        validate_frame(spec, frame)
        frames[name] = frame
        processed_hashes[name] = sha256_file(path)

    geometry_dataset_id = f"fires-gpkg-sha256-{processed_hashes['fires']}"
    calculation = _build_calculation(
        processed_hashes,
        manifest_hash,
        geometry_dataset_id,
    )
    metadata = {
        "manifest": manifest,
        "manifest_hash": manifest_hash,
        "processed_hashes": processed_hashes,
        "geometry_dataset_id": geometry_dataset_id,
        "calculation": calculation,
    }
    return frames["facilities"], frames["towers"], frames["fires"], metadata


def _build_calculation(
    processed_hashes: dict[str, str],
    manifest_hash: str,
    geometry_dataset_id: str,
) -> dict[str, Any]:
    script_hash = sha256_file(Path(__file__).resolve())
    identity = {
        "method": "healthcare_facility_proximity",
        "facilities_sha256": processed_hashes["facilities"],
        "towers_sha256": processed_hashes["towers"],
        "fires_sha256": processed_hashes["fires"],
        "source_manifest_sha256": manifest_hash,
        "calculation_script_sha256": script_hash,
        "geometry_dataset_id": geometry_dataset_id,
        "projected_crs": PROJECTED_CRS,
        "facility_tower_threshold_mi": FACILITY_TOWER_THRESHOLD_MI,
        "facility_fire_threshold_mi": FACILITY_FIRE_THRESHOLD_MI,
        "boundary_rule": "polygon_covers_point",
    }
    identity_bytes = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    calculation_id = "facility-proximity-" + hashlib.sha256(identity_bytes).hexdigest()
    properties = {
        "calculation_id": calculation_id,
        "name": "Healthcare facility proximity to towers and fires",
        "method": identity["method"],
        "status": "running",
        "input_files": [
            "data/processed/facilities.gpkg",
            "data/processed/towers.gpkg",
            "data/processed/fires.gpkg",
        ],
        "input_sha256": [
            processed_hashes["facilities"],
            processed_hashes["towers"],
            processed_hashes["fires"],
        ],
        "source_manifest": "data/raw/manifest.json",
        "source_manifest_sha256": manifest_hash,
        "fire_geometry_dataset_id": geometry_dataset_id,
        "calculation_script": "scripts/compute_facility_proximity.py",
        "calculation_script_sha256": script_hash,
        "projected_crs": PROJECTED_CRS,
        "distance_units": "miles",
        "facility_tower_threshold_mi": FACILITY_TOWER_THRESHOLD_MI,
        "facility_fire_threshold_mi": FACILITY_FIRE_THRESHOLD_MI,
        "facility_tower_rule": (
            "Link each facility to every distinct tower record within the inclusive 5-mile threshold."
        ),
        "facility_fire_rule": (
            "EXPOSED_TO for points inside or on a fire perimeter; NEAR for outside points "
            "within the inclusive 3-mile threshold."
        ),
        "boundary_rule": "polygon_covers_point; points on the perimeter count as exposed",
        "software_versions": [
            f"Python {platform.python_version()}",
            f"GeoPandas {gpd.__version__}",
            f"Shapely {shapely.__version__}",
            f"pyproj {pyproj.__version__}",
        ],
        "started_at": datetime.now(timezone.utc),
    }
    return {"id": calculation_id, "properties": properties}


def _validate_graph_facilities(
    driver: Any,
    database: str,
    facilities: gpd.GeoDataFrame,
    metadata: dict[str, Any],
) -> None:
    expected_ids = set(facilities["facility_id"])
    with driver.session(database=database) as session:
        records = {
            record["facility_id"]: record
            for record in session.run(
                "MATCH (node:HealthcareFacility) "
                "RETURN node.facility_id AS facility_id, "
                "node.source_file AS source_file, node.source_sha256 AS source_sha256"
            )
        }
    if set(records) != expected_ids:
        raise RuntimeError("Neo4j HealthcareFacility IDs do not match the prepared facility dataset.")
    source = metadata["manifest"]["facilities"]
    for facility_id, record in records.items():
        if record["source_file"] != source["file"] or record["source_sha256"] != source["sha256"]:
            raise RuntimeError(
                f"Neo4j facility source metadata does not match prepared record {facility_id}."
            )


def _write_facility_batch(
    transaction: Any,
    facility_rows: list[dict[str, Any]],
    tower_relationships: list[dict[str, Any]],
    fire_exposed_relationships: list[dict[str, Any]],
    fire_near_relationships: list[dict[str, Any]],
    calculation_id: str,
) -> tuple[int, int, int, int]:
    for query, label in (
        (DELETE_OLD_TOWER_NEAR_QUERY, "tower proximity"),
        (DELETE_OLD_FIRE_LINKS_QUERY, "fire proximity"),
    ):
        record = transaction.run(query, rows=facility_rows).single()
        count = int(record["count"]) if record is not None else 0
        if count != len(facility_rows):
            raise RuntimeError(f"Could not reconcile every facility for {label} ({count}/{len(facility_rows)}).")

    written_counts = []
    for query, rows, label in (
        (WRITE_TOWER_NEAR_QUERY, tower_relationships, "facility-to-tower NEAR"),
        (WRITE_FIRE_EXPOSED_QUERY, fire_exposed_relationships, "facility-to-fire EXPOSED_TO"),
        (WRITE_FIRE_NEAR_QUERY, fire_near_relationships, "facility-to-fire NEAR"),
    ):
        count = 0
        if rows:
            record = transaction.run(query, rows=rows).single()
            count = int(record["count"]) if record is not None else 0
            if count != len(rows):
                raise RuntimeError(f"Could not write every {label} relationship ({count}/{len(rows)}).")
        written_counts.append(count)

    density = transaction.run(
        WRITE_DENSITY_QUERY,
        rows=facility_rows,
        threshold_mi=FACILITY_TOWER_THRESHOLD_MI,
        calculation_id=calculation_id,
    ).single()
    density_count = int(density["count"]) if density is not None else 0
    if density_count != len(facility_rows):
        raise RuntimeError(
            f"Could not update every facility nearby-tower count ({density_count}/{len(facility_rows)})."
        )
    return written_counts[0], written_counts[1], written_counts[2], density_count


def compute_and_load(
    facilities: gpd.GeoDataFrame,
    towers: gpd.GeoDataFrame,
    fires: gpd.GeoDataFrame,
    metadata: dict[str, Any],
    uri: str,
    username: str,
    password: str,
    database: str,
    batch_size: int = FACILITY_BATCH_SIZE,
) -> dict[str, int]:
    if batch_size <= 0:
        raise ValueError("The batch size must be a positive integer.")
    tower_relationships, neighbor_counts = compute_facility_tower_relationships(facilities, towers)
    fire_relationships = compute_facility_fire_relationships(facilities, fires)
    calculation = metadata["calculation"]
    calculation_id = calculation["id"]

    facility_rows = [
        {"facility_id": facility_id, "neighbor_count": count}
        for facility_id, count in neighbor_counts.items()
    ]
    for rows in (tower_relationships, fire_relationships):
        for row in rows:
            row["properties"]["calculation_id"] = calculation_id

    tower_links_by_facility: dict[str, list[dict[str, Any]]] = {
        facility_id: [] for facility_id in neighbor_counts
    }
    fire_exposed_by_facility: dict[str, list[dict[str, Any]]] = {
        facility_id: [] for facility_id in neighbor_counts
    }
    fire_near_by_facility: dict[str, list[dict[str, Any]]] = {
        facility_id: [] for facility_id in neighbor_counts
    }
    for row in tower_relationships:
        tower_links_by_facility[row["facility_id"]].append(row)
    for row in fire_relationships:
        destination = (
            fire_exposed_by_facility[row["facility_id"]]
            if row["type"] == "EXPOSED_TO"
            else fire_near_by_facility[row["facility_id"]]
        )
        destination.append(row)

    counts = {"tower_near": 0, "fire_exposed": 0, "fire_near": 0}
    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        require_schema(driver, database)
        _validate_graph_snapshot(driver, database, towers, fires, metadata)
        _validate_graph_facilities(driver, database, facilities, metadata)
        with driver.session(database=database) as session:
            session.execute_write(
                lambda transaction: transaction.run(
                    """
                    MERGE (node:Calculation {calculation_id: $id})
                    SET node += $properties
                    """,
                    id=calculation_id,
                    properties=calculation["properties"],
                ).consume()
            )
            for start in range(0, len(facility_rows), batch_size):
                facility_batch = facility_rows[start : start + batch_size]
                facility_ids = [row["facility_id"] for row in facility_batch]
                tower_batch = [
                    link
                    for facility_id in facility_ids
                    for link in tower_links_by_facility[facility_id]
                ]
                exposed_batch = [
                    link
                    for facility_id in facility_ids
                    for link in fire_exposed_by_facility[facility_id]
                ]
                near_batch = [
                    link
                    for facility_id in facility_ids
                    for link in fire_near_by_facility[facility_id]
                ]
                batch_counts = session.execute_write(
                    _write_facility_batch,
                    facility_batch,
                    tower_batch,
                    exposed_batch,
                    near_batch,
                    calculation_id,
                )
                counts["tower_near"] += batch_counts[0]
                counts["fire_exposed"] += batch_counts[1]
                counts["fire_near"] += batch_counts[2]
            session.run(
                """
                MATCH (node:Calculation {calculation_id: $id})
                SET node.status = 'completed',
                    node.completed_at = $completed_at,
                    node.facilities_processed = $facilities_processed,
                    node.facility_tower_near_relationships = $tower_near,
                    node.facility_fire_exposed_relationships = $fire_exposed,
                    node.facility_fire_near_relationships = $fire_near,
                    node.facilities_with_nearby_towers = $facilities_with_towers,
                    node.maximum_nearby_tower_count = $maximum_neighbor_count
                """,
                id=calculation_id,
                completed_at=datetime.now(timezone.utc),
                facilities_processed=len(facilities),
                tower_near=counts["tower_near"],
                fire_exposed=counts["fire_exposed"],
                fire_near=counts["fire_near"],
                facilities_with_towers=sum(value > 0 for value in neighbor_counts.values()),
                maximum_neighbor_count=max(neighbor_counts.values(), default=0),
            ).consume()

    return counts


def main() -> None:
    facilities, towers, fires, metadata = load_facility_inputs(ROOT)
    uri, username, password, database = load_config()
    counts = compute_and_load(
        facilities,
        towers,
        fires,
        metadata,
        uri,
        username,
        password,
        database,
    )
    _, neighbor_counts = compute_facility_tower_relationships(facilities, towers)
    print(
        f"Processed {len(facilities)} facilities, {len(towers)} towers, and {len(fires)} fires."
    )
    print(
        f"Facility-to-tower NEAR={counts['tower_near']} "
        f"(within {FACILITY_TOWER_THRESHOLD_MI:g} miles); "
        f"facilities with nearby towers={sum(value > 0 for value in neighbor_counts.values())}, "
        f"maximum nearby-tower count={max(neighbor_counts.values(), default=0)}."
    )
    print(
        f"Facility-to-fire EXPOSED_TO={counts['fire_exposed']}, "
        f"NEAR={counts['fire_near']} (outside and within {FACILITY_FIRE_THRESHOLD_MI:g} miles)."
    )
    print(f"Calculation record: {metadata['calculation']['id']}")


if __name__ == "__main__":
    main()
