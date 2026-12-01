from __future__ import annotations

import ctypes
import random
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta

from win_input_sim.backends.base import Clock, InputBackend, RealClock
from win_input_sim.core.errors import WaitTimeoutError
from win_input_sim.core.models import (
    DelayDistribution,
    DelayPolicy,
    WindowStateCondition,
    WindowTarget,
)
from win_input_sim.core.safety import ExecutionControl


class HighResolutionTimer(AbstractContextManager["HighResolutionTimer"]):
    """Enables 1ms Windows multimedia timer resolution inside a context."""

    def __init__(self, enabled: bool = True) -> None:
        self._enabled = enabled and sys.platform == "win32"
        self._active = False

    def __enter__(self) -> HighResolutionTimer:
        if self._enabled:
            try:
                winmm = ctypes.WinDLL("winmm")
                if winmm.timeBeginPeriod(1) == 0:
                    self._active = True
            except Exception:
                self._active = False
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._active:
            try:
                winmm = ctypes.WinDLL("winmm")
                winmm.timeEndPeriod(1)
            except Exception:
                pass
            self._active = False


def parse_target_datetime(target: datetime | str, now: datetime) -> datetime:
    """Parse ISO-8601 datetime or 'HH:MM:SS(.fff)' wall-clock string relative to `now`."""
    if isinstance(target, datetime):
        return target
    text = target.strip()
    if "T" in text or "-" in text:
        return datetime.fromisoformat(text)
    for fmt in ("%H:%M:%S.%f", "%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(text, fmt)
            candidate = now.replace(
                hour=parsed.hour,
                minute=parsed.minute,
                second=parsed.second,
                microsecond=parsed.microsecond,
            )
            if candidate < now:
                candidate += timedelta(days=1)
            return candidate
        except ValueError:
            continue
    raise ValueError(
        f"Invalid target time format: {target!r}. Expected ISO-8601 or 'HH:MM:SS(.fff)'."
    )


class Pacer(AbstractContextManager["Pacer"]):
    """Drift-compensating periodic pacer for steady interval clicking/keying."""

    def __init__(
        self,
        delay_api: DelayAPI,
        interval_ms: float,
        *,
        jitter_ms: float = 0.0,
        compensate_drift: bool = True,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> None:
        if interval_ms <= 0:
            raise ValueError("interval_ms must be > 0")
        self._delay = delay_api
        self.interval_ms = float(interval_ms)
        self.jitter_ms = max(0.0, float(jitter_ms))
        self.compensate_drift = compensate_drift
        self.high_precision = high_precision
        self.apply_policy = apply_policy
        self._next_tick_s: float | None = None
        self._ticks: int = 0
        self._hr_timer: HighResolutionTimer | None = None

    @property
    def ticks(self) -> int:
        return self._ticks

    def __enter__(self) -> Pacer:
        use_hp = (
            self.high_precision
            if self.high_precision is not None
            else self._delay.policy.high_precision
        )
        self._hr_timer = HighResolutionTimer(enabled=use_hp)
        self._hr_timer.__enter__()
        self._next_tick_s = self._delay.clock.monotonic()
        self._ticks = 0
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._hr_timer is not None:
            self._hr_timer.__exit__(exc_type, exc, tb)
            self._hr_timer = None

    def wait_next(self) -> float:
        """Wait until the next scheduled tick. Returns actual waited ms."""
        self._delay.control.check()
        effective_interval_ms = self._delay.scale_ms(
            self.interval_ms, apply_policy=self.apply_policy
        )
        effective_jitter_ms = self._delay.scale_ms(self.jitter_ms, apply_policy=self.apply_policy)
        jitter = (
            self._delay.rng.uniform(-effective_jitter_ms, effective_jitter_ms)
            if effective_jitter_ms > 0
            else 0.0
        )

        now_s = self._delay.clock.monotonic()
        if self._next_tick_s is None:
            self._next_tick_s = now_s

        if self.compensate_drift:
            base_next_s = self._next_tick_s + (effective_interval_ms / 1000.0)
            target_s = base_next_s + (jitter / 1000.0)
            remaining_ms = max(0.0, (target_s - now_s) * 1000.0)
            waited_ms = self._delay.wait_ms(
                remaining_ms,
                high_precision=self.high_precision,
                apply_policy=False,
            )
            after_s = self._delay.clock.monotonic()
            # Keep grid anchored unless severely overdue (e.g. paused or action > interval)
            self._next_tick_s = max(base_next_s, after_s - (effective_interval_ms / 1000.0))
            if after_s > base_next_s + (effective_interval_ms / 1000.0):
                self._next_tick_s = after_s
        else:
            wait_target = max(0.0, effective_interval_ms + jitter)
            waited_ms = self._delay.wait_ms(
                wait_target,
                high_precision=self.high_precision,
                apply_policy=False,
            )
            self._next_tick_s = self._delay.clock.monotonic()

        self._ticks += 1
        return waited_ms


class DelayAPI:
    """Interruptible, pause-aware timing and conditional-wait engine."""

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        control: ExecutionControl | None = None,
        policy: DelayPolicy | None = None,
        rng: random.Random | None = None,
        slice_ms: float = 10.0,
    ) -> None:
        self.clock: Clock = clock if clock is not None else RealClock()
        self.control: ExecutionControl = control if control is not None else ExecutionControl()
        self.policy: DelayPolicy = policy if policy is not None else DelayPolicy()
        self.rng: random.Random = rng if rng is not None else random.Random()
        self._slice_s = max(0.001, slice_ms / 1000.0)

    def scale_ms(self, ms: float, *, apply_policy: bool = True) -> float:
        if ms <= 0:
            return 0.0
        if not apply_policy:
            return float(ms)
        return float(ms) / self.policy.speed_scale

    def wait_ms(
        self,
        ms: float,
        *,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> float:
        """Sleep for `ms` while honoring cancel, pause/resume, and speed_scale."""
        self.control.check()
        target_ms = self.scale_ms(ms, apply_policy=apply_policy)
        if target_ms <= 0:
            self.control.wait_if_paused()
            return 0.0

        use_hp = self.policy.high_precision if high_precision is None else high_precision
        is_real_clock = isinstance(self.clock, RealClock)
        remaining_s = target_ms / 1000.0
        waited_s = 0.0

        with HighResolutionTimer(enabled=use_hp and is_real_clock):
            while remaining_s > 0:
                self.control.wait_if_paused()
                self.control.check()

                if use_hp and is_real_clock and remaining_s <= 0.002:
                    spin_end = self.clock.monotonic() + remaining_s
                    while True:
                        self.control.check()
                        now_s = self.clock.monotonic()
                        if now_s >= spin_end:
                            break
                    waited_s += remaining_s
                    remaining_s = 0.0
                    break

                step_s = min(remaining_s, self._slice_s)
                if use_hp and is_real_clock and remaining_s > 0.002:
                    step_s = min(step_s, remaining_s - 0.0015)
                before_s = self.clock.monotonic()
                self.clock.sleep(step_s)
                after_s = self.clock.monotonic()
                elapsed = max(0.0, after_s - before_s)
                if elapsed == 0.0:
                    elapsed = step_s
                waited_s += elapsed
                remaining_s -= elapsed

        return round(waited_s * 1000.0, 3)

    def wait_s(
        self,
        seconds: float,
        *,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> float:
        return self.wait_ms(
            seconds * 1000.0,
            high_precision=high_precision,
            apply_policy=apply_policy,
        )

    def sample_random_ms(
        self,
        min_ms: float,
        max_ms: float,
        *,
        distribution: DelayDistribution | str = DelayDistribution.UNIFORM,
        mean_ms: float | None = None,
        std_ms: float | None = None,
    ) -> float:
        if max_ms < min_ms:
            raise ValueError("max_ms must be >= min_ms")
        if max_ms == min_ms:
            return float(min_ms)
        dist = DelayDistribution(distribution)
        if dist == DelayDistribution.UNIFORM:
            return self.rng.uniform(min_ms, max_ms)

        mu = mean_ms if mean_ms is not None else (min_ms + max_ms) / 2.0
        sigma = std_ms if std_ms is not None else max(1.0, (max_ms - min_ms) / 6.0)
        for _ in range(16):
            val = self.rng.gauss(mu, sigma)
            if min_ms <= val <= max_ms:
                return val
        return max(min_ms, min(max_ms, self.rng.gauss(mu, sigma)))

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
        sampled = self.sample_random_ms(
            min_ms,
            max_ms,
            distribution=distribution,
            mean_ms=mean_ms,
            std_ms=std_ms,
        )
        return self.wait_ms(sampled, high_precision=high_precision, apply_policy=apply_policy)

    def wait_until(
        self,
        target: datetime | str,
        *,
        high_precision: bool = True,
    ) -> float:
        """Wait until wall-clock datetime or 'HH:MM:SS(.fff)' string."""
        self.control.check()
        now = self.clock.wall_now()
        target_dt = parse_target_datetime(target, now)
        delta_ms = max(0.0, (target_dt - now).total_seconds() * 1000.0)
        return self.wait_ms(delta_ms, high_precision=high_precision, apply_policy=False)

    def pacer(
        self,
        interval_ms: float,
        *,
        jitter_ms: float = 0.0,
        compensate_drift: bool = True,
        high_precision: bool | None = None,
        apply_policy: bool = True,
    ) -> Pacer:
        return Pacer(
            self,
            interval_ms,
            jitter_ms=jitter_ms,
            compensate_drift=compensate_drift,
            high_precision=high_precision,
            apply_policy=apply_policy,
        )

    def wait_step_gap(self) -> float:
        base = self.policy.step_gap_ms
        jitter = self.policy.step_gap_jitter_ms
        if base <= 0 and jitter <= 0:
            return 0.0
        low = max(0.0, base - jitter)
        high = float(base + jitter)
        if low == high:
            return self.wait_ms(low, apply_policy=True)
        return self.wait_random(low, high, apply_policy=True)

    def wait_for(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ms: float | None = 10_000.0,
        poll_ms: float = 50.0,
        description: str = "condition",
    ) -> float:
        """Poll `predicate` until truthy, cancelled, or timed out."""
        start_s = self.clock.monotonic()
        while True:
            self.control.wait_if_paused()
            self.control.check()
            if predicate():
                return round((self.clock.monotonic() - start_s) * 1000.0, 3)
            elapsed_ms = (self.clock.monotonic() - start_s) * 1000.0
            if timeout_ms is not None and elapsed_ms >= timeout_ms:
                raise WaitTimeoutError(
                    f"Timed out after {timeout_ms:.0f}ms waiting for {description}",
                    details={"timeout_ms": timeout_ms, "description": description},
                )
            sleep_ms = poll_ms
            if timeout_ms is not None:
                sleep_ms = min(poll_ms, max(1.0, timeout_ms - elapsed_ms))
            self.wait_ms(sleep_ms, apply_policy=False)

    def wait_for_window(
        self,
        backend: InputBackend,
        target: WindowTarget,
        *,
        state: WindowStateCondition | str = WindowStateCondition.EXISTS,
        timeout_ms: float = 10_000.0,
        poll_ms: float = 100.0,
    ) -> float:
        cond = WindowStateCondition(state)
        return self.wait_for(
            lambda: backend.check_window_state(target, cond),
            timeout_ms=timeout_ms,
            poll_ms=poll_ms,
            description=f"window({target.summary()}) state={cond.value}",
        )

    def wait_for_key(
        self,
        backend: InputBackend,
        key: str,
        *,
        timeout_ms: float | None = None,
        poll_ms: float = 25.0,
    ) -> float:
        return self.wait_for(
            lambda: backend.is_key_pressed(key),
            timeout_ms=timeout_ms,
            poll_ms=poll_ms,
            description=f"key '{key}'",
        )
