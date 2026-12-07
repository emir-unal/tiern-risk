# Demo script (3 minutes)

Before going on stage: run `./run.sh --demo-weather` (shows one clearly labelled *illustrative* storm alert at Polyvest in the **Signals** tab; plain `./run.sh` shows only the live forecast). With `.env` (OpenAI key, Neo4j login) it uses LLM extraction, which also catches misspelled company names, and the Neo4j graph; without it everything still runs on keyword extraction (exact names only) and the CSV graph, and the top line says which. Start it once while online so `run.sh` can install the requirements; after that `./run.sh --offline` works if the venue network fails. **Warm the cache** (the first analysis online takes 5–6 s; afterwards it is instant): click N1 at 2, 4 and 8 weeks, then N2, N3, N4, then Source → Risk feed → F01, and ask the chat question once in the **Ask** tab. Then click **Reset to demo event**. Restarting `run.sh` empties the cache, so warm it again after any restart. The dashboard also works if the API or OpenAI is down.

Figures below come from the simulation on the synthetic data and may change if the data or `sim.py` changes. Check them in the app before the pitch.

| Time | Click | Say |
|---|---|---|
| 0:00 | Title on screen | "A pipe maker sees its direct suppliers. The real risk sits two or three tiers further up, where nobody is looking." |
| 0:20 | **Reset to demo event** (sidebar), then point at the event line at the top | "A news item arrives: Polyvest shuts its Antwerp polyolefin site for about four weeks. The system recognises the company and the materials, PE100 and PP. We are not a direct customer of Polyvest." |
| 0:40 | Open the **Signals** tab (risk feed), then click N2, N3, N4 in the sidebar and back to N1 | "We scan a whole news feed: 3 of 12 items are real supply risks for us. A one-day port strike, a snow warning, an unrelated company: all filtered out as false alarms, with the reason shown. The Signals tab also shows external signals: a storm alert at Polyvest (illustrative) and PE100 up 20%." |
| 0:55 | **Supply chain** graph | "Red is Polyvest, amber is everything it reaches: Tier-1 compounders, our plants in Hamm and Poznań, the affected materials (PE100, PP) and the pipes made from them. The dashed line Polyvest → Baltic Compounds is *inferred* from customs data, not confirmed. We show it differently on purpose." |
| 1:20 | KPI row (4 weeks selected), then **Impact** tab → **Stock coverage** | "Hamm has 8 days of full PE100 cover. The first shortage hits on day 26. Without action we lose 165,181 m of pipe and €365,367 of margin." |
| 1:40 | **Outage duration (weeks)**: **8**, then **2**, then back to **4** | "Eight weeks: 646,081 m and €1.2 M margin. Two weeks: 14,202 m, and mitigation avoids all of it for €31,961 of extra purchasing cost. The longer the outage, the faster this grows." |
| 1:55 | **Impact** tab: **Outage length** chart and **Stock runway** | "With mitigation the 4-week loss drops to 14,941 m and €39,725 margin, for €62,754 of extra spot-buying cost." |
| 2:10 | **Recommended action** panel (right of the graph), then the **Alternatives & RFQ** tab | "The recommendation: order 297 t PE100 + 195 t PP from Gulf Polymers and 233 t PE100 + 52 t PP from Iberia Resins. Gulf and Iberia can deliver within 9–10 days with no qualification. Adria, Egeus and AsiaPoly have capacity but need 30–45 days of qualification, so they won't help in time." |
| 2:25 | Same tab, **RFQ drafts**: pick a supplier, edit one line, click **Copy** | "The system drafts the request for availability, price and delivery. A human reviews and sends it; nothing goes out automatically." |
| 2:35 | **Ask** tab, type: *What if our main polymer granulate supplier cannot deliver for four weeks?* | "This is the brief's own question, as a separate what-if: our largest direct supplier of polymer granulate, Rhein Polymer Handel, stops for four weeks. The answer comes in three parts, verified facts, inferred dependencies and assumptions, every figure from the graph and simulation with its evidence." |
| 2:45 | **Evidence & assumptions** tab | "Every assumption is written down, and inferred links are flagged." |
| 2:50 | Back to top | "From reactive to proactive risk management." |

## Pitch in 5 points
1. **Problem:** companies see Tier-1 suppliers only, yet disruptions start at Tier-2/3 and arrive weeks later as empty silos.
2. **Solution:** news → disrupted company → multi-tier graph → day-by-day stock and production simulation → ranked alternatives and RFQ drafts, in one screen.
3. **Why the numbers are trustworthy:** the LLM only reads and writes text. Every figure comes from a deterministic simulation on the data, verified and inferred links are kept apart, and all assumptions are listed.
4. **Privacy and offline:** runs fully without the internet or an LLM key (keyword fallback, local data), and e-mails are drafts only.
5. **Business value:** about three weeks of warning before the first shortage, and in the 4-week case mitigation cuts lost margin from €365k to €40k.
