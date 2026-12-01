from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from win_input_sim.backends.base import InputBackend
from win_input_sim.core.models import Step, WindowTarget, Workflow
from win_input_sim.orchestrator.engine import EngineEvent, ExecutionResult, WorkflowEngine


class WorkflowRunWorker(QThread):
    """Runs WorkflowEngine on a background QThread so GUI stays responsive."""

    event_emitted = Signal(object)  # EngineEvent
    finished_result = Signal(object)  # ExecutionResult
    failed_error = Signal(str)

    def __init__(
        self,
        workflow: Workflow,
        *,
        dry_run: bool = False,
        fallback_target: WindowTarget | None = None,
        single_step: Step | None = None,
        speed_scale: float | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.workflow = workflow
        self.dry_run = dry_run
        self.fallback_target = fallback_target
        self.single_step = single_step
        self.speed_scale = speed_scale
        self.engine = WorkflowEngine(
            dry_run=dry_run,
            fallback_target=fallback_target,
            on_event=self._on_engine_event,
        )

    def _on_engine_event(self, ev: EngineEvent) -> None:
        self.event_emitted.emit(ev)

    def pause(self) -> None:
        self.engine.pause()

    def resume(self) -> None:
        self.engine.resume()

    def stop_execution(self, reason: str = "Stopped from GUI") -> None:
        self.engine.stop(reason)

    def run(self) -> None:
        try:
            if self.single_step is not None:
                res: ExecutionResult = self.engine.run_single_step(
                    self.workflow,
                    self.single_step,
                    speed_scale=self.speed_scale,
                )
            else:
                res = self.engine.run(
                    self.workflow,
                    speed_scale=self.speed_scale,
                )
            self.finished_result.emit(res)
        except Exception as exc:
            self.failed_error.emit(str(exc))


class WindowListWorker(QThread):
    """Enumerates windows off the UI thread."""

    loaded = Signal(list)
    failed = Signal(str)

    def __init__(
        self,
        backend: InputBackend,
        *,
        title_contains: str | None = None,
        include_invisible: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.backend = backend
        self.title_contains = title_contains
        self.include_invisible = include_invisible

    def run(self) -> None:
        try:
            wins = self.backend.list_windows(
                title_contains=self.title_contains or None,
                include_invisible=self.include_invisible,
            )
            self.loaded.emit(wins)
        except Exception as exc:
            self.failed.emit(str(exc))
