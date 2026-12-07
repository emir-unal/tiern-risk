"""REST orchestration. Owner: C.  Run from the repo root: uvicorn backend.api:app --reload"""
import importlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import sim
from backend import chat, events, graph, mail_draft

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DATA = sim.load()  # (suppliers, edges, inventory, products, bom, alternatives, materials), loaded once
SUPPLIERS, ALTS, MATS = DATA[0], DATA[5], DATA[6]
with open(os.path.join(D, "news_events.json")) as f:
    NEWS = {n["id"]: n for n in json.load(f)}

ASSUMPTIONS = [
    "All companies, plants and numbers are synthetic (gen_data.py).",
    "Supply share ratios are taken as the dependency on that supplier.",
    "Delay until a plant feels the outage = lead_days + the supplier's buffer_days at each tier.",
    "Alternative suppliers have limited spare capacity (industry-wide shortage).",
    "PE100/PP need qualification time at a new supplier.",
    "Plant stock only decreases by the amount of lost input; it is not refilled after the outage.",
]

EXT_POOL = ThreadPoolExecutor(8)  # optional sources (A's weather.py, prices.py): may be missing, fail or hang
EXT_TIMEOUT = 4.0  # seconds for all optional sources together

app = FastAPI(title="Tier-N Supply Chain Risk (synthetic data)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class AnalyzeReq(BaseModel):
    news_id: str | None = None
    text: str | None = None
    weeks: float | None = None


class SimulateReq(BaseModel):
    supplier_id: str
    weeks: float = 4
    mitigate: bool = True


class ChatReq(BaseModel):
    question: str


def alternatives(disrupted: str, materials: set[str], hit_nodes: set[str]) -> list[dict]:
    """Ranked by ready_in_days, then price. upstream_risk: the alternative is itself downstream
    of the disrupted supplier in the graph (so its spare capacity may not be real)."""
    rows = []
    for a in ALTS:
        if a["supplier"] == disrupted or a["material"] not in materials:
            continue
        lead = int(a["lead_days"])
        qual = int(a["qualification_days"]) if MATS[a["material"]]["qualification_required"] == "1" else 0
        rows.append({"supplier_id": a["supplier"], "name": SUPPLIERS[a["supplier"]]["name"], "material": a["material"],
                     "spare_t_per_month": float(a["spare_t_per_month"]), "price_eur_t": float(a["price_eur_t"]),
                     "lead_days": lead, "qualification_days": qual, "ready_in_days": lead + qual,
                     "needs_qualification": qual > 0, "upstream_risk": a["supplier"] in hit_nodes})
    rows.sort(key=lambda r: (r["ready_in_days"], r["price_eur_t"]))
    return [dict(r, rank=i + 1) for i, r in enumerate(rows)]


def _optional(module: str, fn: str):
    try:
        return getattr(importlib.import_module(f"backend.{module}"), fn)
    except Exception:  # not written yet or broken at import: the field stays []
        return None


def extras(g: dict, materials: set[str]) -> tuple[list, list]:
    """weather alerts for affected suppliers, price alerts for affected materials. [] for any source that
    is missing, raises, returns junk or is slower than EXT_TIMEOUT: they can never break /analyze."""
    site_alerts, price_alerts = _optional("weather", "site_alerts"), _optional("prices", "price_alerts")
    sups = [n for n in g["nodes"] if n["type"] == "supplier" and n["affected"] and n["lat"] is not None]
    wf = [(n, EXT_POOL.submit(site_alerts, n["lat"], n["lon"])) for n in sups] if site_alerts else []
    pf = EXT_POOL.submit(price_alerts) if price_alerts else None
    deadline = time.monotonic() + EXT_TIMEOUT

    def result(f):
        try:
            return [x for x in f.result(timeout=max(0.0, deadline - time.monotonic())) or [] if isinstance(x, dict)]
        except Exception:
            return []
    weather = [{**a, "supplier_id": n["id"], "name": n["name"]} for n, f in wf for a in result(f)]
    prices = [p for p in result(pf) if p.get("material") in materials] if pf else []
    return weather, prices


def analyze(news_id: str | None = None, text: str | None = None, weeks: float | None = None) -> dict:
    if text is None:
        n = NEWS[news_id]  # KeyError -> 404 in the endpoint
        text = f"{n['headline']}. {n['body']}"
    try:
        ev = events.extract_event(text)
    except Exception:  # LLM down or malformed answer: the demo must keep working
        ev = events.keyword_event(text)
    out = {"event": ev, "graph": None, "sim_no_mitigation": None, "sim_mitigated": None,
           "alternatives": [], "emails": [], "assumptions": ASSUMPTIONS, "scenario_table": None, "sensitivity": None,
           "weather": [], "prices": []}
    sid = ev["company_id"]
    if not ev["relevant"] or sid not in SUPPLIERS:
        return out
    w = weeks if weeks is not None else ev["weeks"]
    no_mit = sim.simulate(sid, w, mitigate=False, data=DATA)
    g = graph.get_graph([sid])
    hit_nodes = {n["id"] for n in g["nodes"] if n["affected"]}
    mats = {p["material"] for p in no_mit["affected_paths"]} or set(ev["materials"])
    alts = alternatives(sid, mats, hit_nodes)
    top = [a for a in alts if not a["upstream_risk"]][:3]
    with ThreadPoolExecutor(3) as pool:  # mail_draft may call an LLM: draft the 3 e-mails in parallel
        drafts = pool.map(lambda a: mail_draft.draft_email(a["supplier_id"], a["material"], w, {"event": ev}), top)
        emails = [{"supplier_id": a["supplier_id"], "material": a["material"], **d} for a, d in zip(top, drafts)]
    weather, prices = extras(g, mats)
    inferred = [f"Inferred (unverified) link used: {e['src']} -> {e['dst']} {e['material']} "
                f"share {e['share']:.0%} ({e.get('evidence', 'no evidence')})"
                for e in g["edges"] if e["affected"] and not e["verified"]]
    out.update(graph=g, sim_no_mitigation=no_mit, sim_mitigated=sim.simulate(sid, w, mitigate=True, data=DATA),
               alternatives=alts, emails=emails, assumptions=ASSUMPTIONS + inferred,
               scenario_table=sim.scenario_table(sid, DATA), sensitivity=sim.sensitivity(sid, w, DATA),
               weather=weather, prices=prices)
    return out


@app.get("/health")
def health():
    return {"status": "ok", "openai_key": bool(os.getenv("OPENAI_API_KEY")), "neo4j_uri": bool(os.getenv("NEO4J_URI"))}


@app.get("/news")
def news():
    return [{k: v for k, v in n.items() if k != "expected"} for n in NEWS.values()]


@app.post("/analyze")
def analyze_endpoint(req: AnalyzeReq):
    if not req.news_id and not req.text:
        raise HTTPException(422, "give news_id or text")
    try:
        return analyze(req.news_id, req.text, req.weeks)
    except KeyError:
        raise HTTPException(404, f"unknown news_id {req.news_id}")


@app.post("/simulate")
def simulate_endpoint(req: SimulateReq):
    if req.supplier_id not in SUPPLIERS:
        raise HTTPException(404, f"unknown supplier_id {req.supplier_id}")
    return sim.simulate(req.supplier_id, req.weeks, req.mitigate, data=DATA)


@app.post("/chat")
def chat_endpoint(req: ChatReq):
    return chat.answer(req.question)


@app.get("/graph")
def graph_endpoint(disrupted: str = ""):
    return graph.get_graph([s for s in disrupted.split(",") if s])
