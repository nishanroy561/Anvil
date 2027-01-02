"""API key scopes and expiry (issue #64).

`ingest` keys send traces and feedback, `read` keys make GET/HEAD requests on the
routes that accept a key or a session, and `full` keys do everything. The alert webhook
URL is the exception among the GET routes: it can hold a secret, so it needs `full`.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from anvil_api.auth import Caller, current_caller
from anvil_api.db import engine
from anvil_api.main import app
from fastapi import Depends
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from .conftest import requires_services
from .test_eval_schedules import make_schedule
from .test_monitors import make_monitor
from .test_prompts import make_prompt
from .test_read_api import insert_trace

pytestmark = requires_services

SCOPES = ("ingest", "read", "full")


# FastAPI does not add HEAD to GET routes, so this gives the HEAD rule a route to run on.
@app.api_route("/_test/caller", methods=["GET", "HEAD"], include_in_schema=False)
async def _caller_probe(caller: Caller = Depends(current_caller)):
    return {"project_id": str(caller.project.id) if caller.project else None}


async def create_key(tenant, **body) -> dict:
    res = await tenant.client.post(f"/v1/projects/{tenant.project_id}/api-keys", json=body)
    assert res.status_code == 201, res.text
    return res.json()


async def keys_by_scope(tenant) -> dict[str, str]:
    return {scope: (await create_key(tenant, scope=scope))["key"] for scope in SCOPES}


async def call(key: str, method: str, path: str, **kwargs):
    """Sends the key with no session cookie, the way an SDK or CI job does."""
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("10.30.0.1", 12345)), base_url="http://test"
    ) as http:
        return await http.request(
            method, path, headers={"Authorization": f"Bearer {key}"}, **kwargs
        )


async def set_expiry(key_id: str, expires_at: datetime) -> None:
    """The API refuses a past expiry, so an expired key has to be made in the database."""
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE api_keys SET expires_at = :expires_at WHERE id = :id"),
            {"expires_at": expires_at, "id": uuid.UUID(key_id)},
        )


def assert_error(res, status: int, code: str) -> None:
    assert res.status_code == status, res.text
    body = res.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]


def trace_batch() -> dict:
    now = datetime.now(UTC).isoformat()
    return {
        "traces": [
            {
                "id": str(uuid.uuid4()),
                "name": "scoped",
                "status": "ok",
                "started_at": now,
                "ended_at": now,
                "spans": [],
            }
        ]
    }


RULE = {"name": "errors", "metric": "error_rate", "comparison": "gt", "threshold": 0.5}


# ---- creating and listing keys ----


async def test_a_key_defaults_to_full_scope_and_no_expiry(tenant):
    created = await create_key(tenant, name="plain")
    assert created["scope"] == "full"
    assert created["expires_at"] is None


async def test_scope_and_expiry_are_returned_on_create_and_in_the_list(tenant):
    created = await create_key(tenant, scope="read", expires_at="2099-01-01T05:30:00+05:30")
    assert created["scope"] == "read"
    assert created["expires_at"] == "2099-01-01T00:00:00Z"

    listed = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/api-keys")).json()
    row = next(k for k in listed if k["id"] == created["id"])
    assert row["scope"] == "read"
    assert row["expires_at"] == "2099-01-01T00:00:00Z"


@pytest.mark.parametrize(
    "body",
    [
        {"scope": "admin"},
        {"scope": None},
        {"expires_at": "2020-01-01T00:00:00Z"},
        {"expires_at": "2099-01-01T00:00:00"},
        {"expires_at": "9999-12-31T23:59:59-05:00"},
        {"expires_at": "tomorrow"},
    ],
    ids=["unknown-scope", "null-scope", "past", "no-timezone", "overflows-utc", "not-a-date"],
)
async def test_an_invalid_scope_or_expiry_is_refused(tenant, body):
    res = await tenant.client.post(f"/v1/projects/{tenant.project_id}/api-keys", json=body)
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "invalid_request"

    listed = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/api-keys")).json()
    assert [k["id"] for k in listed] == [tenant.key_id]


@pytest.mark.parametrize(
    "body",
    [{"scopes": "read"}, {"scope": "read", "expire_at": "2099-01-01T00:00:00Z"}],
    ids=["misspelled-scope", "misspelled-expiry"],
)
async def test_an_unknown_field_is_refused(tenant, body):
    """Ignoring a typo would hand back a full or never-expiring key by mistake."""
    res = await tenant.client.post(f"/v1/projects/{tenant.project_id}/api-keys", json=body)
    assert res.status_code == 422, res.text
    assert set(res.json()) == {"error"}
    error = res.json()["error"]
    assert error["code"] == "invalid_request" and error["message"]
    assert [f["type"] for f in error["fields"]] == ["extra_forbidden"]

    listed = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/api-keys")).json()
    assert [k["id"] for k in listed] == [tenant.key_id]


# ---- what each scope reaches ----


@pytest.mark.parametrize(
    ("scope", "ingest", "feedback", "read", "write"),
    [
        ("ingest", 202, 202, 403, 403),
        ("read", 403, 403, 200, 403),
        ("full", 202, 202, 200, 201),
    ],
)
async def test_each_scope_reaches_only_its_own_routes(
    tenant, scope, ingest, feedback, read, write
):
    key = (await create_key(tenant, scope=scope))["key"]
    project = f"/v1/projects/{tenant.project_id}"
    vote = {"trace_id": str(uuid.uuid4()), "rating": -1}

    responses = {
        "ingest": (await call(key, "POST", "/v1/ingest/traces", json=trace_batch()), ingest),
        "feedback": (await call(key, "POST", "/v1/feedback", json=vote), feedback),
        "read datasets": (await call(key, "GET", f"{project}/datasets"), read),
        "read alerts": (await call(key, "GET", f"{project}/alert-rules"), read),
        "write dataset": (await call(key, "POST", f"{project}/datasets", json={"name": "d"}), write),
        "write alert": (await call(key, "POST", f"{project}/alert-rules", json=RULE), write),
    }
    for name, (res, expected) in responses.items():
        assert res.status_code == expected, f"{name}: {res.text}"
        if expected == 403:
            assert_error(res, 403, "insufficient_scope")


async def test_a_refused_write_changes_nothing(tenant):
    created = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/alert-rules", json=RULE
    )
    path = f"/v1/alert-rules/{created.json()['id']}"
    key = (await create_key(tenant, scope="read"))["key"]

    assert_error(await call(key, "PATCH", path, json={"enabled": False}), 403, "insufficient_scope")
    assert_error(await call(key, "DELETE", path), 403, "insufficient_scope")

    rules = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/alert-rules")).json()
    assert [r["enabled"] for r in rules] == [True]


async def test_a_read_key_may_send_head(tenant):
    keys = await keys_by_scope(tenant)
    statuses = {s: (await call(k, "HEAD", "/_test/caller")).status_code for s, k in keys.items()}
    assert statuses == {"ingest": 403, "read": 200, "full": 200}


async def test_a_wrong_scope_is_refused_before_the_body_is_validated(tenant):
    key = (await create_key(tenant, scope="read"))["key"]
    assert_error(await call(key, "POST", "/v1/feedback", json={}), 403, "insufficient_scope")


async def test_a_restricted_key_is_not_rescued_by_a_session_cookie(tenant):
    """The key wins over the cookie (ADR-0021), so its limits have to win too."""
    key = (await create_key(tenant, scope="read"))["key"]
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/datasets",
        json={"name": "d"},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert_error(res, 403, "insufficient_scope")


# ---- expiry ----


@pytest.mark.parametrize("scope", SCOPES)
async def test_an_expired_key_is_a_401_everywhere(tenant, scope):
    """401 even where the scope is also wrong: an expired key is no credential at all."""
    created = await create_key(tenant, scope=scope, expires_at="2099-01-01T00:00:00Z")
    await set_expiry(created["id"], datetime.now(UTC) - timedelta(seconds=1))

    for method, path in [
        ("POST", "/v1/ingest/traces"),
        ("GET", "/v1/ingest/stats"),
        ("POST", "/v1/feedback"),
        ("GET", f"/v1/projects/{tenant.project_id}/datasets"),
        ("POST", f"/v1/projects/{tenant.project_id}/alert-rules"),
    ]:
        assert_error(await call(created["key"], method, path, json={}), 401, "expired_api_key")


@pytest.mark.parametrize("expires_at", ["2099-01-01T00:00:00Z", None], ids=["future", "null"])
async def test_a_key_that_has_not_expired_works(tenant, expires_at):
    key = (await create_key(tenant, scope="full", expires_at=expires_at))["key"]
    res = await call(key, "GET", f"/v1/projects/{tenant.project_id}/datasets")
    assert res.status_code == 200, res.text


async def test_a_revoked_and_expired_key_reads_as_revoked(tenant):
    created = await create_key(tenant, expires_at="2099-01-01T00:00:00Z")
    await set_expiry(created["id"], datetime.now(UTC) - timedelta(seconds=1))
    await tenant.client.delete(f"/v1/api-keys/{created['id']}")
    res = await call(created["key"], "GET", "/v1/graders")
    assert_error(res, 401, "invalid_api_key")


# ---- tenancy ----


async def test_an_allowed_scope_on_another_tenants_project_is_a_404(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    rule = (
        await mine.client.post(f"/v1/projects/{mine.project_id}/alert-rules", json=RULE)
    ).json()
    keys = await keys_by_scope(theirs)

    for resource in ("datasets", "eval-runs", "monitors", "alert-rules"):
        path = f"/v1/projects/{mine.project_id}/{resource}"
        assert_error(await call(keys["read"], "GET", path), 404, "not_found")
    res = await call(keys["full"], "PATCH", f"/v1/alert-rules/{rule['id']}", json={})
    assert_error(res, 404, "not_found")


async def test_a_wrong_scope_answers_the_same_for_any_project(tenant_factory):
    """A 403 must not reveal whether someone else's project exists."""
    mine, theirs = await tenant_factory(), await tenant_factory()
    key = (await create_key(theirs, scope="read"))["key"]
    answers = [
        await call(key, "POST", f"/v1/projects/{project_id}/datasets", json={"name": "d"})
        for project_id in (theirs.project_id, mine.project_id, uuid.uuid4())
    ]
    assert [a.status_code for a in answers] == [403, 403, 403]
    assert len({a.content for a in answers}) == 1


# ---- the webhook URL ----

WEBHOOK = {"alert_webhook_url": "https://hooks.example/T000/secret"}


async def test_only_full_keys_and_sessions_can_read_the_webhook_url(tenant):
    """The URL is itself a credential for Slack or Discord, so `read` is not enough."""
    path = f"/v1/projects/{tenant.project_id}/alert-webhook"
    assert (await tenant.client.patch(path, json=WEBHOOK)).status_code == 200
    keys = await keys_by_scope(tenant)

    for scope in ("read", "ingest"):
        res = await call(keys[scope], "GET", path)
        assert_error(res, 403, "insufficient_scope")
        assert "hooks.example" not in res.text

    for res in (await call(keys["full"], "GET", path), await tenant.client.get(path)):
        assert res.status_code == 200, res.text
        assert res.json() == WEBHOOK


async def test_only_full_keys_can_send_a_test_alert(tenant):
    project = f"/v1/projects/{tenant.project_id}"
    await tenant.client.patch(f"{project}/alert-webhook", json=WEBHOOK)
    keys = await keys_by_scope(tenant)
    for scope in ("read", "ingest"):
        res = await call(keys[scope], "POST", f"{project}/alert-channels/webhook/test")
        assert_error(res, 403, "insufficient_scope")
        assert "hooks.example" not in res.text
    # An unknown channel, so the full key gets past auth without sending anything.
    res = await call(keys["full"], "POST", f"{project}/alert-channels/nope/test")
    assert_error(res, 404, "not_found")


async def test_no_route_open_to_a_read_key_returns_the_webhook_url(tenant):
    """Every `read` route, on real rows, in a project that has a webhook saved."""
    project = f"/v1/projects/{tenant.project_id}"
    assert (
        await tenant.client.patch(f"{project}/alert-webhook", json=WEBHOOK)
    ).status_code == 200
    schedule = await make_schedule(tenant)
    run = await tenant.client.post(
        "/v1/eval-runs",
        json={
            "name": "ci",
            "dataset_id": schedule["dataset_id"],
            "target": {"mode": "rescore"},
            "graders": [{"name": "exact_match", "config": {}}],
        },
    )
    assert run.status_code == 201, run.text
    rule = (await tenant.client.post(f"{project}/alert-rules", json=RULE)).json()
    event_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO alert_events (id, rule_id, fired_at, value, notified) "
                "VALUES (:id, :rule_id, now(), 1, true)"
            ),
            {"id": event_id, "rule_id": uuid.UUID(rule["id"])},
        )
    ids = {
        "project_id": tenant.project_id,
        "event_id": str(event_id),
        "dataset_id": schedule["dataset_id"],
        "schedule_id": schedule["id"],
        "run_id": run.json()["id"],
        "monitor_id": (await make_monitor(tenant))["id"],
        "template_id": (await make_prompt(tenant))["id"],
        "version": 1,
        "trace_id": await insert_trace(tenant.project_id),
    }
    params = {
        "GET /v1/eval-runs/compare": {"a": ids["run_id"], "b": ids["run_id"]},
        "GET /v1/projects/{project_id}/evals/pareto": {"dataset_id": ids["dataset_id"]},
        "GET /v1/projects/{project_id}/evals/power-estimate": {"mde": 0.1, "baseline_std": 0.5},
    }
    key = (await create_key(tenant, scope="read"))["key"]

    for name in (name for name, scopes in KEY_ROUTES.items() if scopes == READ):
        path = name.removeprefix("GET ").format(**ids)
        res = await call(key, "GET", path, params=params.get(name))
        assert res.status_code == 200, f"{name}: {res.text}"
        assert "hooks.example" not in res.text, name


async def test_an_expired_key_cannot_read_the_webhook_url(tenant):
    path = f"/v1/projects/{tenant.project_id}/alert-webhook"
    created = await create_key(tenant, expires_at="2099-01-01T00:00:00Z")
    await set_expiry(created["id"], datetime.now(UTC) - timedelta(seconds=1))
    assert_error(await call(created["key"], "GET", path), 401, "expired_api_key")


async def test_another_tenants_webhook_url_is_a_404(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    path = f"/v1/projects/{mine.project_id}/alert-webhook"
    assert_error(await call(theirs.key, "GET", path), 404, "not_found")
    assert_error(await theirs.client.get(path), 404, "not_found")


# ---- every route ----

INGEST = {"ingest", "full"}
READ = {"read", "full"}
FULL = {"full"}

# Which scopes get past auth on each route. A new route that accepts a key fails the
# test below until someone decides its scope and adds it here.
KEY_ROUTES = {
    "POST /v1/ingest/traces": INGEST,
    "POST /v1/ingest/otlp": INGEST,
    "POST /v1/feedback": INGEST,
    "GET /v1/ingest/stats": FULL,
    "GET /v1/projects/{project_id}/datasets": READ,
    "POST /v1/projects/{project_id}/datasets": FULL,
    "GET /v1/datasets/{dataset_id}": READ,
    "PATCH /v1/datasets/{dataset_id}": FULL,
    "DELETE /v1/datasets/{dataset_id}": FULL,
    "GET /v1/datasets/{dataset_id}/items": READ,
    "POST /v1/datasets/{dataset_id}/items": FULL,
    "POST /v1/datasets/{dataset_id}/items/from-session": FULL,
    "POST /v1/projects/{project_id}/datasets/{dataset_id}/clone": FULL,
    "POST /v1/projects/{project_id}/datasets/{dataset_id}/items/import": FULL,
    "PATCH /v1/datasets/{dataset_id}/items/{item_id}": FULL,
    "PATCH /v1/dataset-items/{item_id}": FULL,
    "DELETE /v1/dataset-items/{item_id}": FULL,
    "POST /v1/datasets/{dataset_id}/promote": FULL,
    "POST /v1/datasets/{dataset_id}/snapshots": FULL,
    "GET /v1/graders": READ,
    "GET /v1/traces/{trace_id}": READ,
    "POST /v1/traces/{trace_id}/diagnose": FULL,
    "POST /v1/eval-runs": FULL,
    "GET /v1/projects/{project_id}/eval-runs": READ,
    "DELETE /v1/projects/{project_id}/eval-runs/{run_id}": FULL,
    "GET /v1/projects/{project_id}/evals/pareto": READ,
    "GET /v1/projects/{project_id}/evals/power-estimate": READ,
    "GET /v1/eval-runs/compare": READ,
    "GET /v1/eval-runs/{run_id}": READ,
    "GET /v1/eval-runs/{run_id}/results": READ,
    "POST /v1/eval-runs/{run_id}/cancel": FULL,
    "POST /v1/projects/{project_id}/eval-runs/{run_id}/cancel": FULL,
    "POST /v1/projects/{project_id}/eval-runs/{run_id}/retry-errors": FULL,
    "POST /v1/eval-schedules": FULL,
    "GET /v1/projects/{project_id}/eval-schedules": READ,
    "GET /v1/eval-schedules/{schedule_id}": READ,
    "PATCH /v1/eval-schedules/{schedule_id}": FULL,
    "DELETE /v1/eval-schedules/{schedule_id}": FULL,
    "GET /v1/projects/{project_id}/prompts": READ,
    "POST /v1/projects/{project_id}/prompts": FULL,
    "GET /v1/prompts/{template_id}": READ,
    "PATCH /v1/prompts/{template_id}": FULL,
    "DELETE /v1/prompts/{template_id}": FULL,
    "GET /v1/prompts/{template_id}/versions": READ,
    "GET /v1/prompts/{template_id}/versions/{version}": READ,
    "POST /v1/prompts/{template_id}/versions": FULL,
    "POST /v1/projects/{project_id}/monitors": FULL,
    "GET /v1/projects/{project_id}/monitors": READ,
    "GET /v1/monitors/{monitor_id}": READ,
    "PATCH /v1/monitors/{monitor_id}": FULL,
    "DELETE /v1/monitors/{monitor_id}": FULL,
    "GET /v1/monitors/{monitor_id}/scores": READ,
    "GET /v1/monitors/{monitor_id}/samples": READ,
    "POST /v1/monitors/{monitor_id}/calibrate-threshold": FULL,
    "POST /v1/projects/{project_id}/alert-rules": FULL,
    "GET /v1/projects/{project_id}/alert-rules": READ,
    "PATCH /v1/alert-rules/{rule_id}": FULL,
    "DELETE /v1/alert-rules/{rule_id}": FULL,
    "GET /v1/projects/{project_id}/alert-events": READ,
    "GET /v1/projects/{project_id}/alert-events/count": READ,
    "GET /v1/projects/{project_id}/alert-events/{event_id}/deliveries": READ,
    "PATCH /v1/projects/{project_id}/alert-webhook": FULL,
    "GET /v1/projects/{project_id}/alert-webhook": FULL,
    "POST /v1/projects/{project_id}/alert-channels/{channel_id}/test": FULL,
}

# These need no credential, so a key neither helps nor hurts.
PUBLIC_ROUTES = {
    "GET /healthz",
    "GET /metrics",
    "POST /v1/auth/signup",
    "POST /v1/auth/login",
    "POST /v1/auth/logout",
}


def api_routes(routes):
    """Newer FastAPI keeps an included router as one nested entry instead of copying its routes."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif nested := getattr(route, "original_router", None):
            yield from api_routes(nested.routes)


async def test_every_route_enforces_the_expected_scopes(tenant):
    """Calls every route with every scope, whichever auth dependency the route uses."""
    keys = await keys_by_scope(tenant)
    reached: dict[str, set[str]] = {}
    seen = set()

    for route in api_routes(app.routes):
        if route.path.startswith("/_test/"):
            continue
        path = re.sub(r"\{\w+\}", str(uuid.uuid4()), route.path)
        for method in route.methods:
            name = f"{method} {route.path}"
            seen.add(name)
            if name in PUBLIC_ROUTES:
                continue
            for scope, key in keys.items():
                res = await call(key, method, path)
                if res.status_code == 403:
                    assert_error(res, 403, "insufficient_scope")
                if res.status_code not in (401, 403):
                    reached.setdefault(name, set()).add(scope)

    documented = {
        f"{method.upper()} {path}"
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    assert documented <= seen, "the route walk missed routes"
    assert reached == KEY_ROUTES
