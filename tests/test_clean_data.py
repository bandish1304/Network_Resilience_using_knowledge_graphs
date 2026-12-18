import sys
import tempfile
import unittest
from pathlib import Path

import geopandas as gpd
import pandas as pd
from pyproj import Transformer
from shapely.geometry import GeometryCollection, LineString, Point, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from clean_data import assign_county, export_csv, polygonal


class CleanDataTests(unittest.TestCase):
    def test_export_csv_writes_attributes_without_changing_geopackages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            frame = gpd.GeoDataFrame(
                {"code": ["06001", "06003"], "name": ["Alameda, California", "Alpine"]},
                geometry=[Point(-122, 37), Point(-120, 38)],
                crs="EPSG:4326",
            )
            originals = {}
            for name in ("counties", "towers", "fires", "facilities"):
                gpkg = path / f"{name}.gpkg"
                frame.to_file(gpkg, layer=name, driver="GPKG")
                originals[name] = gpkg.read_bytes()

            export_csv(path)

            for name, original in originals.items():
                result = pd.read_csv(path / f"{name}.csv", dtype=str)
                self.assertEqual(result.columns.tolist(), ["code", "name"])
                self.assertEqual(result.to_dict("records"), [
                    {"code": "06001", "name": "Alameda, California"},
                    {"code": "06003", "name": "Alpine"},
                ])
                self.assertEqual((path / f"{name}.gpkg").read_bytes(), original)

    def test_polygonal_keeps_polygon_parts_and_discards_nonpolygon_parts(self):
        source = GeometryCollection(
            [
                box(0, 0, 10, 10),
                LineString([(20, 20), (21, 21)]),
            ]
        )

        result = polygonal(source)

        self.assertEqual(result.area, 100)
        self.assertTrue(result.is_valid)

    def test_polygonal_returns_none_when_repair_has_no_polygon_parts(self):
        result = polygonal(GeometryCollection([LineString([(0, 0), (1, 1)])]))

        self.assertIsNone(result)

    def test_county_assignment_uses_polygon_then_nearest_county_fallback(self):
        transform = Transformer.from_crs(4326, 3310, always_xy=True).transform
        x, y = transform(-119.5, 37.5)
        county_polygon = box(x - 1000, y - 1000, x + 1000, y + 1000)
        counties = gpd.GeoDataFrame(
            {"county_geoid": ["06001"]},
            geometry=[county_polygon],
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")
        points = gpd.GeoDataFrame(
            geometry=[
                Point(x, y),
                Point(x + 1000 + 0.5 * 1609.344, y),
            ],
            crs="EPSG:3310",
        ).to_crs("EPSG:4326")

        county_geoids, methods, distances = assign_county(points, counties)

        self.assertEqual(county_geoids.tolist(), ["06001", "06001"])
        self.assertEqual(methods.tolist(), ["polygon", "nearest"])
        self.assertEqual(distances.iloc[0], 0.0)
        self.assertAlmostEqual(distances.iloc[1], 0.5, places=4)


if __name__ == "__main__":
    unittest.main()
