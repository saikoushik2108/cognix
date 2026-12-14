"""Read the supplied Paper Trail SQLite graph as a compact document graph."""

import json
import re
import sqlite3
from collections import defaultdict
from functools import lru_cache
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
PACKAGED_DATA_DIR = Path(__file__).resolve().parents[2] / "seed_data"


def _database_path(name):
    local_path = DATA_DIR / name
    return local_path if local_path.exists() else PACKAGED_DATA_DIR / name


GRAPH_DB = _database_path("paper_trail_graph.sqlite3")
LEDGER_DB = _database_path("paper_trail.sqlite3")


def _read_only_connection(path: Path):
    if not path.exists():
        return None
    return sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)


def _json_props(value):
    try:
        return json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}


def _normalize(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


@lru_cache(maxsize=1)
def get_document_graph(limit=None):
    """Collapse each source Document and its Invoice record into one graph node.

    Repeated line items connect invoice documents directly. Entity nodes remain in
    each invoice node's metadata, which prevents one invoice from being drawn as
    several nodes while retaining the extracted details for inspection.
    """
    graph_db = _read_only_connection(GRAPH_DB)
    if graph_db is None:
        return None
    try:
        node_props = {
            node_id: (node_type, _json_props(props))
            for node_id, node_type, props in graph_db.execute("SELECT node_id, type, props FROM nodes")
        }
        edges = list(graph_db.execute("SELECT edge_id, type, src, dst, props FROM edges"))
        claims = defaultdict(list)
        for document_id, kind, ref_id, evidence, review_status in graph_db.execute(
            "SELECT document_id, kind, ref_id, evidence, review_status FROM claims WHERE active=1"
        ):
            if kind == "node":
                claims[ref_id].append({"evidence": evidence, "review_status": review_status})

        document_nodes = {nid: props for nid, (kind, props) in node_props.items() if kind == "Document"}
        invoice_by_document = {}
        vendor_by_invoice = defaultdict(list)
        customer_by_invoice = defaultdict(list)
        items_by_invoice = defaultdict(list)
        for _, kind, source, target, _ in edges:
            if kind == "SUPPORTS" and source in document_nodes and node_props.get(target, (None,))[0] == "Invoice":
                invoice_by_document[source] = target
            elif kind == "ISSUED" and node_props.get(source, (None,))[0] == "Vendor":
                vendor_by_invoice[target].append(source)
            elif kind == "BILLED_TO" and node_props.get(target, (None,))[0] == "Customer":
                customer_by_invoice[source].append(target)
            elif kind == "CONTAINS" and node_props.get(target, (None,))[0] == "LineItem":
                items_by_invoice[source].append(target)

        ingestion_status = {}
        ledger_db = _read_only_connection(LEDGER_DB)
        if ledger_db is not None:
            try:
                ingestion_status = dict(ledger_db.execute("SELECT document_id, status FROM documents"))
            finally:
                ledger_db.close()

        ordered_docs = sorted(document_nodes.items(), key=lambda pair: (pair[1].get("filename", "").lower(), pair[0]))
        selected_docs = ordered_docs if not limit or limit <= 0 else ordered_docs[:limit]
        selected_ids = {doc_id for doc_id, _ in selected_docs}
        nodes = []
        document_line_items = {}
        shared_value_docs = defaultdict(set)
        ledger_ids = {}
        for doc_id, props in document_nodes.items():
            ledger_ids[doc_id] = props.get("document_id") or doc_id

        for document_id, document in selected_docs:
            invoice_id = invoice_by_document.get(document_id)
            invoice = node_props.get(invoice_id, (None, {}))[1]
            vendor_id = next(iter(vendor_by_invoice.get(invoice_id, [])), None)
            customer_id = next(iter(customer_by_invoice.get(invoice_id, [])), None)
            vendor = node_props.get(vendor_id, (None, {}))[1]
            customer = node_props.get(customer_id, (None, {}))[1]
            line_items = [node_props.get(item_id, (None, {}))[1] for item_id in items_by_invoice.get(invoice_id, [])]
            line_items.sort(key=lambda item: (item.get("position", item.get("row_index", 0)), _normalize(item.get("description")).lower()))
            document_line_items[document_id] = line_items

            for value in [vendor.get("match_key"), customer.get("match_key")]:
                if value:
                    shared_value_docs[("PARTY", str(value).lower())].add(document_id)
            for item in line_items:
                description = _normalize(item.get("description"))
                if len(description) >= 5:
                    shared_value_docs[("ITEM", description.casefold())].add(document_id)

            invoice_number = _normalize(invoice.get("invoice_number"))
            total = invoice.get("total_amount")
            invoice_date = invoice.get("invoice_date")
            item_summary = [
                f"{item.get('description', 'Line item')} — qty {item.get('quantity', 'N/A')} — {item.get('amount', item.get('unit_price', 'N/A'))}"
                for item in line_items
            ]
            identifiers = [f"INV:{invoice_number}"] if invoice_number else []
            nodes.append({
                "id": document_id,
                "label": document.get("filename") or f"Invoice {invoice_number or document_id[:8]}",
                "type": "Invoice",
                "color": "#f59e0b",
                "data": {
                    "id": document_id,
                    "label": document.get("filename") or f"Invoice {invoice_number or document_id[:8]}",
                    "type": "Invoice",
                    "source": document.get("filename"),
                    "summary": f"Invoice {invoice_number or 'number unavailable'} — {vendor.get('name') or 'Vendor unavailable'} to {customer.get('name') or 'Customer unavailable'} — total {total if total is not None else 'N/A'}.",
                    "document_type": "invoice",
                    "ontology": {
                        "class": "Invoice", "document_type": "invoice",
                        "description": "Invoice extracted from the supplied Paper Trail graph database.",
                        "identifiers": identifiers,
                    },
                    "invoice_meta": {
                        "invoice_no": invoice_number,
                        "date": invoice_date,
                        "total_amount": total,
                        "subtotal": invoice.get("subtotal"),
                        "tax_amount": invoice.get("tax_amount"),
                        "currency": invoice.get("currency"),
                        "seller": vendor.get("name"),
                        "client": customer.get("name"),
                        "items": line_items,
                    },
                    "chunks": item_summary,
                    "properties": {"identifiers": identifiers},
                    "ingestion_status": ingestion_status.get(ledger_ids.get(document_id), "unknown"),
                    "review_status": invoice.get("review_status", "needs_review"),
                    "claim_count": sum(len(claims.get(ref_id, [])) for ref_id in [document_id, invoice_id, *items_by_invoice.get(invoice_id, [])]),
                },
            })

        # Relate documents only where the source graph contains a shared party or
        # line item. Aggregate repeated matches to one labeled edge per pair.
        pair_matches = defaultdict(lambda: {"items": set(), "parties": set()})
        for (match_kind, value), ids in shared_value_docs.items():
            relevant = sorted(ids & selected_ids)
            for index, source in enumerate(relevant):
                for target in relevant[index + 1:]:
                    pair = (source, target)
                    pair_matches[pair]["items" if match_kind == "ITEM" else "parties"].add(value)

        edges = []
        for (source, target), matches in pair_matches.items():
            if matches["items"]:
                label = "SHARES LINE ITEM"
                shared_count = len(matches["items"])
            else:
                label = "SHARES PARTY"
                shared_count = len(matches["parties"])
            edges.append({
                "id": f"shared-{source}-{target}",
                "source": source,
                "target": target,
                "label": label,
                "data": {"match_type": "shared_invoice_content", "shared_item_or_party_count": shared_count},
            })

        # Add one contract node and one summarized email-thread node per case.
        # The 20 messages stay inside their thread node; they never become graph nodes.
        synthetic_path = Path(__file__).resolve().parents[2] / "sample_documents" / "synthetic_linked_cases" / "cases.json"
        linked_synthetic_cases = 0
        linked_synthetic_message_count = 0
        linked_synthetic_addenda = 0
        if synthetic_path.exists():
            try:
                cases = json.loads(synthetic_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                cases = []
            invoice_node_ids = {
                str(node["data"].get("invoice_meta", {}).get("invoice_no", "")): node["id"]
                for node in nodes if node.get("type") == "Invoice"
            }
            invoice_nodes_by_id = {node["id"]: node for node in nodes if node.get("type") == "Invoice"}
            for case in cases:
                invoice_node_id = invoice_node_ids.get(str(case.get("invoice_number", "")))
                if not invoice_node_id:
                    continue
                linked_synthetic_cases += 1
                linked_synthetic_message_count += int(case.get("email_count", 0))
                case_id = str(case["case_id"])
                agreement_id = str(case["agreement_id"])
                invoice_number = str(case["invoice_number"])
                contract_id = f"synthetic-contract-{case_id}"
                email_id = f"synthetic-email-thread-{case_id}"
                contract_name = case.get("contract_filename", f"Contract_{agreement_id}.txt")
                email_name = case.get("email_filename", f"Email_Thread_{case_id}.txt")
                linked_invoice_meta = invoice_nodes_by_id[invoice_node_id]["data"].get("invoice_meta", {})
                shared_identifiers = [f"CASE:{case_id}", f"AGR:{agreement_id}",
                                      f"PO:{case['purchase_order']}", f"INV:{invoice_number}"]
                nodes.extend([
                    {"id": contract_id, "label": contract_name, "type": "Contract", "color": "#7c3aed",
                     "data": {"id": contract_id, "label": contract_name, "type": "Contract", "source": contract_name,
                              "summary": f"Synthetic agreement {agreement_id} for invoice {invoice_number}; net 30, 12-month warranty.",
                              "document_type": "agreement", "ontology": {"class": "Agreement", "document_type": "agreement",
                                  "description": "Synthetic demonstration agreement; not a real contract.", "identifiers": shared_identifiers},
                              "chunks": [case.get("contract_text", "")], "source_text": case.get("contract_text", ""),
                              "invoice_meta": linked_invoice_meta, "purchase_order": case["purchase_order"],
                              "properties": {"identifiers": shared_identifiers}, "synthetic": True,
                              "case_id": case_id, "agreement_id": agreement_id}},
                    {"id": email_id, "label": email_name, "type": "EmailThread", "color": "#8b5cf6",
                     "data": {"id": email_id, "label": email_name, "type": "EmailThread", "source": email_name,
                              "summary": case.get("email_summary", ""), "document_type": "email_thread",
                              "ontology": {"class": "EmailThread", "document_type": "email_thread",
                                  "description": f"One synthetic email thread containing {case.get('email_count', 0)} messages.",
                                  "identifiers": shared_identifiers},
                              "chunks": [case.get("email_summary", "")], "source_text": case.get("email_text", ""),
                              "invoice_meta": linked_invoice_meta, "purchase_order": case["purchase_order"],
                              "email_count": case.get("email_count", 0), "messages": case.get("messages", []),
                              "properties": {"identifiers": shared_identifiers}, "synthetic": True,
                              "case_id": case_id, "agreement_id": agreement_id}}
                ])
                edges.extend([
                    {"id": f"synthetic-invoice-contract-{case_id}", "source": invoice_node_id,
                     "target": contract_id, "label": "GOVERNED BY AGREEMENT",
                     "data": {"match_type": "explicit_synthetic_case_reference", "reference": agreement_id}},
                    {"id": f"synthetic-invoice-email-{case_id}", "source": invoice_node_id,
                     "target": email_id, "label": "DISCUSSED IN EMAIL THREAD",
                     "data": {"match_type": "explicit_synthetic_case_reference", "reference": case_id}},
                    {"id": f"synthetic-contract-email-{case_id}", "source": contract_id,
                     "target": email_id, "label": "DISCUSSED IN EMAIL THREAD",
                     "data": {"match_type": "explicit_synthetic_case_reference", "reference": agreement_id}},
                ])

            # Supplemental synthetic documents are ordinary document nodes in the
            # evaluator graph, linked by the explicit business references in text.
            for addendum_path in sorted(synthetic_path.parent.glob("Contract_Addendum_*.txt")):
                try:
                    addendum_text = addendum_path.read_text(encoding="utf-8")
                except OSError:
                    continue
                agreement_match = re.search(r"\bAGR[-:#]\s*([A-Z0-9]+(?:-[A-Z0-9]+)*)\b", addendum_text, re.I)
                case_match = re.search(r"\bCASE[-:#]\s*([A-Z0-9]+(?:-[A-Z0-9]+)*)\b", addendum_text, re.I)
                invoice_match = re.search(r"\bINV[:#\s-]*([0-9]{6,10})\b", addendum_text, re.I)
                if not (agreement_match and case_match and invoice_match):
                    continue
                agreement_id = "AGR-" + agreement_match.group(1).upper()
                case_id = "CASE-" + case_match.group(1).upper()
                invoice_number = invoice_match.group(1)
                invoice_node_id = invoice_node_ids.get(invoice_number)
                contract_node_id = f"synthetic-contract-{case_id}"
                if not invoice_node_id or contract_node_id not in {node["id"] for node in nodes}:
                    continue
                addendum_id = "synthetic-addendum-" + addendum_path.stem
                identifiers = [f"AGR:{agreement_id}", f"CASE:{case_id}", f"INV:{invoice_number}"]
                nodes.append({
                    "id": addendum_id, "label": addendum_path.name, "type": "Contract", "color": "#7c3aed",
                    "data": {
                        "id": addendum_id, "label": addendum_path.name, "type": "Contract",
                        "source": addendum_path.name,
                        "summary": f"Synthetic contract addendum {addendum_path.name} for {agreement_id} and invoice {invoice_number}.",
                        "document_type": "agreement", "ontology": {
                            "class": "Contract", "document_type": "agreement",
                            "description": "Synthetic demonstration addendum; not a real contract.",
                            "identifiers": identifiers,
                        },
                        "chunks": [addendum_text], "source_text": addendum_text,
                        "invoice_meta": invoice_nodes_by_id[invoice_node_id]["data"].get("invoice_meta", {}),
                        "properties": {"identifiers": identifiers}, "synthetic": True,
                        "case_id": case_id, "agreement_id": agreement_id,
                    },
                })
                edges.extend([
                    {"id": f"synthetic-addendum-invoice-{case_id}", "source": invoice_node_id,
                     "target": addendum_id, "label": "SUPPLEMENTS INVOICE AGREEMENT",
                     "data": {"match_type": "explicit_synthetic_document_reference", "reference": invoice_number}},
                    {"id": f"synthetic-addendum-contract-{case_id}", "source": contract_node_id,
                     "target": addendum_id, "label": "AMENDS AGREEMENT",
                     "data": {"match_type": "explicit_synthetic_document_reference", "reference": agreement_id}},
                ])
                linked_synthetic_addenda += 1

        return {
            "nodes": nodes,
            "edges": edges,
            "meta": {
                "total_nodes": len(nodes),
                "total_edges": len(edges),
                "total_documents": len(document_nodes) + 2 * (linked_synthetic_cases if synthetic_path.exists() else 0) + linked_synthetic_addenda,
                "synthetic_contracts": linked_synthetic_cases if synthetic_path.exists() else 0,
                "synthetic_email_threads": linked_synthetic_cases if synthetic_path.exists() else 0,
                "synthetic_email_messages": linked_synthetic_message_count if synthetic_path.exists() else 0,
                "synthetic_addenda": linked_synthetic_addenda,
                "linked_documents": len({node for edge in edges for node in (edge["source"], edge["target"])}),
                "source": "paper_trail_graph.sqlite3",
            },
        }
    finally:
        graph_db.close()


def get_agent_documents():
    """Return graph documents in the shape expected by the retrieval agent."""
    graph = get_document_graph()
    if not graph:
        return []
    documents = []
    for node in graph["nodes"]:
        data = node.get("data", {})
        doc_type = data.get("document_type", "document")
        meta = data.get("invoice_meta") or {}
        source_text = data.get("source_text") or data.get("summary", "")
        if doc_type == "invoice":
            item_lines = [
                f"{item.get('description', 'Item')} | quantity {item.get('quantity', 'N/A')} | unit price {item.get('unit_price', 'N/A')} | amount {item.get('gross_amount', item.get('amount', 'N/A'))}"
                for item in meta.get("items", [])
            ]
            source_text = "\n".join([
                f"Invoice INV:{meta.get('invoice_no', '')}", f"Vendor: {meta.get('seller', '')}",
                f"Buyer: {meta.get('client', '')}", f"Date: {meta.get('date', '')}",
                f"Total: {meta.get('total_amount', '')} {meta.get('currency', '')}", *item_lines,
            ])
        documents.append({
            "id": str(node.get("id")), "filename": data.get("source") or node.get("label", "Document"),
            "document_type": doc_type, "raw_text": source_text, "text_content": source_text,
            "summary": data.get("summary", ""), "ontology": data.get("ontology", {}),
            "invoice_meta": meta, "synthetic": data.get("synthetic", False),
            "case_id": data.get("case_id"), "agreement_id": data.get("agreement_id"),
            "purchase_order": data.get("purchase_order"),
            "graph_metadata": {
                "invoice_ref": f"INV:{meta.get('invoice_no')}" if meta.get("invoice_no") else None,
                "purchase_order": data.get("purchase_order"),
                "agreement_id": data.get("agreement_id"),
                "case_id": data.get("case_id"),
                "supplier_key": re.sub(r"[^a-z0-9]+", "", str(meta.get("seller") or "").casefold()),
                "item_keys": sorted({
                    re.sub(r"\s+", " ", str(item.get("description") or "")).strip().casefold()
                    for item in meta.get("items", []) if item.get("description")
                }),
            },
        })
    return documents
