"""Compute and load fire-perimeter-to-county intersection relationships.

Usage:
    python scripts/compute_fire_counties.py
"""
from __future__ import annotations

import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pyproj
import shapely
from neo4j import GraphDatabase
from shapely.strtree import STRtree

from compute_tower_fire import SOURCE_CRS, validate_spatial_frame
from import_graph import (
    BATCH_SIZE,
    NODE_SPECS,
    ImportValidationError,
    load_config,
    read_manifest,
    require_schema,
    sha256_file,
    validate_frame,
)

ROOT = Path(__file__).resolve().parents[1]

DELETE_OLD_INTERSECTIONS_QUERY = """
    UNWIND $rows AS row
    MATCH (fire:FirePerimeter {fire_id: row.fire_id})
    OPTIONAL MATCH (fire)-[old:INTERSECTS]->(:County)
    WITH fire, collect(old) AS old_relationships
    FOREACH (relationship IN old_relationships | DELETE relationship)
    RETURN count(fire) AS count
"""
WRITE_INTERSECTIONS_QUERY = """
    UNWIND $rows AS row
    MATCH (fire:FirePerimeter {fire_id: row.fire_id})
    MATCH (county:County {county_geoid: row.county_geoid})
    MERGE (fire)-[relationship:INTERSECTS]->(county)
    SET relationship += row.properties
    RETURN count(*) AS count
"""


def compute_fire_county_intersections(
    fires: gpd.GeoDataFrame,
    counties: gpd.GeoDataFrame,
) -> list[dict[str, Any]]:
    validate_spatial_frame(fires, "fires", "fire_id")
    validate_spatial_frame(counties, "counties", "county_geoid")

    county_records = counties.to_dict(orient="records")
    county_geometries = [row["geometry"] for row in county_records]
    county_tree = STRtree(county_geometries)
    relationships = []

    for fire in fires.to_dict(orient="records"):
        candidate_indices = county_tree.query(fire["geometry"], predicate="intersects")
        for candidate_index in candidate_indices:
            county = county_records[int(candidate_index)]
            relationships.append(
                {
                    "fire_id": fire["fire_id"],
                    "county_geoid": county["county_geoid"],
                    "properties": {
                        "method": "polygon_intersection",
                        "calculation_id": "",
                        "fire_id": fire["fire_id"],
                        "county_geoid": county["county_geoid"],
                        "source_fire_objectid": int(fire["source_objectid"]),
                        "source_county_geoid": county["county_geoid"],
                    },
                }
            )

    relationships.sort(key=lambda row: (row["fire_id"], row["county_geoid"]))
    return relationships


def load_fire_county_inputs(
    root: Path,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, dict[str, Any]]:
    manifest, manifest_hash = read_manifest(root)
    frames: dict[str, gpd.GeoDataFrame] = {}
    processed_hashes: dict[str, str] = {}

    for name in ("fires", "counties"):
        path = root / "data" / "processed" / f"{name}.gpkg"
        if not path.is_file():
            raise ImportValidationError(f"Processed dataset is missing: {path}")
        frame = gpd.read_file(path, layer=name)
        key = "fire_id" if name == "fires" else "county_geoid"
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
    return frames["fires"], frames["counties"], {
        "manifest": manifest,
        "manifest_hash": manifest_hash,
        "processed_hashes": processed_hashes,
        "geometry_dataset_id": geometry_dataset_id,
        "calculation": calculation,
    }


def _build_calculation(
    processed_hashes: dict[str, str],
    manifest_hash: str,
    geometry_dataset_id: str,
) -> dict[str, Any]:
    script_hash = sha256_file(Path(__file__).resolve())
    identity = {
        "method": "fire_county_intersection",
        "fires_sha256": processed_hashes["fires"],
        "counties_sha256": processed_hashes["counties"],
        "source_manifest_sha256": manifest_hash,
        "calculation_script_sha256": script_hash,
        "fire_geometry_dataset_id": geometry_dataset_id,
        "coordinate_crs": SOURCE_CRS,
        "predicate": "polygon_intersection_including_shared_boundaries",
    }
    identity_bytes = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    calculation_id = "fire-counties-" + hashlib.sha256(identity_bytes).hexdigest()
    properties = {
        "calculation_id": calculation_id,
        "name": "Fire perimeter and county intersections",
        "method": identity["method"],
        "status": "running",
        "input_files": ["data/processed/fires.gpkg", "data/processed/counties.gpkg"],
        "input_sha256": [processed_hashes["fires"], processed_hashes["counties"]],
        "source_manifest": "data/raw/manifest.json",
        "source_manifest_sha256": manifest_hash,
        "fire_geometry_dataset_id": geometry_dataset_id,
        "calculation_script": "scripts/compute_fire_counties.py",
        "calculation_script_sha256": script_hash,
        "coordinate_crs": SOURCE_CRS,
        "predicate": (
            "Create an INTERSECTS relationship when the cleaned fire and county polygons "
            "overlap or touch, including a shared boundary."
        ),
        "software_versions": [
            f"Python {platform.python_version()}",
            f"GeoPandas {gpd.__version__}",
            f"Shapely {shapely.__version__}",
            f"pyproj {pyproj.__version__}",
        ],
        "started_at": datetime.now(timezone.utc),
    }
    return {"id": calculation_id, "properties": properties}


def _validate_graph_snapshot(
    driver: Any,
    database: str,
    fires: gpd.GeoDataFrame,
    counties: gpd.GeoDataFrame,
    metadata: dict[str, Any],
) -> None:
    expected_fires = {
        row["fire_id"]: int(row["source_objectid"])
        for row in fires[["fire_id", "source_objectid"]].to_dict(orient="records")
    }
    expected_counties = set(counties["county_geoid"])
    manifest = metadata["manifest"]

    with driver.session(database=database) as session:
        fire_records = {
            record["fire_id"]: record
            for record in session.run(
                "MATCH (node:FirePerimeter) RETURN node.fire_id AS fire_id, "
                "node.source_objectid AS source_objectid, node.source_file AS source_file, "
                "node.source_sha256 AS source_sha256, "
                "node.geometry_dataset_id AS geometry_dataset_id"
            )
        }
        county_records = {
            record["county_geoid"]: record
            for record in session.run(
                "MATCH (node:County) RETURN node.county_geoid AS county_geoid, "
                "node.source_file AS source_file, node.source_sha256 AS source_sha256"
            )
        }
        geometry_records = list(
            session.run(
                "MATCH (node:GeometryDataset) RETURN node.dataset_id AS dataset_id, "
                "node.path AS path, node.layer AS layer, node.crs AS crs, node.sha256 AS sha256"
            )
        )

    if set(fire_records) != set(expected_fires):
        raise RuntimeError("Neo4j FirePerimeter IDs do not match the prepared fire dataset.")
    if set(county_records) != expected_counties:
        raise RuntimeError("Neo4j County IDs do not match the prepared county dataset.")

    for fire_id, source_objectid in expected_fires.items():
        record = fire_records[fire_id]
        if (
            record["source_objectid"] != source_objectid
            or record["source_file"] != manifest["fires"]["file"]
            or record["source_sha256"] != manifest["fires"]["sha256"]
            or record["geometry_dataset_id"] != metadata["geometry_dataset_id"]
        ):
            raise RuntimeError(f"Neo4j fire source or geometry reference does not match {fire_id}.")

    for county_geoid, record in county_records.items():
        if (
            record["source_file"] != manifest["counties"]["file"]
            or record["source_sha256"] != manifest["counties"]["sha256"]
        ):
            raise RuntimeError(
                f"Neo4j county source metadata does not match prepared record {county_geoid}."
            )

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


def _write_fire_batch(
    transaction: Any,
    fire_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, Any]],
) -> int:
    deleted = transaction.run(DELETE_OLD_INTERSECTIONS_QUERY, rows=fire_rows).single()
    deleted_count = int(deleted["count"]) if deleted is not None else 0
    if deleted_count != len(fire_rows):
        raise RuntimeError(
            f"Could not reconcile every fire in the intersection batch "
            f"({deleted_count}/{len(fire_rows)})."
        )

    if not relationship_rows:
        return 0
    written = transaction.run(WRITE_INTERSECTIONS_QUERY, rows=relationship_rows).single()
    written_count = int(written["count"]) if written is not None else 0
    if written_count != len(relationship_rows):
        raise RuntimeError(
            f"Could not write every fire/county intersection "
            f"({written_count}/{len(relationship_rows)})."
        )
    return written_count


def compute_and_load(
    fires: gpd.GeoDataFrame,
    counties: gpd.GeoDataFrame,
    metadata: dict[str, Any],
    uri: str,
    username: str,
    password: str,
    database: str,
    batch_size: int = BATCH_SIZE,
) -> dict[str, int]:
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or batch_size <= 0:
        raise ValueError("The batch size must be a positive integer.")

    relationships = compute_fire_county_intersections(fires, counties)
    calculation = metadata["calculation"]
    calculation_id = calculation["id"]
    by_fire: dict[str, list[dict[str, Any]]] = {
        fire_id: [] for fire_id in fires["fire_id"]
    }
    for row in relationships:
        row["properties"]["calculation_id"] = calculation_id
        by_fire[row["fire_id"]].append(row)

    fire_rows = [{"fire_id": fire_id} for fire_id in fires["fire_id"]]
    counts = {
        "relationships": len(relationships),
        "fires_with_intersections": sum(bool(rows) for rows in by_fire.values()),
        "counties_intersected": len({row["county_geoid"] for row in relationships}),
    }

    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        require_schema(driver, database)
        _validate_graph_snapshot(driver, database, fires, counties, metadata)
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
            for start in range(0, len(fire_rows), batch_size):
                fire_batch = fire_rows[start : start + batch_size]
                relationships_batch = [
                    row
                    for fire_row in fire_batch
                    for row in by_fire[fire_row["fire_id"]]
                ]
                session.execute_write(
                    _write_fire_batch,
                    fire_batch,
                    relationships_batch,
                )
            session.run(
                """
                MATCH (node:Calculation {calculation_id: $id})
                SET node.status = 'completed',
                    node.completed_at = $completed_at,
                    node.fire_perimeters_processed = $fires_processed,
                    node.counties_processed = $counties_processed,
                    node.intersection_relationships = $relationships,
                    node.fires_with_county_intersections = $fires_with_intersections,
                    node.counties_with_fire_intersections = $counties_intersected
                """,
                id=calculation_id,
                completed_at=datetime.now(timezone.utc),
                fires_processed=len(fires),
                counties_processed=len(counties),
                relationships=counts["relationships"],
                fires_with_intersections=counts["fires_with_intersections"],
                counties_intersected=counts["counties_intersected"],
            ).consume()

    return counts


def main() -> None:
    fires, counties, metadata = load_fire_county_inputs(ROOT)
    uri, username, password, database = load_config()
    counts = compute_and_load(
        fires,
        counties,
        metadata,
        uri,
        username,
        password,
        database,
    )
    print(f"Processed {len(fires)} fires and {len(counties)} counties.")
    print(
        f"Stored {counts['relationships']} INTERSECTS relationships: "
        f"{counts['fires_with_intersections']} fires intersect "
        f"{counts['counties_intersected']} counties."
    )
    print(f"Calculation record: {metadata['calculation']['id']}")


if __name__ == "__main__":
    main()
