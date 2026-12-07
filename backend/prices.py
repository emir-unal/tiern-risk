"""Raw-material price alerts from data/prices.csv. Owner: A.
The series is ILLUSTRATIVE (synthetic, not market data): 12 weekly prices for ethylene and PE100 granulate.
price_alerts() -> [{"material", "change_pct", "alert"}]: change from the first to the last week, alert if |change| > 15%.
"""
import csv
import os
from collections import defaultdict

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
ALERT_PCT = 15.0  # flag moves above this over the series window
SOURCE = "illustrative synthetic series (not market data)"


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
        out.append({"material": m, "change_pct": pct, "alert": abs(pct) > ALERT_PCT})
    return sorted(out, key=lambda r: -abs(r["change_pct"]))
