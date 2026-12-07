"""graph.get_graph: CSV path always; Neo4j path only if .env has Neo4j credentials and Aura is reachable.
Run from the repo root: .venv/bin/python -m unittest -v"""
import os
import socket
import unittest
from urllib.parse import urlparse
from unittest import mock

from backend import graph

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def dotenv():
    try:
        with open(os.path.join(ROOT, ".env")) as f:
            pairs = (line.strip().split("=", 1) for line in f if "=" in line and not line.startswith("#"))
            return {k: v for k, v in pairs if k.startswith("NEO4J_") and v}
    except FileNotFoundError:
        return {}


def reachable(uri: str) -> bool:
    """DNS + TCP to the Neo4j host (3 s). Offline -> the parity test is skipped; a failing query still fails it."""
    u = urlparse(uri)
    try:
        socket.create_connection((u.hostname, u.port or 7687), timeout=3).close()
        return True
    except OSError:
        return False


NEO4J = dotenv()
SUPPLIERS = sorted({e["src"] for e in graph.EDGES})


class CSVPath(unittest.TestCase):
    def test_csv_without_neo4j(self):
        with mock.patch.dict(os.environ, {"NEO4J_URI": ""}):
            g = graph.get_graph(["S11"])
        self.assertEqual(g["source"], "csv")
        hit = {n["id"] for n in g["nodes"] if n["affected"]}
        self.assertTrue({"S11", "S01", "S02", "P_HAM", "P_POZ"} <= hit)

    def test_material_nodes_trace_product_to_materials(self):
        with mock.patch.dict(os.environ, {"NEO4J_URI": ""}):
            plain, g = graph.get_graph(["S11"]), graph.get_graph(["S11"], materials=True)
        self.assertNotIn("material", {n["type"] for n in plain["nodes"]})  # default shape unchanged
        mats = {n["id"]: n for n in g["nodes"] if n["type"] == "material"}
        self.assertEqual([n for n in g["nodes"] if n["id"] not in mats], plain["nodes"])  # only additions
        self.assertEqual([e for e in g["edges"] if e["src"] not in mats], plain["edges"])
        into = {(e["src"], e["affected"]) for e in g["edges"] if e["dst"] == "PE100-110" and e["src"] in mats}
        self.assertEqual(into, {("M_PE100", True), ("M_MB", False), ("M_PACK", False)})  # bom.csv
        self.assertTrue(mats["M_PE100"]["affected"] and mats["M_PP"]["affected"])
        self.assertEqual({e["dst"] for e in g["edges"] if e["src"] in mats}, {p["id"] for p in graph.PRODUCTS})

    def test_unreachable_neo4j_falls_back_fast(self):
        env = {"NEO4J_URI": "neo4j://127.0.0.1:1", "NEO4J_USER": "neo4j", "NEO4J_PASSWORD": "x"}
        with mock.patch.dict(os.environ, env), mock.patch.dict(graph._neo, {"driver": None, "down_until": 0.0}):
            self.assertEqual(graph.get_graph(["S11"])["source"], "csv")
            self.assertGreater(graph._neo["down_until"], 0)  # Neo4j skipped for a while, no stall per request


@unittest.skipUnless({"NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"} <= set(NEO4J), "no Neo4j credentials in .env")
class Neo4jParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not reachable(NEO4J["NEO4J_URI"]):
            raise unittest.SkipTest("Neo4j host in .env not reachable (offline?)")

    def test_same_graph_as_csv_for_every_supplier(self):
        with mock.patch.dict(os.environ, NEO4J), mock.patch.dict(graph._neo, {"driver": None, "down_until": 0.0}):
            for sid in SUPPLIERS:
                with self.subTest(sid=sid):
                    neo = graph.get_graph([sid])
                    self.assertEqual(neo["source"], "neo4j", "Neo4j not reachable or query failed")
                    with mock.patch.dict(os.environ, {"NEO4J_URI": ""}):
                        csv = graph.get_graph([sid])
                    self.assertEqual({**neo, "source": "csv"}, csv)


if __name__ == "__main__":
    unittest.main()
