import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from .evaluation import MaxTokens, Temperature


def _no_nul(value: str) -> str:
    # Postgres text can't hold it, so it would otherwise surface as a 500.
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    return value


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=256),
    AfterValidator(_no_nul),
]
Description = Annotated[str, Field(max_length=2000), AfterValidator(_no_nul)]
SystemTemplate = Annotated[str, Field(max_length=50_000), AfterValidator(_no_nul)]
UserTemplate = Annotated[str, Field(min_length=1, max_length=50_000), AfterValidator(_no_nul)]
ModelName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_no_nul),
]


class PromptConfig(BaseModel):
    model: ModelName | None = None
    temperature: Temperature | None = None
    max_tokens: MaxTokens | None = None

    model_config = {"extra": "forbid"}


class PromptVersionCreate(BaseModel):
    system_template: SystemTemplate | None = None
    user_template: UserTemplate  # supports {{variable}}, like an eval target's prompt
    # Not `model_config`: Pydantic reserves that name.
    config: PromptConfig = Field(default_factory=PromptConfig)

    model_config = {"extra": "forbid"}


class PromptCreate(PromptVersionCreate):
    """A template together with its first version."""

    name: Name
    description: Description | None = None


class PromptUpdate(BaseModel):
    """Omitted or null fields are left alone. Prompt text changes by saving a new version."""

    name: Name | None = None
    description: Description | None = None

    model_config = {"extra": "forbid"}


class PromptOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    latest_version: int
    created_at: datetime
    archived_at: datetime | None


class PromptVersionSummary(BaseModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version: int
    config: PromptConfig
    created_at: datetime

    model_config = {"from_attributes": True}


class PromptVersionOut(PromptVersionSummary):
    system_template: str | None
    user_template: str


class PromptVersionPage(BaseModel):
    items: list[PromptVersionSummary]
    total: int
