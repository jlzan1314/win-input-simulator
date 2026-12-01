from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from win_input_sim.backends.base import InputBackend
from win_input_sim.core.errors import ExecutionCancelledError
from win_input_sim.core.models import FailsafeConfig, MouseButton, WindowTarget


class ExecutionControl:
    """Thread-safe cancellation & pause/resume token with optional corner failsafe."""

    def __init__(
        self,
        *,
        failsafe: FailsafeConfig | None = None,
        cursor_provider: Callable[[], tuple[int, int]] | None = None,
    ) -> None:
        self._cancel_event = threading.Event()
        self._unpaused_event = threading.Event()
        self._unpaused_event.set()
        self._reason: str = ""
        self._lock = threading.Lock()
        self.failsafe = failsafe or FailsafeConfig()
        self._cursor_provider = cursor_provider

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._unpaused_event.is_set()

    @property
    def cancel_reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "Execution cancelled") -> None:
        with self._lock:
            if not self._reason:
                self._reason = reason
            self._cancel_event.set()
            self._unpaused_event.set()

    def reset(self) -> None:
        with self._lock:
            self._reason = ""
            self._cancel_event.clear()
            self._unpaused_event.set()

    def pause(self) -> None:
        if not self._cancel_event.is_set():
            self._unpaused_event.clear()

    def resume(self) -> None:
        self._unpaused_event.set()

    def check_corner_failsafe(self) -> None:
        if not self.failsafe.corner_failsafe or self._cursor_provider is None:
            return
        x, y = self._cursor_provider()
        margin = self.failsafe.corner_margin_px
        if x <= margin and y <= margin:
            self.cancel(f"Corner failsafe triggered at ({x}, {y})")

    def check(self) -> None:
        """Raise ExecutionCancelledError if cancelled or corner failsafe triggers."""
        self.check_corner_failsafe()
        if self._cancel_event.is_set():
            raise ExecutionCancelledError(self.cancel_reason or "Execution cancelled")

    def wait_if_paused(self, *, poll_s: float = 0.01) -> None:
        """Block while paused, waking promptly if cancelled."""
        while self.is_paused:
            self.check()
            self._unpaused_event.wait(timeout=poll_s)
        self.check()


@dataclass(frozen=True)
class _HeldKey:
    key: str
    use_scancode: bool
    target: WindowTarget | None


@dataclass(frozen=True)
class _HeldButton:
    button: MouseButton
    target: WindowTarget | None


class InputStateTracker:
    """Tracks pressed keys/mouse buttons and releases them in LIFO order on stop/error."""

    def __init__(self, backend: InputBackend) -> None:
        self._backend = backend
        self._lock = threading.Lock()
        self._keys: list[_HeldKey] = []
        self._buttons: list[_HeldButton] = []

    def record_key_down(
        self, key: str, *, use_scancode: bool = True, target: WindowTarget | None = None
    ) -> None:
        norm = key.lower()
        with self._lock:
            item = _HeldKey(norm, use_scancode, target)
            if item not in self._keys:
                self._keys.append(item)

    def record_key_up(self, key: str, *, target: WindowTarget | None = None) -> None:
        norm = key.lower()
        with self._lock:
            self._keys = [k for k in self._keys if not (k.key == norm and k.target == target)]

    def record_button_down(
        self, button: MouseButton, *, target: WindowTarget | None = None
    ) -> None:
        with self._lock:
            item = _HeldButton(button, target)
            if item not in self._buttons:
                self._buttons.append(item)

    def record_button_up(self, button: MouseButton, *, target: WindowTarget | None = None) -> None:
        with self._lock:
            self._buttons = [
                b for b in self._buttons if not (b.button == button and b.target == target)
            ]

    @property
    def held_keys(self) -> list[str]:
        with self._lock:
            return [k.key for k in self._keys]

    @property
    def held_buttons(self) -> list[MouseButton]:
        with self._lock:
            return [b.button for b in self._buttons]

    def release_all(self) -> int:
        """Release all tracked keys and mouse buttons in LIFO order. Returns released count."""
        with self._lock:
            keys = list(reversed(self._keys))
            buttons = list(reversed(self._buttons))
            self._keys.clear()
            self._buttons.clear()

        released = 0
        for hk in keys:
            try:
                self._backend.key_up(hk.key, use_scancode=hk.use_scancode, target=hk.target)
                released += 1
            except Exception:
                pass
        for hb in buttons:
            try:
                self._backend.mouse_up(hb.button, target=hb.target)
                released += 1
            except Exception:
                pass
        return released


class SafetyController:
    """Combines ExecutionControl + InputStateTracker for safe start/stop/emergency cleanup."""

    def __init__(
        self,
        backend: InputBackend,
        *,
        failsafe: FailsafeConfig | None = None,
    ) -> None:
        self.backend = backend
        self.failsafe = failsafe or FailsafeConfig()
        self.control = ExecutionControl(
            failsafe=self.failsafe,
            cursor_provider=backend.get_cursor_pos,
        )
        self.tracker = InputStateTracker(backend)

    def emergency_stop(self, reason: str = "Emergency stop triggered") -> int:
        self.control.cancel(reason)
        if self.failsafe.release_keys_on_stop:
            return self.tracker.release_all()
        return 0

    def cleanup(self) -> int:
        if self.failsafe.release_keys_on_stop:
            return self.tracker.release_all()
        return 0
