import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, StrictInt
from pydantic import AwareDatetime, BaseModel, Field, field_validator

ApiKeyScope = Literal["ingest", "read", "full"]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    retention_days: StrictInt | None = Field(default=None, ge=1, le=36_500)


class ProjectUpdate(BaseModel):
    retention_days: StrictInt | None = Field(default=None, ge=1, le=36_500)


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    retention_days: int | None = None

    model_config = {"from_attributes": True}


class ProjectRetentionPreview(BaseModel):
    effective_retention_days: int | None
    traces_to_prune: int


class ApiKeyCreate(BaseModel):
    name: str = Field(default="default", max_length=256)
    scope: ApiKeyScope = "full"
    expires_at: AwareDatetime | None = None

    @field_validator("expires_at")
    @classmethod
    def _future_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            value = value.astimezone(UTC)
        except OverflowError as exc:
            raise ValueError("expires_at is out of range") from exc
        if value <= datetime.now(UTC):
            raise ValueError("expires_at must be in the future")
        return value

    # A misspelled `scope` or `expires_at` must fail, not create a full key that never expires.
    model_config = {"extra": "forbid"}


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    key_prefix: str
    name: str
    scope: ApiKeyScope
    expires_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None

    model_config = {"from_attributes": True}


class ApiKeyCreated(ApiKeyOut):
    key: str  # full key — returned exactly once at creation
