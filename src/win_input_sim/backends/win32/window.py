from __future__ import annotations

import ctypes
import re
import sys

from win_input_sim.backends.win32.ctypes_defs import (
    GUITHREADINFO,
    POINT,
    configure_user32,
)
from win_input_sim.core.errors import BackendUnavailableError, WindowNotFoundError
from win_input_sim.core.models import WindowInfo, WindowTarget


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise BackendUnavailableError(
            f"Win32 window enumeration requires Windows (current platform: {sys.platform})."
        )


def _get_user32() -> ctypes.WinDLL:
    return configure_user32(ctypes.WinDLL("user32", use_last_error=True))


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
    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def get_window_info(
    hwnd: int,
    *,
    parent_hwnd: int | None = None,
) -> WindowInfo:
    """Query basic window metadata using pure read-only user32 APIs (click-style).

    Only uses GetWindowTextW, GetClassNameW, GetWindowThreadProcessId, and IsWindowVisible.
    Never calls CreateToolhelp32Snapshot, OpenProcess, OpenProcessToken, or EnumChildWindows.
    """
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
    """Enumerate visible top-level titled windows using pure user32 EnumWindows (click-style).

    Strictly matches click/auto_clicker.py's list_visible_windows:
    EnumWindows + IsWindowVisible + GetWindowTextW + GetWindowThreadProcessId + GetClassNameW.
    Never scans system processes or opens process handles.
    """
    _ = process_name
    _ensure_windows()
    user32 = _get_user32()
    results: list[WindowInfo] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)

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

    cb = enum_proc_type(_callback)
    user32.EnumWindows(cb, 0)
    results.sort(key=lambda item: item.title.casefold())
    return results


def list_child_windows(parent_hwnd: int) -> list[WindowInfo]:
    """Disabled: never enumerates child windows of target processes."""
    _ = parent_hwnd
    return []


def get_keyboard_message_target(hwnd: int) -> int:
    """Return the focused child HWND within `hwnd`'s GUI thread if available, else `hwnd`.

    Matches click/auto_clicker.py's get_keyboard_message_target (pure user32 GetGUIThreadInfo).
    """
    _ensure_windows()
    user32 = _get_user32()
    if not user32.IsWindow(hwnd):
        raise WindowNotFoundError(f"Window handle 0x{hwnd:X} is no longer valid.")

    pid = ctypes.c_uint32(0)
    thread_id = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.hwndFocus:
        focus_hwnd = int(info.hwndFocus)
        if focus_hwnd == int(hwnd) or user32.IsChild(hwnd, focus_hwnd):
            return focus_hwnd
    return int(hwnd)


def resolve_window(target: WindowTarget) -> WindowInfo:
    """Resolve a WindowTarget using direct HWND check or click-style EnumWindows."""
    _ensure_windows()
    if target.is_empty():
        raise WindowNotFoundError("WindowTarget is empty; specify pid, hwnd, title, or class.")

    user32 = _get_user32()
    root: WindowInfo | None = None

    if target.hwnd is not None and user32.IsWindow(target.hwnd):
        root = get_window_info(target.hwnd)
    else:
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
            root = w
            break

    if root is None:
        raise WindowNotFoundError(
            f"No window matched target: {target.summary()}",
            details={"target": target.model_dump(exclude_none=True)},
        )
    return root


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
