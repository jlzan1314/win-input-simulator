from __future__ import annotations

import ctypes
import sys

# ---------------- Win32 Constants ----------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

XBUTTON1 = 0x0001
XBUTTON2 = 0x0002
WHEEL_DELTA = 120

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

# Window Messages
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_MOUSEHWHEEL = 0x020E
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010
MK_XBUTTON1 = 0x0020
MK_XBUTTON2 = 0x0040

# System Metrics
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# Low-level Hooks
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
LLMHF_INJECTED = 0x00000001
LLKHF_INJECTED = 0x00000010

# Hotkey Modifiers
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# ---------------- Virtual Key Map ----------------

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "bksp": 0x08,
    "tab": 0x09,
    "clear": 0x0C,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "caps": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "lwin": 0x5B,
    "win": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "lalt": 0xA4,
    "ralt": 0xA5,
    ";": 0xBA,
    "semicolon": 0xBA,
    "=": 0xBB,
    "equal": 0xBB,
    ",": 0xBC,
    "comma": 0xBC,
    "-": 0xBD,
    "minus": 0xBD,
    ".": 0xBE,
    "period": 0xBE,
    "/": 0xBF,
    "slash": 0xBF,
    "`": 0xC0,
    "grave": 0xC0,
    "[": 0xDB,
    "lbracket": 0xDB,
    "\\": 0xDC,
    "backslash": 0xDC,
    "]": 0xDD,
    "rbracket": 0xDD,
    "'": 0xDE,
    "quote": 0xDE,
}

for _i in range(10):
    VK_MAP[str(_i)] = 0x30 + _i
    VK_MAP[f"num{_i}"] = 0x60 + _i
for _c in range(26):
    VK_MAP[chr(ord("a") + _c)] = 0x41 + _c
for _f in range(1, 25):
    VK_MAP[f"f{_f}"] = 0x6F + _f

EXTENDED_VKS: frozenset[int] = frozenset(
    {
        0x21,
        0x22,
        0x23,
        0x24,
        0x25,
        0x26,
        0x27,
        0x28,
        0x2D,
        0x2E,
        0x5B,
        0x5C,
        0xA3,
        0xA5,
        0x90,
    }
)

_CANONICAL_VK_NAMES: dict[int, str] = {}
for _name, _vk in VK_MAP.items():
    if _vk not in _CANONICAL_VK_NAMES:
        _CANONICAL_VK_NAMES[_vk] = _name


def name_to_vk(key: str) -> int:
    norm = key.strip().lower()
    if norm in VK_MAP:
        return VK_MAP[norm]
    if norm.startswith("vk_") or norm.startswith("0x"):
        return int(norm.replace("vk_", ""), 16)
    if len(norm) == 1:
        code = ord(norm.upper())
        if 0x30 <= code <= 0x5A:
            return code
    raise ValueError(f"Unknown key name: {key!r}")


def vk_to_name(vk: int) -> str:
    return _CANONICAL_VK_NAMES.get(vk, f"0x{vk:02X}")


# ---------------- Portable ctypes Win32 Structures ----------------

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
HWND = ctypes.c_void_p


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("union", _INPUT_UNION),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_uint32),
        ("scanCode", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", ctypes.c_uint32),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", ctypes.c_uint32),
        ("pt", POINT),
    ]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("hwndActive", HWND),
        ("hwndFocus", HWND),
        ("hwndCapture", HWND),
        ("hwndMenuOwner", HWND),
        ("hwndMoveSize", HWND),
        ("hwndCaret", HWND),
        ("rcCaret", RECT),
    ]


def configure_user32(user32: ctypes.WinDLL) -> ctypes.WinDLL:
    """Attach explicit 64-bit-safe argtypes/restype to commonly used user32 functions."""
    user32.SendInput.argtypes = (ctypes.c_uint32, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = ctypes.c_uint32
    user32.GetCursorPos.argtypes = (ctypes.POINTER(POINT),)
    user32.GetCursorPos.restype = ctypes.c_bool
    user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.MapVirtualKeyW.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    user32.MapVirtualKeyW.restype = ctypes.c_uint32
    user32.PostMessageW.argtypes = (HWND, ctypes.c_uint32, WPARAM, LPARAM)
    user32.PostMessageW.restype = ctypes.c_bool
    user32.SendMessageW.argtypes = (HWND, ctypes.c_uint32, WPARAM, LPARAM)
    user32.SendMessageW.restype = LRESULT
    user32.IsWindow.argtypes = (HWND,)
    user32.IsWindow.restype = ctypes.c_bool
    user32.IsWindowVisible.argtypes = (HWND,)
    user32.IsWindowVisible.restype = ctypes.c_bool
    user32.IsIconic.argtypes = (HWND,)
    user32.IsIconic.restype = ctypes.c_bool
    user32.IsChild.argtypes = (HWND, HWND)
    user32.IsChild.restype = ctypes.c_bool
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = HWND
    user32.GetWindowTextLengthW.argtypes = (HWND,)
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = (HWND, ctypes.c_wchar_p, ctypes.c_int)
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = (HWND, ctypes.c_wchar_p, ctypes.c_int)
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = (HWND, ctypes.POINTER(ctypes.c_uint32))
    user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
    user32.GetGUIThreadInfo.argtypes = (ctypes.c_uint32, ctypes.POINTER(GUITHREADINFO))
    user32.GetGUIThreadInfo.restype = ctypes.c_bool
    user32.GetWindowRect.argtypes = (HWND, ctypes.POINTER(RECT))
    user32.GetWindowRect.restype = ctypes.c_bool
    user32.GetClientRect.argtypes = (HWND, ctypes.POINTER(RECT))
    user32.GetClientRect.restype = ctypes.c_bool
    user32.ClientToScreen.argtypes = (HWND, ctypes.POINTER(POINT))
    user32.ClientToScreen.restype = ctypes.c_bool
    user32.ScreenToClient.argtypes = (HWND, ctypes.POINTER(POINT))
    user32.ScreenToClient.restype = ctypes.c_bool
    user32.WindowFromPoint.argtypes = (POINT,)
    user32.WindowFromPoint.restype = HWND
    return user32


# ---------------- Pure Math & Bitpack Helpers ----------------


def to_signed_lparam(value: int) -> int:
    """Convert unsigned 32-bit LPARAM bit pattern to signed int for Win32 PostMessageW."""
    value &= 0xFFFFFFFF
    if value >= 0x80000000:
        value -= 0x100000000
    return value


def normalize_virtual_screen_coords(
    x: int,
    y: int,
    virtual_left: int,
    virtual_top: int,
    virtual_width: int,
    virtual_height: int,
) -> tuple[int, int]:
    """Normalize pixel coordinates into [0, 65535] for SendInput VIRTUALDESK."""
    w = max(1, virtual_width - 1)
    h = max(1, virtual_height - 1)
    nx = round(((x - virtual_left) * 65535) / w)
    ny = round(((y - virtual_top) * 65535) / h)
    nx = max(0, min(65535, nx))
    ny = max(0, min(65535, ny))
    return (nx, ny)


def make_lparam_point(x: int, y: int) -> int:
    """Pack signed 16-bit (x, y) client coordinates into Win32 LPARAM."""
    return to_signed_lparam(((y & 0xFFFF) << 16) | (x & 0xFFFF))


def make_key_lparam(
    scan_code: int,
    *,
    repeat_count: int = 1,
    extended: bool = False,
    context_code: bool = False,
    prev_down: bool = False,
    transition: bool = False,
) -> int:
    """Build Win32 WM_KEYDOWN / WM_KEYUP lParam bitfield."""
    val = repeat_count & 0xFFFF
    val |= (scan_code & 0xFF) << 16
    if extended:
        val |= 1 << 24
    if context_code:
        val |= 1 << 29
    if prev_down:
        val |= 1 << 30
    if transition:
        val |= 1 << 31
    return to_signed_lparam(val)


def enable_per_monitor_dpi_awareness() -> bool:
    """Enable Per-Monitor DPI Awareness V2 on Windows; returns False elsewhere."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return True
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        if shcore.SetProcessDpiAwareness(2) == 0:
            return True
    except Exception:
        pass
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        return bool(user32.SetProcessDPIAware())
    except Exception:
        return False
