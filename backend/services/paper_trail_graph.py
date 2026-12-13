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

        return {
            "nodes": nodes,
            "edges": edges,
            "meta": {
                "total_nodes": len(nodes),
                "total_edges": len(edges),
                "total_documents": len(document_nodes),
                "linked_documents": len({node for edge in edges for node in (edge["source"], edge["target"])}),
                "source": "paper_trail_graph.sqlite3",
            },
        }
    finally:
        graph_db.close()
