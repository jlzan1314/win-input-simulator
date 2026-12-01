from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from win_input_sim.backends.base import RealClock, VirtualClock
from win_input_sim.backends.dry_run import DryRunBackend
from win_input_sim.core.errors import (
    ExecutionCancelledError,
    SchemaValidationError,
    WaitTimeoutError,
)
from win_input_sim.core.models import (
    ClickStep,
    CronTrigger,
    DelayPolicy,
    DelayTrigger,
    HotkeyStep,
    IntervalClickStep,
    IntervalKeyStep,
    IntervalTrigger,
    LoopStep,
    Point,
    TypeTextStep,
    WaitStep,
    WaitWindowStep,
    WindowTarget,
    Workflow,
)
from win_input_sim.orchestrator.engine import WorkflowEngine
from win_input_sim.orchestrator.scheduler import (
    WorkflowScheduler,
    compute_next_fire_time,
    run_scheduled_blocking,
)
from win_input_sim.orchestrator.serializer import (
    dump_workflow_text,
    load_workflow,
    parse_workflow_text,
    save_workflow,
)


def test_serializer_json_yaml_and_validation_errors(tmp_path: Path) -> None:
    wf = Workflow(
        name="Serialization Test",
        steps=[ClickStep(pos=Point(x=10, y=20)), WaitStep(kind="fixed", ms=100)],
    )
    json_path = tmp_path / "flow.json"
    yaml_path = tmp_path / "flow.yaml"
    save_workflow(wf, json_path)
    save_workflow(wf, yaml_path)

    loaded_json = load_workflow(json_path)
    loaded_yaml = load_workflow(yaml_path)
    assert loaded_json.name == loaded_yaml.name == "Serialization Test"
    assert len(loaded_yaml.steps) == 2

    text_yaml = dump_workflow_text(wf, fmt="yaml")
    assert "Serialization Test" in text_yaml

    with pytest.raises(SchemaValidationError) as exc_info:
        parse_workflow_text('{"schema_version": "9.9", "steps": []}')
    assert exc_info.value.exit_code == 2
    assert "errors" in exc_info.value.details


def test_workflow_engine_nested_loops_speed_and_single_step() -> None:
    vclock = VirtualClock()
    backend = DryRunBackend(clock=vclock)
    events_seen: list[str] = []

    wf = Workflow(
        name="Nested Loop Flow",
        default_target=WindowTarget(process_name="notepad.exe"),
        delay_policy=DelayPolicy(speed_scale=2.0, step_gap_ms=20),
        steps=[
            WaitWindowStep(timeout_ms=500),
            ClickStep(pos=Point(x=10, y=20), enabled=False),  # skipped
            LoopStep(
                count=2,
                iteration_gap_ms=40,
                steps=[
                    ClickStep(pos=Point(x=50, y=60), hold_ms=20),
                    HotkeyStep(keys=["ctrl", "a"], hold_ms=20),
                ],
            ),
            TypeTextStep(text="ok", interval_ms=10),
            IntervalClickStep(interval_ms=60, hold_ms=10, count=2),
        ],
    )

    engine = WorkflowEngine(backend=backend, on_event=lambda e: events_seen.append(e.kind))
    res = engine.run(wf)

    assert res.status == "completed"
    assert res.steps_skipped == 1
    assert res.steps_executed >= 7
    assert "workflow_start" in events_seen
    assert "workflow_done" in events_seen
    assert "step_skipped" in events_seen

    single_res = engine.run_single_step(wf, wf.steps[-1])
    assert single_res.status == "completed"
    assert single_res.steps_executed == 1


def test_workflow_engine_cancel_and_timeout() -> None:
    backend = DryRunBackend(clock=RealClock())
    wf = Workflow(
        name="Long Wait",
        steps=[WaitStep(kind="fixed", ms=3000)],
    )
    engine = WorkflowEngine(backend=backend)

    def _stop_soon() -> None:
        time.sleep(0.03)
        engine.stop("hotkey_abort")

    t = threading.Thread(target=_stop_soon, daemon=True)
    t.start()
    with pytest.raises(ExecutionCancelledError):
        engine.run(wf)
    t.join(timeout=1.0)

    # Now test timeout_s
    engine2 = WorkflowEngine(backend=DryRunBackend(clock=RealClock()))
    with pytest.raises(WaitTimeoutError):
        engine2.run(wf, timeout_s=0.06)


def test_scheduler_cron_interval_and_blocking_runner() -> None:
    now = datetime(2026, 12, 1, 10, 0, 0)
    next_cron = compute_next_fire_time(CronTrigger(expression="*/5 * * * *"), now)
    assert next_cron == datetime(2026, 12, 1, 10, 5, 0)

    # Virtual clock blocking run
    vclock = VirtualClock(start_wall=now)
    backend = DryRunBackend(clock=vclock)
    wf = Workflow(name="Scheduled Click", steps=[ClickStep(pos=Point(x=10, y=10), hold_ms=10)])
    engine = WorkflowEngine(backend=backend)

    results = run_scheduled_blocking(
        wf,
        IntervalTrigger(interval_s=0.5, max_runs=3),
        engine=engine,
        clock=vclock,
    )
    assert len(results) == 3
    assert all(r.status == "completed" for r in results)

    # Live background scheduler with DelayTrigger(0.02s)
    done_event = threading.Event()
    scheduler = WorkflowScheduler(
        engine_factory=lambda: WorkflowEngine(backend=DryRunBackend(clock=RealClock())),
        poll_interval_s=0.01,
        on_job_update=lambda job: done_event.set() if job.runs_completed >= 1 else None,
    )
    job = scheduler.add_job(wf, DelayTrigger(delay_s=0.02))
    scheduler.start()
    try:
        assert done_event.wait(timeout=2.0)
        assert job.runs_completed == 1
        assert job.last_status == "completed"
    finally:
        scheduler.stop()


def test_workflow_level_loop_and_infinite_loop() -> None:
    backend = DryRunBackend(clock=VirtualClock())
    wf = Workflow(
        name="F1 Click Wait F12 Combo",
        loop_count=3,
        loop_gap_ms=50,
        steps=[
            IntervalKeyStep(name="F1 x2", key="f1", interval_ms=20, hold_ms=5, count=2),
            IntervalClickStep(
                name="Click x2",
                pos=Point(x=100, y=100),
                interval_ms=20,
                hold_ms=5,
                count=2,
            ),
            WaitStep(name="Gap", kind="fixed", ms=30),
            IntervalKeyStep(name="F12 x1", key="f12", interval_ms=20, hold_ms=5, count=1),
        ],
    )
    engine = WorkflowEngine(backend=backend)
    res = engine.run(wf)
    assert res.status == "completed"
    assert res.rounds_completed == 3
    assert res.steps_executed == 12
    f1_downs = [
        e for e in backend.events if e.action == "key_down" and e.payload.get("key") == "f1"
    ]
    f12_downs = [
        e for e in backend.events if e.action == "key_down" and e.payload.get("key") == "f12"
    ]
    assert len(f1_downs) == 6
    assert len(f12_downs) == 3

    # Infinite workflow loop (loop_count=0) stops cleanly on cancel after >=2 rounds
    inf_backend = DryRunBackend(clock=VirtualClock())
    inf_wf = wf.model_copy(update={"loop_count": 0})
    rounds_seen = 0

    def _on_event(ev) -> None:
        nonlocal rounds_seen
        if ev.kind == "workflow_round_done":
            rounds_seen += 1
            if rounds_seen >= 2:
                inf_engine.stop("done_testing")

    inf_engine = WorkflowEngine(backend=inf_backend, on_event=_on_event)
    with pytest.raises(ExecutionCancelledError):
        inf_engine.run(inf_wf)
    assert rounds_seen == 2
