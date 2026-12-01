from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from win_input_sim.core.models import (
    CoordSpace,
    InputMode,
    MouseButton,
    Point,
    ProcessInfo,
    ScrollOrientation,
    WindowInfo,
    WindowStateCondition,
    WindowTarget,
)


class Clock(Protocol):
    """Abstract monotonic + wall clock to allow deterministic virtual-time testing."""

    def monotonic(self) -> float: ...

    def wall_now(self) -> datetime: ...

    def sleep(self, seconds: float) -> None: ...


class RealClock:
    def monotonic(self) -> float:
        return time.perf_counter()

    def wall_now(self) -> datetime:
        return datetime.now()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class VirtualClock:
    """Fast-forwardable virtual clock for deterministic unit tests and dry-run previews."""

    def __init__(self, start_wall: datetime | None = None) -> None:
        self._monotonic: float = 0.0
        self._wall: datetime = start_wall or datetime(2026, 12, 1, 10, 0, 0)
        self.sleep_history: list[float] = []

    def monotonic(self) -> float:
        return self._monotonic

    def wall_now(self) -> datetime:
        return self._wall

    def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        self.sleep_history.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        if seconds > 0:
            self._monotonic += seconds
            self._wall += timedelta(seconds=seconds)


@dataclass(frozen=True)
class BackendCapabilities:
    supports_foreground: bool = False
    supports_background_window: bool = False
    supports_unicode: bool = True
    supports_scancode: bool = True
    supports_window_enum: bool = True
    is_dry_run: bool = False


class InputBackend(ABC):
    """Unified non-intrusive input backend contract."""

    mode: InputMode
    capabilities: BackendCapabilities
    clock: Clock

    @abstractmethod
    def get_cursor_pos(self) -> tuple[int, int]:
        """Return current cursor position in screen coordinates."""

    @abstractmethod
    def move_mouse(
        self,
        x: int,
        y: int,
        *,
        space: CoordSpace = CoordSpace.SCREEN_ABSOLUTE,
        target: WindowTarget | None = None,
    ) -> tuple[int, int]:
        """Move cursor or send mouse-move message, returning effective coordinates."""

    @abstractmethod
    def mouse_down(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None: ...

    @abstractmethod
    def mouse_up(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None: ...

    @abstractmethod
    def scroll(
        self,
        delta: int,
        *,
        orientation: ScrollOrientation = ScrollOrientation.VERTICAL,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None: ...

    @abstractmethod
    def key_down(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None: ...

    @abstractmethod
    def key_up(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None: ...

    @abstractmethod
    def type_char(
        self,
        ch: str,
        *,
        use_unicode: bool = True,
        target: WindowTarget | None = None,
    ) -> None: ...

    @abstractmethod
    def list_windows(
        self,
        *,
        title_contains: str | None = None,
        process_name: str | None = None,
        include_invisible: bool = False,
        exclude_hwnd: int = 0,
    ) -> list[WindowInfo]: ...

    def list_processes(self) -> list[ProcessInfo]:
        seen: dict[int, str] = {}
        for w in self.list_windows(include_invisible=True):
            if w.pid > 0 and w.pid not in seen:
                seen[w.pid] = w.process_name
        return [
            ProcessInfo(pid=pid, name=name)
            for pid, name in sorted(seen.items(), key=lambda kv: (kv[1].casefold(), kv[0]))
        ]

    @abstractmethod
    def list_child_windows(self, parent_hwnd: int) -> list[WindowInfo]: ...

    @abstractmethod
    def resolve_window(self, target: WindowTarget) -> WindowInfo: ...

    def check_window_state(self, target: WindowTarget, state: WindowStateCondition) -> bool:
        try:
            info = self.resolve_window(target)
        except Exception:
            return False
        if state == WindowStateCondition.EXISTS:
            return True
        if state == WindowStateCondition.VISIBLE:
            return info.visible and not info.minimized
        if state == WindowStateCondition.ACTIVE:
            return info.active
        return False

    def is_key_pressed(self, key: str) -> bool:
        return False

    def highlight_window(self, hwnd: int, duration_ms: int = 800) -> bool:
        return False

    def test_window_connection(self, target: WindowTarget) -> dict:
        info = self.resolve_window(target)
        return {
            "ok": not info.uipi_blocked,
            "hwnd": info.hwnd,
            "title": info.title,
            "process_name": info.process_name,
            "uipi_blocked": info.uipi_blocked,
        }

    def screen_to_client(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        return (x, y)

    def client_to_screen(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        return (x, y)
