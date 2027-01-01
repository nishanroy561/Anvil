"""Prompt template registry: named prompts with immutable, numbered versions."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import PromptTemplate, PromptVersion
from ..schemas.prompts import (
    PromptCreate,
    PromptOut,
    PromptUpdate,
    PromptVersionCreate,
    PromptVersionOut,
    PromptVersionPage,
    PromptVersionSummary,
)

router = APIRouter(prefix="/v1", tags=["prompts"])


async def owned_prompt(
    template_id: uuid.UUID, caller: Caller, session: AsyncSession
) -> PromptTemplate:
    template = await session.get(PromptTemplate, template_id)
    if template is None:
        raise NOT_FOUND
    await owned_project(template.project_id, caller, session)
    return template


async def _lock_active(template: PromptTemplate, session: AsyncSession) -> None:
    """Locks the row and re-reads it, so archiving can't interleave with an edit."""
    await session.refresh(template, with_for_update=True)
    if template.archived_at is not None:
        raise HTTPException(
            409,
            detail={
                "code": "prompt_archived",
                "message": "This prompt is archived, so it can't be changed.",
            },
        )


async def _write_name(name: str, session: AsyncSession) -> None:
    """Flushes a new name. The unique index decides, so two simultaneous writes can't both win."""
    try:
        await session.flush()
    except IntegrityError as exc:
        if "uq_prompt_templates_active_name" not in str(exc.orig):
            raise
        raise HTTPException(
            409,
            detail={
                "code": "conflict",
                "message": f"A prompt named '{name}' already exists in this project.",
            },
        ) from exc


async def _latest_version(template_id: uuid.UUID, session: AsyncSession) -> int:
    return await session.scalar(
        select(func.max(PromptVersion.version)).where(PromptVersion.template_id == template_id)
    )


def _new_version(
    template_id: uuid.UUID, number: int, body: PromptVersionCreate
) -> PromptVersion:
    return PromptVersion(
        template_id=template_id,
        version=number,
        system_template=body.system_template,
        user_template=body.user_template,
        config=body.config.model_dump(),
    )


def _out(template: PromptTemplate, latest_version: int) -> PromptOut:
    return PromptOut(
        id=template.id,
        project_id=template.project_id,
        name=template.name,
        description=template.description,
        latest_version=latest_version,
        created_at=template.created_at,
        archived_at=template.archived_at,
    )


@router.get("/projects/{project_id}/prompts", response_model=list[PromptOut])
async def list_prompts(
    project_id: uuid.UUID,
    include_archived: bool = False,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    query = (
        select(PromptTemplate, func.max(PromptVersion.version))
        .join(PromptVersion, PromptVersion.template_id == PromptTemplate.id)
        .where(PromptTemplate.project_id == project.id)
        .group_by(PromptTemplate.id)
        .order_by(PromptTemplate.created_at.desc())
    )
    if not include_archived:
        query = query.where(PromptTemplate.archived_at.is_(None))
    return [_out(template, latest) for template, latest in await session.execute(query)]


@router.post("/projects/{project_id}/prompts", response_model=PromptOut, status_code=201)
async def create_prompt(
    project_id: uuid.UUID,
    body: PromptCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Creates the template and its version 1 together, so a prompt is never empty."""
    project = await owned_project(project_id, caller, session)
    template = PromptTemplate(
        project_id=project.id, name=body.name, description=body.description
    )
    session.add(template)
    await _write_name(body.name, session)
    session.add(_new_version(template.id, 1, body))
    await session.commit()
    await session.refresh(template)
    return _out(template, 1)


@router.get("/prompts/{template_id}", response_model=PromptOut)
async def get_prompt(
    template_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    template = await owned_prompt(template_id, caller, session)
    return _out(template, await _latest_version(template.id, session))


@router.patch("/prompts/{template_id}", response_model=PromptOut)
async def update_prompt(
    template_id: uuid.UUID,
    body: PromptUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    template = await owned_prompt(template_id, caller, session)
    await _lock_active(template, session)
    if body.description is not None:
        template.description = body.description
    if body.name is not None:
        template.name = body.name
        await _write_name(body.name, session)
    await session.commit()
    return _out(template, await _latest_version(template.id, session))


@router.delete("/prompts/{template_id}", status_code=204)
async def archive_prompt(
    template_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Archives the prompt. Its versions are kept and stay readable."""
    template = await owned_prompt(template_id, caller, session)
    await session.refresh(template, with_for_update=True)
    if template.archived_at is None:
        template.archived_at = datetime.now(UTC)
    await session.commit()


@router.get("/prompts/{template_id}/versions", response_model=PromptVersionPage)
async def list_prompt_versions(
    template_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Newest first. Fetch one version to get its prompt text."""
    template = await owned_prompt(template_id, caller, session)
    total = await session.scalar(
        select(func.count())
        .select_from(PromptVersion)
        .where(PromptVersion.template_id == template.id)
    )
    rows = await session.execute(
        select(
            PromptVersion.id,
            PromptVersion.template_id,
            PromptVersion.version,
            PromptVersion.config,
            PromptVersion.created_at,
        )
        .where(PromptVersion.template_id == template.id)
        .order_by(PromptVersion.version.desc())
        .limit(limit)
        .offset(offset)
    )
    return PromptVersionPage(
        items=[PromptVersionSummary.model_validate(row) for row in rows], total=total
    )


@router.get("/prompts/{template_id}/versions/{version}", response_model=PromptVersionOut)
async def get_prompt_version(
    template_id: uuid.UUID,
    version: Annotated[int, Path(ge=1, le=2_147_483_647)],
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    template = await owned_prompt(template_id, caller, session)
    row = await session.scalar(
        select(PromptVersion).where(
            PromptVersion.template_id == template.id, PromptVersion.version == version
        )
    )
    if row is None:
        raise NOT_FOUND
    return PromptVersionOut.model_validate(row)


@router.post(
    "/prompts/{template_id}/versions", response_model=PromptVersionOut, status_code=201
)
async def create_prompt_version(
    template_id: uuid.UUID,
    body: PromptVersionCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Saves the next version. There is no way to change one that is already saved."""
    template = await owned_prompt(template_id, caller, session)
    # The lock makes simultaneous saves take turns, so each one reads the other's number.
    await _lock_active(template, session)
    row = _new_version(template.id, await _latest_version(template.id, session) + 1, body)
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return PromptVersionOut.model_validate(row)
