# Tier-N Supply Chain Risk Intelligence

News event → affected supplier → Tier-3→Tier-1→plant→product trace → stock, production and € impact for 2/4/8 weeks,
with and without mitigation → ranked alternatives and RFQ drafts → dashboard.
**All companies, plants and figures are synthetic** (`gen_data.py`). E-mails are drafts only, never sent.
The contract for every module and the `/analyze` response is in `CLAUDE.md`; the plan and demo script are in `PLAN.md`.

## Run (offline: no OpenAI key, no Neo4j needed)
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.api:app --reload --port 8000   # terminal 1
.venv/bin/streamlit run app/app.py                       # terminal 2, http://localhost:8501
.venv/bin/python -m unittest                             # tests
```

## Secrets and Neo4j (optional)
Put secrets in `.env` (gitignored, see `.env.example`). Load it into the shell before starting the backend:
```bash
set -a && . ./.env && set +a && .venv/bin/uvicorn backend.api:app --reload --port 8000
```
With `NEO4J_URI`, `NEO4J_USER` (Aura's file calls it `NEO4J_USERNAME`) and `NEO4J_PASSWORD` set, `backend/graph.py`
traces the impact with Cypher on Neo4j (`graph.source = "neo4j"`). If Neo4j is missing, down or slower than 5 s, it uses
the same rule on the CSVs (`"csv"`) and retries Neo4j after 60 s. Both give the same graph (`tests/test_graph.py`).

Load or reload the database (deletes everything in it first, so use a dedicated instance):
```bash
set -a && . ./.env && set +a
SSL_CERT_FILE="$(.venv/bin/python -c 'import certifi; print(certifi.where())')" .venv/bin/python load_neo4j.py
```
`SSL_CERT_FILE` is only needed on Python builds without a system CA store (python.org on macOS): there TLS to Aura fails
with `CERTIFICATE_VERIFY_FAILED`. `graph.py` handles this itself. Useful queries: `queries.cypher`.
