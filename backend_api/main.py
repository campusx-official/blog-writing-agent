from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import db
from .schemas import BlogJobDetail, BlogJobListResponse, BlogJobRequest, BlogJobResponse, JobStatus
from .worker import JobWorker, blog_graph


app = FastAPI(
    title="Blogger Agent API",
    version="0.1.0",
    description="Async product backend for multilingual blog generation.",
)


def _cors_origins() -> list[str]:
    raw = os.getenv("BLOGGER_AGENT_CORS_ORIGINS", "*").strip()
    if raw == "*":
        return ["*"]
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or ["*"]


def _images_dir() -> Path:
    default_dir = Path(__file__).resolve().parent.parent / "images"
    return Path(os.getenv("BLOGGER_AGENT_IMAGES_DIR", str(default_dir))).expanduser()

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

images_dir = _images_dir()
images_dir.mkdir(parents=True, exist_ok=True)
app.mount("/images", StaticFiles(directory=str(images_dir)), name="images")

worker = JobWorker()


@app.on_event("startup")
def startup_event() -> None:
    db.init_db()
    worker.start()


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/v1/jobs", response_model=BlogJobResponse, status_code=202)
def create_job(payload: BlogJobRequest) -> BlogJobResponse:
    job_id = db.create_job(payload)
    worker.enqueue(job_id)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=500, detail="Failed to create job.")

    return BlogJobResponse(
        id=job["id"],
        status=JobStatus(job["status"]),
        created_at=job["created_at"],
        updated_at=job["updated_at"],
    )


@app.get("/v1/jobs/{job_id}", response_model=BlogJobDetail)
def get_job(job_id: str) -> BlogJobDetail:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return BlogJobDetail(
        id=job["id"],
        status=JobStatus(job["status"]),
        created_at=job["created_at"],
        updated_at=job["updated_at"],
        input=job["input"],
        output=job["output"],
        error=job["error"],
    )


@app.get("/v1/jobs", response_model=BlogJobListResponse)
def get_jobs(limit: int = Query(default=20, ge=1, le=200)) -> BlogJobListResponse:
    rows = db.list_jobs(limit=limit)
    items = [
        BlogJobResponse(
            id=row["id"],
            status=JobStatus(row["status"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
        for row in rows
    ]
    return BlogJobListResponse(items=items)


def _mermaid_from_graph(compiled_graph: Any) -> str:
    try:
        graph_obj = compiled_graph.get_graph()
        drawer = getattr(graph_obj, "draw_mermaid", None)
        if callable(drawer):
            return drawer()
    except Exception:
        pass
    return "graph TD\n  A[start] --> B[graph unavailable]"


@app.get("/v1/langgraph")
def get_langgraph() -> dict:
    try:
        from bwa_backend import reducer_subgraph
    except Exception:
        reducer_subgraph = None

    main_mermaid = _mermaid_from_graph(blog_graph)
    reducer_mermaid = _mermaid_from_graph(reducer_subgraph) if reducer_subgraph is not None else ""
    return {
        "main_mermaid": main_mermaid,
        "reducer_mermaid": reducer_mermaid,
    }
