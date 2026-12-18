"""Read-only integration checks against the documented local graph snapshot."""

import os
from pathlib import Path
import sys
import unittest

from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from import_graph import load_config


@unittest.skipUnless(
    os.environ.get("RUN_NEO4J_SCREENING_TESTS") == "1",
    "Set RUN_NEO4J_SCREENING_TESTS=1 to test against the populated local Neo4j graph.",
)
class TowerScreeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = (ROOT / "queries" / "tower_screening.cypher").read_text(encoding="utf-8")
        statements = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("//")
        ).split(";")
        cls.ranking, cls.graph = statements[:2]
        uri, user, password, cls.database = load_config()
        cls.driver = GraphDatabase.driver(uri, auth=(user, password))
        cls.driver.verify_connectivity()

    @classmethod
    def tearDownClass(cls):
        cls.driver.close()

    def query(self, statement, **parameters):
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            return list(session.run(statement, **parameters))

    def test_camino_ranking_and_graph_candidates(self):
        rows = self.query(self.ranking, fire_id="CALFIRE-1543")
        self.assertEqual([row["tower_id"] for row in rows], ["12208-117", "12208-118"])
        self.assertTrue(all(row["fire_classification"] == "EXPOSED_TO" for row in rows))
        self.assertTrue(all(row["nearby_tower_records"] == 2 for row in rows))
        self.assertTrue(all(row["candidates_outside_fire_screen"] == 1 for row in rows))

        graph = self.query(self.graph, fire_id="CALFIRE-1543", tower_id="12208-117")
        self.assertEqual([row["candidate"]["tower_id"] for row in graph], ["12208-112", "12208-118"])
        self.assertEqual(
            [row["candidate_fire_screen"] for row in graph],
            ["outside selected fire 3-mile screen", "inside/on selected fire"],
        )
        self.assertIsNone(graph[0]["candidate_impact"])
        self.assertEqual(graph[1]["candidate_impact"].type, "EXPOSED_TO")
        self.assertEqual(graph[0]["proximity"].type, "NEAR")

    def test_thomas_zero_neighbors_is_retained(self):
        ranking = self.query(self.ranking, fire_id="CALFIRE-3293")
        self.assertEqual(len(ranking), 9)
        row = next(row for row in ranking if row["tower_id"] == "11877-6")
        self.assertEqual(row["nearby_tower_records"], 0)
        self.assertEqual(row["candidates_outside_fire_screen"], 0)
        graph = self.query(self.graph, fire_id="CALFIRE-3293", tower_id="11877-6")
        self.assertEqual(len(graph), 1)
        self.assertIsNone(graph[0]["candidate"])
        self.assertIsNone(graph[0]["proximity"])
        self.assertEqual(graph[0]["candidate_fire_screen"], "no nearby tower record")

    def test_candidate_near_same_fire_is_not_outside_screen(self):
        graph = self.query(self.graph, fire_id="CALFIRE-1018", tower_id="12234-5")
        candidate = next(row for row in graph if row["candidate"]["tower_id"] == "12270-14")
        self.assertEqual(candidate["candidate_fire_screen"], "within 3 miles outside selected fire")
        self.assertEqual(candidate["candidate_impact"].type, "NEAR")

    def test_invalid_fire_and_unlinked_tower_return_no_results(self):
        self.assertEqual(self.query(self.ranking, fire_id="not-a-fire"), [])
        self.assertEqual(
            self.query(self.graph, fire_id="CALFIRE-1543", tower_id="not-a-tower"), []
        )


if __name__ == "__main__":
    unittest.main()
