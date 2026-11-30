"""LangChain retrieval built from the same data your hand-written pipeline uses.

This is the LangChain equivalent of rag/knowledge_search.py's search_knowledge().
It reuses the SAME already-indexed ChromaDB collection and the SAME parsed-
document cache on disk — nothing here re-indexes anything, so it works
immediately on whatever you've already uploaded through the normal app.

What this file demonstrates, piece by piece:
  - OllamaEmbeddings      -> replaces rag/embeddings.py's embed_texts()
  - Chroma (langchain)    -> replaces rag/vector_store.py's raw chromadb calls
  - BM25Retriever         -> replaces _rank_cached_blocks()'s hand-rolled
                             term-overlap scoring in knowledge_search.py with
                             a real BM25 inverted index (this part is a
                             genuine improvement, not just a rename)
  - EnsembleRetriever     -> replaces the manual "vector results + lexical
                             results, concatenated" step
  - the rerank_documents() lambda at the bottom -> still calls YOUR existing
                             rag/reranker.py model directly. LangChain has no
                             built-in replacement for your dedup-before-rerank
                             fix or your heading/echo filters, so those are
                             simply not present here. This retriever is a
                             fair comparison for raw retrieval quality, not a
                             drop-in replacement for search_knowledge()'s
                             full correctness behavior.
"""

import logging

from langchain_chroma import Chroma
from langchain_community.retrievers import BM25Retriever
from langchain_core.documents import Document
from langchain_core.runnables import RunnableLambda
#  As of langchain 1.5.x, EnsembleRetriever lives in the langchain_classic
# compatibility package (installed as a langchain dependency), not in
# langchain.retrievers - another casualty of the same 1.0 reorganization
# that removed AgentExecutor from langchain.agents (see agent.py).
from langchain_classic.retrievers import EnsembleRetriever
from langchain_ollama import OllamaEmbeddings

from rag.document_cache import load_parsed_document
from rag.reranker import rerank
from rag.settings import CHROMA_DIR, EMBEDDING_MODEL, OLLAMA_URL
from rag.structured_store import list_documents
from rag.vector_store import COLLECTION_NAME

log = logging.getLogger("llama_chat.langchain_variant")


def _load_all_blocks_as_documents():
    """Turn every indexed document's cached blocks into LangChain Documents.

    This is the same source data _rank_cached_blocks() in knowledge_search.py
    scans by hand. BM25Retriever builds its own inverted index from these at
    construction time, so unlike the hand-rolled version this does NOT
    re-scan every block on every question — only once, when the retriever
    is built.
    """
    documents = []
    for item in list_documents():
        parsed = load_parsed_document(
            item["sha256"], source_name=item["source_name"], source_path=item["source_path"]
        )
        if parsed is None:
            continue
        for block in parsed.blocks:
            text = (block.text or "").strip()
            if not text:
                continue
            documents.append(Document(
                page_content=text,
                metadata={
                    "source_document": block.source_name,
                    "page_number": block.page_number,
                    "section": block.section or "Unclassified",
                },
            ))
    return documents


def build_retriever(source_document=None, k=8):
    """Build a LangChain ensemble retriever (vector + BM25) over indexed reports.

    source_document: optional filename to scope both retrievers to one
    report, the same way knowledge_search.py's `where` filter does.
    """
    embeddings = OllamaEmbeddings(model=EMBEDDING_MODEL, base_url=OLLAMA_URL)
    # Points at the exact same on-disk Chroma collection the rest of the app
    # already writes to (rag/vector_store.py). No separate vector store, no
    # re-embedding.
    vector_store = Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=str(CHROMA_DIR),
    )
    search_kwargs = {"k": k}
    if source_document:
        search_kwargs["filter"] = {"source_document": source_document}
    vector_retriever = vector_store.as_retriever(search_kwargs=search_kwargs)

    all_blocks = _load_all_blocks_as_documents()
    if source_document:
        all_blocks = [
            doc for doc in all_blocks
            if doc.metadata.get("source_document") == source_document
        ]
    if not all_blocks:
        # No cached text blocks yet (e.g. nothing indexed) - fall back to
        # vector search alone rather than erroring.
        return vector_retriever
    bm25_retriever = BM25Retriever.from_documents(all_blocks)
    bm25_retriever.k = k

    return EnsembleRetriever(
        retrievers=[vector_retriever, bm25_retriever],
        weights=[0.5, 0.5],
    )


def rerank_documents(query, documents, top_k=4):
    """Re-rank LangChain Documents with your existing cross-encoder model.

    Converts to/from the plain dicts rag/reranker.py expects, so this is
    calling the same already-tuned model your production app uses - not a
    reimplementation.
    """
    candidates = [{"text": doc.page_content, "_doc": doc} for doc in documents]
    ranked = rerank(query, candidates, top_k=top_k)
    return [item["_doc"] for item in ranked]


def retrieve_and_rerank(query, source_document=None, k=8, top_k=4):
    """One-call convenience: ensemble retrieve, then rerank to the best few."""
    retriever = build_retriever(source_document=source_document, k=k)
    documents = retriever.invoke(query)
    return rerank_documents(query, documents, top_k=top_k)


# LCEL-style composition, shown for reference only (not called elsewhere):
# this is the idiomatic LangChain way to chain "retrieve" into "rerank" as
# one pipe instead of two plain Python calls. RunnableLambda just wraps an
# ordinary function so it can sit in a `|` pipeline; the query still has to
# be threaded through explicitly since the retriever's output (a list of
# Documents) no longer carries it.
def build_retrieve_and_rerank_chain(query, source_document=None, k=8, top_k=4):
    retriever = build_retriever(source_document=source_document, k=k)
    chain = retriever | RunnableLambda(lambda documents: rerank_documents(query, documents, top_k=top_k))
    return chain.invoke(query)
