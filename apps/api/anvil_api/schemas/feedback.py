"""Feedback wire shapes (plan/evaluation.md §7)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from .traces import TraceSummary


class FeedbackCreate(BaseModel):
    """End-user feedback payload; `extra="forbid"` prevents client-supplied `project_id`."""

    trace_id: uuid.UUID
    rating: Literal[-1, 1]
    comment: str | None = None
    # Who is voting, in the customer's own namespace. Present, this makes repeat
    # feedback an upsert (checklist row 13); absent, every submission is its own
    # anonymous row.
    user_ref: str | None = Field(None, max_length=256)

    model_config = {"extra": "forbid"}


class FeedbackAccepted(BaseModel):
    """202 response; `id` is minted at ingest for idempotent retries."""

    id: uuid.UUID
    accepted: bool = True


class FeedbackOut(BaseModel):
    id: uuid.UUID
    trace_id: uuid.UUID
    rating: int
    comment: str | None
    user_ref: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class FailureInboxItem(BaseModel):
    trace: TraceSummary
    feedback: list[FeedbackOut]
    latest_feedback_at: datetime


class FailureInboxPage(BaseModel):
    items: list[FailureInboxItem]
    total: int


class FeedbackTrendDay(BaseModel):
    date: date
    positive: int
    negative: int
    total: int
    # Share of positive votes, 0..1; null on a day with no feedback.
    approval_rate: float | None


class FeedbackTrend(BaseModel):
    days: list[FeedbackTrendDay]
