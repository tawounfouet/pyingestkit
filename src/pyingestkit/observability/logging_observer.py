"""Standard-library structured JSON logging observer for PyIngestKit V2."""

from __future__ import annotations

import json
import logging

from pyingestkit.observability.events import RuntimeEvent, RuntimeEventKind


class StdlibJsonLogObserver:
    """Emit structured JSON lifecycle records via Python's stdlib logging."""

    def __init__(
        self,
        logger: logging.Logger | None = None,
        *,
        info_level: int = logging.INFO,
        failure_level: int = logging.ERROR,
    ) -> None:
        self._logger = logger or logging.getLogger("pyingestkit.runtime")
        self._info_level = info_level
        self._failure_level = failure_level

    @property
    def logger(self) -> logging.Logger:
        return self._logger

    def on_event(self, event: RuntimeEvent) -> None:
        level = self._failure_level if event.kind is RuntimeEventKind.FAILED else self._info_level
        self._logger.log(level, json.dumps(event.to_dict(), sort_keys=True))
