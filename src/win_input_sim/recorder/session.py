from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from win_input_sim.core.models import (
    FailsafeConfig,
    RawInputEvent,
    RecordingOptions,
    Workflow,
)
from win_input_sim.recorder.base import RecorderBackend
from win_input_sim.recorder.compiler import EventCompiler


def _parse_hotkey_tuple(spec: str) -> tuple[str, ...]:
    tokens = [t.strip().lower() for t in spec.split("+") if t.strip()]
    mods = [m for m in ("ctrl", "alt", "shift", "win") if m in tokens]
    others = [t for t in tokens if t not in ("ctrl", "alt", "shift", "win")]
    return tuple([*mods, *others])


@dataclass
class RecordingResult:
    raw_events: list[RawInputEvent] = field(default_factory=list)
    workflow: Workflow = field(default_factory=Workflow)
    duration_ms: float = 0.0
    event_count: int = 0


class RecorderSession:
    """Manages recording lifecycle (start/pause/resume/stop), filtering, and compilation."""

    def __init__(
        self,
        backend: RecorderBackend,
        *,
        options: RecordingOptions | None = None,
        failsafe: FailsafeConfig | None = None,
        compiler: EventCompiler | None = None,
        window_origin: tuple[int, int] | None = None,
        on_event: Callable[[RawInputEvent, int], None] | None = None,
    ) -> None:
        self.backend = backend
        self.options = options or RecordingOptions()
        self.failsafe = failsafe or FailsafeConfig()
        self.compiler = compiler or EventCompiler()
        self.window_origin = window_origin
        self._on_event = on_event

        self._lock = threading.Lock()
        self._events: list[RawInputEvent] = []
        self._paused = False
        self._pause_started_s: float | None = None
        self._paused_total_ms: float = 0.0
        self._started_s: float = 0.0
        self._active = False

    @property
    def is_recording(self) -> bool:
        return self._active

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def event_count(self) -> int:
        with self._lock:
            return len(self._events)

    def elapsed_ms(self) -> float:
        if not self._active:
            return 0.0
        now = time.perf_counter()
        extra_pause = (
            (now - self._pause_started_s) * 1000.0
            if (self._paused and self._pause_started_s is not None)
            else 0.0
        )
        return max(0.0, (now - self._started_s) * 1000.0 - self._paused_total_ms - extra_pause)

    def start(self) -> None:
        with self._lock:
            self._events.clear()
            self._paused = False
            self._pause_started_s = None
            self._paused_total_ms = 0.0
            self._started_s = time.perf_counter()
            self._active = True
        self.backend.start(self._handle_event)

    def pause(self) -> None:
        with self._lock:
            if self._active and not self._paused:
                self._paused = True
                self._pause_started_s = time.perf_counter()

    def resume(self) -> None:
        with self._lock:
            if self._active and self._paused:
                if self._pause_started_s is not None:
                    self._paused_total_ms += (time.perf_counter() - self._pause_started_s) * 1000.0
                self._pause_started_s = None
                self._paused = False

    def _handle_event(self, ev: RawInputEvent) -> None:
        with self._lock:
            if not self._active or self._paused:
                return
            adjusted_ts = max(0.0, ev.timestamp_ms - self._paused_total_ms)
            adjusted = ev.model_copy(update={"timestamp_ms": adjusted_ts})
            self._events.append(adjusted)
            count = len(self._events)
        if self._on_event is not None:
            self._on_event(adjusted, count)

    def stop(self, *, workflow_name: str = "Recorded Workflow") -> RecordingResult:
        if self._active:
            self.backend.stop()
        with self._lock:
            self._active = False
            self._paused = False
            raw = list(self._events)
            duration_ms = max(0.0, (time.perf_counter() - self._started_s) * 1000.0)
            if raw:
                duration_ms = max(duration_ms, raw[-1].timestamp_ms)

        ignored = {
            _parse_hotkey_tuple(self.failsafe.run_toggle_hotkey),
            _parse_hotkey_tuple(self.failsafe.emergency_hotkey),
            _parse_hotkey_tuple(self.failsafe.record_toggle_hotkey),
            _parse_hotkey_tuple(self.failsafe.record_pause_hotkey),
        }
        workflow = self.compiler.compile(
            raw,
            self.options,
            workflow_name=workflow_name,
            window_origin=self.window_origin,
            ignored_hotkeys=ignored,
        )
        return RecordingResult(
            raw_events=raw,
            workflow=workflow,
            duration_ms=round(duration_ms, 2),
            event_count=len(raw),
        )
