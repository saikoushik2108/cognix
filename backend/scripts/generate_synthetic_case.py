"""Create a fictional linked procurement case. Run: python backend/scripts/generate_synthetic_case.py"""
import json
from pathlib import Path
import fitz
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "sample_documents" / "synthetic_case"
AGREEMENT = """SYNTHETIC SAMPLE — NOT A REAL CONTRACT\nMASTER SUPPLY AGREEMENT: AGR-SYN-2026-041\nPurchase Order: PO-SYN-4501\nCase ID: CASE-SYN-001\nEffective Date: 01 December 2026\nBuyer: Maple Research Lab\nSupplier: Northstar Office Systems Ltd\n\nThe supplier will deliver six Dell Latitude laptops at USD 1,200.00 per unit and ten 24-inch monitors at USD 240.00 per unit. Prices are before 8% tax. Total agreed pre-tax value: USD 9,600.00.\n\nDelivery may be made in three partial shipments. All units must arrive by 10 December 2026. Invoices must reference PO-SYN-4501 and AGR-SYN-2026-041. No price change is valid without written approval from the buyer.\n\nPayment terms: net 30 days after receipt of a correct invoice. The buyer may dispute an invoice line that differs from the agreed unit prices."""
PO = """SYNTHETIC SAMPLE — NOT A REAL PURCHASE ORDER\nPURCHASE ORDER: PO-SYN-4501\nAgreement: AGR-SYN-2026-041\nCase ID: CASE-SYN-001\nBuyer: Maple Research Lab\nSupplier: Northstar Office Systems Ltd\nDate: 02 December 2026\n\nOrder lines (pre-tax):\nDescription | Quantity | Unit Price | Line Total\nDell Latitude laptop | 6 | USD 1,200.00 | USD 7,200.00\n24-inch monitor | 10 | USD 240.00 | USD 2,400.00\n\nAgreed total before tax: USD 9,600.00\nDelivery due: 10 December 2026"""
EMAIL = """SYNTHETIC SAMPLE — FICTIONAL EMAIL THREAD\nThread: CASE-SYN-001 / PO-SYN-4501 / AGR-SYN-2026-041\nParticipants: Ava Chen (Maple Research Lab); Ravi Shah (Northstar Office Systems Ltd)\n\n03 December 2026 — Ravi Shah: We shipped the first two laptops and four monitors under PO-SYN-4501. Invoice 78100001 is attached.\n04 December 2026 — Ava Chen: The first shipment was received. Please confirm the remaining delivery schedule.\n05 December 2026 — Ravi Shah: The balance will arrive by 10 December 2026 in two shipments.\n08 December 2026 — Ava Chen: Invoice 78100002 bills two Dell Latitude laptops at USD 1,250 each. Agreement AGR-SYN-2026-041 sets the approved price at USD 1,200 each. Please review the USD 100 pre-tax difference.\n09 December 2026 — Ravi Shah: Confirmed, the two laptops were billed USD 50 each above the agreement. We will issue credit note CN-SYN-3001 for USD 108 including tax. No price change was approved.\n10 December 2026 — Ava Chen: Final shipment received. Please link the credit note to invoice 78100002 and close the PO after it is applied.\n\nTHREAD SUMMARY: All 6 laptops and 10 monitors were delivered by 10 December. Invoice 78100002 has a USD 100 pre-tax laptop overcharge. Supplier acknowledged the error and promised credit note CN-SYN-3001 for USD 108 including tax. The buyer asked that the PO remain open until the credit is applied."""
INVOICES = [
 ("78100001", "03 December 2026", [("Dell Latitude laptop",2,1200),("24-inch monitor",4,240)]),
 ("78100002", "07 December 2026", [("Dell Latitude laptop",2,1250),("24-inch monitor",3,240)]),
 ("78100003", "10 December 2026", [("Dell Latitude laptop",2,1200),("24-inch monitor",3,240)]),
]
def write_pdf(name,text):
 d=fitz.open(); p=d.new_page(width=595,height=842); p.insert_textbox(fitz.Rect(48,48,547,794),text,fontsize=10,fontname="helv",lineheight=1.25); d.set_metadata({"title":name,"author":"Synthetic Demo Data"}); d.save(OUT/name); d.close()
def main():
 OUT.mkdir(parents=True,exist_ok=True); write_pdf("Agreement_AGR-SYN-2026-041.pdf",AGREEMENT); write_pdf("Purchase_Order_PO-SYN-4501.pdf",PO); rows=[]
 for number,date,items in INVOICES:
  subtotal=sum(q*p for _,q,p in items); tax=round(subtotal*.08,2)
  lines=["SYNTHETIC SAMPLE — NOT A REAL INVOICE",f"Invoice Number: {number}",f"Invoice Date: {date}","Seller: Northstar Office Systems Ltd","Buyer: Maple Research Lab","Purchase Order: PO-SYN-4501","Agreement: AGR-SYN-2026-041","Case ID: CASE-SYN-001","","Description | Quantity | Unit Price | Line Total"]
  for desc,q,p in items: lines.append(f"{desc} | {q} | USD {p:,.2f} | USD {q*p:,.2f}")
  lines += ["",f"Subtotal: USD {subtotal:,.2f}",f"Tax (8%): USD {tax:,.2f}",f"Total: USD {subtotal+tax:,.2f}","Payment terms: Net 30 days after receipt of a correct invoice."]
  name=f"Invoice_{number}.pdf"; write_pdf(name,"\n".join(lines)); rows.append({"filename":name,"invoice_number":number,"subtotal_usd":subtotal,"tax_usd":tax,"total_usd":round(subtotal+tax,2),"items":[{"description":n,"quantity":q,"unit_price_usd":p,"line_total_usd":q*p} for n,q,p in items]})
 (OUT/"Email_Thread_CASE-SYN-001.txt").write_text(EMAIL,encoding="utf-8")
 manifest={"synthetic":True,"case_id":"CASE-SYN-001","agreement":"AGR-SYN-2026-041","purchase_order":"PO-SYN-4501","buyer":"Maple Research Lab","supplier":"Northstar Office Systems Ltd","invoices":rows,"expected_findings":["Laptop price is USD 1,200.00 each.","Invoice 78100002 overbills two laptops by USD 100 before tax.","Supplier promised credit note CN-SYN-3001 for USD 108 including tax.","All 6 laptops and 10 monitors were delivered by 10 December 2026."]}
 (OUT/"case_manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8"); print(f"Generated {len(rows)+3} synthetic source documents in {OUT}")
if __name__=="__main__": main()
