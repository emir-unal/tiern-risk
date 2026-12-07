"""Package A (events, mail drafts, chat, weather, prices). Runs with NO API key and NO internet:
the LLM and Open-Meteo are replaced by fakes. Run from the repo root: python -m pytest tests/test_ai.py -q
"""
import json
import os
import unittest
from datetime import date, timedelta
from unittest import mock

os.environ.pop("OPENAI_API_KEY", None)

import sim  # noqa: E402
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


class MailDraft(unittest.TestCase):
    CTX = {"event": {"company_id": "S11"}, "today": date(2026, 12, 7)}

    def setUp(self):
        from backend import mail_draft
        self.m = mail_draft

    def test_template_numbers_come_from_sim(self):
        r = sim.simulate("S11", 4, mitigate=True)
        nomit = sim.simulate("S11", 4, mitigate=False)
        e = self.m.draft_email("S08", "M_PE100", 4, self.CTX)
        self.assertEqual(set(e), {"subject", "body"})
        self.assertIn(f"{r['mitigation_volumes_t']['M_PE100<-S08']:,} t", e["body"])
        breach = min(d for k, d in nomit["first_safety_stock_breach_day"].items() if k.endswith("/M_PE100"))
        self.assertIn(f"{date(2026, 12, 7) + timedelta(days=breach):%Y-%m-%d}", e["body"])
        for ask in ("spot price", "fastest achievable lead time", "not an order", "Gulf Polymers Trading"):
            self.assertIn(ask, e["body"])
        self.assertNotIn("datasheets", e["body"])  # Gulf needs no qualification

    def test_qualification_and_multi_material(self):
        self.assertIn("datasheets", self.m.draft_email("S22", "M_PE100", 4, self.CTX)["body"])
        e = self.m.draft_email("S08", "M_PE100,M_PP", 4, self.CTX)
        self.assertIn("PE100 granulate", e["body"])
        self.assertIn("PP copolymer granulate", e["body"])

    def test_no_context_still_drafts(self):
        e = self.m.draft_email("S08", "M_PE100", 2, {})
        self.assertTrue(e["subject"] and "300 t/month" in e["body"])

    def test_llm_polish_accepted_only_if_numbers_unchanged(self):
        t = self.m.template_email("S08", "M_PE100", 4, self.CTX)
        good = {"subject": t["subject"], "body": t["body"].replace("Dear", "Hello")}
        bad = {"subject": t["subject"], "body": t["body"].replace("307 t", "350 t")}
        with fake_llm(good):
            self.assertTrue(self.m.draft_email("S08", "M_PE100", 4, self.CTX)["body"].startswith("Hello"))
        for reply in (bad, {"subject": 1}, ValueError("x"), None):
            with self.subTest(str(reply)[:20]), fake_llm(reply):
                self.assertEqual(self.m.draft_email("S08", "M_PE100", 4, self.CTX), t)


class Chat(unittest.TestCase):
    Q = "What happens if our main supplier of polymer granulate cannot deliver for four weeks?"
    SECTIONS = ("Verified facts", "Inferred dependencies", "Assumptions")

    def setUp(self):
        from backend import chat
        self.c = chat

    def test_main_supplier_question_offline(self):
        r = self.c.answer(self.Q)
        self.assertEqual(r["scenario"], {"supplier_id": "S01", "weeks": 4.0})  # Rhein: 70% of Hamm PE100
        for s in self.SECTIONS:
            self.assertIn(s, r["answer"])
        nomit = sim.simulate("S01", 4, mitigate=False)
        self.assertIn(f"{nomit['total_lost_meters']:,} m", r["answer"])
        self.assertIn(f"EUR {nomit['total_lost_margin_eur']:,}", r["answer"])
        self.assertIn("sim.simulate('S01', 4, mitigate=False)", r["evidence"])
        self.assertTrue(any("Polyvest" in f for f in r["verified_facts"]))  # Rhein's own upstream

    def test_named_supplier_shows_inferred_links(self):
        r = self.c.answer("What if Polyvest Petrochemicals stops for 8 weeks?")
        self.assertEqual(r["scenario"], {"supplier_id": "S11", "weeks": 8.0})
        self.assertTrue(r["inferred_dependencies"])
        self.assertTrue(all("Baltic Compounds" in x for x in r["inferred_dependencies"]))
        self.assertIn(f"{sim.simulate('S11', 8, mitigate=False)['total_lost_meters']:,} m", r["answer"])

    def test_missing_duration_is_an_assumption(self):
        r = self.c.answer("What if Rhine Crackers burns down?")
        self.assertEqual(r["scenario"]["weeks"], 4.0)
        self.assertTrue(any("4 weeks assumed" in a for a in r["assumptions"]))

    def test_out_of_scope_is_unknown(self):
        r = self.c.answer("How is the weather in Paris?")
        self.assertTrue(r["answer"].startswith("Unknown"))
        self.assertEqual(r["evidence"], [])

    def test_llm_summary_rejected_if_it_invents_numbers(self):
        with fake_llm({"answer": "Rhein outage costs EUR 999,999 margin."}):
            self.assertFalse(self.c.answer(self.Q)["answer"].startswith("Rhein outage"))
        lost = f"{sim.simulate('S01', 4, mitigate=False)['total_lost_meters']:,}"
        with fake_llm({"answer": f"About {lost} m of pipe would be lost without mitigation."}):
            self.assertTrue(self.c.answer(self.Q)["answer"].startswith("About"))

    def test_llm_parses_unusual_question(self):
        with fake_llm({"supplier": "Polyvest", "material": None, "main_supplier": False, "weeks": 6}):
            r = self.c.answer("Our Belgian polymer source goes dark for six weeks, what now?")
        self.assertEqual(r["scenario"], {"supplier_id": "S11", "weeks": 6.0})


if __name__ == "__main__":
    unittest.main()
