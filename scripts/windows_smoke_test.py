"""Windows 10/11 real-machine non-intrusive smoke test script.

Run on Windows:
    python scripts/windows_smoke_test.py
"""

from __future__ import annotations

import sys

from win_input_sim.backends.factory import create_backend
from win_input_sim.backends.win32.ctypes_defs import enable_per_monitor_dpi_awareness
from win_input_sim.backends.win32.uac import get_admin_status
from win_input_sim.core.api import InputClient
from win_input_sim.core.models import (
    DelayDistribution,
    InputMode,
    MoveKind,
    MoveProfile,
    WindowTarget,
)


def main() -> int:
    if sys.platform != "win32":
        print(f"[SKIP] Current platform is {sys.platform}; run this script on Windows 10/11.")
        return 0

    dpi_ok = enable_per_monitor_dpi_awareness()
    admin = get_admin_status()
    print(f"[1] DPI Awareness V2: {dpi_ok}")
    print(f"[2] Admin Status: is_admin={admin.is_admin} | {admin.message}")

    sys_backend = create_backend(InputMode.SYSTEM_SEND_INPUT)
    wins = sys_backend.list_windows()
    print(f"[3] Enumerated {len(wins)} visible top-level windows.")
    for w in wins[:5]:
        print(f"    - {hex(w.hwnd)} [{w.process_name}] class={w.class_name} title={w.title!r}")

    with InputClient(sys_backend) as client:
        cur = sys_backend.get_cursor_pos()
        print(f"[4] Current cursor: {cur}")
        client.move_relative(
            20,
            0,
            profile=MoveProfile(kind=MoveKind.BEZIER, duration_ms=120),
        )
        client.wait_random(60, 120, distribution=DelayDistribution.GAUSSIAN)
        client.move_relative(
            -20,
            0,
            profile=MoveProfile(kind=MoveKind.LINEAR, duration_ms=100),
        )
        print("[5] Foreground SendInput move smoke passed.")

    # Optional Notepad background message probe
    notepad_target = WindowTarget(process_name="notepad.exe")
    try:
        msg_backend = create_backend(InputMode.WINDOW_MESSAGE)
        conn = msg_backend.test_window_connection(notepad_target)
        print(f"[6] Notepad WindowMessage probe: {conn}")
    except Exception as exc:
        print(f"[6] Notepad not running or inaccessible (optional check skipped): {exc}")

    print("[OK] Windows smoke test completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
