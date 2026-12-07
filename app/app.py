"""TierN Risk dashboard. Owner: D.  Run from the repo root: streamlit run app/app.py
Reads the REST API (API_URL, default http://localhost:8000); if it is down, runs the backend in-process.
Displays only what the API returns: no business numbers are computed here. Optional response fields
(scenario_table, sensitivity, weather, prices, market, stock_t_by_day, recommendation) are shown when present.
Plain language first: every panel says what it shows, the "How to read this page" popover explains the terms.
"""
import os
import re
import sys
import textwrap
from datetime import datetime
from html import escape as esc
from urllib.parse import parse_qsl, quote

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
NOTHING, ORDERS = "Do nothing", "Recommended orders"
SCENARIO = alt.Color("scenario:N", legend=alt.Legend(orient="top", title=None, labelLimit=0),
                     scale=alt.Scale(domain=[NOTHING, ORDERS], range=[RED, GREEN]))
COLUMNS = {"t3": "Tier 3 suppliers", "t2": "Tier 2 suppliers", "t1": "Tier 1 (direct)", "plant": "Our plants",
           "material": "Materials", "product": "Our products"}
TIER = {1: "our direct supplier", 2: "supplies our direct suppliers", 3: "supplies our suppliers' suppliers"}
SOURCES_ALL = ["Demo news", "Risk feed", "Your own text"]
EXAMPLES = ["What if our main polymer granulate supplier cannot deliver for four weeks?",
            "Which suppliers does the PE100 pressure pipe 110mm SDR11 depend on?",
            "What if Rhine Crackers stops for 6 weeks?"]
# demo news N2-N4 are deliberate false alarms: they show the system does not raise an alert for news that cannot hurt us
FALSE_ALARMS = {
    "N2": "The strike lasted one day and is already over. Our stock easily covers a delay that short.",
    "N3": "A snow warning for two days. No supplier stops producing, so our deliveries keep coming.",
    "N4": "The company is not one of our suppliers, and a profit report does not stop any delivery.",
}
IDS = re.compile(r" \((?:S|P_)\w+\)|\bS\d{2}, ")  # "Gulf Polymers Trading (S08)" -> name only, "(S11, tier 2" -> "(tier 2"


def no_ids(text: str) -> str:
    """Drop supplier/plant ids from texts the backend writes for people (names stay)."""
    return IDS.sub("", str(text))


GLOSSARY = """
- **Tier 1, 2, 3**: Tier 1 is our direct supplier. Tier 2 supplies our Tier 1 suppliers. Tier 3 is one step further up,
  e.g. the cracker or refinery that makes the raw material.
- **Confirmed / unconfirmed link** (solid / dashed line): confirmed = backed by a contract, a supplier declaration or a
  public report. Unconfirmed = estimated from customs, shipping or trade-press data; it may not exist.
- **Day 26**: 26 days after the news (the news is day 0).
- **Stock runs out**: the first day a plant has no stock left of a material; from then on it cannot make all its pipe.
- **Recommended orders**: buying the missing material from other suppliers, within their spare capacity.
- **Approval tests**: PE100 and PP from a new supplier must pass our tests before we can use them; this adds days.
- **Lost profit (margin)**: sales price minus cost, for the pipe we cannot make.
- **Extra cost of the orders**: what the other suppliers charge above our usual price.
- **Request for quote**: an e-mail asking a supplier for price and delivery date. Drafts only: nothing is sent.
- **Data**: all companies and figures are synthetic, except the World Bank oil and gas prices and the weather forecast.
"""


def _local(path: str, payload: dict | None):
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from backend import api
    path, _, query = path.partition("?")
    q = dict(parse_qsl(query))
    return {"/news": api.news, "/health": api.health, "/feed": api.feed,
            "/graph": lambda: api.graph_endpoint(q.get("disrupted", ""), q.get("materials") == "true"),
            "/trace": lambda: api.trace_endpoint(q["product"]),
            "/analyze": lambda: api.analyze(**payload), "/chat": lambda: api.chat.answer(**payload)}[path]()


def call(path: str, payload: dict | None = None) -> tuple:
    """(response JSON, api_online). Falls back to the in-process backend when the API is unreachable or older."""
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


@st.cache_data(show_spinner=False)
def network() -> dict:
    """The whole network with material nodes: names for ids, and the product list."""
    try:
        return call("/graph?materials=true")[0]
    except Exception:
        return {"nodes": [], "edges": []}


@st.cache_data(show_spinner="Tracing the supply chain…")
def trace(product: str) -> dict:
    return call(f"/trace?product={quote(product)}")[0]


@st.cache_data(show_spinner="Analysing the supply chain…")
def analyze(news_id: str | None, text: str | None, weeks: int, feed_id: str | None = None) -> tuple:
    return call("/analyze", {k: v for k, v in (("news_id", news_id), ("feed_id", feed_id), ("text", text), ("weeks", weeks)) if v})


NODES = network()["nodes"]
NAMES = {n["id"]: n["name"] for n in NODES}
PRODUCTS = [n["id"] for n in NODES if n["type"] == "product"]


def short(material: str) -> str:
    return material.removeprefix("M_")


@st.cache_data(show_spinner=False)
def raw_names() -> dict:
    """Names of raw materials (ethylene, …), which have no node in the network graph: from the product traces."""
    out = {}
    for p in PRODUCTS:
        try:
            out |= {x["material"]: x["material_name"] for m in trace(p)["materials"] for x in m["links"]}
        except Exception:  # an older API without /trace and no local fallback: the id is shown instead
            pass
    return out


def mname(material: str) -> str:
    """"M_PE100" -> "PE100 granulate"."""
    return NAMES.get(material) or raw_names().get(material) or short(material)


def and_list(items: list[str]) -> str:
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def first_day(days: dict) -> str:
    return f"day {min(days.values())}" if days else "never"


def lbl(text: str, tone: str = "grey") -> str:
    """Small status label. red = supplier down, amber = hit or unconfirmed, green = OK, grey = neutral."""
    return f'<span class="lbl {tone}">{esc(text)}</span>'


def stats(cells: list[tuple[str, str, str]]) -> str:
    """Row of figures (label, value, note); every value is formatted straight from the API response."""
    return '<div class="stats">' + "".join(
        f'<div class="stat"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div><div class="s">{esc(s)}</div></div>'
        for k, v, s in cells) + "</div>"


def title(text: str, note: str = "") -> None:
    st.html(f'<div class="ttl">{esc(text)}</div>' + (f'<div class="note">{esc(note)}</div>' if note else ""))


def intro(text: str) -> None:
    st.html(f'<p class="intro">{esc(text)}</p>')


def styled(chart):
    """Shared chart style: palette, light grid, muted axes."""
    return (chart.configure_axis(gridColor=BORDER, domainColor=BORDER, tickColor=BORDER, labelColor=MUTED,
                                 titleColor=MUTED, titleFontWeight="normal")
            .configure_legend(labelColor=TEXT).configure_view(strokeWidth=0))


def kind_of(n: dict) -> str:
    if n["type"] == "supplier":
        return f"Tier {n['tier']} supplier"
    if n["type"] == "material":
        return "component" if n.get("category") == "component" else "material"
    return {"plant": "our plant", "product": "our product"}.get(n["type"], n["type"])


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
        kind = kind_of(n)
        name = "<BR/>".join(map(esc, textwrap.wrap(n["name"], 12, break_long_words=False)))
        label = f'<{name}<BR/><FONT POINT-SIZE="11" COLOR="{MUTED}">{esc(kind)}</FONT>>'
        tip = f"{n['name']} · {kind}".replace('"', "'")
        out.append(f'"{n["id"]}" [label={label}, color="{color}", fillcolor="{TINT[color]}", '
                   f'fontcolor="{MUTED if color == GREY else TEXT}", tooltip="{tip}"];')
    for e in (e for e in g["edges"] if e["src"] in nodes and e["dst"] in nodes):
        share = f", {e['share']:.0%} of their supply" if e["share"] is not None else ""  # hover text: labels would shrink the graph
        evidence = str(e.get("evidence", "")).replace('"', "'")
        tip = f"{'confirmed' if e['verified'] else 'unconfirmed (estimated)'} · {mname(e['material'])}{share} · {evidence}"
        out.append(f'"{e["src"]}" -> "{e["dst"]}" [style={"solid" if e["verified"] else "dashed"}, '
                   f'color="{AMBER if e["affected"] else GREY}", penwidth={1.6 if e["affected"] else 1}, '
                   f'tooltip="{tip}"];')
    filled = [(c, ids) for c, ids in cols.items() if ids]
    for c, _ in filled:  # column label, e.g. "TIER 2 SUPPLIERS"
        out.append(f'"col_{c}" [shape=plaintext, style="", label=<<FONT POINT-SIZE="11" COLOR="{MUTED}"><B>'
                   f'{esc(COLUMNS.get(c, c).upper())}</B></FONT>>];')
    out += ["{rank=same; " + " ".join(f'"{i}";' for i in [f"col_{c}", *ids]) + "}" for c, ids in filled]
    out += [f'"col_{a[0]}" -> "col_{b[0]}" [style=invis];' for a, b in zip(filled, filled[1:])]  # keep column order
    return "\n".join(out + ["}"])


def legend(alternative: bool = True) -> None:
    boxes = [(RED, "supplier that is down"), (AMBER, "hit by the outage")]
    boxes += [(GREEN, "can step in (alternative)")] if alternative else []
    st.html('<div class="legend">' + "".join(f'<span><span class="dot" style="border-color:{c};background:{TINT[c]}">'
                                            f"</span>{t}</span>" for c, t in boxes + [(GREY, "not affected")])
            + '<span><span class="ln"></span>confirmed link</span>'
              '<span><span class="ln dashed"></span>unconfirmed link (estimated)</span>'
              "<span>Hover a box or a line for details.</span></div>")


def table(data) -> pd.DataFrame | None:
    """Best-effort DataFrame for optional fields whose exact shape may still change."""
    try:
        df = pd.json_normalize(data) if isinstance(data, list) else pd.DataFrame(data)
        return df if not df.empty else None
    except (ValueError, TypeError):
        return None


def grid(head: list[str], rows: list[list], num: int, wrap: int | None = None, widths: list[str] | None = None) -> None:
    """Small static table as HTML; columns from index `num` on are right-aligned, column `wrap` may wrap its text.
    widths: column widths (e.g. "40%"): every cell wraps, so all columns fit the panel."""
    n = lambda i: f' class="{"n" if i >= num else ""}{" w" if i == wrap else ""}"'  # noqa: E731
    w = lambda i: f' style="width:{widths[i]}"' if widths else ""  # noqa: E731
    st.html(f'<table class="t{" wrap" if widths else ""}"><tr>'
            + "".join(f"<th{n(i)}{w(i)}>{esc(h)}</th>" for i, h in enumerate(head)) + "</tr>"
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
[data-testid="stSidebar"] [role="radiogroup"] p{font-size:.85rem;line-height:1.35}
[data-testid="stApp"]{font-variant-numeric:tabular-nums}
[class*="st-key-panel_"]{background:#fff}
.st-key-topbar{margin-right:2.5rem;padding-bottom:.4rem;border-bottom:1px solid var(--border)}
.mark{white-space:nowrap;font-weight:700;font-size:1.1rem;letter-spacing:-.01em}
.meta,.note{color:var(--muted);font-size:.8rem}
.intro{color:var(--muted);font-size:.88rem;margin:.1rem 0 .2rem}
.ttl{font-weight:600;font-size:.95rem}
.side{font-weight:600;font-size:.95rem;margin-bottom:-.25rem}
.lbl{display:inline-block;font-size:.66rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase;line-height:1.35;
  padding:0 .35rem;border:1px solid currentColor;border-radius:3px;vertical-align:.12em;margin-right:.35rem}
.lbl.red{color:var(--red)}.lbl.amber{color:var(--amber)}.lbl.green{color:var(--green)}.lbl.grey{color:var(--muted)}
.event{background:#fff;border:1px solid var(--border);border-left:3px solid var(--red);border-radius:6px;padding:.7rem 1rem}
.event.ok{border-left-color:var(--green)}
.event .line{font-size:1.05rem;line-height:1.45}
.event .sub{color:var(--muted);font-size:.85rem;margin-top:.15rem}
.summary{font-size:1rem;line-height:1.5;margin:.55rem 0 .1rem}
.brief{display:grid;grid-template-columns:repeat(3,1fr);gap:.6rem;margin:.2rem 0 .1rem}
.brief .card{background:#fff;border:1px solid var(--border);border-radius:6px;padding:.6rem .9rem;font-size:.9rem;line-height:1.45}
.brief .card:first-child{border-left:3px solid var(--red)}
.brief.ok .card:first-child{border-left-color:var(--green)}
.brief .q{color:var(--muted);font-size:.72rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase;margin-bottom:.25rem}
.brief .sub{color:var(--muted);font-size:.8rem;margin-top:.3rem}
.brief .effect{font-weight:600;color:var(--green);margin-bottom:.1rem}
.brief ul.rows li{font-size:.85rem;padding:.25rem 0}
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
table.t td.w,table.t.wrap td{white-space:normal}
table.t.wrap{table-layout:fixed}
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
SOURCES = SOURCES_ALL if scan else [s for s in SOURCES_ALL if s != "Risk feed"]
for k, v in (("news", DEMO_NEWS), ("chat", []), ("src", "Demo news")):
    st.session_state.setdefault(k, v)
if st.session_state.src not in SOURCES:
    st.session_state.src = "Demo news"


def trigger_demo():
    st.session_state.update(news=DEMO_NEWS, custom="", src="Demo news", weeks=4)


def item_weeks(i: str | None):
    """Outage length the feed item states (relevant items only), so the scenario matches the headline."""
    f = feed_by_id.get(i or next(iter(feed_by_id), ""))
    return min(f["weeks"], 52) if f and f["relevant"] and f["weeks"] else None  # /analyze accepts 0 < weeks <= 52


def follow_feed():
    if st.session_state.get("src") == "Risk feed" and (w := item_weeks(st.session_state.get("feed"))):
        st.session_state.weeks = w


with st.sidebar:
    st.html('<div class="side">1. Pick a news event</div>')
    src = st.segmented_control("Where from", SOURCES, label_visibility="collapsed", key="src", required=True, width="stretch", on_change=follow_feed)
    nid = fid = None
    custom = ""
    if src == "Demo news":
        nid = st.radio("Demo news item", list(by_id), key="news",
                       format_func=lambda i: by_id[i]["headline"].split(";")[0]
                       + (" (false alarm)" if i in FALSE_ALARMS else ""), label_visibility="collapsed")
        st.html('<div class="note">False alarms are deliberate tests: news that sounds risky but cannot hurt our '
                "supply. No alert should appear.</div>")
    elif src == "Risk feed":
        fid = st.selectbox("News scanned by the risk feed", list(feed_by_id), key="feed", on_change=follow_feed,
                           format_func=lambda i: ("⚠ " if feed_by_id[i]["relevant"] else "") + feed_by_id[i]["headline"])
        f = feed_by_id[fid]
        st.html(f'<div class="note">{lbl("Supply risk", "red") if f["relevant"] else lbl("No risk")}'
                f'{esc(f["date"])} · {esc(f.get("source") or "synthetic")}</div>')
    else:
        custom = st.text_area("News text", key="custom", height=150,
                              placeholder="Paste a news article or headline, e.g. 'Fire at Rhine Crackers, "
                                          "output halted for six weeks'").strip()
    options = sorted({*WEEKS, *([item_weeks(fid)] if fid and item_weeks(fid) else [])})
    if st.session_state.get("weeks") not in options:
        st.session_state.weeks = 4
    st.html('<div class="side">2. How long might the outage last?</div><div class="note">We assume the supplier '
            "delivers nothing for this many weeks. Switch to compare: a longer outage costs more.</div>")
    weeks = st.segmented_control("Weeks", options, key="weeks", required=True, width="stretch",
                                 format_func=lambda w: f"{w:g}",
                                 help="The simulation assumes the supplier delivers nothing for this many weeks. "
                                      "A risk-feed item sets the length its headline states.")
    st.space("small")
    st.button("Back to the demo event", on_click=trigger_demo, width="stretch", key="reset",
              help="Polyvest Petrochemicals stops for 4 weeks")


def topbar(status: str = "") -> None:
    with st.container(horizontal=True, vertical_alignment="center", key="topbar"):
        st.html('<span class="mark">TierN Risk</span> <span class="meta">&nbsp;supply-chain early warning</span>',
                width="content")
        with st.popover("How to read this page", icon=":material/help:"):
            st.markdown(GLOSSARY)
            if status:
                st.caption(f"Technical status: {status}")
        st.html('<div class="meta">Synthetic demo data · e-mails are drafts, never sent</div>', width="stretch")


if src == "Your own text" and not custom:
    topbar()
    intro("Paste a news text in the sidebar to analyse it.")
    st.stop()
try:
    res, online = analyze(nid, custom or None, weeks, fid)
except Exception as e:  # never a blank crash on stage: say what failed and keep the sidebar usable
    topbar()
    st.error(f"Analysis failed for this input ({type(e).__name__}: {e}). Pick another item or go back to the demo event.")
    st.stop()
ev = res["event"]
llm = (ev.get("method") or ("keyword" if "no LLM" in ev.get("rationale", "") else "llm")).startswith("llm")
graph_src = {"neo4j": "graph: Neo4j", "csv": "graph: CSV files"}.get((res.get("graph") or {}).get("source"))
status = " · ".join(x for x in ("live API" if online else "offline mode",
                                "read by AI" if llm else "read by keyword rules", graph_src) if x)
topbar(status)
NAMES |= {n["id"]: n["name"] for n in (res.get("graph") or {}).get("nodes", [])}

if custom:
    src_tag, src_head, src_body, url = "Your own text", custom, "", None
elif fid:
    f = feed_by_id[fid]
    src_tag, src_head, src_body, url = f"Risk feed · {f.get('source') or 'synthetic'} · {f['date']}", f["headline"], "", f.get("url")
else:
    n = by_id[nid]
    src_tag, src_head, src_body, url = f"{n['source']} · {n['date']}", n["headline"], n["body"], None
tags = (f'<div class="tags"><span class="tag">{esc(src_tag)}</span>'
        f'<span class="tag">Detection confidence {ev["confidence"]:.0%}</span>'
        + (f'<a class="tag" href="{esc(url)}" target="_blank">Open article</a>' if url else "") + "</div>")
gist = src_head if len(src_head) <= 200 else src_head[:200].rsplit(" ", 1)[0] + "…"


def brief(happened: str, means: str, todo: str, ok: bool = False) -> None:
    """The page in 10 seconds: what happened, what it means for us, what we should do (HTML, already escaped)."""
    cards = (("What happened", happened), ("What it means for us", means), ("What we should do now", todo))
    st.html(f'<div class="brief{" ok" if ok else ""}">' + "".join(
        f'<div class="card"><div class="q">{q}</div><div class="a">{a}</div></div>' for q, a in cards) + "</div>")

def evidence() -> None:
    c1, c2 = st.columns([1.15, 1], gap="medium")
    with c1.container(border=True, key="panel_source"):
        title("What the system read", "The news text, and how the supplier, materials and outage length were found in it")
        st.html(f'<div class="quote"><b>{esc(src_head)}</b>' + (f"<br>{esc(src_body)}" if src_body else "") + "</div>"
                f'<div class="note">Detection confidence {ev["confidence"]:.0%} · '
                f'{"read by AI (LLM)" if llm else "read by keyword rules (no AI)"}</div>'
                f'<div class="note">{esc(no_ids(ev["rationale"]))}</div>')
    if not ev["relevant"]:
        return
    with c1.container(border=True, key="panel_assumptions"):
        title("Assumptions", "What the simulation takes as given")
        st.html('<ul class="rows">' + "".join(
            f'<li>{lbl("Unconfirmed link", "amber")}{esc(x.removeprefix("Inferred (unverified) link used: ").replace(" -> ", " → "))}</li>'
            if x.startswith("Inferred") else f"<li>{esc(x)}</li>" for x in map(no_ids, res["assumptions"])) + "</ul>")
    sens = res.get("sensitivity")
    if sens:
        with c2.container(border=True, key="panel_sensitivity"):
            title("How much rests on unconfirmed links",
                  "Lost profit if we do nothing: once assuming the unconfirmed links are real, once with confirmed links only")
            if {"with_inferred_margin_eur", "verified_only_margin_eur"} <= sens.keys():
                st.html(stats([("If unconfirmed links are real", f"€{sens['with_inferred_margin_eur']:,}", "as simulated"),
                               ("Confirmed links only", f"€{sens['verified_only_margin_eur']:,}", "unconfirmed links removed"),
                               ("Rests on unconfirmed links", f"€{sens.get('delta_margin_eur', 0):,}",
                                f"{sens.get('delta_meters', 0):,} m of pipe")]))
                links = {}  # "S11->S02 M_PE100" -> {"Polyvest Petrochemicals → Baltic Compounds": ["PE100 granulate", ...]}
                for x in sens.get("inferred_edges", []):
                    try:
                        pair, mat = x.split(" ", 1)
                        a_, b_ = pair.split("->")
                        links.setdefault(f"{NAMES.get(a_, a_)} → {NAMES.get(b_, b_)}", []).append(mname(mat))
                    except ValueError:
                        links.setdefault(x, [])
                if links:
                    st.html('<ul class="rows">' + "".join(
                        f'<li>{lbl("Unconfirmed link", "amber")}{esc(k)}' + (f": {esc(', '.join(v))}" if v else "") + "</li>"
                        for k, v in links.items()) + "</ul>")
                    st.html('<p class="note">Worth confirming with the supplier: if the link is real, the loss is higher.</p>')
            else:
                st.json(sens, expanded=False)


def signals() -> None:
    intro("News, weather and prices we watch for early signs of trouble.")
    if scan:
        with st.container(border=True, key="panel_feed"):
            flagged = [f for f in scan if f["relevant"]]
            title("Risk feed: news scanned automatically",
                  f"{len(flagged)} of {len(scan)} news items name one of our suppliers with a supply risk. "
                  "Open one in the sidebar: Where from → Risk feed.")
            grid(["Risk?", "Date", "Headline", "Our supplier", "Materials", "Weeks", "Confidence"],
                 [["Supply risk" if f["relevant"] else "No", f["date"], f["headline"],
                   NAMES.get(f.get("supplier_id") or "", f.get("supplier_id") or ""),
                   ", ".join(mname(m) for m in (f.get("material") or "").split(",") if m),
                   f"{f['weeks']:g}" if f["relevant"] and isinstance(f.get("weeks"), (int, float)) else "",
                   f"{f['confidence']:.0%}" if isinstance(f.get("confidence"), (int, float)) else ""] for f in scan],
                 num=5, widths=["11%", "11%", "34%", "15%", "13%", "7%", "9%"])
    if not ev["relevant"]:
        return
    rows = lambda key: [x for x in res.get(key) or [] if isinstance(x, dict)]  # noqa: E731
    c1, c2, c3 = st.columns(3, gap="medium")
    with c1.container(border=True, key="panel_weather"):
        title("Weather at the affected sites", "7-day forecast for the suppliers and plants hit by the outage")
        weather = [w for w in rows("weather") if w.get("alert")]
        if weather:
            lines = []
            for w in weather:
                alert = str(w["alert"]).removeprefix("ILLUSTRATIVE ")
                tag = lbl("Example") if w.get("source") == "illustrative" else lbl("Forecast")
                lines.append(f'<li>{tag}<b>{esc(w.get("name", w.get("supplier_id", "")))}</b>: '
                             f"{esc(alert[:1].upper() + alert[1:])}</li>")
            st.html('<ul class="rows">' + "".join(lines) + "</ul>")
        else:
            st.html('<p class="note">No weather warning.</p>')
    with c2.container(border=True, key="panel_prices"):
        title("Polymer prices (example data)", "Illustrative synthetic series, not market data")
        lines = []
        for p in rows("prices"):
            name = mname(str(p.get("material", "")))
            price = f"€{p['price_eur_t']:,.0f} per tonne" if isinstance(p.get("price_eur_t"), (int, float)) else ""
            change = f"{p['change_pct']:+g}%" if isinstance(p.get("change_pct"), (int, float)) else ""
            alert = str(p.get("alert") or "").removesuffix(" (illustrative)").removeprefix(f"{name} ")
            lines.append(f'<li>{lbl("Price jump", "amber") if alert else ""}<b>{esc(name)}</b>: '
                         + esc(" · ".join(x for x in (price, alert or change) if x)) + "</li>")
        st.html('<ul class="rows">' + "".join(lines) + "</ul>" if lines else '<p class="note">No price data.</p>')
    with c3.container(border=True, key="panel_market"):
        title("Oil and gas prices (World Bank, real data)",
              "Monthly World Bank prices of what our polymers are made from. A rise makes our materials dearer.")
        units = {"$/bbl": "per barrel", "$/mmbtu": "per MMBtu (energy unit)"}
        lines = []
        for m in rows("market"):
            try:
                month = datetime.strptime(str(m.get("month")), "%Y-%m").strftime("%b %Y")
            except ValueError:
                month = str(m.get("month", ""))
            price = f"${m['price']:,.2f} {units.get(m.get('unit'), m.get('unit', ''))}" if isinstance(m.get("price"), (int, float)) else ""
            moves = " · ".join(f"{c:+g}% in {n} months" for c, n in ((m.get("change_3m_pct"), 3), (m.get("change_12m_pct"), 12))
                               if isinstance(c, (int, float)))
            affects = [NAMES[x] for x in m.get("drives") or [] if x in NAMES]
            why = f"Affects {and_list(affects)}" + (f": {m['why']}" if m.get("why") else "") if affects else m.get("why", "")
            lines.append(f'<li>{lbl("Price jump", "amber") if m.get("alert") else ""}<b>{esc(str(m.get("commodity", "")))}</b>: '
                         f'{esc(" · ".join(x for x in (price, month) if x))}<br>{esc(moves)}'
                         f'<div class="note">{esc(why)}.</div></li>')
        st.html('<ul class="rows">' + "".join(lines) + "</ul>" if lines
                else '<p class="note">No World Bank series drives the affected materials.</p>')


def trace_tab() -> None:
    intro("Pick one of our products to see what it is made of and every supplier behind it, from our direct suppliers "
          "(Tier 1) up to Tier 3.")
    if not PRODUCTS:
        st.html('<p class="note">Product data is not available.</p>')
        return
    lost = (res.get("sim_no_mitigation") or {}).get("affected_products") or []
    default = next((p["product"] for p in lost if p["product"] in PRODUCTS), PRODUCTS[0])
    pid = st.selectbox("Product", PRODUCTS, index=PRODUCTS.index(default), key=f"trace_{default}",
                       format_func=lambda i: NAMES.get(i, i))
    t = trace(pid)
    g = res.get("graph") or {}
    hit_edges = {(e["src"], e["dst"], e["material"]) for e in g.get("edges", []) if e["affected"]}
    hit_nodes = {n["id"] for n in g.get("nodes", []) if n["affected"]}
    down = ev["company_id"] if ev["relevant"] else None
    links = [x for m in t["materials"] for x in m["links"]]
    tiers = {}
    for x in links:
        tiers.setdefault(x["tier"], set()).add(x["src_name"])
    unconfirmed = {(x["src"], x["dst"], x["material"]) for x in links if not x["verified"]}
    behind = and_list([f"{len(tiers[k])} Tier {k}" for k in sorted(tiers)])
    line = (f"<b>{esc(t['name'])}</b> is made at {esc(t['plant_name'])} from {len(t['materials'])} materials. "
            f"Behind it: {esc(behind)} suppliers"
            + (f"; {len(unconfirmed)} supply links are unconfirmed." if unconfirmed else "."))
    if down and any((x["src"], x["dst"], x["material"]) in hit_edges or x["src"] == down for x in links):
        line += f'<br>{lbl("At risk now", "red")}It depends on {esc(ev["company_name"])}, which is down.'
    elif down:
        line += f'<br>{lbl("Not hit", "green")}The current event does not reach this product.'
    st.html(f'<div class="summary">{line}</div>')
    nodes = {t["plant"]: {"id": t["plant"], "name": t["plant_name"], "type": "plant", "tier": None,
                          "affected": t["plant"] in hit_nodes},
             t["product"]: {"id": t["product"], "name": t["name"], "type": "product", "tier": None, "affected": False}}
    edges = {(t["plant"], t["product"]): {"src": t["plant"], "dst": t["product"], "material": t["materials"][0]["material"],
                                          "share": None, "verified": True, "affected": False, "evidence": "bill of materials"}}
    for m in t["materials"]:
        nodes[m["material"]] = {"id": m["material"], "name": m["name"], "type": "material", "tier": None,
                                "category": m["category"], "affected": False}
        edges[(m["material"], t["product"])] = {"src": m["material"], "dst": t["product"], "material": m["material"],
                                                "share": None, "verified": True, "affected": False, "evidence": "bill of materials"}
        for x in m["links"]:
            nodes[x["src"]] = {"id": x["src"], "name": x["src_name"], "type": "supplier", "tier": x["tier"],
                               "affected": x["src"] in hit_nodes}
            edges[(x["src"], x["dst"], x["material"])] = {
                "src": x["src"], "dst": x["dst"], "material": x["material"], "share": x["share"], "verified": x["verified"],
                "affected": (x["src"], x["dst"], x["material"]) in hit_edges, "evidence": x["evidence"]}
    with st.container(border=True, key="panel_trace_graph"):
        title("Supply chain of this product", "Read from left to right: Tier 3 → Tier 2 → Tier 1 → our plant → "
                                              "materials → the product")
        st.graphviz_chart(dot({"nodes": list(nodes.values()), "edges": list(edges.values())}, down or "", {}),
                          width="stretch", height=420)
        legend(alternative=False)
    with st.container(border=True, key="panel_trace_list"):
        title("Every supply link, material by material",
              "Indented rows supply the row above. Share = part of what the buyer gets of that material from this supplier.")
        for m in t["materials"]:
            st.html(f'<div class="ttl" style="margin-top:.4rem">{esc(m["name"])} '
                    f'<span class="note">{esc(m["category"])} · {m["kg_per_m"]:g} kg per metre of pipe</span></div>')
            grid(["Supplier", "Tier", "Delivers to", "Share", "Link", "Source"],
                 [["   " * (x["depth"] - 1) + ("↳ " if x["depth"] > 1 else "") + x["src_name"]
                   + (" (down now)" if x["src"] == down else ""),
                   f"Tier {x['tier']}", x["dst_name"] + (f" ({x['material_name']})" if x["material"] != m["material"] else ""),
                   f"{x['share']:.0%}",
                   "confirmed" if x["verified"] else "unconfirmed", x["evidence"]] for x in m["links"]], num=99)


def ask() -> None:
    intro("Ask in plain English about a supplier, a material or a product. Answers use only our data and the "
          "simulation, and say where each figure comes from. Anything outside the data is answered with \"unknown\".")
    with st.container(horizontal=True):
        clicked = [q for i, q in enumerate(EXAMPLES) if st.button(q, key=f"example{i}", width="content")]
    for role, text, evid in st.session_state.chat:
        with st.chat_message(role, avatar=":material/person:" if role == "user" else ":material/analytics:"):
            st.write(no_ids(text))
            if evid:
                with st.expander("Where the figures come from (technical)"):
                    st.caption("; ".join(evid))
    q = st.chat_input("Ask about a supplier, material or product…") or (clicked[0] if clicked else None)
    if q:
        ans = call("/chat", {"question": q})[0]
        st.session_state.chat += [("user", q, []), ("assistant", ans["answer"], ans.get("evidence", []))]
        st.rerun()


if not ev["relevant"]:
    why_not = FALSE_ALARMS.get(nid or "", no_ids(ev["rationale"]))
    brief(f'{lbl("No alert", "green")}<b>{esc(gist)}</b>{tags}',
          "<b>No supply risk for our network.</b> " + ("This is a deliberate false alarm in the demo. " if nid in FALSE_ALARMS
                                                       else "") + esc(why_not),
          "<b>Nothing.</b> No order and no e-mail needed. The tabs below show why the system raised no alert.", ok=True)
    t_ev, t_sig, t_tr, t_ask = st.tabs(["Why no alert", "Risk monitoring", "Trace a product", "Ask a question"])
    with t_ev:
        evidence()
    with t_sig:
        signals()
    with t_tr:
        trace_tab()
    with t_ask:
        ask()
    st.stop()

a, b = res["sim_no_mitigation"], res["sim_mitigated"]
alts = res["alternatives"]


def pair_label(key: str) -> str:
    """"P_HAM/M_PE100" -> "Werk Hamm · PE100 granulate" (names from the graph, no new figures)."""
    plant, mat = key.split("/", 1)
    return f"{NAMES.get(plant, plant)} · {mname(mat)}"


# the page in 10 seconds; every figure straight from the API (the two simulations and its recommendation)
hit = next((n for n in res["graph"]["nodes"] if n["id"] == ev["company_id"]), {})
where = f" in {ev['location']}" if ev.get("location") else ""
tier = f" · Tier {hit['tier']} ({TIER.get(hit['tier'], 'supplier')})" if hit.get("tier") else ""
mats = and_list([mname(m) for m in ev["materials"]]) or "its materials"
happened = (f'{lbl("Supplier down", "red")}<b>{esc(ev["company_name"])}</b>{esc(where + tier)} stops delivering '
            f'{esc(mats)} for {ev["weeks"]:g} weeks.<div class="sub">{esc(gist)}</div>{tags}')
if a["first_shortage_day"]:
    k, d = min(a["first_shortage_day"].items(), key=lambda x: x[1])
    plant, mat = k.split("/", 1)
    means = (f"<b>Impact of a {weeks:g}-week outage.</b> If we do nothing, <b>{esc(NAMES.get(plant, plant))} runs out of "
             f"{esc(mname(mat))} on day {d}</b> and we can't make <b>{a['total_lost_meters']:,} m of pipe</b>: "
             f"€{a['total_lost_margin_eur']:,} lost profit.")
else:
    means = f"<b>Impact of a {weeks:g}-week outage.</b> Our stock covers it: <b>no production is lost</b>."
rec = res.get("recommendation") or ""
saved = re.search(r"\(€([\d,]+) avoided\)", rec)
effect = (f'<div class="effect">Saves €{saved.group(1)} of lost profit for €{b["mitigation_extra_cost_eur"]:,} extra '
          "cost.</div>" if saved else "")
# the API's recommendation, one clause per line (split only at "; " and ". "; supplier ids dropped, figures unchanged);
# the "This cuts ..." clause is the effect line above
steps = [no_ids(x.rstrip(";")).replace("lost margin", "lost profit")
         for x in re.split(r"(?<=[.;])\s+", rec) if x.strip() and not (saved and x.startswith("This cuts"))]
rfq = [{x["supplier_id"]: x["name"] for x in alts}.get(m["supplier_id"], "") for m in res["emails"]]
todo = (effect + ('<ul class="rows rec">' + "".join(f"<li>{esc(x[:1].upper() + x[1:])}</li>" for x in steps) + "</ul>"
                  if steps else '<p class="note">No recommendation for this scenario.</p>')
        + (f'<p class="note">Quote requests to {esc(and_list([x for x in rfq if x]))} are drafted under '
           "\"Alternatives &amp; e-mails\". Nothing is ordered or sent automatically.</p>" if any(rfq) else ""))
brief(happened, means, todo)
st.html(stats([
    ("Stock runs out on", first_day(a["first_shortage_day"]), f"with recommended orders: {first_day(b['first_shortage_day'])}"),
    ("Pipe we can't make", f"{a['total_lost_meters']:,} m", f"with recommended orders: {b['total_lost_meters']:,} m"),
    ("Lost profit (margin)", f"€{a['total_lost_margin_eur']:,}", f"with recommended orders: €{b['total_lost_margin_eur']:,}"),
    ("Extra cost of the orders", f"€{b['mitigation_extra_cost_eur']:,}", "paid above our usual price")]))

with st.container(border=True, key="panel_graph"):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.html('<div class="ttl">Who is hit</div>', width="content")
        st.space("stretch")
        focus = st.toggle("Only the affected chain", value=True,
                          help="Off: also show the suppliers, plants and products the event does not reach")
        view = st.segmented_control("View", ["Diagram", "Map"], default="Diagram", required=True,
                                    label_visibility="collapsed")
    if view == "Map":
        pts = pd.DataFrame([x for x in res["graph"]["nodes"] if x.get("lat") is not None])
        pts["color"] = [RED if i == ev["company_id"] else AMBER if f else "#9CA3AF" for i, f in zip(pts["id"], pts["affected"])]
        st.map(pts, latitude="lat", longitude="lon", color="color", size=25000, height=420)
    else:
        st.graphviz_chart(dot(res["graph"], ev["company_id"], {x["supplier_id"]: x["name"] for x in alts}, focus),
                          width="stretch", height=480)  # fixed height: scales down to fit, never grows past the fold
    legend()

st.html('<div class="ttl" style="margin-top:.6rem">Details</div>'
        '<div class="note">Optional: the figures behind the summary, alternative suppliers and draft e-mails, '
        "product traces, monitoring and sources.</div>")
t_imp, t_alt, t_tr, t_sig, t_ev, t_ask = st.tabs(["Impact", "Alternatives & e-mails", "Trace a product", "Risk monitoring",
                                                   "Sources & assumptions", "Ask a question"])
with t_imp:
    intro("How long our stock lasts, what a longer outage would cost, and which products we can't make.")
    c1, c2 = st.columns(2, gap="medium")
    if a.get("stock_t_by_day"):
        with c1.container(border=True, key="panel_runway"):
            title("How long our stock lasts", "Tonnes in stock, day by day after the news. At 0 the plant cannot make "
                                              "all its pipe.")
            pair = st.selectbox("Plant and material", list(a["stock_t_by_day"]), format_func=pair_label)
            runway = pd.DataFrame([{"day": d, "stock_t": v, "scenario": s}
                                   for s, sim in ((NOTHING, a), (ORDERS, b))
                                   for d, v in enumerate(sim.get("stock_t_by_day", {}).get(pair, []))])
            chart = alt.Chart(runway).mark_line(strokeWidth=2).encode(
                x=alt.X("day:Q", title="Days after the news"), y=alt.Y("stock_t:Q", title="Stock (tonnes)"), color=SCENARIO,
                tooltip=["scenario", alt.Tooltip("day:Q", title="Day"), alt.Tooltip("stock_t:Q", title="Stock (t)")])
            best = next((x for x in alts if x["material"] == pair.split("/")[-1] and not x["upstream_risk"]), None)
            if best:
                chart += alt.Chart(pd.DataFrame([{"day": best["ready_in_days"]}])).mark_rule(
                    strokeDash=[4, 4], color=GREEN).encode(x="day:Q", tooltip=[alt.Tooltip("day:Q", title=f"{best['name']} ready")])
            st.altair_chart(styled(chart.properties(height=250)), width="stretch")
            if best:
                st.html(f'<p class="note">Dashed line: {esc(best["name"])} can deliver from day {best["ready_in_days"]}.</p>')
    with c2.container(border=True, key="panel_coverage"):
        title("Stock at the start", "Stock lasts = days a plant could run on its stock alone, if nothing arrived. "
                                    "Runs out = first day without stock if we do nothing, and with the recommended orders.")
        day = lambda d: f"day {d}" if d is not None else "never"  # noqa: E731
        grid(["Plant · material", "Stock lasts", "Runs out", "With orders"],
             [[pair_label(k), f"{v:g} days", day(a["first_shortage_day"].get(k)), day(b["first_shortage_day"].get(k))]
              for k, v in a["inventory_coverage_days"].items()], num=1, wrap=0)
    if res.get("scenario_table"):
        with st.container(border=True, key="panel_outage"):
            title("If the outage lasts longer", "Lost profit for 2, 4 and 8 weeks, if we do nothing and with the "
                                                "recommended orders")
            df = table(res["scenario_table"])
            if df is not None and {"weeks", "mitigation", "total_lost_meters", "total_lost_margin_eur"} <= set(df.columns):
                df["outage"] = df["weeks"].map(lambda w: f"{w:g} weeks")
                df["scenario"] = df["mitigation"].map({False: NOTHING, True: ORDERS})
                o1, o2 = st.columns([1, 1.2], gap="medium")
                o1.altair_chart(styled(alt.Chart(df).mark_bar().encode(
                    x=alt.X("outage:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)), xOffset="scenario:N",
                    y=alt.Y("total_lost_margin_eur:Q", title="Lost profit",
                            axis=alt.Axis(labelExpr="'€' + format(datum.value, '~s')")), color=SCENARIO,
                    tooltip=["outage", "scenario", alt.Tooltip("total_lost_meters:Q", title="Pipe we can't make (m)", format=","),
                             alt.Tooltip("total_lost_margin_eur:Q", title="Lost profit (€)", format=",")])
                    .properties(height=230)), width="stretch")
                eur = lambda v: f"€{v:,}" if isinstance(v, (int, float)) else "—"  # noqa: E731
                with o2:
                    grid(["Outage", "Plan", "Pipe lost", "Lost profit", "Extra cost"],
                         [[f"{r['weeks']:g} weeks", ORDERS if r["mitigation"] else NOTHING, f"{r['total_lost_meters']:,} m",
                           eur(r["total_lost_margin_eur"]), eur(r.get("mitigation_extra_cost_eur"))]
                          for r in res["scenario_table"]], num=2)
            else:
                show(res["scenario_table"])
    with st.container(border=True, key="panel_products"):
        title("Products we can't make", "Metres of pipe lost per product. Hover a bar for the plant and lost profit.")
        prows = [dict(p, scenario=s, name=NAMES.get(p["product"], p["product"]), plant_name=NAMES.get(p["plant"], p["plant"]))
                 for s, sim in ((NOTHING, a), (ORDERS, b)) for p in sim["affected_products"]]
        if prows:
            st.altair_chart(styled(alt.Chart(pd.DataFrame(prows)).mark_bar().encode(
                y=alt.Y("name:N", title=None, sort=None, axis=alt.Axis(labelLimit=0)), yOffset="scenario:N",
                x=alt.X("lost_meters:Q", title="Pipe we can't make (m)", axis=alt.Axis(format="~s")), color=SCENARIO,
                tooltip=[alt.Tooltip("name:N", title="Product"), alt.Tooltip("plant_name:N", title="Plant"), "scenario",
                         alt.Tooltip("lost_meters:Q", title="Pipe we can't make (m)", format=","),
                         alt.Tooltip("lost_margin_eur:Q", title="Lost profit (€)", format=","),
                         alt.Tooltip("lost_revenue_eur:Q", title="Lost sales (€)", format=",")])
                .properties(height={"step": 36, "for": "position"})), width="stretch")
        else:
            st.html('<p class="note">No product loses output in this scenario.</p>')

with t_alt:
    intro("Who can replace the missing material, how soon and at what price, with a request-for-quote e-mail to each.")
    with st.container(border=True, key="panel_alternatives"):
        title("Suppliers who can step in", "Sorted by how soon they can deliver, then by price. Can deliver from = "
                                           "delivery time plus any approval tests for a new supplier.")
        if alts:
            grid(["#", "Supplier", "Material", "Approval tests", "Also hit?", "Can deliver from", "Spare capacity (t/month)",
                  "Price (€/t)"],
                 [[x["rank"], x["name"], mname(x["material"]), "needed" if x["needs_qualification"] else "not needed",
                   "yes" if x["upstream_risk"] else "no", f"day {x['ready_in_days']}", f"{x['spare_t_per_month']:,.0f}",
                   f"€{x['price_eur_t']:,.0f}"] for x in alts], num=5)
            st.html('<p class="note">Also hit = this supplier itself buys from the supplier that is down, so it may not '
                    "be able to deliver.</p>")
        else:
            st.html('<p class="note">No alternative supplier in the data for these materials.</p>')
    if res["emails"]:
        with st.container(border=True, key="panel_rfq"):
            title("Request-for-quote e-mails (drafts)", "One draft per supplier, asking for price and delivery date. "
                                                        "Edit, copy and send it yourself: nothing is sent from here.")
            names = {x["supplier_id"]: x["name"] for x in alts}
            labels = [f"{names.get(m['supplier_id'], m['supplier_id'])} · "
                      f"{', '.join(map(mname, m.get('materials') or [m['material']]))}" for m in res["emails"]]
            i = st.segmented_control("Supplier", list(range(len(labels))), format_func=labels.__getitem__, default=0,
                                     required=True, key=f"rfq{hash(tuple(labels))}", label_visibility="collapsed")
            m = res["emails"][i]  # widgets keyed by content: a new scenario replaces the draft instead of keeping stale text
            subject = st.text_input("Subject", m["subject"], key=f"subj{i}{hash(m['subject'])}")
            mail = st.text_area("Body", m["body"], height=260, key=f"body{i}{hash(m['body'])}")
            with st.popover("Copy", icon=":material/content_copy:"):
                st.code(f"Subject: {subject}\n\n{mail}", language=None, wrap_lines=True)

with t_tr:
    trace_tab()
with t_sig:
    signals()
with t_ev:
    evidence()
with t_ask:
    ask()
