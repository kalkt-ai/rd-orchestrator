"""Очередь задач проверки: последовательный воркер, прогресс, события, результаты в памяти.

Задача — функция `fn(progress) -> dict`, где `progress(stage: str, pct: int)`.
У `progress` есть метод `progress.emit(event: dict | str, **fields)` — он
дописывает событие в `job["events"]` (для анимации конвейера агентов в GUI).
Состояния: queued -> running -> done | error. Результаты живут в памяти процесса
(без записи на диск), хранятся последние `max_jobs` штук.
"""

from __future__ import annotations

import copy
import queue
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional


class _Progress:
    """Вызываемый объект прогресса + метод emit для событий задачи."""

    def __init__(self, update: Callable[[str, int], None],
                 add_event: Callable[[Dict[str, Any]], None]) -> None:
        self._update = update
        self._add_event = add_event

    def __call__(self, stage: str, pct: int) -> None:
        self._update(stage, pct)

    def emit(self, event: Any = None, **fields: Any) -> None:
        if isinstance(event, str):
            payload: Dict[str, Any] = {"type": event, **fields}
        elif isinstance(event, dict):
            payload = {**event, **fields}
        else:
            payload = dict(fields)
        self._add_event(payload)


class JobQueue:
    def __init__(self, max_jobs: int = 50, max_events: int = 200) -> None:
        self._jobs: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._lock = threading.Lock()
        self._q: "queue.Queue[tuple[str, Callable]]" = queue.Queue()
        self._max = max_jobs
        self._max_events = max_events
        self._worker = threading.Thread(target=self._run, daemon=True, name="rd-job-worker")
        self._worker.start()

    # --- API ------------------------------------------------------------------

    def submit(self, fn: Callable[[Callable[[str, int], None]], Dict[str, Any]],
               meta: Optional[Dict[str, Any]] = None,
               job_id: Optional[str] = None) -> str:
        job_id = job_id or uuid.uuid4().hex[:12]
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
                "events": [],
                "meta": meta or {},
            }
            self._evict()
        self._q.put((job_id, fn))
        return job_id

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job else None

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

    def _add_event(self, job_id: str, event: Dict[str, Any]) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            events = job.setdefault("events", [])
            payload = {"seq": len(events) + 1, "ts": round(time.time(), 3), **event}
            events.append(payload)
            if len(events) > self._max_events:
                del events[: len(events) - self._max_events]

    def _run(self) -> None:
        while True:
            job_id, fn = self._q.get()
            self._update(job_id, state="running", stage="Запуск", progress=1, started=time.time())
            self._add_event(job_id, {"type": "queued_done", "message": "Задача взята в работу"})

            def update(stage: str, pct: int) -> None:
                self._update(job_id, stage=stage, progress=max(1, min(99, int(pct))))

            def add_event(event: Dict[str, Any]) -> None:
                self._add_event(job_id, event)

            progress = _Progress(update, add_event)
            try:
                result = fn(progress)
                self._add_event(job_id, {"type": "job_done", "message": "Проверка завершена"})
                self._update(job_id, state="done", stage="Готово", progress=100,
                             result=result, finished=time.time())
            except Exception as exc:  # noqa: BLE001
                self._add_event(job_id, {"type": "job_error", "message": str(exc)})
                self._update(job_id, state="error", stage="Ошибка", error=str(exc),
                             finished=time.time())
            finally:
                self._q.task_done()
