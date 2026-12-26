"""Provider-neutral runtime observability events for PyIngestKit V2."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from pyingestkit.domain.shared import CorrelationId, IngestionRunId
from pyingestkit.domain.shared.validation import (
    _looks_sensitive,
    require_non_blank,
    validate_aware_datetime,
)


class RuntimeStage(StrEnum):
    """Canonical V2 ingestion execution stages."""

    RUN = "run"
    ACQUIRE = "acquire"
    RAW_PERSIST = "raw_persist"
    DECODE = "decode"
    VALIDATE = "validate"
    VERSION = "version"
    PUBLISH = "publish"


class RuntimeEventKind(StrEnum):
    """Lifecycle transitions emitted for each runtime stage."""

    STARTED = "started"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    """Immutable, secret-safe event emitted during V2 runtime execution."""

    kind: RuntimeEventKind
    stage: RuntimeStage
    ingestion_run_id: IngestionRunId
    correlation_id: CorrelationId
    dataset: str
    occurred_at: datetime
    duration_ms: float | None = None
    status: str | None = None
    error_code: str | None = None
    attributes: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.kind, RuntimeEventKind):
            raise TypeError("RuntimeEvent kind must be RuntimeEventKind.")
        if not isinstance(self.stage, RuntimeStage):
            raise TypeError("RuntimeEvent stage must be RuntimeStage.")
        if not isinstance(self.ingestion_run_id, IngestionRunId):
            raise TypeError("RuntimeEvent ingestion_run_id must be IngestionRunId.")
        if not isinstance(self.correlation_id, CorrelationId):
            raise TypeError("RuntimeEvent correlation_id must be CorrelationId.")
        require_non_blank(self.dataset, "RuntimeEvent dataset")
        validate_aware_datetime(self.occurred_at, "RuntimeEvent occurred_at")
        if self.duration_ms is not None:
            if (
                not isinstance(self.duration_ms, (int, float))
                or isinstance(self.duration_ms, bool)
                or self.duration_ms < 0
            ):
                raise ValueError("RuntimeEvent duration_ms must be >= 0.")
        if not isinstance(self.attributes, tuple):
            raise TypeError("RuntimeEvent attributes must be a tuple of (key, value) pairs.")
        for key, value in self.attributes:
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("RuntimeEvent attribute keys and values must be strings.")
            if _looks_sensitive(key):
                raise ValueError(f"RuntimeEvent attributes must not include sensitive key {key!r}.")

    def to_dict(self) -> dict[str, object]:
        """Serialize into a plain JSON-safe dictionary."""
        payload: dict[str, object] = {
            "kind": self.kind.value,
            "stage": self.stage.value,
            "ingestion_run_id": str(self.ingestion_run_id),
            "correlation_id": str(self.correlation_id),
            "dataset": self.dataset,
            "occurred_at": self.occurred_at.isoformat(),
        }
        if self.duration_ms is not None:
            payload["duration_ms"] = round(float(self.duration_ms), 3)
        if self.status is not None:
            payload["status"] = self.status
        if self.error_code is not None:
            payload["error_code"] = self.error_code
        if self.attributes:
            payload["attributes"] = dict(self.attributes)
        return payload
