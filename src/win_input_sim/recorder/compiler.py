from __future__ import annotations

import math
from collections.abc import Sequence

from win_input_sim.core.models import (
    ClickStep,
    CoordSpace,
    DragStep,
    HotkeyStep,
    KeyStep,
    MouseButton,
    MouseMoveRecordMode,
    MoveKind,
    MoveProfile,
    MoveStep,
    Point,
    RawInputEvent,
    RecordingOptions,
    ScrollStep,
    Step,
    WaitStep,
    Workflow,
)

_MODIFIER_KEYS = frozenset(
    {
        "ctrl",
        "lctrl",
        "rctrl",
        "control",
        "alt",
        "lalt",
        "ralt",
        "shift",
        "lshift",
        "rshift",
        "win",
        "lwin",
        "rwin",
    }
)

_MODIFIER_CANONICAL = {
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "control": "ctrl",
    "lalt": "alt",
    "ralt": "alt",
    "lshift": "shift",
    "rshift": "shift",
    "lwin": "win",
    "rwin": "win",
}


def _canonical_key(key: str) -> str:
    low = key.strip().lower()
    return _MODIFIER_CANONICAL.get(low, low)


class EventCompiler:
    """Compiles RawInputEvent sequences into clean, editable Workflow steps."""

    def compile(
        self,
        raw_events: Sequence[RawInputEvent],
        options: RecordingOptions | None = None,
        *,
        workflow_name: str = "Recorded Workflow",
        window_origin: tuple[int, int] | None = None,
        ignored_hotkeys: set[tuple[str, ...]] | None = None,
    ) -> Workflow:
        opts = options or RecordingOptions()
        space = (
            CoordSpace.WINDOW_CLIENT
            if (opts.target_window is not None and not opts.target_window.is_empty())
            else CoordSpace.SCREEN_ABSOLUTE
        )
        origin_x, origin_y = window_origin if window_origin is not None else (0, 0)

        def make_point(x: int | None, y: int | None) -> Point:
            px = (x or 0) - (origin_x if space == CoordSpace.WINDOW_CLIENT else 0)
            py = (y or 0) - (origin_y if space == CoordSpace.WINDOW_CLIENT else 0)
            return Point(x=px, y=py, space=space)

        # 1. Filter noise / injected / self-window / disabled streams
        filtered: list[RawInputEvent] = []
        for ev in sorted(raw_events, key=lambda e: e.timestamp_ms):
            if opts.ignore_injected and ev.injected:
                continue
            if opts.ignore_app_hwnd is not None and ev.hwnd == opts.ignore_app_hwnd:
                continue
            if not opts.record_keyboard and ev.kind in ("key_down", "key_up"):
                continue
            if not opts.record_scroll and ev.kind == "mouse_wheel":
                continue
            filtered.append(ev)

        steps: list[Step] = []
        last_action_ts: float | None = None
        last_sampled_move_ts: float | None = None
        last_sampled_move_pt: tuple[int, int] | None = None

        # Active mouse button presses: button -> (down_ts, start_x, start_y)
        active_buttons: dict[MouseButton, tuple[float, int, int]] = {}
        # Active keyboard keys: canonical_key -> down_ts
        active_keys: dict[str, float] = {}
        # Track modifiers that participated in a hotkey so their up doesn't emit a lone tap
        consumed_modifiers: set[str] = set()
        # Last click metadata for double/multi-click merging: (step_index, up_ts, button, x, y)
        last_click: tuple[int, float, MouseButton, int, int] | None = None

        def maybe_add_delay(event_ts: float) -> None:
            nonlocal last_action_ts
            if not opts.include_delays or last_action_ts is None:
                return
            gap_ms = round(event_ts - last_action_ts)
            if gap_ms < opts.min_delay_ms:
                return
            if opts.max_delay_ms is not None:
                gap_ms = min(gap_ms, opts.max_delay_ms)
            if gap_ms > 0:
                steps.append(WaitStep(kind="fixed", ms=gap_ms, name=f"延时 {gap_ms}ms"))

        for ev in filtered:
            if ev.kind == "mouse_move":
                if opts.record_mouse_move != MouseMoveRecordMode.SAMPLED_PATH:
                    continue
                if active_buttons:
                    # Drag motion is consolidated on mouse_up into DragStep
                    continue
                if ev.x is None or ev.y is None:
                    continue
                if (
                    last_sampled_move_ts is not None
                    and (ev.timestamp_ms - last_sampled_move_ts) < opts.sample_interval_ms
                ):
                    continue
                if last_sampled_move_pt is not None:
                    dist = math.hypot(
                        ev.x - last_sampled_move_pt[0], ev.y - last_sampled_move_pt[1]
                    )
                    if dist < opts.min_move_px:
                        continue
                maybe_add_delay(ev.timestamp_ms)
                pt = make_point(ev.x, ev.y)
                steps.append(
                    MoveStep(
                        pos=pt,
                        profile=MoveProfile(kind=MoveKind.INSTANT),
                        name=f"移动到 ({pt.x}, {pt.y})",
                    )
                )
                last_sampled_move_ts = ev.timestamp_ms
                last_sampled_move_pt = (ev.x, ev.y)
                last_action_ts = ev.timestamp_ms
                last_click = None
                continue

            if ev.kind == "mouse_down" and ev.button is not None:
                active_buttons[ev.button] = (ev.timestamp_ms, ev.x or 0, ev.y or 0)
                continue

            if ev.kind == "mouse_up" and ev.button is not None:
                down_info = active_buttons.pop(ev.button, None)
                if down_info is None:
                    continue
                down_ts, sx, sy = down_info
                ex, ey = ev.x if ev.x is not None else sx, ev.y if ev.y is not None else sy
                hold_ms = max(1, round(ev.timestamp_ms - down_ts))
                dist = math.hypot(ex - sx, ey - sy)

                if dist >= opts.drag_distance_px:
                    maybe_add_delay(down_ts)
                    start_pt = make_point(sx, sy)
                    end_pt = make_point(ex, ey)
                    steps.append(
                        DragStep(
                            start=start_pt,
                            end=end_pt,
                            button=ev.button,
                            duration_ms=max(10, hold_ms),
                            move_profile=MoveProfile(
                                kind=MoveKind.LINEAR, duration_ms=max(10, hold_ms)
                            ),
                            name=f"拖拽 ({start_pt.x},{start_pt.y})→({end_pt.x},{end_pt.y})",
                        )
                    )
                    last_action_ts = ev.timestamp_ms
                    last_click = None
                    continue

                # Check if mergeable into previous click (double/multi-click)
                can_merge_click = False
                if (
                    opts.merge_double_click_ms > 0
                    and last_click is not None
                    and hold_ms < opts.long_press_threshold_ms
                ):
                    prev_idx, prev_up_ts, prev_btn, prev_x, prev_y = last_click
                    gap_since_prev = down_ts - prev_up_ts
                    same_spot = math.hypot(ex - prev_x, ey - prev_y) <= opts.drag_distance_px
                    if (
                        prev_btn == ev.button
                        and same_spot
                        and 0 <= gap_since_prev <= opts.merge_double_click_ms
                        and prev_idx < len(steps)
                        and isinstance(steps[prev_idx], ClickStep)
                    ):
                        prev_step = steps[prev_idx]
                        assert isinstance(prev_step, ClickStep)
                        prev_step.count += 1
                        prev_step.click_gap_ms = max(10, round(gap_since_prev))
                        prev_step.name = (
                            f"{'双击' if prev_step.count == 2 else f'{prev_step.count}连击'} "
                            f"({prev_step.pos.x}, {prev_step.pos.y})"
                            if prev_step.pos
                            else f"{prev_step.count}连击"
                        )
                        last_click = (prev_idx, ev.timestamp_ms, ev.button, ex, ey)
                        last_action_ts = ev.timestamp_ms
                        can_merge_click = True

                if not can_merge_click:
                    maybe_add_delay(down_ts)
                    pt = make_point(ex, ey)
                    label = "长按点击" if hold_ms >= opts.long_press_threshold_ms else "点击"
                    step = ClickStep(
                        pos=pt,
                        button=ev.button,
                        count=1,
                        hold_ms=hold_ms,
                        name=f"{label} {ev.button.value} ({pt.x}, {pt.y})",
                    )
                    steps.append(step)
                    last_click = (len(steps) - 1, ev.timestamp_ms, ev.button, ex, ey)
                    last_action_ts = ev.timestamp_ms
                continue

            if ev.kind == "mouse_wheel" and ev.wheel_delta != 0:
                maybe_add_delay(ev.timestamp_ms)
                pt = make_point(ev.x, ev.y) if (ev.x is not None and ev.y is not None) else None
                steps.append(
                    ScrollStep(
                        delta=ev.wheel_delta,
                        pos=pt,
                        orientation=ev.wheel_orientation,
                        name=f"滚轮 {ev.wheel_delta:+d}",
                    )
                )
                last_action_ts = ev.timestamp_ms
                last_click = None
                continue

            if ev.kind == "key_down" and ev.key:
                ckey = _canonical_key(ev.key)
                if ckey in active_keys:
                    # Deduplicate OS keyboard auto-repeat
                    continue
                active_keys[ckey] = ev.timestamp_ms
                continue

            if ev.kind == "key_up" and ev.key:
                ckey = _canonical_key(ev.key)
                down_ts = active_keys.pop(ckey, None)
                if down_ts is None:
                    continue

                if ckey in consumed_modifiers:
                    consumed_modifiers.discard(ckey)
                    continue

                hold_ms = max(1, round(ev.timestamp_ms - down_ts))
                held_mods = [m for m in ("ctrl", "alt", "shift", "win") if m in active_keys]

                if opts.merge_hotkeys and held_mods and ckey not in _MODIFIER_KEYS:
                    combo = tuple([*held_mods, ckey])
                    for m in held_mods:
                        consumed_modifiers.add(m)
                    if ignored_hotkeys and combo in ignored_hotkeys:
                        continue
                    maybe_add_delay(down_ts)
                    steps.append(
                        HotkeyStep(
                            keys=list(combo),
                            hold_ms=hold_ms,
                            name=f"组合键 {'+'.join(combo)}",
                        )
                    )
                    last_action_ts = ev.timestamp_ms
                    last_click = None
                    continue

                if ignored_hotkeys and (ckey,) in ignored_hotkeys:
                    continue

                maybe_add_delay(down_ts)
                steps.append(
                    KeyStep(
                        key=ckey,
                        action="tap",
                        hold_ms=hold_ms,
                        name=f"按键 {ckey}",
                    )
                )
                last_action_ts = ev.timestamp_ms
                last_click = None

        return Workflow(
            name=workflow_name,
            default_backend=opts.backend_mode,
            default_target=opts.target_window,
            steps=steps,
        )
