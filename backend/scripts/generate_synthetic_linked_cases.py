"""Create synthetic invoice-linked contracts and summarized email threads."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from services.paper_trail_graph import get_document_graph  # noqa: E402

OUT = ROOT / "sample_documents" / "synthetic_linked_cases"


def money(value, currency):
    try:
        return f"{currency} {float(value):,.2f}"
    except (TypeError, ValueError):
        return f"{currency} N/A"


def build_case(invoice, index):
    meta = invoice["data"].get("invoice_meta", {})
    invoice_no = str(meta.get("invoice_no") or f"SAMPLE-{index:03d}")
    case_id = f"CASE-SYN-{index:03d}"
    agr_id = f"AGR-SYN-{index:03d}"
    po_id = f"PO-SYN-{index:03d}"
    currency = meta.get("currency") or "USD"
    seller = meta.get("seller") or "Supplier in sample invoice"
    buyer = meta.get("client") or "Buyer in sample invoice"
    items = meta.get("items", [])[:5]
    item_lines = []
    for item in items:
        desc = re.sub(r"\s+", " ", str(item.get("description") or "invoice item")).strip()
        qty = item.get("quantity") or 1
        unit_price = item.get("unit_price")
        if unit_price is None:
            line_amount = item.get("net_amount") or item.get("gross_amount") or item.get("amount")
            if line_amount is not None:
                try:
                    unit_price = float(line_amount) / float(qty)
                except (TypeError, ValueError, ZeroDivisionError):
                    unit_price = None
        item_lines.append({"description": desc, "quantity": qty, "unit_price": unit_price})
    contract_lines = [
        "SYNTHETIC SAMPLE CONTRACT — GENERATED FOR DEMONSTRATION; NOT A REAL AGREEMENT.",
        f"Agreement: {agr_id}; case: {case_id}; purchase order: {po_id}.",
        f"Parties: {seller} (supplier) and {buyer} (buyer).",
        f"This sample agreement is linked to invoice INV:{invoice_no}.",
        "Commercial terms: net 30 days from receipt of a valid invoice; delivery is accepted after buyer confirmation.",
        "The parties agree that the following invoiced items use the listed unit prices:",
    ]
    for item in item_lines:
        contract_lines.append(f"{item['description']} at {money(item['unit_price'], currency)} per unit.")
    contract_lines += [
        f"Invoice total recorded in the linked source: {money(meta.get('total_amount'), currency)}.",
        "Warranty: 12 months from acceptance. Disputes must be raised within 10 business days.",
        "All terms above are synthetic demo data; consult the actual source invoice for its extracted facts.",
    ]
    contract_text = "\n".join(contract_lines)

    topics = [
        ("purchase order confirmation", f"We confirm {po_id} is the order reference for invoice INV:{invoice_no}."),
        ("agreement terms", f"Please confirm agreement {agr_id} uses net 30 payment terms and a 12-month warranty."),
        ("unit price review", f"We are checking the agreed unit prices for {len(item_lines)} listed invoice item(s) against INV:{invoice_no}."),
        ("invoice submission", f"Invoice INV:{invoice_no} is attached to case {case_id}; please confirm receipt."),
        ("invoice receipt", f"We received invoice INV:{invoice_no} and linked it to {po_id} and {agr_id}."),
        ("delivery schedule", "Please share the expected delivery date for the items on this order."),
        ("delivery update", "The supplier confirms delivery is planned within five business days of order confirmation."),
        ("shipment notice", "The shipment has left the supplier; the buyer should inspect the listed items on arrival."),
        ("goods received", "The buyer confirms the shipment was received, subject to the standard inspection window."),
        ("quantity check", f"The buyer is reconciling quantities against the {len(item_lines)} line items on INV:{invoice_no}."),
        ("price check", "The supplier confirms the unit prices should follow the synthetic agreement schedule."),
        ("tax clarification", "The invoice total includes the tax shown in the source invoice; the contract does not replace tax rules."),
        ("payment terms", "The supplier confirms payment is due net 30 days after receipt of a valid invoice."),
        ("acceptance", "The buyer will confirm acceptance after completing inspection of the delivered goods."),
        ("inspection result", "The buyer reports no exception in this synthetic sample inspection."),
        ("warranty", "The supplier confirms the sample agreement provides a 12-month warranty from acceptance."),
        ("dispute window", "The buyer may raise invoice disputes within 10 business days under this synthetic agreement."),
        ("accounting reference", f"Please keep {case_id}, {po_id}, and INV:{invoice_no} together in the audit record."),
        ("payment status", "Payment should be scheduled after the valid invoice and acceptance checks are complete."),
        ("case close", f"The parties agree to close {case_id} after the invoice is reconciled and payment is scheduled."),
        ("document retention", f"Both parties will retain the invoice and agreement references for case {case_id}."),
        ("service follow-up", "The supplier will respond to any service issue during the sample warranty period."),
        ("accounting confirmation", f"The buyer confirms invoice INV:{invoice_no} is queued for review under {po_id}."),
        ("final closeout", f"The supplier confirms the case can be closed after the buyer records acceptance for {case_id}."),
    ]
    message_count = 20 if index <= 5 else 8 + ((index * 7) % 17)
    messages = []
    participants = [f"Buyer contact ({buyer})", f"Supplier contact ({seller})"]
    for message_index, (topic, body) in enumerate(topics[:message_count], start=1):
        sender = participants[(message_index - 1) % 2]
        messages.append({"message_number": message_index, "from": sender, "topic": topic,
                         "body": f"{body} References: CASE {case_id}; {agr_id}; {po_id}; INV:{invoice_no}."})
    email_text = [
        f"SYNTHETIC SAMPLE EMAIL THREAD — {message_count} FICTIONAL MESSAGES, GROUPED AS ONE DOCUMENT NODE.",
        f"Thread: CASE {case_id}; agreement {agr_id}; purchase order {po_id}; invoice INV:{invoice_no}.",
        f"Participants: {participants[0]}; {participants[1]}.",
        "THREAD SUMMARY: The buyer and supplier coordinate PO confirmation, invoice receipt, delivery, quantities, unit pricing, net 30 payment, acceptance, warranty, and case closure. The source invoice total is "
        f"{money(meta.get('total_amount'), currency)}. The linked agreement lists "
        f"{len(item_lines)} invoice item price(s); the generated messages record the validation and delivery workflow.",
        "FULL THREAD MESSAGES:",
    ]
    for message in messages:
        email_text.append(f"Message {message['message_number']:02d} — {message['from']} — {message['topic']}: {message['body']}")
    email_text = "\n".join(email_text)
    return {
        "synthetic": True, "case_id": case_id, "agreement_id": agr_id, "purchase_order": po_id,
        "invoice_id": invoice["id"], "invoice_number": invoice_no,
        "contract_filename": f"Contract_{agr_id}.txt", "email_filename": f"Email_Thread_{case_id}.txt",
        "contract_text": contract_text, "email_summary": email_text.split("FULL THREAD MESSAGES:")[0].split("THREAD SUMMARY: ", 1)[1],
        "email_text": email_text, "email_count": len(messages), "messages": messages,
        "currency": currency, "seller": seller, "buyer": buyer,
    }


def main():
    graph = get_document_graph()
    if not graph or len(graph["nodes"]) < 5:
        raise SystemExit("Need at least five source invoice documents in the Paper Trail graph database.")
    selected = [n for n in graph["nodes"] if n.get("type") == "Invoice"][:15]
    OUT.mkdir(parents=True, exist_ok=True)
    cases = [build_case(invoice, i) for i, invoice in enumerate(selected, start=1)]
    for case in cases:
        (OUT / case["contract_filename"]).write_text(case["contract_text"] + "\n", encoding="utf-8")
        (OUT / case["email_filename"]).write_text(case["email_text"] + "\n", encoding="utf-8")
    (OUT / "cases.json").write_text(json.dumps(cases, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Generated {len(cases)} contracts, {sum(c['email_count'] for c in cases)} messages across {len(cases)} email-thread documents.")
    for case in cases:
        print(f"{case['invoice_number']} -> {case['agreement_id']} + {case['case_id']} ({case['email_count']} messages)")


if __name__ == "__main__":
    main()
