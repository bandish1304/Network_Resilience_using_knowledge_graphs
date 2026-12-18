import sys
import unittest
from pathlib import Path

import geopandas as gpd
from pyproj import Transformer
from shapely.geometry import Point

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from compute_tower_neighbors import compute_tower_neighbors


class ComputeTowerNeighborsTests(unittest.TestCase):
    def setUp(self):
        self.to_projected = Transformer.from_crs(4326, 3310, always_xy=True).transform
        x, y = self.to_projected(-119.5, 37.5)
        self.center = Point(x, y)

    def make_towers(self, points, tower_ids=None):
        if tower_ids is None:
            tower_ids = [chr(ord("A") + index) for index in range(len(points))]
        frame = gpd.GeoDataFrame(
            {
                "tower_id": tower_ids,
                "source_objectid": list(range(1, len(points) + 1)),
            },
            geometry=points,
            crs="EPSG:3310",
        )
        return frame.to_crs("EPSG:4326")

    def test_creates_canonical_pairs_and_counts_distinct_neighbors_in_both_directions(self):
        threshold_m = 5 * 1609.344
        points = [
            self.center,
            self.center,
            Point(self.center.x + threshold_m - 0.1, self.center.y),
            Point(self.center.x + threshold_m + 0.1, self.center.y),
            Point(self.center.x + threshold_m * 3, self.center.y),
        ]
        towers = self.make_towers(points)

        relationships, counts = compute_tower_neighbors(towers)

        pairs = [(row["tower_id"], row["neighbor_tower_id"]) for row in relationships]
        self.assertEqual(pairs, [("A", "B"), ("A", "C"), ("B", "C"), ("C", "D")])
        self.assertEqual(counts, {"A": 2, "B": 2, "C": 3, "D": 1, "E": 0})
        self.assertTrue(all(source < target for source, target in pairs))
        self.assertEqual(relationships[0]["properties"]["distance_mi"], 0.0)
        self.assertEqual(relationships[0]["properties"]["source_tower_objectid"], 1)
        self.assertEqual(relationships[0]["properties"]["source_neighbor_objectid"], 2)
        self.assertTrue(all(row["properties"]["threshold_mi"] == 5.0 for row in relationships))

    def test_rejects_invalid_threshold(self):
        towers = self.make_towers([self.center])
        with self.assertRaisesRegex(ValueError, "positive finite"):
            compute_tower_neighbors(towers, threshold_mi=0)


if __name__ == "__main__":
    unittest.main()
