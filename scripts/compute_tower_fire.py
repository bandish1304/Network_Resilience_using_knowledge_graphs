"""Compute and load tower-to-fire exposure and proximity relationships.

Usage:
    python scripts/compute_tower_fire.py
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
import pyproj
import shapely
from neo4j import GraphDatabase
from shapely.strtree import STRtree

from import_graph import (
    BATCH_SIZE,
    ImportValidationError,
    NODE_SPECS,
    load_config,
    read_manifest,
    require_schema,
    sha256_file,
    validate_frame,
)

ROOT = Path(__file__).resolve().parents[1]
PROJECTED_CRS = "EPSG:3310"
SOURCE_CRS = "EPSG:4326"
METERS_PER_MILE = 1609.344
FIRE_NEAR_THRESHOLD_MI = 3.0
FIRE_NEAR_THRESHOLD_M = FIRE_NEAR_THRESHOLD_MI * METERS_PER_MILE
EXPOSED_QUERY = """
    UNWIND $rows AS row
    MATCH (tower:Tower {tower_id: row.tower_id})
    MATCH (fire:FirePerimeter {fire_id: row.fire_id})
    MERGE (tower)-[relationship:EXPOSED_TO]->(fire)
    SET relationship += row.properties
    RETURN count(*) AS count
"""
NEAR_QUERY = """
    UNWIND $rows AS row
    MATCH (tower:Tower {tower_id: row.tower_id})
    MATCH (fire:FirePerimeter {fire_id: row.fire_id})
    MERGE (tower)-[relationship:NEAR]->(fire)
    SET relationship += row.properties
    RETURN count(*) AS count
"""
RECONCILE_TOWER_QUERY = """
    UNWIND $rows AS row
    MATCH (tower:Tower {tower_id: row.tower_id})
    OPTIONAL MATCH (tower)-[old:EXPOSED_TO|NEAR]->(:FirePerimeter)
    WITH tower, collect(old) AS old_relationships
    FOREACH (relationship IN old_relationships | DELETE relationship)
    RETURN count(tower) AS count
"""


def validate_spatial_frame(frame: gpd.GeoDataFrame, label: str, key: str) -> None:
    required = {key}
    if label in {"towers", "fires"}:
        required.add("source_objectid")
    missing_columns = required.difference(frame.columns)
    if missing_columns:
        raise ImportValidationError(
            f"{label} is missing columns: {', '.join(sorted(missing_columns))}."
        )
    if frame.empty:
        raise ImportValidationError(f"{label} dataset is empty.")
    if frame.crs is None or frame.crs.to_epsg() != 4326:
        raise ImportValidationError(f"{label} must use EPSG:4326; found {frame.crs}.")
    keys = frame[key]
    if keys.isna().any() or any(not isinstance(value, str) or not value.strip() for value in keys):
        raise ImportValidationError(f"{label}.{key} contains a missing or invalid identifier.")
    if keys.duplicated().any():
        raise ImportValidationError(f"{label}.{key} values are not unique.")
    geometries = frame.geometry
    if geometries.isna().any() or geometries.is_empty.any() or not geometries.is_valid.all():
        raise ImportValidationError(f"{label} contains a missing, empty, or invalid geometry.")
    expected_types = {"Point"} if label in {"towers", "facilities"} else {"Polygon", "MultiPolygon"}
    if not geometries.geom_type.isin(expected_types).all():
        raise ImportValidationError(f"{label} contains unsupported geometry types.")
    if "source_objectid" in frame:
        if frame["source_objectid"].isna().any():
            raise ImportValidationError(f"{label}.source_objectid contains missing values.")
        if any(not float(value).is_integer() for value in frame["source_objectid"]):
            raise ImportValidationError(f"{label}.source_objectid must contain integers.")
    coordinates = shapely.get_coordinates(geometries.to_numpy())
    if any(not math.isfinite(float(value)) for coordinate in coordinates for value in coordinate):
        raise ImportValidationError(f"{label} contains non-finite coordinates.")
    if (
        (coordinates[:, 0] < -180).any()
        or (coordinates[:, 0] > 180).any()
        or (coordinates[:, 1] < -90).any()
        or (coordinates[:, 1] > 90).any()
    ):
        raise ImportValidationError(f"{label} contains out-of-range WGS84 coordinates.")


def compute_point_fire_relationships(
    points: gpd.GeoDataFrame,
    point_label: str,
    point_key: str,
    fires: gpd.GeoDataFrame,
    threshold_mi: float = FIRE_NEAR_THRESHOLD_MI,
) -> list[dict[str, Any]]:
    if not math.isfinite(threshold_mi) or threshold_mi <= 0:
        raise ValueError("The fire proximity threshold must be a positive finite number of miles.")
    validate_spatial_frame(points, point_label, point_key)
    validate_spatial_frame(fires, "fires", "fire_id")

    projected_points = points.to_crs(PROJECTED_CRS)
    projected_fires = fires.to_crs(PROJECTED_CRS)
    fire_geometries = list(projected_fires.geometry)
    fire_tree = STRtree(fire_geometries)
    fire_records = projected_fires.to_dict(orient="records")
    relationships: list[dict[str, Any]] = []

    for point_record in projected_points.to_dict(orient="records"):
        point = point_record["geometry"]
        candidate_indices = fire_tree.query(
            point,
            predicate="dwithin",
            distance=threshold_mi * METERS_PER_MILE,
        )
        for fire_index in candidate_indices:
            fire = fire_records[int(fire_index)]
            polygon = fire_geometries[int(fire_index)]
            is_exposed = polygon.covers(point)
            distance_mi = 0.0 if is_exposed else polygon.distance(point) / METERS_PER_MILE
            relationships.append(
                {
                    "type": "EXPOSED_TO" if is_exposed else "NEAR",
                    "point_id": point_record[point_key],
                    "fire_id": fire["fire_id"],
                    "method": "point_covered_by_fire" if is_exposed else "point_to_fire_distance",
                    "distance_mi": distance_mi,
                }
            )

    relationships.sort(key=lambda row: (row["point_id"], row["fire_id"], row["type"]))
    return relationships


def compute_tower_fire_relationships(
    towers: gpd.GeoDataFrame,
    fires: gpd.GeoDataFrame,
    threshold_mi: float = FIRE_NEAR_THRESHOLD_MI,
) -> list[dict[str, Any]]:
    relationships = compute_point_fire_relationships(
        towers,
        "towers",
        "tower_id",
        fires,
        threshold_mi,
    )
    source_tower_ids = towers.set_index("tower_id")["source_objectid"].to_dict()
    source_fire_ids = fires.set_index("fire_id")["source_objectid"].to_dict()
    results = []
    for row in relationships:
        properties: dict[str, Any] = {
            "method": row["method"],
            "calculation_id": "",
            "distance_mi": row["distance_mi"],
            "tower_id": row["point_id"],
            "fire_id": row["fire_id"],
            "source_tower_objectid": int(source_tower_ids[row["point_id"]]),
            "source_fire_objectid": int(source_fire_ids[row["fire_id"]]),
        }
        if row["type"] == "NEAR":
            properties["threshold_mi"] = threshold_mi
        results.append(
            {
                "type": row["type"],
                "tower_id": row["point_id"],
                "fire_id": row["fire_id"],
                "properties": properties,
            }
        )
    return results


def _build_calculation(
    processed_hashes: dict[str, str],
    manifest_hash: str,
    geometry_dataset_id: str,
    threshold_mi: float,
) -> dict[str, Any]:
    script_path = Path(__file__).resolve()
    script_hash = sha256_file(script_path)
    identity = {
        "method": "tower_fire_exposure_and_proximity",
        "tower_dataset_sha256": processed_hashes["towers"],
        "fire_geometry_dataset_id": geometry_dataset_id,
        "fire_dataset_sha256": processed_hashes["fires"],
        "source_manifest_sha256": manifest_hash,
        "script_sha256": script_hash,
        "projected_crs": PROJECTED_CRS,
        "threshold_mi": threshold_mi,
        "boundary_rule": "polygon_covers_point",
    }
    identity_bytes = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    calculation_id = "tower-fire-" + hashlib.sha256(identity_bytes).hexdigest()
    calculation = {
        "calculation_id": calculation_id,
        "name": "Tower-to-fire exposure and proximity",
        "method": identity["method"],
        "status": "running",
        "input_files": ["data/processed/towers.gpkg", "data/processed/fires.gpkg"],
        "input_sha256": [processed_hashes["towers"], processed_hashes["fires"]],
        "source_manifest": "data/raw/manifest.json",
        "source_manifest_sha256": manifest_hash,
        "fire_geometry_dataset_id": geometry_dataset_id,
        "calculation_script": "scripts/compute_tower_fire.py",
        "calculation_script_sha256": script_hash,
        "projected_crs": PROJECTED_CRS,
        "distance_units": "miles",
        "threshold_mi": threshold_mi,
        "boundary_rule": "polygon_covers_point; points on the perimeter count as exposed",
        "software_versions": [
            f"Python {platform.python_version()}",
            f"GeoPandas {gpd.__version__}",
            f"Shapely {shapely.__version__}",
            f"pyproj {pyproj.__version__}",
        ],
        "started_at": datetime.now(timezone.utc),
    }
    return {"id": calculation_id, "properties": calculation}


def _load_inputs(root: Path) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, dict[str, Any]]:
    manifest, manifest_hash = read_manifest(root)
    frames: dict[str, gpd.GeoDataFrame] = {}
    processed_hashes: dict[str, str] = {}
    for name in ("towers", "fires"):
        path = root / "data" / "processed" / f"{name}.gpkg"
        if not path.is_file():
            raise ImportValidationError(f"Processed dataset is missing: {path}")
        frame = gpd.read_file(path, layer=name)
        key = "tower_id" if name == "towers" else "fire_id"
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
        FIRE_NEAR_THRESHOLD_MI,
    )
    return frames["towers"], frames["fires"], {
        "geometry_dataset_id": geometry_dataset_id,
        "calculation": calculation,
        "processed_hashes": processed_hashes,
        "manifest": manifest,
        "manifest_hash": manifest_hash,
    }


def _validate_graph_snapshot(
    driver: Any,
    database: str,
    towers: gpd.GeoDataFrame,
    fires: gpd.GeoDataFrame,
    metadata: dict[str, Any],
) -> None:
    manifest = metadata["manifest"]
    expected_towers = {
        row["tower_id"]: int(row["source_objectid"])
        for row in towers[["tower_id", "source_objectid"]].to_dict(orient="records")
    }
    expected_fires = {
        row["fire_id"]: int(row["source_objectid"])
        for row in fires[["fire_id", "source_objectid"]].to_dict(orient="records")
    }
    with driver.session(database=database) as session:
        tower_records = {
            record["tower_id"]: record
            for record in session.run(
                "MATCH (node:Tower) RETURN node.tower_id AS tower_id, "
                "node.source_objectid AS source_objectid, node.source_file AS source_file, "
                "node.source_sha256 AS source_sha256"
            )
        }
        fire_records = {
            record["fire_id"]: record
            for record in session.run(
                "MATCH (node:FirePerimeter) RETURN node.fire_id AS fire_id, "
                "node.source_objectid AS source_objectid, node.source_file AS source_file, "
                "node.source_sha256 AS source_sha256, "
                "node.geometry_dataset_id AS geometry_dataset_id"
            )
        }
        geometry_records = list(
            session.run(
                "MATCH (node:GeometryDataset) RETURN node.dataset_id AS dataset_id, "
                "node.path AS path, node.layer AS layer, node.crs AS crs, node.sha256 AS sha256"
            )
        )

    if set(tower_records) != set(expected_towers):
        raise RuntimeError("Neo4j Tower IDs do not match the prepared tower dataset.")
    if set(fire_records) != set(expected_fires):
        raise RuntimeError("Neo4j FirePerimeter IDs do not match the prepared fire dataset.")
    for entity_id, source_objectid in expected_towers.items():
        record = tower_records[entity_id]
        if (
            record["source_objectid"] != source_objectid
            or record["source_file"] != manifest["towers"]["file"]
            or record["source_sha256"] != manifest["towers"]["sha256"]
        ):
            raise RuntimeError(f"Neo4j tower source metadata does not match prepared record {entity_id}.")
    for entity_id, source_objectid in expected_fires.items():
        record = fire_records[entity_id]
        if (
            record["source_objectid"] != source_objectid
            or record["source_file"] != manifest["fires"]["file"]
            or record["source_sha256"] != manifest["fires"]["sha256"]
            or record["geometry_dataset_id"] != metadata["geometry_dataset_id"]
        ):
            raise RuntimeError(f"Neo4j fire source or geometry reference does not match {entity_id}.")

    if len(geometry_records) != 1:
        raise RuntimeError(f"Expected one GeometryDataset record; found {len(geometry_records)}.")
    geometry = geometry_records[0]
    if (
        geometry["dataset_id"] != metadata["geometry_dataset_id"]
        or geometry["path"] != "data/processed/fires.gpkg"
        or geometry["layer"] != "fires"
        or geometry["crs"] != SOURCE_CRS
        or geometry["sha256"] != metadata["processed_hashes"]["fires"]
    ):
        raise RuntimeError("The stored fire GeometryDataset record does not match the processed file.")


def _prepare_write_rows(
    tower_ids: list[str],
    relationships: list[dict[str, Any]],
    calculation_id: str,
) -> list[dict[str, Any]]:
    rows_by_tower = {tower_id: [] for tower_id in tower_ids}
    for relationship in relationships:
        relationship["properties"]["calculation_id"] = calculation_id
        rows_by_tower[relationship["tower_id"]].append(relationship)
    return [
        {
            "tower_id": tower_id,
            "exposed": [
                {"fire_id": row["fire_id"], "properties": row["properties"]}
                for row in rows
                if row["type"] == "EXPOSED_TO"
            ],
            "near": [
                {"fire_id": row["fire_id"], "properties": row["properties"]}
                for row in rows
                if row["type"] == "NEAR"
            ],
        }
        for tower_id, rows in rows_by_tower.items()
    ]


def _write_tower_batch(transaction: Any, rows: list[dict[str, Any]]) -> tuple[int, int]:
    deleted = transaction.run(RECONCILE_TOWER_QUERY, rows=rows).single()
    deleted_count = int(deleted["count"]) if deleted is not None else 0
    if deleted_count != len(rows):
        raise RuntimeError(f"Could not match every tower in spatial batch ({deleted_count}/{len(rows)}).")

    counts = {"EXPOSED_TO": 0, "NEAR": 0}
    for relationship_type, key, query in (
        ("EXPOSED_TO", "exposed", EXPOSED_QUERY),
        ("NEAR", "near", NEAR_QUERY),
    ):
        links = [
            {"tower_id": row["tower_id"], **relationship}
            for row in rows
            for relationship in row[key]
        ]
        if not links:
            continue
        record = transaction.run(query, rows=links).single()
        count = int(record["count"]) if record is not None else 0
        if count != len(links):
            raise RuntimeError(
                f"Could not write every {relationship_type} relationship ({count}/{len(links)})."
            )
        counts[relationship_type] = count
    return counts["EXPOSED_TO"], counts["NEAR"]


def compute_and_load(
    towers: gpd.GeoDataFrame,
    fires: gpd.GeoDataFrame,
    metadata: dict[str, Any],
    uri: str,
    username: str,
    password: str,
    database: str,
    batch_size: int = BATCH_SIZE,
) -> dict[str, int]:
    relationships = compute_tower_fire_relationships(towers, fires)
    calculation = metadata["calculation"]
    calculation_id = calculation["id"]
    write_rows = _prepare_write_rows(
        towers["tower_id"].tolist(),
        relationships,
        calculation_id,
    )
    counts = {"EXPOSED_TO": 0, "NEAR": 0}

    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        require_schema(driver, database)
        _validate_graph_snapshot(driver, database, towers, fires, metadata)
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
            for start in range(0, len(write_rows), batch_size):
                batch_counts = session.execute_write(
                    _write_tower_batch,
                    write_rows[start : start + batch_size],
                )
                counts["EXPOSED_TO"] += batch_counts[0]
                counts["NEAR"] += batch_counts[1]
            session.run(
                """
                MATCH (node:Calculation {calculation_id: $id})
                SET node.status = 'completed',
                    node.completed_at = $completed_at,
                    node.towers_processed = $towers_processed,
                    node.fires_processed = $fires_processed,
                    node.exposed_relationships = $exposed,
                    node.near_relationships = $near
                """,
                id=calculation_id,
                completed_at=datetime.now(timezone.utc),
                towers_processed=len(towers),
                fires_processed=len(fires),
                exposed=counts["EXPOSED_TO"],
                near=counts["NEAR"],
            ).consume()
    return counts


def main() -> None:
    towers, fires, metadata = _load_inputs(ROOT)
    calculation = metadata["calculation"]
    calculation_id = calculation["id"]
    uri, username, password, database = load_config()
    counts = compute_and_load(
        towers,
        fires,
        metadata,
        uri,
        username,
        password,
        database,
    )
    print(
        f"Calculated and loaded tower-to-fire relationships for "
        f"{len(towers)} towers and {len(fires)} fires."
    )
    print(
        f"EXPOSED_TO={counts['EXPOSED_TO']}, NEAR={counts['NEAR']} "
        f"(outside and within {FIRE_NEAR_THRESHOLD_MI:g} miles)."
    )
    print(f"Calculation record: {calculation_id}")


if __name__ == "__main__":
    main()
