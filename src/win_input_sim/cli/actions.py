from __future__ import annotations

import typer

from win_input_sim.backends.base import RealClock, VirtualClock
from win_input_sim.backends.dry_run import DryRunBackend
from win_input_sim.backends.factory import create_backend
from win_input_sim.cli.common import (
    admin_warning_meta,
    build_move_profile,
    build_target,
    emit_result,
    exit_with_error,
    parse_hwnd,
    parse_mode,
    parse_space,
)
from win_input_sim.core.api import InputClient
from win_input_sim.core.errors import SchemaValidationError
from win_input_sim.core.models import (
    DelayDistribution,
    InputMode,
    MouseButton,
    Point,
    ScrollOrientation,
    WindowStateCondition,
)

windows_app = typer.Typer(help="探测和列出当前 Windows 窗口及子窗口信息（供定位与 AI 编排）")
mouse_app = typer.Typer(help="单步鼠标模拟命令（移动/点击/拖拽/滚轮/间隔连点）")
key_app = typer.Typer(help="单步键盘模拟命令（按键/组合键/文本输入/间隔连按）")


# -------------------- windows --------------------


@windows_app.command("list")
def windows_list(
    title: str | None = typer.Option(None, "--title", help="按窗口标题关键字过滤"),
    process: str | None = typer.Option(None, "--process", help="按进程名过滤（如 notepad.exe）"),
    include_invisible: bool = typer.Option(False, "--include-invisible", help="包含不可见窗口"),
    dry_run: bool = typer.Option(False, "--dry-run", help="使用模拟窗口清单演练"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        backend = create_backend(
            InputMode.SYSTEM_SEND_INPUT,
            dry_run=dry_run,
            fallback_dry_run_on_non_windows=dry_run,
        )
        wins = backend.list_windows(
            title_contains=title,
            process_name=process,
            include_invisible=include_invisible,
        )
        rows = [
            {
                "hwnd": hex(w.hwnd),
                "hwnd_int": w.hwnd,
                "title": w.title,
                "class_name": w.class_name,
                "pid": w.pid,
                "process_name": w.process_name,
                "visible": w.visible,
                "active": w.active,
                "is_elevated": w.is_elevated,
                "uipi_blocked": w.uipi_blocked,
                "client_origin": list(w.client_origin),
                "client_size": [w.client_width, w.client_height],
            }
            for w in wins
        ]
        human_lines = [
            f"{r['hwnd']}  [{r['process_name'] or '?'} pid={r['pid']}]  "
            f"class={r['class_name']}  size={r['client_size'][0]}x{r['client_size'][1]}"
            f"{'  [UIPI!]' if r['uipi_blocked'] else ''}  title={r['title']!r}"
            for r in rows
        ]
        emit_result(
            {"ok": True, "count": len(rows), "windows": rows},
            as_json=as_json,
            human_text="\n".join(human_lines) if human_lines else "(未匹配到窗口)",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@windows_app.command("children")
def windows_children(
    hwnd: str = typer.Argument(..., help="父窗口 HWND（支持十进制或 0x 十六进制）"),
    dry_run: bool = typer.Option(False, "--dry-run", help="使用模拟窗口演练"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        parent_hwnd = parse_hwnd(hwnd)
        assert parent_hwnd is not None
        backend = create_backend(InputMode.SYSTEM_SEND_INPUT, dry_run=dry_run)
        children = backend.list_child_windows(parent_hwnd)
        rows = [
            {
                "hwnd": hex(c.hwnd),
                "title": c.title,
                "class_name": c.class_name,
                "client_size": [c.client_width, c.client_height],
            }
            for c in children
        ]
        emit_result(
            {"ok": True, "parent_hwnd": hex(parent_hwnd), "count": len(rows), "children": rows},
            as_json=as_json,
            human_text="\n".join(
                f"{r['hwnd']}  class={r['class_name']}  title={r['title']!r}" for r in rows
            )
            or "(无子窗口)",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


# -------------------- mouse --------------------


@mouse_app.command("move")
def mouse_move(
    x: int = typer.Argument(..., help="目标 X 坐标（或相对偏移 dX）"),
    y: int = typer.Argument(..., help="目标 Y 坐标（或相对偏移 dY）"),
    space: str = typer.Option("screen", "--space", help="坐标系: screen|client|virtual|relative"),
    profile: str = typer.Option("instant", "--profile", help="轨迹: instant|linear|bezier"),
    duration_ms: int = typer.Option(0, "--duration-ms", help="移动耗时（毫秒）"),
    jitter_px: int = typer.Option(0, "--jitter-px", help="随机抖动像素"),
    delay_before_ms: int = typer.Option(0, "--delay-before-ms", help="前置延时（毫秒）"),
    delay_after_ms: int = typer.Option(0, "--delay-after-ms", help="后置延时（毫秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    window_class: str | None = typer.Option(None, "--window-class", help="目标窗口类名"),
    process_name: str | None = typer.Option(None, "--process", help="目标进程名"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        eff_space = parse_space(space)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            window_class=window_class,
            process_name=process_name,
            inherit_config=(
                eff_mode == InputMode.WINDOW_MESSAGE or eff_space.value == "window_client"
            ),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            rx, ry = client.move_to(
                x,
                y,
                space=eff_space,
                profile=build_move_profile(profile, duration_ms, jitter_px),
                delay_before_ms=delay_before_ms,
                delay_after_ms=delay_after_ms,
            )
        events_n = len(backend.events) if isinstance(backend, DryRunBackend) else None
        emit_result(
            {
                "ok": True,
                "action": "mouse.move",
                "mode": eff_mode.value,
                "dry_run": dry_run,
                "position": [rx, ry],
                "recorded_events": events_n,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Moved to ({rx}, {ry}) [{eff_mode.value}{', dry-run' if dry_run else ''}]",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@mouse_app.command("click")
def mouse_click(
    x: int | None = typer.Option(None, "--x", help="点击 X 坐标（省略则原地点击）"),
    y: int | None = typer.Option(None, "--y", help="点击 Y 坐标"),
    space: str = typer.Option("screen", "--space", help="坐标系: screen|client|virtual"),
    button: str = typer.Option("left", "--button", help="按键: left|right|middle|x1|x2"),
    count: int = typer.Option(1, "--count", help="点击次数（2 为双击）"),
    hold_ms: int = typer.Option(40, "--hold-ms", help="按压保持时长（毫秒）"),
    click_gap_ms: int = typer.Option(80, "--click-gap-ms", help="多次点击间隔（毫秒）"),
    profile: str = typer.Option("instant", "--profile", help="移动轨迹: instant|linear|bezier"),
    duration_ms: int = typer.Option(0, "--duration-ms", help="移动耗时（毫秒）"),
    delay_before_ms: int = typer.Option(0, "--delay-before-ms", help="前置延时（毫秒）"),
    delay_after_ms: int = typer.Option(0, "--delay-after-ms", help="后置延时（毫秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    window_class: str | None = typer.Option(None, "--window-class", help="目标窗口类名"),
    process_name: str | None = typer.Option(None, "--process", help="目标进程名"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        if (x is None) != (y is None):
            raise SchemaValidationError("--x and --y must be provided together.")
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        eff_space = parse_space(space)
        pt = Point(x=x, y=y, space=eff_space) if (x is not None and y is not None) else None
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            window_class=window_class,
            process_name=process_name,
            inherit_config=(
                eff_mode == InputMode.WINDOW_MESSAGE or eff_space.value == "window_client"
            ),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            client.click(
                pt,
                button=MouseButton(button.lower()),
                count=count,
                hold_ms=hold_ms,
                click_gap_ms=click_gap_ms,
                move_profile=build_move_profile(profile, duration_ms),
                delay_before_ms=delay_before_ms,
                delay_after_ms=delay_after_ms,
            )
        emit_result(
            {
                "ok": True,
                "action": "mouse.click",
                "button": button.lower(),
                "count": count,
                "pos": [x, y] if pt else None,
                "mode": eff_mode.value,
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Clicked {button} x{count} at {([x, y] if pt else 'current')}",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@mouse_app.command("drag")
def mouse_drag(
    start_x: int = typer.Option(..., "--start-x", help="起点 X"),
    start_y: int = typer.Option(..., "--start-y", help="起点 Y"),
    end_x: int = typer.Option(..., "--end-x", help="终点 X"),
    end_y: int = typer.Option(..., "--end-y", help="终点 Y"),
    space: str = typer.Option("screen", "--space", help="坐标系: screen|client"),
    button: str = typer.Option("left", "--button", help="按键: left|right|middle"),
    duration_ms: int = typer.Option(300, "--duration-ms", help="拖拽耗时（毫秒）"),
    profile: str = typer.Option("linear", "--profile", help="轨迹: linear|bezier"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        eff_space = parse_space(space)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            client.drag(
                Point(x=start_x, y=start_y, space=eff_space),
                Point(x=end_x, y=end_y, space=eff_space),
                button=MouseButton(button.lower()),
                duration_ms=duration_ms,
                move_profile=build_move_profile(profile, duration_ms),
            )
        emit_result(
            {
                "ok": True,
                "action": "mouse.drag",
                "start": [start_x, start_y],
                "end": [end_x, end_y],
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Dragged ({start_x},{start_y}) -> ({end_x},{end_y})",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@mouse_app.command("scroll")
def mouse_scroll(
    delta: int = typer.Argument(..., help="滚动增量（正向上/右，负向下/左，通常 120 倍数）"),
    orientation: str = typer.Option("vertical", "--orientation", help="vertical|horizontal"),
    steps: int = typer.Option(1, "--steps", help="分段次数"),
    interval_ms: int = typer.Option(0, "--interval-ms", help="分段间隔（毫秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            client.scroll(
                delta,
                orientation=ScrollOrientation(orientation.lower()),
                steps=steps,
                interval_ms=interval_ms,
            )
        emit_result(
            {
                "ok": True,
                "action": "mouse.scroll",
                "delta": delta,
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Scrolled {orientation} delta={delta} x{steps}",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@mouse_app.command("interval-click")
def mouse_interval_click(
    x: int | None = typer.Option(None, "--x", help="点击 X 坐标"),
    y: int | None = typer.Option(None, "--y", help="点击 Y 坐标"),
    space: str = typer.Option("screen", "--space", help="坐标系: screen|client"),
    button: str = typer.Option("left", "--button", help="按键: left|right|middle"),
    interval_ms: int = typer.Option(500, "--interval-ms", help="点击间隔（毫秒）"),
    jitter_ms: int = typer.Option(0, "--jitter-ms", help="随机间隔抖动（毫秒）"),
    hold_ms: int = typer.Option(40, "--hold-ms", help="单次按压时长（毫秒）"),
    count: int | None = typer.Option(None, "--count", help="总点击次数"),
    duration_s: float | None = typer.Option(None, "--duration-s", help="总持续秒数"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        if count is None and duration_s is None:
            raise SchemaValidationError("interval-click requires --count or --duration-s")
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        eff_space = parse_space(space)
        pt = Point(x=x, y=y, space=eff_space) if (x is not None and y is not None) else None
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            executed = client.interval_click(
                pt,
                button=MouseButton(button.lower()),
                interval_ms=interval_ms,
                jitter_ms=jitter_ms,
                hold_ms=hold_ms,
                count=count,
                duration_s=duration_s,
            )
        emit_result(
            {
                "ok": True,
                "action": "mouse.interval_click",
                "executed": executed,
                "interval_ms": interval_ms,
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Executed {executed} interval clicks (interval={interval_ms}ms)",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


# -------------------- key --------------------


@key_app.command("tap")
def key_tap(
    key: str = typer.Argument(..., help="按键名（如 enter, space, a, f5）"),
    hold_ms: int = typer.Option(40, "--hold-ms", help="按下保持时长（毫秒）"),
    repeat: int = typer.Option(1, "--repeat", help="重复次数"),
    repeat_gap_ms: int = typer.Option(50, "--repeat-gap-ms", help="重复间隔（毫秒）"),
    delay_before_ms: int = typer.Option(0, "--delay-before-ms", help="前置延时（毫秒）"),
    delay_after_ms: int = typer.Option(0, "--delay-after-ms", help="后置延时（毫秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            client.key_tap(
                key,
                hold_ms=hold_ms,
                repeat=repeat,
                repeat_gap_ms=repeat_gap_ms,
                delay_before_ms=delay_before_ms,
                delay_after_ms=delay_after_ms,
            )
        emit_result(
            {
                "ok": True,
                "action": "key.tap",
                "key": key,
                "repeat": repeat,
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Tapped key '{key}' x{repeat}",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@key_app.command("hotkey")
def key_hotkey(
    keys: str = typer.Argument(..., help="组合键，用 + 分隔（如 ctrl+c 或 ctrl+shift+s）"),
    hold_ms: int = typer.Option(40, "--hold-ms", help="组合键按住时长（毫秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        combo = [k.strip() for k in keys.split("+") if k.strip()]
        if not combo:
            raise SchemaValidationError("hotkey requires at least one key")
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            client.hotkey(combo, hold_ms=hold_ms)
        emit_result(
            {
                "ok": True,
                "action": "key.hotkey",
                "keys": combo,
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Pressed hotkey {'+'.join(combo)}",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@key_app.command("type")
def key_type(
    text: str = typer.Argument(..., help="要输入的文本（默认 Unicode 支持中英文）"),
    interval_ms: int = typer.Option(20, "--interval-ms", help="字符间隔（毫秒）"),
    jitter_ms: int = typer.Option(0, "--jitter-ms", help="字符间隔抖动（毫秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            client.type_text(text, interval_ms=interval_ms, jitter_ms=jitter_ms)
        emit_result(
            {
                "ok": True,
                "action": "key.type",
                "length": len(text),
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Typed {len(text)} chars",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


@key_app.command("interval-key")
def key_interval(
    key: str = typer.Argument(..., help="连按按键名"),
    interval_ms: int = typer.Option(300, "--interval-ms", help="间隔（毫秒）"),
    jitter_ms: int = typer.Option(0, "--jitter-ms", help="随机抖动（毫秒）"),
    hold_ms: int = typer.Option(40, "--hold-ms", help="按压保持（毫秒）"),
    count: int | None = typer.Option(None, "--count", help="总次数"),
    duration_s: float | None = typer.Option(None, "--duration-s", help="总时长（秒）"),
    mode: str | None = typer.Option(None, "--mode", help="后端模式: system|message"),
    hwnd: str | None = typer.Option(None, "--hwnd", help="目标窗口 HWND"),
    window_title: str | None = typer.Option(None, "--window-title", help="目标窗口标题关键字"),
    dry_run: bool = typer.Option(False, "--dry-run", help="无副作用演练模式"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    try:
        if count is None and duration_s is None:
            raise SchemaValidationError("interval-key requires --count or --duration-s")
        admin_meta = admin_warning_meta(dry_run=dry_run)
        eff_mode = parse_mode(mode)
        target = build_target(
            hwnd=hwnd,
            window_title=window_title,
            inherit_config=(eff_mode == InputMode.WINDOW_MESSAGE),
        )
        backend = create_backend(eff_mode, dry_run=dry_run)
        with InputClient(backend, default_target=target) as client:
            executed = client.interval_key(
                key,
                interval_ms=interval_ms,
                jitter_ms=jitter_ms,
                hold_ms=hold_ms,
                count=count,
                duration_s=duration_s,
            )
        emit_result(
            {
                "ok": True,
                "action": "key.interval_key",
                "key": key,
                "executed": executed,
                "dry_run": dry_run,
                "admin": admin_meta,
            },
            as_json=as_json,
            human_text=f"Executed {executed} interval presses of '{key}'",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)


# -------------------- wait --------------------


def wait_command(
    ms: int | None = typer.Option(None, "--ms", help="固定延时毫秒数"),
    random_range: str | None = typer.Option(
        None, "--random", help="随机延时区间，格式 MIN..MAX（毫秒，如 100..300）"
    ),
    distribution: str = typer.Option("uniform", "--dist", help="随机分布: uniform|gaussian"),
    until: str | None = typer.Option(
        None, "--until", help="等待到时间点（HH:MM:SS.fff 或 ISO-8601）"
    ),
    window_title: str | None = typer.Option(None, "--window-title", help="等待匹配标题的窗口"),
    process_name: str | None = typer.Option(None, "--process", help="等待匹配进程名的窗口"),
    window_state: str = typer.Option("exists", "--state", help="窗口状态: exists|visible|active"),
    wait_key: str | None = typer.Option(None, "--key", help="等待指定按键被按下"),
    timeout_s: float = typer.Option(10.0, "--timeout-s", help="条件等待超时秒数"),
    high_precision: bool = typer.Option(False, "--high-precision", help="启用高精度定时"),
    dry_run: bool = typer.Option(False, "--dry-run", help="使用虚拟时钟演练（瞬间完成）"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 到 stdout"),
) -> None:
    """独立延时与条件等待命令（固定/随机/时间点对齐/等待窗口/等待按键）。"""
    try:
        clock = VirtualClock() if dry_run else RealClock()
        backend = create_backend(InputMode.SYSTEM_SEND_INPUT, dry_run=dry_run, clock=clock)
        with InputClient(backend) as client:
            if ms is not None:
                waited = client.wait_ms(ms, high_precision=high_precision)
                kind = "fixed"
            elif random_range is not None:
                if ".." not in random_range:
                    raise SchemaValidationError("--random must use MIN..MAX format, e.g. 100..300")
                lo_s, hi_s = random_range.split("..", 1)
                waited = client.wait_random(
                    float(lo_s),
                    float(hi_s),
                    distribution=DelayDistribution(distribution.lower()),
                    high_precision=high_precision,
                )
                kind = "random"
            elif until is not None:
                waited = client.wait_until(until, high_precision=True)
                kind = "until"
            elif window_title or process_name:
                target = build_target(
                    window_title=window_title, process_name=process_name, inherit_config=False
                )
                assert target is not None
                waited = client.wait_for_window(
                    target,
                    state=WindowStateCondition(window_state.lower()),
                    timeout_ms=timeout_s * 1000.0,
                )
                kind = "window"
            elif wait_key:
                waited = client.wait_for_key(wait_key, timeout_ms=timeout_s * 1000.0)
                kind = "key"
            else:
                raise SchemaValidationError(
                    "Specify one of --ms, --random, --until, --window-title/--process, or --key"
                )
        emit_result(
            {"ok": True, "action": "wait", "kind": kind, "waited_ms": waited, "dry_run": dry_run},
            as_json=as_json,
            human_text=f"Waited {waited:.1f}ms ({kind})",
        )
    except Exception as exc:
        exit_with_error(exc, as_json=as_json)
