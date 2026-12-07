"""News text -> structured event. Owner: A.
extract_event: A adds the LLM path here; keyword_event is the no-LLM fallback (no OPENAI_API_KEY, timeout, error).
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
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ten": 10, "twelve": 12}
NUM = r"(\d+(?:\.\d+)?|" + "|".join(WORDS) + r")"
WEEKS = re.compile(r"\b" + NUM + r"[\s-]+weeks?\b", re.I)
DAYS = re.compile(r"\b" + NUM + r"[\s-]+days?\b", re.I)
DEFAULT_WEEKS = 4.0  # assumption when the text names no duration
MIN_WEEKS = 1.0  # shorter outages are absorbed by supplier buffers + plant stock (assumption)


def _num(s):
    return float(WORDS.get(s.lower(), s))


def keyword_event(text: str) -> dict:
    low = text.lower()
    sup = next((s for s in SUPPLIERS if s["name"].lower() in low), None)
    kw = DISRUPTION.search(text)
    w, d = WEEKS.search(text), DAYS.search(text)
    weeks = _num(w.group(1)) if w else _num(d.group(1)) / 7 if d else DEFAULT_WEEKS
    relevant = bool(sup and kw and weeks >= MIN_WEEKS)
    if relevant:
        why = f"Keyword match (no LLM): supplier '{sup['name']}', disruption '{kw.group(0)}', outage {weeks:g} weeks"
        why += "" if (w or d) else " (default, not stated in text)"
    elif sup and kw:
        why = f"Keyword match (no LLM): '{sup['name']}' disruption lasts {weeks * 7:g} day(s), under {MIN_WEEKS:g} week, so buffer stock absorbs it"
    elif sup:
        why = f"Keyword match (no LLM): '{sup['name']}' is mentioned, but no production disruption"
    else:
        why = "Keyword match (no LLM): no supplier from our network is named in the text"
    return {
        "relevant": relevant,
        "company_id": sup["id"] if relevant else None,
        "company_name": sup["name"] if relevant else "",
        "materials": sorted(OUT_MATS[sup["id"]]) if relevant else [],
        "weeks": round(weeks, 2) if relevant else 0.0,
        "confidence": 0.5,
        "rationale": why,
    }


def extract_event(text: str) -> dict:
    return keyword_event(text)
