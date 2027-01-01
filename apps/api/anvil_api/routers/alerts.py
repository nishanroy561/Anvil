"""Alert-rule, alert-event, and webhook APIs (plan/evaluation.md §6)."""

import ipaddress
import socket
import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller, current_full_access_caller
from ..config import get_settings
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import AlertDelivery, AlertEvent, AlertRule
from ..schemas.monitoring import (
    AlertDeliveryOut,
    AlertEventOut,
    AlertRuleCreate,
    AlertRuleOut,
    AlertRuleUpdate,
    ChannelTestResult,
    WebhookUpdate,
)
from ..services.alert_test import sample_payload, send_test

router = APIRouter(prefix="/v1", tags=["alerts"])


async def owned_rule(rule_id: uuid.UUID, caller: Caller, session: AsyncSession) -> AlertRule:
    rule = await session.get(AlertRule, rule_id)
    if rule is None:
        raise NOT_FOUND
    await owned_project(rule.project_id, caller, session)
    return rule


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
        if value is not None or field == "muted_until":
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


@router.get("/projects/{project_id}/alert-events", response_model=list[AlertEventOut])
async def list_alert_events(
    project_id: uuid.UUID,
    active: bool = Query(False, description="Only events that are still unresolved"),
    limit: int = Query(50, ge=1, le=200),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Event history for the project, newest first."""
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


@router.get(
    "/projects/{project_id}/alert-events/{event_id}/deliveries",
    response_model=list[AlertDeliveryOut],
)
async def list_alert_deliveries(
    project_id: uuid.UUID,
    event_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Delivery attempts for one alert, oldest first."""
    project = await owned_project(project_id, caller, session)
    found = await session.scalar(
        select(AlertEvent.id)
        .join(AlertRule, AlertRule.id == AlertEvent.rule_id)
        .where(AlertEvent.id == event_id, AlertRule.project_id == project.id)
    )
    if found is None:
        raise NOT_FOUND
    rows = await session.execute(
        select(AlertDelivery)
        .where(AlertDelivery.event_id == event_id)
        .order_by(AlertDelivery.attempted_at, AlertDelivery.attempt)
    )
    return [AlertDeliveryOut.model_validate(r) for r in rows.scalars()]


@router.get("/projects/{project_id}/alert-events/count")
async def active_alert_count(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    count = await session.scalar(
        select(func.count())
        .select_from(AlertEvent)
        .join(AlertRule, AlertRule.id == AlertEvent.rule_id)
        .where(AlertRule.project_id == project.id, AlertEvent.resolved_at.is_(None))
    )
    return {"active": count or 0}


def _reject_webhook(message: str) -> HTTPException:
    return HTTPException(400, detail={"code": "invalid_webhook_url", "message": message})


def validate_webhook_url(url: str, *, allow_private: bool = False) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise _reject_webhook("The URL must start with http:// or https://.")
    if parsed.username is not None or parsed.password is not None:
        raise _reject_webhook("Webhook URLs must not contain embedded credentials.")

    if not allow_private:
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise _reject_webhook("Webhook URLs must target a public host.")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host:
                raise _reject_webhook("Webhook URLs must target a public host.") from None
            try:
                infos = socket.getaddrinfo(host, None)
            except socket.gaierror:
                infos = []
            for info in infos:
                addr = info[4][0].split("%", 1)[0]
                if not ipaddress.ip_address(addr).is_global:
                    raise _reject_webhook("Webhook URLs must target a public IP address.") from None
        else:
            if not ip.is_global:
                raise _reject_webhook("Webhook URLs must target a public IP address.")
    return url


@router.patch("/projects/{project_id}/alert-webhook", response_model=WebhookUpdate)
async def set_alert_webhook(
    project_id: uuid.UUID,
    body: WebhookUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    url = body.alert_webhook_url
    if url:
        validate_webhook_url(url, allow_private=get_settings().allow_private_webhooks)
    project.alert_webhook_url = url or None
    await session.commit()
    return WebhookUpdate(alert_webhook_url=project.alert_webhook_url)


@router.get("/projects/{project_id}/alert-webhook", response_model=WebhookUpdate)
async def get_alert_webhook(
    project_id: uuid.UUID,
    # The URL can hold a secret (Slack and Discord put a token in it), so `read` keys can't see it.
    caller: Caller = Depends(current_full_access_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    return WebhookUpdate(alert_webhook_url=project.alert_webhook_url)


@router.post(
    "/projects/{project_id}/alert-channels/{channel_id}/test", response_model=ChannelTestResult
)
async def test_alert_channel(
    project_id: uuid.UUID,
    channel_id: str,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Sends a synthetic alert to a configured channel. A failed delivery is a
    normal 200 answer with `delivered: false`; errors never include the URL."""
    project = await owned_project(project_id, caller, session)
    # The webhook is the only channel a project can configure today.
    if channel_id != "webhook":
        raise NOT_FOUND
    if not project.alert_webhook_url:
        raise HTTPException(
            400,
            detail={"code": "no_webhook", "message": "Save a webhook URL before testing it."},
        )
    payload = sample_payload(project.id)
    status, error = await send_test(
        project.alert_webhook_url,
        payload,
        allow_private=get_settings().allow_private_webhooks,
    )
    return ChannelTestResult(
        delivered=error is None, status_code=status, error=error, payload=payload
    )
