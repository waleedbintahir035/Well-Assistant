"""Request embeddings from a local Ollama embedding model."""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .settings import EMBEDDING_MODEL, OLLAMA_URL


class EmbeddingError(RuntimeError):
    """Explain an embedding failure without exposing document text."""


def check_embedding_model(model=EMBEDDING_MODEL, timeout=8):
    """Fail early if Ollama or the configured local embedding model is unavailable."""
    request = Request(f"{OLLAMA_URL}/api/tags")
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except (OSError, TimeoutError, json.JSONDecodeError) as error:
        raise EmbeddingError(
            f"Cannot reach Ollama at {OLLAMA_URL}. Start Ollama, then retry indexing."
        ) from error

    models = payload.get("models", []) if isinstance(payload, dict) else []
    available = {
        str(item.get("name", "")).split(":", 1)[0]
        for item in models if isinstance(item, dict)
    }
    if model.split(":", 1)[0] not in available:
        raise EmbeddingError(
            f"Embedding model '{model}' is not installed. Run 'ollama pull {model}', then retry indexing."
        )


def embed_texts(texts, model=EMBEDDING_MODEL, timeout=180):
    """Return one local Ollama embedding vector for each input text."""
    if not texts:
        return []
    request = Request(
        f"{OLLAMA_URL}/api/embed",
        # keep_alive: Ollama otherwise unloads the model after 5 idle minutes and the next
        # question waits for it to load again.
        data=json.dumps({"model": model, "input": texts, "truncate": False, "keep_alive": "60m"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise EmbeddingError(f"Ollama embedding request failed ({error.code}): {details}") from error
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise EmbeddingError(
            f"Could not reach the local Ollama embedding model '{model}'. "
            f"Pull it with 'ollama pull {model}' and try again."
        ) from error
    vectors = payload.get("embeddings") if isinstance(payload, dict) else None
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise EmbeddingError("Ollama returned an invalid number of embeddings.")
    if any(not isinstance(vector, list) or not vector for vector in vectors):
        raise EmbeddingError("Ollama returned an empty or invalid embedding vector.")
    return vectors
