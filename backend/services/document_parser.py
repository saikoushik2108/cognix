import io
import os
import re
from typing import Any, Dict, Optional

def extract_text_from_pdf(file_bytes: bytes, filename: str = "document.pdf") -> Dict[str, Any]:
    """Prefer native PDF text; optionally send scanned pages to Nemotron."""
    mode = os.getenv("NEMOTRON_PARSE_MODE", "fallback").strip().lower()
    error = None
    if mode in {"always", "force"}:
        try:
            from services.nemotron_parser import parse_pdf_with_nemotron
            result = parse_pdf_with_nemotron(file_bytes, filename)
            if result and result.get("text", "").strip():
                return result
        except Exception as exc:
            error = str(exc)
    try:
        import fitz
        with fitz.open(stream=file_bytes, filetype="pdf") as pdf:
            pages = [{"page_number": i + 1, "title": f"Page {i + 1}", "text": p.get_text().strip()}
                     for i, p in enumerate(pdf)]
        text = "\n\n".join(p["text"] for p in pages)
        if mode == "fallback" and len(re.sub(r"\s", "", text)) < max(40, len(pages) * 20):
            try:
                from services.nemotron_parser import parse_pdf_with_nemotron
                result = parse_pdf_with_nemotron(file_bytes, filename)
                if result and result.get("text", "").strip():
                    return result
            except Exception as exc:
                error = str(exc)
        result = {"success": True, "pages_count": len(pages), "pages": pages, "text": text, "parser": "pymupdf"}
        if error:
            result["parser_warning"] = f"Nemotron failed; native PDF extraction used: {error}"
        return result
    except Exception as exc:
        return {"success": False, "error": str(exc), "pages_count": 1,
                "pages": [{"page_number": 1, "title": "Page 1", "text": ""}], "text": ""}

def extract_invoice_metadata_from_text(text: str) -> Optional[Dict[str, Any]]:
    """Read labeled invoice fields and pipe-separated line items from demo invoices."""
    def field(label):
        m = re.search(rf"^\s*{label}\s*:\s*(.+?)\s*$", text, re.I | re.M)
        return m.group(1).strip() if m else None
    number = field(r"Invoice\s*(?:Number|No\.?|#)")
    if not number:
        return None
    items, reading = [], False
    for line in text.splitlines():
        line = line.strip()
        if re.match(r"Description\s*\|\s*Quantity", line, re.I):
            reading = True
            continue
        cells = [x.strip() for x in line.split("|")]
        if reading and len(cells) >= 4 and re.fullmatch(r"[\d,.]+", cells[1]):
            items.append({"description": cells[0], "quantity": cells[1], "unit_price": cells[2], "total_price": cells[3], "vat": "8%"})
        elif line.lower().startswith(("subtotal:", "tax ", "total:")):
            reading = False
    return {"invoice_no": number, "date": field(r"Invoice\s*Date") or "N/A",
            "seller": field(r"(?:Seller|Supplier)") or "", "client": field(r"(?:Buyer|Client|Customer)") or "",
            "purchase_order": field(r"(?:Purchase\s*Order|PO)") or "", "agreement": field(r"(?:Agreement|Contract)") or "",
            "subtotal": field(r"Subtotal") or "N/A", "tax_amount": field(r"Tax(?:\s*\([^)]*\))?") or "N/A",
            "total_amount": field(r"Total") or "N/A", "items": items}

def infer_document_type(filename: str, text: str = "") -> str:
    source = (filename + "\n" + text[:1200]).lower()
    if "email" in filename.lower() or "thread:" in source or "participants:" in source:
        return "email_thread"
    if "purchase_order" in filename.lower() or re.search(r"\bpurchase order\s*:", source):
        return "purchase_order"
    if "agreement" in filename.lower() or "master supply agreement" in source:
        return "agreement"
    if re.search(r"\binvoice\s*(?:number|no\.?|#)\s*[:#]", source):
        return "invoice"
    return "document"

def extract_text_from_docx(file_bytes: bytes) -> Dict[str, Any]:
    try:
        import docx
        document = docx.Document(io.BytesIO(file_bytes))
        text = "\n\n".join(p.text for p in document.paragraphs if p.text.strip())
        words = text.split()
        chunks = [words[i:i + 400] for i in range(0, max(len(words), 1), 400)]
        pages = [{"page_number": i + 1, "title": f"Section {i + 1}", "text": " ".join(c)} for i, c in enumerate(chunks)]
        return {"success": True, "pages_count": max(len(pages), 1), "pages": pages, "text": text}
    except Exception as exc:
        return {"success": False, "error": str(exc), "pages_count": 1, "pages": [{"page_number": 1, "title": "Page 1", "text": ""}], "text": ""}

def extract_text_from_txt(file_bytes: bytes) -> Dict[str, Any]:
    try:
        text = file_bytes.decode("utf-8", errors="replace")
        return {"success": True, "pages_count": 1, "pages": [{"page_number": 1, "title": "Document Content", "text": text}], "text": text}
    except Exception as exc:
        return {"success": False, "error": str(exc), "pages_count": 1, "pages": [{"page_number": 1, "title": "Page 1", "text": ""}], "text": ""}
