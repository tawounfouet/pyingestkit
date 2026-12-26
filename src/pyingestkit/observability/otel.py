"""Optional OpenTelemetry observer using dynamic SDK loading."""

from __future__ import annotations

from typing import Any

from pyingestkit.observability.events import RuntimeEvent, RuntimeEventKind


class OpenTelemetryObserver:
    """Forward PyIngestKit V2 RuntimeEvent metrics to OpenTelemetry when installed."""

    def __init__(
        self,
        *,
        meter: Any | None = None,
        meter_name: str = "pyingestkit",
    ) -> None:
        if meter is None:
            try:
                import importlib

                otel_metrics = importlib.import_module("opentelemetry.metrics")
            except ModuleNotFoundError as exc:
                raise RuntimeError(
                    "OpenTelemetryObserver requires 'opentelemetry-api'. "
                    'Install PyIngestKit with the "observability" extra.'
                ) from exc
            meter = otel_metrics.get_meter(meter_name)

        self._events_counter = meter.create_counter(
            name="pyingestkit.runtime.events",
            description="Count of PyIngestKit V2 runtime lifecycle events.",
        )
        self._duration_histogram = meter.create_histogram(
            name="pyingestkit.runtime.stage.duration_ms",
            unit="ms",
            description="Duration of PyIngestKit V2 runtime stages in milliseconds.",
        )

    def on_event(self, event: RuntimeEvent) -> None:
        attrs: dict[str, str] = {
            "pyingestkit.stage": event.stage.value,
            "pyingestkit.kind": event.kind.value,
            "pyingestkit.dataset": event.dataset,
        }
        if event.status is not None:
            attrs["pyingestkit.status"] = event.status
        if event.error_code is not None:
            attrs["pyingestkit.error_code"] = event.error_code
        self._events_counter.add(1, attrs)
        if event.kind is not RuntimeEventKind.STARTED and event.duration_ms is not None:
            self._duration_histogram.record(float(event.duration_ms), attrs)
