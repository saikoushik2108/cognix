"""Ontology-guided document typing and cross-document reference linking."""

import re
import hashlib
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

# Require a separator after the identifier prefix so the word "Invoice" is not
# misread as the reference "INV" + "OICE" and used to connect every invoice.
REFERENCE_RE = re.compile(r"\b(?:CASE|PO|AGR|AGREEMENT|CONTRACT|CN|INV)[\t :#-]+[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.I)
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


def _reference_kind(reference: str) -> str:
    value = reference.upper()
    if value.startswith("CASE"):
        return "case"
    if value.startswith("PO"):
        return "purchase_order"
    if value.startswith(("AGR", "AGREEMENT", "CONTRACT")):
        return "agreement"
    if value.startswith("INV"):
        return "invoice"
    if value.startswith("CN"):
        return "credit_note"
    return "other"


def _document_identity(document: Dict[str, Any]) -> str:
    ontology = document.get("ontology") or {}
    doc_type = ontology.get("document_type") or infer_ontology_type(document.get("filename", ""), document.get("raw_text") or document.get("text_content") or "")
    refs = ontology.get("identifiers") or []
    wanted_kind = {"invoice": "invoice", "agreement": "agreement", "purchase_order": "purchase_order"}.get(doc_type)
    primary = next((ref for ref in refs if _reference_kind(ref) == wanted_kind), None) if wanted_kind else None
    if primary and doc_type == "invoice":
        # Invoice numbers are the stable key in this corpus; OCR vendor names vary
        # across duplicate imports, so they must not create extra graph nodes.
        return f"{doc_type}:{primary}"
    if primary:
        return f"{doc_type}:{primary}"
    text = re.sub(r"\s+", " ", str(document.get("raw_text") or document.get("text_content") or "").lower()).strip()
    identity = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else str(document.get("filename", "")).strip().lower()
    return f"{doc_type}:{identity}"


def collapse_duplicate_documents(documents: List[Dict[str, Any]]):
    """Return unique graph documents and a map from every source ID to its visible node ID."""
    groups = {}
    order = []
    for document in documents:
        key = _document_identity(document)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(document)

    unique_documents = []
    id_map = {}
    for key in order:
        group = groups[key]
        representative = max(group, key=lambda doc: len(doc.get("raw_text") or doc.get("text_content") or ""))
        node_document = dict(representative)
        node_document["duplicate_count"] = len(group)
        node_document["duplicate_source_files"] = sorted({doc.get("filename", "") for doc in group if doc.get("filename")})
        representative_id = str(representative.get("id"))
        for source_document in group:
            id_map[str(source_document.get("id"))] = representative_id
        unique_documents.append(node_document)
    return unique_documents, id_map


def _document_edge(document: Dict[str, Any], other: Dict[str, Any], shared: set) -> Dict[str, Any] | None:
    left_type = (document.get("ontology") or {}).get("document_type", "document")
    right_type = (other.get("ontology") or {}).get("document_type", "document")
    kinds = {_reference_kind(ref) for ref in shared}

    # Multiple invoices under one PO belong to the same case, but should not form a clique.
    if left_type == right_type == "invoice" and not (kinds & {"invoice", "credit_note"}):
        return None

    preferred = []
    label = "RELATED DOCUMENTS"
    if left_type == "invoice" and right_type == "purchase_order":
        preferred, label = ["purchase_order"], "BILLED UNDER PURCHASE ORDER"
    elif right_type == "invoice" and left_type == "purchase_order":
        preferred, label = ["purchase_order"], "BILLED UNDER PURCHASE ORDER"
    elif left_type == "invoice" and right_type == "agreement":
        preferred, label = ["agreement"], "REFERENCES AGREEMENT"
    elif right_type == "invoice" and left_type == "agreement":
        preferred, label = ["agreement"], "REFERENCES AGREEMENT"
    elif left_type == "purchase_order" and right_type == "agreement":
        preferred, label = ["agreement"], "GOVERNED BY AGREEMENT"
    elif right_type == "purchase_order" and left_type == "agreement":
        preferred, label = ["agreement"], "GOVERNED BY AGREEMENT"
    elif "email_thread" in {left_type, right_type} and "invoice" in {left_type, right_type}:
        preferred, label = ["invoice", "purchase_order", "agreement"], "DISCUSSED IN EMAIL THREAD"
    elif "email_thread" in {left_type, right_type}:
        preferred, label = ["purchase_order", "agreement", "credit_note", "invoice", "case"], "REFERENCED IN EMAIL THREAD"
    else:
        preferred = ["invoice", "credit_note", "agreement", "purchase_order", "case", "other"]

    ref = next((item for kind in preferred for item in shared if _reference_kind(item) == kind), None)
    if ref is None:
        return None
    # Orient links from the record that references another record.
    if left_type == "email_thread" or (left_type == "invoice" and right_type in {"agreement", "purchase_order"}) or (left_type == "purchase_order" and right_type == "agreement"):
        source, target = document, other
    elif right_type == "email_thread" or (right_type == "invoice" and left_type in {"agreement", "purchase_order"}) or (right_type == "purchase_order" and left_type == "agreement"):
        source, target = other, document
    else:
        source, target = document, other
        label = _link_label(ref)
    return {
        "source": source.get("id"), "target": target.get("id"),
        "label": label, "reference": ref,
    }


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
        edge = _document_edge(document, other, shared)
        if edge is None:
            continue
        edge.update({
            "id": "doclink-" + "-".join(sorted([str(document.get("id")), str(other.get("id"))])),
            "match_type": "shared_business_identifier",
            "confidence": 1.0,
        })
        links.append(edge)
    return links


def prepare_document(document: Dict[str, Any], existing_documents: List[Dict[str, Any]]) -> None:
    text = document.get("raw_text") or document.get("text_content") or ""
    doc_type = document.get("document_type") or infer_ontology_type(document.get("filename", ""), text)
    document["document_type"] = doc_type
    document["ontology"] = build_document_ontology(doc_type, document.get("filename", ""), text, document.get("invoice_meta"))
    document["document_links"] = link_document_to_existing(document, existing_documents)
    for link in document["document_links"]:
        peer_id = link["target"] if link["source"] == document.get("id") else link["source"]
        target = next((item for item in existing_documents if item.get("id") == peer_id), None)
        if target is not None:
            target.setdefault("document_links", []).append(dict(link))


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
            peer_id = link["target"] if link["source"] == doc.get("id") else link["source"]
            target = next((d for d in documents[:index] if d.get("id") == peer_id), None)
            if target is not None:
                target.setdefault("document_links", []).append(dict(link))
