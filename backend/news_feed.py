"""External risk monitoring over a news feed. Owner: A.
data/news_feed.json is SYNTHETIC (fictional or our own synthetic supplier names). Each item goes through
events.extract_event (LLM if OPENAI_API_KEY is set, keyword fallback otherwise).
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor

from backend import events

FEED_FILE = os.path.join(events.D, "news_feed.json")
WORKERS = 6  # with an LLM key each item is one ~2-4 s call: scan in parallel


def load_feed() -> list[dict]:
    with open(FEED_FILE, encoding="utf-8") as f:
        return json.load(f)


def text(item: dict) -> str:
    """The text /analyze should get for a feed item (same format as news_events.json)."""
    return f"{item['headline']}. {item['body']}"


def scan_feed() -> list[dict]:
    """-> [{id, date, headline, relevant, supplier_id, material, weeks, confidence, method, rationale}],
    relevant first, then by confidence and date (newest first). material = comma-separated material ids."""
    feed = load_feed()
    with ThreadPoolExecutor(WORKERS) as pool:
        evs = list(pool.map(lambda n: events.extract_event(text(n)), feed))
    rows = []
    for n, ev in zip(feed, evs):
        rows.append({"id": n["id"], "date": n["date"], "headline": n["headline"], "relevant": ev["relevant"],
                     "supplier_id": ev["company_id"], "material": ",".join(ev["materials"]) or None,
                     "weeks": ev["weeks"], "confidence": ev["confidence"],
                     "method": "llm" if ev["rationale"].startswith("LLM") else "keyword", "rationale": ev["rationale"]})
    rows.sort(key=lambda r: r["date"], reverse=True)
    rows.sort(key=lambda r: (not r["relevant"], -r["confidence"]))  # stable: date order kept within ties
    return rows
