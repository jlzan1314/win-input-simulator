from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from win_input_sim.core.models import (
    AtTimeTrigger,
    CronTrigger,
    DelayTrigger,
    IntervalTrigger,
    Trigger,
    Workflow,
)
from win_input_sim.orchestrator.scheduler import ScheduledJob, WorkflowScheduler


class SchedulePanel(QWidget):
    """Scheduled task manager panel (AtTime / Delay / Interval / Cron)."""

    status_message = Signal(str)
    _job_updated_internal = Signal()

    def __init__(
        self,
        scheduler: WorkflowScheduler,
        workflow_provider: Callable[[], Workflow],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.scheduler = scheduler
        self._workflow_provider = workflow_provider
        self._job_updated_internal.connect(self.refresh_table)
        self.scheduler._on_job_update = lambda _job: self._job_updated_internal.emit()

        self._build_ui()
        self.refresh_table()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        add_box = QGroupBox("为当前编排添加定时触发任务")
        row = QHBoxLayout(add_box)

        self.trigger_combo = QComboBox()
        self.trigger_combo.addItem("每隔 N 秒周期执行 (interval)", "interval")
        self.trigger_combo.addItem("延迟 N 秒后执行一次 (delay)", "delay")
        self.trigger_combo.addItem("指定时间点执行 (at_time)", "at_time")
        self.trigger_combo.addItem("Cron 表达式定时 (cron)", "cron")
        row.addWidget(self.trigger_combo)

        self.param_edit = QLineEdit("10")
        self.param_edit.setPlaceholderText("秒数 / HH:MM:SS / Cron 如 */5 * * * *")
        row.addWidget(self.param_edit, 1)

        row.addWidget(QLabel("最大次数(0=无限):"))
        self.max_runs_spin = QSpinBox()
        self.max_runs_spin.setRange(0, 100000)
        self.max_runs_spin.setValue(0)
        row.addWidget(self.max_runs_spin)

        self.add_btn = QPushButton("+ 添加定时任务")
        self.add_btn.clicked.connect(self._on_add_job)
        row.addWidget(self.add_btn)
        layout.addWidget(add_box)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["任务 ID", "任务名称", "触发类型", "下次触发", "已运行次数", "状态"]
        )
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        ctrl = QHBoxLayout()
        self.start_sched_btn = QPushButton("启动调度器")
        self.start_sched_btn.clicked.connect(self._on_start_scheduler)
        self.stop_sched_btn = QPushButton("停止调度器")
        self.stop_sched_btn.clicked.connect(self._on_stop_scheduler)
        self.remove_btn = QPushButton("移除选中任务")
        self.remove_btn.clicked.connect(self._on_remove_selected)
        ctrl.addWidget(self.start_sched_btn)
        ctrl.addWidget(self.stop_sched_btn)
        ctrl.addWidget(self.remove_btn)
        ctrl.addStretch(1)
        layout.addLayout(ctrl)

    def _on_add_job(self) -> None:
        kind = self.trigger_combo.currentData()
        val = self.param_edit.text().strip()
        max_runs = self.max_runs_spin.value() or None
        try:
            trigger: Trigger
            if kind == "interval":
                trigger = IntervalTrigger(interval_s=float(val), max_runs=max_runs)
            elif kind == "delay":
                trigger = DelayTrigger(delay_s=float(val))
            elif kind == "at_time":
                trigger = AtTimeTrigger(run_at=val)
            else:
                trigger = CronTrigger(expression=val, max_runs=max_runs)
            wf = self._workflow_provider().model_copy(deep=True)
            job = self.scheduler.add_job(wf, trigger)
            self.status_message.emit(f"已添加定时任务：{job.name}")
            self.refresh_table()
        except Exception as exc:
            QMessageBox.warning(self, "参数错误", f"无法创建定时触发器：\n{exc}")

    def _on_start_scheduler(self) -> None:
        self.scheduler.start()
        self.status_message.emit("定时调度器已启动")

    def _on_stop_scheduler(self) -> None:
        self.scheduler.stop()
        self.status_message.emit("定时调度器已停止")

    def _on_remove_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 0)
        if item is not None:
            self.scheduler.remove_job(item.text())
            self.refresh_table()

    def refresh_table(self) -> None:
        jobs: list[ScheduledJob] = self.scheduler.list_jobs()
        self.table.setRowCount(len(jobs))
        for r, job in enumerate(jobs):
            next_str = job.next_run_at.strftime("%H:%M:%S") if job.next_run_at else "-"
            vals = [
                job.job_id,
                job.name,
                job.trigger.type,
                next_str,
                str(job.runs_completed),
                job.last_status,
            ]
            for c, txt in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(txt))
