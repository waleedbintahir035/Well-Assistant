#!/bin/sh
# Start Ollama, fetch the embedding model if it is missing, then start the web app.
ollama serve > /tmp/ollama.log 2>&1 &
for i in $(seq 1 30); do curl -s http://127.0.0.1:11434 >/dev/null && break; sleep 1; done
ollama pull "${OLLAMA_EMBEDDING_MODEL:-nomic-embed-text}" || echo "Could not pull the embedding model; indexing will fail until it is available."
exec python -m uvicorn server:app --host 0.0.0.0 --port 7860 --proxy-headers --forwarded-allow-ips=*
