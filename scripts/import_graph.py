"""Validate the prepared snapshot and idempotently import graph entities.

Usage:
    python scripts/import_graph.py --validate-only
    python scripts/import_graph.py --limit-per-label 25
    python scripts/import_graph.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import geopandas as gpd
import pandas as pd
from neo4j import GraphDatabase
from neo4j.spatial import WGS84Point
from shapely.geometry import Point as ShapelyPoint

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
RAW_MANIFEST = ROOT / "data" / "raw" / "manifest.json"
CREDENTIALS = ROOT / ".local" / "neo4j-credentials.env"
BATCH_SIZE = 500


class ImportValidationError(ValueError):
    """Raised when an input snapshot cannot be imported safely."""


@dataclass(frozen=True)
class NodeSpec:
    name: str
    label: str
    key: str
    property_types: dict[str, str]
    required: frozenset[str]
    point_geometry: bool = False


NODE_SPECS = (
    NodeSpec(
        name="towers",
        label="Tower",
        key="tower_id",
        property_types={
            "tower_id": "string",
            "uniq_sys_id": "integer",
            "loc_num": "integer",
            "callsign": "string",
            "licensee": "string",
            "structure_type": "string",
            "license_status": "string",
            "address": "string",
            "city": "string",
            "county_recorded": "string",
            "fcc_url": "string",
            "source_objectid": "integer",
            "county_geoid": "string",
            "county_source": "string",
            "county_name": "string",
            "county_mismatch": "boolean",
        },
        required=frozenset(
            {
                "tower_id",
                "uniq_sys_id",
                "loc_num",
                "source_objectid",
                "county_geoid",
                "county_source",
                "county_mismatch",
            }
        ),
        point_geometry=True,
    ),
    NodeSpec(
        name="counties",
        label="County",
        key="county_geoid",
        property_types={
            "county_geoid": "string",
            "county_name": "string",
            "county_label": "string",
            "land_area_m2": "integer",
            "water_area_m2": "integer",
        },
        required=frozenset({"county_geoid", "county_name", "county_label"}),
    ),
    NodeSpec(
        name="fires",
        label="FirePerimeter",
        key="fire_id",
        property_types={
            "fire_id": "string",
            "source_objectid": "integer",
            "fingerprint": "string",
            "fire_name": "string",
            "year": "integer",
            "alarm_date": "date",
            "containment_date": "date",
            "agency": "string",
            "unit_id": "string",
            "cause_code": "integer",
            "gis_acres": "float",
            "irwin_id": "string",
            "inc_num": "string",
            "complex_name": "string",
        },
        required=frozenset({"fire_id", "source_objectid", "fingerprint", "year"}),
    ),
    NodeSpec(
        name="facilities",
        label="HealthcareFacility",
        key="facility_id",
        property_types={
            "facility_id": "string",
            "name": "string",
            "type_code": "string",
            "facility_group": "string",
            "licensed_certified": "string",
            "license_status": "string",
            "capacity": "integer",
            "address": "string",
            "city": "string",
            "zip": "string",
            "county_recorded": "string",
            "county_fips_recorded": "string",
            "hcai_id": "string",
            "data_date": "date",
            "is_core_type": "boolean",
            "county_geoid": "string",
            "county_source": "string",
            "miles_outside_county": "float",
            "county_name": "string",
            "county_mismatch": "boolean",
        },
        required=frozenset(
            {
                "facility_id",
                "county_geoid",
                "county_source",
                "is_core_type",
                "county_mismatch",
            }
        ),
        point_geometry=True,
    ),
)

NODE_QUERIES = {
    "Tower": """
        UNWIND $rows AS row
        MERGE (node:Tower {tower_id: row.id})
        SET node += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
    "County": """
        UNWIND $rows AS row
        MERGE (node:County {county_geoid: row.id})
        SET node += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
    "FirePerimeter": """
        UNWIND $rows AS row
        MERGE (node:FirePerimeter {fire_id: row.id})
        SET node += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
    "HealthcareFacility": """
        UNWIND $rows AS row
        MERGE (node:HealthcareFacility {facility_id: row.id})
        SET node += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
    "Calculation": """
        UNWIND $rows AS row
        MERGE (node:Calculation {calculation_id: row.id})
        ON CREATE SET node += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
    "GeometryDataset": """
        UNWIND $rows AS row
        MERGE (node:GeometryDataset {dataset_id: row.id})
        ON CREATE SET node += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
}

LOCATED_IN_QUERIES = {
    "Tower": """
        UNWIND $rows AS row
        MATCH (node:Tower {tower_id: row.id})
        OPTIONAL MATCH (node)-[old:LOCATED_IN]->(:County)
        FOREACH (relationship IN CASE WHEN old IS NULL THEN [] ELSE [old] END |
            DELETE relationship
        )
        WITH row, node
        MATCH (county:County {county_geoid: row.county_geoid})
        MERGE (node)-[relationship:LOCATED_IN]->(county)
        SET relationship += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
    "HealthcareFacility": """
        UNWIND $rows AS row
        MATCH (node:HealthcareFacility {facility_id: row.id})
        OPTIONAL MATCH (node)-[old:LOCATED_IN]->(:County)
        FOREACH (relationship IN CASE WHEN old IS NULL THEN [] ELSE [old] END |
            DELETE relationship
        )
        WITH row, node
        MATCH (county:County {county_geoid: row.county_geoid})
        MERGE (node)-[relationship:LOCATED_IN]->(county)
        SET relationship += row.properties
        RETURN count(DISTINCT row.id) AS count
    """,
}

REQUIRED_CONSTRAINTS = {
    "tower_id_unique",
    "county_geoid_unique",
    "fire_id_unique",
    "facility_id_unique",
    "calculation_id_unique",
    "geometry_dataset_id_unique",
}
COUNTY_METHODS = {
    "polygon": "point_within_county",
    "nearest": "nearest_county",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(root: Path) -> tuple[dict[str, Any], str]:
    manifest_path = root / "data" / "raw" / "manifest.json"
    if not manifest_path.is_file():
        raise ImportValidationError(f"Missing source manifest: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ImportValidationError(f"Could not read source manifest: {error}") from error
    if not isinstance(manifest, dict):
        raise ImportValidationError("The source manifest must contain a JSON object.")

    root_resolved = root.resolve()
    for spec in NODE_SPECS:
        entry = manifest.get(spec.name)
        if not isinstance(entry, dict):
            raise ImportValidationError(f"Manifest entry is missing for {spec.name}.")
        relative_file = entry.get("file")
        expected_hash = entry.get("sha256")
        if not isinstance(relative_file, str) or not isinstance(expected_hash, str):
            raise ImportValidationError(f"Manifest path or SHA-256 is missing for {spec.name}.")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_hash):
            raise ImportValidationError(f"Manifest SHA-256 is malformed for {spec.name}.")
        source_path = (root / relative_file).resolve()
        try:
            source_path.relative_to(root_resolved)
        except ValueError as error:
            raise ImportValidationError(f"Manifest path escapes the project: {relative_file}") from error
        if not source_path.is_file():
            raise ImportValidationError(f"Source file is missing for {spec.name}: {relative_file}")
        actual_hash = sha256_file(source_path)
        if actual_hash.lower() != expected_hash.lower():
            raise ImportValidationError(
                f"Source checksum mismatch for {spec.name} ({relative_file}); "
                "restore or re-profile the source before importing."
            )
        entry["file"] = relative_file
        entry["sha256"] = expected_hash.lower()
    return manifest, sha256_file(manifest_path)


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def normalize_value(value: Any, kind: str, entity_id: str, field: str) -> Any:
    if _is_missing(value):
        return None
    if hasattr(value, "item"):
        value = value.item()

    if kind == "string":
        if not isinstance(value, str):
            raise ImportValidationError(f"{entity_id}.{field} must be text, not {type(value).__name__}.")
        return value if value.strip() else None
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ImportValidationError(f"{entity_id}.{field} must be an integer.")
        numeric = float(value)
        if not math.isfinite(numeric) or not numeric.is_integer():
            raise ImportValidationError(f"{entity_id}.{field} must be a finite integer.")
        return int(value)
    if kind == "float":
        if isinstance(value, bool):
            raise ImportValidationError(f"{entity_id}.{field} must be numeric.")
        try:
            numeric = float(value)
        except (TypeError, ValueError) as error:
            raise ImportValidationError(f"{entity_id}.{field} must be numeric.") from error
        if not math.isfinite(numeric):
            raise ImportValidationError(f"{entity_id}.{field} must be finite.")
        return numeric
    if kind == "boolean":
        if not isinstance(value, bool):
            raise ImportValidationError(f"{entity_id}.{field} must be a boolean.")
        return value
    if kind == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            if value.strip().casefold() in {"", "nat"}:
                return None
            try:
                return date.fromisoformat(value)
            except ValueError as error:
                raise ImportValidationError(f"{entity_id}.{field} is not an ISO date.") from error
        raise ImportValidationError(f"{entity_id}.{field} must be an ISO date.")
    raise ValueError(f"Unsupported property type: {kind}")


def validate_identifiers(dataset: str, frame: pd.DataFrame) -> None:
    spec = next(spec for spec in NODE_SPECS if spec.name == dataset)
    keys = frame[spec.key]
    if keys.isna().any():
        raise ImportValidationError(f"{dataset} contains a missing {spec.key}.")
    if any(not isinstance(value, str) or not value.strip() for value in keys):
        raise ImportValidationError(f"{dataset}.{spec.key} values must be nonblank text.")
    if keys.duplicated().any():
        raise ImportValidationError(f"{dataset}.{spec.key} values are not unique.")

    patterns = {
        "towers": r"\d+-\d+",
        "counties": r"06\d{3}",
        "fires": r"CALFIRE-\d+",
        "facilities": r"\d{9}",
    }
    if not keys.map(lambda value: re.fullmatch(patterns[dataset], value) is not None).all():
        raise ImportValidationError(f"{dataset}.{spec.key} contains an invalid identifier format.")

    if dataset == "towers":
        expected = (
            frame["uniq_sys_id"].map(lambda value: str(int(value)))
            + "-"
            + frame["loc_num"].map(lambda value: str(int(value)))
        )
        if not expected.reset_index(drop=True).equals(keys.reset_index(drop=True)):
            raise ImportValidationError("tower_id does not match uniq_sys_id and loc_num.")
    elif dataset == "fires":
        expected = "CALFIRE-" + frame["source_objectid"].map(lambda value: str(int(value)))
        if not expected.reset_index(drop=True).equals(keys.reset_index(drop=True)):
            raise ImportValidationError("fire_id does not match source_objectid.")


def validate_frame(spec: NodeSpec, frame: gpd.GeoDataFrame) -> None:
    if frame.empty:
        raise ImportValidationError(f"Processed dataset {spec.name} is empty.")
    missing_columns = set(spec.property_types).difference(frame.columns)
    if missing_columns:
        raise ImportValidationError(
            f"{spec.name} is missing required columns: {', '.join(sorted(missing_columns))}."
        )
    if frame.crs is None or frame.crs.to_epsg() != 4326:
        raise ImportValidationError(f"{spec.name} must use EPSG:4326; found {frame.crs}.")
    if frame.geometry.isna().any() or frame.geometry.is_empty.any():
        raise ImportValidationError(f"{spec.name} contains missing or empty geometries.")
    if not frame.geometry.is_valid.all():
        raise ImportValidationError(f"{spec.name} contains invalid geometries.")
    if spec.name in {"fires", "counties"}:
        allowed_types = {"Polygon", "MultiPolygon"}
        if not frame.geometry.geom_type.isin(allowed_types).all():
            raise ImportValidationError(f"{spec.name} must contain polygon geometries.")
    validate_identifiers(spec.name, frame)


def neo4j_point(geometry: Any, entity_id: str) -> WGS84Point:
    if not isinstance(geometry, ShapelyPoint) or geometry.is_empty:
        raise ImportValidationError(f"{entity_id} must have a nonempty point geometry.")
    if geometry.has_z:
        raise ImportValidationError(f"{entity_id} has a 3D point; only WGS84 longitude/latitude are supported.")
    longitude, latitude = float(geometry.x), float(geometry.y)
    if not math.isfinite(longitude) or not math.isfinite(latitude):
        raise ImportValidationError(f"{entity_id} has non-finite coordinates.")
    if not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
        raise ImportValidationError(f"{entity_id} has out-of-range WGS84 coordinates.")
    return WGS84Point((longitude, latitude))


def build_node_rows(
    spec: NodeSpec,
    frame: gpd.GeoDataFrame,
    source: dict[str, str],
    geometry_dataset_id: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    rows = []
    records = frame.to_dict(orient="records")
    if limit is not None and spec.name != "counties":
        records = records[:limit]

    for record in records:
        entity_id = str(record[spec.key])
        properties = {
            field: normalize_value(record[field], kind, entity_id, field)
            for field, kind in spec.property_types.items()
        }
        for field in spec.required:
            if properties[field] is None:
                raise ImportValidationError(f"{entity_id}.{field} is required.")
        if spec.name in {"towers", "facilities"}:
            if properties["county_source"] not in COUNTY_METHODS:
                raise ImportValidationError(f"{entity_id}.county_source must be polygon or nearest.")
            properties["location"] = neo4j_point(record["geometry"], entity_id)
        if spec.name == "fires":
            if geometry_dataset_id is None:
                raise ImportValidationError("A geometry dataset reference is required for fire nodes.")
            properties["geometry_dataset_id"] = geometry_dataset_id
        properties["source_file"] = source["file"]
        properties["source_sha256"] = source["sha256"]
        rows.append({"id": entity_id, "properties": properties})
    return rows


def build_location_rows(
    node_rows: list[dict[str, Any]],
    calculation_id: str,
) -> list[dict[str, Any]]:
    rows = []
    for row in node_rows:
        properties = row["properties"]
        county_source = properties["county_source"]
        distance = properties.get("miles_outside_county") if county_source == "nearest" else None
        if county_source == "nearest" and distance is None:
            raise ImportValidationError(f"{row['id']} uses nearest-county assignment without a distance.")
        rows.append(
            {
                "id": row["id"],
                "county_geoid": properties["county_geoid"],
                "properties": {
                    "method": COUNTY_METHODS[county_source],
                    "calculation_id": calculation_id,
                    "distance_mi": distance,
                },
            }
        )
    return rows


def load_config() -> tuple[str, str, str, str]:
    values: dict[str, str] = {}
    if CREDENTIALS.is_file():
        for line in CREDENTIALS.read_text(encoding="utf-8").splitlines():
            if not line or line.lstrip().startswith("#"):
                continue
            key, separator, value = line.partition("=")
            if separator:
                values[key.strip()] = value.strip()
    uri = os.environ.get("NEO4J_URI", values.get("NEO4J_URI", "bolt://localhost:7687"))
    username = os.environ.get(
        "NEO4J_USER",
        os.environ.get("NEO4J_USERNAME", values.get("NEO4J_USER", "neo4j")),
    )
    password = os.environ.get("NEO4J_PASSWORD", values.get("NEO4J_PASSWORD", ""))
    database = os.environ.get("NEO4J_DATABASE", values.get("NEO4J_DATABASE", "neo4j"))
    if not password:
        raise RuntimeError(
            "Neo4j password is missing. Set NEO4J_PASSWORD or create .local\\neo4j-credentials.env."
        )
    return uri, username, password, database


def chunked(rows: list[dict[str, Any]], size: int) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def _write_node_batch(transaction: Any, label: str, rows: list[dict[str, Any]]) -> int:
    record = transaction.run(NODE_QUERIES[label], rows=rows).single()
    return int(record["count"]) if record is not None else 0


def _write_entity_batch(
    transaction: Any,
    label: str,
    node_rows: list[dict[str, Any]],
    location_rows: list[dict[str, Any]],
) -> tuple[int, int]:
    if len(node_rows) != len(location_rows):
        raise RuntimeError(f"Cannot import {label}: node and LOCATED_IN row counts differ.")
    node_count = _write_node_batch(transaction, label, node_rows)
    link_query = LOCATED_IN_QUERIES[label]
    record = transaction.run(link_query, rows=location_rows).single()
    link_count = int(record["count"]) if record is not None else 0
    if node_count != len(node_rows) or link_count != len(location_rows):
        raise RuntimeError(
            f"Could not upsert every {label} node and LOCATED_IN relationship "
            f"(nodes {node_count}/{len(node_rows)}, relationships {link_count}/{len(location_rows)})."
        )
    return node_count, link_count


def _write_single_node(transaction: Any, label: str, row: dict[str, Any]) -> int:
    return _write_node_batch(transaction, label, [row])


def require_schema(driver: Any, database: str) -> None:
    with driver.session(database=database) as session:
        names = {record["name"] for record in session.run("SHOW CONSTRAINTS YIELD name RETURN name")}
    missing = REQUIRED_CONSTRAINTS.difference(names)
    if missing:
        raise RuntimeError(
            "Neo4j schema constraints are missing: "
            + ", ".join(sorted(missing))
            + ". Apply scripts\\schema.cypher with scripts\\apply_schema.ps1 first."
        )


def prepare_import(
    root: Path,
    limit_per_label: int | None = None,
) -> dict[str, Any]:
    manifest, manifest_hash = read_manifest(root)
    frames: dict[str, gpd.GeoDataFrame] = {}
    processed_hashes: dict[str, str] = {}
    source_entries = {spec.name: manifest[spec.name] for spec in NODE_SPECS}

    for spec in NODE_SPECS:
        path = root / "data" / "processed" / f"{spec.name}.gpkg"
        if not path.is_file():
            raise ImportValidationError(f"Processed dataset is missing: {path}")
        frame = gpd.read_file(path, layer=spec.name)
        validate_frame(spec, frame)
        frames[spec.name] = frame
        processed_hashes[spec.name] = sha256_file(path)

    county_ids = set(frames["counties"]["county_geoid"])
    for name in ("towers", "facilities"):
        frame = frames[name]
        if frame["county_geoid"].isna().any() or not set(frame["county_geoid"]).issubset(county_ids):
            raise ImportValidationError(f"{name} references a missing or unknown county_geoid.")

    fire_geometry = {
        "dataset_id": f"fires-gpkg-sha256-{processed_hashes['fires']}",
        "path": "data/processed/fires.gpkg",
        "layer": "fires",
        "crs": "EPSG:4326",
        "sha256": processed_hashes["fires"],
        "source_file": source_entries["fires"]["file"],
        "source_sha256": source_entries["fires"]["sha256"],
    }
    geometry_id = fire_geometry["dataset_id"]

    calculation_inputs = ("towers", "facilities", "counties")
    input_files = [f"data/processed/{name}.gpkg" for name in calculation_inputs]
    input_hashes = [processed_hashes[name] for name in calculation_inputs]
    cleaning_script = root / "scripts" / "clean_data.py"
    cleaning_script_hash = sha256_file(cleaning_script)
    calculation_identity = json.dumps(
        {
            "method": "phase2-county-assignment",
            "input_files": input_files,
            "input_sha256": input_hashes,
            "manifest_sha256": manifest_hash,
            "script_sha256": cleaning_script_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    calculation_id = "county-assignment-" + hashlib.sha256(calculation_identity).hexdigest()
    calculation = {
        "calculation_id": calculation_id,
        "name": "Phase 2 county assignment",
        "method": "point_within_county_then_nearest",
        "input_files": input_files,
        "input_sha256": input_hashes,
        "source_manifest": "data/raw/manifest.json",
        "source_manifest_sha256": manifest_hash,
        "cleaning_script": "scripts/clean_data.py",
        "cleaning_script_sha256": cleaning_script_hash,
        "recorded_at": datetime.now(timezone.utc),
        "note": (
            "This import record documents the assignment values in the prepared files. "
            "The original Phase 2 execution timestamp was not retained."
        ),
    }

    nodes: dict[str, list[dict[str, Any]]] = {}
    for spec in NODE_SPECS:
        nodes[spec.name] = build_node_rows(
            spec,
            frames[spec.name],
            source_entries[spec.name],
            geometry_dataset_id=geometry_id if spec.name == "fires" else None,
            limit=limit_per_label,
        )
    locations = {
        name: build_location_rows(nodes[name], calculation_id)
        for name in ("towers", "facilities")
    }
    return {
        "nodes": nodes,
        "locations": locations,
        "geometry_dataset": {
            "id": geometry_id,
            "properties": fire_geometry,
        },
        "calculation": {
            "id": calculation_id,
            "properties": calculation,
        },
        "counts": {name: len(rows) for name, rows in nodes.items()},
    }


def import_prepared(
    prepared: dict[str, Any],
    uri: str,
    username: str,
    password: str,
    database: str,
    batch_size: int,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        require_schema(driver, database)
        with driver.session(database=database) as session:
            for label, key in (
                ("GeometryDataset", "geometry_dataset"),
                ("Calculation", "calculation"),
            ):
                session.execute_write(_write_single_node, label, prepared[key])

            for name in ("counties", "fires"):
                label = next(spec.label for spec in NODE_SPECS if spec.name == name)
                total = 0
                for batch in chunked(prepared["nodes"][name], batch_size):
                    total += session.execute_write(_write_node_batch, label, batch)
                counts[label] = total

            for name in ("towers", "facilities"):
                label = next(spec.label for spec in NODE_SPECS if spec.name == name)
                node_total = 0
                link_total = 0
                node_rows = prepared["nodes"][name]
                location_rows = prepared["locations"][name]
                if len(node_rows) != len(location_rows):
                    raise RuntimeError(f"Prepared {name} nodes and LOCATED_IN rows are inconsistent.")
                node_batches = chunked(node_rows, batch_size)
                location_batches = chunked(location_rows, batch_size)
                for node_batch, location_batch in zip(node_batches, location_batches):
                    node_count, link_count = session.execute_write(
                        _write_entity_batch,
                        label,
                        node_batch,
                        location_batch,
                    )
                    node_total += node_count
                    link_total += link_count
                counts[label] = node_total
                counts[f"{label}.LOCATED_IN"] = link_total
    return counts


def positive_int(value: str) -> int:
    try:
        result = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if result < 1:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and import the prepared disaster-resilience graph.")
    parser.add_argument("--validate-only", action="store_true", help="validate all inputs without connecting to Neo4j")
    parser.add_argument(
        "--limit-per-label",
        type=positive_int,
        help="import at most this many towers, fires, and facilities; all counties are retained",
    )
    parser.add_argument("--batch-size", type=positive_int, default=BATCH_SIZE)
    args = parser.parse_args()

    prepared = prepare_import(ROOT, limit_per_label=args.limit_per_label)
    print("Validated rows: " + ", ".join(f"{name}={count}" for name, count in prepared["counts"].items()))
    if args.validate_only:
        print("Validation only; Neo4j was not modified.")
        return

    uri, username, password, database = load_config()
    counts = import_prepared(prepared, uri, username, password, database, args.batch_size)
    print("Upserted: " + ", ".join(f"{name}={count}" for name, count in counts.items()))


if __name__ == "__main__":
    main()
