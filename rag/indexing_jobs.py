"""Run report indexing in the background and expose process-local progress."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import logging
from pathlib import Path
from threading import Lock
from uuid import uuid4

from .indexer import ingest_document


log = logging.getLogger("llama_chat.rag")
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="report-index")
_jobs = {}
_lock = Lock()


def start_indexing_job(source_path):
    """Queue indexing and return its ID immediately for UI polling."""
    job_id = str(uuid4())
    job = {
        "job_id": job_id,
        "source_document": Path(source_path).name,
        "status": "queued",
        "percent": 0,
        "stage": "Queued",
        "detail": "Waiting for the index worker",
    }
    with _lock:
        _jobs[job_id] = job
    _executor.submit(_run_job, job_id, str(source_path))
    return deepcopy(job)


def get_indexing_job(job_id):
    """Return a copy of an indexing job's current progress or None."""
    with _lock:
        job = _jobs.get(job_id)
        return deepcopy(job) if job else None


def _update(job_id, **changes):
    """Atomically update one job for concurrent API polling."""
    with _lock:
        if job_id in _jobs:
            _jobs[job_id].update(changes)


def _run_job(job_id, source_path):
    """Run the indexer and retain a terminal success or failure status."""
    _update(job_id, status="running", stage="Starting", detail="Preparing report")

    def publish(percent, stage, detail=None):
        _update(job_id, percent=int(percent), stage=stage, detail=detail or "")

    try:
        result = ingest_document(source_path, progress_callback=publish)
        _update(
            job_id,
            status="completed",
            percent=100,
            stage="Complete",
            detail=f"Indexed {result.get('chunks_added', 0)} text chunks.",
            result=result,
        )
    except Exception as error:
        log.exception("Background indexing failed for %s", source_path)
        _update(
            job_id,
            status="failed",
            stage="Failed",
            detail=str(error),
            error=str(error),
        )
