"""Import contracts at the authenticated API boundary."""

import asyncio
import json

import pytest
from anvil_api.services.dataset_import import MAX_IMPORT_BYTES, MAX_IMPORT_ROWS

from .conftest import requires_services
from .test_datasets import make_dataset

pytestmark = requires_services


def import_path(tenant, dataset, *, format="jsonl", deduplicate=False):
    return (
        f"/v1/projects/{tenant.project_id}/datasets/{dataset['id']}/items/import"
        f"?format={format}&deduplicate={str(deduplicate).lower()}"
    )


async def test_jsonl_reports_bad_rows_and_keeps_both_outputs(tenant):
    dataset = await make_dataset(tenant)
    content = "\n".join([
        json.dumps({
            "input": {"q": "why"},
            "expected_output": "reference",
            "metadata": {"recorded_output": "observed"},
        }),
        "",
        '{"metadata": "wrong type", "input": {}}',
        "{malformed}",
        '{"input": "\\u0000"}',
        '{"input": 1e309}',
        '{"input": "second"}',
    ])
    result = await tenant.client.post(import_path(tenant, dataset), content=content)
    assert result.status_code == 201, result.text
    body = result.json()
    assert body["imported"] == 2
    assert body["duplicates"] == 0
    assert [error["row"] for error in body["errors"]] == [3, 4, 5, 6]

    response = await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")
    item = next(item for item in response.json()["items"] if item["input"] == {"q": "why"})
    assert item["expected_output"] == "reference"
    assert item["metadata"]["recorded_output"] == "observed"


async def test_csv_handles_utf8_bom_multiline_text_and_bad_columns(tenant):
    dataset = await make_dataset(tenant)
    csv = '\ufeffinput,expected_output,metadata\r\n"line one\nline two",answer,"{""kind"":""gold""}"\r\n'
    csv += "too,few\r\nsecond,answer,{}\r\n"
    result = await tenant.client.post(import_path(tenant, dataset, format="csv"), content=csv)
    assert result.status_code == 201, result.text
    assert result.json() == {
        "imported": 2,
        "duplicates": 0,
        "errors": [{"row": 4, "message": "Column count does not match the header"}],
    }
    response = await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")
    assert {item["input"] for item in response.json()["items"]} == {"line one\nline two", "second"}


async def test_optional_deduplication_keeps_distinct_references(tenant):
    dataset = await make_dataset(tenant)
    duplicate = '{"input":{"a":1,"b":2}}'
    created = await tenant.client.post(import_path(tenant, dataset), content=duplicate)
    assert created.status_code == 201, created.text
    content = '\n'.join((duplicate, '{"input":{"b":2,"a":1.0}}', '{"input":{"a":1,"b":2},"expected_output":"new"}'))
    result = await tenant.client.post(import_path(tenant, dataset, deduplicate=True), content=content)
    assert result.status_code == 201, result.text
    assert result.json() == {"imported": 1, "duplicates": 2, "errors": []}

    new = '{"input": "another"}'
    result = await tenant.client.post(import_path(tenant, dataset, deduplicate=True), content=f"{new}\n{new}")
    assert result.status_code == 201, result.text
    assert result.json() == {"imported": 1, "duplicates": 1, "errors": []}


async def test_concurrent_imports_check_duplicates_after_acquiring_the_lock(tenant):
    dataset = await make_dataset(tenant)
    path = import_path(tenant, dataset, deduplicate=True)
    responses = await asyncio.gather(*[
        tenant.client.post(path, content='{"input": "same"}') for _ in range(2)
    ])
    assert all(r.status_code == 201 for r in responses), [r.text for r in responses]
    assert sorted(r.json()["imported"] for r in responses) == [0, 1]


async def test_import_checks_project_and_dataset_ownership(tenant_factory):
    first, second = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(first)
    for path in [
        import_path(first, dataset),
        import_path(second, dataset),
    ]:
        response = await second.client.post(path, content='{"input":1}')
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(("format", "data", "status"), [
    ("jsonl", b"x" * (MAX_IMPORT_BYTES + 1), 413),
    ("jsonl", b'{"input":1}\n' * (MAX_IMPORT_ROWS + 1), 422),
    ("jsonl", b"\xff", 422),
    ("csv", b'input\nfirst\n"unterminated', 422),
    ("csv", b"unknown\nfirst", 422),
], ids=[
    "jsonl-payload-too-large",
    "jsonl-too-many-rows",
    "jsonl-invalid-utf8",
    "csv-malformed-quoting",
    "csv-unknown-column",
])
async def test_import_rejects_invalid_files_without_writing(tenant, format, data, status):
    dataset = await make_dataset(tenant)
    response = await tenant.client.post(import_path(tenant, dataset, format=format), content=data)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == (
        "payload_too_large" if status == 413 else "invalid_import"
    )
    response = await tenant.client.get(f"/v1/datasets/{dataset['id']}")
    assert response.json()["item_count"] == 0
