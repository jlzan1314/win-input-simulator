from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from win_input_sim import __version__
from win_input_sim.backends.base import InputBackend
from win_input_sim.backends.factory import create_backend
from win_input_sim.backends.win32.hook_recorder import Win32HookRecorder
from win_input_sim.backends.win32.hotkey import GlobalHotkeyManager, parse_hotkey_spec
from win_input_sim.backends.win32.uac import get_admin_status
from win_input_sim.core.config import AppConfig, load_app_config
from win_input_sim.core.models import (
    ClickStep,
    CoordSpace,
    DelayDistribution,
    InputMode,
    IntervalClickStep,
    IntervalKeyStep,
    MouseButton,
    MoveKind,
    MoveProfile,
    Point,
    RawInputEvent,
    Step,
    TypeTextStep,
    WaitStep,
    WaitWindowStep,
    Workflow,
)
from win_input_sim.gui.widgets.property_panel import PropertyPanel
from win_input_sim.gui.widgets.recorder_bar import (
    MiniRecorderBar,
    RecordingOptionsDialog,
    RecordingPreviewDialog,
)
from win_input_sim.gui.widgets.schedule_panel import SchedulePanel
from win_input_sim.gui.widgets.settings_panel import SettingsPanel
from win_input_sim.gui.widgets.step_editor import StepEditorWidget
from win_input_sim.gui.widgets.window_picker import WindowPickerDialog
from win_input_sim.gui.workers import WorkflowRunWorker
from win_input_sim.orchestrator.engine import EngineEvent, ExecutionResult, WorkflowEngine
from win_input_sim.orchestrator.scheduler import WorkflowScheduler
from win_input_sim.orchestrator.serializer import load_workflow, save_workflow
from win_input_sim.recorder.base import MockRecorderBackend, RecorderBackend
from win_input_sim.recorder.codegen import PythonScriptGenerator
from win_input_sim.recorder.session import RecorderSession


def _format_hotkey_label(spec: str) -> str:
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if not parts:
        return ""
    formatted: list[str] = []
    for part in parts:
        low = part.lower()
        if low in ("ctrl", "control"):
            formatted.append("Ctrl")
        elif low == "alt":
            formatted.append("Alt")
        elif low == "shift":
            formatted.append("Shift")
        elif low in ("win", "super", "meta"):
            formatted.append("Win")
        elif len(low) <= 3 and low.startswith("f") and low[1:].isdigit():
            formatted.append(low.upper())
        elif len(low) == 1:
            formatted.append(low.upper())
        else:
            formatted.append(part.capitalize())
    return "+".join(formatted)


class MainWindow(QMainWindow):
    """Primary PySide6 desktop workbench for win-input-simulator."""

    _hotkey_run_toggle_sig = Signal()
    _hotkey_emergency_sig = Signal()
    _hotkey_record_toggle_sig = Signal()

    def __init__(
        self,
        *,
        dry_run: bool = False,
        config_path: Path | None = None,
        initial_workflow_path: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"点击器 v{__version__}")
        self.resize(1180, 780)

        self.dry_run = dry_run or (sys.platform != "win32")
        self.config_path = config_path
        self.config: AppConfig = load_app_config(config_path)
        self.probe_backend: InputBackend = create_backend(
            self.config.default_mode,
            dry_run=self.dry_run,
            fallback_dry_run_on_non_windows=True,
        )

        self.workflow: Workflow = (
            load_workflow(initial_workflow_path)
            if initial_workflow_path is not None and initial_workflow_path.exists()
            else Workflow(
                name="新建自动化流程",
                default_backend=self.config.default_mode,
                default_target=self.config.default_target,
                delay_policy=self.config.delay_policy,
                failsafe_config=self.config.failsafe_config,
            )
        )
        self._current_file: Path | None = initial_workflow_path
        self._run_worker: WorkflowRunWorker | None = None
        self._stopping_workflow: bool = False
        self._rec_session: RecorderSession | None = None
        self._mini_rec_bar: MiniRecorderBar | None = None
        self._registered_hotkeys: tuple[str, str, str] | None = None

        self.scheduler = WorkflowScheduler(
            engine_factory=lambda: WorkflowEngine(
                dry_run=self.dry_run,
                fallback_target=self.config.default_target,
            )
        )
        self.hotkey_manager = GlobalHotkeyManager()
        self._hotkey_run_toggle_sig.connect(self._toggle_workflow_via_hotkey)
        self._hotkey_emergency_sig.connect(self.stop_workflow)
        self._hotkey_record_toggle_sig.connect(self._toggle_recording_via_hotkey)

        self._build_toolbar()
        self._build_central_ui()
        self._build_status_bar()
        self._sync_config_to_ui(self.config)
        self._register_global_hotkeys()

    def _build_toolbar(self) -> None:
        tb = QToolBar("主工具栏", self)
        tb.setMovable(False)
        self.addToolBar(tb)

        self.new_btn = QPushButton("新建")
        self.new_btn.clicked.connect(self._on_new_workflow)
        tb.addWidget(self.new_btn)

        self.template_btn = QPushButton("常用模板 ▾")
        tpl_menu = QMenu(self)
        tpl_menu.addAction(
            "F1 连按 + 间隔点击 + 延时 + F12 连按（整条流程无限循环）",
            lambda: self.load_preset_template("combo_loop"),
        )
        tpl_menu.addAction(
            "后台窗口间隔连点示例", lambda: self.load_preset_template("interval_click")
        )
        tpl_menu.addAction(
            "类人轨迹点击 + 随机延时 + 文本输入",
            lambda: self.load_preset_template("click_and_type"),
        )
        self.template_btn.setMenu(tpl_menu)
        tb.addWidget(self.template_btn)

        self.open_btn = QPushButton("打开方案")
        self.open_btn.clicked.connect(self._on_open_workflow)
        tb.addWidget(self.open_btn)

        self.save_btn = QPushButton("保存方案")
        self.save_btn.clicked.connect(self._on_save_workflow)
        tb.addWidget(self.save_btn)

        self.export_py_btn = QPushButton("导出 .py")
        self.export_py_btn.clicked.connect(self._on_export_py)
        tb.addWidget(self.export_py_btn)

        tb.addSeparator()

        self.run_btn = QPushButton("▶ 运行流程")
        self.run_btn.setProperty("role", "success")
        self.run_btn.setMinimumWidth(144)
        self.run_btn.clicked.connect(self.toggle_workflow)
        tb.addWidget(self.run_btn)

        tb.addSeparator()

        self.record_btn = QPushButton("● 录制脚本")
        self.record_btn.setProperty("role", "primary")
        self.record_btn.clicked.connect(self.start_recording_dialog)
        tb.addWidget(self.record_btn)

        self.dry_run_chk = QCheckBox("演练模式 (Dry-Run)")
        self.dry_run_chk.setChecked(self.dry_run)
        self.dry_run_chk.toggled.connect(self._on_dry_run_toggled)
        tb.addWidget(self.dry_run_chk)

    def _build_central_ui(self) -> None:
        container = QWidget(self)
        self.setCentralWidget(container)
        main_layout = QVBoxLayout(container)

        outer_split = QSplitter(Qt.Orientation.Vertical)
        main_layout.addWidget(outer_split, 1)

        self.tabs = QTabWidget()
        outer_split.addWidget(self.tabs)

        # ---- Tab 1: Workflow Editor ----
        wf_tab = QWidget()
        wf_layout = QVBoxLayout(wf_tab)

        wf_header = QHBoxLayout()
        wf_header.addWidget(QLabel("流程名称:"))
        self.wf_name_edit = QLineEdit(self.workflow.name)
        self.wf_name_edit.textChanged.connect(self._on_wf_name_changed)
        wf_header.addWidget(self.wf_name_edit, 1)

        wf_header.addWidget(QLabel("流程循环:"))
        self.wf_loop_spin = QSpinBox()
        self.wf_loop_spin.setRange(0, 100_000)
        self.wf_loop_spin.setSpecialValueText("∞ 一直循环")
        self.wf_loop_spin.setSuffix(" 轮")
        self.wf_loop_spin.setValue(self.workflow.loop_count)
        self.wf_loop_spin.setToolTip(
            "整条流程重复执行的次数；设为 0 表示按顺序执行完所有步骤后"
            "从第 1 步开始无限循环，直到手动停止或按急停热键"
        )
        self.wf_loop_spin.valueChanged.connect(self._on_wf_loop_count_changed)
        wf_header.addWidget(self.wf_loop_spin)

        wf_header.addWidget(QLabel("轮次间隔:"))
        self.wf_loop_gap_spin = QSpinBox()
        self.wf_loop_gap_spin.setRange(0, 86_400_000)
        self.wf_loop_gap_spin.setSingleStep(100)
        self.wf_loop_gap_spin.setSuffix(" ms")
        self.wf_loop_gap_spin.setValue(self.workflow.loop_gap_ms)
        self.wf_loop_gap_spin.setToolTip("每一轮流程执行完毕后、进入下一轮之前的等待间隔（毫秒）")
        self.wf_loop_gap_spin.valueChanged.connect(self._on_wf_loop_gap_changed)
        wf_header.addWidget(self.wf_loop_gap_spin)

        self.target_banner_lbl = QLabel("目标窗口：未选择（全局）")
        wf_header.addWidget(self.target_banner_lbl)

        self.jump_settings_btn = QPushButton("去设置选择窗口")
        self.jump_settings_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        wf_header.addWidget(self.jump_settings_btn)
        wf_layout.addLayout(wf_header)

        wf_split = QSplitter(Qt.Orientation.Horizontal)
        self.step_editor = StepEditorWidget(self.workflow)
        self.step_editor.step_selected.connect(self._on_step_selected)
        self.step_editor.run_single_step_requested.connect(self._on_run_single_step)

        self.property_panel = PropertyPanel()
        self.property_panel.step_updated.connect(self._on_step_updated)
        self.property_panel.pick_coord_requested.connect(self.open_window_picker)

        wf_split.addWidget(self.step_editor)
        wf_split.addWidget(self.property_panel)
        wf_split.setSizes([560, 560])
        wf_layout.addWidget(wf_split, 1)
        self.tabs.addTab(wf_tab, "流程编排")

        # ---- Tab 2: Scheduler ----
        self.schedule_panel = SchedulePanel(self.scheduler, lambda: self.workflow)
        self.schedule_panel.status_message.connect(self.log)
        self.tabs.addTab(self.schedule_panel, "定时任务")

        # ---- Tab 3: Settings & Process PID ----
        self.settings_panel = SettingsPanel(
            self.probe_backend,
            self.config,
            config_path=self.config_path,
        )
        self.settings_panel.config_changed.connect(self._sync_config_to_ui)
        self.settings_panel.status_message.connect(self.log)
        self.tabs.addTab(self.settings_panel, "设置与目标窗口")

        # ---- Bottom Log Console ----
        log_widget = QWidget()
        log_layout = QVBoxLayout(log_widget)
        log_layout.setContentsMargins(0, 4, 0, 0)
        log_bar = QHBoxLayout()
        log_bar.addWidget(QLabel("<b>实时执行日志</b>"))
        log_bar.addStretch(1)
        clear_btn = QPushButton("清空日志")
        log_bar.addWidget(clear_btn)
        log_layout.addLayout(log_bar)

        self.log_console = QPlainTextEdit()
        self.log_console.setReadOnly(True)
        self.log_console.setMaximumBlockCount(1000)
        clear_btn.clicked.connect(self.log_console.clear)
        log_layout.addWidget(self.log_console)
        outer_split.addWidget(log_widget)
        outer_split.setSizes([580, 160])

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        status = get_admin_status()
        if status.is_admin:
            perm_text = "权限：超级管理员"
        elif status.platform == "win32":
            perm_text = "权限：普通用户（如需控制提权窗口请在设置界面重启为管理员）"
        else:
            perm_text = f"环境：{status.platform}（Dry-Run 演练）"
        self.perm_badge = QLabel(perm_text)
        self.target_status_lbl = QLabel("目标窗口：未选择（全局）")
        self.version_lbl = QLabel(f"版本：v{__version__}")
        sb.addPermanentWidget(self.target_status_lbl)
        sb.addPermanentWidget(self.version_lbl)
        sb.addWidget(self.perm_badge)

    def log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_console.appendPlainText(f"[{ts}] {message}")

    def _hotkey_specs_tuple(self, config: AppConfig) -> tuple[str, str, str]:
        fs = config.failsafe_config
        return (
            fs.run_toggle_hotkey.strip(),
            fs.emergency_hotkey.strip(),
            fs.record_toggle_hotkey.strip(),
        )

    def _register_global_hotkeys(self) -> None:
        self.hotkey_manager.stop()
        self.hotkey_manager.clear()

        run_spec, emerg_spec, rec_spec = self._hotkey_specs_tuple(self.config)
        self._registered_hotkeys = (run_spec, emerg_spec, rec_spec)

        seen_bindings: set[tuple[int, int]] = set()
        entries = (
            ("run_toggle", run_spec, self._hotkey_run_toggle_sig.emit),
            ("emergency_stop", emerg_spec, self._hotkey_emergency_sig.emit),
            ("record_toggle", rec_spec, self._hotkey_record_toggle_sig.emit),
        )
        for name, spec, callback in entries:
            if not spec:
                continue
            try:
                binding = parse_hotkey_spec(spec)
            except Exception as exc:
                self.log(f"[热键配置异常] {name} ({spec}): {exc}")
                continue
            if binding in seen_bindings:
                continue
            seen_bindings.add(binding)
            self.hotkey_manager.register(name, spec, callback)

        try:
            res = self.hotkey_manager.start()
            if sys.platform == "win32":
                for name, (ok, err) in res.items():
                    if not ok:
                        self.log(f"[热键警告] {name}: {err}")
        except Exception as exc:
            self.log(f"[热键配置异常] {exc}")

    def _sync_config_to_ui(self, config: AppConfig) -> None:
        self.config = config
        self.workflow.default_backend = config.default_mode
        self.workflow.default_target = config.default_target
        self.workflow.delay_policy = config.delay_policy
        self.workflow.failsafe_config = config.failsafe_config

        display = self.settings_panel.selected_window_display()
        summary = (
            display
            if display
            else (
                config.default_target.summary()
                if (config.default_target and not config.default_target.is_empty())
                else "未选择（全局）"
            )
        )
        self.target_banner_lbl.setText(f"目标窗口：{summary}")
        self.target_status_lbl.setText(f"目标窗口：{summary}")
        self.property_panel.set_default_target_info(config.default_target)

        is_running = self._run_worker is not None and self._run_worker.isRunning()
        self._set_run_button_state(running=is_running, stopping=self._stopping_workflow)

        new_hotkeys = self._hotkey_specs_tuple(config)
        if self._registered_hotkeys is not None and new_hotkeys != self._registered_hotkeys:
            self._register_global_hotkeys()
            run_lbl = _format_hotkey_label(new_hotkeys[0]) or "未设置"
            self.log(f"已更新全局快捷键：启动/停止={run_lbl}")

    def _on_dry_run_toggled(self, checked: bool) -> None:
        self.dry_run = checked
        self.log(f"已切换演练模式：{'开启 (Dry-Run)' if checked else '关闭 (真实输入)'}")

    def _on_wf_name_changed(self, text: str) -> None:
        self.workflow.name = text.strip() or "Untitled Workflow"

    def _on_wf_loop_count_changed(self, value: int) -> None:
        self.workflow.loop_count = int(value)

    def _on_wf_loop_gap_changed(self, value: int) -> None:
        self.workflow.loop_gap_ms = int(value)

    def _sync_workflow_header(self) -> None:
        self.wf_name_edit.blockSignals(True)
        self.wf_name_edit.setText(self.workflow.name)
        self.wf_name_edit.blockSignals(False)

        self.wf_loop_spin.blockSignals(True)
        self.wf_loop_spin.setValue(self.workflow.loop_count)
        self.wf_loop_spin.blockSignals(False)

        self.wf_loop_gap_spin.blockSignals(True)
        self.wf_loop_gap_spin.setValue(self.workflow.loop_gap_ms)
        self.wf_loop_gap_spin.blockSignals(False)

    def _on_step_selected(self, row: int) -> None:
        step = self.workflow.steps[row] if 0 <= row < len(self.workflow.steps) else None
        self.property_panel.load_step(row, step)

    def _on_step_updated(self, row: int, updated_step: Step) -> None:
        if 0 <= row < len(self.workflow.steps):
            self.workflow.steps[row] = updated_step
            self.step_editor.update_step_label(row)

    # -------------------- Workflow File Ops --------------------

    def _on_new_workflow(self) -> None:
        self.workflow = Workflow(
            name="新建自动化流程",
            default_backend=self.config.default_mode,
            default_target=self.config.default_target,
            delay_policy=self.config.delay_policy,
            failsafe_config=self.config.failsafe_config,
        )
        self._current_file = None
        self._sync_workflow_header()
        self.step_editor.set_workflow(self.workflow)
        self.log("已创建新流程")

    def load_preset_template(self, preset: str) -> None:
        loop_count = 1
        loop_gap_ms = 0
        if preset == "combo_loop":
            steps: list[Step] = [
                IntervalKeyStep(
                    name="按 F1 共 3 次",
                    key="f1",
                    interval_ms=300,
                    hold_ms=40,
                    count=3,
                ),
                IntervalClickStep(
                    name="左键间隔点击 5 次",
                    pos=Point(x=200, y=150, space=CoordSpace.WINDOW_CLIENT),
                    button=MouseButton.LEFT,
                    interval_ms=500,
                    jitter_ms=0,
                    hold_ms=40,
                    count=5,
                    compensate_drift=True,
                ),
                WaitStep(name="插入固定间隔 1000ms", kind="fixed", ms=1000),
                IntervalKeyStep(
                    name="按 F12 共 2 次",
                    key="f12",
                    interval_ms=300,
                    hold_ms=40,
                    count=2,
                ),
            ]
            name = "按键 + 间隔点击 + 延时 + F12 循环模板"
            mode = InputMode.WINDOW_MESSAGE
            loop_count = 0
            loop_gap_ms = 500
        elif preset == "interval_click":
            steps = [
                WaitWindowStep(name="等待目标窗口就绪", timeout_ms=5000),
                IntervalClickStep(
                    name="窗口客户区间隔连点 10 次",
                    pos=Point(x=120, y=80, space=CoordSpace.WINDOW_CLIENT),
                    button=MouseButton.LEFT,
                    interval_ms=500,
                    jitter_ms=40,
                    count=10,
                    compensate_drift=True,
                ),
            ]
            name = "后台窗口间隔连点模板"
            mode = InputMode.WINDOW_MESSAGE
        else:
            steps = [
                ClickStep(
                    name="贝塞尔曲线移动到目标并点击",
                    pos=Point(x=200, y=150, space=CoordSpace.WINDOW_CLIENT),
                    move_profile=MoveProfile(kind=MoveKind.BEZIER, duration_ms=220, jitter_px=2),
                ),
                WaitStep(
                    name="类人随机延时 100~300ms",
                    kind="random",
                    min_ms=100,
                    max_ms=300,
                    distribution=DelayDistribution.GAUSSIAN,
                ),
                TypeTextStep(name="输入中文测试文本", text="Hello WinSim 你好", interval_ms=25),
            ]
            name = "点击与文本输入模板"
            mode = self.config.default_mode

        self.workflow = Workflow(
            name=name,
            default_backend=mode,
            default_target=self.config.default_target,
            delay_policy=self.config.delay_policy,
            failsafe_config=self.config.failsafe_config,
            loop_count=loop_count,
            loop_gap_ms=loop_gap_ms,
            steps=steps,
        )
        self._current_file = None
        self._sync_workflow_header()
        self.step_editor.set_workflow(self.workflow)
        self.tabs.setCurrentIndex(0)
        loop_desc = "∞ 一直循环" if loop_count == 0 else f"{loop_count} 轮"
        self.log(f"已加载示例模板：{name}（共 {len(steps)} 步，流程循环={loop_desc}）")

    def _on_open_workflow(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "打开编排方案", "", "Workflow (*.json *.yaml *.yml)"
        )
        if not path:
            return
        try:
            self.workflow = load_workflow(path)
            self._current_file = Path(path)
            self._sync_workflow_header()
            self.step_editor.set_workflow(self.workflow)
            self.log(f"已加载方案：{path}（共 {len(self.workflow.steps)} 步）")
        except Exception as exc:
            QMessageBox.warning(self, "打开失败", str(exc))

    def _on_save_workflow(self) -> None:
        path = str(self._current_file) if self._current_file else ""
        if not path:
            path, _ = QFileDialog.getSaveFileName(
                self, "保存编排方案", "workflow.json", "JSON (*.json);;YAML (*.yaml)"
            )
            if not path:
                return
        saved = save_workflow(self.workflow, path)
        self._current_file = saved
        self.log(f"已保存方案：{saved}")

    def _on_export_py(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出独立 Python 脚本", "workflow_script.py", "Python (*.py)"
        )
        if not path:
            return
        code = PythonScriptGenerator().generate(self.workflow)
        Path(path).write_text(code, encoding="utf-8")
        self.log(f"已导出 Python 脚本：{path}")

    # -------------------- Execution --------------------

    def _toggle_workflow_via_hotkey(self) -> None:
        if self._run_worker is not None and self._run_worker.isRunning():
            self.stop_workflow()
            return
        if self._rec_session is not None and self._rec_session.is_recording:
            self.log("正在录制脚本，已忽略全局启动快捷键")
            return
        self.start_workflow()

    def toggle_workflow(self) -> None:
        if self._run_worker is not None and self._run_worker.isRunning():
            self.stop_workflow()
        else:
            self.start_workflow()

    def start_workflow(self, *, single_step: Step | None = None) -> None:
        if self._run_worker is not None and self._run_worker.isRunning():
            self.log("已有流程正在执行，请先停止。")
            return
        self._stopping_workflow = False
        self._set_run_button_state(running=True)

        worker = WorkflowRunWorker(
            self.workflow.model_copy(deep=True),
            dry_run=self.dry_run,
            fallback_target=self.config.default_target,
            single_step=single_step,
            parent=self,
        )
        self._run_worker = worker
        worker.event_emitted.connect(self._on_engine_event)
        worker.finished_result.connect(self._on_run_finished)
        worker.failed_error.connect(self._on_run_failed)
        worker.finished.connect(self._on_worker_finished)
        worker.start()

    def _on_run_single_step(self, row: int) -> None:
        if 0 <= row < len(self.workflow.steps):
            self.start_workflow(single_step=self.workflow.steps[row])

    def stop_workflow(self) -> None:
        if self._run_worker is not None and self._run_worker.isRunning():
            if self._stopping_workflow:
                return
            self._stopping_workflow = True
            self._set_run_button_state(running=True, stopping=True)
            self._run_worker.stop_execution("用户触发停止/急停")
            self.log("已发送急停信号并清理已按下按键")

    def _on_engine_event(self, ev: EngineEvent) -> None:
        self.log(f"[{ev.kind}] {ev.message}")

    def _on_run_finished(self, res: ExecutionResult) -> None:
        self._reset_run_buttons()
        self.log(
            f"执行完成：status={res.status}, rounds={res.rounds_completed}, "
            f"steps={res.steps_executed}, skipped={res.steps_skipped}, "
            f"elapsed={res.elapsed_ms:.1f}ms"
        )

    def _on_run_failed(self, err: str) -> None:
        self._reset_run_buttons()
        self.log(f"执行中止/失败：{err}")

    def _on_worker_finished(self) -> None:
        if self.sender() is self._run_worker:
            self._reset_run_buttons()

    def _set_run_button_state(self, *, running: bool, stopping: bool = False) -> None:
        hk = _format_hotkey_label(self.config.failsafe_config.run_toggle_hotkey)
        suffix = f" ({hk})" if hk else ""
        if stopping:
            self.run_btn.setText("■ 正在停止...")
            self.run_btn.setProperty("role", "danger")
            self.run_btn.setEnabled(False)
        elif running:
            self.run_btn.setText(f"■ 停止流程{suffix}")
            self.run_btn.setProperty("role", "danger")
            self.run_btn.setEnabled(True)
        else:
            self.run_btn.setText(f"▶ 运行流程{suffix}")
            self.run_btn.setProperty("role", "success")
            self.run_btn.setEnabled(True)
        self.run_btn.setToolTip(
            f"点击或按全局快捷键 {hk} 启动/停止流程（可在「设置与目标窗口」修改）"
            if hk
            else "点击启动/停止流程（可在「设置与目标窗口」设置全局快捷键）"
        )
        style = self.run_btn.style()
        if style is not None:
            style.unpolish(self.run_btn)
            style.polish(self.run_btn)
        self.run_btn.update()

    def _reset_run_buttons(self) -> None:
        self._stopping_workflow = False
        self._set_run_button_state(running=False)

    # -------------------- Recording & Window Picker --------------------

    def _toggle_recording_via_hotkey(self) -> None:
        if self._rec_session is not None and self._rec_session.is_recording:
            self.stop_recording()
        else:
            self.start_recording_dialog()

    def start_recording_dialog(self) -> None:
        dlg = RecordingOptionsDialog(
            self.config.recording_options,
            default_target=self.config.default_target,
            parent=self,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        app_hwnd = int(self.winId()) if sys.platform == "win32" else None
        opts = dlg.build_options(ignore_app_hwnd=app_hwnd)

        window_origin: tuple[int, int] | None = None
        if opts.target_window is not None and not opts.target_window.is_empty():
            try:
                info = self.probe_backend.resolve_window(opts.target_window)
                window_origin = info.client_origin
            except Exception as exc:
                self.log(f"录制目标窗口解析失败，将改用屏幕坐标：{exc}")

        rec_backend: RecorderBackend
        if self.dry_run or sys.platform != "win32":
            rec_backend = MockRecorderBackend(
                scripted_events=[
                    RawInputEvent(
                        timestamp_ms=100, kind="mouse_down", x=220, y=260, button=MouseButton.LEFT
                    ),
                    RawInputEvent(
                        timestamp_ms=140, kind="mouse_up", x=220, y=260, button=MouseButton.LEFT
                    ),
                    RawInputEvent(timestamp_ms=400, kind="key_down", key="enter"),
                    RawInputEvent(timestamp_ms=440, kind="key_up", key="enter"),
                ]
            )
        else:
            rec_backend = Win32HookRecorder(record_keyboard=opts.record_keyboard)

        self._rec_session = RecorderSession(
            rec_backend,
            options=opts,
            failsafe=self.config.failsafe_config,
            window_origin=window_origin,
        )
        try:
            self._rec_session.start()
        except Exception as exc:
            QMessageBox.warning(self, "启动录制失败", str(exc))
            self._rec_session = None
            return

        self.log("脚本录制已开始...")
        self._mini_rec_bar = MiniRecorderBar(self._rec_session)
        self._mini_rec_bar.stop_requested.connect(self.stop_recording)
        self._mini_rec_bar.show()
        if dlg.minimize_main_chk.isChecked():
            self.showMinimized()

    def stop_recording(self) -> None:
        if self._rec_session is None:
            return
        result = self._rec_session.stop(workflow_name=self.workflow.name)
        self._rec_session = None
        if self._mini_rec_bar is not None:
            self._mini_rec_bar.close()
            self._mini_rec_bar = None
        self.showNormal()
        self.activateWindow()

        preview = RecordingPreviewDialog(result.workflow, result.event_count, parent=self)
        if preview.exec() == preview.DialogCode.Accepted:
            self.workflow.steps.extend(preview.workflow.steps)
            self.step_editor.refresh_list()
            self.log(f"已插入录制步骤：{len(preview.workflow.steps)} 步")

    def open_window_picker(self) -> None:
        dlg = WindowPickerDialog(self.probe_backend, parent=self)
        dlg.coord_picked.connect(self._on_coord_picked)
        dlg.exec()

    def _on_coord_picked(self, x: int, y: int, space: CoordSpace) -> None:
        self.property_panel.set_picked_point(x, y, space=space)
        self.log(f"准星已回填坐标：({x}, {y}) [{space.value}]")

    def closeEvent(self, event) -> None:
        self.stop_workflow()
        self.scheduler.stop()
        self.hotkey_manager.stop()
        if self._mini_rec_bar is not None:
            self._mini_rec_bar.close()
        super().closeEvent(event)
