from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable

from win_input_sim.backends.base import (
    BackendCapabilities,
    Clock,
    InputBackend,
    RealClock,
)
from win_input_sim.backends.win32 import window as win_window
from win_input_sim.backends.win32.ctypes_defs import (
    EXTENDED_VKS,
    MK_LBUTTON,
    MK_MBUTTON,
    MK_RBUTTON,
    MK_XBUTTON1,
    MK_XBUTTON2,
    WM_CHAR,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MBUTTONDOWN,
    WM_MBUTTONUP,
    WM_MOUSEHWHEEL,
    WM_MOUSEMOVE,
    WM_MOUSEWHEEL,
    WM_RBUTTONDOWN,
    WM_RBUTTONUP,
    WM_XBUTTONDOWN,
    WM_XBUTTONUP,
    XBUTTON1,
    XBUTTON2,
    configure_user32,
    enable_per_monitor_dpi_awareness,
    make_key_lparam,
    make_lparam_point,
    name_to_vk,
)
from win_input_sim.core.errors import (
    BackendUnavailableError,
    PrivilegeError,
    WindowNotFoundError,
)
from win_input_sim.core.models import (
    CoordSpace,
    InputMode,
    MouseButton,
    Point,
    ScrollOrientation,
    WindowInfo,
    WindowTarget,
)


def build_mouse_move_message(x: int, y: int, *, buttons_mask: int = 0) -> tuple[int, int, int]:
    return (WM_MOUSEMOVE, buttons_mask, make_lparam_point(x, y))


def build_mouse_button_message(
    button: MouseButton,
    x: int,
    y: int,
    *,
    down: bool,
    buttons_mask: int = 0,
) -> tuple[int, int, int]:
    lparam = make_lparam_point(x, y)
    if button == MouseButton.LEFT:
        msg = WM_LBUTTONDOWN if down else WM_LBUTTONUP
        wparam = buttons_mask | (MK_LBUTTON if down else 0)
    elif button == MouseButton.RIGHT:
        msg = WM_RBUTTONDOWN if down else WM_RBUTTONUP
        wparam = buttons_mask | (MK_RBUTTON if down else 0)
    elif button == MouseButton.MIDDLE:
        msg = WM_MBUTTONDOWN if down else WM_MBUTTONUP
        wparam = buttons_mask | (MK_MBUTTON if down else 0)
    elif button == MouseButton.X1:
        msg = WM_XBUTTONDOWN if down else WM_XBUTTONUP
        wparam = (XBUTTON1 << 16) | buttons_mask | (MK_XBUTTON1 if down else 0)
    elif button == MouseButton.X2:
        msg = WM_XBUTTONDOWN if down else WM_XBUTTONUP
        wparam = (XBUTTON2 << 16) | buttons_mask | (MK_XBUTTON2 if down else 0)
    else:
        raise ValueError(f"Unsupported button: {button}")
    return (msg, wparam, lparam)


def build_mouse_wheel_message(
    delta: int,
    screen_x: int,
    screen_y: int,
    *,
    orientation: ScrollOrientation = ScrollOrientation.VERTICAL,
    buttons_mask: int = 0,
) -> tuple[int, int, int]:
    msg = WM_MOUSEWHEEL if orientation == ScrollOrientation.VERTICAL else WM_MOUSEHWHEEL
    wparam = ((delta & 0xFFFF) << 16) | (buttons_mask & 0xFFFF)
    # Note: WM_MOUSEWHEEL lParam expects screen coordinates per Win32 spec
    lparam = make_lparam_point(screen_x, screen_y)
    return (msg, wparam, lparam)


def build_key_message(
    vk: int,
    *,
    down: bool,
    scan_code: int = 0,
) -> tuple[int, int, int]:
    msg = WM_KEYDOWN if down else WM_KEYUP
    lparam = make_key_lparam(
        scan_code,
        repeat_count=1,
        extended=(vk in EXTENDED_VKS),
        prev_down=(not down),
        transition=(not down),
    )
    return (msg, vk & 0xFFFF, lparam)


def build_char_message(ch: str, *, scan_code: int = 0) -> tuple[int, int, int]:
    return (WM_CHAR, ord(ch), make_key_lparam(scan_code, repeat_count=1))


class WindowMessageBackend(InputBackend):
    """Non-intrusive background window input via Win32 PostMessageW / SendMessageW."""

    mode = InputMode.WINDOW_MESSAGE
    capabilities = BackendCapabilities(
        supports_foreground=False,
        supports_background_window=True,
        supports_unicode=True,
        supports_scancode=True,
        supports_window_enum=True,
        is_dry_run=False,
    )

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        post_message_fn: Callable[[int, int, int, int], bool] | None = None,
        resolve_window_fn: Callable[[WindowTarget], WindowInfo] | None = None,
        map_vk_fn: Callable[[int], int] | None = None,
        use_send_message: bool = False,
    ) -> None:
        self.clock: Clock = clock if clock is not None else RealClock()
        self._post_message_fn = post_message_fn
        self._resolve_window_fn = resolve_window_fn
        self._map_vk_fn = map_vk_fn
        self.use_send_message = use_send_message
        self._last_client_pos: tuple[int, int] = (0, 0)
        self._held_buttons_mask: int = 0

        if post_message_fn is None:
            if sys.platform != "win32":
                raise BackendUnavailableError(
                    f"WindowMessageBackend requires Windows (current platform: {sys.platform}). "
                    "Use --dry-run on macOS/Linux."
                )
            enable_per_monitor_dpi_awareness()
            self._user32 = configure_user32(ctypes.WinDLL("user32", use_last_error=True))
        else:
            self._user32 = None

    def _resolve_required(self, target: WindowTarget | None) -> WindowInfo:
        if target is None or target.is_empty():
            raise WindowNotFoundError(
                "WindowMessageBackend requires a target window "
                "(select in Settings or pass --hwnd/--window-title)."
            )
        info = self.resolve_window(target)
        if info.uipi_blocked:
            raise PrivilegeError(
                f"Target window '{info.title or hex(info.hwnd)}' is elevated (UIPI blocked). "
                "Restart win-sim as Administrator to post window messages.",
                details={"hwnd": info.hwnd, "process_name": info.process_name},
            )
        return info

    def _map_vk_to_scancode(self, vk: int) -> int:
        if self._map_vk_fn is not None:
            return self._map_vk_fn(vk)
        if self._user32 is None:
            return 0
        return int(self._user32.MapVirtualKeyW(vk, 0))

    def _post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> None:
        if self._post_message_fn is not None:
            ok = self._post_message_fn(hwnd, msg, wparam, lparam)
            if not ok:
                raise PrivilegeError(
                    f"PostMessageW failed for hwnd=0x{hwnd:X} (msg=0x{msg:X}); "
                    "check UIPI/window validity."
                )
            return
        assert self._user32 is not None
        if self.use_send_message:
            self._user32.SendMessageW(hwnd, msg, wparam, lparam)
            return
        ok = bool(self._user32.PostMessageW(hwnd, msg, wparam, lparam))
        if not ok:
            err = ctypes.get_last_error()
            if err == 5:
                raise PrivilegeError(
                    f"PostMessageW access denied (UIPI, err=5) on hwnd=0x{hwnd:X}. "
                    "Run as Administrator."
                )
            raise WindowNotFoundError(f"PostMessageW failed (err={err}) on hwnd=0x{hwnd:X}.")

    def _to_client_coords(
        self, info: WindowInfo, x: int, y: int, space: CoordSpace
    ) -> tuple[int, int]:
        if space == CoordSpace.WINDOW_CLIENT:
            return (x, y)
        if space == CoordSpace.RELATIVE:
            return (self._last_client_pos[0] + x, self._last_client_pos[1] + y)
        if self._post_message_fn is None:
            return self.screen_to_client(info.hwnd, x, y)
        return (x - info.client_origin[0], y - info.client_origin[1])

    def get_cursor_pos(self) -> tuple[int, int]:
        return self._last_client_pos

    def move_mouse(
        self,
        x: int,
        y: int,
        *,
        space: CoordSpace = CoordSpace.WINDOW_CLIENT,
        target: WindowTarget | None = None,
    ) -> tuple[int, int]:
        info = self._resolve_required(target)
        cx, cy = self._to_client_coords(info, x, y, space)
        self._last_client_pos = (cx, cy)
        msg, wp, lp = build_mouse_move_message(cx, cy, buttons_mask=self._held_buttons_mask)
        self._post(info.hwnd, msg, wp, lp)
        return (cx, cy)

    def _button_bit(self, button: MouseButton) -> int:
        return {
            MouseButton.LEFT: MK_LBUTTON,
            MouseButton.RIGHT: MK_RBUTTON,
            MouseButton.MIDDLE: MK_MBUTTON,
            MouseButton.X1: MK_XBUTTON1,
            MouseButton.X2: MK_XBUTTON2,
        }[button]

    def mouse_down(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._resolve_required(target)
        if pos is not None:
            cx, cy = self._to_client_coords(info, pos.x, pos.y, pos.space)
            self._last_client_pos = (cx, cy)
        else:
            cx, cy = self._last_client_pos
        self._held_buttons_mask |= self._button_bit(button)
        msg, wp, lp = build_mouse_button_message(
            button, cx, cy, down=True, buttons_mask=self._held_buttons_mask
        )
        self._post(info.hwnd, msg, wp, lp)

    def mouse_up(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._resolve_required(target)
        if pos is not None:
            cx, cy = self._to_client_coords(info, pos.x, pos.y, pos.space)
            self._last_client_pos = (cx, cy)
        else:
            cx, cy = self._last_client_pos
        self._held_buttons_mask &= ~self._button_bit(button)
        msg, wp, lp = build_mouse_button_message(
            button, cx, cy, down=False, buttons_mask=self._held_buttons_mask
        )
        self._post(info.hwnd, msg, wp, lp)

    def scroll(
        self,
        delta: int,
        *,
        orientation: ScrollOrientation = ScrollOrientation.VERTICAL,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._resolve_required(target)
        if pos is not None:
            cx, cy = self._to_client_coords(info, pos.x, pos.y, pos.space)
            self._last_client_pos = (cx, cy)
        else:
            cx, cy = self._last_client_pos
        sx = info.client_origin[0] + cx
        sy = info.client_origin[1] + cy
        msg, wp, lp = build_mouse_wheel_message(
            delta, sx, sy, orientation=orientation, buttons_mask=self._held_buttons_mask
        )
        self._post(info.hwnd, msg, wp, lp)

    def _resolve_keyboard_hwnd(self, hwnd: int) -> int:
        if self._post_message_fn is not None:
            return hwnd
        return win_window.get_keyboard_message_target(hwnd)

    def key_down(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._resolve_required(target)
        vk = name_to_vk(key)
        scan = self._map_vk_to_scancode(vk) if use_scancode else 0
        msg, wp, lp = build_key_message(vk, down=True, scan_code=scan)
        self._post(self._resolve_keyboard_hwnd(info.hwnd), msg, wp, lp)

    def key_up(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._resolve_required(target)
        vk = name_to_vk(key)
        scan = self._map_vk_to_scancode(vk) if use_scancode else 0
        msg, wp, lp = build_key_message(vk, down=False, scan_code=scan)
        self._post(self._resolve_keyboard_hwnd(info.hwnd), msg, wp, lp)

    def type_char(
        self,
        ch: str,
        *,
        use_unicode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        info = self._resolve_required(target)
        msg, wp, lp = build_char_message(ch)
        self._post(self._resolve_keyboard_hwnd(info.hwnd), msg, wp, lp)

    def list_windows(
        self,
        *,
        title_contains: str | None = None,
        process_name: str | None = None,
        include_invisible: bool = False,
        exclude_hwnd: int = 0,
    ) -> list[WindowInfo]:
        return win_window.list_windows(
            title_contains=title_contains,
            process_name=process_name,
            include_invisible=include_invisible,
            exclude_hwnd=exclude_hwnd,
        )

    def list_child_windows(self, parent_hwnd: int) -> list[WindowInfo]:
        return win_window.list_child_windows(parent_hwnd)

    def resolve_window(self, target: WindowTarget) -> WindowInfo:
        if self._resolve_window_fn is not None:
            return self._resolve_window_fn(target)
        return win_window.resolve_window(target)

    def highlight_window(self, hwnd: int, duration_ms: int = 800) -> bool:
        return win_window.highlight_window(hwnd, duration_ms=duration_ms)

    def test_window_connection(self, target: WindowTarget) -> dict:
        info = self._resolve_required(target)
        # Non-destructive WM_MOUSEMOVE probe at client (0, 0)
        msg, wp, lp = build_mouse_move_message(0, 0)
        self._post(info.hwnd, msg, wp, lp)
        return {
            "ok": True,
            "hwnd": info.hwnd,
            "title": info.title,
            "process_name": info.process_name,
            "uipi_blocked": info.uipi_blocked,
        }

    def screen_to_client(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        return win_window.screen_to_client(hwnd, x, y)

    def client_to_screen(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        return win_window.client_to_screen(hwnd, x, y)
