import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

import geopandas as gpd
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from compute_fire_counties import (
    DELETE_OLD_INTERSECTIONS_QUERY,
    WRITE_INTERSECTIONS_QUERY,
    _write_fire_batch,
    compute_fire_county_intersections,
)


class ComputeFireCountyIntersectionsTests(unittest.TestCase):
    def test_creates_links_for_overlap_and_shared_boundary_but_not_disjoint_polygons(self):
        counties = gpd.GeoDataFrame(
            {
                "county_geoid": ["06001", "06003", "06005"],
            },
            geometry=[
                box(-120, 36, -119, 38),
                box(-119, 36, -118, 38),
                box(-117, 36, -116, 38),
            ],
            crs="EPSG:4326",
        )
        fires = gpd.GeoDataFrame(
            {
                "fire_id": ["CALFIRE-1", "CALFIRE-2"],
                "source_objectid": [1, 2],
            },
            geometry=[
                box(-119.5, 36.5, -119, 37.5),
                box(-116.8, 36.5, -116.5, 37.5),
            ],
            crs="EPSG:4326",
        )

        rows = compute_fire_county_intersections(fires, counties)

        self.assertEqual(
            [(row["fire_id"], row["county_geoid"]) for row in rows],
            [
                ("CALFIRE-1", "06001"),
                ("CALFIRE-1", "06003"),
                ("CALFIRE-2", "06005"),
            ],
        )
        self.assertEqual(rows[0]["properties"]["method"], "polygon_intersection")
        self.assertEqual(rows[0]["properties"]["source_fire_objectid"], 1)
        self.assertEqual(rows[0]["properties"]["source_county_geoid"], "06001")

    def test_returns_no_links_when_polygons_are_disjoint(self):
        counties = gpd.GeoDataFrame(
            {"county_geoid": ["06001"]},
            geometry=[box(-120, 36, -119, 38)],
            crs="EPSG:4326",
        )
        fires = gpd.GeoDataFrame(
            {"fire_id": ["CALFIRE-2"], "source_objectid": [2]},
            geometry=[box(-117, 36, -116, 38)],
            crs="EPSG:4326",
        )

        self.assertEqual(compute_fire_county_intersections(fires, counties), [])

    def test_writer_reconciles_then_merges_relationships_by_stable_endpoint_keys(self):
        transaction = Mock()
        transaction.run.return_value.single.side_effect = [
            {"count": 1},
            {"count": 1},
        ]
        fire_rows = [{"fire_id": "CALFIRE-1"}]
        relationship_rows = [
            {
                "fire_id": "CALFIRE-1",
                "county_geoid": "06001",
                "properties": {"calculation_id": "calculation-1"},
            }
        ]

        self.assertEqual(_write_fire_batch(transaction, fire_rows, relationship_rows), 1)
        self.assertEqual(
            transaction.run.call_args_list[0].args[0],
            DELETE_OLD_INTERSECTIONS_QUERY,
        )
        self.assertEqual(
            transaction.run.call_args_list[1].args[0],
            WRITE_INTERSECTIONS_QUERY,
        )
        self.assertIn("OPTIONAL MATCH (fire)-[old:INTERSECTS]->(:County)", DELETE_OLD_INTERSECTIONS_QUERY)
        self.assertIn("MERGE (fire)-[relationship:INTERSECTS]->(county)", WRITE_INTERSECTIONS_QUERY)


if __name__ == "__main__":
    unittest.main()
