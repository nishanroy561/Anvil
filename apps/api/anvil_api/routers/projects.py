import re
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import current_user, generate_api_key
from ..config import get_settings
from ..db import get_session
from ..deps import NOT_FOUND as _NOT_FOUND
from ..deps import owned_project as _owned_project
from ..models import ApiKey, Project, Trace, User
from ..schemas.projects import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    ProjectCreate,
    ProjectOut,
    ProjectRetentionPreview,
    ProjectUpdate,
)

router = APIRouter(prefix="/v1", tags=["projects"])


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    rows = await session.execute(
        select(Project).where(Project.org_id == user.org_id).order_by(Project.created_at)
    )
    return list(rows.scalars())


@router.post("/projects", response_model=ProjectOut, status_code=201)
async def create_project(
    body: ProjectCreate,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "project"
    project = Project(
        org_id=user.org_id,
        name=body.name,
        slug=slug,
        retention_days=body.retention_days,
    )
    session.add(project)
    await session.commit()
    return project


@router.patch("/projects/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: uuid.UUID,
    body: ProjectUpdate,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    project = await _owned_project(project_id, user, session)
    if "retention_days" in body.model_fields_set:
        project.retention_days = body.retention_days
    await session.commit()
    return project


@router.get(
    "/projects/{project_id}/retention-preview",
    response_model=ProjectRetentionPreview,
)
async def preview_project_retention(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    project = await _owned_project(project_id, user, session)
    retention_days = project.retention_days
    if retention_days is None:
        default_days = get_settings().retention_days
        retention_days = default_days if default_days is not None and default_days >= 1 else None

    traces_to_prune = 0
    if retention_days is not None:
        cutoff = datetime.now(UTC) - timedelta(days=retention_days)
        traces_to_prune = (
            await session.execute(
                select(func.count())
                .select_from(Trace)
                .where(Trace.project_id == project.id, Trace.started_at < cutoff)
            )
        ).scalar_one()

    return ProjectRetentionPreview(
        effective_retention_days=retention_days,
        traces_to_prune=traces_to_prune,
    )


@router.post("/projects/{project_id}/api-keys", response_model=ApiKeyCreated, status_code=201)
async def create_api_key(
    project_id: uuid.UUID,
    body: ApiKeyCreate,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    project = await _owned_project(project_id, user, session)
    full, prefix, key_hash = generate_api_key()
    key = ApiKey(
        project_id=project.id, key_hash=key_hash, key_prefix=prefix, name=body.name,
        scope=body.scope, expires_at=body.expires_at,
    )
    session.add(key)
    await session.commit()
    return ApiKeyCreated(
        id=key.id, key_prefix=key.key_prefix, name=key.name,
        scope=key.scope, expires_at=key.expires_at,
        created_at=key.created_at, revoked_at=None, key=full,
    )


@router.get("/projects/{project_id}/api-keys", response_model=list[ApiKeyOut])
async def list_api_keys(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    project = await _owned_project(project_id, user, session)
    rows = await session.execute(
        select(ApiKey).where(ApiKey.project_id == project.id).order_by(ApiKey.created_at)
    )
    return list(rows.scalars())


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_api_key(
    key_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    row = await session.execute(
        select(ApiKey, Project)
        .join(Project, Project.id == ApiKey.project_id)
        .where(ApiKey.id == key_id, Project.org_id == user.org_id)
    )
    pair = row.first()
    if pair is None:
        raise _NOT_FOUND
    pair[0].revoked_at = datetime.now(UTC)
    await session.commit()
