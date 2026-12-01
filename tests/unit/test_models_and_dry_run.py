from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from win_input_sim.backends.dry_run import DryRunBackend
from win_input_sim.core.config import AppConfig, load_app_config, save_app_config
from win_input_sim.core.errors import PrivilegeError, WindowNotFoundError
from win_input_sim.core.models import (
    ClickStep,
    CoordSpace,
    DelayPolicy,
    InputMode,
    IntervalClickStep,
    LoopStep,
    MouseButton,
    Point,
    WaitStep,
    WindowStateCondition,
    WindowTarget,
    Workflow,
    export_workflow_json_schema,
)


def test_workflow_roundtrip_and_json_schema() -> None:
    wf = Workflow(
        name="Demo Flow",
        default_backend=InputMode.WINDOW_MESSAGE,
        default_target=WindowTarget(process_name="notepad.exe", class_name="Notepad"),
        delay_policy=DelayPolicy(speed_scale=1.5, step_gap_ms=20),
        steps=[
            ClickStep(pos=Point(x=100, y=200, space=CoordSpace.WINDOW_CLIENT), count=2),
            WaitStep(kind="random", min_ms=50, max_ms=150),
            LoopStep(
                count=3,
                steps=[
                    IntervalClickStep(interval_ms=200, count=2),
                ],
            ),
        ],
    )
    dumped = wf.model_dump_json()
    loaded = Workflow.model_validate_json(dumped)
    assert loaded.name == "Demo Flow"
    assert len(loaded.steps) == 3
    assert isinstance(loaded.steps[2], LoopStep)
    assert len(loaded.steps[2].steps) == 1

    schema = export_workflow_json_schema()
    assert schema["title"] == "Workflow"
    assert "steps" in schema["properties"]


def test_model_validation_rejects_invalid_inputs() -> None:
    with pytest.raises(ValidationError):
        Workflow(schema_version="2.0")

    with pytest.raises(ValidationError):
        WaitStep(kind="fixed")

    with pytest.raises(ValidationError):
        WaitStep(kind="random", min_ms=200, max_ms=100)

    with pytest.raises(ValidationError):
        IntervalClickStep(interval_ms=100, count=-1)

    # count=0 or None means continuous loop until stopped
    inf_click = IntervalClickStep(interval_ms=100, count=0)
    assert inf_click.count == 0
    inf_loop = LoopStep(count=0)
    assert inf_loop.infinite is True

    with pytest.raises(ValidationError):
        LoopStep(count=None, duration_s=None, infinite=False)


def test_app_config_persistence(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(
        default_mode=InputMode.WINDOW_MESSAGE,
        default_target=WindowTarget(process_name="notepad.exe", title_contains="记事本"),
        prompt_admin_on_startup=False,
    )
    save_app_config(cfg, cfg_file)
    reloaded = load_app_config(cfg_file)
    assert reloaded.default_mode == InputMode.WINDOW_MESSAGE
    assert reloaded.default_target is not None
    assert reloaded.default_target.process_name == "notepad.exe"
    assert reloaded.prompt_admin_on_startup is False


def test_dry_run_backend_records_events_and_resolves_windows() -> None:
    backend = DryRunBackend()
    wins = backend.list_windows()
    assert len(wins) >= 3

    target = WindowTarget(process_name="notepad.exe", class_name="Notepad")
    info = backend.resolve_window(target)
    assert info.hwnd == 0x00100100
    assert backend.check_window_state(target, WindowStateCondition.ACTIVE) is True

    child_target = WindowTarget(
        process_name="notepad.exe",
        class_name="Notepad",
        child_path=["Edit"],
    )
    child = backend.resolve_window(child_target)
    assert child.hwnd == 0x00100101

    rx, ry = backend.move_mouse(10, 20, space=CoordSpace.WINDOW_CLIENT, target=target)
    assert (rx, ry) == (118, 172)

    backend.mouse_down(MouseButton.LEFT, target=target)
    backend.mouse_up(MouseButton.LEFT, target=target)
    backend.key_down("ctrl", target=target)
    backend.key_up("ctrl", target=target)
    backend.type_char("A", target=target)
    assert [e.action for e in backend.events] == [
        "mouse_move",
        "mouse_down",
        "mouse_up",
        "key_down",
        "key_up",
        "type_char",
    ]

    with pytest.raises(WindowNotFoundError):
        backend.resolve_window(WindowTarget(title_contains="DoesNotExist"))

    with pytest.raises(PrivilegeError):
        backend.mouse_down(
            MouseButton.LEFT,
            target=WindowTarget(process_name="cmd.exe"),
        )


def test_list_processes_and_pid_only_target_no_openprocess() -> None:
    backend = DryRunBackend()
    procs = backend.list_processes()
    assert len(procs) >= 3
    pids = {p.pid for p in procs}
    assert all(pid > 0 for pid in pids)

    pid_target = WindowTarget(pid=procs[0].pid)
    assert pid_target.summary() == f"pid={procs[0].pid}"
    resolved = backend.resolve_window(pid_target)
    assert resolved.pid == procs[0].pid

    # Ensure win32 window module uses ONLY click-style EnumWindows (no process/child scanning)
    win_src = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "win_input_sim"
        / "backends"
        / "win32"
        / "window.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "OpenProcess",
        "OpenProcessToken",
        "QueryFullProcessImageName",
        "CreateToolhelp32Snapshot",
        "Process32FirstW",
        "Process32NextW",
        "EnumChildWindows",
        "WindowFromPoint",
        "GetWindowRect",
        "GetClientRect",
        "check_uipi_conflict",
    ):
        assert f"user32.{forbidden}" not in win_src
        assert f"kernel32.{forbidden}" not in win_src
        assert f"advapi32.{forbidden}" not in win_src
    assert "user32.EnumWindows" in win_src
