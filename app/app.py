"""Supply Chain Risk Command Center. Owner: D.  Run from the repo root: streamlit run app/app.py
Reads the REST API (API_URL, default http://localhost:8000); if it is down, runs the backend in-process.
Displays only what /analyze returns: no business numbers are computed here. Optional response fields
(scenario_table, sensitivity, weather, prices, stock_t_by_day, recommendation) are shown when present, hidden otherwise.
"""
import os
import sys

import altair as alt
import pandas as pd
import requests
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = os.environ.get("API_URL", "http://localhost:8000")
DEMO_NEWS = "N1"
WEEKS = [2, 4, 8]
RED, AMBER, GREEN, GREY = "#dc2626", "#d97706", "#16a34a", "#94a3b8"
SCENARIO = alt.Color("scenario:N", legend=alt.Legend(orient="top", title=None),
                     scale=alt.Scale(domain=["No mitigation", "Mitigated"], range=[RED, GREEN]))


def _local(path: str, payload: dict | None):
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from backend import api
    return {"/news": api.news, "/health": api.health,
            "/feed": api.feed, "/analyze": lambda: api.analyze(**payload), "/chat": lambda: api.chat.answer(**payload)}[path]()


def call(path: str, payload: dict | None = None) -> tuple:
    """(response JSON, api_online). Falls back to the in-process backend when the API is unreachable."""
    try:
        r = requests.request("GET" if payload is None else "POST", API + path, json=payload, timeout=(1, 60))
        r.raise_for_status()
        return r.json(), True
    except requests.RequestException:
        return _local(path, payload), False


@st.cache_data(show_spinner=False)
def news() -> list[dict]:
    return call("/news")[0]


@st.cache_data(show_spinner="Scanning the risk feed…")
def feed() -> list[dict]:
    """Scanned feed items, relevant first; [] if the backend has no /feed (the panel is then hidden)."""
    try:
        return call("/feed")[0]
    except Exception:
        return []


@st.cache_data(show_spinner="Analyzing the supply chain…")
def analyze(news_id: str | None, text: str | None, weeks: int, feed_id: str | None = None) -> tuple:
    return call("/analyze", {k: v for k, v in (("news_id", news_id), ("feed_id", feed_id), ("text", text), ("weeks", weeks)) if v})


def short(material: str) -> str:
    return material.removeprefix("M_")


def first_day(days: dict) -> str:
    return f"day {min(days.values())}" if days else "none"


def dot(g: dict, disrupted: str, alts: dict[str, str], focus: bool = False) -> str:
    """Graphviz DOT, left to right: Tier-3 → Tier-2 → Tier-1 → plants → materials → products.
    focus: only the disrupted supplier, its direct inputs, everything it reaches and the alternatives."""
    nodes = {n["id"]: n for n in g["nodes"]}
    for sid, name in alts.items():  # alternatives that do not supply us yet still get a node
        nodes.setdefault(sid, {"id": sid, "name": name, "type": "supplier", "tier": 1, "affected": False})
    if focus:
        keep = {i for i, n in nodes.items() if n["affected"] or i == disrupted or i in alts}
        keep |= {e["src"] for e in g["edges"] if e["dst"] == disrupted}
        nodes = {i: n for i, n in nodes.items() if i in keep}
    cols = {"t3": [], "t2": [], "t1": [], "plant": [], "material": [], "product": []}
    out = ['digraph { rankdir=LR; bgcolor="transparent"; newrank=true; nodesep=0.3; ranksep=0.7;',
           'node [shape=box, style="rounded,filled", fontname="Inter,Helvetica", fontsize=12, fontcolor="white", penwidth=0];',
           'edge [fontname="Inter,Helvetica", fontsize=9, fontcolor="#64748b", arrowsize=0.6];']
    for n in nodes.values():
        cols.setdefault(f"t{n['tier']}" if n["type"] == "supplier" else n["type"], []).append(n["id"])
        color = RED if n["id"] == disrupted else AMBER if n["affected"] else GREEN if n["id"] in alts else GREY
        kind = f"Tier {n['tier']}" if n["type"] == "supplier" else n["type"]
        out.append(f'"{n["id"]}" [label="{n["name"]}\\n{kind}", fillcolor="{color}", tooltip="{n["id"]} · {kind}"];')
    for e in (e for e in g["edges"] if e["src"] in nodes and e["dst"] in nodes):
        share = f" {e['share']:.0%}" if e["share"] is not None else ""
        label = "" if e["src"] == e["material"] else short(e["material"]) + share  # material→product: node already names it
        status = "verified" if e["verified"] else "INFERRED"
        out.append(f'"{e["src"]}" -> "{e["dst"]}" [label="{label}", '
                   f'style={"solid" if e["verified"] else "dashed"}, color="{AMBER if e["affected"] else "#cbd5e1"}", '
                   f'penwidth={2 if e["affected"] else 1}, tooltip="{status}: {e.get("evidence", "")}"];')
    filled = [ids for ids in cols.values() if ids]
    out += ["{rank=same; " + " ".join(f'"{i}";' for i in ids) + "}" for ids in filled]
    out += [f'"{a[0]}" -> "{b[0]}" [style=invis];' for a, b in zip(filled, filled[1:])]  # keep column order
    return "\n".join(out + ["}"])


def table(data) -> pd.DataFrame | None:
    """Best-effort DataFrame for optional fields whose exact shape may still change."""
    try:
        df = pd.json_normalize(data) if isinstance(data, list) else pd.DataFrame(data)
        return df if not df.empty else None
    except (ValueError, TypeError):
        return None


SECTIONS = {"overview": "Overview", "graph": "Supply chain graph", "impact": "Impact simulator",
            "mitigation": "Mitigation & actions", "assumptions": "Assumptions & confidence", "ask": "Ask the analyst"}
CSS = """<style>
.nav{display:flex;flex-wrap:wrap;gap:.5rem;margin:.25rem 0 .5rem}
.nav a{padding:.35rem .85rem;border-radius:999px;background:#e8efff;color:#1d4ed8;font-size:.85rem;font-weight:500;text-decoration:none}
.nav a:hover{background:#d6e2ff}
[data-testid="stMetric"],[data-testid="stVerticalBlockBorderWrapper"]{background:#fff;box-shadow:0 1px 2px rgba(15,23,42,.06)}
[data-testid="stMetric"]{container-type:inline-size}
[data-testid="stMetricValue"]{font-size:clamp(1rem,17cqi,2.25rem)}
:is([data-testid="stMetricLabel"],[data-testid="stMetricDelta"]) :is([data-testid="stMarkdownContainer"],p){white-space:normal}
</style>"""


def section(key: str) -> None:
    st.header(SECTIONS[key], anchor=key, divider="gray")


def show(data) -> None:
    df = table(data)
    if df is not None:
        st.dataframe(df, hide_index=True)
    else:
        st.json(data, expanded=False)


# ---------- page ----------
st.set_page_config(page_title="Supply Chain Risk Command Center", page_icon="⛓️", layout="wide")
st.html(CSS)
items = news()
by_id = {n["id"]: n for n in items}
scan = feed()
feed_by_id = {f["id"]: f for f in scan}
st.session_state.setdefault("news", DEMO_NEWS)
st.session_state.setdefault("chat", [])


def trigger_demo():
    st.session_state.update(news=DEMO_NEWS, custom="", src="News", weeks=4)


def item_weeks(i: str | None):
    """Outage length the feed item states (relevant items only), so the scenario matches the headline."""
    f = feed_by_id.get(i or next(iter(feed_by_id), ""))
    return f["weeks"] if f and f["relevant"] and f["weeks"] else None


def follow_feed():
    if st.session_state.get("src") == "Risk feed" and (w := item_weeks(st.session_state.get("feed"))):
        st.session_state.weeks = w


with st.sidebar:
    st.header("Event input")
    st.button("🔥 Trigger demo event: polymer plant shutdown", on_click=trigger_demo, type="primary",
              width="stretch")
    src = st.segmented_control("Source", ["News", "Risk feed"], default="News", required=True, key="src",
                               width="stretch", on_change=follow_feed) if scan else "News"
    nid = fid = None
    if src == "News":
        nid = st.radio("News", list(by_id), key="news", format_func=lambda i: f"{i} · {by_id[i]['headline'][:48]}…")
    else:
        fid = st.selectbox("Risk feed item", list(feed_by_id), key="feed", on_change=follow_feed, format_func=lambda i: (
            f"{'🔴' if feed_by_id[i]['relevant'] else '⚪'} {i} · {feed_by_id[i]['headline'][:44]}…"))
    custom = st.text_area("…or paste custom news", key="custom", height=100).strip()
    options = sorted({*WEEKS, *([item_weeks(fid)] if fid and item_weeks(fid) else [])})
    if st.session_state.get("weeks") not in options:
        st.session_state.weeks = 4
    weeks = st.segmented_control("Outage scenario", options, key="weeks", required=True, width="stretch",
                                 format_func=lambda w: f"{w:g} wk")

try:
    res, online = analyze(None if custom else nid, custom or None, weeks, None if custom else fid)
except Exception as e:  # never a blank crash on stage: say what failed and keep the sidebar usable
    st.error(f"Analysis failed for this input ({type(e).__name__}: {e}). Pick another item or the demo event.")
    st.stop()
ev = res["event"]
method = ev.get("method") or ("keyword fallback" if "no LLM" in ev.get("rationale", "") else "LLM")

with st.sidebar:
    st.divider()
    st.badge("API online" if online else "API offline · in-process", color="green" if online else "orange")
    st.badge(f"Extraction: {method}", color="blue" if method == "LLM" else "gray")
    if (res.get("graph") or {}).get("source"):
        neo = res["graph"]["source"] == "neo4j"
        st.badge("Graph: Neo4j (Cypher)" if neo else "Graph: CSV fallback", color="violet" if neo else "gray")
    if ev["relevant"]:
        st.subheader("External signals")
        items = lambda key: [x for x in res.get(key) or [] if isinstance(x, dict)]  # noqa: E731
        weather = [w for w in items("weather") if w.get("alert")]
        names = {n["id"]: n["name"] for n in (res.get("graph") or {}).get("nodes", [])}
        for w in weather:
            st.warning(f"**{w.get('name', w.get('supplier_id', ''))}:** {w['alert']}", icon="⛈️")
        if not weather:
            st.caption("No weather alert for the affected suppliers and plants (7-day forecast).")
        for p in items("prices"):  # alerts highlighted, the rest as a plain line
            if p.get("alert"):
                st.warning(str(p["alert"]), icon="📈")
            elif isinstance(p.get("price_eur_t"), (int, float)) and isinstance(p.get("change_pct"), (int, float)):
                m = str(p.get("material", ""))
                st.caption(f"📈 {names.get(m, short(m))} €{p['price_eur_t']:,.0f}/t, {p['change_pct']:+g}% (illustrative)")
        if not items("prices"):
            st.caption("No price data for the affected materials.")

st.title("Supply Chain Risk Command Center")
st.caption("⚠️ All companies, plants and figures are synthetic demo data. E-mails are drafts only, never sent.")
shown = list(SECTIONS) if ev["relevant"] else ["overview", "assumptions", "ask"]
st.html('<nav class="nav">' + "".join(f'<a href="#{k}">{SECTIONS[k]}</a>' for k in shown) + "</nav>")

section("overview")
with st.container(border=True):
    if custom:
        st.markdown(f"**Custom news:** {custom}")
    elif fid:
        f = feed_by_id[fid]
        st.markdown(f"**{f['headline']}**")
        st.caption(f"Risk feed {fid} · {f['date']} · {f.get('source') or 'synthetic'}")
        if f.get("url"):
            st.markdown(f"[Open the article]({f['url']})")
    else:
        n = by_id[nid]
        st.markdown(f"**{n['headline']}**  \n{n['body']}")
        st.caption(f"{n['source']} · {n['date']}")

if scan:
    flagged = [f for f in scan if f["relevant"]]
    with st.expander(f"📡 Live risk feed: {len(flagged)} of {len(scan)} items flagged as supply risks"):
        df = pd.DataFrame(scan).fillna("")
        df["material"] = df["material"].str.replace("M_", "").str.replace(",", ", ")
        order = ("relevant", "date", "source", "headline", "supplier_id", "material", "weeks", "confidence", "method")
        st.dataframe(df, hide_index=True, column_order=[c for c in order if c in df.columns], column_config={
            "relevant": st.column_config.CheckboxColumn("risk"), "supplier_id": "supplier",
            "confidence": st.column_config.NumberColumn(format="percent")})
        st.caption("Every item runs through the same event extraction as the news above. "
                   "Pick one under **Source → Risk feed** to analyse it.")

if not ev["relevant"]:
    st.success(f"✅ No alert: filtered as a false alarm. {ev['rationale']}")
else:
    a, b = res["sim_no_mitigation"], res["sim_mitigated"]
    alts = res["alternatives"]
    node_names = {n["id"]: n["name"] for n in res["graph"]["nodes"]}

    def pair_label(key: str) -> str:
        """"P_HAM/M_PE100" -> "Werk Hamm · PE100" (names from the graph, no new figures)."""
        plant, mat = key.split("/", 1)
        return f"{node_names.get(plant, plant)} · {short(mat)}"
    with st.container(border=True):  # text, not metric cards: long names wrap instead of being cut off
        st.markdown(f"#### 🚨 Disrupted supplier: {ev['company_name']} ({ev['company_id']})\n"
                    f"Materials **{', '.join(map(short, ev['materials']))}** · outage **{ev['weeks']:g} weeks** · "
                    + (f"location **{ev['location']}** · " if ev.get("location") else "")
                    + f"extraction confidence **{ev['confidence']:.0%}** · scenario shown: **{weeks:g} weeks**")
        st.caption(ev["rationale"])

    k = st.columns(4)
    k[0].metric("First shortage", first_day(a["first_shortage_day"]),
                f"mitigated: {first_day(b['first_shortage_day'])}", delta_color="off", delta_arrow="off", border=True)
    k[1].metric("Lost output", f"{a['total_lost_meters']:,} m",
                f"mitigated: {b['total_lost_meters']:,} m", delta_color="off", delta_arrow="off", border=True)
    k[2].metric("Lost margin", f"€{a['total_lost_margin_eur']:,}",
                f"mitigated: €{b['total_lost_margin_eur']:,}", delta_color="off", delta_arrow="off", border=True)
    k[3].metric("Extra mitigation cost", f"€{b['mitigation_extra_cost_eur']:,}",
                "spot buying premium", delta_color="off", delta_arrow="off", border=True)

    section("graph")
    g_tab, m_tab = st.tabs(["Dependency graph", "Map"])
    with g_tab:
        focus = st.toggle("Affected chain only", value=True, help="Hide suppliers and materials the event does not reach")
        st.graphviz_chart(dot(res["graph"], ev["company_id"], {x["supplier_id"]: x["name"] for x in alts}, focus),
                          width="stretch")
        st.caption("🟥 disrupted · 🟧 affected · 🟩 alternative · ⬜ unaffected · solid = verified, "
                   "dashed = inferred link · hover for evidence")
    with m_tab:
        pts = pd.DataFrame([x for x in res["graph"]["nodes"] if x.get("lat") is not None])
        pts["color"] = [RED if i == ev["company_id"] else AMBER if f else GREY for i, f in zip(pts["id"], pts["affected"])]
        st.map(pts, latitude="lat", longitude="lon", color="color", size=25000)

    section("impact")
    left, right = st.columns(2)
    with left.container(border=True):
        st.markdown("**Lost output per product: without vs with mitigation**")
        rows = [dict(p, scenario=s) for s, sim in (("No mitigation", a), ("Mitigated", b)) for p in sim["affected_products"]]
        if rows:
            st.altair_chart(alt.Chart(pd.DataFrame(rows)).mark_bar().encode(
                x=alt.X("product:N", title=None), xOffset="scenario:N", y=alt.Y("lost_meters:Q", title="Lost metres"),
                color=SCENARIO, tooltip=["product", "plant", "scenario", "lost_meters", "lost_margin_eur", "lost_revenue_eur"]),
                width="stretch")
    if a.get("stock_t_by_day"):
        with right.container(border=True):
            pair = st.selectbox("**Stock runway**", list(a["stock_t_by_day"]), format_func=pair_label)
            runway = pd.DataFrame([{"day": d, "stock_t": v, "scenario": s}
                                   for s, sim in (("No mitigation", a), ("Mitigated", b))
                                   for d, v in enumerate(sim.get("stock_t_by_day", {}).get(pair, []))])
            chart = alt.Chart(runway).mark_line().encode(x="day:Q", y=alt.Y("stock_t:Q", title="Stock (t)"), color=SCENARIO)
            best = next((x for x in alts if x["material"] == pair.split("/")[-1] and not x["upstream_risk"]), None)
            if best:
                chart += alt.Chart(pd.DataFrame([{"day": best["ready_in_days"]}])).mark_rule(
                    strokeDash=[4, 4], color=GREEN).encode(x="day:Q", tooltip=[alt.Tooltip("day:Q", title=f"{best['name']} arrives")])
            st.altair_chart(chart, width="stretch")
    left, right = st.columns(2)
    if res.get("scenario_table"):
        with left.container(border=True):
            st.markdown("**2 / 4 / 8 week comparison**")
            df = table(res["scenario_table"])
            if df is not None and {"weeks", "mitigation", "total_lost_meters", "total_lost_margin_eur"} <= set(df.columns):
                df["outage"] = df["weeks"].map(lambda w: f"{w:g} wk")
                df["scenario"] = df["mitigation"].map({False: "No mitigation", True: "Mitigated"})
                st.altair_chart(alt.Chart(df).mark_bar().encode(
                    x=alt.X("outage:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)), xOffset="scenario:N",
                    y=alt.Y("total_lost_margin_eur:Q", title="Lost margin (€)"), color=SCENARIO,
                    tooltip=["outage", "scenario", "total_lost_meters", "total_lost_margin_eur"]), width="stretch")
                num = lambda title: st.column_config.NumberColumn(title, format="localized")  # noqa: E731
                st.dataframe(df, hide_index=True, column_order=(
                    "outage", "scenario", "total_lost_meters", "total_lost_margin_eur", "mitigation_extra_cost_eur"),
                    column_config={"outage": "Outage", "scenario": "Scenario", "total_lost_meters": num("Lost output (m)"),
                                   "total_lost_margin_eur": num("Lost margin (€)"),
                                   "mitigation_extra_cost_eur": num("Extra cost (€)")})
            else:
                show(res["scenario_table"])
    with right.container(border=True):
        st.markdown("**Stock coverage**")
        day = lambda d: f"day {d}" if d is not None else "—"  # noqa: E731
        st.dataframe(pd.DataFrame([{"plant · material": pair_label(k), "full cover (days)": v,
                                    "shortage": day(a["first_shortage_day"].get(k)),
                                    "shortage (mitigated)": day(b["first_shortage_day"].get(k))}
                                   for k, v in a["inventory_coverage_days"].items()]), hide_index=True)

    section("mitigation")
    if res.get("recommendation"):
        st.info(f"**Recommendation:** {res['recommendation']}", icon="✅")
    st.markdown("**Alternative suppliers**")
    if alts:
        df = pd.DataFrame(alts).assign(material=lambda d: d["material"].map(short),
                                       risk=lambda d: d["upstream_risk"].map({True: "⚠️ exposed", False: ""}))
        cols = ["rank", "name", "material", "ready_in_days", "needs_qualification", "spare_t_per_month",
                "price_eur_t", "price_premium_pct", "risk"]
        st.dataframe(df[[c for c in cols if c in df.columns]], hide_index=True, column_config={
            "ready_in_days": st.column_config.NumberColumn("ready in (days)"),
            "needs_qualification": st.column_config.CheckboxColumn("qualification"),
            "spare_t_per_month": st.column_config.NumberColumn("spare t/month"),
            "price_eur_t": st.column_config.NumberColumn("price €/t"),
            "price_premium_pct": st.column_config.NumberColumn("premium", format="%.0f%%")})
        st.caption("⚠️ exposed = the alternative itself depends on the disrupted supplier.")
    else:
        st.info("No alternative supplier in the data for these materials.")

    if res["emails"]:
        st.markdown("**RFQ e-mail drafts (not sent)**")
        names = {x["supplier_id"]: x["name"] for x in alts}
        labels = [f"{names.get(m['supplier_id'], m['supplier_id'])} · {', '.join(map(short, m.get('materials') or [m['material']]))}"
                  for m in res["emails"]]
        for i, (tab, m) in enumerate(zip(st.tabs(labels), res["emails"])):
            with tab:  # keyed by content, so a new scenario replaces the draft instead of keeping stale text
                subject = st.text_input("Subject", m["subject"], key=f"subj{i}{hash(m['subject'])}")
                body = st.text_area("Body", m["body"], height=260, key=f"body{i}{hash(m['body'])}")
                with st.popover("📋 Copy"):
                    st.code(f"Subject: {subject}\n\n{body}", language=None, wrap_lines=True)

section("assumptions")
with st.container(border=True):
    st.markdown(f"Event extraction: **{method}**, confidence **{ev['confidence']:.0%}**.")
    st.markdown("\n".join(f"- {'🔸 ' if x.startswith('Inferred') else ''}{x}" for x in res["assumptions"]))
    if res.get("sensitivity"):
        st.markdown("**Sensitivity: impact with vs without inferred (unverified) links**")
        sens = res["sensitivity"]
        if {"with_inferred_margin_eur", "verified_only_margin_eur"} <= sens.keys():
            s = st.columns(3)
            s[0].metric("Lost margin, incl. inferred links", f"€{sens['with_inferred_margin_eur']:,}")
            s[1].metric("Lost margin, verified links only", f"€{sens['verified_only_margin_eur']:,}")
            s[2].metric("Depends on unverified links", f"€{sens.get('delta_margin_eur', 0):,}",
                        f"{sens.get('delta_meters', 0):,} m of pipe", delta_color="off", delta_arrow="off")
            names = {n["id"]: n["name"] for n in (res.get("graph") or {}).get("nodes", [])}
            links = {}  # "S11->S02 M_PE100" -> {"Polyvest Petrochemicals → Baltic Compounds": ["PE100", ...]}
            for x in sens.get("inferred_edges", []):
                try:
                    pair, mat = x.split(" ", 1)
                    a_, b_ = pair.split("->")
                    links.setdefault(f"{names.get(a_, a_)} → {names.get(b_, b_)}", []).append(short(mat))
                except ValueError:
                    links.setdefault(x, [])
            if links:
                st.caption("Inferred (unverified) links: " + "; ".join(
                    f"{k}: {', '.join(v)}" if v else k for k, v in links.items()))
        else:
            st.json(sens, expanded=False)

section("ask")
for role, text, evidence in st.session_state.chat:
    with st.chat_message(role):
        st.write(text)
        if evidence:
            st.caption("Evidence: " + "; ".join(evidence))
if q := st.container().chat_input("e.g. What if our main polymer granulate supplier cannot deliver for four weeks?"):  # inline: a page-level chat_input pins the view to the bottom
    ans = call("/chat", {"question": q})[0]
    st.session_state.chat += [("user", q, []), ("assistant", ans["answer"], ans.get("evidence", []))]
    st.rerun()
