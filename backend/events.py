"""News text -> structured event. Owner: A.
M0 mock: no LLM. Matches a known supplier name + a disruption keyword (A keeps this as the offline fallback).
"""
import csv
import os
import re
from collections import defaultdict

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
with open(os.path.join(D, "suppliers.csv")) as f:
    SUPPLIERS = list(csv.DictReader(f))
with open(os.path.join(D, "supply_edges.csv")) as f:
    OUT_MATS = defaultdict(set)
    for r in csv.DictReader(f):
        OUT_MATS[r["src"]].add(r["material"])

DISRUPTION = re.compile(r"\b(halt\w*|shut\w*|fire|explosion|outage|force majeure|fault|stoppage|closure|insolven\w*)\b", re.I)
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10, "twelve": 12}
WEEKS = re.compile(r"\b(\d+(?:\.\d+)?|" + "|".join(WORDS) + r")\s+weeks?\b", re.I)
DEFAULT_WEEKS = 4.0


def extract_event(text: str) -> dict:
    low = text.lower()
    sup = next((s for s in SUPPLIERS if s["name"].lower() in low), None)
    kw = DISRUPTION.search(text)
    relevant = bool(sup and kw)
    m = WEEKS.search(text)
    weeks = float(WORDS.get(m.group(1).lower(), m.group(1))) if m else DEFAULT_WEEKS
    if relevant:
        why = f"Mock (no LLM): known supplier '{sup['name']}' and disruption keyword '{kw.group(0)}' found"
        why += f"; outage {weeks:g} weeks" + ("" if m else " (default, not stated in text)")
    elif sup:
        why = f"Mock (no LLM): supplier '{sup['name']}' mentioned, but no production disruption"
    else:
        why = "Mock (no LLM): no supplier from our network is named in the text"
    return {
        "relevant": relevant,
        "company_id": sup["id"] if relevant else None,
        "company_name": sup["name"] if relevant else "",
        "materials": sorted(OUT_MATS[sup["id"]]) if relevant else [],
        "weeks": weeks if relevant else 0.0,
        "confidence": 0.5,
        "rationale": why,
    }
