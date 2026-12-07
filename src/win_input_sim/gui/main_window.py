from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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
    QTabBar,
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
from win_input_sim.backends.win32.window import format_window_info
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
    WindowInfo,
    WindowTarget,
    Workflow,
)
from win_input_sim.gui.widgets.property_panel import PropertyPanel
from win_input_sim.gui.widgets.recorder_bar import (
    MiniRecorderBar,
    RecordingOptionsDialog,
    RecordingPreviewDialog,
)
from win_input_sim.gui.widgets.schedule_panel import SchedulePanel
from win_input_sim.gui.widgets.settings_panel import (
    SettingsPanel,
    build_remembered_target,
    match_window_target,
)
from win_input_sim.gui.widgets.step_editor import StepEditorWidget
from win_input_sim.gui.widgets.window_picker import WindowPickerDialog
from win_input_sim.gui.workers import WorkflowRunWorker
from win_input_sim.orchestrator.engine import EngineEvent, ExecutionResult, WorkflowEngine
from win_input_sim.orchestrator.scheduler import WorkflowScheduler
from win_input_sim.orchestrator.serializer import load_workflow, save_workflow
from win_input_sim.recorder.base import MockRecorderBackend, RecorderBackend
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


def _target_dump(target: WindowTarget | None) -> dict | None:
    if target is None or target.is_empty():
        return None
    return target.model_dump(exclude_none=True)


@dataclass
class WorkflowSlot:
    """Independent workflow tab/session that can bind its own window and run concurrently."""

    slot_id: str
    workflow: Workflow
    file_path: Path | None = None
    target_display: str = ""
    hotkey: str = ""
    enabled: bool = True
    worker: WorkflowRunWorker | None = None
    running: bool = False
    stopping: bool = False
    selected_row: int = 0

    def is_running(self) -> bool:
        return self.running or (self.worker is not None and self.worker.isRunning())


class MainWindow(QMainWindow):
    """Primary PySide6 desktop workbench for win-input-simulator."""

    _hotkey_run_toggle_sig = Signal()
    _hotkey_slot_toggle_sig = Signal(str)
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
        self.resize(1200, 790)

        self.dry_run = dry_run or (sys.platform != "win32")
        self.config_path = config_path
        self.config: AppConfig = load_app_config(config_path)
        self._last_settings_target: WindowTarget | None = (
            self.config.default_target.model_copy(deep=True)
            if self.config.default_target is not None
            else None
        )
        self._last_settings_mode: InputMode = self.config.default_mode
        self._available_windows: list[WindowInfo] = []
        self._syncing_scheme_ui: bool = False

        self.probe_backend: InputBackend = create_backend(
            self.config.default_mode,
            dry_run=self.dry_run,
            fallback_dry_run_on_non_windows=True,
        )

        initial_wf: Workflow = (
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
        self._slots: list[WorkflowSlot] = [
            WorkflowSlot(
                slot_id=f"slot_{uuid4().hex[:8]}",
                workflow=initial_wf,
                file_path=initial_workflow_path,
            )
        ]
        self._active_slot_idx: int = 0
        self._rec_session: RecorderSession | None = None
        self._mini_rec_bar: MiniRecorderBar | None = None
        self._registered_hotkeys: tuple[object, ...] | None = None

        self.scheduler = WorkflowScheduler(
            engine_factory=lambda: WorkflowEngine(
                dry_run=self.dry_run,
                fallback_target=self.workflow.default_target or self.config.default_target,
            )
        )
        self.hotkey_manager = GlobalHotkeyManager()
        self._hotkey_run_toggle_sig.connect(self._toggle_workflow_via_hotkey)
        self._hotkey_slot_toggle_sig.connect(self._toggle_slot_via_hotkey)
        self._hotkey_emergency_sig.connect(self.stop_all_workflows)
        self._hotkey_record_toggle_sig.connect(self._toggle_recording_via_hotkey)

        self._build_toolbar()
        self._build_central_ui()
        self._build_status_bar()
        self._refresh_scheme_tabs()
        self._sync_active_slot_to_ui()
        self._sync_config_to_ui(self.config)
        self._register_global_hotkeys()

    # -------------------- Active-Slot Compatibility Properties --------------------

    @property
    def _active_slot(self) -> WorkflowSlot:
        return self._slots[self._active_slot_idx]

    @property
    def workflow(self) -> Workflow:
        return self._active_slot.workflow

    @workflow.setter
    def workflow(self, value: Workflow) -> None:
        self._active_slot.workflow = value

    @property
    def _current_file(self) -> Path | None:
        return self._active_slot.file_path

    @_current_file.setter
    def _current_file(self, value: Path | None) -> None:
        self._active_slot.file_path = value

    @property
    def _run_worker(self) -> WorkflowRunWorker | None:
        return self._active_slot.worker

    @_run_worker.setter
    def _run_worker(self, value: WorkflowRunWorker | None) -> None:
        self._active_slot.worker = value

    @property
    def _stopping_workflow(self) -> bool:
        return self._active_slot.stopping

    @_stopping_workflow.setter
    def _stopping_workflow(self, value: bool) -> None:
        self._active_slot.stopping = value

    @property
    def workflow_slots(self) -> list[WorkflowSlot]:
        return list(self._slots)

    def _find_slot_by_id(self, slot_id: str) -> WorkflowSlot | None:
        for slot in self._slots:
            if slot.slot_id == slot_id:
                return slot
        return None

    def _slot_log_prefix(self, slot: WorkflowSlot) -> str:
        if len(self._slots) <= 1:
            return ""
        return f"[{slot.workflow.name}] "

    # -------------------- UI Construction --------------------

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

        self.save_as_btn = QPushButton("另存为")
        self.save_as_btn.setToolTip("将当前方案保存到新的 .json / .yaml 文件，不覆盖原文件")
        self.save_as_btn.clicked.connect(self._on_save_workflow_as)
        tb.addWidget(self.save_as_btn)

        tb.addSeparator()

        self.run_btn = QPushButton("▶ 运行流程")
        self.run_btn.setProperty("role", "success")
        self.run_btn.setMinimumWidth(144)
        self.run_btn.clicked.connect(self.toggle_workflow)
        tb.addWidget(self.run_btn)

        self.run_all_btn = QPushButton("▶▶ 全部运行")
        self.run_all_btn.setProperty("role", "primary")
        self.run_all_btn.setMinimumWidth(148)
        self.run_all_btn.clicked.connect(self.toggle_all_workflows)
        self.run_all_action = tb.addWidget(self.run_all_btn)
        self.run_all_action.setVisible(False)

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

        # ---- Tab 1: Multi-Scheme Workflow Editor ----
        wf_tab = QWidget()
        wf_layout = QVBoxLayout(wf_tab)
        wf_layout.setSpacing(8)

        # Multi-scheme bar (each scheme tab binds its own target window & runs independently)
        scheme_bar = QHBoxLayout()
        scheme_bar.setSpacing(6)
        scheme_bar.addWidget(QLabel("<b>方案列表:</b>"))

        self.scheme_tabs = QTabBar()
        self.scheme_tabs.setProperty("role", "scheme_tabs")
        self.scheme_tabs.setExpanding(False)
        self.scheme_tabs.setDrawBase(False)
        self.scheme_tabs.setMovable(False)
        self.scheme_tabs.setTabsClosable(False)
        self.scheme_tabs.currentChanged.connect(self._on_scheme_tab_changed)
        self.scheme_tabs.tabCloseRequested.connect(self.close_workflow_slot)
        scheme_bar.addWidget(self.scheme_tabs, 1)

        self.add_scheme_btn = QPushButton("+ 新增方案")
        self.add_scheme_btn.setToolTip("新增一套独立方案，可绑定另一个窗口同时并行执行")
        self.add_scheme_btn.clicked.connect(lambda: self.add_workflow_slot())
        scheme_bar.addWidget(self.add_scheme_btn)

        self.open_new_scheme_btn = QPushButton("+ 打开为新方案")
        self.open_new_scheme_btn.setToolTip("直接打开一个 .json/.yaml 方案文件作为新标签页")
        self.open_new_scheme_btn.clicked.connect(self._on_open_workflow_in_new_tab)
        scheme_bar.addWidget(self.open_new_scheme_btn)

        self.clone_scheme_btn = QPushButton("复制方案")
        self.clone_scheme_btn.setToolTip("复制当前方案到新标签页，改绑另一个窗口即可多开")
        self.clone_scheme_btn.clicked.connect(self.clone_current_slot)
        scheme_bar.addWidget(self.clone_scheme_btn)
        wf_layout.addLayout(scheme_bar)

        # Row 1: Workflow name, loop count, loop gap, batch-run switch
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

        self.scheme_enabled_chk = QCheckBox("参与批量运行")
        self.scheme_enabled_chk.setChecked(True)
        self.scheme_enabled_chk.setToolTip(
            "勾选后，点击「全部运行」或按全局启停热键时会一起启动本方案；取消勾选则仅单独手动运行"
        )
        self.scheme_enabled_chk.toggled.connect(self._on_scheme_enabled_changed)
        wf_header.addWidget(self.scheme_enabled_chk)
        wf_layout.addLayout(wf_header)

        # Row 2: Per-scheme Target Window binding & independent hotkey
        target_row = QHBoxLayout()
        target_row.addWidget(QLabel("目标窗口:"))
        self.scheme_window_combo = QComboBox()
        self.scheme_window_combo.setMinimumWidth(340)
        self.scheme_window_combo.setToolTip(
            "为当前方案独立选择目标窗口（每套方案可绑定不同窗口，互不干扰；点右侧刷新获取窗口列表）"
        )
        self.scheme_window_combo.activated.connect(self._on_scheme_window_activated)
        target_row.addWidget(self.scheme_window_combo, 1)

        self.scheme_refresh_win_btn = QPushButton("刷新窗口")
        self.scheme_refresh_win_btn.setProperty("role", "primary")
        self.scheme_refresh_win_btn.setToolTip("手动刷新可见窗口列表（与设置页共享，仅记录 HWND）")
        self.scheme_refresh_win_btn.clicked.connect(self._on_refresh_windows_clicked)
        target_row.addWidget(self.scheme_refresh_win_btn)

        self.scheme_clear_win_btn = QPushButton("清除")
        self.scheme_clear_win_btn.setToolTip("清除当前方案的目标窗口绑定")
        self.scheme_clear_win_btn.clicked.connect(self._on_clear_scheme_window)
        target_row.addWidget(self.scheme_clear_win_btn)

        target_row.addWidget(QLabel("独立快捷键:"))
        self.scheme_hotkey_combo = QComboBox()
        self.scheme_hotkey_combo.setEditable(True)
        self.scheme_hotkey_combo.setMinimumWidth(115)
        for preset in ("", "f10", "f9", "f8", "f7", "f11", "ctrl+alt+1", "ctrl+alt+2"):
            self.scheme_hotkey_combo.addItem(preset)
        hk_edit = self.scheme_hotkey_combo.lineEdit()
        if hk_edit is not None:
            hk_edit.setPlaceholderText("跟随全局")
            hk_edit.setClearButtonEnabled(True)
        self.scheme_hotkey_combo.setToolTip(
            "可选：为当前方案单独设置启停热键（如方案1设 f9、方案2设 f10）；留空则跟随全局热键"
        )
        self.scheme_hotkey_combo.currentTextChanged.connect(self._on_scheme_hotkey_changed)
        target_row.addWidget(self.scheme_hotkey_combo)

        self.jump_settings_btn = QPushButton("设置页")
        self.jump_settings_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        target_row.addWidget(self.jump_settings_btn)
        wf_layout.addLayout(target_row)

        # Keep legacy target_banner_lbl reference (not shown separately; status bar + combo show it)
        self.target_banner_lbl = QLabel("目标窗口：未选择（全局）")

        wf_split = QSplitter(Qt.Orientation.Horizontal)
        self.step_editor = StepEditorWidget(self.workflow)
        self.step_editor.step_selected.connect(self._on_step_selected)
        self.step_editor.step_enabled_changed.connect(self._on_step_enabled_changed)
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
        self.settings_panel.windows_refreshed.connect(self._on_windows_refreshed)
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
        outer_split.setSizes([590, 160])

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
        self.running_status_lbl = QLabel("")
        self.target_status_lbl = QLabel("目标窗口：未选择（全局）")
        self.version_lbl = QLabel(f"版本：v{__version__}")
        sb.addPermanentWidget(self.running_status_lbl)
        sb.addPermanentWidget(self.target_status_lbl)
        sb.addPermanentWidget(self.version_lbl)
        sb.addWidget(self.perm_badge)

    def log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_console.appendPlainText(f"[{ts}] {message}")

    # -------------------- Multi-Scheme Management --------------------

    def add_workflow_slot(
        self,
        *,
        workflow: Workflow | None = None,
        file_path: Path | None = None,
        switch: bool = True,
    ) -> WorkflowSlot:
        """Create a new independent workflow tab/slot for multi-window execution."""
        if workflow is None:
            workflow = Workflow(
                name=f"方案 {len(self._slots) + 1}",
                default_backend=self.config.default_mode,
                default_target=None,
                delay_policy=self.config.delay_policy,
                failsafe_config=self.config.failsafe_config,
            )
        slot = WorkflowSlot(
            slot_id=f"slot_{uuid4().hex[:8]}",
            workflow=workflow,
            file_path=file_path,
        )
        # Match existing window list if loaded workflow has a target (HWND or remembered title)
        if workflow.default_target is not None and not workflow.default_target.is_empty():
            claimed = {
                s.workflow.default_target.hwnd
                for s in self._slots
                if s.workflow.default_target is not None
                and s.workflow.default_target.hwnd is not None
            }
            matched, rebound = match_window_target(
                workflow.default_target, self._available_windows, exclude_hwnds=claimed
            )
            if matched is not None:
                workflow.default_target = build_remembered_target(matched)
                slot.target_display = format_window_info(matched)
                if rebound:
                    self.log(f"[{workflow.name}] 已按窗口名称自动重绑：{slot.target_display}")
        self._slots.append(slot)
        new_idx = len(self._slots) - 1
        self._refresh_scheme_tabs()
        if switch:
            self.switch_workflow_slot(new_idx)
        else:
            self._refresh_run_buttons()
        self.tabs.setCurrentIndex(0)
        self.log(f"已新增方案标签：{slot.workflow.name}（共 {len(self._slots)} 套方案）")
        return slot

    def clone_current_slot(self) -> WorkflowSlot:
        """Duplicate active workflow into a new tab (with cleared target window)."""
        cur = self._active_slot
        cloned_wf = cur.workflow.model_copy(deep=True)
        cloned_wf.id = f"wf_{uuid4().hex[:8]}"
        cloned_wf.name = f"{cur.workflow.name} (副本)"
        cloned_wf.default_target = None
        return self.add_workflow_slot(workflow=cloned_wf, file_path=None, switch=True)

    def switch_workflow_slot(self, index: int) -> None:
        if not (0 <= index < len(self._slots)):
            return
        if 0 <= self._active_slot_idx < len(self._slots):
            self._slots[
                self._active_slot_idx
            ].selected_row = self.step_editor.list_widget.currentRow()
        self._active_slot_idx = index
        self.scheme_tabs.blockSignals(True)
        self.scheme_tabs.setCurrentIndex(index)
        self.scheme_tabs.blockSignals(False)
        self._sync_active_slot_to_ui()

    def close_workflow_slot(self, index: int) -> None:
        if len(self._slots) <= 1:
            self.log("至少保留 1 套方案。")
            return
        if not (0 <= index < len(self._slots)):
            return
        slot = self._slots[index]
        if slot.is_running():
            self.stop_slot(slot)
            if slot.worker is not None:
                slot.worker.wait(2000)

        removed_name = slot.workflow.name
        del self._slots[index]
        if self._active_slot_idx >= len(self._slots):
            self._active_slot_idx = len(self._slots) - 1
        elif index < self._active_slot_idx:
            self._active_slot_idx -= 1

        self._refresh_scheme_tabs()
        self._sync_active_slot_to_ui()
        self._register_global_hotkeys()
        self.log(f"已关闭方案：{removed_name}（剩余 {len(self._slots)} 套方案）")

    def _on_scheme_tab_changed(self, index: int) -> None:
        if self._syncing_scheme_ui or not (0 <= index < len(self._slots)):
            return
        if index != self._active_slot_idx:
            self.switch_workflow_slot(index)

    def _format_scheme_tab_title(self, idx: int, slot: WorkflowSlot) -> str:
        name = slot.workflow.name.strip() or f"方案 {idx + 1}"
        if len(name) > 16:
            name = name[:15] + "…"
        prefix = "● " if slot.is_running() else ("" if slot.enabled else "[停] ")
        hk = _format_hotkey_label(slot.hotkey)
        suffix = f" [{hk}]" if hk else ""
        return f"{prefix}{idx + 1}. {name}{suffix}"

    def _refresh_scheme_tabs(self) -> None:
        self._syncing_scheme_ui = True
        self.scheme_tabs.blockSignals(True)
        try:
            while self.scheme_tabs.count() > len(self._slots):
                self.scheme_tabs.removeTab(self.scheme_tabs.count() - 1)
            while self.scheme_tabs.count() < len(self._slots):
                self.scheme_tabs.addTab("")
            self.scheme_tabs.setTabsClosable(len(self._slots) > 1)
            for idx, slot in enumerate(self._slots):
                self.scheme_tabs.setTabText(idx, self._format_scheme_tab_title(idx, slot))
                target_txt = self._slot_target_summary(slot)
                hk_txt = _format_hotkey_label(slot.hotkey) or "跟随全局"
                state_txt = (
                    "运行中"
                    if slot.is_running()
                    else ("已启用" if slot.enabled else "不参与批量运行")
                )
                self.scheme_tabs.setTabToolTip(
                    idx,
                    f"方案：{slot.workflow.name}\n状态：{state_txt}\n目标窗口：{target_txt}\n快捷键：{hk_txt}",
                )
                if slot.is_running():
                    self.scheme_tabs.setTabTextColor(idx, QColor("#107c10"))
                elif not slot.enabled:
                    self.scheme_tabs.setTabTextColor(idx, QColor("#9ca3af"))
                else:
                    self.scheme_tabs.setTabTextColor(idx, QColor())
            if 0 <= self._active_slot_idx < self.scheme_tabs.count():
                self.scheme_tabs.setCurrentIndex(self._active_slot_idx)
        finally:
            self.scheme_tabs.blockSignals(False)
            self._syncing_scheme_ui = False

    def _slot_target_summary(self, slot: WorkflowSlot) -> str:
        if slot.target_display:
            return slot.target_display
        target = slot.workflow.default_target
        if target is not None and not target.is_empty():
            return target.summary()
        return "未选择（全局）"

    def _sync_active_slot_to_ui(self) -> None:
        slot = self._active_slot
        self._syncing_scheme_ui = True
        try:
            self._sync_workflow_header()
            self.scheme_enabled_chk.blockSignals(True)
            self.scheme_enabled_chk.setChecked(slot.enabled)
            self.scheme_enabled_chk.blockSignals(False)

            self.scheme_hotkey_combo.blockSignals(True)
            self.scheme_hotkey_combo.setCurrentText(slot.hotkey)
            self.scheme_hotkey_combo.blockSignals(False)
        finally:
            self._syncing_scheme_ui = False

        self._refresh_scheme_window_combo()
        self.step_editor.set_workflow(slot.workflow, select_row=slot.selected_row)
        self._refresh_run_buttons()

    def _refresh_scheme_window_combo(self) -> None:
        slot = self._active_slot
        target = slot.workflow.default_target

        self._syncing_scheme_ui = True
        self.scheme_window_combo.blockSignals(True)
        try:
            self.scheme_window_combo.clear()
            self.scheme_window_combo.addItem("未选择（全局模式）", None)

            matched_idx = -1
            for win in self._available_windows:
                display = format_window_info(win)
                self.scheme_window_combo.addItem(display, win)
                if target is not None and target.hwnd is not None and win.hwnd == target.hwnd:
                    matched_idx = self.scheme_window_combo.count() - 1
                    slot.target_display = display

            if target is None or target.is_empty():
                self.scheme_window_combo.setCurrentIndex(0)
            elif matched_idx >= 0:
                self.scheme_window_combo.setCurrentIndex(matched_idx)
            else:
                label = slot.target_display or target.summary()
                self.scheme_window_combo.insertItem(1, f"已选窗口：{label}", target)
                self.scheme_window_combo.setCurrentIndex(1)
        finally:
            self.scheme_window_combo.blockSignals(False)
            self._syncing_scheme_ui = False

        has_target = target is not None and not target.is_empty()
        self.scheme_clear_win_btn.setEnabled(has_target)

        summary = self._slot_target_summary(slot)
        self.target_banner_lbl.setText(f"目标窗口：{summary}")
        self.target_status_lbl.setText(f"目标窗口：{summary}")
        self.property_panel.set_default_target_info(target)

    def _on_refresh_windows_clicked(self) -> None:
        self.settings_panel.refresh_windows()

    def _on_windows_refreshed(self, windows: list[WindowInfo]) -> None:
        self._available_windows = list(windows)
        self.config = self.settings_panel.config
        self._last_settings_target = (
            self.config.default_target.model_copy(deep=True)
            if self.config.default_target is not None
            else None
        )

        claimed_hwnds: set[int] = set()
        pending_slots: list[WorkflowSlot] = []

        # Pass 1: keep exact live HWND bindings and backfill remembered title if missing
        for slot in self._slots:
            t = slot.workflow.default_target
            if t is None or t.is_empty():
                continue
            if t.hwnd is not None:
                exact = next((w for w in self._available_windows if w.hwnd == t.hwnd), None)
                if exact is not None:
                    claimed_hwnds.add(exact.hwnd)
                    slot.workflow.default_target = build_remembered_target(exact)
                    slot.target_display = format_window_info(exact)
                    continue
            pending_slots.append(slot)

        # Pass 2: rebind slots whose old HWND/PID disappeared by matching remembered window title
        for slot in pending_slots:
            matched, rebound = match_window_target(
                slot.workflow.default_target,
                self._available_windows,
                exclude_hwnds=claimed_hwnds,
            )
            if matched is not None:
                claimed_hwnds.add(matched.hwnd)
                slot.workflow.default_target = build_remembered_target(matched)
                slot.target_display = format_window_info(matched)
                if rebound:
                    self.log(
                        f"{self._slot_log_prefix(slot)}已按窗口名称自动重绑：{slot.target_display}"
                    )

        self._refresh_scheme_window_combo()
        self._refresh_scheme_tabs()

    def _sync_primary_slot_target_to_config(self, win: WindowInfo | None) -> None:
        if self._active_slot_idx != 0:
            return
        self.settings_panel.sync_bound_target_silently(win)
        self.config = self.settings_panel.config
        self._last_settings_target = (
            self.config.default_target.model_copy(deep=True)
            if self.config.default_target is not None
            else None
        )

    def _on_scheme_window_activated(self, index: int) -> None:
        if self._syncing_scheme_ui:
            return
        data = self.scheme_window_combo.itemData(index)
        slot = self._active_slot
        if isinstance(data, WindowInfo):
            slot.workflow.default_target = build_remembered_target(data)
            slot.target_display = format_window_info(data)
            self._sync_primary_slot_target_to_config(data)
            self.log(f"{self._slot_log_prefix(slot)}已绑定目标窗口：{slot.target_display}")
        elif isinstance(data, WindowTarget):
            slot.workflow.default_target = data.model_copy(deep=True)
        else:
            slot.workflow.default_target = None
            slot.target_display = ""
            self._sync_primary_slot_target_to_config(None)
            self.log(f"{self._slot_log_prefix(slot)}已清除目标窗口（切换为全局模式）")
        self._refresh_scheme_window_combo()
        self._refresh_scheme_tabs()

    def _on_clear_scheme_window(self) -> None:
        slot = self._active_slot
        slot.workflow.default_target = None
        slot.target_display = ""
        self._sync_primary_slot_target_to_config(None)
        self._refresh_scheme_window_combo()
        self._refresh_scheme_tabs()
        self.log(f"{self._slot_log_prefix(slot)}已清除目标窗口")

    def _on_scheme_enabled_changed(self, checked: bool) -> None:
        if self._syncing_scheme_ui:
            return
        self._active_slot.enabled = bool(checked)
        self._refresh_scheme_tabs()

    def _on_scheme_hotkey_changed(self, text: str) -> None:
        if self._syncing_scheme_ui:
            return
        spec = text.strip()
        slot = self._active_slot
        if not spec:
            if slot.hotkey != "":
                slot.hotkey = ""
                self._refresh_scheme_tabs()
                self._refresh_run_buttons()
                self._register_global_hotkeys()
                self.log(f"{self._slot_log_prefix(slot)}独立快捷键已清空（跟随全局热键）")
            return
        try:
            parse_hotkey_spec(spec)
        except Exception:
            return
        if slot.hotkey != spec:
            slot.hotkey = spec
            self._refresh_scheme_tabs()
            self._refresh_run_buttons()
            self._register_global_hotkeys()
            self.log(f"{self._slot_log_prefix(slot)}已设置独立快捷键：{_format_hotkey_label(spec)}")

    # -------------------- Global Hotkeys & Config Sync --------------------

    def _hotkey_specs_signature(self, config: AppConfig) -> tuple[object, ...]:
        fs = config.failsafe_config
        slot_specs = tuple((s.slot_id, s.hotkey.strip()) for s in self._slots if s.hotkey.strip())
        return (
            fs.run_toggle_hotkey.strip(),
            fs.emergency_hotkey.strip(),
            fs.record_toggle_hotkey.strip(),
            slot_specs,
        )

    def _register_global_hotkeys(self) -> None:
        self.hotkey_manager.stop()
        self.hotkey_manager.clear()

        fs = self.config.failsafe_config
        run_spec = fs.run_toggle_hotkey.strip()
        emerg_spec = fs.emergency_hotkey.strip()
        rec_spec = fs.record_toggle_hotkey.strip()
        self._registered_hotkeys = self._hotkey_specs_signature(self.config)

        seen_bindings: set[tuple[int, int]] = set()
        entries: list[tuple[str, str, object]] = []

        # Per-scheme dedicated hotkeys take highest priority
        for slot in self._slots:
            spec = slot.hotkey.strip()
            if spec:
                sid = slot.slot_id
                entries.append(
                    (f"slot_toggle:{sid}", spec, lambda s=sid: self._hotkey_slot_toggle_sig.emit(s))
                )

        entries.extend(
            [
                ("run_toggle", run_spec, self._hotkey_run_toggle_sig.emit),
                ("emergency_stop", emerg_spec, self._hotkey_emergency_sig.emit),
                ("record_toggle", rec_spec, self._hotkey_record_toggle_sig.emit),
            ]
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
            self.hotkey_manager.register(name, spec, callback)  # type: ignore[arg-type]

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
        target_changed = _target_dump(config.default_target) != _target_dump(
            self._last_settings_target
        )
        mode_changed = config.default_mode != self._last_settings_mode

        for slot in self._slots:
            slot.workflow.delay_policy = config.delay_policy
            slot.workflow.failsafe_config = config.failsafe_config

        if mode_changed:
            self._last_settings_mode = config.default_mode
            self._active_slot.workflow.default_backend = config.default_mode

        if target_changed:
            self._last_settings_target = (
                config.default_target.model_copy(deep=True)
                if config.default_target is not None
                else None
            )
            self._active_slot.workflow.default_target = (
                config.default_target.model_copy(deep=True)
                if config.default_target is not None
                else None
            )
            self._active_slot.target_display = (
                self.settings_panel.selected_window_display()
                if config.default_target is not None
                else ""
            )

        self._refresh_scheme_window_combo()
        self._refresh_scheme_tabs()
        self._refresh_run_buttons()

        new_hotkeys = self._hotkey_specs_signature(config)
        if self._registered_hotkeys is not None and new_hotkeys != self._registered_hotkeys:
            self._register_global_hotkeys()
            run_lbl = _format_hotkey_label(config.failsafe_config.run_toggle_hotkey) or "未设置"
            self.log(f"已更新全局快捷键：启动/停止={run_lbl}")

    def _on_dry_run_toggled(self, checked: bool) -> None:
        self.dry_run = checked
        self.log(f"已切换演练模式：{'开启 (Dry-Run)' if checked else '关闭 (真实输入)'}")

    def _on_wf_name_changed(self, text: str) -> None:
        if self._syncing_scheme_ui:
            return
        self.workflow.name = text.strip() or "Untitled Workflow"
        self._refresh_scheme_tabs()

    def _on_wf_loop_count_changed(self, value: int) -> None:
        if self._syncing_scheme_ui:
            return
        self.workflow.loop_count = int(value)

    def _on_wf_loop_gap_changed(self, value: int) -> None:
        if self._syncing_scheme_ui:
            return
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
        self._active_slot.selected_row = row
        step = self.workflow.steps[row] if 0 <= row < len(self.workflow.steps) else None
        self.property_panel.load_step(row, step)

    def _on_step_enabled_changed(self, row: int, enabled: bool) -> None:
        self.property_panel.sync_enabled_state(row, enabled)

    def _on_step_updated(self, row: int, updated_step: Step) -> None:
        if 0 <= row < len(self.workflow.steps):
            self.workflow.steps[row] = updated_step
            self.step_editor.update_step_label(row)

    # -------------------- Workflow File Ops --------------------

    def _on_new_workflow(self) -> None:
        cur_target = self._active_slot.workflow.default_target
        cur_display = self._active_slot.target_display
        self.workflow = Workflow(
            name=f"新建自动化流程 {self._active_slot_idx + 1}"
            if len(self._slots) > 1
            else "新建自动化流程",
            default_backend=self.config.default_mode,
            default_target=cur_target.model_copy(deep=True) if cur_target else None,
            delay_policy=self.config.delay_policy,
            failsafe_config=self.config.failsafe_config,
        )
        self._active_slot.target_display = cur_display
        self._current_file = None
        self._sync_active_slot_to_ui()
        self._refresh_scheme_tabs()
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

        cur_target = (
            self._active_slot.workflow.default_target
            if len(self._slots) > 1
            else (self._active_slot.workflow.default_target or self.config.default_target)
        )
        self.workflow = Workflow(
            name=name,
            default_backend=mode,
            default_target=cur_target.model_copy(deep=True) if cur_target else None,
            delay_policy=self.config.delay_policy,
            failsafe_config=self.config.failsafe_config,
            loop_count=loop_count,
            loop_gap_ms=loop_gap_ms,
            steps=steps,
        )
        self._current_file = None
        self._sync_active_slot_to_ui()
        self._refresh_scheme_tabs()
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
            loaded = load_workflow(path)
            slot = self._active_slot
            # Preserve live window already bound to this slot in current session
            if slot.target_display and slot.workflow.default_target is not None:
                loaded.default_target = slot.workflow.default_target.model_copy(deep=True)
            else:
                slot.target_display = ""
                if (
                    loaded.default_target is not None
                    and not loaded.default_target.is_empty()
                    and self._available_windows
                ):
                    matched, rebound = match_window_target(
                        loaded.default_target, self._available_windows
                    )
                    if matched is not None:
                        loaded.default_target = build_remembered_target(matched)
                        slot.target_display = format_window_info(matched)
                        if rebound:
                            self.log(
                                f"{self._slot_log_prefix(slot)}已按窗口名称自动重绑：{slot.target_display}"
                            )
            slot.workflow = loaded
            slot.file_path = Path(path)
            slot.selected_row = 0
            self._sync_active_slot_to_ui()
            self._refresh_scheme_tabs()
            self.log(
                f"{self._slot_log_prefix(slot)}已加载方案：{path}（共 {len(loaded.steps)} 步）"
            )
        except Exception as exc:
            QMessageBox.warning(self, "打开失败", str(exc))

    def _on_open_workflow_in_new_tab(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "打开方案到新标签页", "", "Workflow (*.json *.yaml *.yml)"
        )
        if not path:
            return
        try:
            loaded = load_workflow(path)
            slot = self.add_workflow_slot(workflow=loaded, file_path=Path(path), switch=True)
            prefix = self._slot_log_prefix(slot)
            self.log(f"{prefix}已在新标签页打开方案：{path}（共 {len(loaded.steps)} 步）")
        except Exception as exc:
            QMessageBox.warning(self, "打开失败", str(exc))

    @staticmethod
    def _safe_filename(name: str) -> str:
        cleaned = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in name.strip())
        return cleaned.strip(" .") or "workflow"

    def _suggest_save_as_path(self) -> str:
        safe_name = self._safe_filename(self.workflow.name or "workflow")
        if self._current_file is not None:
            suffix = self._current_file.suffix or ".json"
            if safe_name and safe_name != self._current_file.stem:
                return str(self._current_file.with_name(f"{safe_name}{suffix}"))
            return str(self._current_file.with_name(f"{self._current_file.stem}_copy{suffix}"))
        return f"{safe_name}.json"

    def _on_save_workflow(self) -> None:
        path = str(self._current_file) if self._current_file else ""
        if not path:
            self._on_save_workflow_as(dialog_title="保存编排方案", is_save_as=False)
            return
        saved = save_workflow(self.workflow, path)
        self._current_file = saved
        self.log(f"{self._slot_log_prefix(self._active_slot)}已保存方案：{saved}")

    def _on_save_workflow_as(
        self,
        _checked: bool = False,
        *,
        dialog_title: str = "另存为编排方案",
        is_save_as: bool = True,
    ) -> None:
        suggested = self._suggest_save_as_path()
        path, _ = QFileDialog.getSaveFileName(
            self, dialog_title, suggested, "JSON (*.json);;YAML (*.yaml)"
        )
        if not path:
            return
        saved = save_workflow(self.workflow, path)
        self._current_file = saved
        verb = "已另存为方案" if is_save_as else "已保存方案"
        self.log(f"{self._slot_log_prefix(self._active_slot)}{verb}：{saved}")

    # -------------------- Execution (Single & Multi-Scheme Parallel) --------------------

    def _running_slots(self) -> list[WorkflowSlot]:
        return [s for s in self._slots if s.is_running()]

    def _toggle_workflow_via_hotkey(self) -> None:
        if len(self._slots) <= 1:
            if self._active_slot.is_running():
                self.stop_slot(self._active_slot)
                return
            if self._rec_session is not None and self._rec_session.is_recording:
                self.log("正在录制脚本，已忽略全局启动快捷键")
                return
            self.start_slot(self._active_slot)
            return

        if self._running_slots():
            self.stop_all_workflows()
            return
        if self._rec_session is not None and self._rec_session.is_recording:
            self.log("正在录制脚本，已忽略全局启动快捷键")
            return
        self.start_all_workflows()

    def _toggle_slot_via_hotkey(self, slot_id: str) -> None:
        slot = self._find_slot_by_id(slot_id)
        if slot is None:
            return
        if slot.is_running():
            self.stop_slot(slot)
            return
        if self._rec_session is not None and self._rec_session.is_recording:
            self.log("正在录制脚本，已忽略方案启动快捷键")
            return
        self.start_slot(slot)

    def toggle_workflow(self) -> None:
        if self._active_slot.is_running():
            self.stop_slot(self._active_slot)
        else:
            self.start_slot(self._active_slot)

    def toggle_all_workflows(self) -> None:
        if self._running_slots():
            self.stop_all_workflows()
        else:
            self.start_all_workflows()

    def start_workflow(self, *, single_step: Step | None = None) -> None:
        self.start_slot(self._active_slot, single_step=single_step)

    def start_slot(self, slot: WorkflowSlot, *, single_step: Step | None = None) -> bool:
        if slot.is_running():
            self.log(f"{self._slot_log_prefix(slot)}已有流程正在执行，请先停止。")
            return False

        slot.running = True
        slot.stopping = False
        fallback_target = (
            slot.workflow.default_target
            if len(self._slots) > 1
            else (slot.workflow.default_target or self.config.default_target)
        )

        worker = WorkflowRunWorker(
            slot.workflow.model_copy(deep=True),
            dry_run=self.dry_run,
            fallback_target=fallback_target,
            single_step=single_step,
            parent=self,
        )
        slot.worker = worker
        sid = slot.slot_id
        worker.event_emitted.connect(lambda ev, s=sid: self._on_slot_engine_event(s, ev))
        worker.finished_result.connect(
            lambda res, s=sid, w=worker: self._on_slot_run_finished(s, w, res)
        )
        worker.failed_error.connect(
            lambda err, s=sid, w=worker: self._on_slot_run_failed(s, w, err)
        )
        worker.finished.connect(lambda s=sid, w=worker: self._on_slot_worker_finished(s, w))

        self._refresh_scheme_tabs()
        self._refresh_run_buttons()
        worker.start()
        return True

    def start_all_workflows(self) -> int:
        candidates = [
            s for s in self._slots if s.enabled and not s.is_running() and len(s.workflow.steps) > 0
        ]
        if not candidates:
            if not self._running_slots():
                self.log(
                    "没有可批量启动的方案（请确认方案已勾选「参与批量运行」且至少有 1 个步骤）。"
                )
            return 0
        started = 0
        for slot in candidates:
            if self.start_slot(slot):
                started += 1
        if started > 1:
            self.log(f"已同时并行启动 {started} 套方案")
        return started

    def _on_run_single_step(self, row: int) -> None:
        if 0 <= row < len(self.workflow.steps):
            self.start_slot(self._active_slot, single_step=self.workflow.steps[row])

    def stop_workflow(self) -> None:
        self.stop_slot(self._active_slot)

    def stop_slot(self, slot: WorkflowSlot) -> None:
        if slot.is_running():
            if slot.stopping:
                return
            slot.stopping = True
            self._refresh_run_buttons()
            assert slot.worker is not None
            slot.worker.stop_execution("用户触发停止/急停")
            self.log(f"{self._slot_log_prefix(slot)}已发送急停信号并清理已按下按键")

    def stop_all_workflows(self) -> None:
        running = self._running_slots()
        for slot in running:
            self.stop_slot(slot)

    def _on_slot_engine_event(self, slot_id: str, ev: EngineEvent) -> None:
        slot = self._find_slot_by_id(slot_id)
        prefix = self._slot_log_prefix(slot) if slot is not None else ""
        self.log(f"{prefix}[{ev.kind}] {ev.message}")

    def _on_slot_run_finished(
        self, slot_id: str, worker: WorkflowRunWorker, res: ExecutionResult
    ) -> None:
        slot = self._find_slot_by_id(slot_id)
        prefix = ""
        if slot is not None:
            prefix = self._slot_log_prefix(slot)
            if slot.worker is worker:
                slot.running = False
                slot.stopping = False
        self._refresh_scheme_tabs()
        self._refresh_run_buttons()
        self.log(
            f"{prefix}执行完成：status={res.status}, rounds={res.rounds_completed}, "
            f"steps={res.steps_executed}, skipped={res.steps_skipped}, "
            f"elapsed={res.elapsed_ms:.1f}ms"
        )

    def _on_slot_run_failed(self, slot_id: str, worker: WorkflowRunWorker, err: str) -> None:
        slot = self._find_slot_by_id(slot_id)
        prefix = ""
        if slot is not None:
            prefix = self._slot_log_prefix(slot)
            if slot.worker is worker:
                slot.running = False
                slot.stopping = False
        self._refresh_scheme_tabs()
        self._refresh_run_buttons()
        self.log(f"{prefix}执行中止/失败：{err}")

    def _on_slot_worker_finished(self, slot_id: str, worker: WorkflowRunWorker) -> None:
        slot = self._find_slot_by_id(slot_id)
        if slot is not None and slot.worker is worker:
            slot.running = False
            slot.stopping = False
            self._refresh_scheme_tabs()
            self._refresh_run_buttons()

    @staticmethod
    def _repolish_button(btn: QPushButton) -> None:
        style = btn.style()
        if style is not None:
            style.unpolish(btn)
            style.polish(btn)
        btn.update()

    def _refresh_run_buttons(self) -> None:
        multi = len(self._slots) > 1
        slot = self._active_slot
        active_running = slot.is_running()
        active_stopping = slot.stopping and active_running

        global_hk = _format_hotkey_label(self.config.failsafe_config.run_toggle_hotkey)
        slot_hk = _format_hotkey_label(slot.hotkey)

        if multi:
            btn_hk = slot_hk
            start_lbl = "▶ 运行当前"
            stop_lbl = "■ 停止当前"
        else:
            btn_hk = slot_hk or global_hk
            start_lbl = "▶ 运行流程"
            stop_lbl = "■ 停止流程"

        suffix = f" ({btn_hk})" if btn_hk else ""
        if active_stopping:
            self.run_btn.setText("■ 正在停止...")
            self.run_btn.setProperty("role", "danger")
            self.run_btn.setEnabled(False)
        elif active_running:
            self.run_btn.setText(f"{stop_lbl}{suffix}")
            self.run_btn.setProperty("role", "danger")
            self.run_btn.setEnabled(True)
        else:
            self.run_btn.setText(f"{start_lbl}{suffix}")
            self.run_btn.setProperty("role", "success")
            self.run_btn.setEnabled(True)

        self.run_btn.setToolTip(
            f"点击或按全局快捷键 {btn_hk} 启动/停止流程（可在「设置与目标窗口」或方案栏修改）"
            if btn_hk
            else "点击启动/停止当前方案（可为本方案设置独立快捷键，或用全部运行按钮）"
        )
        self._repolish_button(self.run_btn)

        # Multi-scheme batch control button
        self.run_all_action.setVisible(multi)
        running_slots = self._running_slots()
        running_count = len(running_slots)
        if multi:
            g_suffix = f" ({global_hk})" if global_hk else ""
            if running_count > 0:
                all_stopping = all(s.stopping for s in running_slots)
                if all_stopping:
                    self.run_all_btn.setText("■ 正在停止...")
                    self.run_all_btn.setEnabled(False)
                else:
                    self.run_all_btn.setText(f"■ 全部停止 ({running_count}){g_suffix}")
                    self.run_all_btn.setEnabled(True)
                self.run_all_btn.setProperty("role", "danger")
                self.run_all_btn.setToolTip("立即停止所有正在运行的方案")
            else:
                self.run_all_btn.setText(f"▶▶ 全部运行{g_suffix}")
                self.run_all_btn.setProperty("role", "primary")
                self.run_all_btn.setEnabled(True)
                self.run_all_btn.setToolTip(
                    "并行启动所有已勾选「参与批量运行」且包含步骤的方案（各绑定自己的窗口）"
                )
            self._repolish_button(self.run_all_btn)

        if running_count > 0:
            self.running_status_lbl.setText(f"运行中：{running_count} / {len(self._slots)} 方案")
            self.running_status_lbl.setStyleSheet("color: #107c10; font-weight: 600;")
        else:
            self.running_status_lbl.setText("")
            self.running_status_lbl.setStyleSheet("")

    def _set_run_button_state(self, *, running: bool, stopping: bool = False) -> None:
        _ = (running, stopping)
        self._refresh_run_buttons()

    def _reset_run_buttons(self) -> None:
        self._active_slot.stopping = False
        self._refresh_run_buttons()

    # -------------------- Recording & Window Picker --------------------

    def _toggle_recording_via_hotkey(self) -> None:
        if self._rec_session is not None and self._rec_session.is_recording:
            self.stop_recording()
        else:
            self.start_recording_dialog()

    def start_recording_dialog(self) -> None:
        rec_target = self._active_slot.workflow.default_target or self.config.default_target
        dlg = RecordingOptionsDialog(
            self.config.recording_options,
            default_target=rec_target,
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
            prefix = self._slot_log_prefix(self._active_slot)
            self.log(f"{prefix}已插入录制步骤：{len(preview.workflow.steps)} 步")

    def open_window_picker(self) -> None:
        dlg = WindowPickerDialog(self.probe_backend, parent=self)
        dlg.coord_picked.connect(self._on_coord_picked)
        dlg.exec()

    def _on_coord_picked(self, x: int, y: int, space: CoordSpace) -> None:
        self.property_panel.set_picked_point(x, y, space=space)
        self.log(f"准星已回填坐标：({x}, {y}) [{space.value}]")

    def closeEvent(self, event) -> None:
        self.stop_all_workflows()
        for slot in self._slots:
            if slot.worker is not None and slot.worker.isRunning():
                slot.worker.wait(1000)
        self.scheduler.stop()
        self.hotkey_manager.stop()
        if self._mini_rec_bar is not None:
            self._mini_rec_bar.close()
        super().closeEvent(event)
