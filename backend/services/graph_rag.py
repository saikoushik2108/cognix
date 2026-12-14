"""Lightweight LangChain Graph RAG traversal over invoice document metadata."""

import hashlib
import json
import math
import re
import threading

_INDEX_LOCK = threading.Lock()
_INDEX_SIGNATURE = None
_GRAPH_RETRIEVER = None

GRAPH_EDGES = [
    ("invoice_ref", "invoice_ref"),
    ("purchase_order", "purchase_order"),
    ("agreement_id", "agreement_id"),
    ("case_id", "case_id"),
    ("supplier_key", "supplier_key"),
    ("item_keys", "item_keys"),
]


def _embedding(text, dimensions=384):
    """Deterministic local feature hashing; no remote embedding service or model download."""
    vector = [0.0] * dimensions
    words = re.findall(r"[a-z0-9]+", str(text).casefold())
    features = words + [f"{left}_{right}" for left, right in zip(words, words[1:])]
    for feature in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "little") % dimensions
        vector[index] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def _metadata_for(doc):
    graph_meta = doc.get("graph_metadata") or {}
    metadata = {"source_doc_id": str(doc.get("id") or doc.get("filename", ""))}
    for key in ("invoice_ref", "purchase_order", "agreement_id", "case_id", "supplier_key"):
        value = graph_meta.get(key)
        if value:
            metadata[key] = str(value)
    item_keys = [str(value) for value in graph_meta.get("item_keys", []) if value]
    if item_keys:
        metadata["item_keys"] = item_keys
    metadata["document_type"] = str(doc.get("document_type") or "document")
    return metadata


def retrieve_graph_neighbors(query, documents, root_ids, max_results=12):
    """Invoke LangChain GraphRetriever on local vectors and structured business edges."""
    global _INDEX_SIGNATURE, _GRAPH_RETRIEVER
    if not documents:
        return []
    try:
        from graph_retriever.strategies import Eager
        from langchain_core.documents import Document
        from langchain_core.embeddings import Embeddings
        from langchain_core.vectorstores import InMemoryVectorStore
        from langchain_graph_retriever import GraphRetriever
    except ImportError:
        return []

    signature = tuple(
        (
            str(doc.get("id") or doc.get("filename", "")),
            hashlib.sha256(str(doc.get("raw_text") or doc.get("text_content") or "").encode("utf-8")).digest(),
            hashlib.sha256(json.dumps(doc.get("graph_metadata") or {}, sort_keys=True).encode("utf-8")).digest(),
        )
        for doc in documents
    )
    with _INDEX_LOCK:
        if _INDEX_SIGNATURE != signature or _GRAPH_RETRIEVER is None:
            class LocalHashEmbeddings(Embeddings):
                def embed_documents(self, texts):
                    return [_embedding(text) for text in texts]

                def embed_query(self, text):
                    return _embedding(text)

            langchain_docs = []
            ids = []
            for doc in documents:
                doc_id = str(doc.get("id") or doc.get("filename", ""))
                if not doc_id:
                    continue
                content = str(doc.get("raw_text") or doc.get("text_content") or doc.get("summary") or "")
                langchain_docs.append(Document(
                    id=doc_id,
                    page_content=f"{doc.get('filename', '')}\n{doc.get('summary', '')}\n{content}",
                    metadata=_metadata_for(doc),
                ))
                ids.append(doc_id)
            store = InMemoryVectorStore(embedding=LocalHashEmbeddings())
            if langchain_docs:
                store.add_documents(langchain_docs, ids=ids)
            _GRAPH_RETRIEVER = GraphRetriever(
                store=store,
                edges=GRAPH_EDGES,
                strategy=Eager(k=max_results, start_k=3, max_depth=2),
            )
            _INDEX_SIGNATURE = signature
        retriever = _GRAPH_RETRIEVER

    try:
        return retriever.invoke(query, initial_roots=[str(root) for root in root_ids if root])
    except Exception:
        return []
