from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes

from win_input_sim.backends.win32.ctypes_defs import (
    GUITHREADINFO,
    POINT,
    configure_user32,
)
from win_input_sim.core.errors import BackendUnavailableError, WindowNotFoundError
from win_input_sim.core.models import WindowInfo, WindowTarget

_USER32: ctypes.WinDLL | None = None


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise BackendUnavailableError(
            f"Win32 window enumeration requires Windows (current platform: {sys.platform})."
        )


def _get_user32() -> ctypes.WinDLL:
    global _USER32
    if _USER32 is None:
        _USER32 = configure_user32(ctypes.WinDLL("user32", use_last_error=True))
    return _USER32


def format_window_info(window: WindowInfo) -> str:
    """Format window label identically to click/auto_clicker.py."""
    title = window.title.replace("\r", " ").replace("\n", " ").strip()
    if len(title) > 90:
        title = f"{title[:87]}..."
    return f"{title}  [PID {window.pid}, HWND 0x{window.hwnd:08X}]"


def _get_window_text(user32: ctypes.WinDLL, hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value.strip()


def _get_class_name(user32: ctypes.WinDLL, hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value.strip()


def _get_window_pid(user32: ctypes.WinDLL, hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def is_window_valid(hwnd: int) -> bool:
    """Check whether a Win32 HWND is still valid (exact match to click._selected_window_hwnd)."""
    _ensure_windows()
    return bool(_get_user32().IsWindow(hwnd))


def get_window_info(
    hwnd: int,
    *,
    parent_hwnd: int | None = None,
) -> WindowInfo:
    """Query basic window metadata using pure read-only user32 APIs (click-style)."""
    _ensure_windows()
    user32 = _get_user32()
    return WindowInfo(
        hwnd=int(hwnd),
        title=_get_window_text(user32, hwnd),
        class_name=_get_class_name(user32, hwnd),
        pid=_get_window_pid(user32, hwnd),
        process_name="",
        visible=bool(user32.IsWindowVisible(hwnd)),
        minimized=False,
        active=False,
        is_elevated=None,
        uipi_blocked=False,
        rect=(0, 0, 0, 0),
        client_rect=(0, 0, 0, 0),
        client_origin=(0, 0),
        parent_hwnd=parent_hwnd,
    )


def list_windows(
    *,
    title_contains: str | None = None,
    process_name: str | None = None,
    include_invisible: bool = False,
    exclude_hwnd: int = 0,
) -> list[WindowInfo]:
    """Enumerate visible top-level titled windows identically to click/auto_clicker.py.

    Uses ONLY: EnumWindows, IsWindowVisible, GetWindowTextLengthW, GetWindowTextW,
    GetWindowThreadProcessId, GetClassNameW.
    """
    _ = process_name
    _ensure_windows()
    user32 = _get_user32()
    results: list[WindowInfo] = []

    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @enum_proc_type
    def _callback(hwnd: int, _lparam: int) -> bool:
        if exclude_hwnd and int(hwnd) == exclude_hwnd:
            return True
        if not include_invisible and not user32.IsWindowVisible(hwnd):
            return True

        title = _get_window_text(user32, hwnd)
        if not include_invisible and not title:
            return True
        if title_contains and title_contains.casefold() not in title.casefold():
            return True

        results.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                class_name=_get_class_name(user32, hwnd),
                pid=_get_window_pid(user32, hwnd),
                process_name="",
                visible=bool(user32.IsWindowVisible(hwnd)) if include_invisible else True,
                minimized=False,
                active=False,
                is_elevated=None,
                uipi_blocked=False,
                rect=(0, 0, 0, 0),
                client_rect=(0, 0, 0, 0),
                client_origin=(0, 0),
                parent_hwnd=None,
            )
        )
        return True

    user32.EnumWindows(_callback, 0)
    results.sort(key=lambda item: item.title.casefold())
    return results


def list_child_windows(parent_hwnd: int) -> list[WindowInfo]:
    """Disabled: never enumerates child windows of target processes."""
    _ = parent_hwnd
    return []


def get_keyboard_message_target(hwnd: int) -> int:
    """Return the focused child HWND within `hwnd`'s GUI thread if available, else `hwnd`.

    Identical to click/auto_clicker.py's get_keyboard_message_target.
    """
    _ensure_windows()
    user32 = _get_user32()
    if not user32.IsWindow(hwnd):
        raise WindowNotFoundError(f"Window handle 0x{hwnd:X} is no longer valid.")

    pid = wintypes.DWORD(0)
    thread_id = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.hwndFocus:
        focus_hwnd = int(info.hwndFocus)
        if focus_hwnd == int(hwnd) or user32.IsChild(hwnd, focus_hwnd):
            return focus_hwnd
    return int(hwnd)


def resolve_window(target: WindowTarget) -> WindowInfo:
    """Resolve a WindowTarget identically to click: direct IsWindow(hwnd) check first.

    When `target.hwnd` is specified, ONLY calls `IsWindow(target.hwnd)` and never triggers
    `GetWindowTextW`/`GetClassNameW`/`EnumWindows` during execution.
    """
    _ensure_windows()
    if target.is_empty():
        raise WindowNotFoundError("WindowTarget is empty; select a target window first.")

    user32 = _get_user32()
    if target.hwnd is not None:
        if user32.IsWindow(target.hwnd):
            return WindowInfo(
                hwnd=int(target.hwnd),
                title="",
                class_name="",
                pid=target.pid or 0,
                process_name="",
                visible=True,
                minimized=False,
                active=False,
                is_elevated=None,
                uipi_blocked=False,
                rect=(0, 0, 0, 0),
                client_rect=(0, 0, 0, 0),
                client_origin=(0, 0),
                parent_hwnd=None,
            )
        raise WindowNotFoundError(
            f"目标窗口句柄 0x{target.hwnd:08X} 已失效，请先刷新并重新选择有效窗口。",
            details={"target": target.model_dump(exclude_none=True)},
        )

    candidates = list_windows(include_invisible=False)
    for w in candidates:
        if target.pid is not None and w.pid != target.pid:
            continue
        if target.class_name and w.class_name != target.class_name:
            continue
        if target.title_contains and target.title_contains.casefold() not in w.title.casefold():
            continue
        if target.title_regex and not re.search(target.title_regex, w.title):
            continue
        return w

    raise WindowNotFoundError(
        f"No window matched target: {target.summary()}",
        details={"target": target.model_dump(exclude_none=True)},
    )


def screen_to_client(hwnd: int, x: int, y: int) -> tuple[int, int]:
    _ensure_windows()
    user32 = _get_user32()
    pt = POINT(x, y)
    user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y)


def client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
    _ensure_windows()
    user32 = _get_user32()
    pt = POINT(x, y)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y)


def highlight_window(hwnd: int, duration_ms: int = 800) -> bool:
    """No-op stub: never touches target window DCs or overlays."""
    _ = (hwnd, duration_ms)
    return False
