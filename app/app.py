"""Dashboard. Owner: D.  Run from the repo root: streamlit run app/app.py
Talks to the REST API (API_URL, default http://localhost:8000); if it is down, runs the backend in-process.
"""
import os
import sys

import pandas as pd
import requests
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = os.environ.get("API_URL", "http://localhost:8000")


def call(path: str, payload: dict | None = None):
    try:
        r = requests.request("POST" if payload else "GET", API + path, json=payload, timeout=10)
        r.raise_for_status()
        return r.json(), "REST API"
    except requests.RequestException:
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from backend import api
        local = {"/news": lambda: api.news(), "/analyze": lambda: api.analyze(**payload),
                 "/chat": lambda: api.chat.answer(payload["question"])}
        return local[path](), "in-process (API offline)"


def dot(g: dict) -> str:
    out = ["digraph { rankdir=LR; node [shape=box, fontsize=10]; edge [fontsize=8];"]
    for n in g["nodes"]:
        tag = f"Tier {n['tier']}" if n["tier"] else n["type"]
        out.append(f'"{n["id"]}" [label="{n["name"]}\\n{tag}", color="{"red" if n["affected"] else "gray"}"];')
    for e in g["edges"]:
        share = f" {e['share']:.0%}" if e["share"] is not None else ""
        out.append(f'"{e["src"]}" -> "{e["dst"]}" [label="{e["material"].removeprefix("M_")}{share}", '
                   f'style={"solid" if e["verified"] else "dashed"}, color="{"red" if e["affected"] else "gray"}"];')
    return "\n".join(out + ["}"])


st.set_page_config(page_title="Tier-N Supply Chain Risk", layout="wide")
st.title("Tier-N Supply Chain Risk Intelligence")
st.warning("All companies, plants and figures are synthetic/fictional demo data. E-mails are drafts only, never sent.")

news, source = call("/news")
by_id = {n["id"]: n for n in news}
nid = st.sidebar.radio("News event", list(by_id), format_func=lambda i: f"{i}: {by_id[i]['headline'][:55]}…")
weeks = st.sidebar.select_slider("Outage scenario (weeks)", [2, 4, 8], value=4)
st.sidebar.caption(f"Backend: {source}")

n = by_id[nid]
st.subheader(n["headline"])
st.caption(f"{n['source']} · {n['date']}")
st.write(n["body"])

res, _ = call("/analyze", {"news_id": nid, "weeks": weeks})
ev = res["event"]
if not ev["relevant"]:
    st.success(f"No alert (false alarm filtered): {ev['rationale']}")
else:
    st.error(f"Disruption: **{ev['company_name']}** ({ev['company_id']}), materials {', '.join(ev['materials'])}. "
             f"News: ~{ev['weeks']:g} weeks · scenario: {weeks} weeks. {ev['rationale']}")
    a, b = res["sim_no_mitigation"], res["sim_mitigated"]
    c = st.columns(5)
    c[0].metric("Lost output, no mitigation", f"{a['total_lost_meters']:,} m")
    c[1].metric("Lost output, mitigated", f"{b['total_lost_meters']:,} m",
                f"{b['total_lost_meters'] - a['total_lost_meters']:,} m", delta_color="inverse")
    c[2].metric("Lost margin, no mitigation", f"€{a['total_lost_margin_eur']:,}")
    c[3].metric("Lost margin, mitigated", f"€{b['total_lost_margin_eur']:,}",
                f"€{b['total_lost_margin_eur'] - a['total_lost_margin_eur']:,}", delta_color="inverse")
    c[4].metric("Mitigation extra cost", f"€{b['mitigation_extra_cost_eur']:,}")

    st.markdown("#### Dependency graph (solid = verified, dashed = inferred, red = affected)")
    st.graphviz_chart(dot(res["graph"]))

    left, right = st.columns(2)
    with left:
        st.markdown("#### Stock coverage")
        st.dataframe(pd.DataFrame([{"plant/material": k, "full coverage (days)": v,
                                    "first shortage day (no mitigation)": a["first_shortage_day"].get(k),
                                    "first shortage day (mitigated)": b["first_shortage_day"].get(k)}
                                   for k, v in a["inventory_coverage_days"].items()]), hide_index=True)
        st.markdown("#### Affected products (no mitigation)")
        st.dataframe(pd.DataFrame(a["affected_products"]), hide_index=True)
    with right:
        st.markdown("#### Supplier map")
        pts = pd.DataFrame([x for x in res["graph"]["nodes"] if x["lat"] is not None])
        pts["color"] = pts["affected"].map({True: "#d62728", False: "#7f7f7f"})
        st.map(pts, latitude="lat", longitude="lon", color="color", size=20000)

    st.markdown("#### Alternative suppliers (ranked by ready-in days, then price)")
    st.dataframe(pd.DataFrame(res["alternatives"]), hide_index=True)
    st.markdown("#### RFQ e-mail drafts (not sent)")
    for m in res["emails"]:
        with st.expander(m["subject"]):
            st.text(m["body"])

with st.expander("Assumptions", expanded=True):
    st.markdown("\n".join(f"- {x}" for x in res["assumptions"]))

q = st.text_input("Ask about the scenario")
if q:
    ans, _ = call("/chat", {"question": q})
    st.write(ans["answer"])
    st.caption("Evidence: " + "; ".join(ans["evidence"]))
