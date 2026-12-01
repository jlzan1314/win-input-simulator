from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from win_input_sim.backends.base import (
    BackendCapabilities,
    Clock,
    InputBackend,
    VirtualClock,
)
from win_input_sim.core.errors import PrivilegeError, WindowNotFoundError
from win_input_sim.core.models import (
    CoordSpace,
    InputMode,
    MouseButton,
    Point,
    ScrollOrientation,
    WindowInfo,
    WindowTarget,
)


@dataclass
class DryRunEvent:
    timestamp_ms: float
    action: str
    payload: dict[str, Any] = field(default_factory=dict)


def default_mock_windows() -> list[WindowInfo]:
    """Provide sample Windows-like windows for cross-platform dry-run & GUI preview."""
    return [
        WindowInfo(
            hwnd=0x00100100,
            title="无标题 - 记事本",
            class_name="Notepad",
            pid=4120,
            process_name="notepad.exe",
            visible=True,
            minimized=False,
            active=True,
            is_elevated=False,
            uipi_blocked=False,
            rect=(100, 100, 900, 700),
            client_rect=(0, 0, 784, 540),
            client_origin=(108, 152),
        ),
        WindowInfo(
            hwnd=0x00100101,
            title="",
            class_name="Edit",
            pid=4120,
            process_name="notepad.exe",
            visible=True,
            minimized=False,
            active=False,
            is_elevated=False,
            uipi_blocked=False,
            rect=(108, 152, 892, 692),
            client_rect=(0, 0, 784, 540),
            client_origin=(108, 152),
            parent_hwnd=0x00100100,
        ),
        WindowInfo(
            hwnd=0x00200200,
            title="目标测试窗口 - DemoApp",
            class_name="DemoAppMainWnd",
            pid=8840,
            process_name="demo_app.exe",
            visible=True,
            minimized=False,
            active=False,
            is_elevated=False,
            uipi_blocked=False,
            rect=(200, 160, 1200, 860),
            client_rect=(0, 0, 984, 660),
            client_origin=(208, 192),
        ),
        WindowInfo(
            hwnd=0x00300300,
            title="管理员: 命令提示符",
            class_name="ConsoleWindowClass",
            pid=9920,
            process_name="cmd.exe",
            visible=True,
            minimized=False,
            active=False,
            is_elevated=True,
            uipi_blocked=True,
            rect=(300, 220, 1100, 740),
            client_rect=(0, 0, 784, 480),
            client_origin=(308, 252),
        ),
    ]


class DryRunBackend(InputBackend):
    """Side-effect-free input backend with event recording and mock window registry."""

    mode = InputMode.DRY_RUN
    capabilities = BackendCapabilities(
        supports_foreground=True,
        supports_background_window=True,
        supports_unicode=True,
        supports_scancode=True,
        supports_window_enum=True,
        is_dry_run=True,
    )

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        initial_cursor: tuple[int, int] = (0, 0),
        windows: list[WindowInfo] | None = None,
        enforce_uipi: bool = True,
        simulated_mode: InputMode = InputMode.DRY_RUN,
    ) -> None:
        self.clock: Clock = clock if clock is not None else VirtualClock()
        self._cursor: tuple[int, int] = initial_cursor
        self._windows: list[WindowInfo] = (
            list(windows) if windows is not None else default_mock_windows()
        )
        self.enforce_uipi = enforce_uipi
        self.simulated_mode = simulated_mode
        self.events: list[DryRunEvent] = []
        self.pressed_buttons: set[MouseButton] = set()
        self.pressed_keys: set[str] = set()
        self.external_pressed_keys: set[str] = set()

    def _record(self, action: str, **payload: Any) -> None:
        self.events.append(
            DryRunEvent(
                timestamp_ms=round(self.clock.monotonic() * 1000.0, 3),
                action=action,
                payload=payload,
            )
        )

    def _check_target(self, target: WindowTarget | None) -> WindowInfo | None:
        if target is None or target.is_empty():
            return None
        info = self.resolve_window(target)
        if self.enforce_uipi and info.uipi_blocked:
            raise PrivilegeError(
                f"Target window '{info.title or hex(info.hwnd)}' is elevated (UIPI blocked). "
                "Restart win-sim as Administrator to send input to it.",
                details={"hwnd": info.hwnd, "process_name": info.process_name},
            )
        return info

    def get_cursor_pos(self) -> tuple[int, int]:
        return self._cursor

    def move_mouse(
        self,
        x: int,
        y: int,
        *,
        space: CoordSpace = CoordSpace.SCREEN_ABSOLUTE,
        target: WindowTarget | None = None,
    ) -> tuple[int, int]:
        info = self._check_target(target)
        if space == CoordSpace.RELATIVE:
            nx, ny = self._cursor[0] + x, self._cursor[1] + y
        elif space == CoordSpace.WINDOW_CLIENT and info is not None:
            nx, ny = info.client_origin[0] + x, info.client_origin[1] + y
        else:
            nx, ny = x, y
        self._cursor = (nx, ny)
        self._record(
            "mouse_move",
            x=x,
            y=y,
            resolved_x=nx,
            resolved_y=ny,
            space=space.value,
            hwnd=info.hwnd if info else None,
        )
        return (nx, ny)

    def mouse_down(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._check_target(target)
        if pos is not None:
            self.move_mouse(pos.x, pos.y, space=pos.space, target=target)
        self.pressed_buttons.add(button)
        self._record(
            "mouse_down",
            button=button.value,
            x=self._cursor[0],
            y=self._cursor[1],
            hwnd=info.hwnd if info else None,
        )

    def mouse_up(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._check_target(target)
        if pos is not None:
            self.move_mouse(pos.x, pos.y, space=pos.space, target=target)
        self.pressed_buttons.discard(button)
        self._record(
            "mouse_up",
            button=button.value,
            x=self._cursor[0],
            y=self._cursor[1],
            hwnd=info.hwnd if info else None,
        )

    def scroll(
        self,
        delta: int,
        *,
        orientation: ScrollOrientation = ScrollOrientation.VERTICAL,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._check_target(target)
        if pos is not None:
            self.move_mouse(pos.x, pos.y, space=pos.space, target=target)
        self._record(
            "mouse_scroll",
            delta=delta,
            orientation=orientation.value,
            x=self._cursor[0],
            y=self._cursor[1],
            hwnd=info.hwnd if info else None,
        )

    def key_down(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._check_target(target)
        norm = key.lower()
        self.pressed_keys.add(norm)
        self._record(
            "key_down",
            key=norm,
            use_scancode=use_scancode,
            hwnd=info.hwnd if info else None,
        )

    def key_up(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._check_target(target)
        norm = key.lower()
        self.pressed_keys.discard(norm)
        self._record(
            "key_up",
            key=norm,
            use_scancode=use_scancode,
            hwnd=info.hwnd if info else None,
        )

    def type_char(
        self,
        ch: str,
        *,
        use_unicode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._check_target(target)
        self._record(
            "type_char",
            char=ch,
            use_unicode=use_unicode,
            hwnd=info.hwnd if info else None,
        )

    def list_windows(
        self,
        *,
        title_contains: str | None = None,
        process_name: str | None = None,
        include_invisible: bool = False,
        exclude_hwnd: int = 0,
    ) -> list[WindowInfo]:
        result: list[WindowInfo] = []
        for w in self._windows:
            if w.parent_hwnd is not None:
                continue
            if exclude_hwnd and w.hwnd == exclude_hwnd:
                continue
            if not include_invisible and not w.visible:
                continue
            if title_contains and title_contains.lower() not in w.title.lower():
                continue
            if process_name and process_name.lower() != w.process_name.lower():
                continue
            result.append(w)
        return result

    def list_child_windows(self, parent_hwnd: int) -> list[WindowInfo]:
        return [w for w in self._windows if w.parent_hwnd == parent_hwnd]

    def resolve_window(self, target: WindowTarget) -> WindowInfo:
        if target.is_empty():
            raise WindowNotFoundError(
                "WindowTarget is empty; specify hwnd, title, class or process."
            )

        candidates = [w for w in self._windows if w.parent_hwnd is None]
        if target.hwnd is not None:
            for w in self._windows:
                if w.hwnd == target.hwnd:
                    return self._resolve_child(w, target)
            # Fall back to metadata rules if auto-rebind fields are present
            has_rule = any(
                [target.title_regex, target.title_contains, target.class_name, target.process_name]
            )
            if not has_rule:
                raise WindowNotFoundError(
                    f"Window hwnd=0x{target.hwnd:X} not found",
                    details={"target": target.model_dump(exclude_none=True)},
                )

        matched: list[WindowInfo] = []
        for w in candidates:
            if target.pid is not None and w.pid != target.pid:
                continue
            if target.process_name and w.process_name.lower() != target.process_name.lower():
                continue
            if target.class_name and w.class_name != target.class_name:
                continue
            if target.title_contains and target.title_contains.lower() not in w.title.lower():
                continue
            if target.title_regex and not re.search(target.title_regex, w.title):
                continue
            matched.append(w)

        if not matched:
            raise WindowNotFoundError(
                f"No window matched target: {target.summary()}",
                details={"target": target.model_dump(exclude_none=True)},
            )
        return self._resolve_child(matched[0], target)

    def _resolve_child(self, root: WindowInfo, target: WindowTarget) -> WindowInfo:
        current = root
        for cls_name in target.child_path:
            children = [
                c
                for c in self._windows
                if c.parent_hwnd == current.hwnd and c.class_name == cls_name
            ]
            if not children:
                raise WindowNotFoundError(
                    f"Child window class '{cls_name}' not found under hwnd=0x{current.hwnd:X}",
                    details={"parent_hwnd": current.hwnd, "child_class": cls_name},
                )
            idx = target.child_index or 0
            current = children[min(idx, len(children) - 1)]
        return current

    def is_key_pressed(self, key: str) -> bool:
        norm = key.lower()
        return norm in self.pressed_keys or norm in self.external_pressed_keys

    def highlight_window(self, hwnd: int, duration_ms: int = 800) -> bool:
        for w in self._windows:
            if w.hwnd == hwnd:
                self._record("highlight_window", hwnd=hwnd, duration_ms=duration_ms)
                return True
        return False

    def screen_to_client(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        for w in self._windows:
            if w.hwnd == hwnd:
                return (x - w.client_origin[0], y - w.client_origin[1])
        return (x, y)

    def client_to_screen(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        for w in self._windows:
            if w.hwnd == hwnd:
                return (x + w.client_origin[0], y + w.client_origin[1])
        return (x, y)
