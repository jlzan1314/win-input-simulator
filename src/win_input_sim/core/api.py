from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime

from win_input_sim.backends.base import InputBackend
from win_input_sim.core.models import (
    CoordSpace,
    DelayDistribution,
    DelayPolicy,
    FailsafeConfig,
    MouseButton,
    MoveKind,
    MoveProfile,
    Point,
    ScrollOrientation,
    WindowStateCondition,
    WindowTarget,
)
from win_input_sim.core.motion import generate_trajectory
from win_input_sim.core.safety import SafetyController
from win_input_sim.core.timing import DelayAPI, Pacer


def _coerce_point(pos: Point | tuple[int, int] | None) -> Point | None:
    if pos is None:
        return None
    if isinstance(pos, Point):
        return pos
    return Point(x=int(pos[0]), y=int(pos[1]), space=CoordSpace.SCREEN_ABSOLUTE)


class InputClient(AbstractContextManager["InputClient"]):
    """High-level Python SDK for non-intrusive mouse, keyboard, delay, and interval operations."""

    def __init__(
        self,
        backend: InputBackend,
        *,
        default_target: WindowTarget | None = None,
        delay_policy: DelayPolicy | None = None,
        failsafe: FailsafeConfig | None = None,
        safety: SafetyController | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.backend = backend
        self.default_target = default_target
        self.safety = safety if safety is not None else SafetyController(backend, failsafe=failsafe)
        self.rng = rng if rng is not None else random.Random()
        self.timing = DelayAPI(
            clock=backend.clock,
            control=self.safety.control,
            policy=delay_policy or DelayPolicy(),
            rng=self.rng,
        )

    def __enter__(self) -> InputClient:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.safety.cleanup()

    def _effective_target(self, target: WindowTarget | None) -> WindowTarget | None:
        return target if target is not None else self.default_target

    def _before_action(self, delay_before_ms: int) -> None:
        self.safety.control.wait_if_paused()
        self.safety.control.check()
        if delay_before_ms > 0:
            self.timing.wait_ms(delay_before_ms)

    def _after_action(self, delay_after_ms: int) -> None:
        if delay_after_ms > 0:
            self.timing.wait_ms(delay_after_ms)

    # -------------------- Timing / Wait API --------------------

    def wait_ms(
        self,
        ms: float,
        *,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> float:
        return self.timing.wait_ms(ms, high_precision=high_precision, apply_policy=apply_policy)

    def wait_s(
        self,
        seconds: float,
        *,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> float:
        return self.timing.wait_s(seconds, high_precision=high_precision, apply_policy=apply_policy)

    def wait_random(
        self,
        min_ms: float,
        max_ms: float,
        *,
        distribution: DelayDistribution | str = DelayDistribution.UNIFORM,
        mean_ms: float | None = None,
        std_ms: float | None = None,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> float:
        return self.timing.wait_random(
            min_ms,
            max_ms,
            distribution=distribution,
            mean_ms=mean_ms,
            std_ms=std_ms,
            high_precision=high_precision,
            apply_policy=apply_policy,
        )

    def wait_until(self, target: datetime | str, *, high_precision: bool = True) -> float:
        return self.timing.wait_until(target, high_precision=high_precision)

    def pacer(
        self,
        interval_ms: float,
        *,
        jitter_ms: float = 0.0,
        compensate_drift: bool = True,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> Pacer:
        return self.timing.pacer(
            interval_ms,
            jitter_ms=jitter_ms,
            compensate_drift=compensate_drift,
            high_precision=high_precision,
            apply_policy=apply_policy,
        )

    def wait_for(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ms: float | None = 10_000.0,
        poll_ms: float = 50.0,
        description: str = "condition",
    ) -> float:
        return self.timing.wait_for(
            predicate, timeout_ms=timeout_ms, poll_ms=poll_ms, description=description
        )

    def wait_for_window(
        self,
        target: WindowTarget | None = None,
        *,
        state: WindowStateCondition | str = WindowStateCondition.EXISTS,
        timeout_ms: float = 10_000.0,
        poll_ms: float = 100.0,
    ) -> float:
        eff_target = self._effective_target(target)
        if eff_target is None:
            raise ValueError("wait_for_window requires a target or default_target")
        return self.timing.wait_for_window(
            self.backend, eff_target, state=state, timeout_ms=timeout_ms, poll_ms=poll_ms
        )

    def wait_for_key(
        self,
        key: str,
        *,
        timeout_ms: float | None = None,
        poll_ms: float = 25.0,
    ) -> float:
        return self.timing.wait_for_key(self.backend, key, timeout_ms=timeout_ms, poll_ms=poll_ms)

    # -------------------- Mouse API --------------------

    def move_to(
        self,
        x: int,
        y: int,
        *,
        space: CoordSpace = CoordSpace.SCREEN_ABSOLUTE,
        profile: MoveProfile | None = None,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> tuple[int, int]:
        eff_target = self._effective_target(target)
        prof = profile or MoveProfile()
        self._before_action(delay_before_ms)

        if space == CoordSpace.RELATIVE:
            cur_x, cur_y = self.backend.get_cursor_pos()
            end_x, end_y = cur_x + x, cur_y + y
            emit_space = CoordSpace.SCREEN_ABSOLUTE
            start_pt = (cur_x, cur_y)
        elif space == CoordSpace.WINDOW_CLIENT:
            cur_x, cur_y = self.backend.get_cursor_pos()
            if eff_target is not None:
                info = self.backend.resolve_window(eff_target)
                start_pt = self.backend.screen_to_client(info.hwnd, cur_x, cur_y)
            else:
                start_pt = (cur_x, cur_y)
            end_x, end_y = x, y
            emit_space = CoordSpace.WINDOW_CLIENT
        else:
            start_pt = self.backend.get_cursor_pos()
            end_x, end_y = x, y
            emit_space = space

        waypoints = generate_trajectory(start_pt, (end_x, end_y), prof, rng=self.rng)
        last_pos = start_pt
        for wp in waypoints:
            self.safety.control.wait_if_paused()
            self.safety.control.check()
            last_pos = self.backend.move_mouse(wp.x, wp.y, space=emit_space, target=eff_target)
            if wp.delay_ms > 0:
                self.timing.wait_ms(wp.delay_ms)

        self._after_action(delay_after_ms)
        return last_pos

    def move_relative(
        self,
        dx: int,
        dy: int,
        *,
        profile: MoveProfile | None = None,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> tuple[int, int]:
        return self.move_to(
            dx,
            dy,
            space=CoordSpace.RELATIVE,
            profile=profile,
            target=target,
            delay_before_ms=delay_before_ms,
            delay_after_ms=delay_after_ms,
        )

    def mouse_down(
        self,
        button: MouseButton | str = MouseButton.LEFT,
        *,
        pos: Point | tuple[int, int] | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        self.safety.control.wait_if_paused()
        self.safety.control.check()
        btn = MouseButton(button)
        eff_target = self._effective_target(target)
        pt = _coerce_point(pos)
        self.backend.mouse_down(btn, pos=pt, target=eff_target)
        self.safety.tracker.record_button_down(btn, target=eff_target)

    def mouse_up(
        self,
        button: MouseButton | str = MouseButton.LEFT,
        *,
        pos: Point | tuple[int, int] | None = None,
        target: WindowTarget | None = None,
    ) -> None:
        btn = MouseButton(button)
        eff_target = self._effective_target(target)
        pt = _coerce_point(pos)
        self.backend.mouse_up(btn, pos=pt, target=eff_target)
        self.safety.tracker.record_button_up(btn, target=eff_target)

    def click(
        self,
        pos: Point | tuple[int, int] | None = None,
        *,
        button: MouseButton | str = MouseButton.LEFT,
        count: int = 1,
        hold_ms: int = 40,
        click_gap_ms: int = 80,
        move_profile: MoveProfile | None = None,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> None:
        btn = MouseButton(button)
        eff_target = self._effective_target(target)
        pt = _coerce_point(pos)
        self._before_action(delay_before_ms)

        if pt is not None:
            self.move_to(
                pt.x,
                pt.y,
                space=pt.space,
                profile=move_profile,
                target=eff_target,
            )

        use_client_pos = (
            self.backend.capabilities.supports_background_window
            and pt is not None
            and pt.space == CoordSpace.WINDOW_CLIENT
        )
        click_pos = pt if use_client_pos else None
        for idx in range(count):
            self.safety.control.wait_if_paused()
            self.safety.control.check()
            self.mouse_down(btn, pos=click_pos, target=eff_target)
            try:
                if hold_ms > 0:
                    self.timing.wait_ms(hold_ms)
            finally:
                self.mouse_up(btn, pos=click_pos, target=eff_target)
            if idx < count - 1 and click_gap_ms > 0:
                self.timing.wait_ms(click_gap_ms)

        self._after_action(delay_after_ms)

    def drag(
        self,
        start: Point | tuple[int, int],
        end: Point | tuple[int, int],
        *,
        button: MouseButton | str = MouseButton.LEFT,
        duration_ms: int = 300,
        hold_before_move_ms: int = 30,
        hold_before_release_ms: int = 30,
        move_profile: MoveProfile | None = None,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> None:
        btn = MouseButton(button)
        eff_target = self._effective_target(target)
        start_pt = _coerce_point(start)
        end_pt = _coerce_point(end)
        assert start_pt is not None and end_pt is not None
        self._before_action(delay_before_ms)

        self.move_to(start_pt.x, start_pt.y, space=start_pt.space, target=eff_target)
        self.mouse_down(btn, pos=start_pt, target=eff_target)
        try:
            if hold_before_move_ms > 0:
                self.timing.wait_ms(hold_before_move_ms)
            prof = move_profile or MoveProfile(kind=MoveKind.LINEAR, duration_ms=duration_ms)
            if prof.duration_ms == 0 and duration_ms > 0:
                prof = prof.model_copy(update={"duration_ms": duration_ms})
            self.move_to(end_pt.x, end_pt.y, space=end_pt.space, profile=prof, target=eff_target)
            if hold_before_release_ms > 0:
                self.timing.wait_ms(hold_before_release_ms)
        finally:
            self.mouse_up(btn, pos=end_pt, target=eff_target)

        self._after_action(delay_after_ms)

    def scroll(
        self,
        delta: int,
        *,
        orientation: ScrollOrientation | str = ScrollOrientation.VERTICAL,
        pos: Point | tuple[int, int] | None = None,
        steps: int = 1,
        interval_ms: int = 0,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> None:
        orient = ScrollOrientation(orientation)
        eff_target = self._effective_target(target)
        pt = _coerce_point(pos)
        self._before_action(delay_before_ms)

        if pt is not None:
            self.move_to(pt.x, pt.y, space=pt.space, target=eff_target)

        for idx in range(max(1, steps)):
            self.safety.control.wait_if_paused()
            self.safety.control.check()
            self.backend.scroll(delta, orientation=orient, pos=pt, target=eff_target)
            if idx < steps - 1 and interval_ms > 0:
                self.timing.wait_ms(interval_ms)

        self._after_action(delay_after_ms)

    def interval_click(
        self,
        pos: Point | tuple[int, int] | None = None,
        *,
        button: MouseButton | str = MouseButton.LEFT,
        interval_ms: int = 500,
        jitter_ms: int = 0,
        hold_ms: int = 40,
        count: int | None = 0,
        duration_s: float | None = None,
        compensate_drift: bool = True,
        move_profile: MoveProfile | None = None,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> int:
        # count == 0 or None means loop continuously until cancelled or duration_s expires
        effective_count = None if (count is None or count <= 0) else count
        eff_target = self._effective_target(target)
        pt = _coerce_point(pos)
        self._before_action(delay_before_ms)

        if pt is not None:
            self.move_to(pt.x, pt.y, space=pt.space, profile=move_profile, target=eff_target)

        executed = 0
        start_s = self.backend.clock.monotonic()
        with self.pacer(interval_ms, jitter_ms=jitter_ms, compensate_drift=compensate_drift) as p:
            while True:
                if effective_count is not None and executed >= effective_count:
                    break
                if (
                    duration_s is not None
                    and (self.backend.clock.monotonic() - start_s) >= duration_s
                ):
                    break
                self.click(
                    pos=pt if pt is not None and pt.space == CoordSpace.WINDOW_CLIENT else None,
                    button=button,
                    count=1,
                    hold_ms=hold_ms,
                    target=eff_target,
                )
                executed += 1
                if effective_count is not None and executed >= effective_count:
                    break
                if (
                    duration_s is not None
                    and (self.backend.clock.monotonic() - start_s) >= duration_s
                ):
                    break
                p.wait_next()

        self._after_action(delay_after_ms)
        return executed

    # -------------------- Keyboard API --------------------

    def key_down(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        self.safety.control.wait_if_paused()
        self.safety.control.check()
        eff_target = self._effective_target(target)
        self.backend.key_down(key, use_scancode=use_scancode, target=eff_target)
        self.safety.tracker.record_key_down(key, use_scancode=use_scancode, target=eff_target)

    def key_up(
        self,
        key: str,
        *,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
    ) -> None:
        eff_target = self._effective_target(target)
        self.backend.key_up(key, use_scancode=use_scancode, target=eff_target)
        self.safety.tracker.record_key_up(key, target=eff_target)

    def key_tap(
        self,
        key: str,
        *,
        hold_ms: int = 40,
        repeat: int = 1,
        repeat_gap_ms: int = 50,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> None:
        eff_target = self._effective_target(target)
        self._before_action(delay_before_ms)

        for idx in range(max(1, repeat)):
            self.key_down(key, use_scancode=use_scancode, target=eff_target)
            try:
                if hold_ms > 0:
                    self.timing.wait_ms(hold_ms)
            finally:
                self.key_up(key, use_scancode=use_scancode, target=eff_target)
            if idx < repeat - 1 and repeat_gap_ms > 0:
                self.timing.wait_ms(repeat_gap_ms)

        self._after_action(delay_after_ms)

    def hotkey(
        self,
        keys: Sequence[str],
        *,
        hold_ms: int = 40,
        key_gap_ms: int = 10,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> None:
        if not keys:
            raise ValueError("hotkey requires at least one key")
        eff_target = self._effective_target(target)
        self._before_action(delay_before_ms)

        pressed: list[str] = []
        try:
            for idx, k in enumerate(keys):
                self.key_down(k, use_scancode=use_scancode, target=eff_target)
                pressed.append(k)
                if idx < len(keys) - 1 and key_gap_ms > 0:
                    self.timing.wait_ms(key_gap_ms)
            if hold_ms > 0:
                self.timing.wait_ms(hold_ms)
        finally:
            for k in reversed(pressed):
                self.key_up(k, use_scancode=use_scancode, target=eff_target)

        self._after_action(delay_after_ms)

    def type_text(
        self,
        text: str,
        *,
        interval_ms: int = 20,
        jitter_ms: int = 0,
        use_unicode: bool = True,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> None:
        eff_target = self._effective_target(target)
        self._before_action(delay_before_ms)

        for idx, ch in enumerate(text):
            self.safety.control.wait_if_paused()
            self.safety.control.check()
            self.backend.type_char(ch, use_unicode=use_unicode, target=eff_target)
            if idx < len(text) - 1 and (interval_ms > 0 or jitter_ms > 0):
                if jitter_ms > 0:
                    low = max(0, interval_ms - jitter_ms)
                    high = interval_ms + jitter_ms
                    self.timing.wait_random(low, high)
                else:
                    self.timing.wait_ms(interval_ms)

        self._after_action(delay_after_ms)

    def interval_key(
        self,
        key: str,
        *,
        interval_ms: int = 300,
        jitter_ms: int = 0,
        hold_ms: int = 40,
        count: int | None = 0,
        duration_s: float | None = None,
        compensate_drift: bool = True,
        use_scancode: bool = True,
        target: WindowTarget | None = None,
        delay_before_ms: int = 0,
        delay_after_ms: int = 0,
    ) -> int:
        # count == 0 or None means loop continuously until cancelled or duration_s expires
        effective_count = None if (count is None or count <= 0) else count
        eff_target = self._effective_target(target)
        self._before_action(delay_before_ms)

        executed = 0
        start_s = self.backend.clock.monotonic()
        with self.pacer(interval_ms, jitter_ms=jitter_ms, compensate_drift=compensate_drift) as p:
            while True:
                if effective_count is not None and executed >= effective_count:
                    break
                if (
                    duration_s is not None
                    and (self.backend.clock.monotonic() - start_s) >= duration_s
                ):
                    break
                self.key_tap(
                    key,
                    hold_ms=hold_ms,
                    use_scancode=use_scancode,
                    target=eff_target,
                )
                executed += 1
                if effective_count is not None and executed >= effective_count:
                    break
                if (
                    duration_s is not None
                    and (self.backend.clock.monotonic() - start_s) >= duration_s
                ):
                    break
                p.wait_next()

        self._after_action(delay_after_ms)
        return executed

    def release_all(self) -> int:
        return self.safety.tracker.release_all()

    def emergency_stop(self, reason: str = "Emergency stop triggered") -> int:
        return self.safety.emergency_stop(reason)
