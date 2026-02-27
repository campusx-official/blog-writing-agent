from __future__ import annotations

import queue
import traceback
from datetime import date
from threading import Thread
from typing import Any, Dict

from bwa_backend import app as blog_graph

from . import db
from .schemas import JobStatus


def _jsonable(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return _jsonable(obj.model_dump())
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


def _graph_inputs(payload: Dict[str, Any]) -> Dict[str, Any]:
    topic = str(payload.get("topic", "")).strip()
    target_language = str(payload.get("target_language", "English")).strip() or "English"
    as_of = payload.get("as_of") or date.today().isoformat()
    research_timeframe = payload.get("research_timeframe") or "Auto (Agent Decides)"

    return {
        "input_topic": topic,
        "topic": topic,
        "target_language": target_language,
        "mode": "",
        "needs_research": False,
        "queries": [],
        "evidence": [],
        "plan": None,
        "as_of": as_of,
        "recency_days": 7,
        "sections": [],
        "merged_md": "",
        "md_with_placeholders": "",
        "image_specs": [],
        "final": "",
        "final_english_blog": "",
        "final_translated_blog": "",
        "forced_recency": research_timeframe,
    }


class JobWorker:
    def __init__(self) -> None:
        self._queue: queue.Queue[str] = queue.Queue()
        self._thread = Thread(target=self._run_loop, daemon=True, name="blog-job-worker")
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._thread.start()
            self._started = True

    def enqueue(self, job_id: str) -> None:
        self._queue.put(job_id)

    def _run_loop(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._process_job(job_id)
            finally:
                self._queue.task_done()

    def _process_job(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job:
            return

        try:
            db.set_status(job_id, JobStatus.RUNNING)
            inputs = _graph_inputs(job["input"])
            out = blog_graph.invoke(inputs)
            db.set_completed(job_id, _jsonable(out))
        except Exception:
            db.set_failed(job_id, traceback.format_exc(limit=20))

