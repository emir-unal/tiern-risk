"""Grounded Q&A over graph/sim results. Owner: A.
The question is mapped to a scenario (supplier, weeks) or, if it names a product and no supplier, to the product's
supply chain (graph.trace); every figure comes from sim.simulate, graph.trace and the CSVs.
The answer is split into verified facts, inferred dependencies and assumptions.
With OPENAI_API_KEY the LLM may (1) parse a question the keyword rules miss and (2) summarise the facts;
a summary that contains any number not in the facts is dropped. Without a key: template answer.
"""
import csv
import os
import re
from collections import defaultdict
from functools import lru_cache

import sim
from backend import events, graph

D = events.D
DATA = sim.load()
SUPPLIERS, MATS = DATA[0], DATA[6]
with open(os.path.join(D, "plants.csv")) as f:
    PLANTS = {r["id"]: r["name"] for r in csv.DictReader(f)}
INV = DATA[2]
PRODUCTS = {p["id"]: p for p in DATA[3]}
PLANT_EDGES = [e for e in DATA[1] if e["dst"].startswith("P_")]

# question words -> material ids
MAT_WORDS = [
    (r"\bpe ?100\b|polyethylene", {"M_PE100"}),
    (r"\bpp\b|polypropylene", {"M_PP"}),
    (r"\bpvc\b", {"M_PVC"}),
    (r"masterbatch", {"M_MB"}),
    (r"stabili[sz]er", {"M_STAB"}),
    (r"filler|calcium carbonate|caco3", {"M_CACO3"}),
    (r"packaging", {"M_PACK"}),
    (r"ethylene", {"M_ETH"}),
    (r"granulate|polymer|resin", {"M_PE100", "M_PP"}),
]
MAIN = re.compile(r"\b(main|biggest|largest|key|primary|most important)\b", re.I)
DEFAULT_WEEKS = 4.0
ASSUMPTIONS = [
    "All companies, plants and numbers are synthetic (gen_data.py).",
    "The supplier delivers nothing for the whole outage; supply share ratios are taken as the dependency.",
    "Delay until a plant feels the outage = lead time + the supplier's buffer days at each tier.",
    "Mitigation buys from alternative suppliers within their spare capacity, after lead time and any qualification.",
]
PARSE_PROMPT = """Map a supply chain what-if question to a scenario. Return ONLY JSON:
{"supplier": company name or null, "material": material named or null, "main_supplier": true if the question asks about "our main/biggest supplier" of something, "weeks": outage duration in weeks or null}"""
SUMMARY_PROMPT = """You answer a supply chain risk question for a procurement manager in 3-5 sentences.
Use ONLY the facts given. Copy numbers exactly; never compute, round or invent a number.
Say which dependencies are inferred (unverified). Return ONLY JSON: {"answer": str}"""
NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _materials(q: str) -> set:
    for pat, mats in MAT_WORDS:
        if re.search(pat, q, re.I):
            return mats
    return set()


def main_supplier(mats: set) -> str | None:
    """Direct supplier with the largest consumption-weighted share (t/day) of these materials to our plants."""
    vol = defaultdict(float)
    for e in PLANT_EDGES:
        if not mats or e["material"] in mats:
            vol[e["src"]] += e["share"] * float(INV.get((e["dst"], e["material"]), {}).get("consumption_t_per_day", 0))
    return max(vol, key=vol.get) if vol else None


def _weeks(q: str):
    return events.duration_weeks(q)


def named_supplier(q: str) -> dict | None:
    """Supplier named in the question by id, full name or distinctive first word (no LLM)."""
    sid = next((s for s in SUPPLIERS if re.search(rf"\b{s}\b", q)), None)
    sup = sid and SUPPLIERS[sid]
    sup = sup or next((s for s in SUPPLIERS.values() if s["name"].lower() in q.lower()), None)
    return sup or next((s for s in SUPPLIERS.values() if re.search(rf"\b{re.escape(s['name'].split()[0])}\b", q, re.I)
                        and s["name"].split()[0].lower() not in {"baltic", "rhine", "rhein", "gulf"}), None)


def named_product(q: str) -> str | None:
    """Product id ("PE100-110") or full product name in the question."""
    return next((p for p, r in PRODUCTS.items() if re.search(rf"(?<![\w-]){re.escape(p)}(?![\w-])", q, re.I)
                 or r["name"].lower() in q.lower()), None)


def parse(q: str) -> dict | None:
    """-> {"supplier_id", "weeks", "weeks_stated", "how"} or None if the question names no scenario."""
    sup = named_supplier(q)
    how = "named in the question"
    weeks = _weeks(q)
    mats = _materials(q)
    if not sup and MAIN.search(q):
        sid = main_supplier(mats)
        sup = SUPPLIERS.get(sid)
        names = ", ".join(MATS[m]["name"] for m in sorted(mats)) or "all materials"
        how = f"largest consumption-weighted supply share of {names} to our plants (supply_edges.csv)"
    if not sup:
        try:
            j = events.llm_json(PARSE_PROMPT, q)
        except Exception:
            j = None
        if j:
            sup = events.match_supplier(j.get("supplier"))
            if not sup and j.get("main_supplier"):
                sup = SUPPLIERS.get(main_supplier(_materials(str(j.get("material") or ""))))
            w = j.get("weeks")
            if weeks is None and isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
                weeks = float(w)
            how = "question parsed by LLM, mapped to suppliers.csv"
    if not sup:
        return None
    return {"supplier_id": sup["id"], "weeks": weeks or DEFAULT_WEEKS, "weeks_stated": weeks is not None, "how": how}


@lru_cache(maxsize=32)
def _sim(sid, weeks, mitigate):
    return sim.simulate(sid, weeks, mitigate=mitigate, data=DATA)


def _pair(k):
    p, m = k.split("/")
    return f"{PLANTS.get(p, p)} {MATS.get(m, {}).get('name', m)}"


def scenario_facts(sid: str, weeks: float) -> dict:
    """Verified facts, inferred dependencies and assumptions for one outage scenario."""
    s = SUPPLIERS[sid]
    nomit, mit = _sim(sid, weeks, False), _sim(sid, weeks, True)
    try:
        g = graph.get_graph([sid])
    except Exception:  # graph owner's fallback failed: still answer from sim
        g = {"edges": []}
    facts = [f"Scenario: {s['name']} ({sid}, tier {s['tier']}, {s['city']}) delivers nothing for {weeks:g} weeks."]
    name = lambda n: PLANTS.get(n) or SUPPLIERS[n]["name"]  # noqa: E731
    for e in DATA[1]:
        if e["verified"] and sid in (e["src"], e["dst"]):
            facts.append(f"{name(e['src'])} supplies {e['share']:.0%} of the {MATS[e['material']]['name']} "
                         f"bought by {name(e['dst'])} ({e['evidence']}).")
    if not nomit["affected_paths"]:
        facts.append("The simulation finds no effect on our plants from this outage.")
    for k, d in sorted(nomit["inventory_coverage_days"].items()):
        facts.append(f"Stock coverage {_pair(k)}: {d:g} days at full consumption.")
    for k, d in sorted(nomit["first_shortage_day"].items(), key=lambda x: x[1]):
        facts.append(f"Without mitigation, {_pair(k)} runs out on day {d}.")
    if nomit["affected_paths"]:
        facts.append(f"Without mitigation: {nomit['total_lost_meters']:,} m of pipe lost, "
                     f"€{nomit['total_lost_margin_eur']:,} margin, €{nomit['total_lost_revenue_eur']:,} revenue.")
        facts.append(f"With mitigation (alternative suppliers): {mit['total_lost_meters']:,} m lost, "
                     f"€{mit['total_lost_margin_eur']:,} margin, €{mit['mitigation_extra_cost_eur']:,} extra purchase cost.")
        for p in nomit["affected_products"][:3]:
            facts.append(f"Most affected: {p['product']} at {PLANTS.get(p['plant'], p['plant'])}, "
                         f"{p['lost_meters']:,} m lost without mitigation.")
        if mit["mitigation_volumes_t"]:
            buys = ", ".join(f"{v:,} t {MATS[k.split('<-')[0]]['name']} from {SUPPLIERS[k.split('<-')[1]]['name']}"
                             for k, v in mit["mitigation_volumes_t"].items())
            facts.append(f"Mitigation buys: {buys}.")
    inferred = [f"{SUPPLIERS.get(e['src'], {}).get('name', e['src'])} -> {SUPPLIERS.get(e['dst'], {}).get('name', e['dst'])} "
                f"({MATS[e['material']]['name']}, share {e['share']:.0%}): {e.get('evidence', 'no evidence')}"
                for e in g["edges"] if e.get("affected") and not e.get("verified")]
    return {"facts": facts, "inferred": inferred, "assumptions": list(ASSUMPTIONS),
            "evidence": [f"sim.simulate('{sid}', {weeks:g}, mitigate=False)", f"sim.simulate('{sid}', {weeks:g}, mitigate=True)",
                         f"graph.get_graph(['{sid}'])", "data/supply_edges.csv", "data/inventory.csv"]}


def _render(summary: str | None, f: dict) -> str:
    out = [summary] if summary else []
    out.append("**Verified facts (data and simulation)**\n" + "\n".join(f"- {x}" for x in f["facts"]))
    out.append("**Inferred dependencies (not verified)**\n" + ("\n".join(f"- {x}" for x in f["inferred"])
                                                            or "- None on the affected paths."))
    out.append("**Assumptions**\n" + "\n".join(f"- {x}" for x in f["assumptions"]))
    return "\n\n".join(out)


def _summary(question: str, f: dict) -> str | None:
    ctx = "\n".join(["FACTS:"] + f["facts"] + ["INFERRED:"] + f["inferred"] + ["ASSUMPTIONS:"] + f["assumptions"])
    try:
        j = events.llm_json(SUMMARY_PROMPT, f"Question: {question}\n\n{ctx}")
    except Exception:
        return None
    text = j.get("answer") if j else None
    if not isinstance(text, str) or not text.strip():
        return None
    allowed = set(NUM.findall(ctx))  # facts only: a number typed in the question is not evidence
    return text.strip() if set(NUM.findall(text)) <= allowed else None  # a new number = hallucination: drop


def trace_facts(pid: str) -> dict:
    """Verified facts, inferred dependencies and assumptions for one product's supply chain (graph.trace)."""
    t = graph.trace(pid)
    bom = ", ".join(f"{m['name']} {m['kg_per_m']:g} kg" for m in t["materials"])
    facts = [f"{t['name']} ({pid}) is made at {t['plant_name']}; materials per metre of pipe: {bom}."]
    tiers = defaultdict(dict)
    inferred = []
    for m in t["materials"]:
        for x in m["links"]:
            tiers[x["tier"]][x["src_name"]] = None
            line = (f"{x['src_name']} (Tier {x['tier']}) supplies {x['share']:.0%} of the {x['material_name']} "
                    f"bought by {x['dst_name']} ({x['evidence']})")
            (facts if x["verified"] else inferred).append(line + ("." if x["verified"] else ""))
    facts += [f"Tier {n} suppliers behind it: {', '.join(tiers[n])}." for n in sorted(tiers)]
    return {"facts": list(dict.fromkeys(facts)), "inferred": list(dict.fromkeys(inferred)),
            "assumptions": [ASSUMPTIONS[0], "A supplier with no inbound link of a material makes it from its raw "
                            "materials (e.g. a cracker from ethylene), as in the simulation."],
            "evidence": [f"graph.trace('{pid}')", "data/bom.csv", "data/supply_edges.csv"]}


def answer(question: str) -> dict:
    pid = named_product(question or "")
    if pid and not named_supplier(question):  # "Which suppliers does PE100-110 depend on?"
        f = trace_facts(pid)
        return {"answer": _render(_summary(question, f), f), "evidence": f["evidence"],
                "verified_facts": f["facts"], "inferred_dependencies": f["inferred"], "assumptions": f["assumptions"],
                "product": pid}
    sc = parse(question or "")
    if sc is None:
        return {"answer": "Unknown: the question does not name a supplier, material or product from our network "
                          "(try e.g. 'What if Polyvest Petrochemicals cannot deliver for 4 weeks?' or "
                          "'Which suppliers does PE100-110 depend on?').",
                "evidence": [], "verified_facts": [], "inferred_dependencies": [], "assumptions": []}
    f = scenario_facts(sc["supplier_id"], sc["weeks"])
    f["assumptions"].insert(0, f"Supplier {SUPPLIERS[sc['supplier_id']]['name']} chosen because: {sc['how']}.")
    if not sc["weeks_stated"]:
        f["assumptions"].insert(1, f"Outage duration not given: {DEFAULT_WEEKS:g} weeks assumed.")
    return {"answer": _render(_summary(question, f), f), "evidence": f["evidence"],
            "verified_facts": f["facts"], "inferred_dependencies": f["inferred"], "assumptions": f["assumptions"],
            "scenario": {"supplier_id": sc["supplier_id"], "weeks": sc["weeks"]}}
