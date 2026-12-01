from __future__ import annotations

import json
from pathlib import Path

import typer

from win_input_sim.cli.common import exit_with_error
from win_input_sim.core.models import SCHEMA_VERSION, export_workflow_json_schema

_GUIDE_MARKDOWN = """# win-sim AI & CLI Quick Guide

## 标准 AI 自动化流程
1. 探测目标窗口：
   `win-sim windows list --json`
2. 获取编排 Schema（确保字段零误差）：
   `win-sim schema`
3. 生成编排 JSON 并先校验：
   `cat flow.json | win-sim validate - --json`
4. 无副作用演练验证：
   `cat flow.json | win-sim run - --dry-run --json`
5. 真实执行（带防挂死超时保护）：
   `win-sim run flow.json --timeout-s 60 --json`

## 常用单步命令
- 鼠标移动：`win-sim mouse move 500 300 --profile bezier --duration-ms 200 --json`
- 后台点击：`win-sim mouse click --x 120 --y 80 --space client --mode message --process notepad.exe`
- 间隔连点：`win-sim mouse interval-click --x 500 --y 300 --interval-ms 500 --count 10 --json`
- 组合键：`win-sim key hotkey ctrl+s --json`
- 输入文本：`win-sim key type "Hello 世界" --interval-ms 25 --json`
- 延时/等待：`win-sim wait --random 200..500 --dist gaussian --json`
- 等待窗口：`win-sim wait --window-title "记事本" --state visible --timeout-s 10 --json`
- 定时执行：`win-sim schedule run flow.json --cron "*/5 * * * *" --max-runs 3 --json`
- 录制脚本：`win-sim record --out flow.json --py-out flow.py --duration-s 10 --json`
- 导出 Python：`win-sim export-py flow.json --out flow.py`

## 标准退出码
- `0`  成功
- `2`  参数或 Schema 校验失败
- `3`  目标窗口未找到
- `4`  权限 / Windows UIPI 不足（需管理员启动）
- `5`  条件等待或总执行超时
- `130` 急停热键或 Ctrl+C 中断
"""

_GUIDE_JSON = {
    "schema_version": SCHEMA_VERSION,
    "recommended_ai_pipeline": [
        "win-sim windows list --json",
        "win-sim schema",
        "win-sim validate flow.json --json",
        "win-sim run flow.json --dry-run --json",
        "win-sim run flow.json --timeout-s 60 --json",
    ],
    "exit_codes": {
        "0": "OK",
        "2": "VALIDATION_ERROR",
        "3": "WINDOW_NOT_FOUND",
        "4": "PRIVILEGE_ERROR_UIPI",
        "5": "TIMEOUT",
        "130": "CANCELLED",
    },
    "minimal_workflow_example": {
        "schema_version": SCHEMA_VERSION,
        "name": "AI Minimal Example",
        "default_backend": "window_message",
        "default_target": {"process_name": "notepad.exe"},
        "steps": [
            {"type": "wait_window", "state": "exists", "timeout_ms": 5000},
            {
                "type": "click",
                "pos": {"x": 120, "y": 80, "space": "window_client"},
                "button": "left",
                "count": 1,
            },
            {"type": "wait", "kind": "random", "min_ms": 100, "max_ms": 300},
            {"type": "type_text", "text": "Hello from AI!", "interval_ms": 20},
        ],
    },
}


def schema_command(
    fmt: str = typer.Option("json-schema", "--format", help="输出格式（json-schema）"),
) -> None:
    """输出 Workflow 的完整 JSON Schema（供 AI 准确构造编排）。"""
    schema = export_workflow_json_schema()
    typer.echo(json.dumps(schema, ensure_ascii=False, indent=2))


def guide_command(
    fmt: str = typer.Option("markdown", "--format", help="输出格式: markdown|json"),
) -> None:
    """输出面向 AI 代理与脚本用户的命令速查和最小编排示例。"""
    if fmt.strip().lower() == "json":
        typer.echo(json.dumps(_GUIDE_JSON, ensure_ascii=False, indent=2))
    else:
        typer.echo(_GUIDE_MARKDOWN)


def gui_command(
    workflow_file: Path | None = typer.Argument(
        None, help="可选：启动桌面界面并直接加载指定编排文件"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="以跨平台演练模式启动界面"),
) -> None:
    """启动 PySide6 桌面可视化编排与录制界面。"""
    try:
        try:
            from win_input_sim.gui.app import launch_gui
        except ImportError:
            import subprocess
            import sys

            sibling = Path(sys.executable).resolve().parent / "win-sim-gui.exe"
            if sibling.exists():
                cmd = [str(sibling)]
                if workflow_file is not None:
                    cmd.append(str(workflow_file))
                subprocess.Popen(cmd)
                raise typer.Exit(code=0) from None
            raise

        code = launch_gui(workflow_path=workflow_file, dry_run=dry_run)
        raise typer.Exit(code=code)
    except typer.Exit:
        raise
    except Exception as exc:
        exit_with_error(exc, as_json=False)
