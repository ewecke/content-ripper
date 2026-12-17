"""Public API response models for long-running rebuild jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from backend.schemas.site_synthesis import Improvement

RunState = Literal["queued", "running", "completed", "failed", "cancelled"]
RunStage = Literal["crawl", "analyze", "synthesize", "build"]


class RunAccepted(BaseModel):
    run_id: str
    status: RunState


class RunProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: RunState
    stage: RunStage | None
    pages_done: int
    pages_total: int
    pages_crawled: int
    pages_analyzed: int
    # Warnings and recommendations accumulate as the run moves through the pipeline.
    warnings: list[str]
    error_code: str | None
    error_message: str | None
    improvements: list[Improvement]
    created_at: datetime
    updated_at: datetime


class GeneratedFile(BaseModel):
    id: str
    path: str
    size_bytes: int
    media_type: str
