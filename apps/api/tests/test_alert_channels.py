"""GET and PUT /v1/projects/{id}/alert-channels (issue #88)."""

import pytest
from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services
from .test_api_key_scopes import assert_error, call, keys_by_scope

pytestmark = requires_services

TOKEN = "s3cret-token"
CHANNELS = {
    "slack": {"url": f"https://hooks.example/{TOKEN}"},
    "pager": {"routing_key": TOKEN, "retries": 2},
}


def path(tenant) -> str:
    return f"/v1/projects/{tenant.project_id}/alert-channels"


async def put(tenant, channels):
    return await tenant.client.put(path(tenant), json={"alert_channels": channels})


async def test_configs_are_saved_replaced_and_cleared(tenant):
    assert (await tenant.client.get(path(tenant))).json() == {"alert_channels": {}}

    for channels in (CHANNELS, {"discord": {"url": "https://hooks.example/other"}}, {}):
        saved = await put(tenant, channels)
        assert saved.status_code == 200, saved.text
        assert saved.json() == {"alert_channels": channels}
        assert (await tenant.client.get(path(tenant))).json() == {"alert_channels": channels}

    async with engine.connect() as conn:
        cleared = await conn.scalar(text("SELECT alert_channels IS NULL FROM projects"))
    assert cleared is True, "cleared must be SQL NULL, not a JSON null"


async def test_the_webhook_url_is_left_alone(tenant):
    webhook = f"/v1/projects/{tenant.project_id}/alert-webhook"
    body = {"alert_webhook_url": "https://hooks.example/anvil"}
    await tenant.client.patch(webhook, json=body)

    assert (await put(tenant, CHANNELS)).status_code == 200
    assert (await put(tenant, {})).status_code == 200
    assert (await tenant.client.get(webhook)).json() == body


@pytest.mark.parametrize(
    "channels",
    [
        {"webhook": {"url": "https://hooks.example/anvil"}},
        {"slack": TOKEN},
        {"slack": [TOKEN]},
        {"slack": None},
        {"": {}},
        {"x" * 65: {}},
        {f"c{i}": {} for i in range(21)},
        {"slack": {"token": f"{TOKEN}\0"}},
        {"slack": {"text": "x" * 20_000}},
    ],
)
async def test_an_invalid_map_is_refused_without_echoing_it(tenant, channels):
    res = await put(tenant, channels)
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "invalid_request"
    assert TOKEN not in res.text
    assert (await tenant.client.get(path(tenant))).json() == {"alert_channels": {}}


@pytest.mark.parametrize(
    "config",
    [
        {"url": f"http://127.0.0.1:8000/{TOKEN}"},
        {"url": f"http://169.254.169.254/{TOKEN}"},
        {"url": f"https://user:{TOKEN}@hooks.example/anvil"},
        {"url": f"hooks.example/{TOKEN}"},
        {"url": f"http://[{TOKEN}/"},
        {"webhook_url": f"http://localhost/{TOKEN}"},
        {"endpoint": f"http://10.0.0.1/{TOKEN}"},
        {"targets": [{"url": f"http://redis:6379/{TOKEN}"}]},
    ],
)
async def test_an_unsafe_url_anywhere_in_a_config_is_refused(tenant, config):
    res = await put(tenant, {"slack": config})
    assert_error(res, 400, "invalid_webhook_url")
    assert TOKEN not in res.text


async def test_only_full_keys_and_sessions_can_read_or_write_configs(tenant):
    assert (await put(tenant, CHANNELS)).status_code == 200
    keys = await keys_by_scope(tenant)
    body = {"alert_channels": {}}

    for scope in ("read", "ingest"):
        for res in (
            await call(keys[scope], "GET", path(tenant)),
            await call(keys[scope], "PUT", path(tenant), json=body),
        ):
            assert_error(res, 403, "insufficient_scope")
            assert TOKEN not in res.text

    assert (await call(keys["full"], "GET", path(tenant))).json() == {"alert_channels": CHANNELS}
    assert (await call(keys["full"], "PUT", path(tenant), json=body)).status_code == 200


async def test_another_tenants_configs_are_a_404(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    assert (await put(mine, CHANNELS)).status_code == 200
    body = {"alert_channels": {}}

    assert_error(await theirs.client.get(path(mine)), 404, "not_found")
    assert_error(await theirs.client.put(path(mine), json=body), 404, "not_found")
    assert_error(await call(theirs.key, "GET", path(mine)), 404, "not_found")
    assert_error(await call(theirs.key, "PUT", path(mine), json=body), 404, "not_found")
    assert (await mine.client.get(path(mine))).json() == {"alert_channels": CHANNELS}
