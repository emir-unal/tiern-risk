"""Supply graph for the dependency view and map. Owner: B.
M0: computed from data/*.csv (plain Python). B adds the Neo4j version and keeps this as the fallback.
"""
import csv
import os
from collections import defaultdict

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _rd(name):
    with open(os.path.join(D, name)) as f:
        return list(csv.DictReader(f))


SUPPLIERS = {r["id"]: r for r in _rd("suppliers.csv")}
PLANTS = {r["id"]: r for r in _rd("plants.csv")}
PRODUCTS = _rd("products.csv")
EDGES = _rd("supply_edges.csv")
BOM = defaultdict(list)
for r in _rd("bom.csv"):
    BOM[r["product"]].append(r["material"])
RAW = {r["id"] for r in _rd("materials.csv") if r["category"] == "raw"}
IN_MATS = defaultdict(set)
for e in EDGES:
    IN_MATS[e["dst"]].add(e["material"])


def _hit(disrupted):
    """Edge indices downstream of the disrupted nodes, and node -> materials whose supply is hit.
    Same rule as sim.py: an edge carrying material m is hit if its source lost m (or, for a source
    with no inbound m, lost a raw-material input, e.g. a cracker losing ethylene)."""
    hit, edges, changed = defaultdict(set), set(), True
    while changed:
        changed = False
        for i, e in enumerate(EDGES):
            s, m = e["src"], e["material"]
            if i not in edges and (s in disrupted or m in hit[s] or (m not in IN_MATS[s] and hit[s] & RAW)):
                edges.add(i)
                hit[e["dst"]].add(m)
                changed = True
    return edges, hit


def get_graph(disrupted: list[str]) -> dict:
    disrupted = set(disrupted)
    hit_edges, hit = _hit(disrupted)
    nodes = {}
    for e in EDGES:
        for n in (e["src"], e["dst"]):
            if n in SUPPLIERS:
                r = SUPPLIERS[n]
                nodes[n] = {"id": n, "name": r["name"], "type": "supplier", "tier": int(r["tier"]),
                            "lat": float(r["lat"]), "lon": float(r["lon"]), "affected": n in disrupted or bool(hit[n])}
            elif n in PLANTS:
                r = PLANTS[n]
                nodes[n] = {"id": n, "name": r["name"], "type": "plant", "tier": None,
                            "lat": float(r["lat"]), "lon": float(r["lon"]), "affected": bool(hit[n])}
    edges = [{"src": e["src"], "dst": e["dst"], "material": e["material"], "share": float(e["share"]),
              "verified": e["verified"] == "1", "affected": i in hit_edges, "evidence": e["evidence"]}
             for i, e in enumerate(EDGES)]
    for p in PRODUCTS:
        lost = [m for m in BOM[p["id"]] if m in hit[p["plant"]]]
        nodes[p["id"]] = {"id": p["id"], "name": p["name"], "type": "product", "tier": None,
                          "lat": None, "lon": None, "affected": bool(lost)}
        edges.append({"src": p["plant"], "dst": p["id"], "material": (lost or BOM[p["id"]])[0], "share": None,
                      "verified": True, "affected": bool(lost), "evidence": "bill of materials"})
    return {"nodes": list(nodes.values()), "edges": edges}
