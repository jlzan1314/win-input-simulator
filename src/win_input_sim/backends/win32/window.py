from __future__ import annotations

import ctypes
import re
import sys

from win_input_sim.backends.win32.ctypes_defs import (
    GUITHREADINFO,
    POINT,
    RECT,
    configure_user32,
)
from win_input_sim.core.errors import BackendUnavailableError, WindowNotFoundError
from win_input_sim.core.models import ProcessInfo, WindowInfo, WindowTarget

TH32CS_SNAPPROCESS = 0x00000002
MAX_PATH = 260


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_uint32),
        ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_uint32),
        ("szExeFile", ctypes.c_wchar * MAX_PATH),
    ]


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise BackendUnavailableError(
            f"Win32 window/process operations require Windows (current platform: {sys.platform})"
        )


def _get_user32() -> ctypes.WinDLL:
    return configure_user32(ctypes.WinDLL("user32", use_last_error=True))


def _snapshot_process_map() -> dict[int, str]:
    """Read `{pid: exe_name}` via a system Toolhelp32 snapshot (never calls OpenProcess)."""
    if sys.platform != "win32":
        return {}
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W))
    kernel32.Process32FirstW.restype = ctypes.c_bool
    kernel32.Process32NextW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W))
    kernel32.Process32NextW.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_bool

    invalid_handle = ctypes.c_void_p(-1).value
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == invalid_handle:
        return {}

    result: dict[int, str] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            if pid > 0:
                result[pid] = str(entry.szExeFile)
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return result


def list_processes() -> list[ProcessInfo]:
    """Enumerate running processes (PID + image name) via a read-only system snapshot.

    Never opens target process handles (`OpenProcess` / `OpenProcessToken`).
    """
    _ensure_windows()
    proc_map = _snapshot_process_map()
    return [
        ProcessInfo(pid=pid, name=name)
        for pid, name in sorted(proc_map.items(), key=lambda kv: (kv[1].casefold(), kv[0]))
    ]


def get_window_info(
    hwnd: int,
    *,
    parent_hwnd: int | None = None,
    probe_process: bool = False,
    process_map: dict[int, str] | None = None,
) -> WindowInfo:
    """Query metadata and geometry for a Windows HWND using pure read-only user32 APIs.

    Never calls OpenProcess or OpenProcessToken against target processes.
    """
    _ = probe_process
    _ensure_windows()
    user32 = _get_user32()

    title_len = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(1, title_len + 1))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))

    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))

    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

    proc_name = process_map.get(pid.value, "") if process_map is not None else ""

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
        is_elevated=None,
        uipi_blocked=False,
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
    """Enumerate top-level Windows windows using pure user32 queries and a process snapshot."""
    _ensure_windows()
    user32 = _get_user32()
    proc_map = _snapshot_process_map()
    results: list[WindowInfo] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not include_invisible and not user32.IsWindowVisible(hwnd):
            return True
        info = get_window_info(hwnd, process_map=proc_map)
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
        results.append(get_window_info(hwnd, parent_hwnd=parent_hwnd))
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
    """Resolve a WindowTarget to an active HWND without calling OpenProcess."""
    _ensure_windows()
    if target.is_empty():
        raise WindowNotFoundError("WindowTarget is empty; specify pid, hwnd, title, or class.")

    user32 = _get_user32()
    root: WindowInfo | None = None

    if target.hwnd is not None and user32.IsWindow(target.hwnd):
        root = get_window_info(target.hwnd)
    else:
        candidates = list_windows(
            process_name=target.process_name or None,
            include_invisible=True,
        )
        matched: list[WindowInfo] = []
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
            matched.append(w)

        if matched:
            # Prefer visible top-level windows with a title and non-zero client area
            matched.sort(
                key=lambda w: (
                    not w.visible,
                    not bool(w.title),
                    -(w.client_width * w.client_height),
                )
            )
            root = matched[0]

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
    return get_window_info(int(hwnd))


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
