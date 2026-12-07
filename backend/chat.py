"""Grounded Q&A over graph/sim results. Owner: A.
M0 mock: no LLM. Answers with the N1 scenario figures from sim.simulate; anything else is "unknown".
"""
from functools import lru_cache

import sim


@lru_cache(maxsize=1)
def _n1():
    return sim.simulate("S11", 4, mitigate=False)


def answer(question: str) -> dict:
    r = _n1()
    return {
        "answer": (
            "(Mock, no LLM) For a 4-week outage at Polyvest Petrochemicals (S11) without mitigation, "
            f"the simulation gives {r['total_lost_meters']:,} m of lost pipe output and "
            f"EUR {r['total_lost_margin_eur']:,} lost margin. Anything else: unknown (chat not implemented yet)."
        ),
        "evidence": ["sim.simulate('S11', 4, mitigate=False)"]
        + [f"{p['product']} @ {p['plant']}: {p['lost_meters']:,} m lost" for p in r["affected_products"][:3]],
    }
