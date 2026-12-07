"""Disruption impact simulation core (pure Python, no deps).
Usage: python3 sim.py S11 4          # supplier id, outage weeks
       python3 sim.py S11 4 --no-mitigation
Import: from sim import simulate
"""
import csv, os, sys, json
from collections import defaultdict
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
def rd(n): return list(csv.DictReader(open(os.path.join(D, n))))
BASE_PRICE = {"M_PE100":1200,"M_PP":1100,"M_PVC":850,"M_MB":2000}  # EUR/t reference (synthetic)

def load():
    S = {r["id"]: r for r in rd("suppliers.csv")}
    E = [dict(r, share=float(r["share"]), lead_days=int(r["lead_days"]), verified=int(r["verified"])) for r in rd("supply_edges.csv")]
    inv = {(r["plant"], r["material"]): r for r in rd("inventory.csv")}
    prods = rd("products.csv"); bom = rd("bom.csv"); alts = rd("alternatives.csv")
    mats = {r["id"]: r for r in rd("materials.csv")}
    return S, E, inv, prods, bom, alts, mats

def simulate(disrupted, weeks, mitigate=True, data=None, extra_days=60):
    S, E, inv, prods, bom, alts, mats = data or load()
    disrupted = set(disrupted if not isinstance(disrupted, str) else [disrupted])
    incoming = defaultdict(list)
    for e in E: incoming[e["dst"]].append(e)

    memo = {}
    def avail(node, mat):
        """returns (availability 0..1, onset_days_until_effect_reaches_node_output)"""
        k = (node, mat)
        if k in memo: return memo[k]
        if node in disrupted: memo[k] = (0.0, 0); return memo[k]
        ins = [e for e in incoming[node] if e["material"] == mat] or incoming[node]
        a, on = 1.0, 10**9
        for e in ins:
            ua, uon = avail(e["src"], e["material"])
            loss = e["share"] * (1 - ua)
            if loss > 1e-9:
                a -= loss
                on = min(on, uon + e["lead_days"] + int(S[e["src"]]["buffer_days"]) if e["src"] not in disrupted else e["lead_days"] + int(S[e["src"]]["buffer_days"]))
        memo[k] = (max(a, 0.0), on if on < 10**9 else 0)
        return memo[k]

    # loss pieces per (plant, material): (share_lost, onset_day, edge description)
    pieces = defaultdict(list); paths = []
    for e in E:
        if not e["dst"].startswith("P_"): continue
        ua, uon = avail(e["src"], e["material"])
        loss = e["share"] * (1 - ua)
        if loss > 1e-9:
            onset = e["lead_days"] + int(S[e["src"]]["buffer_days"]) + (0 if e["src"] in disrupted else uon)
            pieces[(e["dst"], e["material"])].append((loss, onset))
            paths.append({"plant": e["dst"], "material": e["material"], "via": e["src"], "share_lost": round(loss, 3), "onset_day": onset})

    # alternatives capacity pool per material
    cand = defaultdict(list)
    for a in alts:
        if a["supplier"] in disrupted: continue
        start = int(a["lead_days"]) + (int(a["qualification_days"]) if mats[a["material"]]["qualification_required"] == "1" else 0)
        cand[a["material"]].append((start, float(a["spare_t_per_month"]) / 30, float(a["price_eur_t"]), a["supplier"]))

    horizon = int(weeks * 7) + extra_days
    stock = {k: float(v["stock_t"]) for k, v in inv.items()}
    cons = {k: float(v["consumption_t_per_day"]) for k, v in inv.items()}
    safety = {k: float(v["safety_stock_t"]) for k, v in inv.items()}
    unmet_frac = defaultdict(lambda: [0.0] * (horizon + 1))
    first_short = {}; first_breach = {}; extra_cost = 0.0; mit_t = defaultdict(float)
    for day in range(horizon + 1):
        # lost inflow & mitigation pool for each material
        lost = {}
        for (pt, m), ps in pieces.items():
            s = sum(l for l, on in ps if on <= day <= on + weeks * 7)
            lost[(pt, m)] = s * cons[(pt, m)]
        for m in set(m for _, m in lost):
            tot = sum(v for (pt, mm), v in lost.items() if mm == m)
            cap = 0.0; cost = 0.0
            if mitigate:
                for start, perday, price, sid in sorted(cand[m], key=lambda x: x[2]):
                    if day >= start and cap < tot:
                        use = min(perday, tot - cap); cap += use; cost += use * (price - BASE_PRICE.get(m, price)); mit_t[(m, sid)] += use
            ratio = min(1.0, cap / tot) if tot > 0 else 0
            extra_cost += cost
            for (pt, mm) in list(lost):
                if mm == m: lost[(pt, mm)] *= (1 - ratio)
        for k in stock:
            need = cons[k]; stock[k] += -lost.get(k, 0.0)  # inflow shortfall vs. consumption
            if stock[k] < safety[k] and k not in first_breach and lost.get(k, 0) > 0: first_breach[k] = day
            if stock[k] < 0:
                unmet_frac[k][day] = min(1.0, -stock[k] / need) if need else 0; stock[k] = 0
                first_short.setdefault(k, day)
    # production impact
    plant_frac = {pt: [1.0] * (horizon + 1) for pt in {p["plant"] for p in prods}}
    for (pt, m), arr in unmet_frac.items():
        for d in range(horizon + 1): plant_frac[pt][d] = min(plant_frac[pt][d], 1 - arr[d])
    # a product is only limited by materials it uses
    bomp = defaultdict(list)
    for b in bom: bomp[b["product"]].append(b["material"])
    prod_out = []; tot_m = tot_margin = tot_rev = 0
    for p in prods:
        lost_m = 0.0
        for d in range(horizon + 1):
            frac = min([1 - unmet_frac[(p["plant"], m)][d] for m in bomp[p["id"]] if (p["plant"], m) in unmet_frac] or [1.0])
            lost_m += float(p["meters_per_week"]) / 7 * (1 - frac)
        if lost_m > 0.5:
            prod_out.append({"product": p["id"], "plant": p["plant"], "lost_meters": round(lost_m), "lost_margin_eur": round(lost_m * float(p["margin_eur_m"])), "lost_revenue_eur": round(lost_m * float(p["price_eur_m"]))})
            tot_m += lost_m; tot_margin += lost_m * float(p["margin_eur_m"]); tot_rev += lost_m * float(p["price_eur_m"])
    coverage = {f"{k[0]}/{k[1]}": round(stock0 / cons[k], 1) for k, stock0 in ((k, float(v["stock_t"])) for k, v in inv.items()) if k[1] in {m for _, m in pieces}}
    return {
        "disrupted": sorted(disrupted), "weeks": weeks, "mitigation": mitigate,
        "affected_paths": sorted(paths, key=lambda x: -x["share_lost"]),
        "inventory_coverage_days": coverage,
        "first_shortage_day": {f"{k[0]}/{k[1]}": v for k, v in first_short.items()},
        "first_safety_stock_breach_day": {f"{k[0]}/{k[1]}": v for k, v in first_breach.items()},
        "affected_products": sorted(prod_out, key=lambda x: -x["lost_margin_eur"]),
        "total_lost_meters": round(tot_m), "total_lost_margin_eur": round(tot_margin), "total_lost_revenue_eur": round(tot_rev),
        "mitigation_extra_cost_eur": round(extra_cost) if mitigate else 0,
        "mitigation_volumes_t": {f"{m}<-{s}": round(v) for (m, s), v in mit_t.items()},
    }

if __name__ == "__main__":
    sid = sys.argv[1]; wk = float(sys.argv[2]); mit = "--no-mitigation" not in sys.argv
    print(json.dumps(simulate(sid, wk, mit), indent=1))
