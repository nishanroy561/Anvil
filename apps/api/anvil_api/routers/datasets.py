"""Dataset CRUD, items, and trace promotion (plan/evaluation.md §1)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import (
    Integer,
    Text,
    cast,
    column,
    delete,
    func,
    insert,
    literal,
    or_,
    select,
    values,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ..auth import Caller, current_caller
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import (
    Dataset,
    DatasetItem,
    DatasetSnapshot,
    DatasetSnapshotItem,
    EvalRun,
    EvalSchedule,
    Trace,
)
from ..schemas.evaluation import (
    DatasetClone,
    DatasetCreate,
    DatasetImportResult,
    DatasetItemIn,
    DatasetItemOut,
    DatasetItemPage,
    DatasetItemsCreate,
    DatasetItemUpdate,
    DatasetOut,
    DatasetSnapshotOut,
    DatasetUpdate,
    PromoteRequest,
    PromoteResult,
    SessionPromoteRequest,
)
from ..services.dataset_import import ImportFormat, parse_import, read_import

router = APIRouter(prefix="/v1", tags=["datasets"])

# A session is promoted into one dataset item, so loading an unbounded number
# of traces would put the whole session in memory and in that item's JSON.
# Fetch one more than this to detect an oversized session instead of silently
# truncating it.
MAX_SESSION_TRACES = 500


async def owned_dataset(dataset_id: uuid.UUID, caller: Caller, session: AsyncSession) -> Dataset:
    dataset = await session.get(Dataset, dataset_id)
    if dataset is None:
        raise NOT_FOUND
    await owned_project(dataset.project_id, caller, session)
    return dataset


def _item_out(item: DatasetItem) -> DatasetItemOut:
    return DatasetItemOut(
        id=item.id,
        dataset_id=item.dataset_id,
        input=item.input,
        expected_output=item.expected_output,
        metadata=item.meta,
        source_trace_id=item.source_trace_id,
        human_verdict=item.human_verdict,
        human_score=float(item.human_score) if item.human_score is not None else None,
    )


async def _apply_item_update(
    item: DatasetItem, body: DatasetItemUpdate, session: AsyncSession
) -> DatasetItemOut:
    fields = body.model_dump(exclude_unset=True)
    if "input" in fields:
        item.input = fields["input"]
    if "metadata" in fields:
        item.meta = fields["metadata"]
    if "expected_output" in fields:
        item.expected_output = fields["expected_output"]
        # Applied after `metadata` so an explicit metadata write can't undo it,
        # and reassigned rather than mutated so SQLAlchemy sees the JSONB change.
        # This is what tells a rescore run the reference is now a real reference
        # and not just a copy of the output (ADR-0018).
        item.meta = {**(item.meta or {}), "expected_output_edited": True}
    if "human_verdict" in fields:
        item.human_verdict = fields["human_verdict"]
    if "human_score" in fields:
        item.human_score = fields["human_score"]
    await session.commit()
    await session.refresh(item)
    return _item_out(item)


async def _item_counts(session: AsyncSession, dataset_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not dataset_ids:
        return {}
    rows = await session.execute(
        select(DatasetItem.dataset_id, func.count())
        .where(DatasetItem.dataset_id.in_(dataset_ids))
        .group_by(DatasetItem.dataset_id)
    )
    return {dataset_id: count for dataset_id, count in rows}


async def _last_run_times(
    session: AsyncSession, dataset_ids: list[uuid.UUID]
) -> dict[uuid.UUID, datetime]:
    if not dataset_ids:
        return {}
    rows = await session.execute(
        select(EvalRun.dataset_id, func.max(EvalRun.started_at))
        .where(
            EvalRun.dataset_id.in_(dataset_ids),
            EvalRun.started_at.is_not(None),
        )
        .group_by(EvalRun.dataset_id)
    )
    return {dataset_id: last_run_at for dataset_id, last_run_at in rows}


def _out(
    dataset: Dataset,
    item_count: int,
    last_run_at: datetime | None = None,
) -> DatasetOut:
    return DatasetOut(
        id=dataset.id,
        project_id=dataset.project_id,
        name=dataset.name,
        description=dataset.description,
        created_at=dataset.created_at,
        item_count=item_count,
        last_run_at=last_run_at,
    )


async def _refuse_taken_name(
    name: str, project_id: uuid.UUID, session: AsyncSession, *, renaming: uuid.UUID | None = None
) -> None:
    """Raises 409 if a dataset in the project, other than the one being renamed, has this name."""
    # Names are compared trimmed and case-insensitively: "Golden set" and
    # "  golden SET  " would otherwise collide in the dashboard and CLI.
    normalized = name.strip().casefold()
    query = select(Dataset.name).where(Dataset.project_id == project_id)
    if renaming is not None:
        query = query.where(Dataset.id != renaming)
    existing_names = await session.scalars(query)
    if any(existing.strip().casefold() == normalized for existing in existing_names):
        raise HTTPException(
            409,
            detail={
                "code": "conflict",
                "message": f"A dataset named '{name.strip()}' already exists in this project.",
            },
        )


@router.post(
    "/datasets/{dataset_id}/snapshots",
    response_model=DatasetSnapshotOut,
    status_code=201,
)
async def create_dataset_snapshot(
    dataset_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await session.scalar(
        select(Dataset).where(Dataset.id == dataset_id).with_for_update()
    )
    if dataset is None:
        raise NOT_FOUND
    await owned_project(dataset.project_id, caller, session)

    latest_version = await session.scalar(
        select(func.max(DatasetSnapshot.version)).where(
            DatasetSnapshot.dataset_id == dataset.id
        )
    )
    snapshot = DatasetSnapshot(dataset_id=dataset.id, version=(latest_version or 0) + 1)
    session.add(snapshot)
    await session.flush()

    items = list(
        (
            await session.scalars(
                select(DatasetItem)
                .where(DatasetItem.dataset_id == dataset.id)
                .order_by(DatasetItem.id)
            )
        ).all()
    )
    session.add_all(
        [
            DatasetSnapshotItem(
                snapshot_id=snapshot.id,
                source_item_id=item.id,
                input=item.input,
                expected_output=item.expected_output,
                meta=item.meta,
                source_trace_id=item.source_trace_id,
            )
            for item in items
        ]
    )
    await session.commit()
    await session.refresh(snapshot)
    return DatasetSnapshotOut(
        id=snapshot.id,
        dataset_id=snapshot.dataset_id,
        version=snapshot.version,
        created_at=snapshot.created_at,
        item_count=len(items),
    )


@router.get("/projects/{project_id}/datasets", response_model=list[DatasetOut])
async def list_datasets(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    rows = await session.execute(
        select(Dataset)
        .where(Dataset.project_id == project.id)
        .order_by(Dataset.created_at.desc())
    )
    datasets = list(rows.scalars())
    dataset_ids = [d.id for d in datasets]
    counts = await _item_counts(session, dataset_ids)
    last_run_times = await _last_run_times(session, dataset_ids)
    return [_out(d, counts.get(d.id, 0), last_run_times.get(d.id)) for d in datasets]


@router.post("/projects/{project_id}/datasets", response_model=DatasetOut, status_code=201)
async def create_dataset(
    project_id: uuid.UUID,
    body: DatasetCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    await _refuse_taken_name(body.name, project.id, session)
    dataset = Dataset(project_id=project.id, name=body.name, description=body.description)
    session.add(dataset)
    await session.commit()
    await session.refresh(dataset)
    return _out(dataset, 0)


@router.post(
    "/projects/{project_id}/datasets/{dataset_id}/clone", response_model=DatasetOut, status_code=201
)
async def clone_dataset(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    body: DatasetClone | None = None,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    source = await session.scalar(
        select(Dataset).where(Dataset.id == dataset_id, Dataset.project_id == project.id)
    )
    if source is None:
        raise NOT_FOUND

    suffix = " (copy)"
    name = body.name if body and body.name else source.name[: 256 - len(suffix)] + suffix
    await _refuse_taken_name(name, project.id, session)
    clone = Dataset(project_id=project.id, name=name, description=source.description)
    session.add(clone)
    await session.flush()

    # Generate each item ID in PostgreSQL. Copy the reference and recorded output independently.
    items = DatasetItem.__table__
    await session.execute(
        insert(items).from_select(
            [
                "id",
                "dataset_id",
                "input",
                "expected_output",
                "metadata",
                "source_trace_id",
                "human_verdict",
                "human_score",
            ],
            select(
                func.gen_random_uuid(),
                literal(clone.id),
                items.c.input,
                items.c.expected_output,
                items.c.metadata,
                items.c.source_trace_id,
                items.c.human_verdict,
                items.c.human_score,
            ).where(items.c.dataset_id == source.id),
        )
    )
    counts = await _item_counts(session, [clone.id])
    result = _out(clone, counts.get(clone.id, 0))
    await session.commit()
    return result


@router.get("/datasets/{dataset_id}", response_model=DatasetOut)
async def get_dataset(
    dataset_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(dataset_id, caller, session)
    counts = await _item_counts(session, [dataset.id])
    last_run_times = await _last_run_times(session, [dataset.id])
    return _out(
        dataset,
        counts.get(dataset.id, 0),
        last_run_times.get(dataset.id),
    )


@router.patch("/datasets/{dataset_id}", response_model=DatasetOut)
async def update_dataset(
    dataset_id: uuid.UUID,
    body: DatasetUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(dataset_id, caller, session)
    if body.name is not None:
        await _refuse_taken_name(body.name, dataset.project_id, session, renaming=dataset.id)
        dataset.name = body.name
    if body.description is not None:
        dataset.description = body.description
    await session.commit()
    await session.refresh(dataset)
    counts = await _item_counts(session, [dataset.id])
    last_run_times = await _last_run_times(session, [dataset.id])
    return _out(
        dataset,
        counts.get(dataset.id, 0),
        last_run_times.get(dataset.id),
    )


@router.delete("/datasets/{dataset_id}", status_code=204)
async def delete_dataset(
    dataset_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(dataset_id, caller, session)
    # Eval runs reference the dataset and their results reference its items;
    # deleting underneath them would strand history rather than free anything.
    existing_run = await session.execute(
        select(EvalRun.id).where(EvalRun.dataset_id == dataset.id).limit(1)
    )
    if existing_run.scalar_one_or_none() is not None:
        raise HTTPException(
            409,
            detail={
                "code": "dataset_in_use",
                "message": "This dataset has eval runs. Delete those runs first.",
            },
        )
    schedule = await session.scalar(
        select(EvalSchedule.id).where(EvalSchedule.dataset_id == dataset.id).limit(1)
    )
    if schedule is not None:
        raise HTTPException(
            409,
            detail={
                "code": "dataset_in_use",
                "message": "This dataset has eval schedules. Delete those schedules first.",
            },
        )
    await session.execute(delete(DatasetItem).where(DatasetItem.dataset_id == dataset.id))
    await session.delete(dataset)
    await session.commit()


@router.get("/datasets/{dataset_id}/items", response_model=DatasetItemPage)
async def list_items(
    dataset_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None, max_length=200),
    edited: bool | None = Query(None),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(dataset_id, caller, session)
    filters = [DatasetItem.dataset_id == dataset.id]
    term = q.strip() if q else ""
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                cast(DatasetItem.input, Text).ilike(pattern, escape="\\"),
                cast(DatasetItem.expected_output, Text).ilike(pattern, escape="\\"),
            )
        )
    if edited is True:
        filters.append(DatasetItem.meta["expected_output_edited"].astext == "true")
    elif edited is False:
        filters.append(
            func.coalesce(DatasetItem.meta["expected_output_edited"].astext, "false") != "true"
        )

    total = await session.scalar(
        select(func.count()).select_from(DatasetItem).where(*filters)
    )
    rows = await session.execute(
        select(DatasetItem)
        .where(*filters)
        .order_by(DatasetItem.id)
        .limit(limit)
        .offset(offset)
    )
    return DatasetItemPage(
        items=[_item_out(i) for i in rows.scalars()],
        total=total or 0,
    )


@router.post("/datasets/{dataset_id}/items", response_model=list[DatasetItemOut], status_code=201)
async def add_items(
    dataset_id: uuid.UUID,
    body: DatasetItemsCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(dataset_id, caller, session)
    items = [
        DatasetItem(
            dataset_id=dataset.id,
            input=item.input,
            expected_output=item.expected_output,
            meta=item.metadata,
            human_verdict=item.human_verdict,
            human_score=item.human_score,
        )
        for item in body.items
    ]
    session.add_all(items)
    await session.commit()
    for item in items:
        await session.refresh(item)
    return [_item_out(i) for i in items]


async def _duplicates(
    dataset_id: uuid.UUID, items: list[DatasetItemIn], session: AsyncSession,
) -> set[int]:
    uploaded = values(
        column("position", Integer), column("input", JSONB), column("reference", JSONB),
        name="uploaded",
    ).data([(index, item.input, item.expected_output) for index, item in enumerate(items)])
    ranked = select(
        uploaded.c.position,
        uploaded.c.input,
        uploaded.c.reference,
        func.row_number().over(
            partition_by=(uploaded.c.input, uploaded.c.reference),
            order_by=uploaded.c.position,
        ).label("occurrence"),
    ).subquery()
    json_null = literal(JSONB.NULL, type_=JSONB)
    existing = select(DatasetItem.id).where(
        DatasetItem.dataset_id == dataset_id,
        func.coalesce(DatasetItem.input, json_null) == ranked.c.input,
        func.coalesce(DatasetItem.expected_output, json_null) == ranked.c.reference,
    ).exists()
    result = await session.scalars(
        select(ranked.c.position).where((ranked.c.occurrence > 1) | existing)
    )
    return set(result)


@router.post(
    "/projects/{project_id}/datasets/{dataset_id}/items/import",
    response_model=DatasetImportResult,
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/x-ndjson": {"schema": {"type": "string"}},
                "text/csv": {"schema": {"type": "string"}},
            },
        },
    },
)
async def import_items(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
    format: ImportFormat = Query(...),
    deduplicate: bool = False,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Import UTF-8 JSONL or CSV, with per-row errors and optional deduplication."""
    project = await owned_project(project_id, caller, session)
    dataset = await session.get(Dataset, dataset_id)
    if dataset is None or dataset.project_id != project.id:
        raise NOT_FOUND

    payload = await read_import(request)
    items, errors = await run_in_threadpool(parse_import, payload, format)
    duplicates: set[int] = set()
    if deduplicate and items:
        # Serialize two imports into this dataset before checking existing
        # rows. The lock also prevents deletion between the check and insert.
        exists = await session.scalar(
            select(Dataset.id).where(Dataset.id == dataset_id).with_for_update()
        )
        if exists is None:
            raise NOT_FOUND
        duplicates = await _duplicates(dataset_id, items, session)

    new_items = [
        DatasetItem(
            dataset_id=dataset_id,
            input=item.input,
            expected_output=item.expected_output,
            meta=item.metadata,
            human_verdict=item.human_verdict,
            human_score=item.human_score,
        )
        for index, item in enumerate(items)
        if index not in duplicates
    ]
    session.add_all(new_items)
    await session.commit()
    return DatasetImportResult(imported=len(new_items), duplicates=len(duplicates), errors=errors)


@router.post(
    "/datasets/{dataset_id}/items/from-session",
    response_model=DatasetItemOut,
    status_code=201,
)
async def promote_session(
    dataset_id: uuid.UUID,
    body: SessionPromoteRequest,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Promote one project-owned session into a single dataset item."""
    dataset = await owned_dataset(dataset_id, caller, session)
    trace_rows = list(
        (
            await session.execute(
                select(Trace.id, Trace.name, Trace.input, Trace.output)
                .where(
                    Trace.project_id == dataset.project_id,
                    Trace.session_id == body.session_id,
                )
                .order_by(Trace.started_at.asc(), Trace.id.asc())
                .limit(MAX_SESSION_TRACES + 1)
            )
        ).all()
    )
    if len(trace_rows) > MAX_SESSION_TRACES:
        raise HTTPException(
            422,
            detail={
                "code": "session_too_large",
                "message": (
                    "Session exceeds the supported turn limit of "
                    f"{MAX_SESSION_TRACES} traces"
                ),
            },
        )
    if not trace_rows:
        raise NOT_FOUND

    traces = trace_rows
    final = traces[-1]
    provided_reference = "expected_output" in body.model_fields_set
    turns = []
    for index, trace in enumerate(traces):
        turn = {"input": trace.input}
        # Keep earlier turns complete, but do not leak the final recorded
        # answer into the generated input during generate-mode evaluation.
        if index < len(traces) - 1:
            turn["output"] = trace.output
        turns.append(turn)
    item = DatasetItem(
        dataset_id=dataset.id,
        input={"turns": turns},
        expected_output=body.expected_output if provided_reference else final.output,
        meta={
            "promoted_from_session": body.session_id,
            "promoted_from_trace": str(final.id),
            "trace_name": final.name,
            "recorded_output": final.output,
            "expected_output_edited": provided_reference,
        },
        source_trace_id=final.id,
    )
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return _item_out(item)


@router.patch("/datasets/{dataset_id}/items/{item_id}", response_model=DatasetItemOut)
async def update_dataset_item(
    dataset_id: uuid.UUID,
    item_id: uuid.UUID,
    body: DatasetItemUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(dataset_id, caller, session)
    item = await session.get(DatasetItem, item_id)
    if item is None or item.dataset_id != dataset.id:
        raise NOT_FOUND
    return await _apply_item_update(item, body, session)


@router.patch("/dataset-items/{item_id}", response_model=DatasetItemOut)
async def update_item(
    item_id: uuid.UUID,
    body: DatasetItemUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    item = await session.get(DatasetItem, item_id)
    if item is None:
        raise NOT_FOUND
    await owned_dataset(item.dataset_id, caller, session)
    return await _apply_item_update(item, body, session)


@router.delete("/dataset-items/{item_id}", status_code=204)
async def delete_item(
    item_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    item = await session.get(DatasetItem, item_id)
    if item is None:
        raise NOT_FOUND
    await owned_dataset(item.dataset_id, caller, session)
    await session.delete(item)
    await session.commit()


@router.post("/datasets/{dataset_id}/promote", response_model=PromoteResult)
async def promote_traces(
    dataset_id: uuid.UUID,
    body: PromoteRequest,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Copy trace root input/output into dataset items; skips unknown or already-promoted traces."""
    dataset = await owned_dataset(dataset_id, caller, session)

    rows = await session.execute(
        select(Trace).where(
            Trace.id.in_(body.trace_ids), Trace.project_id == dataset.project_id
        )
    )
    traces = list(rows.scalars())

    already = await session.execute(
        select(DatasetItem.source_trace_id).where(
            DatasetItem.dataset_id == dataset.id,
            DatasetItem.source_trace_id.in_([t.id for t in traces] or [uuid.uuid4()]),
        )
    )
    seen = {row for row in already.scalars() if row is not None}

    promoted = 0
    for trace in traces:
        if trace.id in seen:
            continue
        session.add(
            DatasetItem(
                dataset_id=dataset.id,
                input=trace.input,
                expected_output=trace.output,
                meta={
                    # Customer metadata first: Anvil's own keys must win, or a
                    # trace carrying `recorded_output` in its metadata could
                    # shadow the real one.
                    **(trace.meta or {}),
                    "promoted_from_trace": str(trace.id),
                    "trace_name": trace.name,
                    # Separate recorded_output from expected_output until edited (ADR-0018).
                    "recorded_output": trace.output,
                    "expected_output_edited": False,
                },
                source_trace_id=trace.id,
            )
        )
        promoted += 1

    await session.commit()
    return PromoteResult(promoted=promoted, skipped=len(body.trace_ids) - promoted)
