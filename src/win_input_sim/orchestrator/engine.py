from __future__ import annotations

import random
import threading
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any

from win_input_sim.backends.base import InputBackend
from win_input_sim.backends.factory import create_backend
from win_input_sim.core.api import InputClient
from win_input_sim.core.errors import ExecutionCancelledError, WaitTimeoutError
from win_input_sim.core.models import (
    ClickStep,
    DelayPolicy,
    DragStep,
    HotkeyStep,
    InputMode,
    IntervalClickStep,
    IntervalKeyStep,
    KeyStep,
    LoopStep,
    MoveStep,
    ScrollStep,
    Step,
    TypeTextStep,
    WaitKeyStep,
    WaitStep,
    WaitWindowStep,
    WindowTarget,
    Workflow,
)
from win_input_sim.core.safety import ExecutionControl, SafetyController

# Process-wide mutex to prevent concurrent foreground SendInput runs fighting over the cursor
FOREGROUND_INPUT_LOCK = threading.RLock()


@dataclass
class EngineEvent:
    kind: str
    workflow_id: str
    step_id: str | None = None
    step_type: str | None = None
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExecutionResult:
    workflow_id: str
    workflow_name: str
    status: str  # "completed" | "cancelled" | "timeout" | "error"
    steps_executed: int = 0
    steps_skipped: int = 0
    rounds_completed: int = 0
    elapsed_ms: float = 0.0
    error: str | None = None
    released_inputs: int = 0


EventListener = Callable[[EngineEvent], None]


class WorkflowEngine:
    """Executes declarative Workflows with pause/resume/cancel, loops, delays, and failsafes."""

    def __init__(
        self,
        *,
        backend: InputBackend | None = None,
        dry_run: bool = False,
        fallback_target: WindowTarget | None = None,
        control: ExecutionControl | None = None,
        on_event: EventListener | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._fixed_backend = backend
        self.dry_run = dry_run
        self.fallback_target = fallback_target
        self.control = control if control is not None else ExecutionControl()
        self.on_event = on_event
        self.rng = rng if rng is not None else random.Random()
        self._active_safeties: list[SafetyController] = []
        self._lock = threading.Lock()

    def pause(self) -> None:
        self.control.pause()

    def resume(self) -> None:
        self.control.resume()

    def stop(self, reason: str = "Stopped by user") -> int:
        self.control.cancel(reason)
        released = 0
        with self._lock:
            safeties = list(self._active_safeties)
        for safety in safeties:
            released += safety.emergency_stop(reason)
        return released

    def _emit(
        self,
        kind: str,
        wf: Workflow,
        *,
        step: Step | None = None,
        message: str = "",
        **details: Any,
    ) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(
                EngineEvent(
                    kind=kind,
                    workflow_id=wf.id,
                    step_id=step.id if step is not None else None,
                    step_type=step.type if step is not None else None,
                    message=message,
                    details=details,
                )
            )
        except Exception:
            pass

    def _uses_foreground(self, wf: Workflow, steps: list[Step]) -> bool:
        if self.dry_run or (
            self._fixed_backend is not None and self._fixed_backend.capabilities.is_dry_run
        ):
            return False
        for step in steps:
            eff_mode = step.mode or wf.default_backend
            if eff_mode == InputMode.SYSTEM_SEND_INPUT:
                return True
            if isinstance(step, LoopStep) and self._uses_foreground(wf, step.steps):
                return True
        return False

    def run(
        self,
        workflow: Workflow,
        *,
        speed_scale: float | None = None,
        timeout_s: float | None = None,
        override_target: WindowTarget | None = None,
        override_mode: InputMode | None = None,
        loop_count: int | None = None,
        loop_gap_ms: int | None = None,
    ) -> ExecutionResult:
        """Execute a complete Workflow synchronously (call from worker thread in GUI)."""
        return self._execute_steps(
            workflow,
            workflow.steps,
            speed_scale=speed_scale,
            timeout_s=timeout_s,
            override_target=override_target,
            override_mode=override_mode,
            loop_count=workflow.loop_count if loop_count is None else loop_count,
            loop_gap_ms=workflow.loop_gap_ms if loop_gap_ms is None else loop_gap_ms,
        )

    def run_single_step(
        self,
        workflow: Workflow,
        step: Step,
        *,
        speed_scale: float | None = None,
        override_target: WindowTarget | None = None,
        override_mode: InputMode | None = None,
    ) -> ExecutionResult:
        """Run a single step (for GUI step test-run)."""
        return self._execute_steps(
            workflow,
            [step],
            speed_scale=speed_scale,
            timeout_s=None,
            override_target=override_target,
            override_mode=override_mode,
            loop_count=1,
            loop_gap_ms=0,
        )

    def _execute_steps(
        self,
        workflow: Workflow,
        steps: list[Step],
        *,
        speed_scale: float | None,
        timeout_s: float | None,
        override_target: WindowTarget | None,
        override_mode: InputMode | None,
        loop_count: int = 1,
        loop_gap_ms: int = 0,
    ) -> ExecutionResult:
        self.control.failsafe = workflow.failsafe_config
        policy: DelayPolicy = workflow.delay_policy
        if speed_scale is not None:
            policy = policy.model_copy(update={"speed_scale": speed_scale})

        default_target = override_target or workflow.default_target or self.fallback_target
        default_mode = override_mode or workflow.default_backend

        clients: dict[InputMode, InputClient] = {}
        safeties: list[SafetyController] = []

        def get_client(mode: InputMode) -> InputClient:
            if mode in clients:
                return clients[mode]
            backend = (
                self._fixed_backend
                if self._fixed_backend is not None
                else create_backend(mode, dry_run=self.dry_run)
            )
            safety = SafetyController(backend, failsafe=workflow.failsafe_config)
            safety.control = self.control
            safeties.append(safety)
            with self._lock:
                self._active_safeties.append(safety)
            client = InputClient(
                backend,
                default_target=default_target,
                delay_policy=policy,
                safety=safety,
                rng=self.rng,
            )
            clients[mode] = client
            return client

        primary_client = get_client(default_mode)
        clock = primary_client.backend.clock
        start_s = clock.monotonic()
        deadline_s = (start_s + timeout_s) if timeout_s is not None else None

        timer_cancel: threading.Timer | None = None
        timeout_flag = threading.Event()
        if timeout_s is not None and timeout_s > 0:

            def _on_timeout() -> None:
                timeout_flag.set()
                self.control.cancel(f"Workflow timed out after {timeout_s}s")

            timer_cancel = threading.Timer(timeout_s, _on_timeout)
            timer_cancel.daemon = True
            timer_cancel.start()

        lock_ctx = (
            FOREGROUND_INPUT_LOCK if self._uses_foreground(workflow, steps) else nullcontext()
        )
        counters = {"executed": 0, "skipped": 0}
        is_infinite_loop = loop_count == 0
        total_rounds_label = "∞" if is_infinite_loop else str(loop_count)
        self._emit(
            "workflow_start",
            workflow,
            message=f"开始执行流程: {workflow.name} (循环={total_rounds_label}次)",
        )

        status = "completed"
        err_msg: str | None = None
        released = 0
        rounds_completed = 0

        try:
            with lock_ctx:
                while True:
                    self.control.wait_if_paused()
                    self.control.check()
                    self._check_deadline(clock, deadline_s, "Workflow execution exceeded timeout_s")
                    if is_infinite_loop or loop_count > 1:
                        self._emit(
                            "workflow_round_start",
                            workflow,
                            message=(f"开始第 {rounds_completed + 1}/{total_rounds_label} 轮循环"),
                            round=rounds_completed + 1,
                        )
                    self._run_step_list(
                        workflow,
                        steps,
                        get_client=get_client,
                        default_mode=default_mode,
                        default_target=default_target,
                        deadline_s=deadline_s,
                        counters=counters,
                    )
                    rounds_completed += 1
                    if is_infinite_loop or loop_count > 1:
                        self._emit(
                            "workflow_round_done",
                            workflow,
                            message=(f"完成第 {rounds_completed}/{total_rounds_label} 轮循环"),
                            round=rounds_completed,
                        )
                    if not is_infinite_loop and rounds_completed >= loop_count:
                        break
                    if loop_gap_ms > 0:
                        primary_client.wait_ms(loop_gap_ms)
                    elif not any(s.enabled for s in steps):
                        # Avoid busy spinning if an infinite workflow has zero enabled steps
                        primary_client.wait_ms(50)
        except ExecutionCancelledError as exc:
            if timeout_flag.is_set():
                status = "timeout"
                err_msg = f"Workflow timed out after {timeout_s}s"
                self._emit("workflow_error", workflow, message=err_msg)
                raise WaitTimeoutError(err_msg) from exc
            status = "cancelled"
            err_msg = str(exc)
            self._emit("workflow_cancelled", workflow, message=err_msg)
            raise
        except WaitTimeoutError as exc:
            status = "timeout"
            err_msg = str(exc)
            self._emit("workflow_error", workflow, message=err_msg)
            raise
        except Exception as exc:
            status = "error"
            err_msg = str(exc)
            self._emit("workflow_error", workflow, message=err_msg)
            raise
        finally:
            if timer_cancel is not None:
                timer_cancel.cancel()
            for safety in safeties:
                released += safety.cleanup()
                with self._lock:
                    if safety in self._active_safeties:
                        self._active_safeties.remove(safety)

        elapsed_ms = round((clock.monotonic() - start_s) * 1000.0, 3)
        self._emit(
            "workflow_done",
            workflow,
            message=(
                f"流程完成: {workflow.name} "
                f"(rounds={rounds_completed}, steps={counters['executed']})"
            ),
            elapsed_ms=elapsed_ms,
        )
        return ExecutionResult(
            workflow_id=workflow.id,
            workflow_name=workflow.name,
            status=status,
            steps_executed=counters["executed"],
            steps_skipped=counters["skipped"],
            rounds_completed=rounds_completed,
            elapsed_ms=elapsed_ms,
            error=err_msg,
            released_inputs=released,
        )

    def _check_deadline(self, clock, deadline_s: float | None, timeout_msg: str) -> None:
        if deadline_s is not None and clock.monotonic() >= deadline_s:
            raise WaitTimeoutError(timeout_msg)

    def _run_step_list(
        self,
        workflow: Workflow,
        steps: list[Step],
        *,
        get_client: Callable[[InputMode], InputClient],
        default_mode: InputMode,
        default_target: WindowTarget | None,
        deadline_s: float | None,
        counters: dict[str, int],
    ) -> None:
        for idx, step in enumerate(steps):
            self.control.wait_if_paused()
            self.control.check()
            eff_mode = step.mode or default_mode
            client = get_client(eff_mode)
            self._check_deadline(
                client.backend.clock, deadline_s, "Workflow execution exceeded timeout_s"
            )

            if not step.enabled:
                counters["skipped"] += 1
                self._emit(
                    "step_skipped",
                    workflow,
                    step=step,
                    message=f"跳过步骤: {step.name or step.type}",
                )
                continue

            eff_target = (
                step.target
                if (step.target is not None and not step.target.is_empty())
                else default_target
            )
            self._emit(
                "step_start",
                workflow,
                step=step,
                message=f"执行步骤 [{step.type}] {step.name or step.id}",
            )

            if isinstance(step, MoveStep):
                client.move_to(
                    step.pos.x,
                    step.pos.y,
                    space=step.pos.space,
                    profile=step.profile,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, ClickStep):
                client.click(
                    step.pos,
                    button=step.button,
                    count=step.count,
                    hold_ms=step.hold_ms,
                    click_gap_ms=step.click_gap_ms,
                    move_profile=step.move_profile,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, DragStep):
                client.drag(
                    step.start,
                    step.end,
                    button=step.button,
                    duration_ms=step.duration_ms,
                    hold_before_move_ms=step.hold_before_move_ms,
                    hold_before_release_ms=step.hold_before_release_ms,
                    move_profile=step.move_profile,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, ScrollStep):
                client.scroll(
                    step.delta,
                    orientation=step.orientation,
                    pos=step.pos,
                    steps=step.steps,
                    interval_ms=step.interval_ms,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, KeyStep):
                if step.action == "down":
                    if step.delay_before_ms:
                        client.wait_ms(step.delay_before_ms)
                    client.key_down(step.key, use_scancode=step.use_scancode, target=eff_target)
                    if step.delay_after_ms:
                        client.wait_ms(step.delay_after_ms)
                elif step.action == "up":
                    if step.delay_before_ms:
                        client.wait_ms(step.delay_before_ms)
                    client.key_up(step.key, use_scancode=step.use_scancode, target=eff_target)
                    if step.delay_after_ms:
                        client.wait_ms(step.delay_after_ms)
                else:
                    client.key_tap(
                        step.key,
                        hold_ms=step.hold_ms,
                        repeat=step.repeat,
                        repeat_gap_ms=step.repeat_gap_ms,
                        use_scancode=step.use_scancode,
                        target=eff_target,
                        delay_before_ms=step.delay_before_ms,
                        delay_after_ms=step.delay_after_ms,
                    )
            elif isinstance(step, HotkeyStep):
                client.hotkey(
                    step.keys,
                    hold_ms=step.hold_ms,
                    key_gap_ms=step.key_gap_ms,
                    use_scancode=step.use_scancode,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, TypeTextStep):
                client.type_text(
                    step.text,
                    interval_ms=step.interval_ms,
                    jitter_ms=step.jitter_ms,
                    use_unicode=step.use_unicode,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, IntervalClickStep):
                client.interval_click(
                    step.pos,
                    button=step.button,
                    interval_ms=step.interval_ms,
                    jitter_ms=step.jitter_ms,
                    hold_ms=step.hold_ms,
                    count=step.count,
                    duration_s=step.duration_s,
                    compensate_drift=step.compensate_drift,
                    move_profile=step.move_profile,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, IntervalKeyStep):
                client.interval_key(
                    step.key,
                    interval_ms=step.interval_ms,
                    jitter_ms=step.jitter_ms,
                    hold_ms=step.hold_ms,
                    count=step.count,
                    duration_s=step.duration_s,
                    compensate_drift=step.compensate_drift,
                    use_scancode=step.use_scancode,
                    target=eff_target,
                    delay_before_ms=step.delay_before_ms,
                    delay_after_ms=step.delay_after_ms,
                )
            elif isinstance(step, WaitStep):
                if step.kind == "fixed":
                    assert step.ms is not None
                    client.wait_ms(step.ms, high_precision=step.high_precision)
                elif step.kind == "random":
                    assert step.min_ms is not None and step.max_ms is not None
                    client.wait_random(
                        step.min_ms,
                        step.max_ms,
                        distribution=step.distribution,
                        mean_ms=step.mean_ms,
                        std_ms=step.std_ms,
                        high_precision=step.high_precision,
                    )
                elif step.kind == "until":
                    assert step.until is not None
                    client.wait_until(step.until, high_precision=step.high_precision)
            elif isinstance(step, WaitWindowStep):
                win_target = step.window or eff_target
                client.wait_for_window(
                    win_target,
                    state=step.state,
                    timeout_ms=step.timeout_ms,
                    poll_ms=step.poll_ms,
                )
            elif isinstance(step, WaitKeyStep):
                client.wait_for_key(
                    step.key,
                    timeout_ms=step.timeout_ms,
                    poll_ms=step.poll_ms,
                )
            elif isinstance(step, LoopStep):
                if step.delay_before_ms:
                    client.wait_ms(step.delay_before_ms)
                loop_start = client.backend.clock.monotonic()
                iteration = 0
                is_infinite = step.infinite or step.count == 0
                while True:
                    self.control.wait_if_paused()
                    self.control.check()
                    self._check_deadline(
                        client.backend.clock, deadline_s, "Workflow execution exceeded timeout_s"
                    )
                    if not is_infinite:
                        if step.count is not None and iteration >= step.count:
                            break
                        if (
                            step.duration_s is not None
                            and (client.backend.clock.monotonic() - loop_start) >= step.duration_s
                        ):
                            break
                    self._run_step_list(
                        workflow,
                        step.steps,
                        get_client=get_client,
                        default_mode=eff_mode,
                        default_target=eff_target,
                        deadline_s=deadline_s,
                        counters=counters,
                    )
                    iteration += 1
                    if not is_infinite:
                        if step.count is not None and iteration >= step.count:
                            break
                        if (
                            step.duration_s is not None
                            and (client.backend.clock.monotonic() - loop_start) >= step.duration_s
                        ):
                            break
                    if step.iteration_gap_ms > 0:
                        client.wait_ms(step.iteration_gap_ms)
                if step.delay_after_ms:
                    client.wait_ms(step.delay_after_ms)

            counters["executed"] += 1
            self._emit("step_done", workflow, step=step, message=f"完成步骤 [{step.type}]")
            if idx < len(steps) - 1:
                client.timing.wait_step_gap()
