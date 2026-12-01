from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20
ERROR_ACCESS_DENIED = 5
SW_SHOWNORMAL = 1


class _TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", ctypes.c_uint32)]


@dataclass(frozen=True)
class AdminStatus:
    is_admin: bool
    platform: str
    can_elevate: bool
    message: str


def is_process_elevated() -> bool:
    """Return True when running as Administrator on Windows."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_pid_elevated(pid: int) -> bool | None:
    """Probe whether target PID is elevated.

    Returns:
      True  - target token is elevated
      False - target token is not elevated
      None  - unknown (non-Windows or query failed; access denied when non-admin implies elevated)
    """
    if sys.platform != "win32" or pid <= 0:
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED and not is_process_elevated():
            return True
        return None

    h_token = ctypes.c_void_p()
    try:
        if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_token)):
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED and not is_process_elevated():
                return True
            return None
        elev = _TOKEN_ELEVATION()
        ret_len = ctypes.c_uint32(0)
        ok = advapi32.GetTokenInformation(
            h_token,
            TOKEN_ELEVATION_CLASS,
            ctypes.byref(elev),
            ctypes.sizeof(elev),
            ctypes.byref(ret_len),
        )
        if not ok:
            return None
        return bool(elev.TokenIsElevated)
    finally:
        if h_token.value:
            kernel32.CloseHandle(h_token)
        kernel32.CloseHandle(h_proc)


def check_uipi_conflict(
    target_pid: int, *, current_is_admin: bool | None = None
) -> tuple[bool | None, bool]:
    """Return `(target_is_elevated, uipi_blocked)` for a target PID."""
    is_admin = is_process_elevated() if current_is_admin is None else current_is_admin
    target_elev = is_pid_elevated(target_pid)
    uipi_blocked = bool(target_elev is True and not is_admin)
    return (target_elev, uipi_blocked)


def build_relaunch_command(
    argv: Sequence[str] | None = None,
    *,
    executable: str | None = None,
) -> tuple[str, str]:
    """Build `(exe, params_str)` suitable for `ShellExecuteW(..., 'runas', ...)`."""
    exe = executable or sys.executable
    args = list(sys.argv if argv is None else argv)
    # When frozen with PyInstaller, executable itself is the app; drop argv[0]
    if getattr(sys, "frozen", False):
        params = subprocess.list2cmdline(args[1:]) if len(args) > 1 else ""
    else:
        params = subprocess.list2cmdline(args)
    return (exe, params)


def relaunch_as_admin(
    argv: Sequence[str] | None = None,
    *,
    executable: str | None = None,
    cwd: str | None = None,
) -> bool:
    """Trigger Windows UAC prompt via `ShellExecuteW('runas')` to restart elevated.

    Returns True when ShellExecuteW succeeded (return value > 32).
    """
    if sys.platform != "win32":
        return False
    exe, params = build_relaunch_command(argv, executable=executable)
    work_dir = cwd or os.getcwd()
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        rc = shell32.ShellExecuteW(None, "runas", exe, params, work_dir, SW_SHOWNORMAL)
        return int(rc) > 32
    except Exception:
        return False


def get_admin_status() -> AdminStatus:
    """Summarize current elevation status for GUI startup dialog & CLI stderr/JSON metadata."""
    if sys.platform != "win32":
        return AdminStatus(
            is_admin=False,
            platform=sys.platform,
            can_elevate=False,
            message=(
                f"当前运行在 {sys.platform} 环境（非 Windows），无需 Windows UAC 提权，"
                "可使用 Dry-Run 模式进行编排开发与测试。"
            ),
        )
    elevated = is_process_elevated()
    if elevated:
        return AdminStatus(
            is_admin=True,
            platform="win32",
            can_elevate=False,
            message="已以超级管理员身份运行，可向提权窗口发送输入并启用全局录制与急停热键。",
        )
    return AdminStatus(
        is_admin=False,
        platform="win32",
        can_elevate=True,
        message=(
            "当前以普通权限运行。受 Windows UIPI 限制，向管理员权限窗口发送鼠标/键盘消息、"
            "全局低级钩子录制及部分全局热键可能需要以管理员身份启动。"
        ),
    )
