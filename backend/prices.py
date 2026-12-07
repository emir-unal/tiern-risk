"""Raw-material price alerts from data/prices.csv. Owner: A.
The series is ILLUSTRATIVE (synthetic, not market data): 12 weekly prices for ethylene, PE100 granulate and PP copolymer granulate.
price_alerts() -> [{"material", "price_eur_t", "change_pct", "alert"}]: change from the first to the last week;
"alert" is a message if |change| > 15%, else "" (falsy).
"""
import csv
from datetime import date
import os
from collections import defaultdict

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
ALERT_PCT = 15.0  # flag moves above this over the series window
SOURCE = "illustrative synthetic series (not market data)"
with open(os.path.join(D, "materials.csv")) as f:
    NAMES = {r["id"]: r["name"] for r in csv.DictReader(f)}


def load() -> dict:
    """material id -> [(week_start, price_eur_t)] in date order."""
    series = defaultdict(list)
    with open(os.path.join(D, "prices.csv")) as f:
        for r in csv.DictReader(f):
            series[r["material"]].append((r["week_start"], float(r["price_eur_t"])))
    return {m: sorted(v) for m, v in series.items()}


def price_alerts() -> list[dict]:
    out = []
    for m, s in load().items():
        first, last = s[0][1], s[-1][1]
        pct = round((last - first) / first * 100, 1)
        weeks = (date.fromisoformat(s[-1][0]) - date.fromisoformat(s[0][0])).days // 7
        msg = f"{NAMES.get(m, m)} {pct:+g}% in {weeks} weeks (illustrative)" if abs(pct) > ALERT_PCT else ""
        out.append({"material": m, "price_eur_t": last, "change_pct": pct, "alert": msg})
    return sorted(out, key=lambda r: -abs(r["change_pct"]))
