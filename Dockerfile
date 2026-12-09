# Runs the web app plus a local Ollama (for embeddings) in one container. Built for Hugging Face Spaces (port 7860).
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends curl zstd tesseract-ocr nodejs npm ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL https://ollama.com/install.sh | sh

# Spaces runs the container as user 1000
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH WELL_HOME=/home/user/data PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=user . .
RUN chmod +x deploy/start.sh

EXPOSE 7860
CMD ["deploy/start.sh"]
