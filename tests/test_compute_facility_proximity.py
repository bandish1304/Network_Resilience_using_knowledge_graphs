import sys
import unittest
from pathlib import Path

import geopandas as gpd
from pyproj import Transformer
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from compute_facility_proximity import (
    compute_facility_fire_relationships,
    compute_facility_tower_relationships,
)


class ComputeFacilityProximityTests(unittest.TestCase):
    def setUp(self):
        self.to_projected = Transformer.from_crs(4326, 3310, always_xy=True).transform
        x, y = self.to_projected(-119.5, 37.5)
        self.center = Point(x, y)
        self.fire = box(
            self.center.x - 100,
            self.center.y - 100,
            self.center.x + 100,
            self.center.y + 100,
        )

    def make_facilities(self, points):
        frame = gpd.GeoDataFrame(
            {
                "facility_id": [f"facility-{index}" for index in range(len(points))],
                "hcai_id": [f"hcai-{index}" for index in range(len(points))],
            },
            geometry=points,
            crs="EPSG:3310",
        )
        return frame.to_crs("EPSG:4326")

    def make_towers(self, points):
        frame = gpd.GeoDataFrame(
            {
                "tower_id": [f"tower-{index}" for index in range(len(points))],
                "source_objectid": list(range(10, 10 + len(points))),
            },
            geometry=points,
            crs="EPSG:3310",
        )
        return frame.to_crs("EPSG:4326")

    def make_fires(self):
        return gpd.GeoDataFrame(
            {"fire_id": ["CALFIRE-1"], "source_objectid": [101]},
            geometry=[self.fire],
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")

    def test_links_facility_to_every_tower_within_inclusive_threshold(self):
        threshold_m = 5 * 1609.344
        facilities = self.make_facilities(
            [self.center, Point(self.center.x + threshold_m * 3, self.center.y)]
        )
        towers = self.make_towers(
            [
                self.center,
                Point(self.center.x + threshold_m - 0.1, self.center.y),
                Point(self.center.x + threshold_m + 0.1, self.center.y),
            ]
        )

        relationships, counts = compute_facility_tower_relationships(facilities, towers)

        self.assertEqual(
            [(row["facility_id"], row["tower_id"]) for row in relationships],
            [("facility-0", "tower-0"), ("facility-0", "tower-1")],
        )
        self.assertEqual(counts, {"facility-0": 2, "facility-1": 0})
        first = relationships[0]["properties"]
        self.assertEqual(first["distance_mi"], 0.0)
        self.assertEqual(first["source_facility_id"], "facility-0")
        self.assertEqual(first["source_tower_objectid"], 10)
        self.assertEqual(first["source_hcai_id"], "hcai-0")
        self.assertNotIn("source_facility_objectid", first)

    def test_classifies_fire_inside_boundary_near_and_outside_threshold(self):
        threshold_m = 3 * 1609.344
        facilities = self.make_facilities(
            [
                self.center,
                Point(self.center.x + 100, self.center.y),
                Point(self.center.x + 100 + threshold_m - 0.1, self.center.y),
                Point(self.center.x + 100 + threshold_m + 0.1, self.center.y),
            ]
        )

        relationships = compute_facility_fire_relationships(facilities, self.make_fires())

        self.assertEqual(
            [(row["facility_id"], row["type"]) for row in relationships],
            [
                ("facility-0", "EXPOSED_TO"),
                ("facility-1", "EXPOSED_TO"),
                ("facility-2", "NEAR"),
            ],
        )
        exposed = relationships[0]["properties"]
        self.assertEqual(exposed["method"], "point_covered_by_fire")
        self.assertEqual(exposed["distance_mi"], 0.0)
        self.assertEqual(exposed["source_facility_id"], "facility-0")
        self.assertEqual(exposed["source_fire_objectid"], 101)
        near = relationships[2]["properties"]
        self.assertEqual(near["method"], "point_to_fire_distance")
        self.assertLessEqual(near["distance_mi"], 3.0)
        self.assertEqual(near["threshold_mi"], 3.0)
        self.assertNotIn("threshold_mi", exposed)

    def test_rejects_invalid_thresholds(self):
        facilities = self.make_facilities([self.center])
        towers = self.make_towers([self.center])
        with self.assertRaisesRegex(ValueError, "positive finite"):
            compute_facility_tower_relationships(facilities, towers, threshold_mi=0)


if __name__ == "__main__":
    unittest.main()
