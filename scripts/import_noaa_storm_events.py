"""Import NOAA county-level California storm events into Neo4j.

Usage:
    python scripts/download_noaa_storm_events.py
    python scripts/import_noaa_storm_events.py
"""
from __future__ import annotations

import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
from neo4j import GraphDatabase

from download_noaa_storm_events import MANIFEST_PATH, sha256_file
from import_graph import load_config
from noaa_storm_events import NOAA_REQUIRED_COLUMNS, prepare_county_events

ROOT = Path(__file__).resolve().parents[1]
BATCH_SIZE = 500
REQUIRED_CONSTRAINTS = {"county_geoid_unique", "storm_event_id_unique"}
EVENT_COLUMNS = sorted(NOAA_REQUIRED_COLUMNS)

WRITE_EVENTS_QUERY = """
    UNWIND $rows AS row
    MATCH (county:County {county_geoid: row.county_geoid})
    MERGE (event:StormEvent {event_id: row.event_id})
    SET event += row.properties
    OPTIONAL MATCH (event)-[old:AFFECTED_COUNTY]->(:County)
    FOREACH (relationship IN CASE WHEN old IS NULL THEN [] ELSE [old] END |
        DELETE relationship
    )
    WITH row, event, county
    MERGE (event)-[relationship:AFFECTED_COUNTY]->(county)
    SET relationship += row.relationship_properties
    RETURN count(DISTINCT event.event_id) AS count
"""


def _read_manifest(root: Path) -> tuple[dict[str, Any], str]:
    path = root / MANIFEST_PATH.relative_to(ROOT)
    if not path.is_file():
        raise RuntimeError(
            "NOAA source manifest is missing. Run "
            "python scripts/download_noaa_storm_events.py first."
        )
    try:
        manifest_bytes = path.read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read NOAA source manifest: {error}") from error
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        raise RuntimeError("NOAA source manifest has an invalid structure.")

    manifest_files = []
    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise RuntimeError("NOAA source manifest contains an invalid file entry.")
        relative_path = entry.get("path")
        expected_hash = entry.get("sha256")
        if not isinstance(relative_path, str) or not isinstance(expected_hash, str):
            raise RuntimeError("NOAA manifest file path or checksum is missing.")
        path = (root / relative_path).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError as error:
            raise RuntimeError(f"NOAA manifest path escapes project: {relative_path}") from error
        if not path.is_file():
            raise RuntimeError(f"NOAA source file is missing: {relative_path}")
        actual_hash = sha256_file(path)
        if actual_hash.lower() != expected_hash.lower():
            raise RuntimeError(f"NOAA source checksum mismatch: {relative_path}")
        manifest_files.append({**entry, "absolute_path": path})

    if not manifest_files:
        raise RuntimeError("NOAA manifest contains no details files.")
    manifest["files"] = manifest_files
    return manifest, hashlib.sha256(manifest_bytes).hexdigest()


def _load_county_geoids(root: Path) -> tuple[set[str], str]:
    path = root / "data" / "processed" / "counties.gpkg"
    if not path.is_file():
        raise RuntimeError(f"Prepared county dataset is missing: {path}")
    frame = gpd.read_file(path, layer="counties")
    if "county_geoid" not in frame.columns or frame["county_geoid"].isna().any():
        raise RuntimeError("Prepared counties do not contain valid county_geoid values.")
    geoids = {str(value) for value in frame["county_geoid"]}
    if len(geoids) != len(frame) or len(geoids) != 58:
        raise RuntimeError(
            f"Expected 58 unique California county GEOIDs; found {len(geoids)}."
        )
    return geoids, sha256_file(path)


def _read_events(
    root: Path,
    manifest: dict[str, Any],
    county_geoids: set[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    events: list[dict[str, Any]] = []
    counts = {
        "rows_read": 0,
        "california_rows": 0,
        "california_county_rows": 0,
        "california_non_county_rows": 0,
        "non_california_rows": 0,
    }
    for source in manifest["files"]:
        file_events: list[dict[str, Any]] = []
        file_counts = {key: 0 for key in counts}
        try:
            for chunk in pd.read_csv(
                source["absolute_path"],
                compression="gzip",
                dtype=str,
                usecols=EVENT_COLUMNS,
                chunksize=50000,
                encoding="latin-1",
                keep_default_na=False,
            ):
                chunk_events, chunk_counts = prepare_county_events(
                    chunk,
                    county_geoids,
                    source["path"],
                    source["sha256"],
                )
                file_events.extend(chunk_events)
                for key, value in chunk_counts.items():
                    file_counts[key] += value
        except (OSError, EOFError, pd.errors.ParserError) as error:
            raise RuntimeError(
                f"Could not parse NOAA details file {source['path']}: {error}"
            ) from error

        if any(event["properties"]["event_year"] != source["year"] for event in file_events):
            raise RuntimeError(
                f"NOAA events in {source['path']} do not match its data year."
            )
        events.extend(file_events)
        for key, value in file_counts.items():
            counts[key] += value

    if len({event["event_id"] for event in events}) != len(events):
        raise RuntimeError("NOAA EVENT_ID values are not unique across the selected files.")
    return events, counts


def _build_calculation(
    events: list[dict[str, Any]],
    source_manifest_hash: str,
    source_paths: list[str],
    source_hashes: list[str],
    counties_hash: str,
) -> dict[str, Any]:
    script_paths = [
        Path(__file__).resolve(),
        ROOT / "scripts" / "noaa_storm_events.py",
        ROOT / "scripts" / "download_noaa_storm_events.py",
    ]
    script_hashes = [sha256_file(path) for path in script_paths]
    identity = {
        "method": "noaa_storm_event_county_import",
        "source_hashes": source_hashes,
        "counties_sha256": counties_hash,
        "script_sha256": script_hashes,
        "event_count": len(events),
    }
    identity_hash = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    calculation_id = f"noaa-storm-events-{identity_hash}"
    properties = {
        "calculation_id": calculation_id,
        "name": "NOAA Storm Events county-level California import",
        "method": identity["method"],
        "status": "running",
        "source_manifest": "data/raw/noaa_storm_events/manifest.json",
        "source_manifest_sha256": source_manifest_hash,
        "source_files": source_paths,
        "source_sha256": source_hashes,
        "county_dataset": "data/processed/counties.gpkg",
        "county_dataset_sha256": counties_hash,
        "calculation_scripts": [
            "scripts/import_noaa_storm_events.py",
            "scripts/noaa_storm_events.py",
            "scripts/download_noaa_storm_events.py",
        ],
        "calculation_script_sha256": script_hashes,
        "software_versions": [
            f"Python {platform.python_version()}",
            f"pandas {pd.__version__}",
            f"GeoPandas {gpd.__version__}",
        ],
        "scope": "California NOAA records with CZ_TYPE=C from 2000 onward",
        "location_precision": "county",
        "started_at": datetime.now(timezone.utc),
        "event_count": len(events),
    }
    return {"id": calculation_id, "properties": properties}


def _write_batch(transaction: Any, rows: list[dict[str, Any]]) -> int:
    record = transaction.run(WRITE_EVENTS_QUERY, rows=rows).single()
    count = int(record["count"]) if record is not None else 0
    if count != len(rows):
        raise RuntimeError(f"Could not write every NOAA event in batch ({count}/{len(rows)}).")
    return count


def import_events(
    events: list[dict[str, Any]],
    counts: dict[str, int],
    calculation: dict[str, Any],
    snapshot_id: str,
    uri: str,
    username: str,
    password: str,
    database: str,
) -> dict[str, int]:
    calculation_id = calculation["id"]
    for event in events:
        event["properties"]["calculation_id"] = calculation_id
        event["properties"]["source_snapshot_id"] = snapshot_id
        event["relationship_properties"]["calculation_id"] = calculation_id
        event["relationship_properties"]["source_snapshot_id"] = snapshot_id

    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        with driver.session(database=database) as session:
            constraint_names = {
                record["name"]
                for record in session.run("SHOW CONSTRAINTS YIELD name RETURN name")
            }
        missing = REQUIRED_CONSTRAINTS.difference(constraint_names)
        if missing:
            raise RuntimeError(
                "Neo4j schema constraints are missing: "
                + ", ".join(sorted(missing))
                + ". Apply scripts\\schema.cypher first."
            )

        with driver.session(database=database) as session:
            graph_geoids = {
                record["county_geoid"]
                for record in session.run(
                    "MATCH (county:County) RETURN county.county_geoid AS county_geoid"
                )
            }
            expected_geoids = {event["county_geoid"] for event in events}
            if not expected_geoids.issubset(graph_geoids):
                raise RuntimeError("One or more NOAA events reference missing graph counties.")

            session.run(
                """
                MATCH (calculation:Calculation)
                WHERE calculation.method = 'noaa_storm_event_county_import'
                  AND calculation.status = 'completed'
                SET calculation.status = 'superseded'
                """
            ).consume()
            session.execute_write(
                lambda tx: tx.run(
                    """
                    MERGE (calculation:Calculation {calculation_id: $id})
                    SET calculation += $properties
                    """,
                    id=calculation_id,
                    properties=calculation["properties"],
                ).consume()
            )
            written = 0
            for start in range(0, len(events), BATCH_SIZE):
                batch = events[start : start + BATCH_SIZE]
                written += session.execute_write(_write_batch, batch)

            stale = session.run(
                """
                MATCH (event:StormEvent)
                WHERE event.source_snapshot_id IS NULL
                   OR event.source_snapshot_id <> $snapshot_id
                DETACH DELETE event
                RETURN count(*) AS count
                """,
                snapshot_id=snapshot_id,
            ).single()
            stale_count = int(stale["count"]) if stale is not None else 0

            session.run(
                """
                MATCH (calculation:Calculation {calculation_id: $id})
                SET calculation.status = 'completed',
                    calculation.completed_at = $completed_at,
                    calculation.event_count = $event_count,
                    calculation.county_relationship_count = $relationship_count,
                    calculation.rows_read = $rows_read,
                    calculation.california_rows = $california_rows,
                    calculation.california_county_rows = $california_county_rows,
                    calculation.california_non_county_rows =
                        $california_non_county_rows,
                    calculation.non_california_rows = $non_california_rows,
                    calculation.stale_events_removed = $stale_count
                """,
                id=calculation_id,
                completed_at=datetime.now(timezone.utc),
                event_count=written,
                relationship_count=written,
                rows_read=counts["rows_read"],
                california_rows=counts["california_rows"],
                california_county_rows=counts["california_county_rows"],
                california_non_county_rows=counts["california_non_county_rows"],
                non_california_rows=counts["non_california_rows"],
                stale_count=stale_count,
            ).consume()

    return {"events": written, "county_relationships": written, "stale_events_removed": stale_count}


def main() -> None:
    manifest, manifest_hash = _read_manifest(ROOT)
    county_geoids, counties_hash = _load_county_geoids(ROOT)
    events, counts = _read_events(ROOT, manifest, county_geoids)
    source_hashes = [source["sha256"] for source in manifest["files"]]
    snapshot_id = hashlib.sha256(
        json.dumps(
            {
                "source_hashes": source_hashes,
                "county_dataset_sha256": counties_hash,
                "scope": "California NOAA records with CZ_TYPE=C from 2000 onward",
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    calculation = _build_calculation(
        events,
        manifest_hash,
        [source["path"] for source in manifest["files"]],
        source_hashes,
        counties_hash,
    )
    uri, username, password, database = load_config()
    result = import_events(
        events,
        counts,
        calculation,
        snapshot_id,
        uri,
        username,
        password,
        database,
    )
    print(
        f"Imported {result['events']} California county-level NOAA events "
        f"and {result['county_relationships']} AFFECTED_COUNTY links."
    )
    print(
        f"Source rows: {counts['rows_read']}; California: {counts['california_rows']}; "
        f"county-level: {counts['california_county_rows']}; "
        f"non-county California exclusions: {counts['california_non_county_rows']}; "
        f"other-state exclusions: {counts['non_california_rows']}."
    )
    print(f"Calculation record: {calculation['id']}")


if __name__ == "__main__":
    main()
