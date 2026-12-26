"""Unit tests for the V2 Apache Parquet decoder (LOT-40)."""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from pyingestkit import IngestionDefinition, IngestionRuntime, Source
from pyingestkit.adapters.filesystem import (
    FileAccessPolicy,
    FileArtifactStore,
    FileDatasetVersionStore,
    FileSourceConnector,
)
from pyingestkit.application.decoders import DecoderRegistry
from pyingestkit.application.sources import SourceRegistry
from pyingestkit.decoders import (
    DecodeRequest,
    DecoderLimits,
    DecodeStatus,
    ParquetDecoder,
    ParquetDecoderConfig,
)
from pyingestkit.domain.artifacts import ArtifactReference
from pyingestkit.domain.resources import ResourceReference
from pyingestkit.domain.runtime import CorrelationContext, FailureCategory
from pyingestkit.domain.shared import IngestionRunId

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")


def _parquet_bytes(table: pa.Table) -> bytes:
    buf = io.BytesIO()
    pq.write_table(table, buf)
    return buf.getvalue()


def _decode_request(content: bytes, *, checksum: str | None = None) -> DecodeRequest:
    run_id = IngestionRunId.new()
    digest = checksum or hashlib.sha256(content).hexdigest()
    artifact = ArtifactReference(
        artifact_id="art-parquet-1",
        kind="raw",
        resource=ResourceReference(
            namespace="test.file",
            resource_id="sample-parquet",
            locator="file:///sample.parquet",
        ),
        checksum_algorithm="sha256",
        checksum=digest,
        size_bytes=len(content),
    )
    return DecodeRequest(
        ingestion_run_id=run_id,
        correlation=CorrelationContext(ingestion_run_id=str(run_id)),
        artifact=artifact,
        content=content,
    )


def test_parquet_decoder_decodes_records_and_schema() -> None:
    table = pa.table(
        {
            "id": [1, 2],
            "name": ["Ada", "Grace"],
            "score": [99.5, float("nan")],
            "created_at": [
                datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
                datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
            ],
            "amount": pa.array([Decimal("12.34"), None], type=pa.decimal128(10, 2)),
        }
    )
    raw = _parquet_bytes(table)
    result = ParquetDecoder().decode(_decode_request(raw))

    assert result.status is DecodeStatus.SUCCEEDED
    assert result.row_count == 2
    assert result.representation is not None
    rows = [dict(rec.fields) for rec in result.representation.records]
    assert rows[0]["id"] == 1
    assert rows[0]["name"] == "Ada"
    assert rows[0]["score"] == 99.5
    assert rows[0]["amount"] == "12.34"
    assert rows[1]["score"] is None
    assert rows[1]["amount"] is None
    assert result.schema is not None
    assert [f.name for f in result.schema.fields] == ["id", "name", "score", "created_at", "amount"]


def test_parquet_decoder_column_projection_and_limits() -> None:
    table = pa.table({"a": [1, 2, 3], "b": ["x", "y", "z"]})
    raw = _parquet_bytes(table)

    projected = ParquetDecoder(ParquetDecoderConfig(columns=("b",))).decode(_decode_request(raw))
    assert projected.status is DecodeStatus.SUCCEEDED
    assert projected.representation is not None
    assert [dict(r.fields) for r in projected.representation.records] == [
        {"b": "x"},
        {"b": "y"},
        {"b": "z"},
    ]

    limited = ParquetDecoder(ParquetDecoderConfig(limits=DecoderLimits(max_rows=2))).decode(
        _decode_request(raw)
    )
    assert limited.status is DecodeStatus.FAILED
    assert limited.failure is not None
    assert limited.failure.category is FailureCategory.RESOURCE_EXHAUSTED


def test_parquet_decoder_rejects_corrupt_bytes_and_checksum_mismatch() -> None:
    corrupt = ParquetDecoder().decode(_decode_request(b"not a parquet file"))
    assert corrupt.status is DecodeStatus.FAILED
    assert corrupt.failure is not None
    assert corrupt.failure.error_code == "decode.parquet.invalid_data"

    raw = _parquet_bytes(pa.table({"a": [1]}))
    mismatch = ParquetDecoder().decode(_decode_request(raw, checksum="0" * 64))
    assert mismatch.status is DecodeStatus.FAILED
    assert mismatch.failure is not None
    assert mismatch.failure.category is FailureCategory.VALIDATION


def test_parquet_decoder_works_in_v2_ingestion_runtime(tmp_path: Path) -> None:
    path = tmp_path / "events.parquet"
    path.write_bytes(_parquet_bytes(pa.table({"event_id": [10, 20], "ok": [True, False]})))

    sources = SourceRegistry()
    sources.register(FileSourceConnector(policy=FileAccessPolicy(allowed_roots=(tmp_path,))))
    decoders = DecoderRegistry()
    decoders.register(ParquetDecoder())

    runtime = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=tmp_path / "artifacts"),
        versions=FileDatasetVersionStore(root=tmp_path / "datasets"),
    )
    result = runtime.run(
        IngestionDefinition(
            name="events",
            source=Source.file(path=str(path)),
            decoder="parquet",
            dataset="events",
        )
    )
    assert result.succeeded
    assert result.dataset_version is not None


def test_parquet_decoder_config_validation() -> None:
    with pytest.raises(ValueError, match="empty"):
        ParquetDecoderConfig(columns=())
    with pytest.raises(ValueError, match="unique"):
        ParquetDecoderConfig(columns=("a", "a"))
