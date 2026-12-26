"""Unit tests for PyIngestKit V2 runtime observability (LOT-39)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
from pyingestkit.decoders import CsvDecoder
from pyingestkit.domain.shared import CorrelationId, IngestionRunId
from pyingestkit.observability import (
    CompositeObserver,
    NoOpObserver,
    OpenTelemetryObserver,
    RuntimeEvent,
    RuntimeEventKind,
    RuntimeStage,
    StdlibJsonLogObserver,
)


class _RecordingObserver:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []

    def on_event(self, event: RuntimeEvent) -> None:
        self.events.append(event)


class _BrokenObserver:
    def on_event(self, event: RuntimeEvent) -> None:
        raise RuntimeError(f"monitoring backend down for {event.stage}")


def _build_runtime(tmp_path: Path, observer: Any) -> tuple[IngestionRuntime, Path]:
    csv_file = tmp_path / "orders.csv"
    csv_file.write_text("order_id,amount\n1,42\n2,99\n", encoding="utf-8")

    sources = SourceRegistry()
    sources.register(FileSourceConnector(policy=FileAccessPolicy(allowed_roots=(tmp_path,))))
    decoders = DecoderRegistry()
    decoders.register(CsvDecoder())
    versions = FileDatasetVersionStore(root=tmp_path / "datasets")
    runtime = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=tmp_path / "artifacts"),
        versions=versions,
        publisher=versions,
        observer=observer,
    )
    return runtime, csv_file


def test_runtime_emits_lifecycle_events_across_all_stages(tmp_path: Path) -> None:
    recorder = _RecordingObserver()
    runtime, csv_file = _build_runtime(tmp_path, recorder)

    result = runtime.run(
        IngestionDefinition(
            name="orders",
            source=Source.file(path=str(csv_file)),
            decoder="csv",
            dataset="orders",
        ),
        publish=True,
    )

    assert result.succeeded
    stages_seen = [(e.stage, e.kind) for e in recorder.events]
    assert (RuntimeStage.RUN, RuntimeEventKind.STARTED) in stages_seen
    assert (RuntimeStage.ACQUIRE, RuntimeEventKind.COMPLETED) in stages_seen
    assert (RuntimeStage.RAW_PERSIST, RuntimeEventKind.COMPLETED) in stages_seen
    assert (RuntimeStage.DECODE, RuntimeEventKind.COMPLETED) in stages_seen
    assert (RuntimeStage.VALIDATE, RuntimeEventKind.COMPLETED) in stages_seen
    assert (RuntimeStage.VERSION, RuntimeEventKind.COMPLETED) in stages_seen
    assert (RuntimeStage.PUBLISH, RuntimeEventKind.COMPLETED) in stages_seen
    assert stages_seen[-1] == (RuntimeStage.RUN, RuntimeEventKind.COMPLETED)
    assert all(
        e.duration_ms is not None and e.duration_ms >= 0
        for e in recorder.events
        if e.kind is RuntimeEventKind.COMPLETED
    )


def test_broken_observer_never_fails_ingestion(tmp_path: Path) -> None:
    recorder = _RecordingObserver()
    composite = CompositeObserver([_BrokenObserver(), recorder, NoOpObserver()])
    runtime, csv_file = _build_runtime(tmp_path, composite)

    result = runtime.run(
        IngestionDefinition(
            name="orders",
            source=Source.file(path=str(csv_file)),
            decoder="csv",
            dataset="orders",
        )
    )

    assert result.succeeded
    assert composite.observer_errors == len(recorder.events)
    assert len(recorder.events) > 0


def test_runtime_emits_failed_events_on_missing_file(tmp_path: Path) -> None:
    recorder = _RecordingObserver()
    runtime, _ = _build_runtime(tmp_path, recorder)

    result = runtime.run(
        IngestionDefinition(
            name="missing",
            source=Source.file(path=str(tmp_path / "missing.csv")),
            decoder="csv",
            dataset="orders",
        )
    )

    assert not result.succeeded
    failed = [e for e in recorder.events if e.kind is RuntimeEventKind.FAILED]
    assert any(e.stage is RuntimeStage.ACQUIRE for e in failed)
    assert failed[-1].stage is RuntimeStage.RUN
    assert failed[-1].error_code is not None


def test_runtime_event_rejects_sensitive_attribute_keys() -> None:
    with pytest.raises(ValueError, match="sensitive key"):
        RuntimeEvent(
            kind=RuntimeEventKind.STARTED,
            stage=RuntimeStage.RUN,
            ingestion_run_id=IngestionRunId.new(),
            correlation_id=CorrelationId.new(),
            dataset="orders",
            occurred_at=datetime.now(UTC),
            attributes=(("api_token", "secret"),),
        )


def test_stdlib_json_log_observer_and_otel_observer_with_fake_meter(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("pyingestkit.test.obs")
    log_observer = StdlibJsonLogObserver(logger=logger)

    counters: list[tuple[int, dict[str, str]]] = []
    histograms: list[tuple[float, dict[str, str]]] = []

    class _FakeCounter:
        def add(self, value: int, attrs: dict[str, str]) -> None:
            counters.append((value, attrs))

    class _FakeHistogram:
        def record(self, value: float, attrs: dict[str, str]) -> None:
            histograms.append((value, attrs))

    class _FakeMeter:
        def create_counter(self, **_: Any) -> _FakeCounter:
            return _FakeCounter()

        def create_histogram(self, **_: Any) -> _FakeHistogram:
            return _FakeHistogram()

    otel_observer = OpenTelemetryObserver(meter=_FakeMeter())
    event = RuntimeEvent(
        kind=RuntimeEventKind.COMPLETED,
        stage=RuntimeStage.DECODE,
        ingestion_run_id=IngestionRunId.new(),
        correlation_id=CorrelationId.new(),
        dataset="orders",
        occurred_at=datetime.now(UTC),
        duration_ms=12.345,
        status="succeeded",
        attributes=(("row_count", "2"),),
    )

    with caplog.at_level(logging.INFO, logger="pyingestkit.test.obs"):
        log_observer.on_event(event)
    payload = json.loads(caplog.records[-1].getMessage())
    assert payload["stage"] == "decode"
    assert payload["dataset"] == "orders"
    assert payload["duration_ms"] == 12.345

    otel_observer.on_event(event)
    assert len(counters) == 1
    assert counters[0][0] == 1
    assert len(histograms) == 1
    assert histograms[0][0] == 12.345
