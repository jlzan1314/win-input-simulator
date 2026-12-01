from __future__ import annotations

import sys

import typer

from win_input_sim import __version__
from win_input_sim.cli.actions import key_app, mouse_app, wait_command, windows_app
from win_input_sim.cli.meta_cmd import gui_command, guide_command, schema_command
from win_input_sim.cli.workflow_cmd import (
    export_py_command,
    record_command,
    run_command,
    schedule_app,
    validate_command,
)

app = typer.Typer(
    name="win-sim",
    help="Windows 非侵入式鼠标键盘模拟、脚本录制、延时编排与 AI 友好命令行工具。",
    no_args_is_help=True,
    add_completion=False,
)

app.add_typer(windows_app, name="windows")
app.add_typer(mouse_app, name="mouse")
app.add_typer(key_app, name="key")
app.add_typer(schedule_app, name="schedule")

app.command("wait")(wait_command)
app.command("validate")(validate_command)
app.command("run")(run_command)
app.command("record")(record_command)
app.command("export-py")(export_py_command)
app.command("schema")(schema_command)
app.command("guide")(guide_command)
app.command("gui")(gui_command)


@app.command("version")
def version_command() -> None:
    """显示版本号。"""
    typer.echo(f"win-input-simulator {__version__}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    app()


if __name__ == "__main__":
    main()
