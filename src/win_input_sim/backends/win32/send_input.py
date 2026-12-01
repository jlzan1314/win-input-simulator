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
    INPUT,
    INPUT_KEYBOARD,
    INPUT_MOUSE,
    KEYBDINPUT,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_SCANCODE,
    KEYEVENTF_UNICODE,
    MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_HWHEEL,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_MOVE,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_VIRTUALDESK,
    MOUSEEVENTF_WHEEL,
    MOUSEEVENTF_XDOWN,
    MOUSEEVENTF_XUP,
    MOUSEINPUT,
    POINT,
    SM_CXVIRTUALSCREEN,
    SM_CYVIRTUALSCREEN,
    SM_XVIRTUALSCREEN,
    SM_YVIRTUALSCREEN,
    XBUTTON1,
    XBUTTON2,
    configure_user32,
    enable_per_monitor_dpi_awareness,
    name_to_vk,
    normalize_virtual_screen_coords,
)
from win_input_sim.core.errors import BackendUnavailableError
from win_input_sim.core.models import (
    CoordSpace,
    InputMode,
    MouseButton,
    Point,
    ProcessInfo,
    ScrollOrientation,
    WindowInfo,
    WindowTarget,
)


def build_mouse_move_input(
    x: int,
    y: int,
    *,
    relative: bool = False,
    virtual_rect: tuple[int, int, int, int] = (0, 0, 1920, 1080),
) -> INPUT:
    if relative:
        mi = MOUSEINPUT(dx=x, dy=y, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0)
    else:
        vx, vy, vw, vh = virtual_rect
        nx, ny = normalize_virtual_screen_coords(x, y, vx, vy, vw, vh)
        flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        mi = MOUSEINPUT(dx=nx, dy=ny, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0)
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = mi
    return inp


def build_mouse_button_input(button: MouseButton, *, down: bool) -> INPUT:
    mouse_data = 0
    if button == MouseButton.LEFT:
        flags = MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP
    elif button == MouseButton.RIGHT:
        flags = MOUSEEVENTF_RIGHTDOWN if down else MOUSEEVENTF_RIGHTUP
    elif button == MouseButton.MIDDLE:
        flags = MOUSEEVENTF_MIDDLEDOWN if down else MOUSEEVENTF_MIDDLEDOWN
        if not down:
            flags = MOUSEEVENTF_MIDDLEUP
    elif button == MouseButton.X1:
        flags = MOUSEEVENTF_XDOWN if down else MOUSEEVENTF_XUP
        mouse_data = XBUTTON1
    elif button == MouseButton.X2:
        flags = MOUSEEVENTF_XDOWN if down else MOUSEEVENTF_XUP
        mouse_data = XBUTTON2
    else:
        raise ValueError(f"Unsupported button: {button}")

    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(dx=0, dy=0, mouseData=mouse_data, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def build_mouse_wheel_input(
    delta: int, *, orientation: ScrollOrientation = ScrollOrientation.VERTICAL
) -> INPUT:
    flags = MOUSEEVENTF_WHEEL if orientation == ScrollOrientation.VERTICAL else MOUSEEVENTF_HWHEEL
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(
        dx=0,
        dy=0,
        mouseData=ctypes.c_uint32(delta).value,
        dwFlags=flags,
        time=0,
        dwExtraInfo=0,
    )
    return inp


def build_keyboard_input(
    vk: int,
    *,
    down: bool,
    scan_code: int = 0,
    use_scancode: bool = True,
) -> INPUT:
    flags = 0
    if not down:
        flags |= KEYEVENTF_KEYUP
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if use_scancode and scan_code:
        flags |= KEYEVENTF_SCANCODE
        w_vk = 0
        w_scan = scan_code & 0xFFFF
    else:
        w_vk = vk & 0xFFFF
        w_scan = scan_code & 0xFFFF

    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(wVk=w_vk, wScan=w_scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def build_unicode_inputs(ch: str) -> list[INPUT]:
    """Encode a single character (including surrogate pairs) into KEYEVENTF_UNICODE INPUTs."""
    utf16 = ch.encode("utf-16-le")
    units = [int.from_bytes(utf16[i : i + 2], "little") for i in range(0, len(utf16), 2)]
    out: list[INPUT] = []
    for unit in units:
        down_inp = INPUT()
        down_inp.type = INPUT_KEYBOARD
        down_inp.ki = KEYBDINPUT(
            wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0
        )
        up_inp = INPUT()
        up_inp.type = INPUT_KEYBOARD
        up_inp.ki = KEYBDINPUT(
            wVk=0,
            wScan=unit,
            dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
            time=0,
            dwExtraInfo=0,
        )
        out.extend([down_inp, up_inp])
    return out


class SendInputBackend(InputBackend):
    """Standard user-mode Win32 SendInput foreground simulator (non-intrusive)."""

    mode = InputMode.SYSTEM_SEND_INPUT
    capabilities = BackendCapabilities(
        supports_foreground=True,
        supports_background_window=False,
        supports_unicode=True,
        supports_scancode=True,
        supports_window_enum=True,
        is_dry_run=False,
    )

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        send_input_fn: Callable[[list[INPUT]], int] | None = None,
        virtual_screen_fn: Callable[[], tuple[int, int, int, int]] | None = None,
        map_vk_fn: Callable[[int], int] | None = None,
        cursor_pos_fn: Callable[[], tuple[int, int]] | None = None,
    ) -> None:
        self.clock: Clock = clock if clock is not None else RealClock()
        self._send_input_fn = send_input_fn
        self._virtual_screen_fn = virtual_screen_fn
        self._map_vk_fn = map_vk_fn
        self._cursor_pos_fn = cursor_pos_fn

        if send_input_fn is None:
            if sys.platform != "win32":
                raise BackendUnavailableError(
                    f"SendInputBackend requires Windows (current platform: {sys.platform}). "
                    "Use --dry-run on macOS/Linux."
                )
            enable_per_monitor_dpi_awareness()
            self._user32 = configure_user32(ctypes.WinDLL("user32", use_last_error=True))
        else:
            self._user32 = None

    def _get_virtual_screen(self) -> tuple[int, int, int, int]:
        if self._virtual_screen_fn is not None:
            return self._virtual_screen_fn()
        assert self._user32 is not None
        vx = int(self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        vy = int(self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        vw = int(self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = int(self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        return (vx, vy, max(1, vw), max(1, vh))

    def _map_vk_to_scancode(self, vk: int) -> int:
        if self._map_vk_fn is not None:
            return self._map_vk_fn(vk)
        if self._user32 is None:
            return 0
        return int(self._user32.MapVirtualKeyW(vk, 0))

    def _dispatch(self, inputs: list[INPUT]) -> int:
        if self._send_input_fn is not None:
            return self._send_input_fn(inputs)
        assert self._user32 is not None
        arr = (INPUT * len(inputs))(*inputs)
        sent = int(self._user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))
        return sent

    def get_cursor_pos(self) -> tuple[int, int]:
        if self._cursor_pos_fn is not None:
            return self._cursor_pos_fn()
        assert self._user32 is not None
        pt = POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        return (pt.x, pt.y)

    def move_mouse(
        self,
        x: int,
        y: int,
        *,
        space: CoordSpace = CoordSpace.SCREEN_ABSOLUTE,
        target: WindowTarget | None = None,
    ) -> tuple[int, int]:
        if space == CoordSpace.RELATIVE:
            self._dispatch([build_mouse_move_input(x, y, relative=True)])
            return self.get_cursor_pos()

        sx, sy = x, y
        if space == CoordSpace.WINDOW_CLIENT and target is not None and not target.is_empty():
            info = self.resolve_window(target)
            sx, sy = self.client_to_screen(info.hwnd, x, y)

        vrect = self._get_virtual_screen()
        self._dispatch([build_mouse_move_input(sx, sy, relative=False, virtual_rect=vrect)])
        return (sx, sy)

    def mouse_down(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        if pos is not None:
            self.move_mouse(pos.x, pos.y, space=pos.space, target=target)
        self._dispatch([build_mouse_button_input(button, down=True)])

    def mouse_up(
        self,
        button: MouseButton,
        *,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        if pos is not None:
            self.move_mouse(pos.x, pos.y, space=pos.space, target=target)
        self._dispatch([build_mouse_button_input(button, down=False)])

    def scroll(
        self,
        delta: int,
        *,
        orientation: ScrollOrientation = ScrollOrientation.VERTICAL,
        pos: Point | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        if pos is not None:
            self.move_mouse(pos.x, pos.y, space=pos.space, target=target)
        self._dispatch([build_mouse_wheel_input(delta, orientation=orientation)])

    def key_down(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        vk = name_to_vk(key)
        scan = self._map_vk_to_scancode(vk) if use_scancode else 0
        self._dispatch(
            [build_keyboard_input(vk, down=True, scan_code=scan, use_scancode=use_scancode)]
        )

    def key_up(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        vk = name_to_vk(key)
        scan = self._map_vk_to_scancode(vk) if use_scancode else 0
        self._dispatch(
            [build_keyboard_input(vk, down=False, scan_code=scan, use_scancode=use_scancode)]
        )

    def type_char(
        self,
        ch: str,
        *,
        use_unicode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        if use_unicode:
            self._dispatch(build_unicode_inputs(ch))
        else:
            vk = name_to_vk(ch)
            scan = self._map_vk_to_scancode(vk)
            self._dispatch(
                [
                    build_keyboard_input(vk, down=True, scan_code=scan, use_scancode=True),
                    build_keyboard_input(vk, down=False, scan_code=scan, use_scancode=True),
                ]
            )

    def list_processes(self) -> list[ProcessInfo]:
        return win_window.list_processes()

    def list_windows(
        self,
        *,
        title_contains: str | None = None,
        process_name: str | None = None,
        include_invisible: bool = False,
    ) -> list[WindowInfo]:
        return win_window.list_windows(
            title_contains=title_contains,
            process_name=process_name,
            include_invisible=include_invisible,
        )

    def list_child_windows(self, parent_hwnd: int) -> list[WindowInfo]:
        return win_window.list_child_windows(parent_hwnd)

    def resolve_window(self, target: WindowTarget) -> WindowInfo:
        return win_window.resolve_window(target)

    def is_key_pressed(self, key: str) -> bool:
        if self._user32 is None:
            return False
        vk = name_to_vk(key)
        return bool(self._user32.GetAsyncKeyState(vk) & 0x8000)

    def highlight_window(self, hwnd: int, duration_ms: int = 800) -> bool:
        return win_window.highlight_window(hwnd, duration_ms=duration_ms)

    def screen_to_client(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        return win_window.screen_to_client(hwnd, x, y)

    def client_to_screen(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        return win_window.client_to_screen(hwnd, x, y)
