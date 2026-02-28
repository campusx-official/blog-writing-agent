from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .schemas import BlogJobRequest, JobStatus


DATA_DIR = Path(__file__).resolve().parent.parent / "product_data"
DEFAULT_DB_PATH = DATA_DIR / "blogger_agent.db"
DB_PATH = Path(os.getenv("BLOGGER_AGENT_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                input_json TEXT NOT NULL,
                output_json TEXT,
                error_text TEXT
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at DESC)")
        conn.commit()


def create_job(payload: BlogJobRequest) -> str:
    job_id = str(uuid.uuid4())
    now = utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, status, created_at, updated_at, input_json, output_json, error_text)
            VALUES (?, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                job_id,
                JobStatus.QUEUED.value,
                now,
                now,
                payload.model_dump_json(),
            ),
        )
        conn.commit()
    return job_id


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT id, status, created_at, updated_at, input_json, output_json, error_text
            FROM jobs
            WHERE id = ?
            """,
            (job_id,),
        ).fetchone()

    if row is None:
        return None

    input_obj = json.loads(row[4]) if row[4] else {}
    output_obj = json.loads(row[5]) if row[5] else None
    return {
        "id": row[0],
        "status": row[1],
        "created_at": row[2],
        "updated_at": row[3],
        "input": input_obj,
        "output": output_obj,
        "error": row[6],
    }


def list_jobs(limit: int = 20) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, status, created_at, updated_at
            FROM jobs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [
        {
            "id": row[0],
            "status": row[1],
            "created_at": row[2],
            "updated_at": row[3],
        }
        for row in rows
    ]


def set_status(job_id: str, status: JobStatus) -> None:
    now = utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (status.value, now, job_id),
        )
        conn.commit()


def set_completed(job_id: str, output: Dict[str, Any]) -> None:
    now = utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = ?, updated_at = ?, output_json = ?, error_text = NULL
            WHERE id = ?
            """,
            (JobStatus.COMPLETED.value, now, json.dumps(output, ensure_ascii=False), job_id),
        )
        conn.commit()


def set_failed(job_id: str, error_text: str) -> None:
    now = utc_now_iso()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = ?, updated_at = ?, error_text = ?
            WHERE id = ?
            """,
            (JobStatus.FAILED.value, now, error_text, job_id),
        )
        conn.commit()
