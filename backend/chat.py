"""Grounded Q&A over our supply network ("Ask the analyst"). Owner: A.
Two modes, one response shape ({"answer", "evidence", "verified_facts", "inferred_dependencies", "assumptions",
"scenario", "steps", "method", "duration_s"}):
- "agent" (OPENAI_API_KEY set): the Supply Chain Investigator. An LLM (events.llm_chat, temperature 0) decides step by
  step which read-only tool to call (find_entity, downstream, upstream, single_points_of_failure, simulate, alternatives,
  signals), sees each result and stops when it can answer: at most AGENT_MAX_CALLS tool calls in AGENT_BUDGET_S seconds.
  The tools are thin wrappers around sim.py, graph.py, api.alternatives/recommendation, prices.py and weather.py, so
  every figure comes from them. Number guard: a number in the LLM's answer that is not in that conversation's tool
  results -> one retry with a correction note, then the facts without the LLM text.
- "rules" (no key, or any agent error): keyword rules. An outage scenario only with a disruption intent ("what if",
  "cannot deliver", "fire", ...); a supplier named without one gets its profile and dependants; price and alternative
  questions use the same tools; LLM parse/summary of a scenario as before.
Questions about people (CEO, owners, staff, ...) get "Our data does not contain that" in both modes, before any tool or
LLM call. The answer is split into verified facts, inferred dependencies and assumptions.
"""
import csv
import json
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import sim
from backend import events, graph, prices, weather

D = events.D
DATA = sim.load()
SUPPLIERS, MATS = DATA[0], DATA[6]
with open(os.path.join(D, "plants.csv")) as f:
    PLANTS = {r["id"]: r["name"] for r in csv.DictReader(f)}
INV = DATA[2]
EDGES = DATA[1]
PLANT_EDGES = [e for e in EDGES if e["dst"].startswith("P_")]
PRODUCTS = {p["id"]: p for p in DATA[3]}
BOM = defaultdict(list)
for _b in DATA[4]:
    BOM[_b["product"]].append(_b["material"])
INCOMING = defaultdict(list)
for _e in EDGES:
    INCOMING[_e["dst"]].append(_e)
SITES = {i: (float(r["lat"]), float(r["lon"])) for i, r in list(SUPPLIERS.items()) + list(graph.PLANTS.items())}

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
MAX_WEEKS = 52.0
SYNTHETIC = "All companies, plants and numbers are synthetic (gen_data.py)."
ASSUMPTIONS = [
    SYNTHETIC,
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

# A scenario needs a disruption intent: a supplier name alone ("Who is the CEO of Polyvest?") is not an outage.
INTENT = re.compile(
    r"what if|what happens|what would|\bif\b|cannot|can't|can not|unable|\bfails?\b|failure|no longer|"
    r"goes? (?:down|dark|bust|offline|bankrupt)|burns?\b|disrupt\w*|outage|impact|scenario|\blose\b|loses|losing|loss of|"
    r"was passiert|was wäre|\bwenn\b|\bfalls\b|nicht (?:mehr )?liefer\w*|ausf[aä]ll\w*|f[aä]llt\w* aus", re.I)
# People and company management are not in our data (both modes answer "Our data does not contain that").
PEOPLE = re.compile(
    r"\b(?:ceo|cfo|cto|coo|chief \w+ officer|(?:co-?)?founders?|owners?|chair(?:man|woman|person)|president|"
    r"managing director|board members?|spokes(?:man|woman|person)|employees?|staff|headcount|workforce|salar(?:y|ies)|"
    r"phone(?: number)?|e-?mail address|contact person|who (?:runs|leads|owns|founded|manages|heads)|"
    r"geschäftsführ\w*|vorstand\w*|inhaber\w*|gründer\w*|mitarbeiter\w*|ansprechpartner\w*|chef(?:in)?)\b", re.I)
PRICE_Q = re.compile(r"pric\w*|trend|preis\w*|weather|wetter|storm|signal\w*", re.I)
WEATHER_Q = re.compile(r"weather|wetter|storm|rain|wind|heat|flood|regen|sturm", re.I)
INFERRED_WORDS = re.compile(r"inferred|unverified|not verified|nicht verifiziert|unbestätigt|abgeleitet|vermutet|inferiert", re.I)
ALT_Q = re.compile(r"alternativ\w*|backup|second source|other suppliers?|replace\w*|substitut\w*|ersatz\w*|ausweich\w*", re.I)
OUT_OF_SCOPE = ("Our data does not contain that: it holds our synthetic supply network (suppliers, plants, products, "
                "materials, supply links, stock and alternatives), not information about people or company management.")
UNKNOWN = ("Our data does not contain that: the question names no supplier, plant, product or material of our synthetic "
           "network (try e.g. 'What if Polyvest Petrochemicals cannot deliver for 4 weeks?').")


def _materials(q: str) -> set:
    for pat, mats in MAT_WORDS:
        if re.search(pat, q, re.I):
            return mats
    return set()


def _intent(q: str) -> bool:
    return bool(INTENT.search(q) or events.disruption(q)[0])


def out_of_scope(q: str) -> bool:
    """A question about people (CEO, owners, staff, ...), unless it describes a disruption ("staff strike")."""
    return bool(PEOPLE.search(q)) and not events.disruption(q)[0]


def main_supplier(mats: set) -> str | None:
    """Direct supplier with the largest consumption-weighted share (t/day) of these materials to our plants."""
    vol = defaultdict(float)
    for e in PLANT_EDGES:
        if not mats or e["material"] in mats:
            vol[e["src"]] += e["share"] * float(INV.get((e["dst"], e["material"]), {}).get("consumption_t_per_day", 0))
    return max(vol, key=vol.get) if vol else None


def _weeks(q: str):
    return events.duration_weeks(q)


def parse(q: str, llm: bool = True) -> dict | None:
    """-> {"supplier_id", "weeks", "weeks_stated", "how", "intent"} or None if the question names no supplier."""
    sid = next((s for s in SUPPLIERS if re.search(rf"\b{s}\b", q)), None)
    sup = sid and SUPPLIERS[sid]
    sup = sup or next((s for s in SUPPLIERS.values() if s["name"].lower() in q.lower()), None)
    sup = sup or next((s for s in SUPPLIERS.values() if re.search(rf"\b{re.escape(s['name'].split()[0])}\b", q, re.I)
                       and s["name"].split()[0].lower() not in {"baltic", "rhine", "rhein", "gulf"}), None)
    how = "named in the question"
    weeks = _weeks(q)
    mats = _materials(q)
    intent = _intent(q)
    if not sup and MAIN.search(q):
        sid = main_supplier(mats)
        sup = SUPPLIERS.get(sid)
        names = ", ".join(MATS[m]["name"] for m in sorted(mats)) or "all materials"
        how = f"largest consumption-weighted supply share of {names} to our plants (supply_edges.csv)"
    if not sup and llm:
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
            intent = True  # the parse prompt only maps what-if questions
    if not sup:
        return None
    return {"supplier_id": sup["id"], "weeks": weeks or DEFAULT_WEEKS, "weeks_stated": weeks is not None, "how": how,
            "intent": intent}


@lru_cache(maxsize=128)
def _sim(sid, weeks, mitigate):
    return sim.simulate(sid, weeks, mitigate=mitigate, data=DATA)


def _nm(i: str) -> str:
    """Plain name of any node id (supplier, plant, material, product)."""
    return ((SUPPLIERS.get(i) or {}).get("name") or PLANTS.get(i) or (MATS.get(i) or {}).get("name")
            or (PRODUCTS.get(i) or {}).get("name") or i)


def _label(i: str) -> str:
    """Name plus id for suppliers and products ("Polyvest Petrochemicals (S11)"), the plain name otherwise."""
    return f"{_nm(i)} ({i})" if i in SUPPLIERS or i in PRODUCTS else _nm(i)


def _pair(k):
    p, m = k.split("/")
    return f"{PLANTS.get(p, p)} {MATS.get(m, {}).get('name', m)}"


def _link_fact(e) -> str:
    return (f"{_nm(e['src'])} supplies {float(e['share']):.0%} of the {MATS[e['material']]['name']} "
            f"bought by {_nm(e['dst'])} ({e['evidence']}).")


def _inferred_fact(e) -> str:
    return (f"{_nm(e['src'])} -> {_nm(e['dst'])} ({MATS[e['material']]['name']}, share {float(e['share']):.0%}): "
            f"{e.get('evidence') or 'no evidence'}")


def scenario_facts(sid: str, weeks: float) -> dict:
    """Verified facts, inferred dependencies and assumptions for one outage scenario."""
    s = SUPPLIERS[sid]
    nomit, mit = _sim(sid, weeks, False), _sim(sid, weeks, True)
    try:
        g = graph.get_graph([sid])
    except Exception:  # graph owner's fallback failed: still answer from sim
        g = {"edges": []}
    facts = [f"Scenario: {s['name']} ({sid}, tier {s['tier']}, {s['city']}) delivers nothing for {weeks:g} weeks."]
    for e in EDGES:
        if e["verified"] and sid in (e["src"], e["dst"]):
            facts.append(_link_fact(e))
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
    inferred = [_inferred_fact(e) for e in g["edges"] if e.get("affected") and not e.get("verified")]
    return {"facts": facts, "inferred": inferred, "assumptions": list(ASSUMPTIONS),
            "evidence": [f"sim.simulate('{sid}', {weeks:g}, mitigate=False)", f"sim.simulate('{sid}', {weeks:g}, mitigate=True)",
                         f"graph.get_graph(['{sid}'])", "data/supply_edges.csv", "data/inventory.csv"]}


def _render(summary: str | None, f: dict, none: str = "- None on the affected paths.") -> str:
    out = [summary] if summary else []
    out.append("**Verified facts (data and simulation)**\n" + "\n".join(f"- {x}" for x in f["facts"]))
    out.append("**Inferred dependencies (not verified)**\n" + ("\n".join(f"- {x}" for x in f["inferred"]) or none))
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


# ---------------------------------------------------------------------------------------------------------------
# Tools: thin read-only wrappers. Each returns {"data": compact JSON for the LLM, "summary": one line for "steps",
# "facts", "inferred", "assumptions", "evidence", "scenario"}. Bad arguments return {"data": {"error": ...}}, never raise.

MAX_ITEMS = 20  # list items per tool result, the rest is counted
MAX_SITES = 8  # weather calls per signals() call
WEATHER_BUDGET_S = 4.0
_POOL = ThreadPoolExecutor(8)
COUNTRIES = {"DE": "germany deutschland", "PL": "poland polen", "NL": "netherlands niederlande holland",
             "BE": "belgium belgien", "FR": "france frankreich", "ES": "spain spanien", "IT": "italy italien",
             "AT": "austria österreich", "SE": "sweden schweden", "KR": "south korea", "TR": "turkey türkei türkiye"}
STOP = {"the", "a", "an", "of", "our", "in", "at", "and", "for", "to", "from", "der", "die", "das", "von", "und", "im"}


def _res(data, summary, facts=(), inferred=(), assumptions=(), evidence=(), scenario=None) -> dict:
    return {"data": data, "summary": summary, "facts": list(facts), "inferred": list(inferred),
            "assumptions": list(assumptions), "evidence": list(evidence), "scenario": scenario}


def _err(msg: str) -> dict:
    return _res({"error": msg}, f"error: {msg}")


def _put(data: dict, key: str, items: list) -> dict:
    data[key] = items[:MAX_ITEMS]
    if len(items) > MAX_ITEMS:
        data[f"{key}_not_shown"] = len(items) - MAX_ITEMS
    return data


def _supplier(x) -> tuple[str | None, str | None]:
    """Supplier id (or exact/fuzzy name) -> (id, None) or (None, error for the LLM)."""
    s = str(x or "").strip()
    if s.upper() in SUPPLIERS:
        return s.upper(), None
    sup = events.match_supplier(s) if s else None
    if sup:
        return sup["id"], None
    kind = ("a plant" if s.upper() in PLANTS else "a material" if _material(s) else
            "a product" if s.upper() in PRODUCTS else None)
    return None, (f"Unknown supplier_id '{s}'." + (f" '{s}' is {kind}, not a supplier." if kind else "")
                  + " Call find_entity to look up supplier ids (they look like S11).")


def _material(x) -> str | None:
    s = str(x or "").strip()
    up = s.upper()
    if up in MATS:
        return up
    if f"M_{up}" in MATS:  # "PE100" -> M_PE100
        return f"M_{up}"
    m = next((i for i, r in MATS.items() if r["name"].lower() == s.lower()), None)
    found = _materials(s)
    return m or (next(iter(found)) if len(found) == 1 else None)


def _link(e) -> dict:
    return {"from": _label(e["src"]), "to": _label(e["dst"]), "material": MATS[e["material"]]["name"],
            "share": f"{float(e['share']):.0%}", "status": "verified" if e["verified"] else "inferred",
            "evidence": e["evidence"]}


def _status(data: dict, links: list) -> dict:
    """Verified/inferred summary ahead of the link list, so the LLM cannot miss an inferred link."""
    inf = [e for e in links if not e["verified"]]
    data["verified_links"] = len(links) - len(inf)
    data["inferred_links"] = [f"{_label(e['src'])} -> {_label(e['dst'])}, {MATS[e['material']]['name']}, share "
                              f"{float(e['share']):.0%}: {e['evidence']}" for e in inf] or "none: every link is verified"
    return data


def _entities() -> list[tuple[dict, str]]:
    out = []
    for i, s in SUPPLIERS.items():
        out.append(({"type": "supplier", "id": i, "name": s["name"], "tier": int(s["tier"]), "city": s["city"],
                     "country": s["country"]}, f"{i} {s['name']} {s['city']} {s['country']} {COUNTRIES.get(s['country'], '')}"))
    for i, p in graph.PLANTS.items():
        out.append(({"type": "plant", "id": i, "name": p["name"], "country": p["country"]},
                    f"{i} {p['name']} {p['country']} {COUNTRIES.get(p['country'], '')}"))
    for i, m in MATS.items():
        out.append(({"type": "material", "id": i, "name": m["name"], "category": m["category"]}, f"{i} {m['name']}"))
    for i, p in PRODUCTS.items():
        out.append(({"type": "product", "id": i, "name": p["name"], "plant": _nm(p["plant"])}, f"{i} {p['name']}"))
    return [(e, h.lower()) for e, h in out]


ENTITIES = _entities()


def find_entity(text: str) -> dict:
    toks = [t for t in re.findall(r"[\w&]+", text.lower()) if t not in STOP]
    if not toks:
        return _err("text is empty")
    hits = [e for e, h in ENTITIES if all(t in h for t in toks)]
    if not hits:  # material words ("polyethylene", "PP")
        mats = _materials(text)
        hits = [e for e, _ in ENTITIES if e["id"] in mats]
    partial = [] if hits else [dict(e, match="partial: only some words match, may be a different company")
                               for e, h in ENTITIES if any(len(t) >= 4 and t in h for t in toks)]
    data = _put({"query": text}, "matches", hits or partial)
    if not hits and not partial:
        data["note"] = f"Nothing in our data matches '{text}'. Our data covers only our own (synthetic) supply network."
    facts = []
    for e in hits[:5]:
        if e["type"] == "supplier":
            facts.append(f"{e['name']} ({e['id']}) is a Tier-{e['tier']} supplier in {e['city']}, {e['country']}.")
        elif e["type"] == "plant":
            facts.append(f"{e['name']} ({e['id']}) is our plant in {e['country']}.")
        elif e["type"] == "product":
            facts.append(f"{e['name']} ({e['id']}) is made at {e['plant']}.")
    found = hits or partial
    names = ", ".join(f"{e['name']} ({e['id']}, {e['type']})" for e in found[:3]) + (f" +{len(found) - 3} more" if len(found) > 3 else "")
    return _res(data, f"find_entity('{text}'): " + (("partial: " if partial else "") + names if found else "no match"),
                facts, evidence=["data/suppliers.csv, plants.csv, materials.csv, products.csv"])


def downstream(supplier_id: str) -> dict:
    sid, err = _supplier(supplier_id)
    if err:
        return _err(err)
    g = graph.get_graph([sid])
    links = [e for e in g["edges"] if e["affected"] and e["share"] is not None]
    made = [e for e in g["edges"] if e["affected"] and e["share"] is None]  # plant -> product
    plants = sorted({e["dst"] for e in links if e["dst"] in PLANTS})
    data = {"supplier": _label(sid), "tier": int(SUPPLIERS[sid]["tier"]), "plants": [_label(p) for p in plants]}
    _put(data, "products", [{"product": _label(e["dst"]), "plant": _label(e["src"]),
                             "via_material": MATS[e["material"]]["name"]} for e in made])
    _status(data, links)
    _put(data, "links", [_link(e) for e in links])
    facts = [_link_fact(e) for e in links if e["verified"]]
    if plants:
        facts.append(f"Our plants that depend on {_nm(sid)}: {', '.join(_nm(p) for p in plants)}.")
    if made:
        facts.append(f"Products that depend on {_nm(sid)}: "
                     + ", ".join(f"{_label(e['dst'])} at {_nm(e['src'])}" for e in made) + ".")
    if not links:
        data["note"] = "Nothing in our network depends on this supplier (it may be an alternative supplier only)."
        facts.append(f"Nothing in our network depends on {_nm(sid)} ({sid}).")
    inferred = [_inferred_fact(e) for e in links if not e["verified"]]
    return _res(data, f"downstream({sid}): {len(links)} supply links ({len(inferred)} inferred), {len(plants)} plants, "
                      f"{len(made)} products", facts, inferred,
                evidence=[f"graph.get_graph(['{sid}'])", "data/supply_edges.csv"])


def _inputs(node, mat):
    """Same rule as sim.py: links feeding mat into node; a producer with no inbound mat is fed by its raw materials."""
    ins = INCOMING[node]
    return [e for e in ins if e["material"] == mat] or [e for e in ins if MATS[e["material"]]["category"] == "raw"]


def upstream(product_or_material_id: str) -> dict:
    x = product_or_material_id.strip()
    up, m = x.upper(), _material(x)
    if up in PRODUCTS:
        item, starts = up, [(PRODUCTS[up]["plant"], b) for b in BOM[up]]
    elif up in PLANTS:
        item, starts = up, [(up, b) for b in sorted({e["material"] for e in INCOMING[up]})]
    elif m:
        item = m
        starts = ([(e["dst"], m) for e in EDGES if e["material"] == m and e["dst"] in PLANTS]
                  or [(e["dst"], m) for e in EDGES if e["material"] == m])
    else:
        return _err(f"Unknown product_or_material_id '{x}'. Give a product id (e.g. PE100-110), a material id "
                    "(e.g. M_PE100) or a plant id (P_HAM); find_entity looks them up.")
    seen, links, stack = set(), {}, list(starts)
    while stack:
        k = stack.pop()
        if k in seen:
            continue
        seen.add(k)
        for e in _inputs(*k):
            links[(e["src"], e["dst"], e["material"])] = e
            stack.append((e["src"], e["material"]))
    rows = sorted(links.values(), key=lambda e: (int(SUPPLIERS[e["src"]]["tier"]), e["src"], e["dst"]))
    tiers = defaultdict(list)
    for e in rows:
        if e["src"] not in tiers[int(SUPPLIERS[e["src"]]["tier"])]:
            tiers[int(SUPPLIERS[e["src"]]["tier"])].append(e["src"])
    name = f"{_nm(item)} ({item})"
    data = {"item": name, "suppliers_by_tier": {f"tier_{t}": [_label(s) for s in v] for t, v in sorted(tiers.items())}}
    _status(data, rows)
    _put(data, "links", [_link(e) for e in rows])
    facts = [_link_fact(e) for e in rows if e["verified"]]
    facts += [f"Tier-{t} suppliers behind {_nm(item)}: {', '.join(_label(s) for s in v)}." for t, v in sorted(tiers.items())]
    inferred = [_inferred_fact(e) for e in rows if not e["verified"]]
    return _res(data, f"upstream({item}): {len(rows)} supply links, "
                      + ", ".join(f"tier {t}: {len(v)} suppliers" for t, v in sorted(tiers.items())),
                facts, inferred, evidence=["data/supply_edges.csv", "data/bom.csv", "sim.py input rule (raw materials feed producers)"])


@lru_cache(maxsize=1)
def _spof() -> dict:
    """(plant, material) -> [(supplier, all links verified)] for suppliers whose outage cuts 100% of that supply,
    from sim.simulate's affected_paths (share_lost summed per plant/material)."""
    pairs = defaultdict(list)
    for sid in SUPPLIERS:
        tot, ver = defaultdict(float), defaultdict(lambda: True)
        for p in _sim(sid, 1.0, False)["affected_paths"]:
            k = (p["plant"], p["material"])
            tot[k] += p["share_lost"]
            ver[k] = ver[k] and p["verified"]
        for k, s in tot.items():
            if s >= 0.999:
                pairs[k].append((sid, ver[k]))
    return dict(pairs)


def single_points_of_failure() -> dict:
    rows, facts = [], []
    for (pl, m), sups in sorted(_spof().items()):
        sups = sorted(sups, key=lambda x: (int(SUPPLIERS[x[0]]["tier"]), x[0]))
        prods = [_label(p) for p, r in PRODUCTS.items() if r["plant"] == pl and m in BOM[p]]
        links = "verified" if all(v for _, v in sups) else "includes inferred links"
        rows.append({"plant": _label(pl), "material": MATS[m]["name"], "dependency": "100%",
                     "single_path": [f"{_label(s)}, tier {SUPPLIERS[s]['tier']}" for s, _ in sups],
                     "links": links, "products": prods})
        facts.append(f"{_nm(pl)} {MATS[m]['name']}: losing {' or '.join(_label(s) for s, _ in sups)} stops 100% of "
                     f"its supply ({links}); products: {', '.join(prods) or 'none'}.")
    data = _put({"meaning": "plant/material pairs whose whole supply runs through one supplier path: losing any "
                            "supplier listed stops 100% of it"}, "single_points_of_failure", rows)
    if not rows:
        data["note"] = "No plant/material pair depends 100% on one supplier."
    mats = sorted({r["material"] for r in rows})
    return _res(data, f"single_points_of_failure(): {len(rows)} plant/material pairs ({', '.join(mats) or 'none'})",
                facts, evidence=["sim.simulate(<each supplier>, 1, mitigate=False): affected_paths share_lost per plant/material"])


def _recommend(sid: str, no: dict, mit: dict) -> str | None:
    """The dashboard's order recommendation (api.recommendation over api.alternatives): same text, same figures."""
    try:
        from backend import api  # lazy: api imports this module
        hit = {n["id"] for n in graph.get_graph([sid])["nodes"] if n["affected"]}
        mats = {p["material"] for p in no["affected_paths"]} or events.OUT_MATS[sid]
        return api.recommendation(no, mit, api.alternatives(sid, mats, hit))
    except Exception:
        return None


def simulate(supplier_id: str, weeks: float | None = None) -> dict:
    sid, err = _supplier(supplier_id)
    if err:
        return _err(err)
    stated = weeks is not None
    w = float(weeks) if stated else DEFAULT_WEEKS
    if not 0 < w <= MAX_WEEKS:
        return _err(f"weeks must be > 0 and <= {MAX_WEEKS:g}, got {weeks}")
    f = scenario_facts(sid, w)
    no, mit = _sim(sid, w, False), _sim(sid, w, True)
    data = {"scenario": f"{_label(sid)} delivers nothing for {w:g} weeks", "weeks": w}
    if not stated:
        data["note"] = f"No outage length given: {DEFAULT_WEEKS:g} weeks assumed."
    rec = None
    if not no["affected_paths"]:
        data["result"] = "no effect on our plants"
    else:
        days = lambda d: {_pair(k): v for k, v in sorted(d.items(), key=lambda kv: kv[1])}  # noqa: E731
        rec = _recommend(sid, no, mit)
        data |= {
            "stock_coverage_days": days(no["inventory_coverage_days"]),
            "first_safety_stock_breach_day": days(no["first_safety_stock_breach_day"]),
            "first_shortage_day_without_mitigation": days(no["first_shortage_day"]),
            "first_shortage_day_with_mitigation": days(mit["first_shortage_day"]) or "no shortage",
            "without_mitigation": {"lost_pipe_m": no["total_lost_meters"], "lost_margin_eur": no["total_lost_margin_eur"],
                                   "lost_revenue_eur": no["total_lost_revenue_eur"]},
            "with_mitigation": {"lost_pipe_m": mit["total_lost_meters"], "lost_margin_eur": mit["total_lost_margin_eur"],
                                "extra_purchase_cost_eur": mit["mitigation_extra_cost_eur"]},
            "mitigation_orders_t": {f"{MATS[k.split('<-')[0]]['name']} from {_label(k.split('<-')[1])}": v
                                    for k, v in sorted(mit["mitigation_volumes_t"].items()) if v > 0},
            "most_affected_products": [{"product": _label(p["product"]), "plant": _nm(p["plant"]),
                                        "lost_pipe_m": p["lost_meters"], "lost_margin_eur": p["lost_margin_eur"]}
                                       for p in no["affected_products"][:3]],
            "inferred_links_used": f["inferred"],
            "recommendation": rec,
        }
    short = no["first_shortage_day"]
    summary = (f"simulate({sid}, {w:g} weeks): " + ("no effect on our plants" if not no["affected_paths"] else
               (f"first shortage day {min(short.values())}" if short else "no shortage")
               + f", lost margin €{no['total_lost_margin_eur']:,} without / €{mit['total_lost_margin_eur']:,} with mitigation"))
    facts = f["facts"] + ([f"Order recommendation (dashboard rule, no LLM): {rec}"] if rec else [])
    assumptions = f["assumptions"] + ([] if stated else [f"Outage duration not given: {DEFAULT_WEEKS:g} weeks assumed."])
    return _res(data, summary, facts, f["inferred"], assumptions,
                f["evidence"] + (["api.recommendation(...) over api.alternatives(...)"] if rec else []),
                scenario={"supplier_id": sid, "weeks": w})


def alternatives(material_id: str, disrupted_supplier_id: str | None = None) -> dict:
    m = _material(material_id)
    if not m:
        return _err(f"Unknown material_id '{material_id}'. Material ids: {', '.join(MATS)}.")
    d = None
    if disrupted_supplier_id:
        d, err = _supplier(disrupted_supplier_id)
        if err:
            return _err(err)
    from backend import api  # lazy: api imports this module

    hit = {n["id"] for n in graph.get_graph([d])["nodes"] if n["affected"]} if d else set()
    rows = api.alternatives(d or "", {m}, hit)
    ref = sim.BASE_PRICE.get(m)
    name = MATS[m]["name"]
    items, facts = [], []
    for r in rows:
        it = {"rank": r["rank"], "supplier": _label(r["supplier_id"]), "ready_in_days": r["ready_in_days"],
              "lead_days": r["lead_days"], "qualification_days": r["qualification_days"], "price_eur_t": r["price_eur_t"],
              "spare_t_per_month": r["spare_t_per_month"], "upstream_risk": r["upstream_risk"]}
        diff = r["price_eur_t"] - ref if ref else None
        if ref:
            it["price_vs_reference_eur_t"] = f"{diff:+g}"
        items.append(it)
        facts.append(f"Alternative {r['rank']} for {name}: {_label(r['supplier_id'])}, ready in {r['ready_in_days']} days "
                     f"({r['lead_days']} days lead + {r['qualification_days']} days qualification), €{r['price_eur_t']:,.0f}/t"
                     + (f" ({diff:+,.0f} €/t vs reference €{ref:,}/t)" if ref else "")
                     + f", spare {r['spare_t_per_month']:g} t/month"
                     + (", upstream risk: itself fed by the disrupted supplier" if r["upstream_risk"] else "") + ".")
    data = _put({"material": f"{name} ({m})", "reference_price_eur_t": ref,
                 "disrupted_supplier": _label(d) if d else None}, "alternatives", items)
    if not rows:
        data["note"] = f"No alternative supplier for {name} in our data (alternatives.csv)."
        facts.append(f"No alternative supplier for {name} in our data.")
    assumptions = ["Ready in = lead time + qualification time when the material needs qualification (dashboard rule)."]
    if ref:
        assumptions.append("Reference price = the price sim.py assumes for current supply (synthetic).")
    first = f", fastest {_label(rows[0]['supplier_id'])} in {rows[0]['ready_in_days']} days" if rows else ""
    return _res(data, f"alternatives({m}{', ' + d if d else ''}): {len(rows)} suppliers{first}", facts, (), assumptions,
                ["data/alternatives.csv", f"api.alternatives('{d or ''}', {{'{m}'}}, ...)"])


def _site_weather(lat, lon) -> tuple[str, list]:
    source, items = weather.alerts(lat, lon)  # = weather.get_risk, keeping the source when there is no alert
    return source, [dict(a, source=source) for a in items] + weather.demo_alerts(lat, lon)


def signals(site_or_material: str | None = None, check_weather: bool = True) -> dict:
    x = (site_or_material or "").strip()
    m = _material(x) if x else None
    if not x:
        sites, mats, what = list(PLANTS), None, "our plants, all materials"
    elif x.upper() in PLANTS:
        sites, mats, what = [x.upper()], {e["material"] for e in INCOMING[x.upper()]}, _label(x.upper())
    elif m:
        sites = (sorted({e["dst"] for e in EDGES if e["material"] == m and e["dst"] in PLANTS})  # our plants first
                 + sorted({e["src"] for e in EDGES if e["material"] == m}, key=lambda s: (SUPPLIERS[s]["tier"], s)))
        mats, what = {m}, MATS[m]["name"]
    else:
        sid, err = _supplier(x)
        if err:
            return _err(f"Unknown site_or_material '{x}'. Give a supplier id (S11), a plant id (P_HAM) or a material id "
                        "(M_PE100), or nothing for our plants.")
        sites, mats, what = [sid], set(events.OUT_MATS[sid]), _label(sid)
    data, facts = {"for": what}, []
    rows = [p for p in prices.price_alerts() if mats is None or p["material"] in mats]
    series = prices.load()
    span = {m: f"from {s[0][0]} to {s[-1][0]} (past weeks)" for m, s in series.items()}
    data["prices"] = [{"material": MATS[p["material"]]["name"], "latest_price_eur_t": p["price_eur_t"],
                       "change_pct": f"{p['change_pct']:+g}%", "window": span[p["material"]],
                       "alert": p["alert"] or f"none (under {prices.ALERT_PCT:g}%)",
                       "source": "illustrative synthetic series, not market data"} for p in rows]
    if not rows:
        data["price_note"] = ("No price series for this. Illustrative series exist for: "
                              + ", ".join(MATS[k]["name"] for k in series) + ".")
    for p in rows:
        facts.append(f"{MATS[p['material']]['name']} price: €{p['price_eur_t']:,.0f}/t, {p['change_pct']:+g}% "
                     f"{span[p['material']].replace(' (past weeks)', '')}" + (" (price alert)" if p["alert"] else ", no alert")
                     + "; illustrative series, not market data.")
    n_weather = 0
    if check_weather:
        sites = sites[:MAX_SITES]
        futs = [(s, _POOL.submit(_site_weather, *SITES[s])) for s in sites]
        deadline = time.monotonic() + WEATHER_BUDGET_S
        alerts, calm, offline = [], [], []
        for s, fut in futs:
            try:
                source, items = fut.result(timeout=max(0.0, deadline - time.monotonic()))
            except Exception:
                source, items = "offline", []
            if items:
                alerts += [{"site": _label(s), "alert": a["alert"], "source": a["source"]} for a in items]
                facts += [f"Weather at {_label(s)}: {a['alert']} (source: {a['source']})." for a in items]
            (calm if source == "open-meteo" and not items else offline if not items else []).append(_label(s))
        n_weather = len(alerts)
        data |= {"weather_alerts": alerts, "weather_no_alert": calm, "weather_unavailable_offline": offline,
                 "weather_thresholds": f"7-day forecast: rain >= {weather.HEAVY_RAIN_MM_PER_DAY:g} mm/day, gusts >= "
                                       f"{weather.STRONG_WIND_GUST_KMH:g} km/h, heat >= {weather.EXTREME_HEAT_C:g} °C"}
        if calm:
            facts.append(f"No weather alert in the 7-day forecast (Open-Meteo) at: {', '.join(calm)}.")
        if offline:
            facts.append(f"Weather forecast unavailable (offline) for: {', '.join(offline)}.")
    n_price = sum(1 for p in rows if p["alert"])
    summary = (f"signals({x or 'plants'}): {n_price} price alert(s)"
               + (f", {n_weather} weather alert(s) at {len(sites)} site(s)" if check_weather else ""))
    return _res(data, summary, facts, (), [], ["data/prices.csv (illustrative)"]
                + (["weather.get_risk (Open-Meteo)"] if check_weather else []))


S = {"type": "string"}
TOOLS = {  # name -> (function, description, JSON-schema properties, required)
    "find_entity": (find_entity, "Find suppliers, plants, materials and products by name, city, country or id. "
                                 "Use it to map any name in the question to an id; never guess ids.",
                    {"text": dict(S, description="name, city, country or id, e.g. 'Antwerp' or 'Polyvest'")}, ["text"]),
    "downstream": (downstream, "Everything that depends on a supplier through all tiers: supply links (verified or "
                               "inferred, with share), our plants and pipe products.",
                   {"supplier_id": dict(S, description="supplier id, e.g. S11")}, ["supplier_id"]),
    "upstream": (upstream, "All Tier-1/2/3 suppliers behind a product, material or plant, with every supply link "
                           "(verified or inferred, with share), grouped by tier.",
                 {"product_or_material_id": dict(S, description="product id (PE100-110), material id (M_PE100) or plant id (P_HAM)")},
                 ["product_or_material_id"]),
    "single_points_of_failure": (single_points_of_failure, "Plant/material pairs whose whole supply (100%) is lost if "
                                                           "one single supplier fails, with the products made from them.",
                                 {}, []),
    "simulate": (simulate, "Outage simulation (sim.py, same figures as the dashboard): stock coverage, first shortage "
                           "day, lost pipe metres, margin and revenue, with and without mitigation, extra purchase cost, "
                           "mitigation orders and the dashboard's order recommendation (who to order from).",
                 {"supplier_id": dict(S, description="supplier id, e.g. S11"),
                  "weeks": {"type": "number", "description": "outage length in weeks, 0 < weeks <= 52; leave out if "
                                                             "the question gives none (4 assumed)"}}, ["supplier_id"]),
    "alternatives": (alternatives, "Ranked alternative suppliers for a material: ready_in_days (lead + qualification), "
                                   "price vs reference price, spare capacity, upstream risk.",
                     {"material_id": dict(S, description="material id, e.g. M_PE100"),
                      "disrupted_supplier_id": dict(S, description="optional: the disrupted supplier, to flag upstream risk")},
                     ["material_id"]),
    "signals": (signals, "External signals: weather alerts (Open-Meteo forecast, or an illustrative demo alert) and "
                         "raw-material price alerts (illustrative series), each with its source label.",
                {"site_or_material": dict(S, description="optional: supplier id, plant id or material id; "
                                                         "leave out for our plants and all materials")}, []),
}
TOOL_SCHEMAS = [{"type": "function", "function": {"name": n, "description": d, "parameters": {
    "type": "object", "properties": p, "required": r, "additionalProperties": False}}} for n, (_, d, p, r) in TOOLS.items()]


def run_tool(name: str, raw_args) -> tuple[dict, dict]:
    """Validate the arguments and run one tool -> (args, result). Never raises: errors go back to the LLM."""
    if name not in TOOLS:
        return {}, _err(f"Unknown tool '{name}'. Tools: {', '.join(TOOLS)}.")
    fn, _, props, req = TOOLS[name]
    try:
        args = json.loads(raw_args or "{}") if isinstance(raw_args, str) else dict(raw_args or {})
    except (ValueError, TypeError):
        return {}, _err("The arguments are not valid JSON.")
    if not isinstance(args, dict):
        return {}, _err("The arguments must be a JSON object.")
    args = {k: v for k, v in args.items() if v is not None}
    if set(args) - set(props):
        return args, _err(f"Unknown argument(s) {sorted(set(args) - set(props))}; {name} takes {sorted(props) or 'none'}.")
    for k in req:
        if args.get(k) in (None, ""):
            return args, _err(f"Missing argument '{k}'.")
    for k, v in args.items():
        t = props[k]["type"]
        if (t == "string" and not isinstance(v, str)) or (t == "number" and (isinstance(v, bool) or not isinstance(v, (int, float)))):
            return args, _err(f"Argument '{k}' must be a {t}.")
    try:
        return args, fn(**args)
    except Exception as e:  # a bug in a wrapper must not end the conversation
        return args, _err(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------------------------------------------
# Agent loop

AGENT_MAX_CALLS = 6
AGENT_BUDGET_S = 20.0
MIN_CALL_S = 2.0  # do not start an LLM call with less time left than this
MAX_FACTS = 30
_CATALOG = "\n".join([
    "Plants: " + "; ".join(f"{i} {n}" for i, n in PLANTS.items()) + ".",
    "Pipe products: " + "; ".join(f"{i} {p['name']} at {PLANTS[p['plant']]}" for i, p in PRODUCTS.items()) + ".",
    "Materials: " + "; ".join(f"{i} {m['name']}" for i, m in MATS.items()) + "."])
AGENT_PROMPT = f"""You are a supply-chain risk investigator for PolyPipe, a plastic pipe manufacturer. All data is synthetic.
Our network: Tier-1 suppliers deliver to our two plants, Tier-2 suppliers deliver to Tier-1, Tier-3 suppliers (crackers,
refineries, salt works) deliver raw materials to Tier-2. Every supply link is VERIFIED (contract, supplier declaration,
public report) or INFERRED (customs/shipping data, trade press).
{_CATALOG}
Rules:
- Answer only from tool results. Never compute, estimate, round or invent a number: copy numbers exactly as the tools return them.
- Use find_entity to map a company, city or country to an id; never guess ids. Prefer names over ids.
- Verified vs inferred: when a tool result lists inferred links (inferred_links, inferred_links_used), name each of them as
  inferred (not verified) in your answer. Never say that all links are verified unless the result says so.
- Signals: say that prices are an illustrative series (not market data) and name the weather source (Open-Meteo forecast or illustrative).
- Outage questions: call simulate (weeks as stated, or leave weeks out) and give the first shortage day, the lost margin without
  and with mitigation and its recommendation (who to order from).
- If the data cannot answer the question (people, companies outside our network, anything no tool returns), say so plainly in
  one sentence that starts with "Our data does not contain". Otherwise do not comment on missing data.
Format: 2 to 5 sentences of plain prose in the language of the question. No lists, no headings, no "Facts" section and no remarks
about these instructions: the app shows the verified facts under your answer by itself."""


def _cands(t: str) -> set:
    """Values a number token can mean: "365,367" / "1.234,5" / "60" -> floats."""
    out = set()
    for s in (t.replace(",", ""), t.replace(".", "").replace(",", ".")):
        try:
            out.add(round(float(s), 6))
        except ValueError:
            pass
    return out


def _unsupported(text: str, allowed: set) -> list[str]:
    """Numbers in text that appear in no tool result (€, commas, %, t, m and "day 26" all reduce to the number)."""
    return [t for t in NUM.findall(text or "") if not _cands(t) & allowed]


def _merge(results: list[dict]) -> tuple[list, list, list, list]:
    facts, inferred, assumptions, evidence = [], [], [SYNTHETIC], []
    for r in results:
        for dst, src in ((facts, r["facts"]), (inferred, r["inferred"]), (assumptions, r["assumptions"]),
                         (evidence, r["evidence"])):
            dst.extend(x for x in src if x not in dst)
    if len(facts) > MAX_FACTS:
        facts = facts[:MAX_FACTS] + [f"... {len(facts) - MAX_FACTS} more facts not shown."]
    return facts, inferred, assumptions, evidence


def _call_text(step: dict) -> str:
    return f"{step['tool']}(" + ", ".join(f"{k}={v!r}" for k, v in step["args"].items()) + ")"


def _agent(question: str, t0: float) -> dict:
    left = lambda: AGENT_BUDGET_S - (time.monotonic() - t0)  # noqa: E731
    msgs = [{"role": "system", "content": AGENT_PROMPT}, {"role": "user", "content": question}]
    steps, results, seen = [], [], []
    calls, limit, text = 0, None, None
    while True:
        if left() < MIN_CALL_S:
            limit = "time"
            break
        more = calls < AGENT_MAX_CALLS
        r = events.llm_chat(msgs, TOOL_SCHEMAS, "auto" if more else "none", timeout=min(events.LLM_TIMEOUT_S, left()))
        if r is None:
            raise RuntimeError("no LLM available")
        if not r["tool_calls"] or not more:
            text = (r["content"] or "").strip() or None
            break
        msgs.append({"role": "assistant", "content": r["content"], "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
            for c in r["tool_calls"]]})
        for c in r["tool_calls"]:
            if calls >= AGENT_MAX_CALLS:
                out = {"error": f"Tool-call limit ({AGENT_MAX_CALLS}) reached: not run."}
            else:
                calls += 1
                args, res = run_tool(c["name"], c["arguments"])
                steps.append({"tool": c["name"], "args": args, "summary": res["summary"]})
                results.append(res)
                out = res["data"]
            content = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
            seen.append(content)
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": content})
        if calls >= AGENT_MAX_CALLS:
            limit = "calls"
            msgs.append({"role": "system", "content": f"You have used all {AGENT_MAX_CALLS} tool calls. Answer now from "
                                                      "the tool results you have and say in one sentence what is missing."})
    # Guards: every number must appear in this conversation's tool results (else one retry, then facts only), and
    # inferred links in the results must be named as such (else the same retry, then a deterministic sentence).
    facts, inferred, assumptions, evidence = _merge(results)
    allowed = set().union(*(_cands(t) for s in seen for t in NUM.findall(s)))
    links = [x.split(": ")[0] for x in inferred]  # "A -> B (PE100 granulate, share 40%)"
    missing = lambda t: bool(t and links and not INFERRED_WORDS.search(t))  # noqa: E731
    first, bad = text, _unsupported(text, allowed)
    rejected = list(bad)
    if text and (bad or missing(text)) and left() >= MIN_CALL_S:
        notes = ([f"These numbers are not in the tool results: {', '.join(bad)}. Copy numbers exactly from the tool "
                  "results or leave them out."] if bad else [])
        notes += [f"Name these inferred (not verified) links: {'; '.join(links[:4])}."] if missing(text) else []
        msgs += [{"role": "assistant", "content": text}, {"role": "user", "content": "Rewrite your answer. " + " ".join(notes)}]
        try:
            r = events.llm_chat(msgs, TOOL_SCHEMAS, "none", timeout=min(events.LLM_TIMEOUT_S, left()))
            text = ((r or {}).get("content") or "").strip() or None
        except Exception:
            text = None
        bad = _unsupported(text, allowed)
        rejected += [b for b in bad if b not in rejected]
        if (not text or bad) and first and not _unsupported(first, allowed):  # the retry broke a good answer
            text, bad = first, []
    ok = bool(text) and not bad
    if ok and missing(text):
        text += " Inferred, not verified: " + "; ".join(links) + "."
    if ok:
        assumptions.append(f"Answer text written by an AI agent ({events.LLM_MODEL}) from {calls} read-only tool "
                           "calls; every number in it appears in the tool results.")
        lead = text
    elif limit == "time":
        lead = (f"The agent stopped at its {AGENT_BUDGET_S:g}-second limit after {calls} tool calls, so a written "
                "answer is missing; the facts it found are below.")
    elif rejected:
        lead = ("The agent's written answer was withheld because it contained a number not found in the data; "
                "the facts it found are below.")  # the rejected number itself is never shown
    else:
        lead = "The agent gave no written answer; the facts it found are below."
    if limit == "calls":
        assumptions.append(f"The agent used its maximum of {AGENT_MAX_CALLS} tool calls.")
    scenario = next((r["scenario"] for r in reversed(results) if r.get("scenario")), None)
    body = _render(lead, {"facts": facts, "inferred": inferred, "assumptions": assumptions},
                   none="- None in the data the agent looked at.") if facts or inferred else lead
    return {"answer": body, "evidence": [_call_text(s) for s in steps] + evidence, "verified_facts": facts,
            "inferred_dependencies": inferred, "assumptions": assumptions, "scenario": scenario, "steps": steps}


# ---------------------------------------------------------------------------------------------------------------
# Rules mode (no key, or the agent failed)

def _tool_answer(lead: str, results: list[dict]) -> dict:
    facts, inferred, assumptions, evidence = _merge(results)
    return {"answer": _render(lead, {"facts": facts, "inferred": inferred, "assumptions": assumptions},
                              none="- None found."),
            "evidence": evidence, "verified_facts": facts, "inferred_dependencies": inferred,
            "assumptions": assumptions, "scenario": None}


def _plain(text: str, evidence=()) -> dict:
    return {"answer": text, "evidence": list(evidence), "verified_facts": [], "inferred_dependencies": [],
            "assumptions": [], "scenario": None}


def _rules(question: str, llm: bool = True) -> dict:
    q = question
    sc = parse(q, llm)
    if sc and sc["intent"]:
        f = scenario_facts(sc["supplier_id"], sc["weeks"])
        f["assumptions"].insert(0, f"Supplier {SUPPLIERS[sc['supplier_id']]['name']} chosen because: {sc['how']}.")
        if not sc["weeks_stated"]:
            f["assumptions"].insert(1, f"Outage duration not given: {DEFAULT_WEEKS:g} weeks assumed.")
        return {"answer": _render(_summary(q, f) if llm else None, f), "evidence": f["evidence"],
                "verified_facts": f["facts"], "inferred_dependencies": f["inferred"], "assumptions": f["assumptions"],
                "scenario": {"supplier_id": sc["supplier_id"], "weeks": sc["weeks"]}}
    mats = sorted(_materials(q) or (events.OUT_MATS[sc["supplier_id"]] if sc else set()))
    if mats and ALT_Q.search(q):
        d = sc["supplier_id"] if sc else None
        names = ", ".join(MATS[m]["name"] for m in mats)
        return _tool_answer(f"Alternative suppliers for {names}, fastest first (alternatives.csv):",
                            [alternatives(m, d) for m in mats])
    if mats and PRICE_Q.search(q):
        w = bool(WEATHER_Q.search(q))
        return _tool_answer(f"{'Weather and price' if w else 'Price'} signals for {', '.join(MATS[m]['name'] for m in mats)}:",
                            [signals(m, check_weather=w) for m in mats])
    if sc:  # a supplier named without a disruption: its profile, no scenario
        sid, s = sc["supplier_id"], SUPPLIERS[sc["supplier_id"]]
        lead = f"{s['name']} ({sid}) is a Tier-{s['tier']} supplier in {s['city']}, {s['country']}."
        if sc["how"] != "named in the question":
            lead += f" It is the supplier meant here because it has the {sc['how']}."
        lead += (" No outage was simulated because the question names no disruption (ask e.g. "
                 f"'What if {s['name']} cannot deliver for 4 weeks?').")
        return _tool_answer(lead, [downstream(sid)])
    return _plain(UNKNOWN)


def answer(question: str) -> dict:
    """Agent with OPENAI_API_KEY, rules otherwise or on any agent error. Never raises."""
    t0 = time.monotonic()
    q = (question or "").strip()
    agent = bool(os.getenv("OPENAI_API_KEY"))
    steps, method = [], "agent" if agent else "rules"
    if out_of_scope(q):
        out = _plain(OUT_OF_SCOPE, ["out-of-scope guard: the question asks about people or company management"])
    elif agent:
        try:
            out = _agent(q, t0)
            steps = out.pop("steps")
        except Exception as e:  # no network, quota, bad response: answer with the rules
            out, method = _rules(q, llm=False), "rules"
            out["assumptions"] = out["assumptions"] + [f"The AI agent was unavailable ({type(e).__name__}); "
                                                       "answered by the rule-based chat."]
    else:
        out = _rules(q)
    return out | {"steps": steps, "method": method, "duration_s": round(time.monotonic() - t0, 2)}
