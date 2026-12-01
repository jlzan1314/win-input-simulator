from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

from win_input_sim.backends.win32.ctypes_defs import (
    LLKHF_INJECTED,
    LLMHF_INJECTED,
    WM_KEYDOWN,
    WM_LBUTTONDOWN,
    WM_MOUSEWHEEL,
)
from win_input_sim.backends.win32.hook_recorder import (
    decode_keyboard_hook_event,
    decode_mouse_hook_event,
)
from win_input_sim.core.models import (
    ClickStep,
    CoordSpace,
    DragStep,
    HotkeyStep,
    KeyStep,
    MouseButton,
    MouseMoveRecordMode,
    RawInputEvent,
    RecordingOptions,
    ScrollStep,
    WaitStep,
    WindowTarget,
)
from win_input_sim.recorder.base import MockRecorderBackend
from win_input_sim.recorder.codegen import PythonScriptGenerator
from win_input_sim.recorder.compiler import EventCompiler
from win_input_sim.recorder.session import RecorderSession


def test_hook_event_decoders() -> None:
    ev_down = decode_mouse_hook_event(WM_LBUTTONDOWN, 100, 200, 0, LLMHF_INJECTED, 12.5)
    assert ev_down is not None
    assert ev_down.kind == "mouse_down"
    assert ev_down.button == MouseButton.LEFT
    assert ev_down.injected is True

    # Negative wheel delta (-120 packed in high 16 bits)
    neg_delta = ((-120) & 0xFFFF) << 16
    ev_wheel = decode_mouse_hook_event(WM_MOUSEWHEEL, 50, 60, neg_delta, 0, 20.0)
    assert ev_wheel is not None
    assert ev_wheel.wheel_delta == -120

    ev_key = decode_keyboard_hook_event(WM_KEYDOWN, 0x41, 0x1E, LLKHF_INJECTED, 30.0)
    assert ev_key is not None
    assert ev_key.key == "a"
    assert ev_key.injected is True


def test_event_compiler_merges_clicks_drags_hotkeys_and_filters_noise() -> None:
    raw = [
        # Injected event (must be filtered)
        RawInputEvent(
            timestamp_ms=5, kind="mouse_down", x=10, y=10, button=MouseButton.LEFT, injected=True
        ),
        RawInputEvent(
            timestamp_ms=10, kind="mouse_up", x=10, y=10, button=MouseButton.LEFT, injected=True
        ),
        # Self-app click (must be filtered)
        RawInputEvent(
            timestamp_ms=15, kind="mouse_down", x=20, y=20, button=MouseButton.LEFT, hwnd=0x777
        ),
        RawInputEvent(
            timestamp_ms=25, kind="mouse_up", x=20, y=20, button=MouseButton.LEFT, hwnd=0x777
        ),
        # Double-click at (300, 400)
        RawInputEvent(timestamp_ms=100, kind="mouse_down", x=300, y=400, button=MouseButton.LEFT),
        RawInputEvent(timestamp_ms=130, kind="mouse_up", x=300, y=400, button=MouseButton.LEFT),
        RawInputEvent(timestamp_ms=220, kind="mouse_down", x=301, y=401, button=MouseButton.LEFT),
        RawInputEvent(timestamp_ms=250, kind="mouse_up", x=301, y=401, button=MouseButton.LEFT),
        # Wait ~500ms, then drag (300, 400) -> (450, 500)
        RawInputEvent(timestamp_ms=750, kind="mouse_down", x=300, y=400, button=MouseButton.LEFT),
        RawInputEvent(timestamp_ms=950, kind="mouse_up", x=450, y=500, button=MouseButton.LEFT),
        # Scroll
        RawInputEvent(timestamp_ms=1050, kind="mouse_wheel", x=450, y=500, wheel_delta=-120),
        # Hotkey ctrl+s with auto-repeat on ctrl
        RawInputEvent(timestamp_ms=1200, kind="key_down", key="lctrl"),
        RawInputEvent(timestamp_ms=1210, kind="key_down", key="lctrl"),
        RawInputEvent(timestamp_ms=1220, kind="key_down", key="s"),
        RawInputEvent(timestamp_ms=1260, kind="key_up", key="s"),
        RawInputEvent(timestamp_ms=1280, kind="key_up", key="lctrl"),
        # Single key tap
        RawInputEvent(timestamp_ms=1400, kind="key_down", key="enter"),
        RawInputEvent(timestamp_ms=1430, kind="key_up", key="enter"),
    ]

    opts = RecordingOptions(
        record_mouse_move=MouseMoveRecordMode.ENDPOINTS_AND_DRAG,
        ignore_injected=True,
        ignore_app_hwnd=0x777,
        target_window=WindowTarget(process_name="notepad.exe"),
        min_delay_ms=50,
    )
    compiler = EventCompiler()
    wf = compiler.compile(raw, opts, window_origin=(100, 200))

    click_steps = [s for s in wf.steps if isinstance(s, ClickStep)]
    drag_steps = [s for s in wf.steps if isinstance(s, DragStep)]
    scroll_steps = [s for s in wf.steps if isinstance(s, ScrollStep)]
    hotkey_steps = [s for s in wf.steps if isinstance(s, HotkeyStep)]
    key_steps = [s for s in wf.steps if isinstance(s, KeyStep)]
    wait_steps = [s for s in wf.steps if isinstance(s, WaitStep)]

    assert len(click_steps) == 1
    assert click_steps[0].count == 2
    assert click_steps[0].pos is not None
    assert click_steps[0].pos.space == CoordSpace.WINDOW_CLIENT
    assert (click_steps[0].pos.x, click_steps[0].pos.y) == (200, 200)

    assert len(drag_steps) == 1
    assert (drag_steps[0].start.x, drag_steps[0].start.y) == (200, 200)
    assert (drag_steps[0].end.x, drag_steps[0].end.y) == (350, 300)

    assert len(scroll_steps) == 1
    assert scroll_steps[0].delta == -120

    assert len(hotkey_steps) == 1
    assert hotkey_steps[0].keys == ["ctrl", "s"]

    assert len(key_steps) == 1
    assert key_steps[0].key == "enter"
    assert len(wait_steps) >= 3


def test_recorder_session_and_python_codegen_execution(tmp_path: Path) -> None:
    events = [
        RawInputEvent(timestamp_ms=10, kind="mouse_down", x=50, y=60, button=MouseButton.LEFT),
        RawInputEvent(timestamp_ms=40, kind="mouse_up", x=50, y=60, button=MouseButton.LEFT),
        # Control hotkey ctrl+alt+r should be stripped by session
        RawInputEvent(timestamp_ms=100, kind="key_down", key="ctrl"),
        RawInputEvent(timestamp_ms=105, kind="key_down", key="alt"),
        RawInputEvent(timestamp_ms=110, kind="key_down", key="r"),
        RawInputEvent(timestamp_ms=130, kind="key_up", key="r"),
        RawInputEvent(timestamp_ms=140, kind="key_up", key="alt"),
        RawInputEvent(timestamp_ms=150, kind="key_up", key="ctrl"),
    ]
    mock_rec = MockRecorderBackend(scripted_events=events)
    session = RecorderSession(mock_rec)
    session.start()
    result = session.stop(workflow_name="Recorded Smoke")

    assert result.event_count == len(events)
    assert len(result.workflow.steps) == 1
    assert isinstance(result.workflow.steps[0], ClickStep)

    code = PythonScriptGenerator().generate(result.workflow)
    ast.parse(code)

    script_file = tmp_path / "exported_flow.py"
    script_file.write_text(code, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script_file), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
