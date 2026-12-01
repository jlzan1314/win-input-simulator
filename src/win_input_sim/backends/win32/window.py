from __future__ import annotations

import ctypes
import os
import re
import sys

from win_input_sim.backends.win32.ctypes_defs import (
    GUITHREADINFO,
    POINT,
    RECT,
    configure_user32,
)
from win_input_sim.backends.win32.uac import check_uipi_conflict
from win_input_sim.core.errors import BackendUnavailableError, WindowNotFoundError
from win_input_sim.core.models import WindowInfo, WindowTarget

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise BackendUnavailableError(
            f"Win32 window operations require Windows (current platform: {sys.platform})"
        )


def _get_user32() -> ctypes.WinDLL:
    return configure_user32(ctypes.WinDLL("user32", use_last_error=True))


def _query_process_name(pid: int) -> str:
    """Query process basename only when explicitly requested by a process-name filter."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_bool
    kernel32.QueryFullProcessImageNameW.argtypes = (
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32),
    )
    kernel32.QueryFullProcessImageNameW.restype = ctypes.c_bool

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


def get_window_info(
    hwnd: int,
    *,
    parent_hwnd: int | None = None,
    probe_process: bool = False,
) -> WindowInfo:
    """Query metadata and geometry for a Windows HWND using pure read-only user32 APIs.

    By default (`probe_process=False`), does NOT call OpenProcess/OpenProcessToken
    against target processes, matching minimal non-intrusive window messaging tools.
    """
    _ensure_windows()
    user32 = _get_user32()

    title_len = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(1, title_len + 1))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))

    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))

    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

    if probe_process:
        proc_name = _query_process_name(pid.value)
        elevated, uipi_blocked = check_uipi_conflict(pid.value)
    else:
        proc_name = ""
        elevated = None
        uipi_blocked = False

    visible = bool(user32.IsWindowVisible(hwnd))
    minimized = bool(user32.IsIconic(hwnd))
    fg = user32.GetForegroundWindow()
    active = bool(fg) and int(fg) == int(hwnd)

    w_rect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(w_rect))

    c_rect = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(c_rect))

    origin = POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))

    return WindowInfo(
        hwnd=int(hwnd),
        title=title_buf.value.strip(),
        class_name=cls_buf.value.strip(),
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
    """Enumerate top-level Windows windows using pure user32 queries."""
    _ensure_windows()
    user32 = _get_user32()
    results: list[WindowInfo] = []
    need_proc = bool(process_name)

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not include_invisible and not user32.IsWindowVisible(hwnd):
            return True
        info = get_window_info(hwnd, probe_process=need_proc)
        if not include_invisible and not info.title:
            return True
        if title_contains and title_contains.lower() not in info.title.lower():
            return True
        if process_name and info.process_name.lower() != process_name.lower():
            return True
        results.append(info)
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    results.sort(key=lambda item: item.title.casefold())
    return results


def list_child_windows(parent_hwnd: int) -> list[WindowInfo]:
    """Enumerate child windows of `parent_hwnd`."""
    _ensure_windows()
    user32 = _get_user32()
    results: list[WindowInfo] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)

    def _callback(hwnd: int, _lparam: int) -> bool:
        results.append(get_window_info(hwnd, parent_hwnd=parent_hwnd, probe_process=False))
        return True

    user32.EnumChildWindows(parent_hwnd, enum_proc_type(_callback), 0)
    return results


def get_keyboard_message_target(hwnd: int) -> int:
    """Return the focused child HWND within `hwnd`'s GUI thread if available, else `hwnd`.

    Uses pure read-only user32 GetGUIThreadInfo (no OpenProcess / AttachThreadInput).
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
    """Resolve a WindowTarget to an active HWND (supporting auto-rebind & child_path)."""
    _ensure_windows()
    if target.is_empty():
        raise WindowNotFoundError("WindowTarget is empty; specify hwnd, title, class, or process.")

    user32 = _get_user32()
    root: WindowInfo | None = None

    if target.hwnd is not None and user32.IsWindow(target.hwnd):
        root = get_window_info(target.hwnd, probe_process=False)
    else:
        # Only probe process names when the target relies solely on process_name
        need_proc = bool(
            target.process_name
            and not (target.title_contains or target.title_regex or target.class_name or target.pid)
        )
        candidates = list_windows(
            process_name=target.process_name if need_proc else None,
            include_invisible=True,
        )
        for w in candidates:
            if target.pid is not None and w.pid != target.pid:
                continue
            if (
                target.process_name
                and w.process_name
                and w.process_name.lower() != target.process_name.lower()
            ):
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
    user32 = _get_user32()
    pt = POINT(x, y)
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return None
    return get_window_info(int(hwnd), probe_process=False)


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
    """Non-intrusive stub: never calls GetWindowDC/RedrawWindow on target windows.

    GUI uses its own independent transparent frameless overlay window instead.
    """
    _ = (hwnd, duration_ms)
    return False
