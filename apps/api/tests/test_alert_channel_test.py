"""POST /v1/projects/{id}/alert-channels/webhook/test."""

import logging

import httpx
import pytest
import respx
from anvil_api.config import get_settings
from anvil_api.services import alert_test

from .conftest import requires_services

pytestmark = requires_services

HOOK = "https://hooks.example.com/services/T000/SECRET-TOKEN"
ADDRESS = "93.184.216.34"
# What goes on the wire: the checked address, with the hostname in the headers.
PINNED = f"https://{ADDRESS}/services/T000/SECRET-TOKEN"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    async def resolve(host, port):
        return [ADDRESS]

    monkeypatch.setattr(alert_test, "resolve", resolve)


async def save_hook(tenant, url=HOOK):
    res = await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}/alert-webhook", json={"alert_webhook_url": url}
    )
    assert res.status_code == 200


def hook_path(tenant, channel="webhook"):
    return f"/v1/projects/{tenant.project_id}/alert-channels/{channel}/test"


@respx.mock
async def test_a_2xx_answer_is_delivered(tenant, caplog):
    caplog.set_level(logging.DEBUG, logger="anvil_api")
    caplog.set_level(logging.INFO)
    hook = respx.post(PINNED).respond(204)
    await save_hook(tenant)

    res = await tenant.client.post(hook_path(tenant))

    assert res.status_code == 200
    body = res.json()
    assert body["delivered"] is True
    assert body["status_code"] == 204
    assert body["error"] is None
    assert body["payload"]["event"] == "alert.test"
    assert hook.called
    assert "SECRET-TOKEN" not in res.text
    assert "SECRET-TOKEN" not in caplog.text


@respx.mock
@pytest.mark.parametrize("status", [302, 404, 500])
async def test_a_non_2xx_answer_is_reported(tenant, status):
    respx.post(PINNED).respond(status, headers={"location": "http://127.0.0.1/"})
    await save_hook(tenant)

    body = (await tenant.client.post(hook_path(tenant))).json()

    assert body["delivered"] is False
    assert body["status_code"] == status
    assert str(status) in body["error"]


@respx.mock
@pytest.mark.parametrize(
    ("failure", "message"),
    [(httpx.ReadTimeout, "No response"), (httpx.ConnectError, "Could not connect")],
)
async def test_failures_do_not_leak_the_url(tenant, failure, message):
    respx.post(PINNED).mock(side_effect=failure(f"failed for {HOOK}"))
    await save_hook(tenant)

    res = await tenant.client.post(hook_path(tenant))

    assert res.json()["delivered"] is False
    assert res.json()["status_code"] is None
    assert message in res.json()["error"]
    assert "SECRET-TOKEN" not in res.text


@pytest.mark.respx(assert_all_called=False)
@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:192.168.1.1", "100.64.0.1"],
)
async def test_private_addresses_are_not_contacted(respx_mock, tenant, monkeypatch, address):
    async def resolve(host, port):
        return [address]

    monkeypatch.setattr(alert_test, "resolve", resolve)
    hook = respx_mock.post(PINNED).respond(200)
    await save_hook(tenant)

    body = (await tenant.client.post(hook_path(tenant))).json()

    assert body["delivered"] is False
    assert "private or local" in body["error"]
    assert not hook.called


@respx.mock
async def test_the_name_is_looked_up_once(tenant, monkeypatch):
    """A second lookup is where DNS rebinding would swap in a private address."""
    answers = [[ADDRESS], ["127.0.0.1"]]
    lookups = []

    async def resolve(host, port):
        lookups.append(host)
        return answers[len(lookups) - 1]

    monkeypatch.setattr(alert_test, "resolve", resolve)
    hook = respx.post(PINNED).respond(204)
    await save_hook(tenant)

    body = (await tenant.client.post(hook_path(tenant))).json()

    assert body["delivered"] is True
    assert lookups == ["hooks.example.com"]
    request = hook.calls.last.request
    assert request.headers["host"] == "hooks.example.com"
    assert request.extensions["sni_hostname"] == "hooks.example.com"


@respx.mock
async def test_the_next_address_is_tried_when_one_is_unreachable(tenant, monkeypatch):
    async def resolve(host, port):
        return ["2606:4700::1111", ADDRESS]

    monkeypatch.setattr(alert_test, "resolve", resolve)
    first = respx.post("https://[2606:4700::1111]/services/T000/SECRET-TOKEN").mock(
        side_effect=httpx.ConnectError("unreachable")
    )
    second = respx.post(PINNED).respond(200)
    await save_hook(tenant)

    body = (await tenant.client.post(hook_path(tenant))).json()

    assert body["delivered"] is True
    assert first.called and second.called


async def test_another_tenants_project_is_404(tenant_factory):
    owner = await tenant_factory("Owner")
    other = await tenant_factory("Other")
    await save_hook(owner)

    res = await other.client.post(hook_path(owner))

    assert res.status_code == 404


async def test_an_unknown_channel_is_404(tenant):
    await save_hook(tenant)
    assert (await tenant.client.post(hook_path(tenant, "pager"))).status_code == 404


async def test_without_a_webhook_it_says_so(tenant):
    res = await tenant.client.post(hook_path(tenant))
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "no_webhook"


@respx.mock
async def test_the_private_webhook_setting_allows_a_local_target(tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_private_webhooks", True)
    hook = respx.post("http://127.0.0.1:9000/hook").respond(204)
    await save_hook(tenant, "http://127.0.0.1:9000/hook")

    body = (await tenant.client.post(hook_path(tenant))).json()

    assert body["delivered"] is True
    assert hook.called
