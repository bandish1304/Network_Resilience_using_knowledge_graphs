"""Compare representative Neo4j spatial links with direct GeoPandas/Shapely checks.

Usage:
    python scripts/validate_spatial_results.py
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import geopandas as gpd
from neo4j import GraphDatabase

from compute_tower_fire import validate_spatial_frame
from import_graph import NODE_SPECS, load_config, read_manifest, validate_frame

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_FIRE_ID = "CALFIRE-3293"
PROJECTED_CRS = "EPSG:3310"
METERS_PER_MILE = 1609.344
FIRE_NEAR_THRESHOLD_MI = 3.0
TOWER_NEAR_THRESHOLD_MI = 5.0
DISTANCE_TOLERANCE_MI = 1e-8
NEAR_THRESHOLD_BAND_MI = 0.1
NEAR_THRESHOLD_CASES = (
    {
        "name": "tower/fire inside",
        "family": "tower_fire",
        "left_id": "13005-7",
        "right_id": "CALFIRE-7118",
        "threshold_mi": 3.0,
        "has_link": True,
    },
    {
        "name": "tower/fire outside",
        "family": "tower_fire",
        "left_id": "12270-3",
        "right_id": "CALFIRE-5449",
        "threshold_mi": 3.0,
        "has_link": False,
    },
    {
        "name": "facility/fire inside",
        "family": "facility_fire",
        "left_id": "630019115",
        "right_id": "CALFIRE-5923",
        "threshold_mi": 3.0,
        "has_link": True,
    },
    {
        "name": "facility/fire outside",
        "family": "facility_fire",
        "left_id": "630027003",
        "right_id": "CALFIRE-2026",
        "threshold_mi": 3.0,
        "has_link": False,
    },
    {
        "name": "tower/tower inside",
        "family": "tower_tower",
        "left_id": "13068-13",
        "right_id": "13068-14",
        "threshold_mi": 5.0,
        "has_link": True,
    },
    {
        "name": "tower/tower outside",
        "family": "tower_tower",
        "left_id": "11940-37",
        "right_id": "12738-4",
        "threshold_mi": 5.0,
        "has_link": False,
    },
    {
        "name": "facility/tower inside",
        "family": "facility_tower",
        "left_id": "630025143",
        "right_id": "12546-156",
        "threshold_mi": 5.0,
        "has_link": True,
    },
    {
        "name": "facility/tower outside",
        "family": "facility_tower",
        "left_id": "630028435",
        "right_id": "12449-39",
        "threshold_mi": 5.0,
        "has_link": False,
    },
)


def _load_frames(root: Path) -> tuple[dict[str, gpd.GeoDataFrame], dict[str, Any]]:
    manifest, _ = read_manifest(root)
    frames: dict[str, gpd.GeoDataFrame] = {}
    for name, key in (
        ("towers", "tower_id"),
        ("facilities", "facility_id"),
        ("fires", "fire_id"),
        ("counties", "county_geoid"),
    ):
        path = root / "data" / "processed" / f"{name}.gpkg"
        if not path.is_file():
            raise RuntimeError(f"Processed dataset is missing: {path}")
        frame = gpd.read_file(path, layer=name)
        validate_spatial_frame(frame, name, key)
        spec = next(spec for spec in NODE_SPECS if spec.name == name)
        validate_frame(spec, frame)
        frames[name] = frame
    return frames, manifest


def _assert_source(
    record: dict[str, Any],
    entity_id: str,
    manifest: dict[str, Any],
) -> None:
    source = manifest[entity_id]
    if record.get("source_file") != source["file"] or record.get("source_sha256") != source["sha256"]:
        raise RuntimeError(f"Neo4j source metadata does not match the manifest for {entity_id}.")


def _assert_close(actual: Any, expected: float, description: str) -> None:
    if actual is None or not math.isclose(
        float(actual),
        expected,
        rel_tol=0.0,
        abs_tol=DISTANCE_TOLERANCE_MI,
    ):
        raise RuntimeError(
            f"{description}: graph distance {actual!r} does not match "
            f"independent distance {expected:.12f} miles."
        )


def _select_fire_point_samples(
    frames: dict[str, gpd.GeoDataFrame],
    graph_rows: list[dict[str, Any]],
) -> dict[tuple[str, str], str]:
    graph_by_point = {(row["kind"], row["entity_id"]): row for row in graph_rows}
    selections: dict[tuple[str, str], str] = {}
    id_columns = {"tower": "tower_id", "facility": "facility_id"}
    frame_names = {"tower": "towers", "facility": "facilities"}

    for kind in ("tower", "facility"):
        for relationship_type in ("EXPOSED_TO", "NEAR"):
            candidates = sorted(
                row["entity_id"]
                for row in graph_rows
                if row["kind"] == kind and row["relationship_type"] == relationship_type
            )
            if not candidates:
                raise RuntimeError(
                    f"No {kind} {relationship_type} sample exists for {SAMPLE_FIRE_ID}."
                )
            selections[(kind, relationship_type)] = candidates[0]

        existing_ids = {
            entity_id
            for sample_kind, entity_id in graph_by_point
            if sample_kind == kind
        }
        frame = frames[frame_names[kind]]
        control_candidates = sorted(set(frame[id_columns[kind]]) - existing_ids)
        if not control_candidates:
            raise RuntimeError(f"No {kind} outside-fire control is available.")
        selections[(kind, "NO_LINK")] = control_candidates[0]
    return selections


def _validate_point_fire(
    session: Any,
    frames: dict[str, gpd.GeoDataFrame],
    manifest: dict[str, Any],
) -> list[dict[str, Any]]:
    graph_rows = [
        dict(row)
        for row in session.run(
            """
            MATCH (point)-[relationship:EXPOSED_TO|NEAR]->
                  (fire:FirePerimeter {fire_id: $fire_id})
            WHERE point:Tower OR point:HealthcareFacility
            RETURN CASE WHEN point:Tower THEN 'tower' ELSE 'facility' END AS kind,
                   coalesce(point.tower_id, point.facility_id) AS entity_id,
                   point.source_objectid AS source_objectid,
                   point.source_file AS source_file,
                   point.source_sha256 AS source_sha256,
                   type(relationship) AS relationship_type,
                   relationship.method AS method,
                   relationship.distance_mi AS distance_mi,
                   relationship.threshold_mi AS threshold_mi,
                   relationship.source_tower_objectid AS source_tower_objectid,
                   relationship.source_facility_id AS source_facility_id,
                   relationship.source_fire_objectid AS source_fire_objectid,
                   fire.source_objectid AS fire_source_objectid,
                   fire.source_file AS fire_source_file,
                   fire.source_sha256 AS fire_source_sha256
            """,
            fire_id=SAMPLE_FIRE_ID,
        )
    ]
    selections = _select_fire_point_samples(frames, graph_rows)
    graph_by_point = {(row["kind"], row["entity_id"]): row for row in graph_rows}
    if len(graph_by_point) != len(graph_rows):
        raise RuntimeError(f"Duplicate point/fire relationships exist for {SAMPLE_FIRE_ID}.")

    fire_frame = frames["fires"].set_index("fire_id")
    fire_source_objectid = int(fire_frame.loc[SAMPLE_FIRE_ID, "source_objectid"])
    fire_geometry = (
        frames["fires"]
        .to_crs(PROJECTED_CRS)
        .set_index("fire_id")
        .geometry.loc[SAMPLE_FIRE_ID]
    )
    if len(graph_rows) == 0:
        raise RuntimeError(f"No graph exposure/proximity links were found for {SAMPLE_FIRE_ID}.")

    results = []
    for (kind, expected_category), entity_id in selections.items():
        frame_name = "towers" if kind == "tower" else "facilities"
        id_column = "tower_id" if kind == "tower" else "facility_id"
        source_column = "source_objectid" if kind == "tower" else None
        frame = frames[frame_name]
        source = frame.set_index(id_column)
        input_geometry = (
            frame.to_crs(PROJECTED_CRS)
            .set_index(id_column)
            .geometry.loc[entity_id]
        )
        distance_m = float(input_geometry.distance(fire_geometry))
        is_exposed = fire_geometry.covers(input_geometry)
        if is_exposed:
            expected_type = "EXPOSED_TO"
            expected_distance_mi = 0.0
            expected_method = "point_covered_by_fire"
        elif distance_m <= FIRE_NEAR_THRESHOLD_MI * METERS_PER_MILE:
            expected_type = "NEAR"
            expected_distance_mi = distance_m / METERS_PER_MILE
            expected_method = "point_to_fire_distance"
        else:
            expected_type = None
            expected_distance_mi = distance_m / METERS_PER_MILE
            expected_method = None

        expected_category_for_point = expected_type if expected_type is not None else "NO_LINK"
        if expected_category_for_point != expected_category:
            raise RuntimeError(
                f"Independent result for {kind} {entity_id} is {expected_category_for_point}, "
                f"not the selected sample category {expected_category}."
            )

        graph_record = graph_by_point.get((kind, entity_id))
        if expected_type is None:
            if graph_record is not None:
                raise RuntimeError(
                    f"Graph has an unexpected {graph_record['relationship_type']} link for "
                    f"{kind} {entity_id} to {SAMPLE_FIRE_ID}."
                )
        else:
            if graph_record is None or graph_record["relationship_type"] != expected_type:
                raise RuntimeError(
                    f"Graph relationship type for {kind} {entity_id} does not match "
                    f"independent result {expected_type}."
                )
            if graph_record["method"] != expected_method:
                raise RuntimeError(f"Graph method is incorrect for {kind} {entity_id}.")
            _assert_close(
                graph_record["distance_mi"],
                expected_distance_mi,
                f"{kind} {entity_id} to {SAMPLE_FIRE_ID}",
            )
            if int(graph_record["source_fire_objectid"]) != fire_source_objectid:
                raise RuntimeError(f"Fire source ID is incorrect on the link for {entity_id}.")
            if int(graph_record["fire_source_objectid"]) != fire_source_objectid:
                raise RuntimeError(f"Neo4j fire source ID is incorrect for {SAMPLE_FIRE_ID}.")
            _assert_source(
                {
                    "source_file": graph_record["fire_source_file"],
                    "source_sha256": graph_record["fire_source_sha256"],
                },
                "fires",
                manifest,
            )
            _assert_source(graph_record, frame_name, manifest)
            if kind == "tower":
                expected_source_id = int(source.loc[entity_id, source_column])
                if int(graph_record["source_tower_objectid"]) != expected_source_id:
                    raise RuntimeError(f"Tower source ID is incorrect on the link for {entity_id}.")
            else:
                if graph_record["source_facility_id"] != entity_id:
                    raise RuntimeError(f"Facility source ID is incorrect on the link for {entity_id}.")
            if expected_type == "NEAR" and not math.isclose(
                float(graph_record["threshold_mi"]),
                FIRE_NEAR_THRESHOLD_MI,
                rel_tol=0.0,
                abs_tol=1e-12,
            ):
                raise RuntimeError(f"Fire proximity threshold is incorrect for {entity_id}.")

        results.append(
            {
                "kind": kind,
                "entity_id": entity_id,
                "expected": expected_category_for_point,
                "distance_mi": expected_distance_mi,
            }
        )
    return results


def _validate_tower_neighbors(
    session: Any,
    towers: gpd.GeoDataFrame,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    pivot = session.run(
        """
        MATCH (tower:Tower)
        WHERE tower.nearby_tower_count IS NOT NULL
        RETURN tower.tower_id AS tower_id,
               tower.nearby_tower_count AS neighbor_count,
               tower.source_file AS source_file,
               tower.source_sha256 AS source_sha256
        ORDER BY neighbor_count DESC, tower_id
        LIMIT 1
        """
    ).single()
    if pivot is None:
        raise RuntimeError("No tower with a stored nearby_tower_count was found.")
    _assert_source(dict(pivot), "towers", manifest)
    pivot_id = pivot["tower_id"]

    projected = towers.to_crs(PROJECTED_CRS).set_index("tower_id")
    source_ids = towers.set_index("tower_id")["source_objectid"].map(int).to_dict()
    pivot_geometry = projected.geometry.loc[pivot_id]
    threshold_m = TOWER_NEAR_THRESHOLD_MI * METERS_PER_MILE
    expected: dict[str, float] = {}
    for neighbor_id, geometry in projected.geometry.items():
        if neighbor_id == pivot_id:
            continue
        distance_m = float(pivot_geometry.distance(geometry))
        if distance_m <= threshold_m:
            expected[neighbor_id] = distance_m / METERS_PER_MILE

    graph_rows = [
        dict(row)
        for row in session.run(
            """
            MATCH (pivot:Tower {tower_id: $tower_id})-[relationship:NEAR]-(neighbor:Tower)
            RETURN neighbor.tower_id AS neighbor_id,
                   relationship.distance_mi AS distance_mi,
                   relationship.threshold_mi AS threshold_mi,
                   relationship.method AS method,
                   relationship.tower_id AS relationship_tower_id,
                   relationship.neighbor_tower_id AS relationship_neighbor_id,
                   relationship.source_tower_objectid AS source_tower_objectid,
                   relationship.source_neighbor_objectid AS source_neighbor_objectid
            """,
            tower_id=pivot_id,
        )
    ]
    actual = {row["neighbor_id"]: row for row in graph_rows}
    if len(actual) != len(graph_rows) or set(actual) != set(expected):
        raise RuntimeError(
            f"Tower neighbor set mismatch for {pivot_id}: "
            f"graph={len(actual)}, independent={len(expected)}."
        )
    for neighbor_id, graph_record in actual.items():
        _assert_close(
            graph_record["distance_mi"],
            expected[neighbor_id],
            f"tower pair {pivot_id}/{neighbor_id}",
        )
        if (
            graph_record["method"] != "point_to_point_distance"
            or float(graph_record["threshold_mi"]) != TOWER_NEAR_THRESHOLD_MI
        ):
            raise RuntimeError(f"Tower neighbor method/threshold is incorrect for {neighbor_id}.")
        left_id = graph_record["relationship_tower_id"]
        right_id = graph_record["relationship_neighbor_id"]
        if {left_id, right_id} != {pivot_id, neighbor_id} or left_id >= right_id:
            raise RuntimeError(f"Tower relationship endpoint keys are incorrect for {pivot_id}/{neighbor_id}.")
        if graph_record["source_tower_objectid"] != source_ids[left_id] or (
            graph_record["source_neighbor_objectid"] != source_ids[right_id]
        ):
            raise RuntimeError(f"Tower source IDs are incorrect for pair {left_id}/{right_id}.")

    if int(pivot["neighbor_count"]) != len(expected):
        raise RuntimeError(f"Stored density is incorrect for tower {pivot_id}.")
    return {"tower_id": pivot_id, "neighbor_count": len(expected)}


def _validate_facility_towers(
    session: Any,
    facilities: gpd.GeoDataFrame,
    towers: gpd.GeoDataFrame,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    pivot = session.run(
        """
        MATCH (facility:HealthcareFacility)
        WHERE facility.nearby_tower_count IS NOT NULL
        RETURN facility.facility_id AS facility_id,
               facility.nearby_tower_count AS neighbor_count,
               facility.source_file AS source_file,
               facility.source_sha256 AS source_sha256
        ORDER BY neighbor_count DESC, facility_id
        LIMIT 1
        """
    ).single()
    if pivot is None:
        raise RuntimeError("No facility with a stored nearby_tower_count was found.")
    _assert_source(dict(pivot), "facilities", manifest)
    facility_id = pivot["facility_id"]

    projected_facilities = facilities.to_crs(PROJECTED_CRS).set_index("facility_id")
    projected_towers = towers.to_crs(PROJECTED_CRS).set_index("tower_id")
    source_tower_ids = towers.set_index("tower_id")["source_objectid"].map(int).to_dict()
    facility_geometry = projected_facilities.geometry.loc[facility_id]
    threshold_m = TOWER_NEAR_THRESHOLD_MI * METERS_PER_MILE
    expected: dict[str, float] = {}
    for tower_id, geometry in projected_towers.geometry.items():
        distance_m = float(facility_geometry.distance(geometry))
        if distance_m <= threshold_m:
            expected[tower_id] = distance_m / METERS_PER_MILE

    graph_rows = [
        dict(row)
        for row in session.run(
            """
            MATCH (facility:HealthcareFacility {facility_id: $facility_id})
                  -[relationship:NEAR]->(tower:Tower)
            RETURN tower.tower_id AS tower_id,
                   relationship.distance_mi AS distance_mi,
                   relationship.threshold_mi AS threshold_mi,
                   relationship.method AS method,
                   relationship.source_facility_id AS source_facility_id,
                   relationship.source_tower_objectid AS source_tower_objectid
            """,
            facility_id=facility_id,
        )
    ]
    actual = {row["tower_id"]: row for row in graph_rows}
    if len(actual) != len(graph_rows) or set(actual) != set(expected):
        raise RuntimeError(
            f"Facility/tower set mismatch for {facility_id}: "
            f"graph={len(actual)}, independent={len(expected)}."
        )
    for tower_id, graph_record in actual.items():
        _assert_close(
            graph_record["distance_mi"],
            expected[tower_id],
            f"facility/tower pair {facility_id}/{tower_id}",
        )
        if (
            graph_record["method"] != "point_to_point_distance"
            or float(graph_record["threshold_mi"]) != TOWER_NEAR_THRESHOLD_MI
            or graph_record["source_facility_id"] != facility_id
            or graph_record["source_tower_objectid"] != source_tower_ids[tower_id]
        ):
            raise RuntimeError(f"Facility/tower relationship properties are incorrect for {tower_id}.")

    if int(pivot["neighbor_count"]) != len(expected):
        raise RuntimeError(f"Stored density is incorrect for facility {facility_id}.")
    return {"facility_id": facility_id, "neighbor_count": len(expected)}


def _validate_fire_counties(
    session: Any,
    fires: gpd.GeoDataFrame,
    counties: gpd.GeoDataFrame,
) -> dict[str, Any]:
    fire_geometry = fires.set_index("fire_id").geometry.loc[SAMPLE_FIRE_ID]
    expected = {
        row["county_geoid"]
        for row in counties[["county_geoid", "geometry"]].to_dict(orient="records")
        if fire_geometry.intersects(row["geometry"])
    }
    graph_rows = [
        row["county_geoid"]
        for row in session.run(
            """
            MATCH (:FirePerimeter {fire_id: $fire_id})-[:INTERSECTS]->(county:County)
            RETURN county.county_geoid AS county_geoid
            """,
            fire_id=SAMPLE_FIRE_ID,
        )
    ]
    actual = set(graph_rows)
    if len(actual) != len(graph_rows):
        raise RuntimeError(f"Duplicate fire/county links exist for {SAMPLE_FIRE_ID}.")
    if actual != expected:
        raise RuntimeError(
            f"Fire/county set mismatch for {SAMPLE_FIRE_ID}: "
            f"graph={sorted(actual)}, independent={sorted(expected)}."
        )
    return {"fire_id": SAMPLE_FIRE_ID, "counties": sorted(expected)}


def _validate_threshold_edges(
    session: Any,
    frames: dict[str, gpd.GeoDataFrame],
    manifest: dict[str, Any],
) -> list[dict[str, Any]]:
    projected = {
        name: frame.to_crs(PROJECTED_CRS).set_index(key)
        for name, frame, key in (
            ("towers", frames["towers"], "tower_id"),
            ("facilities", frames["facilities"], "facility_id"),
            ("fires", frames["fires"], "fire_id"),
        )
    }
    source_frames = {
        name: frame.set_index(key, drop=False)
        for name, frame, key in (
            ("towers", frames["towers"], "tower_id"),
            ("facilities", frames["facilities"], "facility_id"),
            ("fires", frames["fires"], "fire_id"),
        )
    }
    graph_queries = {
        "tower_fire": """
            MATCH (left:Tower {tower_id: $left_id})
            MATCH (right:FirePerimeter {fire_id: $right_id})
            OPTIONAL MATCH (left)-[relationship:NEAR]->(right)
            RETURN count(relationship) AS count,
                   collect(properties(relationship)) AS relationships,
                   left.source_file AS left_source_file,
                   left.source_sha256 AS left_source_sha256,
                   right.source_file AS right_source_file,
                   right.source_sha256 AS right_source_sha256
        """,
        "facility_fire": """
            MATCH (left:HealthcareFacility {facility_id: $left_id})
            MATCH (right:FirePerimeter {fire_id: $right_id})
            OPTIONAL MATCH (left)-[relationship:NEAR]->(right)
            RETURN count(relationship) AS count,
                   collect(properties(relationship)) AS relationships,
                   left.source_file AS left_source_file,
                   left.source_sha256 AS left_source_sha256,
                   right.source_file AS right_source_file,
                   right.source_sha256 AS right_source_sha256
        """,
        "tower_tower": """
            MATCH (left:Tower {tower_id: $left_id})
            MATCH (right:Tower {tower_id: $right_id})
            OPTIONAL MATCH (left)-[relationship:NEAR]->(right)
            RETURN count(relationship) AS count,
                   collect(properties(relationship)) AS relationships,
                   left.source_file AS left_source_file,
                   left.source_sha256 AS left_source_sha256,
                   right.source_file AS right_source_file,
                   right.source_sha256 AS right_source_sha256
        """,
        "facility_tower": """
            MATCH (left:HealthcareFacility {facility_id: $left_id})
            MATCH (right:Tower {tower_id: $right_id})
            OPTIONAL MATCH (left)-[relationship:NEAR]->(right)
            RETURN count(relationship) AS count,
                   collect(properties(relationship)) AS relationships,
                   left.source_file AS left_source_file,
                   left.source_sha256 AS left_source_sha256,
                   right.source_file AS right_source_file,
                   right.source_sha256 AS right_source_sha256
        """,
    }
    fields = {
        "tower_fire": {
            "left_dataset": "towers",
            "right_dataset": "fires",
            "relationship_keys": ("tower_id", "fire_id"),
            "source_properties": ("source_tower_objectid", "source_fire_objectid"),
            "source_columns": ("source_objectid", "source_objectid"),
            "method": "point_to_fire_distance",
            "point_fire": True,
        },
        "facility_fire": {
            "left_dataset": "facilities",
            "right_dataset": "fires",
            "relationship_keys": ("facility_id", "fire_id"),
            "source_properties": ("source_facility_id", "source_fire_objectid"),
            "source_columns": ("facility_id", "source_objectid"),
            "method": "point_to_fire_distance",
            "point_fire": True,
        },
        "tower_tower": {
            "left_dataset": "towers",
            "right_dataset": "towers",
            "relationship_keys": ("tower_id", "neighbor_tower_id"),
            "source_properties": ("source_tower_objectid", "source_neighbor_objectid"),
            "source_columns": ("source_objectid", "source_objectid"),
            "method": "point_to_point_distance",
            "point_fire": False,
        },
        "facility_tower": {
            "left_dataset": "facilities",
            "right_dataset": "towers",
            "relationship_keys": ("facility_id", "tower_id"),
            "source_properties": ("source_facility_id", "source_tower_objectid"),
            "source_columns": ("facility_id", "source_objectid"),
            "method": "point_to_point_distance",
            "point_fire": False,
        },
    }

    results = []
    for case in NEAR_THRESHOLD_CASES:
        detail = fields[case["family"]]
        left_id = case["left_id"]
        right_id = case["right_id"]
        left_geometry = projected[detail["left_dataset"]].geometry.loc[left_id]
        right_geometry = projected[detail["right_dataset"]].geometry.loc[right_id]
        distance_mi = float(left_geometry.distance(right_geometry)) / METERS_PER_MILE
        threshold_mi = case["threshold_mi"]
        within_threshold = distance_mi <= threshold_mi
        if within_threshold != case["has_link"]:
            raise RuntimeError(
                f"Independent classification for {case['name']} {left_id}/{right_id} "
                f"does not match the selected inside/outside case."
            )
        if abs(distance_mi - threshold_mi) > NEAR_THRESHOLD_BAND_MI:
            raise RuntimeError(
                f"Selected case {case['name']} {left_id}/{right_id} is not within "
                f"{NEAR_THRESHOLD_BAND_MI} miles of its cutoff."
            )
        if detail["point_fire"] and right_geometry.covers(left_geometry):
            raise RuntimeError(f"Near-threshold fire pair {left_id}/{right_id} is exposed, not near.")

        graph_record = session.run(
            graph_queries[case["family"]],
            left_id=left_id,
            right_id=right_id,
        ).single()
        if graph_record is None:
            raise RuntimeError(f"Graph endpoints are missing for {case['name']} {left_id}/{right_id}.")
        _assert_source(
            {
                "source_file": graph_record["left_source_file"],
                "source_sha256": graph_record["left_source_sha256"],
            },
            detail["left_dataset"],
            manifest,
        )
        _assert_source(
            {
                "source_file": graph_record["right_source_file"],
                "source_sha256": graph_record["right_source_sha256"],
            },
            detail["right_dataset"],
            manifest,
        )

        count = int(graph_record["count"])
        if case["has_link"]:
            if count != 1 or len(graph_record["relationships"]) != 1:
                raise RuntimeError(
                    f"Expected exactly one graph link for {case['name']} {left_id}/{right_id}; "
                    f"found {count}."
                )
            relationship = graph_record["relationships"][0]
            _assert_close(
                relationship.get("distance_mi"),
                distance_mi,
                f"{case['name']} {left_id}/{right_id}",
            )
            left_rel_key, right_rel_key = detail["relationship_keys"]
            if (
                relationship.get(left_rel_key) != left_id
                or relationship.get(right_rel_key) != right_id
                or relationship.get("method") != detail["method"]
                or float(relationship.get("threshold_mi")) != threshold_mi
            ):
                raise RuntimeError(
                    f"Relationship endpoints, method, or threshold are wrong for "
                    f"{case['name']} {left_id}/{right_id}."
                )
            left_source_property, right_source_property = detail["source_properties"]
            left_source_column, right_source_column = detail["source_columns"]
            left_source_id = source_frames[detail["left_dataset"]].loc[left_id, left_source_column]
            right_source_id = source_frames[detail["right_dataset"]].loc[right_id, right_source_column]
            if (
                relationship.get(left_source_property) != left_source_id
                or relationship.get(right_source_property) != right_source_id
            ):
                raise RuntimeError(
                    f"Relationship source IDs are wrong for {case['name']} {left_id}/{right_id}."
                )
        elif count != 0:
            raise RuntimeError(
                f"Unexpected graph link for outside-threshold {case['name']} "
                f"{left_id}/{right_id}."
            )

        results.append(
            {
                "name": case["name"],
                "left_id": left_id,
                "right_id": right_id,
                "distance_mi": distance_mi,
                "threshold_mi": threshold_mi,
                "has_link": case["has_link"],
                "margin_mi": abs(distance_mi - threshold_mi),
            }
        )
    return results


def main() -> None:
    frames, manifest = _load_frames(ROOT)
    uri, username, password, database = load_config()
    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        with driver.session(database=database) as session:
            point_fire = _validate_point_fire(session, frames, manifest)
            tower_neighbors = _validate_tower_neighbors(session, frames["towers"], manifest)
            facility_towers = _validate_facility_towers(
                session,
                frames["facilities"],
                frames["towers"],
                manifest,
            )
            fire_counties = _validate_fire_counties(
                session,
                frames["fires"],
                frames["counties"],
            )
            threshold_edges = _validate_threshold_edges(session, frames, manifest)

    print(f"PASS: {len(point_fire)} Thomas Fire point/fire cases (exposed, near, and no-link).")
    for result in point_fire:
        print(
            f"  {result['kind']} {result['entity_id']}: {result['expected']}, "
            f"{result['distance_mi']:.6f} mi"
        )
    print(
        f"PASS: tower {tower_neighbors['tower_id']} has "
        f"{tower_neighbors['neighbor_count']} independently confirmed neighbors."
    )
    print(
        f"PASS: facility {facility_towers['facility_id']} has "
        f"{facility_towers['neighbor_count']} independently confirmed nearby towers."
    )
    print(
        f"PASS: fire {fire_counties['fire_id']} intersects counties "
        f"{', '.join(fire_counties['counties'])}."
    )
    print(f"PASS: {len(threshold_edges)} real graph pairs just inside/outside the cutoffs.")
    for result in threshold_edges:
        state = "NEAR present" if result["has_link"] else "no link"
        print(
            f"  {result['name']}: {result['left_id']} / {result['right_id']} = "
            f"{result['distance_mi']:.9f} mi vs {result['threshold_mi']:.1f} mi; "
            f"{state} ({result['margin_mi']:.9f} mi from cutoff)"
        )
    print(
        f"All checked distances match within {DISTANCE_TOLERANCE_MI:g} miles; "
        "relationship types, source IDs, thresholds, and sampled neighbor sets match."
    )


if __name__ == "__main__":
    main()
