"""Thread-safe Python -> JS event queue."""
import collections
import threading

MAX_QUEUED = 5000


class EventBus:
    def __init__(self):
        self._q = collections.deque()
        self._lock = threading.Lock()
        self._dropped = 0

    def emit(self, type: str, **data) -> None:
        with self._lock:
            self._q.append({"type": type, **data})
            while len(self._q) > MAX_QUEUED:
                self._q.popleft()
                self._dropped += 1

    def drain(self, max_items: int = 500) -> list:
        with self._lock:
            out = []
            if self._dropped:
                out.append({"type": "events.dropped", "n": self._dropped})
                self._dropped = 0
            while self._q and len(out) < max_items:
                out.append(self._q.popleft())
            return out
