"""One background thread that runs sends, so a slow or broken service never delays an answer."""

import logging
import queue
import threading
import time

log = logging.getLogger("llama_chat.integrations")


class BackgroundWorker:
    def __init__(self, handler, name="mcp-worker"):
        self._handler = handler
        self._name = name
        self._queue = queue.Queue()
        self._thread = None
        self._lock = threading.Lock()

    def submit(self, *job):
        """Queue a job; returns an Event set once the handler has finished with it."""
        done = threading.Event()
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                self._thread.start()
        self._queue.put((job, done))
        return done

    def _run(self):
        while True:
            job, done = self._queue.get()
            try:
                self._handler(*job)
            except Exception:
                log.exception("%s job failed", self._name)
            finally:
                done.set()
                self._queue.task_done()

    def drain(self, timeout=30):
        """Wait until every queued job has finished (so a short-lived process can exit without losing alerts)."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.1)
        return not self._queue.unfinished_tasks
