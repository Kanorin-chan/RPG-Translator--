"""One background job at a time, app-wide, with a stop flag and bus events."""
import threading
import uuid
from typing import Callable

from rpgt.runlog import RunLog
from rpgt.web.events import EventBus

SHUTDOWN_S = 30.0   # how long closing the app waits for the job to stop


class Busy(Exception):
    pass


class Job:
    def __init__(self, id: str, kind: str, bus: EventBus, runlog: RunLog | None = None):
        self.id = id
        self.kind = kind
        self.stop_flag = threading.Event()
        self._bus = bus
        self._runlog = runlog

    def emit(self, type: str, **data) -> None:
        self._bus.emit(type, job=self.id, **data)

    def log(self, text: str, level: str = "normal") -> None:
        self.emit("job.log", text=text, level=level)
        if self._runlog is not None:
            self._runlog.write(text, level)


class JobRunner:
    def __init__(self, bus: EventBus):
        self._bus = bus
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._label = ""
        self._thread: threading.Thread | None = None

    def start(self, kind: str, fn: Callable[[Job], "dict | None"], label: str = "",
              runlog: "RunLog | None" = None) -> str:
        with self._lock:
            if self._job is not None:
                raise Busy(f"job '{self._job.kind}' is already running")
            job = Job(uuid.uuid4().hex[:8], kind, self._bus, runlog)
            self._job, self._label = job, label
            t = threading.Thread(target=self._run, args=(job, fn, label), daemon=True)
            self._thread = t
        job.emit("job.started", kind=kind, label=label)
        t.start()
        return job.id

    def _run(self, job: Job, fn, label: str) -> None:
        event = ("job.error", {"message": "the job ended without a result"})
        try:
            result = fn(job)
            event = ("job.done", {"result": result})
        except BaseException as e:  # noqa: BLE001 - surface any failure; the slot must free
            data = {"message": str(e) or type(e).__name__}
            if getattr(e, "code", ""):   # ApiError(code=...): the UI offers a follow-up
                data["code"] = e.code
            event = ("job.error", data)
            try:
                job.log("ERROR: " + data["message"], "less")
            except Exception:  # noqa: BLE001 - the error event still goes out
                pass
        finally:
            with self._lock:
                self._job = None
            job.emit(event[0], **event[1])

    def busy(self) -> "dict | None":
        with self._lock:
            j = self._job
            return None if j is None else {"id": j.id, "kind": j.kind, "label": self._label}

    def stop(self) -> None:
        with self._lock:
            if self._job is not None:
                self._job.stop_flag.set()

    def shutdown(self, timeout: float = SHUTDOWN_S) -> bool:
        """Stop the job and wait for it. False when it still runs after `timeout`."""
        self.stop()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout)
            return not t.is_alive()
        return True
