from __future__ import annotations

import ast
import json
from pathlib import Path

from typer.testing import CliRunner

from win_input_sim.cli.main import app

runner = CliRunner()


def test_schema_and_guide_commands() -> None:
    res_schema = runner.invoke(app, ["schema"])
    assert res_schema.exit_code == 0
    data = json.loads(res_schema.stdout)
    assert data["title"] == "Workflow"

    res_guide_md = runner.invoke(app, ["guide"])
    assert res_guide_md.exit_code == 0
    assert "win-sim" in res_guide_md.stdout

    res_guide_json = runner.invoke(app, ["guide", "--format", "json"])
    assert res_guide_json.exit_code == 0
    gdata = json.loads(res_guide_json.stdout)
    assert "minimal_workflow_example" in gdata
    assert gdata["exit_codes"]["4"] == "PRIVILEGE_ERROR_UIPI"


def test_windows_mouse_key_wait_dry_run_commands() -> None:
    res = runner.invoke(app, ["windows", "list", "--dry-run", "--json"])
    assert res.exit_code == 0
    wdata = json.loads(res.stdout)
    assert wdata["ok"] is True
    assert wdata["count"] >= 3

    res_children = runner.invoke(app, ["windows", "children", "0x00100100", "--dry-run", "--json"])
    assert res_children.exit_code == 0
    assert json.loads(res_children.stdout)["count"] == 1

    res_move = runner.invoke(
        app,
        [
            "mouse",
            "move",
            "300",
            "200",
            "--profile",
            "bezier",
            "--duration-ms",
            "50",
            "--dry-run",
            "--json",
        ],
    )
    assert res_move.exit_code == 0
    assert json.loads(res_move.stdout)["position"] == [300, 200]

    res_click = runner.invoke(
        app,
        [
            "mouse",
            "click",
            "--x",
            "50",
            "--y",
            "60",
            "--space",
            "client",
            "--mode",
            "message",
            "--process",
            "notepad.exe",
            "--dry-run",
            "--json",
        ],
    )
    assert res_click.exit_code == 0
    assert json.loads(res_click.stdout)["ok"] is True

    res_ic = runner.invoke(
        app,
        ["mouse", "interval-click", "--interval-ms", "100", "--count", "3", "--dry-run", "--json"],
    )
    assert res_ic.exit_code == 0
    assert json.loads(res_ic.stdout)["executed"] == 3

    res_key = runner.invoke(app, ["key", "hotkey", "ctrl+s", "--dry-run", "--json"])
    assert res_key.exit_code == 0
    assert json.loads(res_key.stdout)["keys"] == ["ctrl", "s"]

    res_type = runner.invoke(app, ["key", "type", "你好AI", "--dry-run", "--json"])
    assert res_type.exit_code == 0
    assert json.loads(res_type.stdout)["length"] == 4

    res_wait = runner.invoke(
        app, ["wait", "--random", "50..150", "--dist", "gaussian", "--dry-run", "--json"]
    )
    assert res_wait.exit_code == 0
    assert 50.0 <= json.loads(res_wait.stdout)["waited_ms"] <= 150.0


def test_validate_run_stdin_schedule_record_and_export_py(tmp_path: Path) -> None:
    wf_json = json.dumps(
        {
            "schema_version": "1.0",
            "name": "AI Piped Workflow",
            "default_backend": "window_message",
            "default_target": {"process_name": "notepad.exe"},
            "steps": [
                {"type": "wait_window", "state": "exists", "timeout_ms": 1000},
                {"type": "click", "pos": {"x": 20, "y": 30, "space": "window_client"}},
                {"type": "wait", "kind": "fixed", "ms": 50},
                {"type": "type_text", "text": "hello"},
            ],
        }
    )

    res_val = runner.invoke(app, ["validate", "-", "--json"], input=wf_json)
    assert res_val.exit_code == 0
    assert json.loads(res_val.stdout)["valid"] is True

    res_run = runner.invoke(
        app, ["run", "-", "--dry-run", "--speed", "2.0", "--json"], input=wf_json
    )
    assert res_run.exit_code == 0
    rdata = json.loads(res_run.stdout)
    assert rdata["status"] == "completed"
    assert rdata["steps_executed"] == 4

    py_out = tmp_path / "piped.py"
    res_exp = runner.invoke(app, ["export-py", "-", "--out", str(py_out), "--json"], input=wf_json)
    assert res_exp.exit_code == 0
    ast.parse(py_out.read_text(encoding="utf-8"))

    wf_file = tmp_path / "sched.json"
    wf_file.write_text(wf_json, encoding="utf-8")
    res_sched = runner.invoke(
        app,
        [
            "schedule",
            "run",
            str(wf_file),
            "--interval-s",
            "1.0",
            "--max-runs",
            "2",
            "--dry-run",
            "--json",
        ],
    )
    assert res_sched.exit_code == 0
    assert json.loads(res_sched.stdout)["runs"] == 2

    rec_wf = tmp_path / "recorded.json"
    rec_py = tmp_path / "recorded.py"
    res_rec = runner.invoke(
        app,
        [
            "record",
            "--out",
            str(rec_wf),
            "--py-out",
            str(rec_py),
            "--dry-run",
            "--json",
        ],
    )
    assert res_rec.exit_code == 0
    assert rec_wf.exists() and rec_py.exists()
    ast.parse(rec_py.read_text(encoding="utf-8"))


def test_cli_standard_exit_codes() -> None:
    # Exit code 2: Schema validation failure
    res_bad = runner.invoke(app, ["validate", "-", "--json"], input='{"schema_version":"9.9"}')
    assert res_bad.exit_code == 2
    assert json.loads(res_bad.stdout)["exit_code"] == 2

    # Exit code 3: Window not found
    res_missing = runner.invoke(
        app,
        [
            "mouse",
            "click",
            "--mode",
            "message",
            "--window-title",
            "NoSuchWin999",
            "--dry-run",
            "--json",
        ],
    )
    assert res_missing.exit_code == 3
    assert json.loads(res_missing.stdout)["exit_code"] == 3

    # Exit code 4: UIPI privilege blocked (mock cmd.exe is elevated)
    res_uipi = runner.invoke(
        app,
        ["mouse", "click", "--mode", "message", "--process", "cmd.exe", "--dry-run", "--json"],
    )
    assert res_uipi.exit_code == 4
    assert json.loads(res_uipi.stdout)["exit_code"] == 4

    # Exit code 5: Wait window timeout
    res_timeout = runner.invoke(
        app,
        ["wait", "--window-title", "NeverAppears", "--timeout-s", "0.2", "--dry-run", "--json"],
    )
    assert res_timeout.exit_code == 5
    assert json.loads(res_timeout.stdout)["exit_code"] == 5
