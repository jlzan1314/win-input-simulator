from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable

from win_input_sim.core.models import RawInputEvent

EventCallback = Callable[[RawInputEvent], None]


class RecorderBackend(ABC):
    """Protocol for low-level input capture sources."""

    @abstractmethod
    def start(self, on_event: EventCallback) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @property
    @abstractmethod
    def is_running(self) -> bool: ...


class MockRecorderBackend(RecorderBackend):
    """Cross-platform deterministic recorder backend for unit tests & non-Windows preview."""

    def __init__(self, scripted_events: list[RawInputEvent] | None = None) -> None:
        self._running = False
        self._callback: EventCallback | None = None
        self._scripted_events = list(scripted_events or [])

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self, on_event: EventCallback) -> None:
        self._callback = on_event
        self._running = True
        for ev in self._scripted_events:
            if self._running and self._callback is not None:
                self._callback(ev)

    def emit(self, event: RawInputEvent) -> None:
        if self._running and self._callback is not None:
            self._callback(event)

    def stop(self) -> None:
        self._running = False
        self._callback = None
