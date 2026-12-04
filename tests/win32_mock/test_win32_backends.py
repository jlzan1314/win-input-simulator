from __future__ import annotations

import pytest

from win_input_sim.backends.win32.ctypes_defs import (
    INPUT,
    INPUT_KEYBOARD,
    INPUT_MOUSE,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_SCANCODE,
    KEYEVENTF_UNICODE,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_MOVE,
    MOUSEEVENTF_VIRTUALDESK,
    MOUSEEVENTF_WHEEL,
    WM_CHAR,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MOUSEMOVE,
    WM_MOUSEWHEEL,
    make_key_lparam,
    make_lparam_point,
    name_to_vk,
    normalize_virtual_screen_coords,
)
from win_input_sim.backends.win32.hotkey import GlobalHotkeyManager, parse_hotkey_spec
from win_input_sim.backends.win32.send_input import SendInputBackend, build_unicode_inputs
from win_input_sim.backends.win32.uac import build_relaunch_command, get_admin_status
from win_input_sim.backends.win32.win_message import WindowMessageBackend
from win_input_sim.core.errors import PrivilegeError
from win_input_sim.core.models import (
    CoordSpace,
    MouseButton,
    Point,
    WindowInfo,
    WindowTarget,
)


def test_virtual_screen_coord_normalization_multi_monitor() -> None:
    # Two 1920x1080 monitors with left monitor starting at x=-1920
    nx0, ny0 = normalize_virtual_screen_coords(-1920, 0, -1920, 0, 3840, 1080)
    assert (nx0, ny0) == (0, 0)

    nx_max, ny_max = normalize_virtual_screen_coords(1919, 1079, -1920, 0, 3840, 1080)
    assert (nx_max, ny_max) == (65535, 65535)


def test_lparam_helpers() -> None:
    lp = make_lparam_point(320, 240)
    assert (lp & 0xFFFF) == 320
    assert ((lp >> 16) & 0xFFFF) == 240

    key_lp = make_key_lparam(0x1E, extended=True, prev_down=True, transition=True)
    assert (key_lp & 0xFFFF) == 1
    assert ((key_lp >> 16) & 0xFF) == 0x1E
    assert (key_lp >> 24) & 1 == 1
    assert (key_lp >> 30) & 1 == 1
    assert (key_lp >> 31) & 1 == 1


def test_send_input_backend_builds_exact_ctypes_structs() -> None:
    dispatched: list[INPUT] = []

    def fake_send(items: list[INPUT]) -> int:
        dispatched.extend(items)
        return len(items)

    backend = SendInputBackend(
        send_input_fn=fake_send,
        virtual_screen_fn=lambda: (0, 0, 1920, 1080),
        map_vk_fn=lambda vk: 0x1E if vk == 0x41 else 0x48,
        cursor_pos_fn=lambda: (100, 100),
    )

    backend.move_mouse(960, 540, space=CoordSpace.SCREEN_ABSOLUTE)
    backend.mouse_down(MouseButton.LEFT)
    backend.scroll(-120)
    backend.key_down("a", use_scancode=True)
    backend.key_up("up", use_scancode=True)
    backend.type_char("中", use_unicode=True)

    assert dispatched[0].type == INPUT_MOUSE
    assert dispatched[0].mi.dwFlags == (
        MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    )
    assert abs(dispatched[0].mi.dx - 32784) <= 20

    assert dispatched[1].mi.dwFlags == MOUSEEVENTF_LEFTDOWN
    assert dispatched[2].mi.dwFlags == MOUSEEVENTF_WHEEL
    assert dispatched[2].mi.mouseData == (0xFFFFFFFF - 119)

    assert dispatched[3].type == INPUT_KEYBOARD
    assert dispatched[3].ki.dwFlags == KEYEVENTF_SCANCODE
    assert dispatched[3].ki.wScan == 0x1E

    assert dispatched[4].ki.dwFlags == (
        KEYEVENTF_SCANCODE | KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP
    )

    # Unicode char '中' -> down + up
    assert dispatched[5].ki.dwFlags == KEYEVENTF_UNICODE
    assert dispatched[5].ki.wScan == ord("中")
    assert dispatched[6].ki.dwFlags == (KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)

    # Surrogate pair emoji -> 4 INPUTs (2 UTF-16 code units * down/up)
    emoji_inputs = build_unicode_inputs("😀")
    assert len(emoji_inputs) == 4


def test_window_message_backend_posts_expected_messages_and_enforces_uipi() -> None:
    posted: list[tuple[int, int, int, int]] = []
    win = WindowInfo(
        hwnd=0x1234,
        title="Target",
        class_name="TestWnd",
        pid=500,
        process_name="test.exe",
        client_origin=(100, 200),
        uipi_blocked=False,
    )
    elevated_win = win.model_copy(
        update={"hwnd": 0x9999, "uipi_blocked": True, "is_elevated": True}
    )

    def fake_resolve(target: WindowTarget) -> WindowInfo:
        if target.hwnd == 0x9999:
            return elevated_win
        return win

    def fake_post(hwnd: int, msg: int, wp: int, lp: int) -> bool:
        posted.append((hwnd, msg, wp, lp))
        return True

    backend = WindowMessageBackend(
        post_message_fn=fake_post,
        resolve_window_fn=fake_resolve,
        map_vk_fn=lambda vk: 0x1E,
    )
    target = WindowTarget(hwnd=0x1234)
    backend.move_mouse(150, 260, space=CoordSpace.SCREEN_ABSOLUTE, target=target)
    backend.mouse_down(
        MouseButton.LEFT,
        pos=Point(x=50, y=60, space=CoordSpace.WINDOW_CLIENT),
        target=target,
    )
    backend.mouse_up(MouseButton.LEFT, target=target)
    backend.scroll(120, target=target)
    backend.key_down("a", target=target)
    backend.key_up("a", target=target)
    backend.type_char("Z", target=target)

    assert posted[0] == (0x1234, WM_MOUSEMOVE, 0, make_lparam_point(50, 60))
    assert posted[1][1] == WM_LBUTTONDOWN
    assert posted[1][3] == make_lparam_point(50, 60)
    assert posted[2][1] == WM_LBUTTONUP
    assert posted[3][1] == WM_MOUSEWHEEL
    # Wheel lParam uses screen coords (client_origin + client_pos)
    assert posted[3][3] == make_lparam_point(150, 260)
    assert posted[4][1] == WM_KEYDOWN and posted[4][2] == name_to_vk("a")
    assert posted[5][1] == WM_KEYUP
    assert posted[6][1] == WM_CHAR and posted[6][2] == ord("Z")

    with pytest.raises(PrivilegeError):
        backend.mouse_down(MouseButton.LEFT, target=WindowTarget(hwnd=0x9999))


def test_uac_and_hotkey_helpers() -> None:
    exe, params = build_relaunch_command(
        ["win-sim", "gui", "my flow.json"], executable="python.exe"
    )
    assert exe == "python.exe"
    assert '"my flow.json"' in params

    status = get_admin_status()
    assert status.platform != ""
    assert status.message != ""

    mods, vk = parse_hotkey_spec("ctrl+alt+f12")
    assert mods == (MOD_NOREPEAT | MOD_CONTROL | MOD_ALT)
    assert vk == name_to_vk("f12")

    f10_mods, f10_vk = parse_hotkey_spec("f10")
    assert f10_mods == MOD_NOREPEAT
    assert f10_vk == name_to_vk("f10")

    mgr = GlobalHotkeyManager()
    mgr.register("run_toggle", "f10", lambda: None)
    mgr.register("stop", "ctrl+alt+f12", lambda: None)
    res = mgr.start()
    assert "run_toggle" in res
    assert "stop" in res
    mgr.stop()
    mgr.clear()
    assert mgr.start() == {}
    mgr.stop()
