"""Decode bounded dataset imports without mixing references and recorded outputs."""

import csv
import io
import json
import math
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import ValidationError

from ..schemas.evaluation import DatasetImportRowError, DatasetItemIn

ImportFormat = Literal["jsonl", "csv"]
MAX_IMPORT_BYTES = 1024 * 1024
MAX_IMPORT_ROWS = 1000
_FIELDS = {"input", "expected_output", "metadata", "human_verdict", "human_score"}
_MAX_JSON_DEPTH = 64


def _invalid(message: str) -> HTTPException:
    return HTTPException(422, detail={"code": "invalid_import", "message": message})


async def read_import(request: Request) -> str:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_IMPORT_BYTES:
            raise HTTPException(
                413,
                detail={"code": "payload_too_large", "message": "Dataset imports are limited to 1 MiB"},
            )
        body.extend(chunk)
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _invalid("Use a UTF-8 encoded file") from None


def _check_json(value, depth: int = 0) -> None:
    # JSONB rejects NUL, unpaired surrogate escapes and non-finite numbers.
    # Check a row before writing anything, so one bad row can't abort the batch.
    if depth > _MAX_JSON_DEPTH:
        raise ValueError("JSON is nested too deeply")
    if isinstance(value, str):
        if "\0" in value or any("\ud800" <= char <= "\udfff" for char in value):
            raise ValueError("Text contains an unsupported Unicode character")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("JSON numbers must be finite")
    elif isinstance(value, list):
        for child in value:
            _check_json(child, depth + 1)
    elif isinstance(value, dict):
        for key, child in value.items():
            _check_json(key, depth + 1)
            _check_json(child, depth + 1)


def _item(data: object) -> DatasetItemIn:
    if not isinstance(data, dict) or "input" not in data or data.keys() - _FIELDS:
        raise ValueError(
            "Each row needs input and may include expected_output, metadata, human_verdict, and human_score"
        )
    if "human_score" in data and isinstance(data["human_score"], bool):
        raise ValueError("human_score must be a finite number between 0 and 1 or null")
    _check_json(data)
    try:
        return DatasetItemIn.model_validate(data)
    except ValidationError as exc:
        bad_fields = {str(err["loc"][0]) for err in exc.errors() if err.get("loc")}
        if "human_verdict" in bad_fields:
            raise ValueError("human_verdict must be 'pass', 'fail', or null") from None
        if "human_score" in bad_fields:
            raise ValueError("human_score must be a finite number between 0 and 1 or null") from None
        raise ValueError("metadata must be a JSON object or null") from None


def _csv_value(value: str, key: str):
    if not value.strip() and key != "input":
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        if key == "metadata":
            raise ValueError("metadata must be a JSON object or null") from None
        if key == "human_score":
            raise ValueError("human_score must be a finite number between 0 and 1 or null") from None
        return value


def parse_import(
    payload: str, format: ImportFormat,
) -> tuple[list[DatasetItemIn], list[DatasetImportRowError]]:
    items: list[DatasetItemIn] = []
    errors: list[DatasetImportRowError] = []

    def append(row: int, load) -> None:
        if len(items) + len(errors) >= MAX_IMPORT_ROWS:
            raise _invalid(f"Dataset imports are limited to {MAX_IMPORT_ROWS} rows")
        try:
            items.append(_item(load()))
        except (json.JSONDecodeError, RecursionError):
            errors.append(DatasetImportRowError(row=row, message="Invalid JSON"))
        except ValueError as exc:
            errors.append(DatasetImportRowError(row=row, message=str(exc)))

    if format == "jsonl":
        for row, line in enumerate(io.StringIO(payload), 1):
            if line.strip():
                append(row, lambda line=line: json.loads(line))
    else:
        reader = csv.reader(io.StringIO(payload, newline=""), strict=True)
        try:
            header = next(reader, [])
            if "input" not in header or len(header) != len(set(header)) or set(header) - _FIELDS:
                raise _invalid(
                    "The CSV header needs input and may include expected_output, metadata, human_verdict, and human_score"
                )
            while True:
                row = reader.line_num + 1
                cells = next(reader, None)
                if cells is None:
                    break
                if not cells:
                    continue

                def load(cells=cells) -> dict:
                    if len(cells) != len(header):
                        raise ValueError("Column count does not match the header")
                    return {key: _csv_value(value, key) for key, value in zip(header, cells, strict=True)}

                append(row, load)
        except csv.Error:
            # A broken quote can consume subsequent rows. Reject the upload
            # rather than silently importing a partial or misaligned record.
            raise _invalid(f"Malformed CSV near line {reader.line_num}") from None

    if not items and not errors:
        raise _invalid("The file contains no items")
    return items, errors
