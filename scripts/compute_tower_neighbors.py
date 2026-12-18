"""Compute and load nearby-tower relationships and per-tower neighbor counts.

Usage:
    python scripts/compute_tower_neighbors.py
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

from compute_tower_fire import validate_spatial_frame
from import_graph import (
    BATCH_SIZE,
    NODE_SPECS,
    load_config,
    read_manifest,
    require_schema,
    sha256_file,
    validate_frame,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE_CRS = "EPSG:4326"
PROJECTED_CRS = "EPSG:3310"
METERS_PER_MILE = 1609.344
TOWER_NEAR_THRESHOLD_MI = 5.0
TOWER_NEAR_THRESHOLD_M = TOWER_NEAR_THRESHOLD_MI * METERS_PER_MILE
DELETE_OLD_NEAR_QUERY = """
    UNWIND $rows AS row
    MATCH (tower:Tower {tower_id: row.tower_id})
    OPTIONAL MATCH (tower)-[old:NEAR]->(:Tower)
    WITH tower, collect(old) AS old_relationships
    FOREACH (relationship IN old_relationships | DELETE relationship)
    RETURN count(tower) AS count
"""
WRITE_NEAR_QUERY = """
    UNWIND $rows AS row
    MATCH (tower:Tower {tower_id: row.tower_id})
    MATCH (neighbor:Tower {tower_id: row.neighbor_tower_id})
    MERGE (tower)-[relationship:NEAR]->(neighbor)
    SET relationship += row.properties
    RETURN count(*) AS count
"""
WRITE_DENSITY_QUERY = """
    UNWIND $rows AS row
    MATCH (tower:Tower {tower_id: row.tower_id})
    SET tower.nearby_tower_count = row.neighbor_count,
        tower.nearby_tower_threshold_mi = $threshold_mi,
        tower.nearby_tower_method = 'distinct_tower_records_within_threshold',
        tower.nearby_tower_calculation_id = $calculation_id
    RETURN count(tower) AS count
"""


def compute_tower_neighbors(
    towers: gpd.GeoDataFrame,
    threshold_mi: float = TOWER_NEAR_THRESHOLD_MI,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if not math.isfinite(threshold_mi) or threshold_mi <= 0:
        raise ValueError("The nearby-tower threshold must be a positive finite number of miles.")
    validate_spatial_frame(towers, "towers", "tower_id")
    projected_towers = towers.to_crs(PROJECTED_CRS)
    records = projected_towers.to_dict(orient="records")
    tower_tree = STRtree([row["geometry"] for row in records])
    relationships: list[dict[str, Any]] = []
    neighbors_by_tower = {row["tower_id"]: set() for row in records}
    threshold_m = threshold_mi * METERS_PER_MILE

    for tower in records:
        tower_id = tower["tower_id"]
        point = tower["geometry"]
        candidate_indices = tower_tree.query(
            point,
            predicate="dwithin",
            distance=threshold_m,
        )
        for candidate_index in candidate_indices:
            neighbor = records[int(candidate_index)]
            neighbor_id = neighbor["tower_id"]
            if tower_id >= neighbor_id:
                continue
            distance_m = point.distance(neighbor["geometry"])
            if distance_m > threshold_m:
                continue
            distance_mi = distance_m / METERS_PER_MILE
            relationships.append(
                {
                    "tower_id": tower_id,
                    "neighbor_tower_id": neighbor_id,
                    "properties": {
                        "method": "point_to_point_distance",
                        "distance_mi": distance_mi,
                        "threshold_mi": threshold_mi,
                        "tower_id": tower_id,
                        "neighbor_tower_id": neighbor_id,
                        "source_tower_objectid": int(tower["source_objectid"]),
                        "source_neighbor_objectid": int(neighbor["source_objectid"]),
                    },
                }
            )
            neighbors_by_tower[tower_id].add(neighbor_id)
            neighbors_by_tower[neighbor_id].add(tower_id)

    relationships.sort(key=lambda row: (row["tower_id"], row["neighbor_tower_id"]))
    counts = {tower_id: len(neighbors) for tower_id, neighbors in neighbors_by_tower.items()}
    return relationships, counts


def load_tower_inputs(root: Path) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    manifest, manifest_hash = read_manifest(root)
    path = root / "data" / "processed" / "towers.gpkg"
    if not path.is_file():
        raise RuntimeError(f"Processed tower dataset is missing: {path}")
    towers = gpd.read_file(path, layer="towers")
    validate_spatial_frame(towers, "towers", "tower_id")
    tower_spec = next(spec for spec in NODE_SPECS if spec.name == "towers")
    validate_frame(tower_spec, towers)
    tower_hash = sha256_file(path)
    script_hash = sha256_file(Path(__file__).resolve())

    calculation_identity = {
        "method": "tower_neighbor_count",
        "source_manifest_sha256": manifest_hash,
        "tower_dataset_sha256": tower_hash,
        "calculation_script_sha256": script_hash,
        "projected_crs": PROJECTED_CRS,
        "threshold_mi": TOWER_NEAR_THRESHOLD_MI,
        "pair_rule": "one_edge_from_lexicographically_smaller_tower_id",
        "count_rule": "distinct_other_tower_records_within_threshold",
    }
    identity = json.dumps(calculation_identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    calculation_id = "tower-neighbors-" + hashlib.sha256(identity).hexdigest()
    calculation = {
        "id": calculation_id,
        "properties": {
            "calculation_id": calculation_id,
            "name": "Tower proximity and neighbor counts",
            "method": "tower_neighbor_count",
            "status": "running",
            "input_files": ["data/processed/towers.gpkg"],
            "input_sha256": [tower_hash],
            "source_manifest": "data/raw/manifest.json",
            "source_manifest_sha256": manifest_hash,
            "calculation_script": "scripts/compute_tower_neighbors.py",
            "calculation_script_sha256": script_hash,
            "projected_crs": PROJECTED_CRS,
            "distance_units": "miles",
            "threshold_mi": TOWER_NEAR_THRESHOLD_MI,
            "pair_rule": "Store one NEAR edge from the lexicographically smaller tower_id to the larger tower_id.",
            "count_rule": (
                "For each tower, count distinct other tower records within the inclusive "
                "threshold, considering stored NEAR edges in either direction and excluding itself."
            ),
            "software_versions": [
                f"Python {platform.python_version()}",
                f"GeoPandas {gpd.__version__}",
                f"Shapely {shapely.__version__}",
                f"pyproj {pyproj.__version__}",
            ],
            "started_at": datetime.now(timezone.utc),
        },
    }
    return towers, {
        "source_file": manifest["towers"]["file"],
        "source_sha256": manifest["towers"]["sha256"],
        "tower_dataset_sha256": tower_hash,
        "calculation": calculation,
    }


def validate_graph_towers(driver: Any, database: str, towers: gpd.GeoDataFrame, metadata: dict[str, Any]) -> None:
    expected = {
        row["tower_id"]: int(row["source_objectid"])
        for row in towers[["tower_id", "source_objectid"]].to_dict(orient="records")
    }
    with driver.session(database=database) as session:
        records = {
            record["tower_id"]: record
            for record in session.run(
                "MATCH (node:Tower) RETURN node.tower_id AS tower_id, "
                "node.source_objectid AS source_objectid, node.source_file AS source_file, "
                "node.source_sha256 AS source_sha256"
            )
        }
    if set(records) != set(expected):
        raise RuntimeError("Neo4j Tower IDs do not match the prepared tower dataset.")
    for tower_id, source_objectid in expected.items():
        record = records[tower_id]
        if (
            record["source_objectid"] != source_objectid
            or record["source_file"] != metadata["source_file"]
            or record["source_sha256"] != metadata["source_sha256"]
        ):
            raise RuntimeError(f"Neo4j tower source metadata does not match prepared record {tower_id}.")


def _write_tower_batch(
    transaction: Any,
    tower_rows: list[dict[str, Any]],
    relationship_rows: list[dict[str, Any]],
    calculation_id: str,
    threshold_mi: float,
) -> tuple[int, int]:
    deleted = transaction.run(DELETE_OLD_NEAR_QUERY, rows=tower_rows).single()
    deleted_count = int(deleted["count"]) if deleted is not None else 0
    if deleted_count != len(tower_rows):
        raise RuntimeError(f"Could not reconcile all towers in batch ({deleted_count}/{len(tower_rows)}).")

    link_count = 0
    if relationship_rows:
        written = transaction.run(WRITE_NEAR_QUERY, rows=relationship_rows).single()
        link_count = int(written["count"]) if written is not None else 0
        if link_count != len(relationship_rows):
            raise RuntimeError(
                f"Could not write every nearby-tower relationship "
                f"({link_count}/{len(relationship_rows)})."
            )

    density = transaction.run(
        WRITE_DENSITY_QUERY,
        rows=tower_rows,
        threshold_mi=threshold_mi,
        calculation_id=calculation_id,
    ).single()
    density_count = int(density["count"]) if density is not None else 0
    if density_count != len(tower_rows):
        raise RuntimeError(f"Could not update every tower density ({density_count}/{len(tower_rows)}).")
    return link_count, density_count


def compute_and_load(
    towers: gpd.GeoDataFrame,
    metadata: dict[str, Any],
    uri: str,
    username: str,
    password: str,
    database: str,
    batch_size: int = BATCH_SIZE,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    relationships, neighbor_counts = compute_tower_neighbors(towers)
    calculation = metadata["calculation"]
    calculation_id = calculation["id"]
    relationship_rows_by_tower: dict[str, list[dict[str, Any]]] = {
        tower_id: [] for tower_id in neighbor_counts
    }
    for row in relationships:
        row["properties"]["calculation_id"] = calculation_id
        relationship_rows_by_tower[row["tower_id"]].append(
            {
                "tower_id": row["tower_id"],
                "neighbor_tower_id": row["neighbor_tower_id"],
                "properties": row["properties"],
            }
        )
    tower_rows = [
        {"tower_id": tower_id, "neighbor_count": count}
        for tower_id, count in neighbor_counts.items()
    ]

    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        require_schema(driver, database)
        validate_graph_towers(driver, database, towers, metadata)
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
            for start in range(0, len(tower_rows), batch_size):
                tower_batch = tower_rows[start : start + batch_size]
                relationships_batch = [
                    relationship
                    for tower in tower_batch
                    for relationship in relationship_rows_by_tower[tower["tower_id"]]
                ]
                session.execute_write(
                    _write_tower_batch,
                    tower_batch,
                    relationships_batch,
                    calculation_id,
                    TOWER_NEAR_THRESHOLD_MI,
                )
            session.run(
                """
                MATCH (node:Calculation {calculation_id: $id})
                SET node.status = 'completed',
                    node.completed_at = $completed_at,
                    node.towers_processed = $towers_processed,
                    node.near_relationships = $near_relationships,
                    node.towers_with_neighbors = $towers_with_neighbors,
                    node.maximum_neighbor_count = $maximum_neighbor_count
                """,
                id=calculation_id,
                completed_at=datetime.now(timezone.utc),
                towers_processed=len(towers),
                near_relationships=len(relationships),
                towers_with_neighbors=sum(count > 0 for count in neighbor_counts.values()),
                maximum_neighbor_count=max(neighbor_counts.values(), default=0),
            ).consume()
    return relationships, neighbor_counts


def main() -> None:
    towers, metadata = load_tower_inputs(ROOT)
    uri, username, password, database = load_config()
    relationships, neighbor_counts = compute_and_load(
        towers,
        metadata,
        uri,
        username,
        password,
        database,
    )
    print(f"Processed {len(towers)} towers using a {TOWER_NEAR_THRESHOLD_MI:g}-mile threshold.")
    print(f"Stored {len(relationships)} canonical NEAR relationships.")
    print(
        f"Towers with neighbors={sum(count > 0 for count in neighbor_counts.values())}, "
        f"without neighbors={sum(count == 0 for count in neighbor_counts.values())}, "
        f"maximum neighbor count={max(neighbor_counts.values(), default=0)}."
    )
    print(f"Calculation record: {metadata['calculation']['id']}")


if __name__ == "__main__":
    main()
