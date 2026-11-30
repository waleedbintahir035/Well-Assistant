"""Persist and query document chunks in a local Chroma collection."""

from pathlib import Path

from .errors import DocumentProcessingError
from .settings import CHROMA_DIR

COLLECTION_NAME = "well_report_knowledge"
_CLIENTS = {}


def get_collection(path=CHROMA_DIR):
    """Open the persistent local Chroma collection, creating it when necessary."""
    try:
        import chromadb
    except ImportError as error:
        raise DocumentProcessingError("Install chromadb to enable document search.") from error
    path = Path(path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    key = str(path)
    client = _CLIENTS.get(key)
    if client is None:
        client = chromadb.PersistentClient(path=key)
        _CLIENTS[key] = client
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=None,
        metadata={"hnsw:space": "cosine"},
    )


def close_client(path=CHROMA_DIR):
    """Close a cached local Chroma client, mainly for clean shutdown and tests."""
    client = _CLIENTS.pop(str(Path(path).resolve()), None)
    if client is not None:
        client.close()


def upsert_chunks(chunks, embeddings, path=CHROMA_DIR):
    """Insert or replace chunks and metadata using caller-generated embeddings."""
    if len(chunks) != len(embeddings):
        raise ValueError("Each document chunk must have exactly one embedding.")
    if not chunks:
        return 0
    collection = get_collection(path)
    collection.upsert(
        ids=[chunk["id"] for chunk in chunks],
        documents=[chunk["text"] for chunk in chunks],
        metadatas=[chunk["metadata"] for chunk in chunks],
        embeddings=embeddings,
    )
    return len(chunks)


def query_chunks(query_embedding, count=5, path=CHROMA_DIR, where=None):
    """Return the closest chunks and their metadata from the persistent collection."""
    collection = get_collection(path)
    if collection.count() == 0:
        return []
    query_options = {"query_embeddings": [query_embedding], "n_results": count}
    if where:
        query_options["where"] = where
    result = collection.query(**query_options)
    documents = (result.get("documents") or [[]])[0]
    metadata = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    return [
        {"text": text, "metadata": meta, "distance": distance}
        for text, meta, distance in zip(documents, metadata, distances)
    ]


def delete_source(source_path, path=CHROMA_DIR):
    """Delete the indexed chunks associated with one changed source path."""
    collection = get_collection(path)
    if collection.count():
        collection.delete(where={"source_path": str(source_path)})
