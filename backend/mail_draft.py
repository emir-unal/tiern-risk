"""RFQ e-mail drafts to alternative suppliers. Owner: A. Drafts only: never sent.
M0 mock: fixed template (A keeps it as the fallback when OPENAI_API_KEY is missing).
"""
import csv
import os

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
with open(os.path.join(D, "suppliers.csv")) as f:
    SUPPLIERS = {r["id"]: r for r in csv.DictReader(f)}
with open(os.path.join(D, "materials.csv")) as f:
    MATERIALS = {r["id"]: r for r in csv.DictReader(f)}


def draft_email(supplier_id: str, material_id: str, weeks: float, context: dict) -> dict:
    sup = SUPPLIERS.get(supplier_id, {}).get("name", supplier_id)
    mat = MATERIALS.get(material_id, {}).get("name", material_id)
    body = (
        f"Dear {sup} team,\n\n"
        f"Because of a supply disruption upstream, PolyPipe GmbH is looking for additional {mat} "
        f"for the next {weeks:g} weeks for our plants in Hamm (DE) and Poznan (PL).\n\n"
        "Could you please let us know:\n"
        "1. Volume you can supply (t/month) and the earliest delivery date\n"
        "2. Price (EUR/t) and delivery terms\n"
        "3. Lead time and grade documents (datasheet, certificates) for qualification\n\n"
        "This is a request for quotation only, not an order.\n\n"
        "Kind regards,\nProcurement, PolyPipe GmbH"
    )
    return {"subject": f"RFQ: {mat}, availability for the next {weeks:g} weeks", "body": body}
