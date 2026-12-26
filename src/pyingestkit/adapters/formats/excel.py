"""Bounded Excel (.xlsx) decoder for PyIngestKit V2 (optional 'excel' extra)."""

from __future__ import annotations

import importlib
import io
import math
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from pyingestkit.domain.decoding.models import (
    DecodedRecord,
    DecodedValue,
    DecodeRequest,
    DecodeResult,
)
from pyingestkit.domain.decoding.policy import DecoderLimits
from pyingestkit.domain.runtime.failure import FailureCategory
from pyingestkit.ports.decoders import DecoderCapability, DecoderDescriptor

from ._common import (
    DecodeDataError,
    DecodeLimitError,
    build_schema,
    failure_result,
    success_result,
    validate_artifact_integrity,
)


@dataclass(frozen=True, slots=True)
class ExcelDecoderConfig:
    """Portable configuration for V2 Excel (.xlsx) decoding."""

    sheet_name: str | None = None
    header: bool = True
    limits: DecoderLimits = field(default_factory=DecoderLimits)

    def __post_init__(self) -> None:
        if self.sheet_name is not None:
            if not isinstance(self.sheet_name, str) or not self.sheet_name.strip():
                raise ValueError("ExcelDecoderConfig sheet_name must be non-blank when set.")
        if not isinstance(self.header, bool):
            raise TypeError("ExcelDecoderConfig header must be bool.")
        if not isinstance(self.limits, DecoderLimits):
            raise TypeError("ExcelDecoderConfig limits must be DecoderLimits.")


class ExcelDecoder:
    """Decode Excel (.xlsx) bytes in read-only mode into immutable V2 records."""

    def __init__(self, config: ExcelDecoderConfig | None = None) -> None:
        self._config = config or ExcelDecoderConfig()

    @property
    def config(self) -> ExcelDecoderConfig:
        return self._config

    @property
    def descriptor(self) -> DecoderDescriptor:
        return DecoderDescriptor(
            id="excel",
            display_name="Excel",
            decoder_version="1",
            media_types=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
            formats=("xlsx", "excel"),
            capabilities=(
                DecoderCapability.ROW_COUNT,
                DecoderCapability.SCHEMA_EVIDENCE,
            ),
            configuration_fields=("sheet_name", "header", "limits"),
        )

    def decode(self, request: DecodeRequest) -> DecodeResult:
        try:
            validate_artifact_integrity(request)
            if len(request.content) > self._config.limits.max_bytes:
                raise DecodeLimitError(
                    f"Input exceeds max_bytes={self._config.limits.max_bytes}; "
                    f"actual={len(request.content)}."
                )
            records, column_names = _decode_excel_bytes(request.content, self._config)
            schema = build_schema(records, preferred_order=column_names)
            return success_result(
                request,
                decoder_id=self.descriptor.id,
                decoder_version=self.descriptor.decoder_version,
                records=records,
                schema=schema,
            )
        except ModuleNotFoundError:
            return failure_result(
                request,
                decoder_id=self.descriptor.id,
                decoder_version=self.descriptor.decoder_version,
                error_code="decode.excel.dependency_missing",
                category=FailureCategory.CAPABILITY,
                summary=(
                    'Excel decoding requires openpyxl. Install PyIngestKit with the "excel" extra.'
                ),
            )
        except DecodeLimitError as exc:
            return failure_result(
                request,
                decoder_id=self.descriptor.id,
                decoder_version=self.descriptor.decoder_version,
                error_code="decode.excel.limit_exceeded",
                category=FailureCategory.RESOURCE_EXHAUSTED,
                summary=str(exc),
            )
        except DecodeDataError as exc:
            return failure_result(
                request,
                decoder_id=self.descriptor.id,
                decoder_version=self.descriptor.decoder_version,
                error_code="decode.excel.invalid_data",
                category=FailureCategory.VALIDATION,
                summary=str(exc),
            )


def _decode_excel_bytes(
    content: bytes,
    config: ExcelDecoderConfig,
) -> tuple[tuple[DecodedRecord, ...], tuple[str, ...]]:
    openpyxl = importlib.import_module("openpyxl")
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=True,
        )
    except Exception as exc:  # noqa: BLE001 - optional openpyxl/zipfile exception hierarchy
        raise DecodeDataError(f"Invalid Excel workbook: {type(exc).__name__}.") from exc

    try:
        if config.sheet_name is not None:
            if config.sheet_name not in workbook.sheetnames:
                raise DecodeDataError(
                    f"Worksheet {config.sheet_name!r} not found in Excel workbook."
                )
            sheet = workbook[config.sheet_name]
        else:
            sheet = workbook.active
            if sheet is None:
                raise DecodeDataError("Excel workbook has no active worksheet.")

        rows_iter = sheet.iter_rows(values_only=True)
        headers: tuple[str, ...] | None = None
        records: list[DecodedRecord] = []

        for raw_row in rows_iter:
            row_values = tuple(raw_row)
            if len(row_values) > config.limits.max_columns:
                raise DecodeLimitError(
                    f"Excel column count {len(row_values)} exceeds "
                    f"max_columns={config.limits.max_columns}."
                )
            if headers is None:
                if config.header:
                    headers = _normalize_excel_headers(row_values)
                    continue
                headers = tuple(f"column_{idx + 1}" for idx in range(len(row_values)))

            if len(records) >= config.limits.max_rows:
                raise DecodeLimitError(
                    f"Excel row count exceeds max_rows={config.limits.max_rows}."
                )
            if len(row_values) > len(headers):
                raise DecodeDataError(
                    f"Excel row has {len(row_values)} cells, exceeding header count {len(headers)}."
                )
            padded = row_values + (None,) * (len(headers) - len(row_values))
            fields = tuple(
                (col_name, _freeze_excel_cell(cell, config.limits))
                for col_name, cell in zip(headers, padded, strict=True)
            )
            records.append(DecodedRecord(fields))

        return tuple(records), headers or ()
    finally:
        workbook.close()


def _normalize_excel_headers(row_values: tuple[Any, ...]) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    for idx, value in enumerate(row_values):
        raw_name = "" if value is None else str(value).strip()
        if not raw_name:
            raise DecodeDataError(f"Excel header column {idx + 1} is empty.")
        if raw_name in seen:
            raise DecodeDataError(f"Duplicate Excel header column: {raw_name!r}.")
        seen.add(raw_name)
        names.append(raw_name)
    return tuple(names)


def _freeze_excel_cell(value: object, limits: DecoderLimits) -> DecodedValue:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, str):
        if len(value) > limits.max_field_chars:
            raise DecodeLimitError(f"Excel cell exceeds max_field_chars={limits.max_field_chars}.")
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    text = str(value)
    if len(text) > limits.max_field_chars:
        raise DecodeLimitError(f"Excel cell exceeds max_field_chars={limits.max_field_chars}.")
    return text
