"""Unit tests for the V2 Excel (.xlsx) decoder (LOT-40)."""

from __future__ import annotations

import hashlib
import io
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
    ExcelDecoder,
    ExcelDecoderConfig,
)
from pyingestkit.domain.artifacts import ArtifactReference
from pyingestkit.domain.resources import ResourceReference
from pyingestkit.domain.runtime import CorrelationContext, FailureCategory
from pyingestkit.domain.shared import IngestionRunId

openpyxl = pytest.importorskip("openpyxl")


def _xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        assert ws is not None
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _decode_request(content: bytes) -> DecodeRequest:
    run_id = IngestionRunId.new()
    artifact = ArtifactReference(
        artifact_id="art-excel-1",
        kind="raw",
        resource=ResourceReference(
            namespace="test.file",
            resource_id="sample-xlsx",
            locator="file:///sample.xlsx",
        ),
        checksum_algorithm="sha256",
        checksum=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
    )
    return DecodeRequest(
        ingestion_run_id=run_id,
        correlation=CorrelationContext(ingestion_run_id=str(run_id)),
        artifact=artifact,
        content=content,
    )


def test_excel_decoder_reads_active_and_named_sheet() -> None:
    raw = _xlsx_bytes(
        {
            "Summary": [["metric", "value"], ["total", 42]],
            "Customers": [["id", "name"], [1, "Ada"], [2, "Grace"]],
        }
    )

    default_res = ExcelDecoder().decode(_decode_request(raw))
    assert default_res.status is DecodeStatus.SUCCEEDED
    assert default_res.row_count == 1
    assert default_res.representation is not None
    assert dict(default_res.representation.records[0].fields) == {"metric": "total", "value": 42}

    named_res = ExcelDecoder(ExcelDecoderConfig(sheet_name="Customers")).decode(
        _decode_request(raw)
    )
    assert named_res.status is DecodeStatus.SUCCEEDED
    assert named_res.row_count == 2
    assert named_res.representation is not None
    assert [dict(r.fields) for r in named_res.representation.records] == [
        {"id": 1, "name": "Ada"},
        {"id": 2, "name": "Grace"},
    ]


def test_excel_decoder_enforces_limits_and_reports_invalid_sheet() -> None:
    raw = _xlsx_bytes({"Data": [["a", "b"], [1, 2], [3, 4], [5, 6]]})

    limited = ExcelDecoder(ExcelDecoderConfig(limits=DecoderLimits(max_rows=2))).decode(
        _decode_request(raw)
    )
    assert limited.status is DecodeStatus.FAILED
    assert limited.failure is not None
    assert limited.failure.category is FailureCategory.RESOURCE_EXHAUSTED

    missing = ExcelDecoder(ExcelDecoderConfig(sheet_name="NoSuchSheet")).decode(
        _decode_request(raw)
    )
    assert missing.status is DecodeStatus.FAILED
    assert missing.failure is not None
    assert missing.failure.error_code == "decode.excel.invalid_data"

    corrupt = ExcelDecoder().decode(_decode_request(b"not-a-zip"))
    assert corrupt.status is DecodeStatus.FAILED


def test_excel_decoder_works_in_v2_ingestion_runtime(tmp_path: Path) -> None:
    path = tmp_path / "orders.xlsx"
    path.write_bytes(_xlsx_bytes({"Orders": [["order_id", "amount"], [1, 100], [2, 250]]}))

    sources = SourceRegistry()
    sources.register(FileSourceConnector(policy=FileAccessPolicy(allowed_roots=(tmp_path,))))
    decoders = DecoderRegistry()
    decoders.register(ExcelDecoder())

    runtime = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=tmp_path / "artifacts"),
        versions=FileDatasetVersionStore(root=tmp_path / "datasets"),
    )
    result = runtime.run(
        IngestionDefinition(
            name="orders",
            source=Source.file(path=str(path)),
            decoder="excel",
            dataset="orders",
        )
    )
    assert result.succeeded
    assert result.dataset_version is not None


def test_excel_decoder_config_validation() -> None:
    with pytest.raises(ValueError, match="sheet_name"):
        ExcelDecoderConfig(sheet_name="   ")
