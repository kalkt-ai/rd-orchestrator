"""Очередь задач проверки: последовательный воркер, прогресс, результаты в памяти.

Задача — функция `fn(progress) -> dict`, где progress(stage: str, pct: int).
Состояния: queued -> running -> done | error. Результаты живут в памяти процесса
(без записи на диск), хранятся последние `max_jobs` штук.
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional


class JobQueue:
    def __init__(self, max_jobs: int = 50) -> None:
        self._jobs: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._lock = threading.Lock()
        self._q: "queue.Queue[tuple[str, Callable]]" = queue.Queue()
        self._max = max_jobs
        self._worker = threading.Thread(target=self._run, daemon=True, name="rd-job-worker")
        self._worker.start()

    # --- API ------------------------------------------------------------------

    def submit(self, fn: Callable[[Callable[[str, int], None]], Dict[str, Any]],
               meta: Optional[Dict[str, Any]] = None) -> str:
        job_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._jobs[job_id] = {
                "id": job_id,
                "state": "queued",
                "stage": "В очереди",
                "progress": 0,
                "result": None,
                "error": None,
                "created": time.time(),
                "started": None,
                "finished": None,
                "meta": meta or {},
            }
            self._evict()
        self._q.put((job_id, fn))
        return job_id

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            queued = sum(1 for j in self._jobs.values() if j["state"] == "queued")
            running = sum(1 for j in self._jobs.values() if j["state"] == "running")
            return {"jobs": len(self._jobs), "queued": queued, "running": running}

    # --- внутреннее -----------------------------------------------------------

    def _evict(self) -> None:
        while len(self._jobs) > self._max:
            self._jobs.popitem(last=False)

    def _update(self, job_id: str, **kw: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.update(kw)

    def _run(self) -> None:
        while True:
            job_id, fn = self._q.get()
            self._update(job_id, state="running", stage="Запуск", progress=1, started=time.time())

            def progress(stage: str, pct: int) -> None:
                self._update(job_id, stage=stage, progress=max(1, min(99, int(pct))))

            try:
                result = fn(progress)
                self._update(job_id, state="done", stage="Готово", progress=100,
                             result=result, finished=time.time())
            except Exception as exc:  # noqa: BLE001
                self._update(job_id, state="error", stage="Ошибка", error=str(exc),
                             finished=time.time())
            finally:
                self._q.task_done()
