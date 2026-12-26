"""Provider-neutral observer protocol and composable combinators."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from pyingestkit.observability.events import RuntimeEvent


@runtime_checkable
class RuntimeObserver(Protocol):
    """Receive immutable lifecycle events from IngestionRuntime."""

    def on_event(self, event: RuntimeEvent) -> None: ...


class NoOpObserver:
    """Default zero-cost observer that discards all events."""

    def on_event(self, event: RuntimeEvent) -> None:
        del event


class CompositeObserver:
    """Fan-out observer that isolates failures across individual observers."""

    def __init__(self, observers: Iterable[RuntimeObserver]) -> None:
        items = tuple(observers)
        for item in items:
            if not isinstance(item, RuntimeObserver):
                raise TypeError("CompositeObserver items must implement RuntimeObserver.")
        self._observers = items
        self._observer_errors = 0

    @property
    def observers(self) -> tuple[RuntimeObserver, ...]:
        return self._observers

    @property
    def observer_errors(self) -> int:
        return self._observer_errors

    def on_event(self, event: RuntimeEvent) -> None:
        for observer in self._observers:
            try:
                observer.on_event(event)
            except Exception:  # noqa: BLE001 - observers must never fail ingestion
                self._observer_errors += 1
