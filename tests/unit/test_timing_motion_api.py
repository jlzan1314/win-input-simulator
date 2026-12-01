from __future__ import annotations

import random
import threading
import time
from datetime import datetime

import pytest

from win_input_sim.backends.base import RealClock, VirtualClock
from win_input_sim.backends.dry_run import DryRunBackend
from win_input_sim.core.api import InputClient
from win_input_sim.core.errors import ExecutionCancelledError, WaitTimeoutError
from win_input_sim.core.models import (
    DelayDistribution,
    DelayPolicy,
    EasingKind,
    FailsafeConfig,
    MouseButton,
    MoveKind,
    MoveProfile,
    WindowStateCondition,
    WindowTarget,
)
from win_input_sim.core.motion import generate_trajectory
from win_input_sim.core.safety import ExecutionControl
from win_input_sim.core.timing import DelayAPI


def test_delay_cancel_is_fast_on_real_clock() -> None:
    ctrl = ExecutionControl()
    delay = DelayAPI(clock=RealClock(), control=ctrl, slice_ms=5.0)

    def _trigger_cancel() -> None:
        time.sleep(0.03)
        ctrl.cancel("user_stop")

    t = threading.Thread(target=_trigger_cancel, daemon=True)
    t.start()
    start = time.perf_counter()
    with pytest.raises(ExecutionCancelledError):
        delay.wait_ms(2000)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    t.join(timeout=1.0)
    assert elapsed_ms < 250.0


def test_delay_pause_resume_preserves_remaining_time() -> None:
    ctrl = ExecutionControl()
    delay = DelayAPI(clock=RealClock(), control=ctrl, slice_ms=5.0)

    def _pause_and_resume() -> None:
        time.sleep(0.02)
        ctrl.pause()
        time.sleep(0.06)
        ctrl.resume()

    t = threading.Thread(target=_pause_and_resume, daemon=True)
    t.start()
    start = time.perf_counter()
    waited = delay.wait_ms(60)
    total_ms = (time.perf_counter() - start) * 1000.0
    t.join(timeout=1.0)
    # Active waited time ~60ms, wall clock >= 110ms because of ~60ms pause
    assert waited >= 55.0
    assert total_ms >= 100.0


def test_virtual_clock_delays_random_and_wait_until() -> None:
    vclock = VirtualClock(start_wall=datetime(2026, 12, 1, 10, 0, 0))
    delay = DelayAPI(
        clock=vclock,
        policy=DelayPolicy(speed_scale=2.0),
        rng=random.Random(42),
    )

    waited = delay.wait_ms(200)
    assert waited == pytest.approx(100.0, abs=1.0)
    assert vclock.monotonic() == pytest.approx(0.1, abs=1e-3)

    gauss_waited = delay.wait_random(100, 300, distribution=DelayDistribution.GAUSSIAN)
    assert 50.0 <= gauss_waited <= 150.0

    # Target 10:00:05.000
    before = vclock.wall_now()
    delay.wait_until("10:00:05.000")
    after = vclock.wall_now()
    assert after > before
    assert abs((after - datetime(2026, 12, 1, 10, 0, 5)).total_seconds()) < 0.02


def test_pacer_compensates_action_drift() -> None:
    vclock = VirtualClock()
    delay = DelayAPI(clock=vclock)

    with delay.pacer(interval_ms=100, compensate_drift=True) as p:
        for _ in range(5):
            # Simulate an action taking 30ms
            vclock.advance(0.030)
            p.wait_next()

    # 5 intervals of 100ms each -> total monotonic time ~500ms, NOT 5*(100+30)=650ms
    assert vclock.monotonic() == pytest.approx(0.500, abs=0.015)


def test_conditional_waits_and_timeout() -> None:
    vclock = VirtualClock()
    backend = DryRunBackend(clock=vclock)
    client = InputClient(backend)

    # Window exists immediately
    elapsed = client.wait_for_window(
        WindowTarget(process_name="notepad.exe"),
        state=WindowStateCondition.ACTIVE,
        timeout_ms=500,
    )
    assert elapsed == 0.0

    # Non-existent window times out cleanly
    with pytest.raises(WaitTimeoutError):
        client.wait_for_window(
            WindowTarget(title_contains="NonExistent"),
            timeout_ms=150,
            poll_ms=50,
        )

    # wait_for_key succeeds once key pressed
    backend.external_pressed_keys.add("f8")
    assert client.wait_for_key("f8", timeout_ms=200) == 0.0


def test_motion_trajectories_exact_endpoint() -> None:
    instant = generate_trajectory((10, 20), (300, 400), MoveProfile(kind=MoveKind.INSTANT))
    assert len(instant) == 1
    assert (instant[0].x, instant[0].y) == (300, 400)

    linear = generate_trajectory(
        (0, 0),
        (100, 50),
        MoveProfile(kind=MoveKind.LINEAR, duration_ms=100, steps=10, easing=EasingKind.LINEAR),
    )
    assert len(linear) == 10
    assert (linear[-1].x, linear[-1].y) == (100, 50)
    assert linear[4].x == 50 and linear[4].y == 25

    bezier = generate_trajectory(
        (0, 0),
        (400, 300),
        MoveProfile(kind=MoveKind.BEZIER, duration_ms=200, steps=20, jitter_px=3),
        rng=random.Random(7),
    )
    assert len(bezier) == 20
    assert (bezier[-1].x, bezier[-1].y) == (400, 300)


def test_input_client_actions_and_lifo_stuck_key_release() -> None:
    vclock = VirtualClock()
    backend = DryRunBackend(clock=vclock)
    with InputClient(backend, rng=random.Random(1)) as client:
        client.move_to(50, 60)
        client.move_relative(10, -10)
        assert backend.get_cursor_pos() == (60, 50)

        client.click((100, 100), count=2, hold_ms=20, click_gap_ms=30)
        client.drag((100, 100), (200, 200), duration_ms=80)
        client.scroll(-120, steps=2, interval_ms=10)

        clicks = client.interval_click(
            (120, 130), interval_ms=100, hold_ms=20, count=3, compensate_drift=True
        )
        assert clicks == 3

        client.hotkey(["ctrl", "shift", "s"], hold_ms=30)
        client.type_text("Hi!", interval_ms=10)
        key_hits = client.interval_key("space", interval_ms=50, hold_ms=10, count=2)
        assert key_hits == 2

        # Leave keys held intentionally, then trigger emergency_stop
        client.key_down("ctrl")
        client.key_down("alt")
        client.mouse_down(MouseButton.LEFT)
        released = client.emergency_stop("test_stop")
        assert released == 3

    # Verify LIFO key release order: alt released before ctrl
    key_ups = [e.payload["key"] for e in backend.events[-3:] if e.action == "key_up"]
    assert key_ups == ["alt", "ctrl"]
    assert backend.events[-1].action == "mouse_up"
    assert not backend.pressed_keys
    assert not backend.pressed_buttons


def test_corner_failsafe_triggers_cancellation() -> None:
    backend = DryRunBackend(initial_cursor=(1, 1))
    client = InputClient(
        backend,
        failsafe=FailsafeConfig(corner_failsafe=True, corner_margin_px=4),
    )
    with pytest.raises(ExecutionCancelledError):
        client.click((200, 200))


def test_interval_click_and_key_count_zero_loops_until_stopped() -> None:
    vclock = VirtualClock()
    backend = DryRunBackend(clock=vclock)
    client = InputClient(backend)

    # count=0 with duration_s=0.25 and interval_ms=50 should run continuously for duration
    clicks = client.interval_click((10, 20), interval_ms=50, hold_ms=10, count=0, duration_s=0.22)
    assert clicks >= 4

    keys = client.interval_key("f2", interval_ms=50, hold_ms=10, count=0, duration_s=0.22)
    assert keys >= 4
