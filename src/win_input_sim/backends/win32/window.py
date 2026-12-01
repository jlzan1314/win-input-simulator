from __future__ import annotations

import ctypes
import os
import re
import sys
import time

from win_input_sim.backends.win32.ctypes_defs import POINT, RECT
from win_input_sim.backends.win32.uac import check_uipi_conflict
from win_input_sim.core.errors import BackendUnavailableError, WindowNotFoundError
from win_input_sim.core.models import WindowInfo, WindowTarget

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
RDW_INVALIDATE = 0x0001
RDW_FRAME = 0x0400
RDW_UPDATENOW = 0x0100
RDW_ALLCHILDREN = 0x0080
PS_SOLID = 0
NULL_BRUSH = 5


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise BackendUnavailableError(
            f"Win32 window operations require Windows (current platform: {sys.platform})"
        )


def _query_process_name(pid: int) -> str:
    if sys.platform != "win32" or pid <= 0:
        return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        return ""
    try:
        buf_size = ctypes.c_uint32(512)
        buf = ctypes.create_unicode_buffer(buf_size.value)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h_proc)


def get_window_info(hwnd: int, *, parent_hwnd: int | None = None) -> WindowInfo:
    """Query metadata, geometry, and UIPI status for a Windows HWND."""
    _ensure_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    title_len = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(1, title_len + 1))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))

    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))

    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name = _query_process_name(pid.value)

    visible = bool(user32.IsWindowVisible(hwnd))
    minimized = bool(user32.IsIconic(hwnd))
    active = int(user32.GetForegroundWindow()) == int(hwnd)

    w_rect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(w_rect))

    c_rect = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(c_rect))

    origin = POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))

    elevated, uipi_blocked = check_uipi_conflict(pid.value)

    return WindowInfo(
        hwnd=int(hwnd),
        title=title_buf.value,
        class_name=cls_buf.value,
        pid=pid.value,
        process_name=proc_name,
        visible=visible,
        minimized=minimized,
        active=active,
        is_elevated=elevated,
        uipi_blocked=uipi_blocked,
        rect=(w_rect.left, w_rect.top, w_rect.right, w_rect.bottom),
        client_rect=(c_rect.left, c_rect.top, c_rect.right, c_rect.bottom),
        client_origin=(origin.x, origin.y),
        parent_hwnd=parent_hwnd,
    )


def list_windows(
    *,
    title_contains: str | None = None,
    process_name: str | None = None,
    include_invisible: bool = False,
) -> list[WindowInfo]:
    """Enumerate top-level Windows windows with optional filtering."""
    _ensure_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    results: list[WindowInfo] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not include_invisible and not user32.IsWindowVisible(hwnd):
            return True
        info = get_window_info(hwnd)
        if not include_invisible and not info.title and not info.class_name:
            return True
        if title_contains and title_contains.lower() not in info.title.lower():
            return True
        if process_name and info.process_name.lower() != process_name.lower():
            return True
        results.append(info)
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    return results


def list_child_windows(parent_hwnd: int) -> list[WindowInfo]:
    """Enumerate child windows of `parent_hwnd`."""
    _ensure_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    results: list[WindowInfo] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _callback(hwnd: int, _lparam: int) -> bool:
        results.append(get_window_info(hwnd, parent_hwnd=parent_hwnd))
        return True

    user32.EnumChildWindows(parent_hwnd, enum_proc_type(_callback), 0)
    return results


def resolve_window(target: WindowTarget) -> WindowInfo:
    """Resolve a WindowTarget to an active HWND (supporting auto-rebind & child_path)."""
    _ensure_windows()
    if target.is_empty():
        raise WindowNotFoundError("WindowTarget is empty; specify hwnd, title, class, or process.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    root: WindowInfo | None = None

    if target.hwnd is not None and user32.IsWindow(target.hwnd):
        root = get_window_info(target.hwnd)
    else:
        candidates = list_windows(include_invisible=True)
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
            root = w
            break

    if root is None:
        raise WindowNotFoundError(
            f"No window matched target: {target.summary()}",
            details={"target": target.model_dump(exclude_none=True)},
        )

    current = root
    for cls_name in target.child_path:
        children = [c for c in list_child_windows(current.hwnd) if c.class_name == cls_name]
        if not children:
            raise WindowNotFoundError(
                f"Child window class '{cls_name}' not found under hwnd=0x{current.hwnd:X}",
                details={"parent_hwnd": current.hwnd, "child_class": cls_name},
            )
        idx = target.child_index or 0
        current = children[min(idx, len(children) - 1)]
    return current


def window_from_point(x: int, y: int) -> WindowInfo | None:
    """Return the window under screen coordinates `(x, y)`."""
    _ensure_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pt = POINT(x, y)
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return None
    return get_window_info(int(hwnd))


def screen_to_client(hwnd: int, x: int, y: int) -> tuple[int, int]:
    _ensure_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pt = POINT(x, y)
    user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y)


def client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
    _ensure_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pt = POINT(x, y)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y)


def highlight_window(hwnd: int, duration_ms: int = 800) -> bool:
    """Draw a temporary red highlight border around `hwnd` and repaint after duration."""
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    if not user32.IsWindow(hwnd):
        return False

    rect = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return False

    hdc = user32.GetWindowDC(hwnd)
    if not hdc:
        return False
    try:
        pen = gdi32.CreatePen(PS_SOLID, 4, 0x0000FF)  # Red BGR
        old_pen = gdi32.SelectObject(hdc, pen)
        old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(NULL_BRUSH))
        gdi32.Rectangle(hdc, 2, 2, width - 2, height - 2)
        gdi32.SelectObject(hdc, old_pen)
        gdi32.SelectObject(hdc, old_brush)
        gdi32.DeleteObject(pen)
    finally:
        user32.ReleaseDC(hwnd, hdc)

    time.sleep(max(0.05, duration_ms / 1000.0))
    user32.RedrawWindow(
        hwnd,
        None,
        None,
        RDW_INVALIDATE | RDW_FRAME | RDW_UPDATENOW | RDW_ALLCHILDREN,
    )
    return True
