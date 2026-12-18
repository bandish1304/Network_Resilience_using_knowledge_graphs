"""Read fire results from Neo4j and the matching prepared geometry."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import geopandas as gpd

from import_graph import sha256_file

ROOT = Path(__file__).resolve().parents[1]
FIRE_PATH = ROOT / "data" / "processed" / "fires.gpkg"
CALCULATION_METHODS = (
    "tower_fire_exposure_and_proximity",
    "healthcare_facility_proximity",
)


def list_fires(session: Any) -> list[dict[str, Any]]:
    return [
        dict(record)
        for record in session.run(
            """
            MATCH (fire:FirePerimeter)
            RETURN fire.fire_id AS fire_id, fire.fire_name AS fire_name,
                   fire.year AS year, fire.geometry_dataset_id AS geometry_dataset_id
            ORDER BY fire.year DESC, fire.fire_name, fire.fire_id
            """
        )
    ]


def require_complete_calculations(session: Any) -> None:
    records = list(
        session.run(
            """
            MATCH (calculation:Calculation)
            WHERE calculation.method IN $methods
            RETURN calculation.method AS method, calculation.status AS status
            """,
            methods=list(CALCULATION_METHODS),
        )
    )
    for method in CALCULATION_METHODS:
        statuses = {record["status"] for record in records if record["method"] == method}
        if "completed" not in statuses or "running" in statuses:
            raise RuntimeError(
                f"Fire results are unavailable: calculation {method} is missing, "
                "incomplete, or still running. Complete the spatial loaders first."
            )


def fire_results(session: Any, fire_id: str) -> list[dict[str, Any]]:
    require_complete_calculations(session)
    records = session.run(
        """
        MATCH (fire:FirePerimeter {fire_id: $fire_id})
        MATCH (asset)-[impact:EXPOSED_TO|NEAR]->(fire)
        WHERE asset:Tower OR asset:HealthcareFacility
        OPTIONAL MATCH (asset)-[:LOCATED_IN]->(county:County)
        RETURN CASE WHEN asset:Tower THEN 'Tower' ELSE 'Healthcare facility' END AS asset_type,
               coalesce(asset.tower_id, asset.facility_id) AS asset_id,
               CASE WHEN asset:Tower THEN asset.licensee ELSE asset.name END AS name,
               county.county_name AS county,
               type(impact) AS classification,
               impact.distance_mi AS distance_mi,
               impact.threshold_mi AS threshold_mi,
               asset.location.latitude AS latitude,
               asset.location.longitude AS longitude
        ORDER BY asset_type, classification, asset_id
        """,
        fire_id=fire_id,
    )
    rows = [dict(record) for record in records]
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row["asset_type"], row["asset_id"])
        if key in seen:
            raise RuntimeError(f"Duplicate fire relationship or county assignment for {key}.")
        seen.add(key)
        if row["classification"] not in {"EXPOSED_TO", "NEAR"}:
            raise RuntimeError(f"Unexpected fire relationship for {key}.")
        for field in ("latitude", "longitude", "distance_mi"):
            value = row[field]
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise RuntimeError(f"Missing or invalid {field} for {key}.")
        if not (-90 <= row["latitude"] <= 90 and -180 <= row["longitude"] <= 180):
            raise RuntimeError(f"Invalid WGS84 coordinates for {key}.")
    return rows


def load_fire_geometry(
    fire_id: str,
    geometry_dataset_id: str,
    path: Path = FIRE_PATH,
) -> tuple[dict[str, Any], list[float]]:
    """Load the selected fire only after verifying the graph's dataset checksum."""
    if not re.fullmatch(r"CALFIRE-\d+", fire_id):
        raise ValueError(f"Invalid fire identifier: {fire_id!r}.")
    if not path.is_file():
        raise FileNotFoundError(f"Prepared fire geometry is missing: {path}")
    expected_id = "fires-gpkg-sha256-" + sha256_file(path)
    if geometry_dataset_id != expected_id:
        raise RuntimeError(
            "The prepared fire GeoPackage does not match the selected graph fire's "
            "geometry dataset. Restore the matching file before viewing the map."
        )
    # The identifier is restricted to ASCII digits before use in the GeoPackage filter.
    frame = gpd.read_file(path, layer="fires", where=f"fire_id = '{fire_id}'")
    if len(frame) != 1 or frame.crs is None or frame.crs.to_epsg() != 4326:
        raise RuntimeError(f"Expected one WGS84 fire geometry for {fire_id}.")
    geometry = frame.geometry.iloc[0]
    if geometry is None or geometry.is_empty or not geometry.is_valid:
        raise RuntimeError(f"Fire geometry is missing or invalid for {fire_id}.")
    if geometry.geom_type not in {"Polygon", "MultiPolygon"}:
        raise RuntimeError(f"Unsupported fire geometry type for {fire_id}: {geometry.geom_type}.")
    return json.loads(frame[["geometry"]].to_json()), [float(x) for x in geometry.bounds]


def map_view(bounds: list[float]) -> tuple[float, float, float]:
    west, south, east, north = bounds
    span = max(east - west, north - south, 0.005)
    zoom = max(4.0, min(12.0, math.log2(360 / span) - 1.5))
    return (south + north) / 2, (west + east) / 2, zoom
