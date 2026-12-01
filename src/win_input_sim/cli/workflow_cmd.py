from __future__ import annotations

import sys
import time
from pathlib import Path

import typer

from win_input_sim.backends.base import RealClock, VirtualClock
from win_input_sim.backends.dry_run import DryRunBackend
from win_input_sim.backends.factory import create_backend
from win_input_sim.backends.win32.hook_recorder import Win32HookRecorder
from win_input_sim.cli.common import (
    admin_warning_meta,
    build_target,
    emit_result,
    exit_with_error,
    parse_mode,
)
from win_input_sim.core.config import load_app_config
from win_input_sim.core.errors import SchemaValidationError
from win_input_sim.core.models import (
    AtTimeTrigger,
    CronTrigger,
    DelayTrigger,
    IntervalTrigger,
    MouseButton,
    MouseMoveRecordMode,
    RawInputEvent,
    RecordingOptions,
    Trigger,
    Workflow,
)
from win_input_sim.orchestrator.engine import WorkflowEngine
from win_input_sim.orchestrator.scheduler import run_scheduled_blocking
from win_input_sim.orchestrator.serializer import (
    load_workflow,
    parse_workflow_text,
    save_workflow,
)
from win_input_sim.recorder.base import MockRecorderBackend, RecorderBackend
from win_input_sim.recorder.codegen import PythonScriptGenerator
from win_input_sim.recorder.session import RecorderSession

schedule_app = typer.Typer(help="按时间点、延迟、周期或 Cron 定时执行编排文件")


def _read_workflow_source(source: str) -> Workflow:
    if source == "-":
        return parse_workflow_text(sys.stdin.read())
    return load_workflow(source)


def validate_command(
    source: str = typer.Argument(..., help="编排文件路径（.json/.yaml）或 '-' 从 stdin 读取"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    """校验编排文件是否符合 Schema 规范（供 AI 执行前自检）。"""
    try:
        wf = _read_workflow_source(source)
        emit_result(
            {
                "ok": True,
                "valid": True,
                "schema_version": wf.schema_version,
                "workflow_id": wf.id,
                "name": wf.name,
                "steps_count": len(wf.steps),
                "default_backend": wf.default_backend.value,
            },
            as_json=as_json,
            human_text=(
                f"Valid workflow '{wf.name}' (schema={wf.schema_version}, "
                f"steps={len(wf.steps)}, backend={wf.default_backend.value})"
            ),
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


def run_command(
    source: str = typer.Argument(..., help="编排文件路径（.json/.yaml）或 '-' 从 stdin 读取"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    speed: float | None = typer.Option(None, "--speed", help="覆盖全局播放倍速（如 2.0）"),
    loop: int | None = typer.Option(
        None, "--loop", min=0, help="覆盖整条流程循环次数（0 表示一直循环直到停止或超时）"
    ),
    loop_gap_ms: int | None = typer.Option(
        None, "--loop-gap-ms", min=0, help="覆盖每轮循环结束后的间隔毫秒数"
    ),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="总执行超时秒数，防挂死"),
    mode: str | None = typer.Option(None, "--mode", help="覆盖后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="覆盖目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="覆盖目标窗口标题"),
    window_class: str | None = typer.Option(None, "--window-class", help="覆盖目标窗口类名"),
    process_name: str | None = typer.Option(None, "--process", help="覆盖目标进程名"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    """执行 JSON/YAML 编排文件（支持 stdin 管道：`cat flow.json | win-sim run -`）。"""
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        wf = _read_workflow_source(source)
        override_mode = parse_mode(mode, fallback_default=False) if mode else None
        explicit_target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            window_class=window_class,
            process_name=process_name,
            inherit_config=False,
        )
        cfg = load_app_config()
        backend = DryRunBackend(clock=VirtualClock()) if dry_run else None
        engine = WorkflowEngine(
            backend=backend,
            dry_run=dry_run,
            fallback_target=cfg.default_target,
        )
        res = engine.run(
            wf,
            speed_scale=speed,
            timeout_s=timeout_s,
            override_target=explicit_target,
            override_mode=override_mode,
            loop_count=loop,
            loop_gap_ms=loop_gap_ms,
        )
        recorded_count = len(backend.events) if isinstance(backend, DryRunBackend) else None
        emit_result(
            {
                "ok": True,
                "workflow_id": res.workflow_id,
                "workflow_name": res.workflow_name,
                "status": res.status,
                "rounds_completed": res.rounds_completed,
                "steps_executed": res.steps_executed,
                "steps_skipped": res.steps_skipped,
                "elapsed_ms": res.elapsed_ms,
                "dry_run": dry_run,
                "recorded_events": recorded_count,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=(
                f"Completed '{res.workflow_name}': rounds={res.rounds_completed}, "
                f"executed={res.steps_executed}, skipped={res.steps_skipped}, "
                f"elapsed={res.elapsed_ms:.1f}ms"
            ),
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@schedule_app.command("run")
def schedule_run(
    source: str = typer.Argument(..., help="编排文件路径（.json/.yaml）或 '-' 从 stdin 读取"),
    at: str | None = typer.Option(None, "--at", help="在指定时间执行（HH:MM:SS 或 ISO-8601）"),
    delay_s: float | None = typer.Option(None, "--delay-s", help="延迟 N 秒后执行"),
    interval_s: float | None = typer.Option(None, "--interval-s", help="每隔 N 秒循环执行"),
    cron: str | None = typer.Option(None, "--cron", help="Cron 表达式（如 '*/5 * * * *'）"),
    max_runs: int | None = typer.Option(None, "--max-runs", help="周期/Cron 最大执行次数"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式（虚拟时钟快进）"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    """按定时触发器执行编排任务。"""
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        wf = _read_workflow_source(source)
        trigger: Trigger | None = None
        if at is not None:
            trigger = AtTimeTrigger(run_at=at)
        elif delay_s is not None:
            trigger = DelayTrigger(delay_s=delay_s)
        elif interval_s is not None:
            trigger = IntervalTrigger(
                interval_s=interval_s, max_runs=max_runs or (1 if dry_run else None)
            )
        elif cron is not None:
            trigger = CronTrigger(expression=cron, max_runs=max_runs or (1 if dry_run else None))
        elif wf.triggers:
            trigger = wf.triggers[0]
        else:
            raise SchemaValidationError(
                "Specify one of --at, --delay-s, --interval-s, --cron, "
                "or define triggers in workflow"
            )

        clock = VirtualClock() if dry_run else RealClock()
        backend = DryRunBackend(clock=clock) if dry_run else None
        engine = WorkflowEngine(backend=backend, dry_run=dry_run)
        results = run_scheduled_blocking(wf, trigger, engine=engine, clock=clock)
        emit_result(
            {
                "ok": True,
                "workflow_name": wf.name,
                "trigger_type": trigger.type,
                "runs": len(results),
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Scheduled '{wf.name}' ({trigger.type}) finished {len(results)} run(s)",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


def record_command(
    out: Path = typer.Option(..., "--out", help="输出编排文件路径（.json 或 .yaml）"),
    py_out: Path | None = typer.Option(None, "--py-out", help="同时导出独立可执行 Python 脚本路径"),
    duration_s: float = typer.Option(
        5.0, "--duration-s", help="录制持续秒数（或 Ctrl+C 提前结束）"
    ),
    move_mode: str = typer.Option(
        "endpoints_and_drag",
        "--move-mode",
        help="鼠标移动录制: none|endpoints_and_drag|sampled_path",
    ),
    mode: str = typer.Option("system", "--mode", help="生成流程的默认后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="绑定目标窗口 HWND（记录客户区坐标）"),
    window_title: str | None = typer.Option(None, "--window-title", help="绑定目标窗口标题"),
    process_name: str | None = typer.Option(None, "--process", help="绑定目标窗口进程名"),
    name: str = typer.Option("Recorded Workflow", "--name", help="生成编排名称"),
    dry_run: bool = typer.Option(False, "--dry-run", help="使用模拟录制事件演练"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    """录制鼠标与键盘操作并输出编排文件（可选同时导出 .py 脚本）。"""
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            process_name=process_name,
            inherit_config=True,
        )
        opts = RecordingOptions(
            record_mouse_move=MouseMoveRecordMode(move_mode.lower()),
            target_window=target,
            backend_mode=eff_mode,
        )

        window_origin: tuple[int, int] | None = None
        if target is not None and not target.is_empty():
            probe_backend = create_backend(eff_mode, dry_run=dry_run)
            info = probe_backend.resolve_window(target)
            window_origin = info.client_origin

        rec_backend: RecorderBackend
        if dry_run:
            sample = [
                RawInputEvent(
                    timestamp_ms=100, kind="mouse_down", x=220, y=260, button=MouseButton.LEFT
                ),
                RawInputEvent(
                    timestamp_ms=140, kind="mouse_up", x=220, y=260, button=MouseButton.LEFT
                ),
                RawInputEvent(timestamp_ms=400, kind="key_down", key="enter"),
                RawInputEvent(timestamp_ms=440, kind="key_up", key="enter"),
            ]
            rec_backend = MockRecorderBackend(scripted_events=sample)
        else:
            rec_backend = Win32HookRecorder(record_keyboard=opts.record_keyboard)

        session = RecorderSession(rec_backend, options=opts, window_origin=window_origin)
        session.start()
        try:
            if not dry_run:
                print(
                    f"Recording for {duration_s:.1f}s... Press Ctrl+C to stop early.",
                    file=sys.stderr,
                )
                time.sleep(max(0.1, duration_s))
        except KeyboardInterrupt:
            pass
        result = session.stop(workflow_name=name)

        saved_wf = save_workflow(result.workflow, out)
        saved_py: Path | None = None
        if py_out is not None:
            py_out.parent.mkdir(parents=True, exist_ok=True)
            py_out.write_text(PythonScriptGenerator().generate(result.workflow), encoding="utf-8")
            saved_py = py_out

        emit_result(
            {
                "ok": True,
                "workflow_file": str(saved_wf),
                "python_script": str(saved_py) if saved_py else None,
                "raw_events": result.event_count,
                "compiled_steps": len(result.workflow.steps),
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=(
                f"Recorded {result.event_count} events -> {len(result.workflow.steps)} steps; "
                f"saved to {saved_wf}" + (f" and {saved_py}" if saved_py else "")
            ),
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


def export_py_command(
    source: str = typer.Argument(..., help="编排文件路径（.json/.yaml）或 '-' 从 stdin 读取"),
    out: Path | None = typer.Option(None, "--out", help="输出 .py 文件路径（省略则打印到 stdout）"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    """将 JSON/YAML 编排文件导出为独立可读可执行的 Python (.py) 脚本。"""
    try:
        wf = _read_workflow_source(source)
        code = PythonScriptGenerator().generate(wf)
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(code, encoding="utf-8")
            emit_result(
                {"ok": True, "out": str(out), "lines": len(code.splitlines())},
                as_json=as_json,
                human_text=f"Exported Python script to {out}",
            )
        else:
            if as_json:
                emit_result({"ok": True, "code": code}, as_json=True)
            else:
                typer.echo(code)
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)
