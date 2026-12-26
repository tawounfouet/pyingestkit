"""Bounded Apache Parquet decoder for PyIngestKit V2 (optional 'parquet' extra)."""

from __future__ import annotations

import base64
import importlib
import io
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, BinaryIO

from pyingestkit.domain.decoding.models import (
    DecodedArray,
    DecodedObject,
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
class ParquetDecoderConfig:
    """Portable configuration for V2 Parquet decoding."""

    columns: tuple[str, ...] | None = None
    limits: DecoderLimits = field(default_factory=DecoderLimits)

    def __post_init__(self) -> None:
        if self.columns is not None:
            if not isinstance(self.columns, tuple):
                raise TypeError("ParquetDecoderConfig columns must be a tuple of strings or None.")
            if not self.columns:
                raise ValueError("ParquetDecoderConfig columns must not be empty when specified.")
            for col in self.columns:
                if not isinstance(col, str) or not col.strip():
                    raise ValueError("ParquetDecoderConfig column names must be non-blank strings.")
            if len(set(self.columns)) != len(self.columns):
                raise ValueError("ParquetDecoderConfig columns must be unique.")
        if not isinstance(self.limits, DecoderLimits):
            raise TypeError("ParquetDecoderConfig limits must be DecoderLimits.")


class ParquetDecoder:
    """Decode Apache Parquet bytes into immutable V2 records using pyarrow."""

    def __init__(self, config: ParquetDecoderConfig | None = None) -> None:
        self._config = config or ParquetDecoderConfig()

    @property
    def config(self) -> ParquetDecoderConfig:
        return self._config

    @property
    def descriptor(self) -> DecoderDescriptor:
        return DecoderDescriptor(
            id="parquet",
            display_name="Parquet",
            decoder_version="1",
            media_types=("application/vnd.apache.parquet", "application/x-parquet"),
            formats=("parquet",),
            capabilities=(
                DecoderCapability.ROW_COUNT,
                DecoderCapability.SCHEMA_EVIDENCE,
                DecoderCapability.NESTED_VALUES,
            ),
            configuration_fields=("columns", "limits"),
        )

    def decode(self, request: DecodeRequest) -> DecodeResult:
        try:
            validate_artifact_integrity(request)
            if len(request.content) > self._config.limits.max_bytes:
                raise DecodeLimitError(
                    f"Input exceeds max_bytes={self._config.limits.max_bytes}; "
                    f"actual={len(request.content)}."
                )
            records, column_names = _decode_parquet_bytes(request.content, self._config)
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
                error_code="decode.parquet.dependency_missing",
                category=FailureCategory.CAPABILITY,
                summary=(
                    "Parquet decoding requires pyarrow. Install PyIngestKit with "
                    'the "parquet" extra.'
                ),
            )
        except DecodeLimitError as exc:
            return failure_result(
                request,
                decoder_id=self.descriptor.id,
                decoder_version=self.descriptor.decoder_version,
                error_code="decode.parquet.limit_exceeded",
                category=FailureCategory.RESOURCE_EXHAUSTED,
                summary=str(exc),
            )
        except DecodeDataError as exc:
            return failure_result(
                request,
                decoder_id=self.descriptor.id,
                decoder_version=self.descriptor.decoder_version,
                error_code="decode.parquet.invalid_data",
                category=FailureCategory.VALIDATION,
                summary=str(exc),
            )

    def decode_batches(
        self,
        stream: BinaryIO,
        *,
        batch_size: int = 10_000,
    ) -> Iterator[tuple[tuple[DecodedRecord, ...], tuple[str, ...]]]:
        """Yield row-group-bounded batches of DecodedRecord from a seekable Parquet stream."""
        if not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("ParquetDecoder decode_batches batch_size must be >= 1.")
        pq = importlib.import_module("pyarrow.parquet")
        parquet_file = pq.ParquetFile(stream)
        column_names = _resolve_parquet_columns(parquet_file, self._config)
        buffer: list[DecodedRecord] = []
        total_rows = 0
        for rg_idx in range(parquet_file.num_row_groups):
            table = parquet_file.read_row_group(rg_idx, columns=list(column_names))
            for row_dict in table.to_pylist():
                total_rows += 1
                if total_rows > self._config.limits.max_rows:
                    raise DecodeLimitError(
                        f"Parquet row count exceeds max_rows={self._config.limits.max_rows}."
                    )
                buffer.append(_freeze_parquet_row(row_dict, column_names, self._config.limits))
                if len(buffer) >= batch_size:
                    yield tuple(buffer), column_names
                    buffer.clear()
        if buffer:
            yield tuple(buffer), column_names


def _resolve_parquet_columns(
    parquet_file: Any,
    config: ParquetDecoderConfig,
) -> tuple[str, ...]:
    schema_names = tuple(parquet_file.schema_arrow.names)
    if config.columns is not None:
        missing = [c for c in config.columns if c not in schema_names]
        if missing:
            raise DecodeDataError(f"Requested Parquet columns not found: {', '.join(missing)}.")
        selected = config.columns
    else:
        selected = schema_names
    if len(selected) > config.limits.max_columns:
        raise DecodeLimitError(
            f"Parquet column count {len(selected)} exceeds max_columns={config.limits.max_columns}."
        )
    return selected


def _decode_parquet_bytes(
    content: bytes,
    config: ParquetDecoderConfig,
) -> tuple[tuple[DecodedRecord, ...], tuple[str, ...]]:
    pq = importlib.import_module("pyarrow.parquet")
    try:
        parquet_file = pq.ParquetFile(io.BytesIO(content))
    except Exception as exc:  # noqa: BLE001 - optional pyarrow exception hierarchy
        raise DecodeDataError(f"Invalid Parquet payload: {type(exc).__name__}.") from exc

    column_names = _resolve_parquet_columns(parquet_file, config)
    declared_rows = int(parquet_file.metadata.num_rows)
    if declared_rows > config.limits.max_rows:
        raise DecodeLimitError(
            f"Parquet row count {declared_rows} exceeds max_rows={config.limits.max_rows}."
        )

    records: list[DecodedRecord] = []
    for rg_idx in range(parquet_file.num_row_groups):
        try:
            table = parquet_file.read_row_group(rg_idx, columns=list(column_names))
        except Exception as exc:  # noqa: BLE001 - optional pyarrow exception hierarchy
            raise DecodeDataError(
                f"Failed reading Parquet row group: {type(exc).__name__}."
            ) from exc
        for row_dict in table.to_pylist():
            if len(records) >= config.limits.max_rows:
                raise DecodeLimitError(
                    f"Parquet row count exceeds max_rows={config.limits.max_rows}."
                )
            records.append(_freeze_parquet_row(row_dict, column_names, config.limits))
    return tuple(records), column_names


def _freeze_parquet_row(
    row: Mapping[str, Any],
    columns: tuple[str, ...],
    limits: DecoderLimits,
) -> DecodedRecord:
    return DecodedRecord(
        tuple(
            (name, _freeze_tabular_value(row.get(name), depth=0, limits=limits)) for name in columns
        )
    )


def _freeze_tabular_value(
    value: object,
    *,
    depth: int,
    limits: DecoderLimits,
) -> DecodedValue:
    if depth > limits.max_nesting_depth:
        raise DecodeLimitError(
            f"Value nesting exceeds max_nesting_depth={limits.max_nesting_depth}."
        )
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, str):
        if len(value) > limits.max_field_chars:
            raise DecodeLimitError(
                f"String value exceeds max_field_chars={limits.max_field_chars}."
            )
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        encoded = base64.b64encode(bytes(value)).decode("ascii")
        if len(encoded) > limits.max_field_chars:
            raise DecodeLimitError(
                f"Binary value exceeds max_field_chars={limits.max_field_chars}."
            )
        return encoded
    if isinstance(value, Mapping):
        if len(value) > limits.max_keys_per_object:
            raise DecodeLimitError(
                f"Mapping exceeds max_keys_per_object={limits.max_keys_per_object}."
            )
        return DecodedObject(
            tuple(
                (str(k), _freeze_tabular_value(v, depth=depth + 1, limits=limits))
                for k, v in value.items()
            )
        )
    if isinstance(value, Sequence):
        return DecodedArray(
            tuple(_freeze_tabular_value(item, depth=depth + 1, limits=limits) for item in value)
        )
    text = str(value)
    if len(text) > limits.max_field_chars:
        raise DecodeLimitError(
            f"Stringified value exceeds max_field_chars={limits.max_field_chars}."
        )
    return text
