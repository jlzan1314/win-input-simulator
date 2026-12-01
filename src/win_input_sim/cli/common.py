from __future__ import annotations

import json
import sys
from typing import Any

import typer

from win_input_sim.backends.win32.uac import get_admin_status
from win_input_sim.core.config import load_app_config
from win_input_sim.core.errors import ExitCode, SchemaValidationError, WinInputSimError
from win_input_sim.core.models import (
    CoordSpace,
    InputMode,
    MoveKind,
    MoveProfile,
    WindowTarget,
)


def parse_mode(mode: str | None, *, fallback_default: bool = True) -> InputMode:
    if not mode:
        if fallback_default:
            return load_app_config().default_mode
        return InputMode.SYSTEM_SEND_INPUT
    low = mode.strip().lower()
    mapping = {
        "system": InputMode.SYSTEM_SEND_INPUT,
        "system_send_input": InputMode.SYSTEM_SEND_INPUT,
        "send_input": InputMode.SYSTEM_SEND_INPUT,
        "message": InputMode.WINDOW_MESSAGE,
        "window_message": InputMode.WINDOW_MESSAGE,
        "bg": InputMode.WINDOW_MESSAGE,
        "dry_run": InputMode.DRY_RUN,
        "dry-run": InputMode.DRY_RUN,
    }
    if low not in mapping:
        raise SchemaValidationError(
            f"Invalid mode {mode!r}; expected one of: system, message, dry_run"
        )
    return mapping[low]


def parse_space(space: str) -> CoordSpace:
    low = space.strip().lower()
    mapping = {
        "screen": CoordSpace.SCREEN_ABSOLUTE,
        "screen_absolute": CoordSpace.SCREEN_ABSOLUTE,
        "virtual": CoordSpace.VIRTUAL_SCREEN,
        "virtual_screen": CoordSpace.VIRTUAL_SCREEN,
        "client": CoordSpace.WINDOW_CLIENT,
        "window_client": CoordSpace.WINDOW_CLIENT,
        "relative": CoordSpace.RELATIVE,
    }
    if low not in mapping:
        raise SchemaValidationError(
            f"Invalid coord space {space!r}; expected screen, client, virtual, or relative"
        )
    return mapping[low]


def parse_hwnd(raw: str | None) -> int | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError as exc:
        raise SchemaValidationError(f"Invalid HWND value: {raw!r}") from exc


def build_target(
    *,
    hwnd: str | None = None,
    window_title: str | None = None,
    window_title_regex: str | None = None,
    window_class: str | None = None,
    process_name: str | None = None,
    child_path: str | None = None,
    inherit_config: bool = True,
) -> WindowTarget | None:
    parsed_hwnd = parse_hwnd(hwnd)
    children = [c.strip() for c in child_path.split("/") if c.strip()] if child_path else []
    explicit = WindowTarget(
        hwnd=parsed_hwnd,
        title_contains=window_title,
        title_regex=window_title_regex,
        class_name=window_class,
        process_name=process_name,
        child_path=children,
    )
    if not explicit.is_empty():
        return explicit
    if inherit_config:
        cfg = load_app_config()
        if cfg.default_target is not None and not cfg.default_target.is_empty():
            return cfg.default_target
    return None


def build_move_profile(
    move_kind: str = "instant",
    duration_ms: int = 0,
    jitter_px: int = 0,
) -> MoveProfile:
    try:
        kind = MoveKind(move_kind.strip().lower())
    except ValueError as exc:
        raise SchemaValidationError(
            f"Invalid move kind {move_kind!r}; expected instant, linear, or bezier"
        ) from exc
    return MoveProfile(kind=kind, duration_ms=duration_ms, jitter_px=jitter_px)


def admin_warning_meta(*, dry_run: bool) -> dict[str, Any]:
    status = get_admin_status()
    meta = {
        "is_admin": status.is_admin,
        "platform": status.platform,
        "can_elevate": status.can_elevate,
    }
    if not dry_run and status.platform == "win32" and not status.is_admin:
        meta["elevation_warning"] = status.message
        print(f"[提示] {status.message}", file=sys.stderr)
    return meta


def emit_result(
    payload: dict[str, Any],
    *,
    as_json: bool,
    human_text: str | None = None,
) -> None:
    if as_json:
        text = json.dumps(payload, ensure_ascii=False)
        try:
            typer.echo(text)
        except UnicodeEncodeError:
            typer.echo(json.dumps(payload, ensure_ascii=True))
    else:
        text = human_text if human_text is not None else json.dumps(payload, ensure_ascii=False)
        try:
            typer.echo(text)
        except UnicodeEncodeError:
            typer.echo(text.encode("utf-8", errors="replace").decode("ascii", errors="replace"))


def exit_with_error(exc: Exception, *, as_json: bool) -> None:
    if isinstance(exc, KeyboardInterrupt):
        code = int(ExitCode.CANCELLED)
        payload = {"ok": False, "error": "Interrupted by user (Ctrl+C)", "exit_code": code}
    elif isinstance(exc, WinInputSimError):
        code = exc.exit_code
        payload = {
            "ok": False,
            "error": exc.message,
            "details": exc.details,
            "exit_code": code,
        }
    else:
        code = int(ExitCode.GENERAL_ERROR)
        payload = {"ok": False, "error": str(exc), "exit_code": code}

    if as_json:
        try:
            typer.echo(json.dumps(payload, ensure_ascii=False))
        except UnicodeEncodeError:
            typer.echo(json.dumps(payload, ensure_ascii=True))
    else:
        msg = f"Error (code={code}): {payload['error']}"
        try:
            print(msg, file=sys.stderr)
        except UnicodeEncodeError:
            print(
                msg.encode("utf-8", errors="replace").decode("ascii", errors="replace"),
                file=sys.stderr,
            )
    raise typer.Exit(code=code)
