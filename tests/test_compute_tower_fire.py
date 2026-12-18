import sys
import unittest
from pathlib import Path

import geopandas as gpd
from pyproj import Transformer
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from compute_tower_fire import compute_tower_fire_relationships, validate_spatial_frame
from import_graph import ImportValidationError


class ComputeTowerFireTests(unittest.TestCase):
    def setUp(self):
        self.to_projected = Transformer.from_crs(4326, 3310, always_xy=True).transform
        x, y = self.to_projected(-119.5, 37.5)
        self.center = Point(x, y)
        self.fire = box(self.center.x - 100, self.center.y - 100, self.center.x + 100, self.center.y + 100)

    def make_inputs(self, points, fire_geometry=None):
        towers_projected = gpd.GeoDataFrame(
            {
                "tower_id": [f"tower-{index}" for index in range(len(points))],
                "source_objectid": list(range(1, len(points) + 1)),
            },
            geometry=points,
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")
        fire_shapes = [fire_geometry if fire_geometry is not None else self.fire]
        fires_projected = gpd.GeoDataFrame(
            {"fire_id": ["CALFIRE-1"], "source_objectid": [101]},
            geometry=fire_shapes,
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")
        return towers_projected, fires_projected

    def test_classifies_inside_boundary_near_threshold_and_outside(self):
        threshold_m = 3 * 1609.344
        points = [
            self.center,
            Point(self.center.x + 100, self.center.y),
            Point(self.center.x + 100 + threshold_m - 0.1, self.center.y),
            Point(self.center.x + 100 + threshold_m + 0.1, self.center.y),
        ]
        towers, fires = self.make_inputs(points)

        rows = compute_tower_fire_relationships(towers, fires)

        self.assertEqual(
            [(row["tower_id"], row["type"]) for row in rows],
            [
                ("tower-0", "EXPOSED_TO"),
                ("tower-1", "EXPOSED_TO"),
                ("tower-2", "NEAR"),
            ],
        )
        exposed = rows[0]
        self.assertEqual(exposed["properties"]["method"], "point_covered_by_fire")
        self.assertEqual(exposed["properties"]["distance_mi"], 0.0)
        self.assertEqual(exposed["properties"]["source_tower_objectid"], 1)
        near = rows[2]
        self.assertEqual(near["properties"]["method"], "point_to_fire_distance")
        self.assertLessEqual(near["properties"]["distance_mi"], 3.0)
        self.assertEqual(near["properties"]["threshold_mi"], 3.0)

    def test_rejects_invalid_threshold(self):
        towers, fires = self.make_inputs([self.center])
        with self.assertRaisesRegex(ValueError, "positive finite"):
            compute_tower_fire_relationships(towers, fires, threshold_mi=0)

    def test_spatial_validation_rejects_duplicate_ids_bad_geometry_and_bad_coordinates(self):
        towers, fires = self.make_inputs([self.center])
        duplicate = gpd.GeoDataFrame(
            {
                "tower_id": ["tower-1", "tower-1"],
                "source_objectid": [1, 2],
            },
            geometry=[self.center, self.center],
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")
        with self.assertRaisesRegex(ImportValidationError, "not unique"):
            validate_spatial_frame(duplicate, "towers", "tower_id")

        out_of_range = gpd.GeoDataFrame(
            {"tower_id": ["tower-invalid"], "source_objectid": [3]},
            geometry=[Point(181.0, 37.0)],
            crs="EPSG:4326",
        )
        with self.assertRaisesRegex(ImportValidationError, "out-of-range WGS84"):
            validate_spatial_frame(out_of_range, "towers", "tower_id")

        wrong_geometry = gpd.GeoDataFrame(
            {"tower_id": ["tower-polygon"], "source_objectid": [4]},
            geometry=[self.fire],
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")
        with self.assertRaisesRegex(ImportValidationError, "unsupported geometry"):
            validate_spatial_frame(wrong_geometry, "towers", "tower_id")


if __name__ == "__main__":
    unittest.main()
