"""TierN Risk dashboard. Owner: D.  Run from the repo root: streamlit run app/app.py
Reads the REST API (API_URL, default http://localhost:8000); if it is down, runs the backend in-process.
Displays only what /analyze returns: no business numbers are computed here. Optional response fields
(scenario_table, sensitivity, weather, prices, stock_t_by_day, recommendation) are shown when present, hidden otherwise.
"""
import os
import re
import sys
import textwrap
from html import escape as esc

import altair as alt
import pandas as pd
import requests
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = os.environ.get("API_URL", "http://localhost:8000")
DEMO_NEWS = "N1"
WEEKS = [2, 4, 8]
TEXT, MUTED, BORDER = "#1F2328", "#6B7280", "#E5E7EB"
RED, AMBER, GREEN, GREY = "#B42318", "#B54708", "#067647", "#D0D5DD"  # status colours carry meaning only
TINT = {RED: "#FEF3F2", AMBER: "#FFFAEB", GREEN: "#ECFDF3", GREY: "#FFFFFF"}
GV_FONT = "Helvetica,Arial,sans-serif"  # Graphviz sizes boxes with Helvetica metrics; the browser draws a system font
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
    """Scanned feed items, relevant first; [] if the backend has no /feed (the feed is then hidden)."""
    try:
        return call("/feed")[0]
    except Exception:
        return []


@st.cache_data(show_spinner="Analysing the supply chain…")
def analyze(news_id: str | None, text: str | None, weeks: int, feed_id: str | None = None) -> tuple:
    return call("/analyze", {k: v for k, v in (("news_id", news_id), ("feed_id", feed_id), ("text", text), ("weeks", weeks)) if v})


def short(material: str) -> str:
    return material.removeprefix("M_")


def first_day(days: dict) -> str:
    return f"day {min(days.values())}" if days else "no shortage"


def lbl(text: str, tone: str = "grey") -> str:
    """Small status label. red = disrupted, amber = affected or inferred, green = OK, grey = neutral."""
    return f'<span class="lbl {tone}">{esc(text)}</span>'


def stats(cells: list[tuple[str, str, str]]) -> str:
    """Row of figures (label, value, note); every value is formatted straight from the API response."""
    return '<div class="stats">' + "".join(
        f'<div class="stat"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div><div class="s">{esc(s)}</div></div>'
        for k, v, s in cells) + "</div>"


def title(text: str, note: str = "") -> None:
    st.html(f'<div class="ttl">{esc(text)}</div>' + (f'<div class="note">{esc(note)}</div>' if note else ""))


def styled(chart):
    """Shared chart style: palette, light grid, muted axes."""
    return (chart.configure_axis(gridColor=BORDER, domainColor=BORDER, tickColor=BORDER, labelColor=MUTED,
                                 titleColor=MUTED, titleFontWeight="normal")
            .configure_legend(labelColor=TEXT).configure_view(strokeWidth=0))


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
    out = ['digraph { rankdir=LR; bgcolor="transparent"; newrank=true; nodesep=0.12; ranksep=0.3; pad=0.02;',
           f'node [shape=box, style="rounded,filled", fontname="{GV_FONT}", fontsize=14, penwidth=1.3, margin="0.08,0.04"];',
           f'edge [fontname="{GV_FONT}", fontsize=11, fontcolor="{MUTED}", arrowsize=0.55];']
    for n in nodes.values():
        cols.setdefault(f"t{n['tier']}" if n["type"] == "supplier" else n["type"], []).append(n["id"])
        color = RED if n["id"] == disrupted else AMBER if n["affected"] else GREEN if n["id"] in alts else GREY
        kind = f"Tier {n['tier']}" if n["type"] == "supplier" else n["type"]
        name = "<BR/>".join(map(esc, textwrap.wrap(n["name"], 12, break_long_words=False)))
        label = f'<{name}<BR/><FONT POINT-SIZE="11" COLOR="{MUTED}">{esc(kind)}</FONT>>'
        out.append(f'"{n["id"]}" [label={label}, color="{color}", fillcolor="{TINT[color]}", '
                   f'fontcolor="{MUTED if color == GREY else TEXT}", tooltip="{n["id"]} · {kind}"];')
    for e in (e for e in g["edges"] if e["src"] in nodes and e["dst"] in nodes):
        share = f" {e['share']:.0%}" if e["share"] is not None else ""  # in the hover text: labels would shrink the graph
        evidence = str(e.get("evidence", "")).replace('"', "'")
        tip = f"{'verified' if e['verified'] else 'inferred'} · {short(e['material'])}{share} · {evidence}"
        out.append(f'"{e["src"]}" -> "{e["dst"]}" [style={"solid" if e["verified"] else "dashed"}, '
                   f'color="{AMBER if e["affected"] else GREY}", penwidth={1.6 if e["affected"] else 1}, '
                   f'tooltip="{tip}"];')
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


def grid(head: list[str], rows: list[list], num: int) -> None:
    """Small static table as HTML (wraps instead of cutting columns); columns from index `num` on are right-aligned."""
    n = lambda i: ' class="n"' if i >= num else ""  # noqa: E731
    st.html('<table class="t"><tr>' + "".join(f"<th{n(i)}>{esc(h)}</th>" for i, h in enumerate(head)) + "</tr>"
            + "".join("<tr>" + "".join(f"<td{n(i)}>{esc(str(v))}</td>" for i, v in enumerate(r)) + "</tr>" for r in rows)
            + "</table>")


def show(data) -> None:
    df = table(data)
    if df is not None:
        st.dataframe(df, hide_index=True)
    else:
        st.json(data, expanded=False)


CSS = """<style>
:root{--text:#1F2328;--muted:#6B7280;--border:#E5E7EB;--red:#B42318;--amber:#B54708;--green:#067647}
[data-testid="stAppDeployButton"],[data-testid="stDecoration"],footer{display:none!important}
[data-testid="stHeader"]{background:transparent;height:2.25rem}
[data-testid="stMainBlockContainer"]{padding:1rem 2rem 2rem;max-width:1680px}
[data-testid="stSidebarHeader"]{height:2.25rem;margin-bottom:0}
[data-testid="stApp"]{font-variant-numeric:tabular-nums}
[class*="st-key-panel_"]{background:#fff}
.topbar{display:flex;justify-content:space-between;align-items:baseline;gap:1rem;margin-right:2.5rem;
  padding-bottom:.55rem;border-bottom:1px solid var(--border)}
.mark{white-space:nowrap;font-weight:700;font-size:1.1rem;letter-spacing:-.01em}
.meta,.note{color:var(--muted);font-size:.8rem}
.meta{text-align:right}
.ttl{font-weight:600;font-size:.95rem}
.side{font-weight:600;font-size:.95rem;margin-bottom:-.25rem}
.lbl{display:inline-block;font-size:.66rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase;line-height:1.35;
  padding:0 .35rem;border:1px solid currentColor;border-radius:3px;vertical-align:.12em;margin-right:.35rem}
.lbl.red{color:var(--red)}.lbl.amber{color:var(--amber)}.lbl.green{color:var(--green)}.lbl.grey{color:var(--muted)}
.event{background:#fff;border:1px solid var(--border);border-left:3px solid var(--red);border-radius:6px;padding:.7rem 1rem}
.event.ok{border-left-color:var(--green)}
.event .line{font-size:1.05rem;line-height:1.45}
.event .sub{color:var(--muted);font-size:.85rem;margin-top:.15rem}
.tags{display:flex;flex-wrap:wrap;gap:.35rem;margin-top:.45rem}
.tag{font-size:.72rem;color:var(--muted);background:#F7F7F5;border:1px solid var(--border);border-radius:3px;
  padding:0 .4rem;text-decoration:none}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));background:#fff;border:1px solid var(--border);
  border-radius:6px;margin-top:.3rem}
.stat{padding:.6rem 1rem;border-left:1px solid var(--border);container-type:inline-size}
.stat:first-child{border-left:0}
.stat .k,.stat .s{font-size:.78rem;color:var(--muted)}
.stat .v{font-size:clamp(1.1rem,15cqi,1.85rem);font-weight:600;line-height:1.3;white-space:nowrap}
.legend{color:var(--muted);font-size:.75rem;display:flex;flex-wrap:wrap;align-items:center;gap:.25rem .9rem}
.dot{display:inline-block;width:.6rem;height:.6rem;border-radius:2px;border:1.5px solid;margin-right:.3rem;vertical-align:-.05em}
.ln{display:inline-block;width:1.3rem;border-top:1.5px solid var(--muted);margin-right:.3rem;vertical-align:middle}
.ln.dashed{border-top-style:dashed}
ul.rec{margin:.2rem 0 .5rem}
ul.rows{list-style:none;padding:0;margin:0}
ul.rows li{font-size:.86rem;line-height:1.45;padding:.4rem 0;border-bottom:1px solid var(--border)}
ul.rows li:last-child{border-bottom:0}
table.t{width:100%;border-collapse:collapse;font-size:.85rem}
table.t th{color:var(--muted);font-weight:500;text-align:left;vertical-align:bottom;padding:.3rem .45rem;
  border-bottom:1px solid var(--border)}
table.t td{padding:.35rem .45rem;border-bottom:1px solid var(--border);white-space:nowrap}
table.t tr:last-child td{border-bottom:0}
table.t .n{text-align:right}
.quote{font-size:.86rem;line-height:1.5;border-left:2px solid var(--border);padding-left:.7rem;margin:.3rem 0 .5rem}
</style>"""

# ---------- page ----------
st.set_page_config(page_title="TierN Risk", page_icon=":material/account_tree:", layout="wide")
st.html(CSS)
items = news()
by_id = {n["id"]: n for n in items}
scan = feed()
feed_by_id = {f["id"]: f for f in scan}
SOURCES = ["News", "Risk feed", "Custom text"] if scan else ["News", "Custom text"]
for k, v in (("news", DEMO_NEWS), ("chat", []), ("src", "News")):
    st.session_state.setdefault(k, v)
if st.session_state.src not in SOURCES:
    st.session_state.src = "News"


def trigger_demo():
    st.session_state.update(news=DEMO_NEWS, custom="", src="News", weeks=4)


def item_weeks(i: str | None):
    """Outage length the feed item states (relevant items only), so the scenario matches the headline."""
    f = feed_by_id.get(i or next(iter(feed_by_id), ""))
    return min(f["weeks"], 52) if f and f["relevant"] and f["weeks"] else None  # /analyze accepts 0 < weeks <= 52


def follow_feed():
    if st.session_state.get("src") == "Risk feed" and (w := item_weeks(st.session_state.get("feed"))):
        st.session_state.weeks = w


with st.sidebar:
    st.html('<div class="side">Event input</div>')
    src = st.segmented_control("Source", SOURCES, key="src", required=True, width="stretch", on_change=follow_feed)
    nid = fid = None
    custom = ""
    if src == "News":
        nid = st.radio("News item", list(by_id), key="news",
                       format_func=lambda i: f"{i} · {by_id[i]['headline'].split(';')[0]}")
    elif src == "Risk feed":
        fid = st.selectbox("Feed item", list(feed_by_id), key="feed", on_change=follow_feed,
                           format_func=lambda i: f"{i} · {feed_by_id[i]['headline']}")
        f = feed_by_id[fid]
        st.html(f'<div class="note">{lbl("Supply risk", "red") if f["relevant"] else lbl("No risk")}'
                f'{esc(f["date"])} · {esc(f.get("source") or "synthetic")}</div>')
    else:
        custom = st.text_area("News text", key="custom", height=150, placeholder="Paste a news article or headline").strip()
    options = sorted({*WEEKS, *([item_weeks(fid)] if fid and item_weeks(fid) else [])})
    if st.session_state.get("weeks") not in options:
        st.session_state.weeks = 4
    weeks = st.segmented_control("Outage duration (weeks)", options, key="weeks", required=True, width="stretch",
                                 format_func=lambda w: f"{w:g}")
    st.space("small")
    st.button("Reset to demo event", on_click=trigger_demo, width="stretch",
              help="N1: Polyvest Petrochemicals, 4-week outage")


def topbar(status: str = "") -> None:
    st.html('<div class="topbar"><span class="mark">TierN Risk</span><span class="meta">Synthetic demo data · '
            f'e-mails are drafts, never sent{" · " + esc(status) if status else ""}</span></div>')


if src == "Custom text" and not custom:
    topbar()
    st.html('<p class="note">Paste a news text in the sidebar to analyse it.</p>')
    st.stop()
try:
    res, online = analyze(nid, custom or None, weeks, fid)
except Exception as e:  # never a blank crash on stage: say what failed and keep the sidebar usable
    topbar()
    st.error(f"Analysis failed for this input ({type(e).__name__}: {e}). Pick another item or reset to the demo event.")
    st.stop()
ev = res["event"]
method = ev.get("method") or ("keyword fallback" if "no LLM" in ev.get("rationale", "") else "LLM")
graph_src = {"neo4j": "Neo4j graph", "csv": "CSV graph"}.get((res.get("graph") or {}).get("source"))
status = " · ".join(x for x in ("API online" if online else "API offline, in-process backend",
                                f"{method} extraction", graph_src) if x)
topbar(status)

if custom:
    src_tag, src_head, src_body, url = "Custom text", custom, "", None
elif fid:
    f = feed_by_id[fid]
    src_tag, src_head, src_body, url = f"Feed {fid} · {f.get('source') or 'synthetic'} · {f['date']}", f["headline"], "", f.get("url")
else:
    n = by_id[nid]
    src_tag, src_head, src_body, url = f"{nid} · {n['source']} · {n['date']}", n["headline"], n["body"], None
tags = (f'<div class="tags"><span class="tag">{esc(src_tag)}</span>'
        f'<span class="tag">Confidence {ev["confidence"]:.0%}</span>'
        + (f'<a class="tag" href="{esc(url)}" target="_blank">Open article</a>' if url else "") + "</div>")
gist = src_head if len(src_head) <= 200 else src_head[:200].rsplit(" ", 1)[0] + "…"
if ev["relevant"]:
    hit = next((n for n in res["graph"]["nodes"] if n["id"] == ev["company_id"]), {})
    where = "".join(f" · {x}" for x in (f"Tier {hit['tier']}" if hit.get("tier") else "", ev.get("location") or "") if x)
    st.html(f'<div class="event"><div class="line">{lbl("Disrupted", "red")}<b>{esc(ev["company_name"])}</b>{esc(where)}'
            f' — outage {ev["weeks"]:g} weeks · {esc(", ".join(map(short, ev["materials"])))}</div>'
            f'<div class="sub">{esc(gist)}</div>{tags}</div>')
else:
    st.html(f'<div class="event ok"><div class="line">{lbl("No alert", "green")}<b>No supply risk for our network</b></div>'
            f'<div class="sub">{esc(gist)}</div><div class="sub">{esc(ev["rationale"])}</div>{tags}</div>')


def evidence() -> None:
    c1, c2 = st.columns([1.15, 1], gap="medium")
    with c1.container(border=True, key="panel_source"):
        title("Event extraction")
        st.html(f'<div class="quote"><b>{esc(src_head)}</b>' + (f"<br>{esc(src_body)}" if src_body else "") + "</div>"
                f'<div class="note">Confidence {ev["confidence"]:.0%} · {esc(status)}</div>'
                f'<div class="note">{esc(ev["rationale"])}</div>')
    with c1.container(border=True, key="panel_assumptions"):
        title("Assumptions")
        st.html('<ul class="rows">' + "".join(
            f'<li>{lbl("Inferred", "amber")}{esc(x.removeprefix("Inferred (unverified) link used: ").replace(" -> ", " → "))}</li>'
            if x.startswith("Inferred") else f"<li>{esc(x)}</li>" for x in res["assumptions"]) + "</ul>")
    sens = res.get("sensitivity") if ev["relevant"] else None
    if sens:
        with c2.container(border=True, key="panel_sensitivity"):
            title("Verified vs inferred links",
                  "Lost margin without mitigation if the inferred links are real, and if only verified links exist")
            if {"with_inferred_margin_eur", "verified_only_margin_eur"} <= sens.keys():
                st.html(stats([("Incl. inferred links", f"€{sens['with_inferred_margin_eur']:,}", "as simulated"),
                               ("Verified links only", f"€{sens['verified_only_margin_eur']:,}", "inferred links removed"),
                               ("Depends on inferred links", f"€{sens.get('delta_margin_eur', 0):,}",
                                f"{sens.get('delta_meters', 0):,} m of pipe")]))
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
                    st.html('<ul class="rows">' + "".join(
                        f'<li>{lbl("Inferred", "amber")}{esc(k)}' + (f": {esc(', '.join(v))}" if v else "") + "</li>"
                        for k, v in links.items()) + "</ul>")
            else:
                st.json(sens, expanded=False)


def signals() -> None:
    if scan:
        with st.container(border=True, key="panel_feed"):
            flagged = [f for f in scan if f["relevant"]]
            modes = ", ".join(sorted({str(f.get("method", "")) for f in scan} - {""}))
            title("Risk feed", f"{len(flagged)} of {len(scan)} items flagged as supply risks"
                               + (f" ({modes} extraction)" if modes else "") + ". Analyse one under Source → Risk feed.")
            df = pd.DataFrame(scan)
            df["weeks"] = [f"{w:g}" if r and isinstance(w, (int, float)) else "" for w, r in zip(df["weeks"], df["relevant"])]
            df = df.fillna("").assign(relevant=lambda d: d["relevant"].map({True: "Risk", False: "—"}))
            df["material"] = df["material"].str.replace("M_", "").str.replace(",", ", ")
            order = ("relevant", "id", "date", "source", "headline", "supplier_id", "material", "weeks", "confidence")
            st.dataframe(df, hide_index=True, column_order=[c for c in order if c in df.columns], column_config={
                "relevant": st.column_config.TextColumn("Status", width=60), "id": st.column_config.TextColumn("ID", width=45),
                "date": st.column_config.TextColumn("Date", width=90), "source": "Source",
                "headline": st.column_config.TextColumn("Headline", width=360),
                "supplier_id": st.column_config.TextColumn("Supplier", width=70),
                "material": st.column_config.TextColumn("Materials", width=90),
                "weeks": st.column_config.TextColumn("Weeks", width=60),
                "confidence": st.column_config.NumberColumn("Confidence", format="percent", width=85)})
    if not ev["relevant"]:
        return
    rows = lambda key: [x for x in res.get(key) or [] if isinstance(x, dict)]  # noqa: E731
    c1, c2 = st.columns(2, gap="medium")
    with c1.container(border=True, key="panel_weather"):
        title("Weather at affected sites", "7-day forecast for the affected suppliers and plants")
        weather = [w for w in rows("weather") if w.get("alert")]
        if weather:
            lines = []
            for w in weather:
                alert = str(w["alert"]).removeprefix("ILLUSTRATIVE ")
                tag = lbl("Illustrative") if w.get("source") == "illustrative" else lbl("Forecast")
                lines.append(f'<li>{tag}<b>{esc(w.get("name", w.get("supplier_id", "")))}</b>: '
                             f"{esc(alert[:1].upper() + alert[1:])}</li>")
            st.html('<ul class="rows">' + "".join(lines) + "</ul>")
        else:
            st.html('<p class="note">No weather alert.</p>')
    with c2.container(border=True, key="panel_prices"):
        title("Material prices", "Illustrative synthetic price series, not market data")
        names = {n["id"]: n["name"] for n in (res.get("graph") or {}).get("nodes", [])}
        lines = []
        for p in rows("prices"):
            m = str(p.get("material", ""))
            price = f"€{p['price_eur_t']:,.0f}/t" if isinstance(p.get("price_eur_t"), (int, float)) else ""
            change = f"{p['change_pct']:+g}%" if isinstance(p.get("change_pct"), (int, float)) else ""
            name = names.get(m, short(m))
            alert = str(p.get("alert") or "").removesuffix(" (illustrative)").removeprefix(f"{name} ")
            lines.append(f'<li>{lbl("Alert", "amber") if alert else ""}<b>{esc(name)}</b> '
                         + esc(" · ".join(x for x in (price, alert or change) if x)) + "</li>")
        st.html('<ul class="rows">' + "".join(lines) + "</ul>" if lines else '<p class="note">No price data.</p>')


def ask() -> None:
    st.html('<p class="note">Answers come only from the graph, the simulation and the data files, with the evidence '
            'listed. Questions outside the data are answered with "unknown".</p>')
    for role, text, evid in st.session_state.chat:
        with st.chat_message(role, avatar=":material/person:" if role == "user" else ":material/analytics:"):
            st.write(text)
            if evid:
                st.caption("Evidence: " + "; ".join(evid))
    if q := st.chat_input("e.g. What if our main polymer granulate supplier cannot deliver for four weeks?"):
        ans = call("/chat", {"question": q})[0]
        st.session_state.chat += [("user", q, []), ("assistant", ans["answer"], ans.get("evidence", []))]
        st.rerun()


if not ev["relevant"]:
    t_ev, t_sig, t_ask = st.tabs(["Evidence & assumptions", "Signals", "Ask"])
    with t_ev:
        evidence()
    with t_sig:
        signals()
    with t_ask:
        ask()
    st.stop()

a, b = res["sim_no_mitigation"], res["sim_mitigated"]
alts = res["alternatives"]
node_names = {n["id"]: n["name"] for n in res["graph"]["nodes"]}


def pair_label(key: str) -> str:
    """"P_HAM/M_PE100" -> "Werk Hamm · PE100" (names from the graph, no new figures)."""
    plant, mat = key.split("/", 1)
    return f"{node_names.get(plant, plant)} · {short(mat)}"


st.html(f'<div class="note" style="margin-top:.2rem">Impact of a {weeks:g}-week outage without mitigation</div>' + stats([
    ("First shortage", first_day(a["first_shortage_day"]), f"with mitigation: {first_day(b['first_shortage_day'])}"),
    ("Lost output", f"{a['total_lost_meters']:,} m", f"with mitigation: {b['total_lost_meters']:,} m of pipe"),
    ("Lost margin", f"€{a['total_lost_margin_eur']:,}", f"with mitigation: €{b['total_lost_margin_eur']:,}"),
    ("Extra mitigation cost", f"€{b['mitigation_extra_cost_eur']:,}", "spot-buying premium")]))

g_col, r_col = st.columns([2.2, 1], gap="medium")
with g_col.container(border=True, key="panel_graph"):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.html('<div class="ttl">Supply chain</div>', width="content")
        st.space("stretch")
        focus = st.toggle("Affected chain only", value=True, help="Hide suppliers and materials the event does not reach")
        view = st.segmented_control("View", ["Graph", "Map"], default="Graph", required=True, label_visibility="collapsed")
    if view == "Map":
        pts = pd.DataFrame([x for x in res["graph"]["nodes"] if x.get("lat") is not None])
        pts["color"] = [RED if i == ev["company_id"] else AMBER if f else "#9CA3AF" for i, f in zip(pts["id"], pts["affected"])]
        st.map(pts, latitude="lat", longitude="lon", color="color", size=25000, height=420)
    else:
        st.graphviz_chart(dot(res["graph"], ev["company_id"], {x["supplier_id"]: x["name"] for x in alts}, focus),
                          width="stretch", height=520)  # fixed height: scales down to fit, never grows past the fold
    st.html('<div class="legend">' + "".join(f'<span><span class="dot" style="border-color:{c};background:{TINT[c]}">'
                                            f"</span>{t}</span>" for c, t in ((RED, "disrupted"), (AMBER, "affected"),
                                                                              (GREEN, "alternative"), (GREY, "unaffected")))
            + '<span><span class="ln"></span>verified</span><span><span class="ln dashed"></span>inferred</span>'
              "<span>hover a link for its evidence</span></div>")

with r_col.container(border=True, key="panel_action"):
    # the API's recommendation text, one clause per line (split only at "; " and ". ", words and figures unchanged)
    steps = [x.rstrip(";") for x in re.split(r"(?<=[.;])\s+", res.get("recommendation") or "") if x.strip()]
    rfq = [{x["supplier_id"]: x["name"] for x in alts}.get(m["supplier_id"], m["supplier_id"]) for m in res["emails"]]
    st.html('<div class="ttl">Recommended action</div>'
            + ('<ul class="rows rec">' + "".join(f"<li>{esc(x[:1].upper() + x[1:])}</li>" for x in steps) + "</ul>"
               if steps else '<p class="note">No recommendation for this scenario.</p>')
            + (f'<p class="note">RFQ drafts for {esc(", ".join(rfq))}: see Alternatives &amp; RFQ.</p>' if rfq else ""))

t_imp, t_alt, t_ev, t_sig, t_ask = st.tabs(["Impact", "Alternatives & RFQ", "Evidence & assumptions", "Signals", "Ask"])
with t_imp:
    c1, c2 = st.columns(2, gap="medium")
    if a.get("stock_t_by_day"):
        with c1.container(border=True, key="panel_runway"):
            title("Stock runway", "Stock in tonnes per day, without and with mitigation")
            pair = st.selectbox("Plant and material", list(a["stock_t_by_day"]), format_func=pair_label)
            runway = pd.DataFrame([{"day": d, "stock_t": v, "scenario": s}
                                   for s, sim in (("No mitigation", a), ("Mitigated", b))
                                   for d, v in enumerate(sim.get("stock_t_by_day", {}).get(pair, []))])
            chart = alt.Chart(runway).mark_line(strokeWidth=2).encode(
                x=alt.X("day:Q", title="Day"), y=alt.Y("stock_t:Q", title="Stock (t)"), color=SCENARIO,
                tooltip=["scenario", "day", alt.Tooltip("stock_t:Q", title="Stock (t)")])
            best = next((x for x in alts if x["material"] == pair.split("/")[-1] and not x["upstream_risk"]), None)
            if best:
                chart += alt.Chart(pd.DataFrame([{"day": best["ready_in_days"]}])).mark_rule(
                    strokeDash=[4, 4], color=GREEN).encode(x="day:Q", tooltip=[alt.Tooltip("day:Q", title=f"{best['name']} ready")])
            st.altair_chart(styled(chart.properties(height=250)), width="stretch")
            if best:
                st.html(f'<p class="note">Dashed line: {esc(best["name"])} ready on day {best["ready_in_days"]}.</p>')
    with c1.container(border=True, key="panel_coverage"):
        title("Stock coverage", "Days of full consumption covered by stock, and the first shortage day")
        day = lambda d: f"day {d}" if d is not None else "—"  # noqa: E731
        grid(["Plant · material", "Cover (days)", "Shortage", "With mitigation"],
             [[pair_label(k), f"{v:g}", day(a["first_shortage_day"].get(k)), day(b["first_shortage_day"].get(k))]
              for k, v in a["inventory_coverage_days"].items()], num=1)
    if res.get("scenario_table"):
        with c2.container(border=True, key="panel_outage"):
            title("Outage length", "Lost margin and output for 2, 4 and 8 weeks, without and with mitigation")
            df = table(res["scenario_table"])
            if df is not None and {"weeks", "mitigation", "total_lost_meters", "total_lost_margin_eur"} <= set(df.columns):
                df["outage"] = df["weeks"].map(lambda w: f"{w:g} weeks")
                df["scenario"] = df["mitigation"].map({False: "No mitigation", True: "Mitigated"})
                st.altair_chart(styled(alt.Chart(df).mark_bar().encode(
                    x=alt.X("outage:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)), xOffset="scenario:N",
                    y=alt.Y("total_lost_margin_eur:Q", title="Lost margin",
                            axis=alt.Axis(labelExpr="'€' + format(datum.value, '~s')")), color=SCENARIO,
                    tooltip=["outage", "scenario", alt.Tooltip("total_lost_meters:Q", title="Lost output (m)", format=","),
                             alt.Tooltip("total_lost_margin_eur:Q", title="Lost margin (€)", format=",")])
                    .properties(height=230)), width="stretch")
                fig = lambda v: f"{v:,}" if isinstance(v, (int, float)) else "—"  # noqa: E731
                grid(["Outage (weeks)", "Scenario", "Lost output (m)", "Lost margin (€)", "Extra cost (€)"],
                     [[f"{r['weeks']:g}", "Mitigated" if r["mitigation"] else "No mitigation", fig(r["total_lost_meters"]),
                       fig(r["total_lost_margin_eur"]), fig(r.get("mitigation_extra_cost_eur"))]
                      for r in res["scenario_table"]], num=2)
            else:
                show(res["scenario_table"])
    with st.container(border=True, key="panel_products"):
        title("Lost output per product", "Metres of pipe, without and with mitigation")
        prows = [dict(p, scenario=s) for s, sim in (("No mitigation", a), ("Mitigated", b)) for p in sim["affected_products"]]
        if prows:
            st.altair_chart(styled(alt.Chart(pd.DataFrame(prows)).mark_bar().encode(
                x=alt.X("product:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)), xOffset="scenario:N",
                y=alt.Y("lost_meters:Q", title="Lost output (m)", axis=alt.Axis(format="~s")), color=SCENARIO,
                tooltip=["product", "plant", "scenario", alt.Tooltip("lost_meters:Q", title="Lost output (m)", format=","),
                         alt.Tooltip("lost_margin_eur:Q", title="Lost margin (€)", format=","),
                         alt.Tooltip("lost_revenue_eur:Q", title="Lost revenue (€)", format=",")])
                .properties(height=220)), width="stretch")
        else:
            st.html('<p class="note">No product loses output in this scenario.</p>')

with t_alt:
    with st.container(border=True, key="panel_alternatives"):
        title("Alternative suppliers", "Sorted by ready day, then price. Ready day = lead time plus any qualification.")
        if alts:
            df = pd.DataFrame(alts).assign(
                material=lambda d: d["material"].map(short),
                needs_qualification=lambda d: d["needs_qualification"].map({True: "required", False: "—"}),
                upstream_risk=lambda d: d["upstream_risk"].map({True: "exposed", False: "—"}))
            cols = ["rank", "name", "material", "ready_in_days", "needs_qualification", "spare_t_per_month",
                    "price_eur_t", "price_premium_pct", "upstream_risk"]
            st.dataframe(df[[c for c in cols if c in df.columns]], hide_index=True, column_config={
                "rank": st.column_config.NumberColumn("#", width="small"), "name": "Supplier", "material": "Material",
                "ready_in_days": st.column_config.NumberColumn("Ready", format="day %d"),
                "needs_qualification": "Qualification",
                "spare_t_per_month": st.column_config.NumberColumn("Spare (t/month)", format="localized"),
                "price_eur_t": st.column_config.NumberColumn("Price (€/t)", format="localized"),
                "price_premium_pct": st.column_config.NumberColumn("Premium", format="%.0f%%"),
                "upstream_risk": "Upstream risk"})
            st.html('<p class="note">Upstream risk "exposed": the alternative itself depends on the disrupted supplier.</p>')
        else:
            st.html('<p class="note">No alternative supplier in the data for these materials.</p>')
    if res["emails"]:
        with st.container(border=True, key="panel_rfq"):
            title("RFQ drafts", "Drafts only: review, edit and send them yourself. Nothing is sent from here.")
            names = {x["supplier_id"]: x["name"] for x in alts}
            labels = [f"{names.get(m['supplier_id'], m['supplier_id'])} · "
                      f"{', '.join(map(short, m.get('materials') or [m['material']]))}" for m in res["emails"]]
            i = st.segmented_control("Supplier", list(range(len(labels))), format_func=labels.__getitem__, default=0,
                                     required=True, key=f"rfq{hash(tuple(labels))}", label_visibility="collapsed")
            m = res["emails"][i]  # widgets keyed by content: a new scenario replaces the draft instead of keeping stale text
            subject = st.text_input("Subject", m["subject"], key=f"subj{i}{hash(m['subject'])}")
            mail = st.text_area("Body", m["body"], height=260, key=f"body{i}{hash(m['body'])}")
            with st.popover("Copy", icon=":material/content_copy:"):
                st.code(f"Subject: {subject}\n\n{mail}", language=None, wrap_lines=True)

with t_ev:
    evidence()
with t_sig:
    signals()
with t_ask:
    ask()
