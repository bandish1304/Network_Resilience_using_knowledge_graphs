import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import geopandas as gpd
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from dashboard_data import fire_results, load_fire_geometry, require_complete_calculations
from import_graph import sha256_file


class DashboardDataTests(unittest.TestCase):
    def test_requires_both_calculations_and_rejects_running_calculation(self):
        session = Mock()
        session.run.return_value = [
            {"method": "tower_fire_exposure_and_proximity", "status": "completed"},
            {"method": "healthcare_facility_proximity", "status": "completed"},
            {"method": "healthcare_facility_proximity", "status": "running"},
        ]
        with self.assertRaisesRegex(RuntimeError, "still running"):
            require_complete_calculations(session)

        session.run.return_value = [
            {"method": "tower_fire_exposure_and_proximity", "status": "completed"}
        ]
        with self.assertRaisesRegex(RuntimeError, "healthcare_facility_proximity"):
            require_complete_calculations(session)

    def test_fire_results_preserves_classification_and_rejects_duplicate_assets(self):
        row = {
            "asset_type": "Tower",
            "asset_id": "tower-1",
            "name": "Licensee",
            "county": "Ventura",
            "classification": "NEAR",
            "distance_mi": 2.5,
            "threshold_mi": 3.0,
            "latitude": 34.0,
            "longitude": -119.0,
        }
        session = Mock()
        session.run.return_value = [row]
        with patch("dashboard_data.require_complete_calculations"):
            self.assertEqual(fire_results(session, "CALFIRE-1"), [row])
            self.assertEqual(session.run.call_args.kwargs["fire_id"], "CALFIRE-1")
            session.run.return_value = [row, row]
            with self.assertRaisesRegex(RuntimeError, "Duplicate"):
                fire_results(session, "CALFIRE-1")

    def test_geometry_must_match_graph_snapshot_and_selected_fire(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fires.gpkg"
            frame = gpd.GeoDataFrame(
                {"fire_id": ["CALFIRE-1", "CALFIRE-2"]},
                geometry=[box(-120, 35, -119, 36), box(-118, 34, -117, 35)],
                crs="EPSG:4326",
            )
            frame.to_file(path, layer="fires", driver="GPKG")
            dataset_id = "fires-gpkg-sha256-" + sha256_file(path)
            geometry, bounds = load_fire_geometry("CALFIRE-2", dataset_id, path)
            self.assertEqual(len(geometry["features"]), 1)
            self.assertEqual(bounds, [-118.0, 34.0, -117.0, 35.0])
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                load_fire_geometry("CALFIRE-2", "wrong-snapshot", path)
            with self.assertRaisesRegex(ValueError, "Invalid fire identifier"):
                load_fire_geometry("CALFIRE-2' OR 1=1", dataset_id, path)


if __name__ == "__main__":
    unittest.main()
