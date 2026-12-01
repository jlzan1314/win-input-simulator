from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from croniter import croniter

from win_input_sim.backends.base import Clock, RealClock
from win_input_sim.core.models import (
    AtTimeTrigger,
    CronTrigger,
    DelayTrigger,
    IntervalTrigger,
    Trigger,
    Workflow,
)
from win_input_sim.core.safety import ExecutionControl
from win_input_sim.core.timing import parse_target_datetime
from win_input_sim.orchestrator.engine import ExecutionResult, WorkflowEngine

logger = logging.getLogger("win_input_sim.scheduler")


@dataclass
class ScheduledJob:
    job_id: str
    name: str
    workflow: Workflow
    trigger: Trigger
    enabled: bool = True
    runs_completed: int = 0
    last_status: str = "idle"
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    running: bool = False


def compute_next_fire_time(
    trigger: Trigger,
    now: datetime,
    *,
    runs_completed: int = 0,
    first_schedule: bool = True,
) -> datetime | None:
    """Compute the next wall-clock fire time for a Trigger, or None if exhausted."""
    if not trigger.enabled:
        return None
    if isinstance(trigger, AtTimeTrigger):
        if runs_completed >= 1:
            return None
        return parse_target_datetime(trigger.run_at, now)
    if isinstance(trigger, DelayTrigger):
        if runs_completed >= 1:
            return None
        return now + timedelta(seconds=trigger.delay_s)
    if isinstance(trigger, IntervalTrigger):
        if trigger.max_runs is not None and runs_completed >= trigger.max_runs:
            return None
        return now + timedelta(seconds=trigger.interval_s)
    if isinstance(trigger, CronTrigger):
        if trigger.max_runs is not None and runs_completed >= trigger.max_runs:
            return None
        return croniter(trigger.expression, now).get_next(datetime)
    return None


class WorkflowScheduler:
    """Non-blocking background scheduler with per-job non-reentrancy and cron support."""

    def __init__(
        self,
        *,
        engine_factory: Callable[[], WorkflowEngine] | None = None,
        clock: Clock | None = None,
        poll_interval_s: float = 0.05,
        on_job_update: Callable[[ScheduledJob], None] | None = None,
    ) -> None:
        self._engine_factory = engine_factory or (lambda: WorkflowEngine())
        self.clock: Clock = clock if clock is not None else RealClock()
        self._poll_interval_s = max(0.01, poll_interval_s)
        self._on_job_update = on_job_update

        self._lock = threading.Lock()
        self._jobs: dict[str, ScheduledJob] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_engines: list[WorkflowEngine] = []

    def add_job(
        self,
        workflow: Workflow,
        trigger: Trigger,
        *,
        name: str | None = None,
        job_id: str | None = None,
    ) -> ScheduledJob:
        jid = job_id or f"job_{uuid4().hex[:8]}"
        now = self.clock.wall_now()
        next_fire = compute_next_fire_time(trigger, now, runs_completed=0, first_schedule=True)
        job = ScheduledJob(
            job_id=jid,
            name=name or f"{workflow.name} ({trigger.type})",
            workflow=workflow,
            trigger=trigger,
            enabled=trigger.enabled,
            next_run_at=next_fire,
        )
        with self._lock:
            self._jobs[jid] = job
        self._notify(job)
        return job

    def remove_job(self, job_id: str) -> bool:
        with self._lock:
            return self._jobs.pop(job_id, None) is not None

    def set_job_enabled(self, job_id: str, enabled: bool) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.enabled = enabled
            job.trigger.enabled = enabled
            job.next_run_at = (
                compute_next_fire_time(
                    job.trigger, self.clock.wall_now(), runs_completed=job.runs_completed
                )
                if enabled
                else None
            )
        self._notify(job)
        return True

    def list_jobs(self) -> list[ScheduledJob]:
        with self._lock:
            return list(self._jobs.values())

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="win-sim-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            engines = list(self._active_engines)
        for eng in engines:
            eng.stop("Scheduler stopped")
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None

    def _notify(self, job: ScheduledJob) -> None:
        if self._on_job_update is not None:
            try:
                self._on_job_update(job)
            except Exception:
                pass

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            now = self.clock.wall_now()
            due_jobs: list[ScheduledJob] = []
            with self._lock:
                for job in self._jobs.values():
                    if not job.enabled or job.next_run_at is None:
                        continue
                    if now >= job.next_run_at:
                        if job.running:
                            # Non-reentrant: advance schedule and skip overlapping execution
                            job.next_run_at = compute_next_fire_time(
                                job.trigger, now, runs_completed=job.runs_completed
                            )
                            continue
                        job.running = True
                        job.last_status = "running"
                        due_jobs.append(job)

            for job in due_jobs:
                self._notify(job)
                t = threading.Thread(
                    target=self._execute_job,
                    args=(job,),
                    name=f"win-sim-job-{job.job_id}",
                    daemon=True,
                )
                t.start()

            self._stop_event.wait(timeout=self._poll_interval_s)

    def _execute_job(self, job: ScheduledJob) -> None:
        engine = self._engine_factory()
        with self._lock:
            self._active_engines.append(engine)
        try:
            res = engine.run(job.workflow)
            status = res.status
        except Exception as exc:
            logger.exception("Scheduled job %s failed", job.job_id)
            status = f"error: {exc}"
        finally:
            now = self.clock.wall_now()
            with self._lock:
                if engine in self._active_engines:
                    self._active_engines.remove(engine)
                job.running = False
                job.runs_completed += 1
                job.last_run_at = now
                job.last_status = status
                job.next_run_at = compute_next_fire_time(
                    job.trigger,
                    now,
                    runs_completed=job.runs_completed,
                    first_schedule=False,
                )
            self._notify(job)


def run_scheduled_blocking(
    workflow: Workflow,
    trigger: Trigger,
    *,
    engine: WorkflowEngine,
    clock: Clock | None = None,
    control: ExecutionControl | None = None,
) -> list[ExecutionResult]:
    """Blocking schedule runner (used by CLI `win-sim schedule run`)."""
    clk = clock if clock is not None else RealClock()
    ctrl = control if control is not None else engine.control
    results: list[ExecutionResult] = []
    runs = 0
    while True:
        ctrl.check()
        now = clk.wall_now()
        next_at = compute_next_fire_time(trigger, now, runs_completed=runs)
        if next_at is None:
            break
        wait_s = max(0.0, (next_at - now).total_seconds())
        while wait_s > 0:
            ctrl.check()
            chunk = min(wait_s, 0.05)
            clk.sleep(chunk)
            wait_s -= chunk
        ctrl.check()
        res = engine.run(workflow)
        results.append(res)
        runs += 1
    return results
