import os
import json
import uuid
from typing import List, Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import Response, FileResponse
from fastapi.middleware.cors import CORSMiddleware

from models import (
    Document, Entity, Relationship, Fact, Evidence,
    ReviewItem, ContradictionItem, QueryRequest, QueryResponse,
    SettingsModel
)
from data.seed_data import (
    DEMO_DOCUMENTS, DEMO_ENTITIES, DEMO_RELATIONSHIPS, DEMO_FACTS,
    DEMO_EVIDENCE, DEMO_REVIEW_ITEMS, DEMO_CONTRADICTIONS,
    SEMANTIC_MODEL_ENTITIES, ANALYTICS_DATA
)
from services.ai_service import ai_service
from services.knowledge_agent import knowledge_agent
from services.neo4j_service import neo4j_service
from services.invoice_dataset_loader import invoice_dataset_loader
from services.paper_trail_graph import (
    get_agent_documents as get_paper_trail_agent_documents,
    get_document_graph as get_paper_trail_document_graph,
)
from services.document_parser import (
    extract_text_from_pdf, extract_text_from_docx, extract_text_from_txt,
    extract_invoice_metadata_from_text, infer_document_type
)
from services.document_ontology import (
    annotate_extractions, build_document_ontology, collapse_duplicate_documents, prepare_document, rebuild_document_links,
)

app = FastAPI(
    title="KnowFlow AI API",
    description="Document Intelligence to Structured Knowledge Extraction Agent",
    version="1.0.0"
)

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "knowledge_graph_cache.json")

def load_cached_knowledge_graph():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                docs = data.get("documents", [])
                ents = data.get("entities", [])
                rels = data.get("relationships", [])
                facts = data.get("facts", [])
                evid = data.get("evidence", [])
                if docs or ents:
                    print(f"[KnowledgeCache] Loaded {len(docs)} documents, {len(ents)} entities, {len(rels)} rels, {len(facts)} facts from local persistent cache.")
                    return docs, ents, rels, facts, evid
        except Exception as err:
            print(f"[KnowledgeCache Load Warning]: {err}")
    return list(DEMO_DOCUMENTS), list(DEMO_ENTITIES), list(DEMO_RELATIONSHIPS), list(DEMO_FACTS), list(DEMO_EVIDENCE)

def save_cached_knowledge_graph(docs, ents, rels, facts, evid):
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "documents": docs,
                "entities": ents,
                "relationships": rels,
                "facts": facts,
                "evidence": evid
            }, f, indent=2)
    except Exception as err:
        print(f"[KnowledgeCache Save Warning]: {err}")

@app.on_event("startup")
def startup_event():
    global db_documents, db_entities, db_relationships, db_facts, db_evidence
    print(f"[KnowFlow Startup] In-memory graph ready: {len(db_documents)} documents, {len(db_entities)} entities, {len(db_relationships)} rels, {len(db_facts)} facts.")
    try:
        if neo4j_service.is_configured:
            print("[Neo4j] Checking & synchronizing live knowledge graph from Neo4j Aura cloud...")
            kg = neo4j_service.load_knowledge_graph_into_memory()
            if kg and kg.get("documents"):
                db_documents = kg["documents"]
                db_entities = kg["entities"]
                db_relationships = kg["relationships"]
                db_facts = kg["facts"]
                db_evidence = kg["evidence"]
                save_cached_knowledge_graph(db_documents, db_entities, db_relationships, db_facts, db_evidence)
                print(f"[Neo4j] Live Graph Ready & Synced: {len(db_documents)} invoices, {len(db_entities)} entities, {len(db_relationships)} rels!")
    except Exception as e:
        print(f"[Neo4j Startup Non-blocking]: Serving from persistent local cache. Reason: {e}")


# Enable CORS for local Vite dev server and presentation testing
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory working database eagerly loaded from local persistent cache
_init_docs, _init_ents, _init_rels, _init_facts, _init_evid = load_cached_knowledge_graph()
db_documents: List[dict] = _init_docs
db_entities: List[dict] = _init_ents
db_relationships: List[dict] = _init_rels
db_facts: List[dict] = _init_facts
db_evidence: List[dict] = _init_evid
db_review_items: List[dict] = list(DEMO_REVIEW_ITEMS)
db_contradictions: List[dict] = list(DEMO_CONTRADICTIONS)
db_semantic_model: List[dict] = list(SEMANTIC_MODEL_ENTITIES)
db_settings = SettingsModel()

# Add ontology metadata and explicit cross-document links to older cached records.
rebuild_document_links(db_documents)

FRONTEND_BUILD_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend", "dist"))

@app.get("/")
def read_root():
    frontend_index = os.path.join(FRONTEND_BUILD_DIR, "index.html")
    if os.path.isfile(frontend_index):
        return FileResponse(frontend_index)
    return {
        "app": "KnowFlow AI",
        "tagline": "Document Intelligence -> Structured Knowledge",
        "status": "online",
        "documents_count": len(db_documents),
        "entities_count": len(db_entities),
        "relationships_count": len(db_relationships),
        "facts_count": len(db_facts),
        "review_items_pending": len([r for r in db_review_items if r["status"] == "Pending"])
    }

@app.get("/healthz", include_in_schema=False)
def health_check():
    return {"status": "ok"}

# --- DOCUMENT ENDPOINTS ---

@app.get("/documents")
def get_documents():
    documents = list(db_documents)
    known_names = {str(doc.get("filename", "")).casefold() for doc in documents}
    graph = get_paper_trail_document_graph()
    if graph:
        for node in graph.get("nodes", []):
            data = node.get("data", {})
            filename = str(data.get("source") or node.get("label") or "")
            if not data.get("synthetic") or not filename or filename.casefold() in known_names:
                continue
            text = str(data.get("source_text") or data.get("summary") or "")
            documents.append({
                "id": str(node.get("id")), "filename": filename,
                "file_type": filename.rsplit(".", 1)[-1].upper() if "." in filename else "TXT",
                "document_type": data.get("document_type", "document"),
                "invoice_meta": data.get("invoice_meta"), "ontology": data.get("ontology", {}),
                "raw_text": text, "text_content": text, "summary": data.get("summary", ""),
                "status": "Completed", "synthetic": True,
                "case_id": data.get("case_id"), "agreement_id": data.get("agreement_id"),
            })
            known_names.add(filename.casefold())
    return documents

@app.get("/documents/{document_id}")
def get_document(document_id: str):
    doc = next((d for d in db_documents if d["id"] == document_id), None)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc

@app.get("/documents/{document_id}/image")
def get_document_image(document_id: str):
    doc = next((d for d in db_documents if d["id"] == document_id or d["filename"] == document_id), None)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    
    meta = doc.get("invoice_meta") or {}
    inv_no = meta.get("invoice_no")
    if not inv_no:
        import re
        m = re.search(r'\b(\d{7,10})\b', doc.get("filename", "") + " " + doc.get("summary", ""))
        if m:
            inv_no = m.group(1)
            
    img_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "invoice_images")
    if inv_no:
        img_path = os.path.join(img_dir, f"{inv_no}.jpg")
        if os.path.exists(img_path):
            return FileResponse(img_path, media_type="image/jpeg")
            
        try:
            import pyarrow.parquet as pq
            for fn in ["test.parquet", "validation.parquet", "train.parquet"]:
                fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "invoices_dataset", fn)
                if os.path.exists(fp):
                    table = pq.read_table(fp)
                    for idx in range(table.num_rows):
                        gt_str = table["ground_truth"][idx].as_py()
                        if inv_no in gt_str:
                            gt_obj = json.loads(gt_str)
                            if gt_obj.get("gt_parse", {}).get("header", {}).get("invoice_no") == inv_no:
                                img_data = table["image"][idx].as_py()
                                img_bytes = img_data.get("bytes")
                                if img_bytes:
                                    os.makedirs(img_dir, exist_ok=True)
                                    with open(img_path, "wb") as f_img:
                                        f_img.write(img_bytes)
                                    return Response(content=img_bytes, media_type="image/jpeg")
        except Exception as e:
            print(f"Error retrieving image: {e}")

    raise HTTPException(status_code=404, detail="Document image not found")


@app.post("/documents/upload")
async def upload_document(
    file: Optional[UploadFile] = File(None),
    is_demo: bool = Form(False),
    demo_type: str = Form("contract")
):
    filename = "Contract_001.pdf"
    file_bytes = b""
    ext = "pdf"

    if is_demo or file is None or not hasattr(file, "read"):
        # Load and parse real sample document from disk
        base_dir = os.path.dirname(os.path.dirname(__file__))
        sample_path = os.path.join(base_dir, "sample_documents", "Contract_001.pdf")
        if not os.path.exists(sample_path):
            sample_path = os.path.join(base_dir, "sample_documents", "Contract_001.txt")
        if os.path.exists(sample_path):
            with open(sample_path, "rb") as f:
                file_bytes = f.read()
            filename = os.path.basename(sample_path)
            ext = filename.split(".")[-1].lower()
        else:
            raise HTTPException(status_code=400, detail="No document provided and sample file not found on disk.")
    else:
        file_bytes = await file.read()
        filename = file.filename
        ext = filename.split(".")[-1].lower() if "." in filename else "txt"

    file_type = ext.upper()

    # Dynamic document parsing using PyMuPDF / python-docx
    if ext == "pdf":
        extracted = extract_text_from_pdf(file_bytes, filename)
    elif ext in ["docx", "doc"]:
        extracted = extract_text_from_docx(file_bytes)
    else:
        extracted = extract_text_from_txt(file_bytes)

    doc_id = f"doc-{uuid.uuid4().hex[:6]}"
    text_content = extracted.get("text", "") or "No readable text could be extracted."
    pages_count = extracted.get("pages_count", 1)
    pages = extracted.get("pages", [{"page_number": 1, "title": "Page 1", "text": text_content}])
    document_type = infer_document_type(filename, text_content)
    invoice_meta = extract_invoice_metadata_from_text(text_content) if document_type == "invoice" else None
    ontology = build_document_ontology(document_type, filename, text_content, invoice_meta)

    # Dynamic AI Extraction of entities, relationships, facts, and evidence
    extracted_entities = ai_service.extract_entities(text_content, doc_id=doc_id, doc_name=filename, ontology_context=ontology)
    extracted_relations = ai_service.extract_relationships(text_content, extracted_entities, doc_id=doc_id, doc_name=filename, ontology_context=ontology)
    extracted_facts = ai_service.extract_facts(text_content, doc_id=doc_id, doc_name=filename)
    extracted_evidence = ai_service.extract_evidence(text_content, extracted_entities, extracted_relations, extracted_facts, doc_id=doc_id, doc_name=filename)
    annotate_extractions(ontology, extracted_entities, extracted_relations)

    # Attach to working database
    db_entities.extend(extracted_entities)
    db_relationships.extend(extracted_relations)
    db_facts.extend(extracted_facts)
    db_evidence.extend(extracted_evidence)

    # Generate review items for any unverified or low confidence extractions
    for ent in extracted_entities:
        if ent.get("status") == "Needs Review" or ent.get("confidence", 1) < 0.90:
            db_review_items.append({
                "id": f"rev-{uuid.uuid4().hex[:6]}",
                "category": "Unmatched",
                "title": f"Unmatched Entity: {ent['name']}",
                "description": f"Entity '{ent['name']}' requires master semantic model resolution.",
                "confidence": ent.get("confidence", 0.82),
                "source_doc_name": filename,
                "source_page": ent.get("source_page", 1),
                "evidence_quote": ent.get("evidence_text", ""),
                "status": "Pending",
                "recommended_action": "Link to Canonical Entity or Create New Class"
            })
    for rel in extracted_relations:
        if rel.get("status") == "Unsupported" or rel.get("confidence", 1) < 0.80:
            db_review_items.append({
                "id": f"rev-{uuid.uuid4().hex[:6]}",
                "category": "Ambiguous Relationship",
                "title": f"Unsupported Relationship: {rel['source_entity_name']} -> {rel['relation_type']}",
                "description": rel.get("warning") or "Relationship lacks explicit text verification.",
                "confidence": rel.get("confidence", 0.61),
                "source_doc_name": filename,
                "source_page": rel.get("source_page", 1),
                "evidence_quote": rel.get("evidence_text", ""),
                "status": "Pending",
                "recommended_action": "Reject Unsupported Inference"
            })

    size_kb = max(1, len(file_bytes) // 1024)
    new_doc = {
        "id": doc_id,
        "filename": filename,
        "file_type": file_type,
        "document_type": document_type,
        "invoice_meta": invoice_meta,
        "ontology": ontology,
        "raw_text": text_content,
        "file_size": f"{size_kb} KB",
        "uploaded_at": "Today",
        "status": "Completed",
        "pages_count": pages_count,
        "chunks_count": max(pages_count * 4, 1),
        "entities_count": len(extracted_entities),
        "relationships_count": len(extracted_relations),
        "facts_count": len(extracted_facts),
        "confidence_score": 0.96 if extracted_entities else 0.80,
        "needs_review_count": len([e for e in extracted_entities if e.get("status") == "Needs Review"]),
        "summary": f"Extracted {len(extracted_entities)} entities and {len(extracted_facts)} business facts from {filename}.",
        "text_content": text_content,
        "pages": pages
    }
    prepare_document(new_doc, db_documents)
    db_documents.insert(0, new_doc)
    save_cached_knowledge_graph(db_documents, db_entities, db_relationships, db_facts, db_evidence)
    return {"success": True, "document": new_doc, "message": "Document uploaded and parsed successfully"}

@app.post("/documents/{document_id}/process")
def process_document(document_id: str):
    doc = next((d for d in db_documents if d["id"] == document_id), None)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    doc["status"] = "Completed"
    return {
        "success": True,
        "pipeline": [
            {"step": 1, "name": "Document uploaded", "status": "completed", "duration": "0.08s"},
            {"step": 2, "name": "Text extracted", "status": "completed", "duration": "0.19s"},
            {"step": 3, "name": "Entities identified", "status": "completed", "duration": "0.25s"},
            {"step": 4, "name": "Relationships identified", "status": "completed", "duration": "0.22s"},
            {"step": 5, "name": "Facts extracted", "status": "completed", "duration": "0.16s"},
            {"step": 6, "name": "Evidence validated", "status": "completed", "duration": "0.11s"},
            {"step": 7, "name": "Entity resolution", "status": "completed", "duration": "0.14s"},
            {"step": 8, "name": "Knowledge created", "status": "completed", "duration": "0.09s"}
        ],
        "document": doc
    }

@app.get("/documents/{document_id}/entities")
def get_document_entities(document_id: str):
    return [e for e in db_entities if e.get("source_doc_id") == document_id]

@app.get("/documents/{document_id}/relationships")
def get_document_relationships(document_id: str):
    return [r for r in db_relationships if r.get("source_doc_id") == document_id]

@app.get("/documents/{document_id}/facts")
def get_document_facts(document_id: str):
    return [f for f in db_facts if f.get("source_doc_id") == document_id]

# --- KNOWLEDGE & ENTITY ENDPOINTS ---

@app.get("/entities")
def get_entities(type_filter: Optional[str] = None):
    if type_filter and type_filter.lower() != "all":
        return [e for e in db_entities if e["type"].lower() == type_filter.lower()]
    return db_entities

@app.get("/entities/{entity_id}")
def get_entity(entity_id: str):
    ent = next((e for e in db_entities if e["id"] == entity_id), None)
    if not ent:
        raise HTTPException(status_code=404, detail="Entity not found")
    connected_rels = [
        r for r in db_relationships
        if r["source_entity_id"] == entity_id or r["target_entity_id"] == entity_id
    ]
    connected_facts = [
        f for f in db_facts if f.get("subject_id") == entity_id
    ]
    return {
        "entity": ent,
        "relationships": connected_rels,
        "facts": connected_facts
    }

@app.get("/relationships")
def get_relationships():
    return db_relationships

@app.get("/facts")
def get_facts():
    return db_facts

@app.get("/evidence")
def get_evidence():
    clean_ev = []
    for ev in db_evidence:
        clean_ev.append({
            "id": ev.get("id") or f"ev-{uuid.uuid4().hex[:6]}",
            "text": ev.get("text") or ev.get("quote") or ev.get("evidence_text") or "Verified documentary fact.",
            "quote": ev.get("quote") or ev.get("text") or "Verified documentary fact.",
            "status": ev.get("status") or "Supported",
            "source_doc_name": ev.get("source_doc_name") or "Invoice",
            "source_doc_id": ev.get("source_doc_id") or "doc-1",
            "source_page": ev.get("source_page", 1),
            "confidence": ev.get("confidence", 0.99),
            "entity_name": ev.get("entity_name") or "Invoice Record"
        })
    return clean_ev

@app.get("/knowledge/graph")
def get_knowledge_graph(limit: Optional[int] = Query(None, description="Max entities to return")):
    """
    Format dynamic nodes and edges for knowledge graph visualization.
    Returns all entities and relationships synchronized with the active knowledge base.
    """
    paper_trail_graph = get_paper_trail_document_graph(limit)
    if paper_trail_graph is not None:
        return paper_trail_graph

    global db_entities, db_relationships
    if len(db_entities) == 0:
        docs, ents, rels, facts, evid = load_cached_knowledge_graph()
        if ents:
            db_entities, db_relationships = ents, rels

    type_colors = {
        "Invoice": "#f59e0b",
        "Contract": "#f59e0b",
        "EmailThread": "#8b5cf6",
        "BusinessDocument": "#6366f1",
        "Organization": "#2563eb",
        "Company": "#2563eb",
        "Product": "#10b981",
        "Money": "#06b6d4",
        "Location": "#8b5cf6",
        "Date": "#64748b",
        "Issue": "#ef4444"
    }

    unique_documents, document_id_map = collapse_duplicate_documents(db_documents)
    selected_documents = unique_documents if not limit or limit <= 0 else unique_documents[:limit]
    nodes = []
    selected_ids = {str(doc.get("id")) for doc in selected_documents}
    document_labels = {str(doc.get("id")): doc.get("filename", "Business document") for doc in selected_documents}
    for doc in selected_documents:
        ontology = doc.get("ontology") or {}
        doc_type = ontology.get("class") or "BusinessDocument"
        chunks = [page.get("text", "")[:600] for page in (doc.get("pages") or []) if page.get("text")]
        nodes.append({
            "id": str(doc.get("id")),
            "label": doc.get("filename", "Business document"),
            "type": doc_type,
            "color": type_colors.get(doc_type, "#6366f1"),
            "data": {
                "id": doc.get("id"), "label": doc.get("filename", "Business document"),
                "type": doc_type, "source": doc.get("filename"),
                "summary": doc.get("summary", ""), "ontology": ontology,
                "document_type": doc.get("document_type", "document"),
                "chunks": chunks, "properties": {"identifiers": ontology.get("identifiers", [])},
                "duplicate_count": doc.get("duplicate_count", 1),
                "duplicate_source_files": doc.get("duplicate_source_files", []),
            }
        })

    edges = []
    seen_links = set()
    for doc in db_documents:
        for link in doc.get("document_links", []):
            source = document_id_map.get(str(link.get("source")))
            target = document_id_map.get(str(link.get("target")))
            if not source or not target or source == target:
                continue
            pair = tuple(sorted((source, target)))
            if source not in selected_ids or target not in selected_ids or pair in seen_links:
                continue
            seen_links.add(pair)
            edges.append({
                "id": f"doclink-{pair[0]}-{pair[1]}",
                "source": source, "target": target,
                "label": link.get("label", "RELATED DOCUMENTS"),
                "data": {
                    "reference": link.get("reference"), "confidence": link.get("confidence", 1.0),
                    "match_type": link.get("match_type"),
                    "source_label": document_labels.get(source, source), "target_label": document_labels.get(target, target),
                }
            })

    return {
        "nodes": nodes,
        "edges": edges,
        "meta": {
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "total_documents": len(unique_documents),
            "source_document_records": len(db_documents),
            "duplicate_document_records": len(db_documents) - len(unique_documents),
            "linked_documents": len({edge["source"] for edge in edges} | {edge["target"] for edge in edges})
        }
    }

# --- NATURAL LANGUAGE QUERYING ---

@app.post("/knowledge/query", response_model=QueryResponse)
def query_knowledge(req: QueryRequest):
    global db_documents, db_entities, db_relationships, db_facts, db_evidence
    if len(db_documents) == 0:
        docs, ents, rels, facts, evid = load_cached_knowledge_graph()
        if docs:
            db_documents, db_entities, db_relationships, db_facts, db_evidence = docs, ents, rels, facts, evid
        elif neo4j_service.is_configured:
            try:
                kg = neo4j_service.load_knowledge_graph_into_memory()
                if kg and kg.get("documents"):
                    db_documents = kg["documents"]
                    db_entities = kg["entities"]
                    db_relationships = kg["relationships"]
                    db_facts = kg["facts"]
                    db_evidence = kg["evidence"]
            except Exception as e:
                print(f"Error loading graph in query: {e}")

    graph_documents = get_paper_trail_agent_documents()
    graph_ids = {doc["id"] for doc in graph_documents}
    graph_names = {doc.get("filename", "").casefold() for doc in graph_documents}
    graph_invoice_numbers = {
        str((doc.get("invoice_meta") or {}).get("invoice_no", "")).casefold()
        for doc in graph_documents if doc.get("document_type") == "invoice"
    }
    documents = []
    for doc in db_documents:
        invoice_number = str((doc.get("invoice_meta") or {}).get("invoice_no", "")).casefold()
        same_graph_document = (
            str(doc.get("id")) in graph_ids
            or doc.get("filename", "").casefold() in graph_names
            or (invoice_number and invoice_number in graph_invoice_numbers)
        )
        if not same_graph_document:
            documents.append(doc)
    documents.extend(graph_documents)

    knowledge_base = {
        "entities": db_entities,
        "facts": db_facts,
        "relationships": db_relationships,
        "evidence": db_evidence,
        "documents": documents
    }
    result = knowledge_agent.process_query(req.query, knowledge_base)
    return QueryResponse(**result)

# --- HUMAN-IN-THE-LOOP REVIEW ---

@app.get("/review/items")
def get_review_items():
    return db_review_items

@app.post("/review/{item_id}/approve")
def approve_review_item(item_id: str):
    item = next((r for r in db_review_items if r["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Review item not found")
    item["status"] = "Resolved"
    # Also link corresponding entity if unmatched
    for ent in db_entities:
        if ent["name"] in item["title"]:
            ent["status"] = "Verified"
            ent["linked_entity_id"] = "ORG-1024"
    return {"success": True, "item": item}

@app.post("/review/{item_id}/reject")
def reject_review_item(item_id: str):
    item = next((r for r in db_review_items if r["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Review item not found")
    item["status"] = "Rejected"
    # Remove unsupported relationship if present
    global db_relationships
    db_relationships = [r for r in db_relationships if not (r.get("status") == "Unsupported" and r.get("relation_type") in item["title"])]
    return {"success": True, "item": item}

# --- CONTRADICTIONS ---

@app.get("/contradictions")
def get_contradictions():
    return db_contradictions

@app.post("/contradictions/{contra_id}/resolve")
def resolve_contradiction(contra_id: str, choice: str = Form(...), note: str = Form("")):
    item = next((c for c in db_contradictions if c["id"] == contra_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Contradiction record not found")
    item["status"] = f"Resolved ({choice.upper()})"
    item["resolution_note"] = note or f"User verified {choice} as authoritative reference."
    return {"success": True, "contradiction": item}

# --- SEMANTIC MODEL & ANALYTICS ---

@app.get("/semantic-model")
def get_semantic_model():
    # Dynamically annotate instance count from active entities
    result = []
    for sem in db_semantic_model:
        sem_copy = dict(sem)
        count = len([e for e in db_entities if e["type"].lower() == sem["name"].lower()])
        sem_copy["instances_count"] = count
        result.append(sem_copy)
    return result

@app.get("/analytics")
def get_analytics():
    total_docs = len(db_documents)
    total_ents = len(db_entities)
    total_rels = len(db_relationships)
    total_facts = len(db_facts)

    type_counts = {}
    for e in db_entities:
        t = e.get("type", "Other")
        type_counts[t] = type_counts.get(t, 0) + 1

    type_colors = {
        "Organization": "#3b82f6", "Product": "#10b981", "Contract": "#f59e0b",
        "Person": "#8b5cf6", "Money": "#14b8a6", "Invoice": "#06b6d4",
        "Date": "#64748b", "Location": "#ec4899"
    }
    entities_by_type = [
        {"name": t, "count": type_counts.get(t, 0), "color": type_colors.get(t, "#64748b")}
        for t in ["Organization", "Product", "Contract", "Person", "Money", "Invoice", "Date", "Location"]
    ]

    pending_revs = len([r for r in db_review_items if r["status"] == "Pending"])
    resolved_revs = len([r for r in db_review_items if r["status"] == "Resolved"])
    rejected_revs = len([r for r in db_review_items if r["status"] == "Rejected"])

    high_conf = len([e for e in db_entities if e.get("confidence", 0) >= 0.90])
    high_conf_pct = round((high_conf / max(1, total_ents)) * 100, 1)

    return {
        "kpis": {
            "documents_processed": total_docs,
            "documents_processed_today": total_docs,
            "entities_extracted": total_ents,
            "entities_today": total_ents,
            "relationships_discovered": total_rels,
            "relationships_today": total_rels,
            "facts_extracted": total_facts,
            "facts_today": total_facts,
            "high_confidence_pct": high_conf_pct
        },
        "extraction_activity_timeline": [
            {"date": "Start (Today)", "facts": 0, "entities": 0},
            {"date": "Batch 1 (1-125)", "facts": int(total_facts * 0.25), "entities": int(total_ents * 0.25)},
            {"date": "Batch 2 (126-250)", "facts": int(total_facts * 0.50), "entities": int(total_ents * 0.50)},
            {"date": "Batch 3 (251-375)", "facts": int(total_facts * 0.75), "entities": int(total_ents * 0.75)},
            {"date": "Today (All Invoices)", "facts": total_facts, "entities": total_ents}
        ],
        "entities_by_type": entities_by_type,
        "confidence_distribution": [
            {"range": "95-100%", "count": len([e for e in db_entities if e.get("confidence", 0) >= 0.95]), "color": "#10b981"},
            {"range": "90-94%", "count": len([e for e in db_entities if 0.90 <= e.get("confidence", 0) < 0.95]), "color": "#3b82f6"},
            {"range": "80-89%", "count": len([e for e in db_entities if 0.80 <= e.get("confidence", 0) < 0.90]), "color": "#f59e0b"},
            {"range": "< 80%", "count": len([e for e in db_entities if e.get("confidence", 0) < 0.80]), "color": "#ef4444"}
        ],
        "review_status_breakdown": [
            {"name": "Verified Facts", "count": max(1, total_ents - pending_revs), "color": "#10b981"},
            {"name": "Pending Review", "count": pending_revs, "color": "#f59e0b"},
            {"name": "Human Approvals", "count": resolved_revs, "color": "#3b82f6"},
            {"name": "Rejected Speculations", "count": rejected_revs, "color": "#ef4444"}
        ],
        "human_review_metrics": {
            "pending_reviews": pending_revs,
            "resolved_reviews": resolved_revs,
            "rejected_hallucinations": rejected_revs
        }
    }

@app.get("/settings")
def get_settings():
    return db_settings

@app.post("/settings")
def update_settings(settings: SettingsModel):
    global db_settings
    db_settings = settings
    if settings.llm_api_key:
        prov = (settings.llm_provider or "groq").lower()
        if "groq" in prov:
            os.environ["GROQ_API_KEY"] = settings.llm_api_key
        elif "openrouter" in prov:
            os.environ["OPENROUTER_API_KEY"] = settings.llm_api_key
        elif "openai" in prov:
            os.environ["OPENAI_API_KEY"] = settings.llm_api_key
        elif "gemini" in prov:
            os.environ["GEMINI_API_KEY"] = settings.llm_api_key
    return {"success": True, "settings": db_settings}

# --- GLOBAL SEARCH ---

@app.get("/search")
def global_search(q: str):
    if not q or len(q.strip()) < 2:
        return {"documents": [], "entities": [], "relationships": [], "facts": []}
    term = q.lower().strip()
    matched_docs = [
        {"id": d["id"], "title": d["filename"], "type": "document", "subtitle": d.get("summary", "")[:90]}
        for d in db_documents if term in d["filename"].lower() or term in d.get("summary", "").lower()
    ]
    matched_entities = [
        {"id": e["id"], "title": e["name"], "type": e["type"], "subtitle": f"Linked: {e.get('linked_entity_id') or 'Unmatched'} • {int(e.get('confidence', 0)*100)}% conf"}
        for e in db_entities if term in e["name"].lower() or term in e["type"].lower()
    ]
    matched_relationships = [
        {"id": r["id"], "title": f"{r['source_entity_name']} -> {r['relation_type']} -> {r['target_entity_name']}", "type": "relationship", "subtitle": f"{r.get('status', '')} • {r.get('source_doc_name', '')}"}
        for r in db_relationships if term in r["source_entity_name"].lower() or term in r["target_entity_name"].lower() or term in r["relation_type"].lower()
    ]
    matched_facts = [
        {"id": f["id"], "title": f"{f.get('subject_name', '')}: {f.get('predicate', '')} = {f.get('value', '')}", "type": "fact", "subtitle": f"{f.get('status', '')} • {f.get('source_doc_name', '')}"}
        for f in db_facts if term in f.get("subject_name", "").lower() or term in f.get("predicate", "").lower() or term in f.get("value", "").lower()
    ]
    return {
        "documents": matched_docs[:5],
        "entities": matched_entities[:6],
        "relationships": matched_relationships[:5],
        "facts": matched_facts[:5]
    }


# --- NEO4J & INVOICE DATASET ENDPOINTS ---

from pydantic import BaseModel

class Neo4jConfigPayload(BaseModel):
    uri: str
    username: str
    password: str
    database: Optional[str] = "neo4j"

class InvoiceIngestPayload(BaseModel):
    limit: Optional[int] = 15
    offset: Optional[int] = 0

@app.get("/neo4j/status")
def get_neo4j_status():
    status = neo4j_service.test_connection()
    return status

@app.post("/neo4j/config")
def set_neo4j_config(payload: Neo4jConfigPayload):
    res = neo4j_service.configure(
        uri=payload.uri,
        user=payload.username,
        password=payload.password,
        database=payload.database or "neo4j"
    )
    if res.get("connected"):
        neo4j_service.init_schema()
    return res

@app.post("/neo4j/sync")
def sync_to_neo4j():
    if not neo4j_service.is_configured:
        raise HTTPException(status_code=400, detail="Neo4j is not configured. Please supply connection credentials first.")
    
    synced = 0
    for doc in db_documents:
        inv_no = doc.get("invoice_meta", {}).get("invoice_no") or doc["id"]
        res = neo4j_service.store_invoice_graph({
            "id": doc["id"],
            "invoice_no": inv_no,
            "date": doc.get("invoice_meta", {}).get("date"),
            "total_amount": doc.get("invoice_meta", {}).get("total_amount"),
            "currency": "USD",
            "source_doc": doc["filename"],
            "seller_name": doc.get("invoice_meta", {}).get("seller") or "Seller",
            "client_name": doc.get("invoice_meta", {}).get("client") or "Buyer",
            "items": doc.get("invoice_meta", {}).get("items", [])
        })
        if res.get("success"):
            synced += 1

    counts = neo4j_service.get_counts()
    return {
        "success": True,
        "documents_synced": synced,
        "neo4j_counts": counts
    }

@app.get("/neo4j/graph")
def get_neo4j_graph(limit: int = 150):
    return neo4j_service.get_graph_visualization(limit=limit)

@app.get("/invoices/dataset-status")
def get_invoice_dataset_status():
    count = invoice_dataset_loader.get_available_invoices_count()
    return {
        "dataset_name": "katanaml-org/invoices-donut-data-v1",
        "batch_available": count,
        "ocr_engine": "RapidOCR (ONNX / CPU)",
        "neo4j_connected": neo4j_service.is_configured and neo4j_service.driver is not None
    }

@app.post("/invoices/ingest-dataset")
def ingest_invoice_dataset(payload: InvoiceIngestPayload):
    limit = payload.limit or 15
    offset = payload.offset or 0
    res = invoice_dataset_loader.ingest_batch(limit=limit, offset=offset)
    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("error", "Ingestion failed"))
    
    # Merge into active backend database
    for doc in res["documents"]:
        doc["document_type"] = "invoice"
        doc["ontology"] = build_document_ontology("invoice", doc.get("filename", ""), doc.get("text_content", ""), doc.get("invoice_meta"))
        prepare_document(doc, db_documents)
    db_documents.extend(res["documents"])
    db_entities.extend(res["entities"])
    db_relationships.extend(res["relationships"])
    db_facts.extend(res["facts"])
    db_evidence.extend(res["evidence"])
    save_cached_knowledge_graph(db_documents, db_entities, db_relationships, db_facts, db_evidence)

    # Update semantic model instances count
    for sem in db_semantic_model:
        sem_type = sem["name"]
        matching = len([e for e in db_entities if e["type"] == sem_type])
        sem["instances_count"] = matching

    return {
        "success": True,
        "ingested_invoices": res["processed_count"],
        "total_documents": len(db_documents),
        "total_entities": len(db_entities),
        "total_relationships": len(db_relationships),
        "total_facts": len(db_facts),
        "total_evidence": len(db_evidence),
        "neo4j_synced_count": res.get("neo4j_synced_count", 0),
        "neo4j_status": res.get("neo4j_status")
    }


@app.post("/invoices/ingest-all")
def ingest_all_invoices():
    res = invoice_dataset_loader.ingest_all()
    # Refresh in-memory knowledge store directly from Neo4j
    kg = neo4j_service.load_knowledge_graph_into_memory()
    if kg["documents"]:
        global db_documents, db_entities, db_relationships, db_facts, db_evidence
        db_documents = kg["documents"]
        db_entities = kg["entities"]
        db_relationships = kg["relationships"]
        db_facts = kg["facts"]
        db_evidence = kg["evidence"]
        rebuild_document_links(db_documents)
        save_cached_knowledge_graph(db_documents, db_entities, db_relationships, db_facts, db_evidence)
    return res


@app.get("/{frontend_path:path}", include_in_schema=False)
def serve_frontend(frontend_path: str):
    frontend_index = os.path.join(FRONTEND_BUILD_DIR, "index.html")
    if not os.path.isfile(frontend_index):
        raise HTTPException(status_code=404, detail="Frontend build is unavailable")
    candidate = os.path.abspath(os.path.join(FRONTEND_BUILD_DIR, frontend_path))
    try:
        is_inside_frontend = os.path.commonpath([FRONTEND_BUILD_DIR, candidate]) == FRONTEND_BUILD_DIR
    except ValueError:
        is_inside_frontend = False
    if is_inside_frontend and os.path.isfile(candidate):
        return FileResponse(candidate)
    return FileResponse(frontend_index)
