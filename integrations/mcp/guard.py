"""Rate limit and failure cooldown for anything that sends to an outside service."""

import collections
import threading
import time


class SendGuard:
    def __init__(self, max_messages=6, window_seconds=600, cooldown_seconds=60):
        self.max_messages = max_messages
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds
        self._sent_at = collections.deque()
        self._cooldown_until = 0.0
        self._lock = threading.Lock()

    def allowed(self):
        """False while cooling down after a failure or when the window is full."""
        with self._lock:
            now = time.time()
            if now < self._cooldown_until:
                return False
            while self._sent_at and now - self._sent_at[0] > self.window_seconds:
                self._sent_at.popleft()
            return len(self._sent_at) < self.max_messages

    def succeeded(self):
        with self._lock:
            self._sent_at.append(time.time())

    def failed(self):
        with self._lock:
            self._cooldown_until = time.time() + self.cooldown_seconds

    def reset(self):
        with self._lock:
            self._sent_at.clear()
            self._cooldown_until = 0.0
