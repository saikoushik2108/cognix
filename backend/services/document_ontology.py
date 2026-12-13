"""Ontology-guided document typing and cross-document reference linking."""

import re
from typing import Any, Dict, List


DOCUMENT_ONTOLOGY = {
    "invoice": {
        "class": "Invoice",
        "description": "A payable request with issuer, buyer, line items, amounts, dates, and commercial references.",
        "entity_types": ["Invoice", "Contract", "Organization", "Product", "Money", "Date"],
        "properties": ["invoice_number", "billing_date", "payable_amount", "currency", "purchase_order", "agreement"],
        "relations": ["ISSUED_BY", "BILLED_TO", "CONTAINS_ITEM", "HAS_VALUE", "REFERENCES"],
    },
    "agreement": {
        "class": "Contract",
        "description": "A commercial agreement defining parties, obligations, items, value, and dates.",
        "entity_types": ["Contract", "Organization", "Product", "Money", "Date"],
        "properties": ["contract_reference", "contract_type", "total_value", "currency", "effective_date", "termination_date"],
        "relations": ["BINDS", "PROCURES", "HAS_VALUE", "EFFECTIVE_ON", "FULFILLED_BY"],
    },
    "purchase_order": {
        "class": "Contract",
        "description": "A purchase authorization with buyer, supplier, line items, quantities, prices, and delivery dates.",
        "entity_types": ["Contract", "Organization", "Product", "Money", "Date"],
        "properties": ["purchase_order_number", "buyer", "supplier", "line_items", "total_value", "delivery_due_date"],
        "relations": ["BINDS", "PROCURES", "HAS_VALUE", "REFERENCES", "FULFILLED_BY"],
    },
    "email_thread": {
        "class": "EmailThread",
        "description": "A communication thread recording participants, decisions, commitments, and referenced business records.",
        "entity_types": ["Person", "Organization", "Product", "Invoice", "Contract", "Date", "Money"],
        "properties": ["participants", "thread_date", "subject", "commitments", "referenced_documents"],
        "relations": ["DISCUSSES", "REFERENCES", "PROMISES", "ACKNOWLEDGES", "DISPUTES"],
    },
    "document": {
        "class": "BusinessDocument",
        "description": "A business source document typed from its content and linked through explicit identifiers.",
        "entity_types": ["Organization", "Person", "Product", "Contract", "Invoice", "Money", "Date", "Location"],
        "properties": ["document_type", "document_reference", "effective_date"],
        "relations": ["REFERENCES", "RELATED_TO"],
    },
}

REFERENCE_RE = re.compile(r"\b(?:CASE|PO|AGR|AGREEMENT|CONTRACT|CN|INV)[\s:#-]*[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.I)
LONG_INVOICE_RE = re.compile(r"\b(?:invoice|inv)\s*(?:number|no\.?|#)?\s*[:#-]?\s*([0-9]{6,10})\b", re.I)


def infer_ontology_type(filename: str, text: str) -> str:
    source = (filename + "\n" + text[:1500]).lower()
    if "email" in filename.lower() or "thread:" in source or "participants:" in source:
        return "email_thread"
    if "purchase_order" in filename.lower() or re.search(r"\bpurchase order\s*:", source):
        return "purchase_order"
    if "agreement" in filename.lower() or "master supply agreement" in source or "contract" in filename.lower():
        return "agreement"
    if re.search(r"\binvoice\s*(?:number|no\.?|#)\s*[:#]", source) or "invoice_" in filename.lower():
        return "invoice"
    return "document"


def build_document_ontology(document_type: str, filename: str, text: str, invoice_meta=None) -> Dict[str, Any]:
    document_type = document_type if document_type in DOCUMENT_ONTOLOGY else infer_ontology_type(filename, text)
    schema = DOCUMENT_ONTOLOGY.get(document_type, DOCUMENT_ONTOLOGY["document"])
    refs = {m.group(0).upper().replace(" ", "") for m in REFERENCE_RE.finditer(text or "")}
    refs.update("INV:" + m.group(1).upper() for m in LONG_INVOICE_RE.finditer(text or ""))
    meta = invoice_meta or {}
    for key, prefixes in (("invoice_no", ("INV:",)), ("purchase_order", ("PO", "PO:")), ("agreement", ("AGR", "AGREEMENT", "CONTRACT", "AGR:"))):
        value = str(meta.get(key) or "").strip().upper()
        if value:
            refs.add(value if any(value.startswith(p) for p in prefixes) else prefixes[-1] + value)
    return {
        "class": schema["class"],
        "document_type": document_type,
        "description": schema["description"],
        "entity_types": schema["entity_types"],
        "properties": schema["properties"],
        "allowed_relations": schema["relations"],
        "identifiers": sorted(refs),
        "schema_version": "1.0",
    }


def _link_label(reference: str) -> str:
    if reference.startswith("CASE"):
        return "SAME CASE"
    if reference.startswith(("AGR", "AGREEMENT", "CONTRACT")):
        return "SAME AGREEMENT"
    if reference.startswith("PO"):
        return "SAME PURCHASE ORDER"
    if reference.startswith("INV"):
        return "REFERENCES INVOICE"
    if reference.startswith("CN"):
        return "SAME CREDIT NOTE"
    return "SHARED REFERENCE"


def link_document_to_existing(document: Dict[str, Any], existing_documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Create one persisted document edge per prior document with a shared business ID."""
    ontology = document.get("ontology") or {}
    refs = set(ontology.get("identifiers") or [])
    if not refs:
        return []
    links = []
    for other in existing_documents:
        other_refs = set((other.get("ontology") or {}).get("identifiers") or [])
        shared = refs & other_refs
        if not shared:
            continue
        # Prefer a specific commercial identifier over a general case identifier.
        reference = max(shared, key=lambda x: (0 if x.startswith("CASE") else 2 if x.startswith(("PO", "AGR", "AGREEMENT", "CONTRACT", "INV", "CN")) else 1, len(x)))
        links.append({
            "id": "doclink-" + "-".join(sorted([str(document.get("id")), str(other.get("id"))])),
            "source": document.get("id"),
            "target": other.get("id"),
            "label": _link_label(reference),
            "reference": reference,
            "match_type": "shared_business_identifier",
            "confidence": 1.0,
        })
    return links


def prepare_document(document: Dict[str, Any], existing_documents: List[Dict[str, Any]]) -> None:
    text = document.get("raw_text") or document.get("text_content") or ""
    doc_type = document.get("document_type") or infer_ontology_type(document.get("filename", ""), text)
    document["document_type"] = doc_type
    document["ontology"] = build_document_ontology(doc_type, document.get("filename", ""), text, document.get("invoice_meta"))
    document["document_links"] = link_document_to_existing(document, existing_documents)
    for link in document["document_links"]:
        target = next((item for item in existing_documents if item.get("id") == link["target"]), None)
        if target is not None:
            reverse = {**link, "source": link["target"], "target": link["source"]}
            target.setdefault("document_links", []).append(reverse)


def annotate_extractions(ontology: Dict[str, Any], entities: List[Dict[str, Any]], relationships: List[Dict[str, Any]]) -> None:
    allowed_types = set(ontology.get("entity_types") or [])
    allowed_relations = set(ontology.get("allowed_relations") or [])
    relation_aliases = {
        "SIGNED": "BINDS", "PURCHASED": "PROCURES", "SUPPLIES": "PROCURES",
        "HAS_VALUE": "HAS_VALUE", "EFFECTIVE_DATE": "EFFECTIVE_ON", "EXPIRES_ON": "EFFECTIVE_ON",
        "ISSUED_BY": "ISSUED_BY", "BILLED_TO": "BILLED_TO", "CONTAINS": "CONTAINS_ITEM",
    }
    for entity in entities:
        entity["ontology_class"] = "Contract" if entity.get("type") == "Agreement" else entity.get("type", "Entity")
        entity["ontology_document_class"] = ontology.get("class")
        entity["ontology_validated"] = entity["ontology_class"] in allowed_types
    for relation in relationships:
        raw = str(relation.get("relation_type", "")).upper()
        mapped = relation_aliases.get(raw, raw)
        relation["ontology_document_class"] = ontology.get("class")
        relation["ontology_relation"] = mapped if mapped in allowed_relations else None
        relation["ontology_validated"] = mapped in allowed_relations


def rebuild_document_links(documents: List[Dict[str, Any]]) -> None:
    """Annotate older records with ontology metadata and rebuild deterministic reference edges."""
    for doc in documents:
        doc_type = doc.get("document_type") or infer_ontology_type(doc.get("filename", ""), doc.get("raw_text") or doc.get("text_content") or "")
        doc["ontology"] = build_document_ontology(doc_type, doc.get("filename", ""), doc.get("raw_text") or doc.get("text_content") or "", doc.get("invoice_meta"))
        doc["document_links"] = []
    for index, doc in enumerate(documents):
        for link in link_document_to_existing(doc, documents[:index]):
            doc["document_links"].append(link)
            target = next((d for d in documents[:index] if d.get("id") == link["target"]), None)
            if target is not None:
                target.setdefault("document_links", []).append({**link, "source": link["target"], "target": link["source"]})
