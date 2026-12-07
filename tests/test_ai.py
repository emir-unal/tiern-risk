"""Package A (events, mail drafts, chat, weather, prices). Runs with NO API key and NO internet:
the LLM and Open-Meteo are replaced by fakes. Run from the repo root: python -m pytest tests/test_ai.py -q
"""
import json
import os
import unittest
from unittest import mock

os.environ.pop("OPENAI_API_KEY", None)

from backend import events  # noqa: E402

NEWS = {n["id"]: f"{n['headline']}. {n['body']}" for n in json.load(open(os.path.join(events.D, "news_events.json")))}
EVENT_KEYS = {"relevant", "company_id", "company_name", "materials", "weeks", "confidence", "rationale"}


def fake_llm(reply):
    """Patch events.llm_json (the only LLM entry point) to return `reply` (dict) or raise it (Exception)."""
    def f(system, user):
        if isinstance(reply, Exception):
            raise reply
        return reply(system, user) if callable(reply) else reply
    return mock.patch.object(events, "llm_json", f)


class ExtractEventOffline(unittest.TestCase):
    def test_no_key_equals_keyword_fallback(self):
        for nid, text in NEWS.items():
            with self.subTest(nid):
                self.assertEqual(events.extract_event(text), events.keyword_event(text))

    def test_n1_to_n4(self):
        ev = {nid: events.extract_event(t) for nid, t in NEWS.items()}
        self.assertEqual((ev["N1"]["company_id"], ev["N1"]["weeks"], ev["N1"]["materials"]), ("S11", 4.0, ["M_PE100", "M_PP"]))
        for nid in ("N2", "N3", "N4"):
            self.assertFalse(ev[nid]["relevant"], nid)
            self.assertIsNone(ev[nid]["company_id"])


class ExtractEventLLM(unittest.TestCase):
    N1_LLM = {"supplier": "Polyvest Petrochemicals", "material": "PE100, PP", "location": "Antwerp",
              "event_type": "production_stop", "duration_weeks": 4, "relevant": True, "confidence": 0.9,
              "rationale": "Antwerp site shut for about four weeks."}

    def test_llm_path_matches_supplier_ids(self):
        with fake_llm(self.N1_LLM):
            ev = events.extract_event(NEWS["N1"])
        self.assertEqual(set(ev), EVENT_KEYS)
        self.assertEqual((ev["relevant"], ev["company_id"], ev["weeks"], ev["materials"]), (True, "S11", 4.0, ["M_PE100", "M_PP"]))
        self.assertEqual(ev["confidence"], 0.9)
        self.assertIn("LLM", ev["rationale"])
        self.assertIn("Antwerp", ev["rationale"])

    def test_fuzzy_supplier_name(self):
        with fake_llm(dict(self.N1_LLM, supplier="Polyvest Petrochemical NV")):
            self.assertEqual(events.extract_event(NEWS["N1"])["company_id"], "S11")

    def test_guards_on_llm_answer(self):
        cases = {
            "unknown company": dict(self.N1_LLM, supplier="Acme Plastics"),
            "short outage": dict(self.N1_LLM, duration_weeks=0.3),
            "low confidence": dict(self.N1_LLM, confidence=0.1),
            "llm says irrelevant": dict(self.N1_LLM, relevant=False),
        }
        for name, reply in cases.items():
            with self.subTest(name), fake_llm(reply):
                ev = events.extract_event(NEWS["N1"])
                self.assertEqual(set(ev), EVENT_KEYS)
                self.assertFalse(ev["relevant"])
                self.assertIsNone(ev["company_id"])
                self.assertEqual((ev["materials"], ev["weeks"]), ([], 0.0))

    def test_missing_duration_uses_default(self):
        with fake_llm(dict(self.N1_LLM, duration_weeks=None)):
            ev = events.extract_event(NEWS["N1"])
        self.assertEqual(ev["weeks"], events.DEFAULT_WEEKS)
        self.assertIn("assumed", ev["rationale"])

    def test_any_llm_error_falls_back_to_keywords(self):
        for err in (TimeoutError("t"), ValueError("bad json"), KeyError("x")):
            with self.subTest(type(err).__name__), fake_llm(err):
                for nid, text in NEWS.items():
                    ev = events.extract_event(text)
                    kw = events.keyword_event(text)
                    self.assertEqual({k: v for k, v in ev.items() if k != "rationale"},
                                     {k: v for k, v in kw.items() if k != "rationale"})
                    self.assertIn("LLM unavailable", ev["rationale"])

    def test_garbage_fields_do_not_crash(self):
        with fake_llm({"supplier": 42, "duration_weeks": "four", "confidence": None}):
            ev = events.extract_event(NEWS["N1"])
        self.assertEqual(set(ev), EVENT_KEYS)
        self.assertFalse(ev["relevant"])


if __name__ == "__main__":
    unittest.main()
