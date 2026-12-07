# Tier-N Supply Chain Risk Intelligence (Hackathon, 7 Dec 2026)
Read PLAN.md first. This file is the shared contract. Keep it short; do not add features beyond it.

## Goal
News event → LLM extracts company → Neo4j graph traces Tier-3→Tier-1→plant→product → sim.py computes stock/production/€ impact (2/4/8 weeks, with/without mitigation) → alternatives + draft supplier e-mails → interactive dashboard. Distinguish **verified vs inferred** dependencies, state **assumptions**.

## Layout / ownership (one owner per file, avoid edit conflicts)
- `data/`, `gen_data.py`, `sim.py`, `load_neo4j.py`: exist and work. Only C edits `sim.py`.
- `backend/api.py` (FastAPI, orchestration): **C**
- `backend/graph.py` (Neo4j queries; falls back to CSV if no Neo4j): **B**
- `backend/events.py`, `backend/chat.py`, `backend/mail_draft.py` (OpenAI): **A**
- `app/app.py` (Streamlit dashboard): **D**

## Function contracts (stubs already return mock data; replace the body, keep the signature + return shape)
- `events.extract_event(text:str)->dict`: `{"relevant":bool,"company_id":str|None,"company_name":str,"materials":[str],"weeks":float,"confidence":float,"rationale":str}` (relevant=False for strike/snow/unrelated news). `events.keyword_event(text)` = no-LLM fallback, same shape: keep it.
- `graph.get_graph(disrupted:list[str])->dict`: `{"nodes":[{"id","name","type":"supplier|plant|product|material","tier":int|None,"lat","lon","affected":bool}],"edges":[{"src","dst","material","share","verified":bool,"affected":bool}]}`
- `sim.simulate(supplier_id,weeks,mitigate=True)->dict`: see sim.py docstring (already implemented). Adds `stock_t_by_day: {"P_x/M_y": [float]}` (affected plant/material pairs, day 0..horizon) for the runway chart (C).
- `events.weather_alerts()->[{"supplier_id","name","alert","value","date"}]`: Open-Meteo forecast for supplier lat/lon, thresholds as constants, cached in memory, offline → `[]` (A). REST `GET /weather` (C).
- `mail_draft.draft_email(supplier_id:str,material_id:str,weeks:float,context:dict)->{"subject":str,"body":str}`
- `chat.answer(question:str)->{"answer":str,"evidence":[str]}` (grounded in graph/sim results; say "unknown" if not in data)
- REST (C): `POST /analyze {news_id|text, weeks?}` → `{event, graph, sim_no_mitigation, sim_mitigated, alternatives, emails, assumptions}`; `POST /simulate {supplier_id,weeks,mitigate}`; `POST /chat {question}`; `GET /graph?disrupted=S11`; `GET /health`; `GET /news`
- `/analyze` lists: `alternatives[]` = `{supplier_id,name,material,spare_t_per_month,price_eur_t,lead_days,qualification_days,ready_in_days,needs_qualification,upstream_risk,rank}` sorted by ready_in_days then price (`upstream_risk` = the alternative is itself downstream of the disrupted supplier); `emails[]` = `{supplier_id,material,subject,body}` for the top 3 alternatives without upstream_risk; `assumptions[]` = str (fixed list + one line per inferred edge used). If `event.relevant` is false: `graph`/`sim_*` = null, lists empty.

## Rules
- Python 3.11+, no extra frameworks beyond requirements.txt. Secrets only via env (`.env`, never commit): `OPENAI_API_KEY`, `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`.
- All data is synthetic/fictional; say so in the UI. Never invent numbers: every figure shown must come from `sim.simulate` or the CSVs.
- Never call real suppliers/e-mail: drafts only.
- Commit small, `git pull --rebase` before push, touch only your own files. If you need a contract change, edit this file in a separate commit and tell the team.
- Done = works offline on `data/news_events.json` N1; demo script in PLAN.md runs end to end.

## Code
- Minimal and correct: smallest code that meets the contract, run it before you push.
- Load data once; external calls (LLM, Neo4j, web) have a timeout and an offline fallback.
- English only.
