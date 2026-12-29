"""Long tasks run in the background; the interface polls them.

Collecting companies takes minutes, a letter 15-40 s, the advisor up to two
minutes. An HTTP request held open that long times out in proxies and gives
the student nothing to look at. So these endpoints answer at once with a job
id, the work runs in a thread, and GET /api/jobs/{id} returns its progress,
anything already worth showing (`partial`), then the result or the error.

Jobs live in memory and are forgotten an hour after they finish: they are
the plumbing of one session, not a record.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid

KEEP_SECONDS = 3600


class Jobs:
    def __init__(self):
        self._jobs: dict = {}
        self._lock = threading.Lock()

    def start(self, kind: str, work, *args, owner=None, **kwargs) -> dict:
        """`owner`: the account that started it -- only that account can read it."""
        job = {"id": uuid.uuid4().hex[:12], "kind": kind, "status": "running", "owner": owner,
               "progress": {}, "partial": None, "result": None, "error": None,
               "started": time.time(), "finished": None}

        def report(progress: dict | None = None, partial=None):
            if progress:
                job["progress"] = {**job["progress"], **progress}
            if partial is not None:
                job["partial"] = partial

        def run():
            try:
                job["result"] = work(report, *args, **kwargs)
                job["status"] = "done"
            except Exception as problem:                 # noqa: BLE001 - returned to the client
                logging.exception("job %s (%s) failed", job["id"], kind)
                # our own messages are written for the student; anything else keeps its type, for the report
                job["error"] = str(problem) if type(problem) in (ValueError, RuntimeError) and str(problem) else f"{type(problem).__name__}: {problem}"
                job["status"] = "error"
            finally:
                job["finished"] = time.time()

        with self._lock:
            self._forget_old()
            self._jobs[job["id"]] = job
        threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
        return self.view(job)

    def get(self, job_id: str, owner=None) -> dict | None:
        job = self._jobs.get(job_id)
        if not job or (job.get("owner") is not None and job["owner"] != owner):
            return None
        return self.view(job)

    @staticmethod
    def view(job: dict) -> dict:
        elapsed = (job["finished"] or time.time()) - job["started"]
        return {key: job[key] for key in ("id", "kind", "status", "progress", "partial",
                                          "result", "error")} | {"seconds": round(elapsed, 1)}

    def _forget_old(self):
        now = time.time()
        for job_id in [j for j, job in self._jobs.items()
                       if job["finished"] and now - job["finished"] > KEEP_SECONDS]:
            del self._jobs[job_id]


jobs = Jobs()
