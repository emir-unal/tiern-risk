"""Robustness of /analyze and /simulate: odd input never crashes and gets a clear answer.
Offline: no OpenAI key, no Neo4j, weather/prices modules hidden (their own tests are in test_extras.py / test_ai.py)."""
import csv
import json
import math
import os
import re
import sys
import unittest
from unittest import mock

os.environ.pop("OPENAI_API_KEY", None)
os.environ.pop("NEO4J_URI", None)

from backend import api  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "data", "suppliers.csv")) as f:
    SUPPLIERS = list(csv.DictReader(f))
OFFLINE = {"backend.weather": None, "backend.prices": None}  # None in sys.modules = ImportError -> []


def analyze(**body) -> dict:
    """Endpoint function + strict JSON round trip (NaN/inf would fail here, as they would in a browser)."""
    with mock.patch.dict(sys.modules, OFFLINE):
        return json.loads(json.dumps(api.analyze_endpoint(api.AnalyzeReq(**body)), allow_nan=False))


def status(call) -> tuple[int, str]:
    try:
        call()
    except api.HTTPException as e:
        return e.status_code, e.detail
    return 200, ""


class NotRelevant(unittest.TestCase):
    def assert_not_relevant(self, r):
        ev = r["event"]
        self.assertFalse(ev["relevant"])
        self.assertIsNone(ev["company_id"])
        self.assertEqual(ev["weeks"], 0.0)
        self.assertTrue(ev["rationale"])  # says why, e.g. "no supplier from our network is named"
        for k in ("graph", "sim_no_mitigation", "sim_mitigated", "scenario_table", "sensitivity", "recommendation"):
            self.assertIsNone(r[k], k)
        for k in ("alternatives", "emails", "weather", "prices"):
            self.assertEqual(r[k], [], k)

    def test_custom_text_without_known_supplier(self):
        for text in ("Local bakery wins award for best croissant",
                     "Fire at an unknown refinery in Texas shuts production for six weeks",
                     "x" * 50_000):
            with self.subTest(text=text[:40]):
                self.assert_not_relevant(analyze(text=text))

    def test_weeks_override_does_not_make_irrelevant_news_relevant(self):
        self.assert_not_relevant(analyze(text="Quarterly results beat forecasts", weeks=8))


class BadInput(unittest.TestCase):
    def test_empty_or_blank_text_is_422(self):
        for body in ({"text": ""}, {"text": "   \n\t"}, {}, {"news_id": ""}):
            with self.subTest(body=body):
                code, detail = status(lambda: api.analyze_endpoint(api.AnalyzeReq(**body)))
                self.assertEqual(code, 422)
                self.assertIn("news_id", detail)

    def test_blank_text_falls_back_to_news_id(self):
        self.assertEqual(analyze(news_id="N1", text="  ")["event"]["company_id"], "S11")

    def test_weeks_out_of_range_is_422(self):
        for w in (0, -2, 52.5, 1000, math.nan, math.inf):
            with self.subTest(weeks=w):
                for call in (lambda: api.analyze_endpoint(api.AnalyzeReq(news_id="N1", weeks=w)),
                             lambda: api.simulate_endpoint(api.SimulateReq(supplier_id="S11", weeks=w))):
                    code, detail = status(call)
                    self.assertEqual(code, 422)
                    self.assertIn("weeks", detail)

    def test_edge_of_range_is_ok(self):
        self.assertEqual(analyze(news_id="N1", weeks=52)["sim_no_mitigation"]["weeks"], 52)
        self.assertEqual(analyze(news_id="N1", weeks=0.5)["sim_no_mitigation"]["weeks"], 0.5)


class EverySupplier(unittest.TestCase):
    """A fire at each of the 21 suppliers, for 2, 4 and 8 weeks: detected, simulated, consistent."""

    @classmethod
    def setUpClass(cls):
        cls.r = {(s["id"], w): analyze(text=f"Fire at {s['name']}: {s['city']} plant shut down", weeks=w)
                 for s in SUPPLIERS for w in (2, 4, 8)}

    def test_detected_and_simulated(self):
        for (sid, w), r in self.r.items():
            with self.subTest(sid=sid, weeks=w):
                self.assertTrue(r["event"]["relevant"])
                self.assertEqual(r["event"]["company_id"], sid)
                for k in ("sim_no_mitigation", "sim_mitigated"):
                    self.assertEqual((r[k]["disrupted"], r[k]["weeks"]), ([sid], w))
                self.assertEqual(len(r["scenario_table"]), 6)
                self.assertTrue(r["graph"]["nodes"] and r["graph"]["source"] == "csv")
                self.assertIsInstance(r["recommendation"], str)

    def test_mitigation_never_worse_and_longer_outage_never_better(self):
        for s in SUPPLIERS:
            sid = s["id"]
            lost = [self.r[(sid, w)]["sim_no_mitigation"]["total_lost_meters"] for w in (2, 4, 8)]
            with self.subTest(sid=sid):
                self.assertEqual(lost, sorted(lost))
                for w in (2, 4, 8):
                    r = self.r[(sid, w)]
                    self.assertLessEqual(r["sim_mitigated"]["total_lost_meters"], r["sim_no_mitigation"]["total_lost_meters"])

    def test_no_loss_is_said_plainly(self):
        for (sid, w), r in self.r.items():
            no, rec = r["sim_no_mitigation"], r["recommendation"]
            if not no["total_lost_meters"]:
                with self.subTest(sid=sid, weeks=w):
                    self.assertTrue(rec.startswith("No production loss"))
                    breach = no["first_safety_stock_breach_day"]
                    self.assertEqual("safety stock is breached" in rec, bool(breach))
                    self.assertTrue(all(f"{k} day {d}" in rec for k, d in breach.items()))
                    self.assertEqual(rec.count(" t "), sum(v > 0 for v in r["sim_mitigated"]["mitigation_volumes_t"].values())
                                     if breach else 0)  # top-up order only to protect a breached safety stock

    def test_recommendation_figures_come_from_sim_or_alternatives(self):
        for (sid, w), r in self.r.items():
            no, mit = r["sim_no_mitigation"], r["sim_mitigated"]
            known = ({f"{v:,}" for v in mit["mitigation_volumes_t"].values()}
                     | {str(a["ready_in_days"]) for a in r["alternatives"]}
                     | {str(d) for k in ("first_shortage_day", "first_safety_stock_breach_day")
                        for d in list(no[k].values()) + list(mit[k].values())}
                     | {f"{n:,}" for n in (no["total_lost_margin_eur"], mit["total_lost_margin_eur"],
                                           mit["mitigation_extra_cost_eur"],
                                           no["total_lost_margin_eur"] - mit["total_lost_margin_eur"])})
            with self.subTest(sid=sid, weeks=w):
                self.assertLessEqual(set(re.findall(r"(?<![\w])\d+(?:,\d{3})*", r["recommendation"])), known)

    def test_emails_one_per_supplier_never_to_the_disrupted_or_exposed(self):
        for (sid, w), r in self.r.items():
            with self.subTest(sid=sid, weeks=w):
                to = [m["supplier_id"] for m in r["emails"]]
                exposed = {a["supplier_id"] for a in r["alternatives"] if a["upstream_risk"]}
                self.assertLessEqual(len(to), 3)
                self.assertEqual(len(to), len(set(to)))
                self.assertFalse(set(to) & (exposed | {sid}))


if __name__ == "__main__":
    unittest.main()
