"""Dashboard (owner D): every view renders without an exception and shows the API's own figures.
Offline: API_URL points at a closed port, so the page runs the backend in-process (its fallback);
no OpenAI key, no Neo4j, weather/prices modules hidden as in test_api.py."""
import os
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
                               f"€{a['total_lost_margin_eur']:,}", f"with mitigation: €{b['total_lost_margin_eur']:,}",
                               f"€{b['mitigation_extra_cost_eur']:,}", f"Impact of a {weeks}-week outage"):
                    self.assertIn(figure, page)
        self.assertEqual([t.label for t in self.at.tabs][:5],
                         ["Impact", "Alternatives & RFQ", "Evidence & assumptions", "Signals", "Ask"])
        self.assertEqual(self.at.text_input[0].value, r["emails"][0]["subject"])  # RFQ draft, first supplier
        self.assertIn("Tier 2 · Antwerp — outage", self.page())  # event location in the event line

    def test_false_alarms_show_no_impact(self):
        for nid in ("N2", "N3", "N4"):
            with self.subTest(nid):
                self.set("radio", "news", nid)
                self.assertIn("No supply risk for our network", self.page())
                self.assertEqual([t.label for t in self.at.tabs], ["Evidence & assumptions", "Signals", "Ask"])

    def test_feed_item_custom_text_and_reset(self):
        self.set("button_group", "src", "Risk feed")
        self.set("selectbox", "feed", "F01")
        self.assertEqual(self.at.button_group(key="weeks").value, 6)  # the feed item's own outage length
        self.assertIn("Rhine Crackers", self.page())
        self.set("button_group", "src", "Custom text")
        self.set("text_area", "custom", "Fire at Polyvest Petrochemicals, outage of six weeks")
        self.assertIn("Polyvest Petrochemicals", self.page())
        self.at.button[-1].click().run()  # Reset to demo event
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


if __name__ == "__main__":
    unittest.main()
