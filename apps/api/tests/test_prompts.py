"""Prompt template registry (issue #103): numbering, immutability, archiving, tenancy."""

import asyncio

import pytest
from anvil_api.main import app
from httpx import ASGITransport, AsyncClient

from .conftest import requires_services

pytestmark = requires_services

CONFIG = {"model": "claude-sonnet-5", "temperature": 0.2, "max_tokens": 512}


def body(**overrides) -> dict:
    return {
        "name": "Support answer",
        "description": "Answers a support question",
        "system_template": "You are helpful.",
        "user_template": "Q: {{question}}",
        "config": CONFIG,
        **overrides,
    }


def prompts_url(tenant) -> str:
    return f"/v1/projects/{tenant.project_id}/prompts"


async def make_prompt(tenant, **overrides) -> dict:
    res = await tenant.client.post(prompts_url(tenant), json=body(**overrides))
    assert res.status_code == 201, res.text
    return res.json()


def assert_error(res, status: int, code: str) -> None:
    assert res.status_code == status, res.text
    error = res.json()["error"]
    assert error["code"] == code
    assert error["message"]


# ---- create, read, rename ----


async def test_creating_a_prompt_saves_version_one(tenant):
    created = await make_prompt(tenant)
    assert created["project_id"] == tenant.project_id
    assert created["name"] == "Support answer"
    assert created["description"] == "Answers a support question"
    assert created["latest_version"] == 1
    assert created["archived_at"] is None

    url = f"/v1/prompts/{created['id']}"
    assert (await tenant.client.get(url)).json() == created
    assert (await tenant.client.get(prompts_url(tenant))).json() == [created]

    first = (await tenant.client.get(f"{url}/versions/1")).json()
    assert first["template_id"] == created["id"]
    assert first["version"] == 1
    assert first["system_template"] == "You are helpful."
    assert first["user_template"] == "Q: {{question}}"
    assert first["config"] == CONFIG


async def test_system_template_and_config_are_optional(tenant):
    res = await tenant.client.post(
        prompts_url(tenant), json={"name": "bare", "user_template": "{{input}}"}
    )
    assert res.status_code == 201, res.text
    first = (await tenant.client.get(f"/v1/prompts/{res.json()['id']}/versions/1")).json()
    assert first["system_template"] is None
    assert first["config"] == {"model": None, "temperature": None, "max_tokens": None}


async def test_padding_around_a_model_name_is_dropped(tenant):
    prompt = await make_prompt(tenant, config={"model": "  claude-sonnet-5 "})
    first = (await tenant.client.get(f"/v1/prompts/{prompt['id']}/versions/1")).json()
    assert first["config"]["model"] == "claude-sonnet-5"


async def test_rename_keeps_the_versions(tenant):
    prompt = await make_prompt(tenant)
    url = f"/v1/prompts/{prompt['id']}"
    res = await tenant.client.patch(url, json={"name": "  Renamed  "})
    assert res.status_code == 200, res.text
    assert res.json() == {**prompt, "name": "Renamed"}

    res = await tenant.client.patch(url, json={"description": "new"})
    assert res.json() == {**prompt, "name": "Renamed", "description": "new"}


async def test_a_taken_name_is_a_conflict_ignoring_case_and_padding(tenant):
    await make_prompt(tenant, name="Support answer")
    other = await make_prompt(tenant, name="Other")

    res = await tenant.client.post(prompts_url(tenant), json=body(name="  support ANSWER "))
    assert_error(res, 409, "conflict")
    res = await tenant.client.patch(
        f"/v1/prompts/{other['id']}", json={"name": "SUPPORT answer"}
    )
    assert_error(res, 409, "conflict")


async def test_a_prompt_may_change_the_case_of_its_own_name(tenant):
    prompt = await make_prompt(tenant, name="support")
    res = await tenant.client.patch(f"/v1/prompts/{prompt['id']}", json={"name": "Support"})
    assert (res.status_code, res.json()["name"]) == (200, "Support")


async def test_the_same_name_in_another_project_is_allowed(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    await make_prompt(mine)
    await make_prompt(theirs)


async def test_simultaneous_creates_with_one_name_give_one_success(tenant):
    responses = await asyncio.gather(
        *(tenant.client.post(prompts_url(tenant), json=body()) for _ in range(8))
    )
    assert sorted(r.status_code for r in responses) == [201] + [409] * 7
    for res in responses:
        if res.status_code == 409:
            assert_error(res, 409, "conflict")
    assert len((await tenant.client.get(prompts_url(tenant))).json()) == 1


# ---- versions ----


async def test_saving_a_version_leaves_the_earlier_one_unchanged(tenant):
    prompt = await make_prompt(tenant)
    url = f"/v1/prompts/{prompt['id']}"
    first = (await tenant.client.get(f"{url}/versions/1")).json()

    res = await tenant.client.post(
        f"{url}/versions", json={"user_template": "Answer: {{question}}", "config": {}}
    )
    assert res.status_code == 201, res.text
    assert res.json()["version"] == 2
    assert res.json()["user_template"] == "Answer: {{question}}"
    assert res.json()["system_template"] is None

    assert (await tenant.client.get(f"{url}/versions/1")).json() == first
    assert (await tenant.client.get(f"{url}/versions/2")).json() == res.json()
    assert (await tenant.client.get(url)).json()["latest_version"] == 2


async def test_versions_are_listed_newest_first_without_the_prompt_text(tenant):
    prompt = await make_prompt(tenant)
    url = f"/v1/prompts/{prompt['id']}/versions"
    for _ in range(2):
        # Identical content is still a new version.
        res = await tenant.client.post(url, json={"user_template": "same"})
        assert res.status_code == 201, res.text

    page = (await tenant.client.get(url)).json()
    assert page["total"] == 3
    assert [v["version"] for v in page["items"]] == [3, 2, 1]
    assert page["items"][2]["config"] == CONFIG
    assert not {"system_template", "user_template"} & set(page["items"][0])

    page = (await tenant.client.get(f"{url}?limit=1&offset=1")).json()
    assert (page["total"], [v["version"] for v in page["items"]]) == (3, [2])


async def test_simultaneous_saves_are_numbered_without_gaps_or_errors(tenant):
    prompt = await make_prompt(tenant)
    url = f"/v1/prompts/{prompt['id']}/versions"
    responses = await asyncio.gather(
        *(tenant.client.post(url, json={"user_template": f"save {i}"}) for i in range(10))
    )
    assert [r.status_code for r in responses] == [201] * 10
    assert sorted(r.json()["version"] for r in responses) == list(range(2, 12))

    for i, res in enumerate(responses):
        stored = (await tenant.client.get(f"{url}/{res.json()['version']}")).json()
        assert stored["user_template"] == f"save {i}"


async def test_no_route_can_change_or_delete_a_version(tenant):
    prompt = await make_prompt(tenant)
    url = f"/v1/prompts/{prompt['id']}/versions/1"
    before = (await tenant.client.get(url)).json()
    for method in ("PUT", "PATCH", "DELETE"):
        res = await tenant.client.request(method, url, json={"user_template": "changed"})
        assert_error(res, 405, "method_not_allowed")
    assert (await tenant.client.get(url)).json() == before


async def test_an_unknown_version_is_a_404(tenant):
    prompt = await make_prompt(tenant)
    res = await tenant.client.get(f"/v1/prompts/{prompt['id']}/versions/2")
    assert_error(res, 404, "not_found")
    for bad in ("0", "99999999999999999999", "latest"):
        res = await tenant.client.get(f"/v1/prompts/{prompt['id']}/versions/{bad}")
        assert_error(res, 422, "invalid_request")


# ---- archiving ----


async def test_archiving_hides_the_prompt_and_keeps_its_versions(tenant):
    prompt = await make_prompt(tenant)
    url = f"/v1/prompts/{prompt['id']}"
    assert (await tenant.client.delete(url)).status_code == 204

    assert (await tenant.client.get(prompts_url(tenant))).json() == []
    listed = (await tenant.client.get(f"{prompts_url(tenant)}?include_archived=true")).json()
    assert [p["id"] for p in listed] == [prompt["id"]]
    assert listed[0]["archived_at"] is not None
    assert (await tenant.client.get(url)).json() == listed[0]
    assert (await tenant.client.get(f"{url}/versions/1")).status_code == 200


async def test_archiving_twice_is_a_204_and_keeps_the_first_date(tenant):
    url = f"/v1/prompts/{(await make_prompt(tenant))['id']}"
    assert (await tenant.client.delete(url)).status_code == 204
    archived = (await tenant.client.get(url)).json()
    assert (await tenant.client.delete(url)).status_code == 204
    assert (await tenant.client.get(url)).json() == archived


async def test_an_archived_prompt_cannot_be_renamed_or_given_a_version(tenant):
    url = f"/v1/prompts/{(await make_prompt(tenant))['id']}"
    await tenant.client.delete(url)
    archived = (await tenant.client.get(url)).json()

    res = await tenant.client.patch(url, json={"name": "New name"})
    assert_error(res, 409, "prompt_archived")
    res = await tenant.client.post(f"{url}/versions", json={"user_template": "x"})
    assert_error(res, 409, "prompt_archived")
    assert (await tenant.client.get(url)).json() == archived


async def test_an_archived_name_can_be_used_again(tenant):
    old = await make_prompt(tenant)
    await tenant.client.delete(f"/v1/prompts/{old['id']}")
    new = await make_prompt(tenant)
    assert new["id"] != old["id"]
    assert new["latest_version"] == 1


# ---- limits ----


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "n" * 257},
        {"name": "nul\x00"},
        {"description": "d" * 2001},
        {"system_template": "s" * 50_001},
        {"system_template": "nul\x00"},
        {"user_template": ""},
        {"user_template": "u" * 50_001},
        {"config": {"model": ""}},
        {"config": {"model": "m" * 201}},
        {"config": {"temperature": -0.1}},
        {"config": {"temperature": 2.1}},
        {"config": {"max_tokens": 0}},
        {"config": {"max_tokens": 32_001}},
        {"config": {"top_p": 1}},
        {"config": None},
        {"project_id": "anything"},
    ],
    ids=lambda o: "-".join(f"{k}={str(v)[:12]!r}" for k, v in o.items()),
)
async def test_out_of_range_or_unknown_input_is_a_422(tenant, overrides):
    res = await tenant.client.post(prompts_url(tenant), json=body(**overrides))
    assert_error(res, 422, "invalid_request")
    assert (await tenant.client.get(prompts_url(tenant))).json() == []


async def test_values_at_the_limits_are_accepted(tenant):
    prompt = await make_prompt(
        tenant,
        name="n" * 256,
        description="d" * 2000,
        system_template="s" * 50_000,
        user_template="u" * 50_000,
        config={"model": "m" * 200, "temperature": 2, "max_tokens": 32_000},
    )
    first = (await tenant.client.get(f"/v1/prompts/{prompt['id']}/versions/1")).json()
    assert len(first["user_template"]) == 50_000


async def test_new_versions_and_renames_have_the_same_limits(tenant):
    url = f"/v1/prompts/{(await make_prompt(tenant))['id']}"
    for payload in (
        {"user_template": "u" * 50_001},
        {"user_template": "ok", "config": {"temperature": 3}},
        {"user_template": "ok", "version": 9},
        {},
    ):
        res = await tenant.client.post(f"{url}/versions", json=payload)
        assert_error(res, 422, "invalid_request")
    for payload in ({"name": " "}, {"description": "d" * 2001}, {"user_template": "x"}):
        assert_error(await tenant.client.patch(url, json=payload), 422, "invalid_request")
    assert (await tenant.client.get(url)).json()["latest_version"] == 1


# ---- tenancy ----


@pytest.mark.parametrize("credential", ["session", "api_key"])
async def test_another_tenant_gets_404_everywhere(tenant_factory, credential):
    mine, theirs = await tenant_factory(), await tenant_factory()
    prompt = await make_prompt(mine)
    url = f"/v1/prompts/{prompt['id']}"

    async with AsyncClient(
        transport=ASGITransport(app=app, client=("10.40.0.1", 12345)), base_url="http://test"
    ) as http:
        if credential == "session":
            http = theirs.client
        else:
            http.headers.update(theirs.headers)
        responses = [
            await http.get(prompts_url(mine)),
            await http.post(prompts_url(mine), json=body(name="intruder")),
            await http.get(url),
            await http.patch(url, json={"name": "intruder"}),
            await http.delete(url),
            await http.get(f"{url}/versions"),
            await http.get(f"{url}/versions/1"),
            await http.post(f"{url}/versions", json={"user_template": "intruder"}),
        ]
    for res in responses:
        assert_error(res, 404, "not_found")
    assert len({r.content for r in responses}) == 1
    assert (await mine.client.get(prompts_url(mine))).json() == [prompt]
