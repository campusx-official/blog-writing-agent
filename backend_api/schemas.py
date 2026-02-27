from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class BlogJobRequest(BaseModel):
    topic: str = Field(..., min_length=3, description="Topic to generate a blog for.")
    target_language: str = Field(default="English")
    as_of: Optional[date] = Field(default=None, description="Date for recency-sensitive generation.")
    research_timeframe: str = Field(default="Auto (Agent Decides)")


class BlogJobResponse(BaseModel):
    id: str
    status: JobStatus
    created_at: str
    updated_at: str


class BlogJobDetail(BaseModel):
    id: str
    status: JobStatus
    created_at: str
    updated_at: str
    input: Dict[str, Any]
    output: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


class BlogJobListResponse(BaseModel):
    items: List[BlogJobResponse]

