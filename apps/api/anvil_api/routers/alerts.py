"""Alert-rule, alert-event, and webhook APIs (plan/evaluation.md §6)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import AlertEvent, AlertRule
from ..schemas.monitoring import (
    AlertEventOut,
    AlertRuleCreate,
    AlertRuleOut,
    AlertRuleUpdate,
    WebhookUpdate,
)

router = APIRouter(prefix="/v1", tags=["alerts"])


async def owned_rule(rule_id: uuid.UUID, caller: Caller, session: AsyncSession) -> AlertRule:
    rule = await session.get(AlertRule, rule_id)
    if rule is None:
        raise NOT_FOUND
    await owned_project(rule.project_id, caller, session)
    return rule


# ---- alert rules ------------------------------------------------------------


@router.post("/projects/{project_id}/alert-rules", response_model=AlertRuleOut, status_code=201)
async def create_alert_rule(
    project_id: uuid.UUID,
    body: AlertRuleCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    rule = AlertRule(project_id=project.id, **body.model_dump())
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    return AlertRuleOut.model_validate(rule)


@router.get("/projects/{project_id}/alert-rules", response_model=list[AlertRuleOut])
async def list_alert_rules(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    rows = await session.execute(
        select(AlertRule)
        .where(AlertRule.project_id == project.id)
        .order_by(AlertRule.created_at.desc())
    )
    return [AlertRuleOut.model_validate(r) for r in rows.scalars()]


@router.patch("/alert-rules/{rule_id}", response_model=AlertRuleOut)
async def update_alert_rule(
    rule_id: uuid.UUID,
    body: AlertRuleUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    rule = await owned_rule(rule_id, caller, session)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(rule, field, value)
    await session.commit()
    await session.refresh(rule)
    return AlertRuleOut.model_validate(rule)


@router.delete("/alert-rules/{rule_id}", status_code=204)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    rule = await owned_rule(rule_id, caller, session)
    await session.execute(AlertEvent.__table__.delete().where(AlertEvent.rule_id == rule.id))
    await session.delete(rule)
    await session.commit()


# ---- alert events -----------------------------------------------------------


@router.get("/projects/{project_id}/alert-events", response_model=list[AlertEventOut])
async def list_alert_events(
    project_id: uuid.UUID,
    active: bool = Query(False, description="Only events that are still unresolved"),
    limit: int = Query(50, ge=1, le=200),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Event history for the project, newest first.

    Joined to the rule so the UI can say *what* fired without a second call —
    an event id on its own tells a reader nothing.
    """
    project = await owned_project(project_id, caller, session)
    query = (
        select(AlertEvent, AlertRule.name, AlertRule.metric)
        .join(AlertRule, AlertRule.id == AlertEvent.rule_id)
        .where(AlertRule.project_id == project.id)
        .order_by(AlertEvent.fired_at.desc())
        .limit(limit)
    )
    if active:
        query = query.where(AlertEvent.resolved_at.is_(None))

    rows = await session.execute(query)
    return [
        AlertEventOut(
            **{
                **AlertEventOut.model_validate(event).model_dump(),
                "rule_name": rule_name,
                "metric": metric,
            }
        )
        for event, rule_name, metric in rows
    ]


@router.get("/projects/{project_id}/alert-events/count")
async def active_alert_count(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Drives the dashboard bell — the always-on channel."""
    project = await owned_project(project_id, caller, session)
    count = await session.scalar(
        select(func.count())
        .select_from(AlertEvent)
        .join(AlertRule, AlertRule.id == AlertEvent.rule_id)
        .where(AlertRule.project_id == project.id, AlertEvent.resolved_at.is_(None))
    )
    return {"active": count or 0}


# ---- webhook config ---------------------------------------------------------


@router.patch("/projects/{project_id}/alert-webhook", response_model=WebhookUpdate)
async def set_alert_webhook(
    project_id: uuid.UUID,
    body: WebhookUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    url = body.alert_webhook_url
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(
            400,
            detail={
                "code": "invalid_webhook_url",
                "message": "The URL must start with http:// or https://.",
            },
        )
    project.alert_webhook_url = url or None
    await session.commit()
    return WebhookUpdate(alert_webhook_url=project.alert_webhook_url)


@router.get("/projects/{project_id}/alert-webhook", response_model=WebhookUpdate)
async def get_alert_webhook(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    return WebhookUpdate(alert_webhook_url=project.alert_webhook_url)
