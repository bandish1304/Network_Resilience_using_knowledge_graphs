import sys
import unittest
from pathlib import Path
from unittest.mock import call, Mock

import pandas as pd
import geopandas as gpd
from shapely.geometry import Point, Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from import_graph import (
    ImportValidationError,
    LOCATED_IN_QUERIES,
    NODE_QUERIES,
    NODE_SPECS,
    _write_entity_batch,
    build_location_rows,
    build_node_rows,
    neo4j_point,
    normalize_value,
    validate_identifiers,
    validate_frame,
)


class ImportGraphTests(unittest.TestCase):
    def test_normalization_preserves_false_and_zero_but_clears_missing_values(self):
        self.assertIs(normalize_value(pd.NA, "string", "record-1", "name"), None)
        self.assertIs(normalize_value(float("nan"), "float", "record-1", "area"), None)
        self.assertIs(normalize_value(False, "boolean", "record-1", "flag"), False)
        self.assertEqual(normalize_value(0, "integer", "record-1", "count"), 0)

    def test_duplicate_and_mismatched_tower_keys_are_rejected(self):
        duplicate = pd.DataFrame(
            {
                "tower_id": ["11518-1", "11518-1"],
                "uniq_sys_id": [11518, 11518],
                "loc_num": [1, 1],
            }
        )
        with self.assertRaisesRegex(ImportValidationError, "not unique"):
            validate_identifiers("towers", duplicate)

        mismatched = pd.DataFrame(
            {
                "tower_id": ["11518-2"],
                "uniq_sys_id": [11518],
                "loc_num": [1],
            }
        )
        with self.assertRaisesRegex(ImportValidationError, "does not match"):
            validate_identifiers("towers", mismatched)

    def test_fire_county_and_facility_identifiers_are_unique_and_well_formed(self):
        validate_identifiers(
            "fires",
            pd.DataFrame({"fire_id": ["CALFIRE-42"], "source_objectid": [42]}),
        )
        validate_identifiers("counties", pd.DataFrame({"county_geoid": ["06001"]}))
        validate_identifiers("facilities", pd.DataFrame({"facility_id": ["010000001"]}))

        with self.assertRaisesRegex(ImportValidationError, "does not match source_objectid"):
            validate_identifiers(
                "fires",
                pd.DataFrame({"fire_id": ["CALFIRE-41"], "source_objectid": [42]}),
            )
        with self.assertRaisesRegex(ImportValidationError, "invalid identifier format"):
            validate_identifiers("counties", pd.DataFrame({"county_geoid": ["0600A"]}))
        with self.assertRaisesRegex(ImportValidationError, "not unique"):
            validate_identifiers(
                "facilities",
                pd.DataFrame({"facility_id": ["010000001", "010000001"]}),
            )

    def test_facility_id_keeps_leading_zeroes(self):
        validate_identifiers("facilities", pd.DataFrame({"facility_id": ["010000001"]}))

    def test_geopackage_nat_date_sentinel_is_missing_but_bad_dates_fail(self):
        self.assertIs(normalize_value("NaT", "date", "CALFIRE-1", "containment_date"), None)
        with self.assertRaisesRegex(ImportValidationError, "not an ISO date"):
            normalize_value("2026-02-31", "date", "CALFIRE-1", "containment_date")

    def test_point_uses_wgs84_and_rejects_out_of_range_coordinates(self):
        point = neo4j_point(Point(-122.05, 37.0), "tower-1")
        self.assertEqual(point.srid, 4326)
        self.assertAlmostEqual(point.x, -122.05)
        self.assertAlmostEqual(point.y, 37.0)
        with self.assertRaisesRegex(ImportValidationError, "out-of-range"):
            neo4j_point(Point(200.0, 37.0), "tower-2")

    def test_frame_validation_rejects_bad_crs_and_invalid_geometry(self):
        facility_spec = next(spec for spec in NODE_SPECS if spec.name == "facilities")
        columns = {field: [None] for field in facility_spec.property_types}
        columns.update(
            {
                "facility_id": ["010000001"],
                "county_geoid": ["06001"],
                "county_source": ["polygon"],
                "is_core_type": [True],
                "county_mismatch": [False],
            }
        )
        valid = gpd.GeoDataFrame(columns, geometry=[Point(-122.0, 37.0)], crs="EPSG:4326")
        validate_frame(facility_spec, valid)

        with self.assertRaisesRegex(ImportValidationError, "must use EPSG:4326"):
            validate_frame(facility_spec, valid.to_crs("EPSG:3310"))

        invalid_geometry = Polygon([(0, 0), (1, 1), (1, 0), (0, 1), (0, 0)])
        invalid = valid.set_geometry(gpd.GeoSeries([invalid_geometry], crs="EPSG:4326"))
        with self.assertRaisesRegex(ImportValidationError, "invalid geometries"):
            validate_frame(facility_spec, invalid)

    def test_node_builder_rejects_nonpoint_facility_geometry(self):
        facility_spec = next(spec for spec in NODE_SPECS if spec.name == "facilities")
        columns = {field: [None] for field in facility_spec.property_types}
        columns.update(
            {
                "facility_id": ["010000001"],
                "county_geoid": ["06001"],
                "county_source": ["polygon"],
                "is_core_type": [True],
                "county_mismatch": [False],
            }
        )
        frame = gpd.GeoDataFrame(
            columns,
            geometry=[Polygon([(-122, 37), (-121, 37), (-121, 38), (-122, 38)])],
            crs="EPSG:4326",
        )

        with self.assertRaisesRegex(ImportValidationError, "point geometry"):
            build_node_rows(
                facility_spec,
                frame,
                {"file": "facilities.csv", "sha256": "a" * 64},
            )

    def test_county_assignment_relationship_keeps_method_and_nearest_distance(self):
        rows = build_location_rows(
            [
                {"id": "tower-1", "properties": {"county_geoid": "06037", "county_source": "polygon"}},
                {
                    "id": "facility-1",
                    "properties": {
                        "county_geoid": "06037",
                        "county_source": "nearest",
                        "miles_outside_county": 0.718,
                    },
                },
            ],
            "county-assignment-test",
        )
        self.assertEqual(rows[0]["properties"]["method"], "point_within_county")
        self.assertIsNone(rows[0]["properties"]["distance_mi"])
        self.assertEqual(rows[1]["properties"]["method"], "nearest_county")
        self.assertEqual(rows[1]["properties"]["distance_mi"], 0.718)
        self.assertEqual(rows[1]["properties"]["calculation_id"], "county-assignment-test")

    def test_entity_batch_uses_prepared_location_rows_for_county_links(self):
        transaction = Mock()
        transaction.run.return_value.single.side_effect = [
            {"count": 1},
            {"count": 1},
        ]
        node_rows = [{"id": "tower-1", "properties": {"county_geoid": "06037"}}]
        location_rows = [
            {
                "id": "tower-1",
                "county_geoid": "06037",
                "properties": {"method": "point_within_county", "distance_mi": None},
            }
        ]

        self.assertEqual(
            _write_entity_batch(transaction, "Tower", node_rows, location_rows),
            (1, 1),
        )
        self.assertEqual(
            transaction.run.call_args_list,
            [
                call(NODE_QUERIES["Tower"], rows=node_rows),
                call(LOCATED_IN_QUERIES["Tower"], rows=location_rows),
            ],
        )

    def test_upsert_queries_use_stable_keys_and_reconcile_county_links(self):
        for spec in NODE_SPECS:
            with self.subTest(label=spec.label):
                query = NODE_QUERIES[spec.label]
                self.assertIn(f"MERGE (node:{spec.label} {{{spec.key}: row.id}})", query)
                self.assertNotIn("CREATE (node:", query)

        for label in ("Tower", "HealthcareFacility"):
            with self.subTest(label=label):
                query = LOCATED_IN_QUERIES[label]
                self.assertIn("OPTIONAL MATCH (node)-[old:LOCATED_IN]->(:County)", query)
                self.assertIn("DELETE relationship", query)
                self.assertIn("MERGE (node)-[relationship:LOCATED_IN]->(county)", query)


if __name__ == "__main__":
    unittest.main()
