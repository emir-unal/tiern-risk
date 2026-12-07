"""Dashboard (owner D): every view renders without an exception and shows the API's own figures.
Offline: API_URL points at a closed port, so the page runs the backend in-process (its fallback);
no OpenAI key, no Neo4j, weather/prices modules hidden as in test_api.py."""
import os
import re
import sys
import unittest
from unittest import mock

try:
    import altair  # noqa: F401  imported before the sys.modules patch below, which would drop them again
    import pandas  # noqa: F401  (numpy cannot be loaded twice in one process)
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from backend import api
except ImportError:  # API-only checkout without streamlit
    AppTest = None

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "app.py")
ENV = {"API_URL": "http://127.0.0.1:9", "OPENAI_API_KEY": "", "NEO4J_URI": "", "NEWS_LIVE": ""}
OFFLINE = {"backend.weather": None, "backend.prices": None}
IDS = re.compile(r"\b(?:S\d{2}|P_[A-Z]+|M_[A-Z0-9]+|N\d|F\d{2})\b")  # supplier, plant, material, news and feed ids


def app_text(name: str):
    """A constant of app/app.py, read without running the page."""
    import ast
    with open(APP) as f:
        tree = ast.parse(f.read())
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == name for t in n.targets))


@unittest.skipIf(AppTest is None, "streamlit not installed")
class DashboardTest(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(os.environ, ENV), mock.patch.dict(sys.modules, OFFLINE)):
            p.start()
            self.addCleanup(p.stop)
        self.at = AppTest.from_file(APP, default_timeout=120).run()
        self.ok()

    def ok(self):
        self.assertFalse(self.at.exception, [e.message for e in self.at.exception])

    def page(self) -> str:
        return " ".join(h.value for h in self.at.get("html"))

    def set(self, kind: str, key: str, value):
        getattr(self.at, kind)(key=key).set_value(value).run()
        self.ok()

    def test_n1_figures_come_from_the_api(self):
        for weeks in (4, 2, 8):
            with self.subTest(weeks=weeks):
                self.set("button_group", "weeks", weeks)
                r = api.analyze(news_id="N1", weeks=weeks)
                a, b = r["sim_no_mitigation"], r["sim_mitigated"]
                page = self.page()
                for figure in (f"day {min(a['first_shortage_day'].values())}", f"{a['total_lost_meters']:,} m",
                               f"€{a['total_lost_margin_eur']:,}", f"with recommended orders: €{b['total_lost_margin_eur']:,}",
                               f"€{b['mitigation_extra_cost_eur']:,}", f"Impact of a {weeks}-week outage"):
                    self.assertIn(figure, page)
        self.assertEqual([t.label for t in self.at.tabs], ["Impact", "Alternatives & e-mails", "Trace a product",
                                                           "Risk monitoring", "Sources & assumptions", "Ask a question"])
        self.assertEqual(self.at.text_input[0].value, r["emails"][0]["subject"])  # RFQ draft, first supplier
        page = self.page()
        self.assertIn("in Antwerp · Tier 2 (supplies our direct suppliers)", page)  # event location and tier, in words
        self.assertIn("runs out of PE100 granulate on day", page)  # one-sentence summary, material by name
        for q in ("What happened", "What it means for us", "What we should do now"):  # the page in 10 seconds
            self.assertIn(q, page)
        avoided = re.search(r"\(€([\d,]+) avoided\)", r["recommendation"]).group(1)  # the effect, from the API's text
        self.assertIn(f"Saves €{avoided} of lost profit for €{b['mitigation_extra_cost_eur']:,} extra cost.", page)
        self.assertEqual(IDS.findall(re.sub(r"<[^>]+>", " ", page)), [])  # names only, no ids anywhere on the page

    def test_false_alarms_show_no_impact(self):
        for nid in ("N2", "N3", "N4"):
            with self.subTest(nid):
                self.set("radio", "news", nid)
                self.assertIn("No supply risk for our network", self.page())
                self.assertIn("This is a deliberate false alarm in the demo.", self.page())
                self.assertIn(app_text("FALSE_ALARMS")[nid], self.page())  # the plain explanation
                self.assertEqual([t.label for t in self.at.tabs],
                                 ["Why no alert", "Risk monitoring", "Trace a product", "Ask a question"])

    def test_sidebar_in_plain_words(self):
        labels = self.at.radio(key="news").options
        self.assertEqual([x.endswith("(false alarm)") for x in labels], [False, True, True, True])
        self.assertEqual(IDS.findall(" ".join(labels)), [])
        self.assertIn("How long might the outage last?", " ".join(h.value for h in self.at.sidebar.get("html")))

    def test_feed_item_custom_text_and_reset(self):
        self.set("button_group", "src", "Risk feed")
        self.set("selectbox", "feed", "F01")
        self.assertEqual(self.at.button_group(key="weeks").value, 6)  # the feed item's own outage length
        self.assertIn("Rhine Crackers", self.page())
        self.set("button_group", "src", "Your own text")
        self.set("text_area", "custom", "Fire at Polyvest Petrochemicals, outage of six weeks")
        self.assertIn("Polyvest Petrochemicals", self.page())
        self.at.button(key="reset").click().run()  # Back to the demo event
        self.ok()
        self.assertEqual((self.at.radio(key="news").value, self.at.button_group(key="weeks").value), ("N1", 4))

    def test_feed_duration_is_capped_at_52_weeks(self):
        long = [dict(f, weeks=104.0) if f["id"] == "F01" else f for f in api.feed()]  # e.g. a live headline: "two years"
        st.cache_data.clear()  # feed() is cached per process
        self.addCleanup(st.cache_data.clear)
        with mock.patch.object(api, "feed", return_value=long):
            self.at = AppTest.from_file(APP, default_timeout=120).run()
            self.set("button_group", "src", "Risk feed")
            self.set("selectbox", "feed", "F01")
        self.assertEqual(self.at.button_group(key="weeks").value, 52)  # /analyze rejects more than 52
        self.assertIn("Impact of a 52-week outage", self.page())

    def test_chat_answers_in_the_ask_tab(self):
        self.at.chat_input[0].set_value("What if our main polymer granulate supplier cannot deliver for four weeks?").run()
        self.ok()
        self.assertEqual(len(self.at.chat_message), 2)
        self.at.button(key="example1").click().run()  # "Which suppliers does the PE100 pressure pipe 110mm ... depend on?"
        self.ok()
        self.assertEqual(len(self.at.chat_message), 4)
        self.assertIn("Tier 3 suppliers behind it", self.at.chat_message[3].markdown[0].value)

    def test_trace_a_product(self):
        t = api.trace_endpoint("PE100-110")  # N1's most affected product is preselected
        page = self.page()
        self.assertIn(f"<b>{t['name']}</b> is made at {t['plant_name']}", page)
        self.assertIn("It depends on Polyvest Petrochemicals, which is down.", page)
        for x in (x for m in t["materials"] for x in m["links"]):
            self.assertIn(x["src_name"], page)
        self.set("selectbox", "trace_PE100-110", "PVC-SW-160")
        self.assertIn("The current event does not reach this product.", self.page())


if __name__ == "__main__":
    unittest.main()
