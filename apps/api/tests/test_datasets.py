"""Dataset + eval-run API tests (plan/evaluation.md §1, §3).

The load-bearing cases are tenancy (404, never 403), promotion idempotency, and
the spend guards — the guards are the only thing standing between a mistyped
loop and an unbounded judge bill.
"""

import json
import uuid
from datetime import UTC, datetime

import pytest
from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services

pytestmark = requires_services


async def insert_trace(
    project_id: str,
    *,
    trace_id: str | uuid.UUID | None = None,
    name: str = "ask",
    status: str = "ok",
    session_id: str | None = None,
    started_at: datetime | None = None,
    input_json: str = '{"q": "why"}',
    output_json: str = '"because"',
    metadata_json: str = '{"env": "prod"}',
) -> str:
    new_id = uuid.UUID(trace_id) if trace_id else uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO traces (id, project_id, name, status, session_id, started_at, "
                "input, output, metadata) "
                "VALUES (:id, :pid, :name, :status, :sid, :started, CAST(:inp AS jsonb), "
                "CAST(:out AS jsonb), CAST(:meta AS jsonb))"
            ),
            {
                "id": new_id,
                "pid": project_id,
                "name": name,
                "status": status,
                "sid": session_id,
                "started": started_at or datetime.now(UTC),
                "inp": input_json,
                "out": output_json,
                "meta": metadata_json,
            },
        )
    return str(new_id)


async def make_dataset(tenant, name="Golden set"):
    res = await tenant.client.post(f"/v1/projects/{tenant.project_id}/datasets", json={"name": name})
    assert res.status_code == 201, res.text
    return res.json()


async def make_dataset_with_items(tenant, n=3):
    dataset = await make_dataset(tenant)
    await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items",
        json={"items": [{"input": {"q": f"q{i}"}, "expected_output": "a"} for i in range(n)]},
    )
    return dataset


def run_body(dataset_id, **overrides):
    body = {
        "dataset_id": dataset_id,
        "name": "baseline",
        "target": {"mode": "rescore"},
        "graders": [{"name": "exact_match", "config": {}}],
    }
    body.update(overrides)
    return body


# ---- CRUD -------------------------------------------------------------------


async def test_create_and_list_datasets(tenant):
    created = await make_dataset(tenant)
    assert created["name"] == "Golden set"
    assert created["item_count"] == 0

    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/datasets")
    assert res.status_code == 200
    assert [d["id"] for d in res.json()] == [created["id"]]


async def test_dataset_summary_includes_latest_eval_run_start_time(tenant):
    dataset = await make_dataset_with_items(tenant, n=1)

    detail = await tenant.client.get(f"/v1/datasets/{dataset['id']}")
    assert detail.status_code == 200
    assert detail.json()["last_run_at"] is None

    first = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))
    second = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    earlier = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    latest = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)

    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET started_at = :started_at WHERE id = CAST(:id AS uuid)"),
            {"started_at": earlier, "id": first.json()["id"]},
        )
        await conn.execute(
            text("UPDATE eval_runs SET started_at = :started_at WHERE id = CAST(:id AS uuid)"),
            {"started_at": latest, "id": second.json()["id"]},
        )

    detail = await tenant.client.get(f"/v1/datasets/{dataset['id']}")
    assert detail.status_code == 200
    assert datetime.fromisoformat(detail.json()["last_run_at"].replace("Z", "+00:00")) == latest

    listed = await tenant.client.get(f"/v1/projects/{tenant.project_id}/datasets")
    assert listed.status_code == 200
    listed_dataset = next(d for d in listed.json() if d["id"] == dataset["id"])
    assert datetime.fromisoformat(listed_dataset["last_run_at"].replace("Z", "+00:00")) == latest


async def test_duplicate_dataset_name_in_same_project_is_a_conflict(tenant):
    await make_dataset(tenant, name="Golden set")

    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/datasets", json={"name": "Golden set"}
    )
    assert res.status_code == 409, res.text
    assert res.json()["error"]["code"] == "conflict"


async def test_duplicate_dataset_name_matching_ignores_case_and_padding(tenant):
    await make_dataset(tenant, name="Golden set")

    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/datasets", json={"name": "  golden SET  "}
    )
    assert res.status_code == 409, res.text
    assert res.json()["error"]["code"] == "conflict"


async def test_same_dataset_name_in_another_project_is_allowed(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    await make_dataset(mine, name="Golden set")

    res = await theirs.client.post(
        f"/v1/projects/{theirs.project_id}/datasets", json={"name": "Golden set"}
    )
    assert res.status_code == 201, res.text


@pytest.mark.parametrize("name", ["Golden set", "  golden SET  "], ids=["same", "case-and-padding"])
async def test_renaming_to_a_taken_name_is_a_conflict_and_changes_nothing(tenant, name):
    await make_dataset(tenant, name="Golden set")
    other = await make_dataset(tenant, name="Other")
    url = f"/v1/datasets/{other['id']}"

    renamed = await tenant.client.patch(url, json={"name": name, "description": "new"})
    created = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/datasets", json={"name": name}
    )
    assert renamed.status_code == 409, renamed.text
    assert renamed.json()["error"]["code"] == "conflict"
    assert renamed.json() == created.json()
    assert (await tenant.client.get(url)).json() == other


@pytest.mark.parametrize("name", ["Golden set", "  golden SET  "], ids=["same", "case-and-padding"])
async def test_a_dataset_can_be_renamed_to_its_own_name(tenant, name):
    dataset = await make_dataset(tenant, name="Golden set")
    res = await tenant.client.patch(f"/v1/datasets/{dataset['id']}", json={"name": name})
    assert res.status_code == 200, res.text
    assert res.json()["name"] == name


async def test_changing_only_the_description_does_not_check_the_name(tenant):
    """Datasets that shared a name before the check existed can still be described."""
    await make_dataset(tenant, name="Golden set")
    twin = await make_dataset(tenant, name="Other")
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE datasets SET name = 'Golden set' WHERE id = CAST(:id AS uuid)"),
            {"id": twin["id"]},
        )
    res = await tenant.client.patch(f"/v1/datasets/{twin['id']}", json={"description": "new"})
    assert res.status_code == 200, res.text
    assert (res.json()["name"], res.json()["description"]) == ("Golden set", "new")


async def test_renaming_only_looks_at_names_in_the_same_project(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    await make_dataset(mine, name="Golden set")
    dataset = await make_dataset(theirs, name="Other")
    res = await theirs.client.patch(f"/v1/datasets/{dataset['id']}", json={"name": "Golden set"})
    assert res.status_code == 200, res.text


async def test_renaming_another_tenants_dataset_is_404_even_if_the_name_is_taken(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    await make_dataset(mine, name="Golden set")
    dataset = await make_dataset(mine, name="Other")
    url = f"/v1/datasets/{dataset['id']}"
    res = await theirs.client.patch(url, json={"name": "Golden set"})
    assert res.status_code == 404, res.text
    assert res.json()["error"]["code"] == "not_found"
    assert (await mine.client.get(url)).json() == dataset


async def test_update_and_delete_dataset(tenant):
    dataset = await make_dataset(tenant)

    res = await tenant.client.patch(f"/v1/datasets/{dataset['id']}", json={"name": "Renamed"})
    assert res.status_code == 200
    assert res.json()["name"] == "Renamed"

    assert (await tenant.client.delete(f"/v1/datasets/{dataset['id']}")).status_code == 204
    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}")).status_code == 404


async def test_dataset_in_another_org_is_404_never_403(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    assert (await theirs.client.get(f"/v1/datasets/{dataset['id']}")).status_code == 404


async def test_clone_keeps_edited_reference_separate_from_recorded_output(tenant):
    original = await make_dataset_with_items(tenant, 2)
    source = original["id"]
    trace_id = await insert_trace(tenant.project_id)
    await tenant.client.post(f"/v1/datasets/{source}/promote", json={"trace_ids": [trace_id]})
    url = f"/v1/datasets/{source}/items"
    rows = (await tenant.client.get(url)).json()["items"]
    promoted = next(row for row in rows if row["source_trace_id"])
    await tenant.client.patch(
        f"/v1/dataset-items/{promoted['id']}", json={"expected_output": "corrected"}
    )
    response = await tenant.client.post(f"/v1/projects/{tenant.project_id}/datasets/{source}/clone")
    assert response.status_code == 201
    clone = response.json()
    assert clone["name"] == "Golden set (copy)"
    assert clone["item_count"] == 3
    copies = (await tenant.client.get(f"/v1/datasets/{clone['id']}/items")).json()["items"]
    assert {row["id"] for row in rows}.isdisjoint(row["id"] for row in copies)
    copied = next(row for row in copies if row["source_trace_id"] == trace_id)
    assert copied["expected_output"] == "corrected"
    assert copied["metadata"]["recorded_output"] == "because"
    assert copied["input"] == promoted["input"]
    assert (await tenant.client.delete(f"/v1/dataset-items/{copied['id']}")).status_code == 204
    assert (await tenant.client.get(url)).json()["total"] == 3


@pytest.mark.parametrize("name", ["Experiment", "  eXPERIMENT  "], ids=["same", "case-and-padding"])
async def test_clone_rejects_taken_name(tenant, name):
    source = await make_dataset(tenant)
    await make_dataset(tenant, name="Experiment")
    url = f"/v1/projects/{tenant.project_id}/datasets"
    before = (await tenant.client.get(url)).json()

    response = await tenant.client.post(f"{url}/{source['id']}/clone", json={"name": name})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "conflict"
    assert (await tenant.client.get(url)).json() == before


async def test_clone_rejects_repeated_default_name(tenant):
    source = await make_dataset(tenant)
    path = f"/v1/projects/{tenant.project_id}/datasets/{source['id']}/clone"
    first = await tenant.client.post(path)
    assert first.status_code == 201
    assert first.json()["name"] == "Golden set (copy)"

    repeated = await tenant.client.post(path)
    assert repeated.status_code == 409, repeated.text
    assert repeated.json()["error"]["code"] == "conflict"
    renamed = await tenant.client.post(path, json={"name": "Second experiment"})
    assert renamed.status_code == 201


async def test_clone_empty_dataset_and_isolate_projects(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    path = f"/v1/projects/{mine.project_id}/datasets/{dataset['id']}/clone"
    assert (await theirs.client.post(path)).status_code == 404
    wrong = f"/v1/projects/{theirs.project_id}/datasets/{dataset['id']}/clone"
    assert (await theirs.client.post(wrong)).status_code == 404
    assert (await mine.client.post(path, json={"name": ""})).status_code == 422
    res = await mine.client.post(path, json={"name": "Experiment"})
    assert res.status_code == 201
    assert res.json()["name"] == "Experiment"
    assert res.json()["item_count"] == 0


async def test_unknown_dataset_is_404(tenant):
    assert (await tenant.client.get(f"/v1/datasets/{uuid.uuid4()}")).status_code == 404


# ---- items ------------------------------------------------------------------


async def test_add_items_and_paginate(tenant):
    dataset = await make_dataset(tenant)
    payload = {"items": [{"input": {"q": f"q{i}"}, "expected_output": f"a{i}"} for i in range(5)]}
    res = await tenant.client.post(f"/v1/datasets/{dataset['id']}/items", json=payload)
    assert res.status_code == 201
    assert len(res.json()) == 5

    body = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items?limit=2")).json()
    assert body["total"] == 5
    assert len(body["items"]) == 2

    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}")).json()["item_count"] == 5


async def test_expected_output_is_editable(tenant):
    """Editable expected outputs are the point of the items table."""
    dataset = await make_dataset(tenant)
    item = (
        await tenant.client.post(
            f"/v1/datasets/{dataset['id']}/items",
            json={"items": [{"input": {"q": "x"}, "expected_output": "wrong"}]},
        )
    ).json()[0]

    res = await tenant.client.patch(
        f"/v1/dataset-items/{item['id']}", json={"expected_output": "right"}
    )
    assert res.status_code == 200
    assert res.json()["expected_output"] == "right"


async def test_item_delete_and_cross_tenant_404(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    item = (
        await mine.client.post(
            f"/v1/datasets/{dataset['id']}/items", json={"items": [{"input": {"q": "x"}}]}
        )
    ).json()[0]

    assert (await theirs.client.delete(f"/v1/dataset-items/{item['id']}")).status_code == 404
    assert (await mine.client.delete(f"/v1/dataset-items/{item['id']}")).status_code == 204


async def test_dataset_snapshots_are_versioned_and_survive_item_changes(tenant):
    dataset = await make_dataset(tenant)
    item = (
        await tenant.client.post(
            f"/v1/datasets/{dataset['id']}/items",
            json={
                "items": [
                    {
                        "input": {"q": "original"},
                        "expected_output": "original answer",
                        "metadata": {"source": "test"},
                    }
                ]
            },
        )
    ).json()[0]

    snapshot_res = await tenant.client.post(f"/v1/datasets/{dataset['id']}/snapshots")
    assert snapshot_res.status_code == 201, snapshot_res.text
    snapshot = snapshot_res.json()
    assert snapshot["version"] == 1
    assert snapshot["item_count"] == 1

    update = await tenant.client.patch(
        f"/v1/dataset-items/{item['id']}",
        json={"input": {"q": "edited"}, "expected_output": "edited answer"},
    )
    assert update.status_code == 200
    assert (await tenant.client.delete(f"/v1/dataset-items/{item['id']}")).status_code == 204

    async with engine.begin() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT source_item_id, input::text, expected_output::text, metadata::text "
                    "FROM dataset_snapshot_items WHERE snapshot_id = :id"
                ),
                {"id": snapshot["id"]},
            )
        ).one()
    assert str(row.source_item_id) == item["id"]
    assert json.loads(row[1]) == {"q": "original"}
    assert json.loads(row[2]) == "original answer"
    assert json.loads(row[3]) == {"source": "test"}

    run_res = await tenant.client.post(
        "/v1/eval-runs",
        json=run_body(dataset["id"], snapshot_id=snapshot["id"]),
    )
    assert run_res.status_code == 201, run_res.text
    assert run_res.json()["snapshot_id"] == snapshot["id"]
    assert run_res.json()["total"] == 1

    next_snapshot = await tenant.client.post(f"/v1/datasets/{dataset['id']}/snapshots")
    assert next_snapshot.status_code == 201
    assert next_snapshot.json()["version"] == 2
    assert next_snapshot.json()["item_count"] == 0


async def test_snapshot_creation_and_run_pinning_are_tenant_scoped(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    await mine.client.post(
        f"/v1/datasets/{dataset['id']}/items",
        json={"items": [{"input": {"q": "x"}, "expected_output": "a"}]},
    )
    snapshot = (
        await mine.client.post(f"/v1/datasets/{dataset['id']}/snapshots")
    ).json()

    assert (
        await theirs.client.post(f"/v1/datasets/{dataset['id']}/snapshots")
    ).status_code == 404
    own_dataset = await make_dataset_with_items(theirs)
    foreign_snapshot_run = await theirs.client.post(
        "/v1/eval-runs",
        json=run_body(own_dataset["id"], snapshot_id=snapshot["id"]),
    )
    assert foreign_snapshot_run.status_code == 404


# ---- promotion --------------------------------------------------------------


async def test_promote_copies_trace_payloads_into_items(tenant):
    dataset = await make_dataset(tenant)
    trace_id = await insert_trace(tenant.project_id)

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]}
    )
    assert res.status_code == 200
    assert res.json() == {"promoted": 1, "skipped": 0}

    items = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["items"]
    assert items[0]["input"] == {"q": "why"}
    assert items[0]["expected_output"] == "because"
    assert items[0]["source_trace_id"] == trace_id
    # Provenance is copied, so it survives retention deleting the trace.
    assert items[0]["metadata"]["promoted_from_trace"] == trace_id
    # The recorded output is kept apart from the reference it will be graded
    # against, or rescore grades a value with itself (ADR-0018).
    assert items[0]["metadata"]["recorded_output"] == "because"
    assert items[0]["metadata"]["expected_output_edited"] is False


async def test_promotion_metadata_cannot_be_shadowed_by_the_customers_own(tenant):
    """A trace whose own metadata carries `recorded_output` must not be able to
    displace the real one — Anvil's keys are written last."""
    trace_id = await insert_trace(tenant.project_id)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE traces SET metadata = CAST(:m AS jsonb) WHERE id = CAST(:id AS uuid)"
            ),
            {"m": '{"recorded_output": "spoofed", "promoted_from_trace": "nonsense"}', "id": trace_id},
        )

    dataset = await make_dataset(tenant)
    await tenant.client.post(f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]})

    meta = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["items"][0][
        "metadata"
    ]
    assert meta["recorded_output"] == "because"
    assert meta["promoted_from_trace"] == trace_id


async def test_editing_the_expected_output_marks_it_edited(tenant):
    """A rescore run reads this to tell a real reference from a copy of the
    output it is about to grade (ADR-0018)."""
    dataset = await make_dataset(tenant)
    trace_id = await insert_trace(tenant.project_id)
    await tenant.client.post(f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]})
    item = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["items"][0]
    assert item["metadata"]["expected_output_edited"] is False

    res = await tenant.client.patch(
        f"/v1/dataset-items/{item['id']}", json={"expected_output": "a better answer"}
    )
    assert res.status_code == 200
    assert res.json()["metadata"]["expected_output_edited"] is True
    # The recorded output is untouched by editing the reference.
    assert res.json()["metadata"]["recorded_output"] == "because"


async def test_editing_input_alone_does_not_mark_the_expected_output_edited(tenant):
    dataset = await make_dataset(tenant)
    trace_id = await insert_trace(tenant.project_id)
    await tenant.client.post(f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]})
    item = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["items"][0]

    res = await tenant.client.patch(f"/v1/dataset-items/{item['id']}", json={"input": {"q": "new"}})
    assert res.json()["metadata"]["expected_output_edited"] is False


async def test_promoting_the_same_trace_twice_is_a_noop(tenant):
    """The button must be safe to double-click."""
    dataset = await make_dataset(tenant)
    trace_id = await insert_trace(tenant.project_id)

    first = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]}
    )
    second = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]}
    )
    assert first.json()["promoted"] == 1
    assert second.json() == {"promoted": 0, "skipped": 1}
    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}")).json()["item_count"] == 1


async def test_promoting_another_tenants_trace_skips_it_rather_than_failing_the_batch(
    tenant_factory,
):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    ours = await insert_trace(mine.project_id)
    foreign = await insert_trace(theirs.project_id)

    res = await mine.client.post(
        f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [ours, foreign]}
    )
    assert res.status_code == 200
    assert res.json() == {"promoted": 1, "skipped": 1}


# ---- session promotion -------------------------------------------------------


async def test_promote_session_packs_turns_in_chronological_order(tenant):
    dataset = await make_dataset(tenant)
    base = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    # Insert out of order so ordering must come from `started_at`, not insertion.
    later = await insert_trace(
        tenant.project_id,
        session_id="sess-1",
        started_at=base.replace(minute=10),
        input_json='{"q": "follow-up"}',
        output_json='"final answer"',
    )
    await insert_trace(
        tenant.project_id,
        session_id="sess-1",
        started_at=base,
        input_json='{"q": "first"}',
        output_json='"first answer"',
    )
    await insert_trace(
        tenant.project_id,
        session_id="sess-1",
        started_at=base.replace(minute=5),
        input_json='{"q": "second"}',
        output_json='"second answer"',
    )
    # Another session must not be mixed in.
    await insert_trace(
        tenant.project_id,
        session_id="other-session",
        started_at=base.replace(minute=3),
    )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "sess-1"},
    )
    assert res.status_code == 201, res.text
    item = res.json()
    assert item["input"] == {
        "turns": [
            {"input": {"q": "first"}, "output": "first answer"},
            {"input": {"q": "second"}, "output": "second answer"},
            {"input": {"q": "follow-up"}},
        ]
    }
    assert item["expected_output"] == "final answer"
    assert item["metadata"]["recorded_output"] == "final answer"
    assert item["metadata"]["expected_output_edited"] is False
    assert item["metadata"]["promoted_from_session"] == "sess-1"
    assert item["metadata"]["promoted_from_trace"] == later
    assert item["source_trace_id"] == later
    assert item["dataset_id"] == dataset["id"]
    listed = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()
    assert listed["total"] == 1
    assert len(listed["items"][0]["input"]["turns"]) == 3


async def test_promote_session_uses_trace_id_as_deterministic_tie_breaker(tenant):
    dataset = await make_dataset(tenant)
    started = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    await insert_trace(
        tenant.project_id,
        trace_id="00000000-0000-0000-0000-000000000001",
        session_id="tie",
        started_at=started,
        input_json='{"q": "a"}',
        output_json='"a"',
    )
    second = await insert_trace(
        tenant.project_id,
        trace_id="00000000-0000-0000-0000-000000000002",
        session_id="tie",
        started_at=started,
        input_json='{"q": "b"}',
        output_json='"b"',
    )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "tie"},
    )
    assert res.status_code == 201, res.text
    assert [t["input"] for t in res.json()["input"]["turns"]] == [{"q": "a"}, {"q": "b"}]
    assert res.json()["metadata"]["recorded_output"] == "b"
    assert res.json()["source_trace_id"] == second


async def test_promote_session_accepts_explicit_expected_output(tenant):
    dataset = await make_dataset(tenant)
    await insert_trace(
        tenant.project_id,
        session_id="sess-ref",
        output_json='"recorded"',
    )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "sess-ref", "expected_output": "human reference"},
    )
    assert res.status_code == 201, res.text
    item = res.json()
    assert item["expected_output"] == "human reference"
    assert item["metadata"]["recorded_output"] == "recorded"
    assert item["metadata"]["expected_output_edited"] is True


async def test_promote_session_accepts_explicit_null_expected_output(tenant):
    dataset = await make_dataset(tenant)
    await insert_trace(
        tenant.project_id,
        session_id="sess-null-ref",
        output_json='"recorded"',
    )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "sess-null-ref", "expected_output": None},
    )
    assert res.status_code == 201, res.text
    item = res.json()
    assert item["expected_output"] is None
    assert item["metadata"]["expected_output_edited"] is True
    assert item["metadata"]["recorded_output"] == "recorded"


async def test_promote_session_from_another_projects_dataset_is_404(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    await insert_trace(mine.project_id, session_id="sess-1")

    res = await theirs.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "sess-1"},
    )
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"
    assert (await mine.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["total"] == 0


async def test_promote_session_with_no_traces_in_project_is_404(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    await insert_trace(theirs.project_id, session_id="foreign-session")

    for session_id in ("unknown-session", "foreign-session"):
        res = await mine.client.post(
            f"/v1/datasets/{dataset['id']}/items/from-session",
            json={"session_id": session_id},
        )
        assert res.status_code == 404, session_id
        assert res.json()["error"]["code"] == "not_found"
        assert "foreign" not in res.text
    assert (await mine.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["total"] == 0


async def test_promote_session_mixed_project_traces_do_not_leak(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    shared = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    ours = await insert_trace(
        mine.project_id,
        session_id="shared-session",
        started_at=shared,
        input_json='{"q": "mine"}',
        output_json='"my output"',
    )
    await insert_trace(
        theirs.project_id,
        session_id="shared-session",
        started_at=shared.replace(minute=1),
        input_json='{"q": "theirs"}',
        output_json='"secret output"',
    )

    res = await mine.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "shared-session"},
    )
    assert res.status_code == 201, res.text
    item = res.json()
    assert item["input"] == {"turns": [{"input": {"q": "mine"}}]}
    assert item["metadata"]["recorded_output"] == "my output"
    assert item["source_trace_id"] == ours
    assert "theirs" not in res.text and "secret" not in res.text


async def test_promote_session_handles_missing_payloads(tenant):
    dataset = await make_dataset(tenant)
    await insert_trace(
        tenant.project_id,
        session_id="sess-empty-payload",
        input_json="null",
        output_json="null",
    )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "sess-empty-payload"},
    )
    assert res.status_code == 201, res.text
    item = res.json()
    assert item["input"] == {"turns": [{"input": None}]}
    assert item["expected_output"] is None
    assert item["metadata"]["recorded_output"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"session_id": ""},
        {"session_id": None},
        {"session_id": 123},
        {"session_id": "s" * 257},
    ],
)
async def test_promote_session_rejects_missing_or_malformed_request(tenant, body):
    dataset = await make_dataset(tenant)
    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session", json=body
    )
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "invalid_request"
    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["total"] == 0


async def test_promote_session_omits_final_output_from_input_turns(tenant):
    dataset = await make_dataset(tenant)
    base = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    await insert_trace(
        tenant.project_id,
        session_id="sess-leak",
        started_at=base,
        input_json='{"q": "first"}',
        output_json='"first answer"',
    )
    await insert_trace(
        tenant.project_id,
        session_id="sess-leak",
        started_at=base.replace(minute=5),
        input_json='{"q": "follow-up"}',
        output_json='"final answer"',
    )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "sess-leak"},
    )
    assert res.status_code == 201, res.text
    turns = res.json()["input"]["turns"]
    assert turns[0] == {"input": {"q": "first"}, "output": "first answer"}
    assert turns[-1] == {"input": {"q": "follow-up"}}
    assert "output" not in turns[-1]
    assert res.json()["metadata"]["recorded_output"] == "final answer"


async def test_promote_session_rejects_oversized_session(tenant, monkeypatch):
    from datetime import timedelta

    from anvil_api.routers import datasets as datasets_router

    monkeypatch.setattr(datasets_router, "MAX_SESSION_TRACES", 2, raising=False)
    dataset = await make_dataset(tenant)
    base = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    for i in range(3):
        await insert_trace(
            tenant.project_id,
            session_id="big-session",
            started_at=base + timedelta(minutes=i),
            input_json=f'{{"q": "turn {i}"}}',
            output_json=f'"answer {i}"',
        )

    res = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items/from-session",
        json={"session_id": "big-session"},
    )
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "session_too_large"
    assert "turn limit" in res.json()["error"]["message"]
    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["total"] == 0


async def test_promote_session_requires_authentication(client):
    res = await client.post(
        f"/v1/datasets/{uuid.uuid4()}/items/from-session",
        json={"session_id": "sess-1"},
    )
    assert res.status_code == 401


# ---- eval runs & spend guards ----------------------------------------------


async def test_create_eval_run_queues_it(tenant):
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))
    assert res.status_code == 201, res.text
    run = res.json()
    assert run["status"] == "queued"
    assert run["total"] == 3
    assert run["progress"] == 0


async def test_empty_dataset_is_rejected(tenant):
    dataset = await make_dataset(tenant)
    res = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "empty_dataset"


async def test_generate_mode_requires_a_target_model(tenant):
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post(
        "/v1/eval-runs", json=run_body(dataset["id"], target={"mode": "generate"})
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "target_model_required"


async def test_dataset_over_max_eval_items_is_refused(tenant, monkeypatch):
    """Spend guard 1: judge calls burn credits, so run size is bounded."""
    from anvil_api.config import get_settings

    monkeypatch.setattr(get_settings(), "max_eval_items", 2, raising=False)
    dataset = await make_dataset_with_items(tenant, n=3)

    res = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "dataset_too_large"


async def test_too_many_concurrent_runs_is_429(tenant, monkeypatch):
    """Spend guard 2: a mistyped loop hits a wall at the API, not the wallet."""
    from anvil_api.config import get_settings

    monkeypatch.setattr(get_settings(), "max_concurrent_runs", 1, raising=False)
    dataset = await make_dataset_with_items(tenant)

    assert (await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).status_code == 201
    second = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "too_many_runs"


async def test_cancel_moves_a_queued_run_to_cancelled(tenant):
    dataset = await make_dataset_with_items(tenant)
    run = (await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()

    res = await tenant.client.post(f"/v1/eval-runs/{run['id']}/cancel")
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"

    # Cancelling a terminal run is a conflict, not a silent no-op.
    assert (await tenant.client.post(f"/v1/eval-runs/{run['id']}/cancel")).status_code == 409


async def test_project_scoped_cancel(tenant):
    dataset = await make_dataset_with_items(tenant)
    run = (await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()
    url = f"/v1/projects/{tenant.project_id}/eval-runs/{run['id']}/cancel"

    res = await tenant.client.post(url)
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"

    again = await tenant.client.post(url)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "run_not_cancellable"


async def test_project_scoped_cancel_is_tenant_isolated(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset_with_items(mine)
    run = (await mine.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()

    # Their session on my project, and my run id under their own project.
    for project_id in (mine.project_id, theirs.project_id):
        url = f"/v1/projects/{project_id}/eval-runs/{run['id']}/cancel"
        assert (await theirs.client.post(url)).status_code == 404

    assert (await mine.client.get(f"/v1/eval-runs/{run['id']}")).json()["status"] == "queued"


async def test_run_list_and_results_are_tenant_scoped(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset_with_items(mine)
    run = (await mine.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()

    listed = await mine.client.get(f"/v1/projects/{mine.project_id}/eval-runs")
    assert [r["id"] for r in listed.json()] == [run["id"]]

    assert (await theirs.client.get(f"/v1/eval-runs/{run['id']}")).status_code == 404
    assert (await theirs.client.get(f"/v1/eval-runs/{run['id']}/results")).status_code == 404
    assert (await theirs.client.post(f"/v1/eval-runs/{run['id']}/cancel")).status_code == 404
    assert (await theirs.client.get(f"/v1/projects/{mine.project_id}/eval-runs")).status_code == 404


async def test_results_page_is_empty_before_the_worker_runs(tenant):
    dataset = await make_dataset_with_items(tenant)
    run = (await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()

    body = (await tenant.client.get(f"/v1/eval-runs/{run['id']}/results")).json()
    assert body == {"items": [], "total": 0}


async def test_deleting_a_dataset_with_runs_is_refused(tenant):
    dataset = await make_dataset_with_items(tenant)
    await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))

    res = await tenant.client.delete(f"/v1/datasets/{dataset['id']}")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "dataset_in_use"


async def test_delete_completed_eval_run_cleans_results_but_keeps_dataset(tenant):
    dataset = await make_dataset_with_items(tenant, n=1)
    run = (await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()
    item = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["items"][0]

    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET status = 'completed' WHERE id = :id"),
            {"id": run["id"]},
        )
        await conn.execute(
            text("INSERT INTO eval_results (id, run_id, item_id) VALUES (:id, :run, :item)"),
            {"id": uuid.uuid4(), "run": run["id"], "item": item["id"]},
        )

    deleted = await tenant.client.delete(
        f"/v1/projects/{tenant.project_id}/eval-runs/{run['id']}"
    )
    assert deleted.status_code == 204, deleted.text
    assert (
        await tenant.client.get(f"/v1/eval-runs/{run['id']}")
    ).status_code == 404
    assert (
        await tenant.client.get(f"/v1/eval-runs/{run['id']}/results")
    ).status_code == 404
    async with engine.begin() as conn:
        result_count = await conn.scalar(
            text("SELECT count(*) FROM eval_results WHERE run_id = :id"),
            {"id": run["id"]},
        )
    assert result_count == 0
    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}")).status_code == 200
    assert (await tenant.client.get(f"/v1/datasets/{dataset['id']}")).json()["item_count"] == 1


async def test_delete_queued_or_running_eval_run_returns_conflict(tenant):
    dataset = await make_dataset_with_items(tenant, n=1)
    for status in ("queued", "running"):
        run = (await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"]))).json()
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE eval_runs SET status = :status WHERE id = :id"),
                {"status": status, "id": run["id"]},
            )

        deleted = await tenant.client.delete(
            f"/v1/projects/{tenant.project_id}/eval-runs/{run['id']}"
        )
        assert deleted.status_code == 409
        assert deleted.json()["error"]["code"] == "run_active"
        assert (await tenant.client.get(f"/v1/eval-runs/{run['id']}")).status_code == 200


async def test_delete_eval_run_is_scoped_to_the_project_and_tenant(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    my_dataset = await make_dataset_with_items(mine, n=1)
    their_dataset = await make_dataset_with_items(theirs, n=1)
    my_run = (
        await mine.client.post("/v1/eval-runs", json=run_body(my_dataset["id"]))
    ).json()
    their_run = (
        await theirs.client.post("/v1/eval-runs", json=run_body(their_dataset["id"]))
    ).json()

    assert (
        await mine.client.delete(
            f"/v1/projects/{mine.project_id}/eval-runs/{their_run['id']}"
        )
    ).status_code == 404
    assert (
        await theirs.client.delete(
            f"/v1/projects/{mine.project_id}/eval-runs/{my_run['id']}"
        )
    ).status_code == 404
    assert (
        await mine.client.delete(
            f"/v1/projects/{mine.project_id}/eval-runs/{uuid.uuid4()}"
        )
    ).status_code == 404
    assert (
        await mine.client.delete(
            f"/v1/projects/{uuid.uuid4()}/eval-runs/{my_run['id']}"
        )
    ).status_code == 404


# ---- grader catalog ---------------------------------------------------------


async def test_graders_endpoint_drives_the_ui_picker(tenant):
    res = await tenant.client.get("/v1/graders")
    assert res.status_code == 200
    graders = res.json()
    names = {g["name"] for g in graders}
    assert {"valid_json", "exact_match", "accuracy", "hallucination"} <= names
    for grader in graders:
        assert grader["kind"] in ("deterministic", "judge")
        assert grader["config_schema"]["type"] == "object"


async def test_graders_endpoint_requires_a_session(client):
    assert (await client.get("/v1/graders")).status_code == 401


# ---- grader config validation ----------------------------------------------


async def test_invalid_grader_config_is_refused_at_creation(tenant):
    """`contains` with no `value` searches for the empty string, which every
    output contains — the run would complete with a confident 1.0 having
    measured nothing. A silent pass is worse than a failure, so it 400s."""
    dataset = await make_dataset_with_items(tenant)

    res = await tenant.client.post(
        "/v1/eval-runs",
        json=run_body(dataset["id"], graders=[{"name": "contains", "config": {}}]),
    )
    assert res.status_code == 400, res.text
    assert res.json()["error"]["code"] == "invalid_grader_config"


async def test_a_misspelled_config_key_is_refused(tenant):
    """The catalog sets additionalProperties:false, so `text` instead of
    `value` is caught rather than silently ignored."""
    dataset = await make_dataset_with_items(tenant)

    res = await tenant.client.post(
        "/v1/eval-runs",
        json=run_body(
            dataset["id"], graders=[{"name": "contains", "config": {"text": "sorry"}}]
        ),
    )
    assert res.status_code == 400
    assert "contains" in res.json()["error"]["message"]


async def test_a_valid_grader_config_is_accepted(tenant):
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post(
        "/v1/eval-runs",
        json=run_body(
            dataset["id"], graders=[{"name": "contains", "config": {"value": "sorry"}}]
        ),
    )
    assert res.status_code == 201, res.text


@pytest.mark.parametrize(
    ("config", "status"),
    [
        ({"rubric": "Be correct."}, 201),
        ({"rubric": "Be correct.", "model": "gpt-4o"}, 201),
        ({"rubric": "Be correct.", "threshold": 0}, 201),
        ({"rubric": "Be correct.", "threshold": 0.5}, 201),
        ({"rubric": "Be correct.", "threshold": 1}, 201),
        ({"rubric": "Be correct.", "threshold": -0.1}, 400),
        ({"rubric": "Be correct.", "threshold": 1.1}, 400),
        ({"rubric": "Be correct.", "threshold": "0.5"}, 400),
        ({}, 400),
        ({"rubric": ""}, 400),
        ({"rubric": "Be correct.", "samples": 3}, 400),
    ],
)
async def test_an_eval_run_validates_the_pairwise_judge_config(tenant, config, status):
    dataset = await make_dataset_with_items(tenant)
    graders = [{"name": "pairwise_judge", "config": config}]
    res = await tenant.client.post("/v1/eval-runs", json=run_body(dataset["id"], graders=graders))
    assert res.status_code == status, res.text
    if status == 400:
        assert res.json()["error"]["code"] == "invalid_grader_config"


async def test_an_unknown_grader_is_not_config_validated(tenant):
    """It may be a plugin installed only in the worker image, whose schema the
    API cannot see. Accepted with a warning; a grader the worker can't resolve
    fails at the item level, which is already a supported outcome."""
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post(
        "/v1/eval-runs",
        json=run_body(
            dataset["id"],
            graders=[{"name": "house_style", "config": {"anything": True}}],
        ),
    )
    assert res.status_code == 201, res.text


async def test_list_dataset_items_filters_by_query_and_edited_status(tenant, tenant_factory):
    dataset = await make_dataset(tenant, name="Filter set")
    t1 = await insert_trace(
        tenant.project_id,
        input_json='{"q": "reset password"}',
        output_json='"click forgot password"',
    )
    t2 = await insert_trace(
        tenant.project_id,
        input_json='{"q": "billing invoice"}',
        output_json='"download pdf"',
    )
    promote = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/promote",
        json={"trace_ids": [t1, t2]},
    )
    assert promote.status_code == 200

    # Add a manual item (no expected_output_edited key in metadata)
    manual = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items",
        json={"items": [{"input": {"q": "refund policy"}, "expected_output": "30 days"}]},
    )
    assert manual.status_code == 201

    all_items = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()
    assert all_items["total"] == 3
    by_trace = {item["source_trace_id"]: item for item in all_items["items"]}

    # Mark t1's expected_output as edited
    patch = await tenant.client.patch(
        f"/v1/dataset-items/{by_trace[t1]['id']}",
        json={"expected_output": "use reset link"},
    )
    assert patch.status_code == 200

    # Text search matches input or expected_output case-insensitively
    q_res = (
        await tenant.client.get(f"/v1/datasets/{dataset['id']}/items", params={"q": "BILLING"})
    ).json()
    assert q_res["total"] == 1
    assert q_res["items"][0]["source_trace_id"] == t2

    # Edited filter
    edited_res = (
        await tenant.client.get(f"/v1/datasets/{dataset['id']}/items", params={"edited": "true"})
    ).json()
    assert edited_res["total"] == 1
    assert edited_res["items"][0]["source_trace_id"] == t1

    # Unedited filter includes both promoted unedited (t2) and manual items
    unedited_res = (
        await tenant.client.get(f"/v1/datasets/{dataset['id']}/items", params={"edited": "false"})
    ).json()
    assert unedited_res["total"] == 2
    assert t1 not in {i["source_trace_id"] for i in unedited_res["items"]}

    # Combined q + edited + pagination
    combo_res = (
        await tenant.client.get(
            f"/v1/datasets/{dataset['id']}/items",
            params={"q": "days", "edited": "false", "limit": 1, "offset": 0},
        )
    ).json()
    assert combo_res["total"] == 1
    assert combo_res["items"][0]["expected_output"] == "30 days"

    # Tenancy remains 404 with filters
    other = await tenant_factory()
    assert (
        await other.client.get(
            f"/v1/datasets/{dataset['id']}/items", params={"q": "reset", "edited": "true"}
        )
    ).status_code == 404


async def test_power_estimate_unpaired_paired_binary_and_floor(tenant):
    url = f"/v1/projects/{tenant.project_id}/evals/power-estimate"

    unpaired = await tenant.client.get(
        url, params={"mde": 0.1, "baseline_std": 1.0}
    )
    assert unpaired.status_code == 200, unpaired.text
    body = unpaired.json()
    assert body["required_n"] == 1570
    assert body["mode"] == "unpaired"
    assert "per group" in body["note"]

    paired = await tenant.client.get(
        url, params={"mde": 0.1, "baseline_std": 1.0, "correlation": 0.5}
    )
    assert paired.json()["required_n"] == 785
    assert paired.json()["mode"] == "paired"

    binary = await tenant.client.get(
        url, params={"mde": 0.1, "baseline_rate": 0.5}
    )
    assert binary.json()["required_n"] == 393
    assert binary.json()["baseline_std"] == 0.5

    floored = await tenant.client.get(
        url, params={"mde": 1.0, "baseline_std": 0.1}
    )
    assert floored.json()["required_n"] == 30


async def test_power_estimate_validates_params_and_tenancy(tenant, tenant_factory):
    url = f"/v1/projects/{tenant.project_id}/evals/power-estimate"
    bad_params = [
        {"mde": 0, "baseline_std": 1.0},
        {"mde": 1.1, "baseline_std": 1.0},
        {"mde": 0.1},
        {"mde": 0.1, "baseline_std": 1.0, "baseline_rate": 0.5},
        {"mde": 0.1, "baseline_std": 1.0, "alpha": 0},
        {"mde": 0.1, "baseline_std": 1.0, "power": 1},
        {"mde": 0.1, "baseline_std": 1.0, "correlation": 1},
    ]
    for params in bad_params:
        res = await tenant.client.get(url, params=params)
        assert res.status_code == 422, params

    other = await tenant_factory()
    cross_tenant = await other.client.get(
        url, params={"mde": 0.1, "baseline_std": 1.0}
    )
    assert cross_tenant.status_code == 404


async def test_dataset_item_human_verdict_and_score_crud_validation_and_tenancy(
    tenant, tenant_factory
):
    dataset = await make_dataset(tenant)
    other_dataset = await make_dataset(tenant, name="Other set")
    created = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items",
        json={"items": [{"input": {"q": "hello"}, "expected_output": "hi"}]},
    )
    assert created.status_code == 201, created.text
    item = created.json()[0]
    assert item["human_verdict"] is None
    assert item["human_score"] is None

    # Update via PATCH /v1/datasets/{dataset_id}/items/{item_id}
    patched = await tenant.client.patch(
        f"/v1/datasets/{dataset['id']}/items/{item['id']}",
        json={"human_verdict": "pass", "human_score": 0.85},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["human_verdict"] == "pass"
    assert body["human_score"] == 0.85

    # Returned in list items
    listed = await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["human_verdict"] == "pass"
    assert listed.json()["items"][0]["human_score"] == 0.85

    # Clear back to null via existing PATCH /v1/dataset-items/{item_id}
    cleared = await tenant.client.patch(
        f"/v1/dataset-items/{item['id']}",
        json={"human_verdict": None, "human_score": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["human_verdict"] is None
    assert cleared.json()["human_score"] is None

    # Validation: 422 on invalid verdict or out-of-range score
    for payload in [
        {"human_verdict": "maybe"},
        {"human_score": -0.01},
        {"human_score": 1.01},
    ]:
        res = await tenant.client.patch(
            f"/v1/datasets/{dataset['id']}/items/{item['id']}", json=payload
        )
        assert res.status_code == 422, (payload, res.text)

    # Wrong dataset returns 404
    wrong_ds = await tenant.client.patch(
        f"/v1/datasets/{other_dataset['id']}/items/{item['id']}",
        json={"human_verdict": "fail"},
    )
    assert wrong_ds.status_code == 404

    # Cross-tenant returns 404
    other = await tenant_factory()
    cross = await other.client.patch(
        f"/v1/datasets/{dataset['id']}/items/{item['id']}",
        json={"human_verdict": "fail"},
    )
    assert cross.status_code == 404


async def test_dataset_clone_copies_human_verdict_and_score(tenant):
    dataset = await make_dataset(tenant)
    created = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/items",
        json={
            "items": [
                {
                    "input": {"q": "hello"},
                    "expected_output": "hi",
                    "human_verdict": "fail",
                    "human_score": 0.2,
                }
            ]
        },
    )
    assert created.status_code == 201, created.text
    cloned = await tenant.client.post(
        f"/v1/datasets/{dataset['id']}/clone", json={"name": "Cloned set"}
    )
    assert cloned.status_code == 201, cloned.text
    items = (await tenant.client.get(f"/v1/datasets/{cloned.json()['id']}/items")).json()["items"]
    assert len(items) == 1
    assert items[0]["human_verdict"] == "fail"
    assert items[0]["human_score"] == 0.2
