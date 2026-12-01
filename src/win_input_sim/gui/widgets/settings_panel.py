from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from win_input_sim.backends.base import InputBackend
from win_input_sim.backends.win32.uac import get_admin_status, relaunch_as_admin
from win_input_sim.core.config import AppConfig, save_app_config
from win_input_sim.core.models import (
    DelayPolicy,
    FailsafeConfig,
    InputMode,
    WindowInfo,
    WindowTarget,
)


def _clean_title(title: str) -> str:
    return title.replace("\r", " ").replace("\n", " ").strip()


def _format_window_label(win: WindowInfo) -> str:
    return _clean_title(win.title) or win.process_name


class SettingsPanel(QWidget):
    """Beginner-friendly settings panel with read-only window/PID search and auto-save."""

    config_changed = Signal(object)  # AppConfig
    status_message = Signal(str)

    def __init__(
        self,
        backend: InputBackend,
        config: AppConfig,
        *,
        config_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.backend = backend
        self.config = config
        self.config_path = config_path
        self._windows: list[WindowInfo] = []
        self._bound_target: WindowTarget | None = config.default_target
        self._recorded_pid_label: str = ""
        self._loading = False
        self._build_ui()
        self._load_config_into_widgets()
        self.refresh_windows()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # ---- 1. Admin Status Card ----
        admin_card = QFrame()
        admin_card.setProperty("card", "true")
        admin_layout = QHBoxLayout(admin_card)
        admin_layout.setContentsMargins(14, 10, 14, 10)

        status = get_admin_status()
        if status.is_admin:
            badge_text = "✓ 当前已以【超级管理员身份】运行"
            badge_style = "color: #107C10; font-weight: 700;"
        elif status.platform == "win32":
            badge_text = "⚠ 当前为普通用户权限（若需向管理员窗口发送输入，可一键提权重启）"
            badge_style = "color: #9A6700; font-weight: 600;"
        else:
            badge_text = f"ℹ 当前平台为 {status.platform}（演练预览模式 Dry-Run）"
            badge_style = "color: #0078D4; font-weight: 600;"

        self.admin_status_lbl = QLabel(badge_text)
        self.admin_status_lbl.setStyleSheet(badge_style)
        self.admin_status_lbl.setWordWrap(True)
        admin_layout.addWidget(self.admin_status_lbl, 1)

        self.prompt_admin_chk = QCheckBox("启动时提示管理员重启")
        self.prompt_admin_chk.toggled.connect(self._on_auto_save)
        admin_layout.addWidget(self.prompt_admin_chk)

        self.relaunch_admin_btn = QPushButton("以管理员身份重启")
        self.relaunch_admin_btn.setProperty("role", "primary")
        self.relaunch_admin_btn.setEnabled(status.can_elevate)
        self.relaunch_admin_btn.clicked.connect(self._on_relaunch_admin)
        admin_layout.addWidget(self.relaunch_admin_btn)
        root.addWidget(admin_card)

        # ---- 2. Visible Window Search & PID Record Card (read-only EnumWindows, zero probing) ----
        proc_group = QGroupBox(
            "1. 窗口搜索与 PID 记录（仅只读刷新可见窗口名与 PID，不做探测、高亮或绑定）"
        )
        proc_layout = QVBoxLayout(proc_group)
        proc_layout.setSpacing(8)

        # Current recorded PID summary banner + manual PID input
        self.bound_banner = QFrame()
        self.bound_banner.setProperty("card", "banner_neutral")
        banner_row = QHBoxLayout(self.bound_banner)
        self.bound_summary_lbl = QLabel("当前 PID：未记录（全局模式）")
        self.bound_summary_lbl.setWordWrap(True)
        banner_row.addWidget(self.bound_summary_lbl, 1)

        banner_row.addWidget(QLabel("PID:"))
        self.pid_spin = QSpinBox()
        self.pid_spin.setRange(0, 9_999_999)
        self.pid_spin.setSpecialValueText("未记录")
        self.pid_spin.setMinimumWidth(110)
        banner_row.addWidget(self.pid_spin)

        self.record_pid_btn = QPushButton("记录 PID")
        self.record_pid_btn.setProperty("role", "primary")
        self.record_pid_btn.clicked.connect(self._on_apply_manual_pid)
        banner_row.addWidget(self.record_pid_btn)

        self.clear_bind_btn = QPushButton("清除 PID")
        self.clear_bind_btn.clicked.connect(self._on_clear_pid)
        banner_row.addWidget(self.clear_bind_btn)
        proc_layout.addWidget(self.bound_banner)

        # Search + Refresh toolbar
        toolbar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "搜索窗口名 / PID / HWND（支持空格多关键词，如：记事本、微信、1234）..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_window_filter)
        toolbar.addWidget(self.search_edit, 1)

        self.match_count_lbl = QLabel("0 个窗口")
        self.match_count_lbl.setProperty("role", "muted")
        toolbar.addWidget(self.match_count_lbl)

        self.refresh_btn = QPushButton("↻ 刷新窗口列表")
        self.refresh_btn.clicked.connect(self.refresh_windows)
        toolbar.addWidget(self.refresh_btn)
        proc_layout.addLayout(toolbar)

        # Visible titled windows table (Window Title + PID + HWND, click-style)
        self.process_table = QTableWidget(0, 3)
        self.window_table = self.process_table
        self.process_table.setHorizontalHeaderLabels(["窗口名", "PID", "HWND"])
        self.process_table.setAlternatingRowColors(True)
        self.process_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.process_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.process_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.process_table.verticalHeader().setVisible(False)
        self.process_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.process_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.process_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.process_table.cellClicked.connect(self._on_table_row_selected)
        self.process_table.cellDoubleClicked.connect(self._on_table_row_selected)
        self.process_table.setMinimumHeight(210)
        proc_layout.addWidget(self.process_table)

        root.addWidget(proc_group)

        # ---- 3. Input Mode & Timing Presets Card ----
        mode_group = QGroupBox("2. 默认模拟方式与节奏设置（修改后自动生效）")
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setSpacing(8)

        self.mode_btn_group = QButtonGroup(self)
        self.radio_system = QRadioButton(
            "系统真实模拟模式（移动真实鼠标并发送标准系统键鼠输入，不操作目标进程）"
        )
        self.radio_message = QRadioButton(
            "后台窗口消息模式（按已记录的 PID 查找窗口并发送标准窗口消息）"
        )
        self.radio_dry = QRadioButton("演练预览模式（Dry-Run，不产生真实点击，仅记录日志）")
        self.mode_btn_group.addButton(self.radio_system)
        self.mode_btn_group.addButton(self.radio_message)
        self.mode_btn_group.addButton(self.radio_dry)
        for rb in (self.radio_system, self.radio_message, self.radio_dry):
            rb.toggled.connect(self._on_auto_save)
            mode_layout.addWidget(rb)

        timing_form = QFormLayout()
        speed_row = QHBoxLayout()
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.1, 10.0)
        self.speed_spin.setSingleStep(0.1)
        self.speed_spin.setDecimals(2)
        self.speed_spin.setSuffix(" x")
        self.speed_spin.valueChanged.connect(self._on_auto_save)
        speed_row.addWidget(self.speed_spin)

        for preset_val, preset_lbl in ((0.5, "0.5x 慢速"), (1.0, "1.0x 原速"), (2.0, "2.0x 快速")):
            pbtn = QPushButton(preset_lbl)
            pbtn.clicked.connect(lambda _=False, v=preset_val: self.speed_spin.setValue(v))
            speed_row.addWidget(pbtn)
        speed_row.addStretch(1)
        timing_form.addRow("全局播放倍速:", speed_row)

        gap_row = QHBoxLayout()
        self.step_gap_spin = QSpinBox()
        self.step_gap_spin.setRange(0, 60000)
        self.step_gap_spin.setSuffix(" ms")
        self.step_gap_spin.valueChanged.connect(self._on_auto_save)
        gap_row.addWidget(QLabel("每步默认停顿:"))
        gap_row.addWidget(self.step_gap_spin)

        self.step_jitter_spin = QSpinBox()
        self.step_jitter_spin.setRange(0, 30000)
        self.step_jitter_spin.setSuffix(" ms")
        self.step_jitter_spin.valueChanged.connect(self._on_auto_save)
        gap_row.addWidget(QLabel("随机抖动 ±:"))
        gap_row.addWidget(self.step_jitter_spin)

        self.high_precision_chk = QCheckBox("启用高精度定时（Windows 1ms 时钟）")
        self.high_precision_chk.toggled.connect(self._on_auto_save)
        gap_row.addWidget(self.high_precision_chk)
        gap_row.addStretch(1)
        timing_form.addRow("步骤间隔与精度:", gap_row)
        mode_layout.addLayout(timing_form)
        root.addWidget(mode_group)

        # ---- 4. Hotkeys & Safety Card ----
        safety_group = QGroupBox("3. 急停快捷键与安全保护")
        sform = QFormLayout(safety_group)

        hk_row = QHBoxLayout()
        self.emergency_hk_combo = self._make_hotkey_combo(
            ["ctrl+alt+f12", "f10", "f12", "ctrl+shift+f12", "ctrl+alt+end"]
        )
        self.rec_toggle_hk_combo = self._make_hotkey_combo(["ctrl+alt+r", "f9", "ctrl+shift+r"])
        self.rec_pause_hk_combo = self._make_hotkey_combo(["ctrl+alt+p", "f8", "ctrl+shift+p"])
        hk_row.addWidget(QLabel("紧急停止:"))
        hk_row.addWidget(self.emergency_hk_combo)
        hk_row.addWidget(QLabel("开始/停止录制:"))
        hk_row.addWidget(self.rec_toggle_hk_combo)
        hk_row.addWidget(QLabel("暂停/继续录制:"))
        hk_row.addWidget(self.rec_pause_hk_combo)
        sform.addRow("全局热键:", hk_row)

        self.corner_failsafe_chk = QCheckBox(
            "启用鼠标急停角（将鼠标快速甩到屏幕左上角即立刻中断所有操作并释放按键）"
        )
        self.corner_failsafe_chk.toggled.connect(self._on_auto_save)
        sform.addRow("急停角保护:", self.corner_failsafe_chk)
        root.addWidget(safety_group)

        # ---- Footer ----
        footer = QHBoxLayout()
        self.save_hint_lbl = QLabel("✓ 所有修改均会自动保存至本地配置")
        self.save_hint_lbl.setProperty("role", "muted")
        footer.addWidget(self.save_hint_lbl)
        footer.addStretch(1)

        reset_btn = QPushButton("恢复默认设置")
        reset_btn.clicked.connect(self._on_reset_defaults)
        footer.addWidget(reset_btn)
        root.addLayout(footer)
        root.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _make_hotkey_combo(self, presets: list[str]) -> QComboBox:
        cb = QComboBox()
        cb.setEditable(True)
        for item in presets:
            cb.addItem(item)
        cb.currentTextChanged.connect(self._on_auto_save)
        return cb

    def _load_config_into_widgets(self) -> None:
        self._loading = True
        try:
            self.prompt_admin_chk.setChecked(self.config.prompt_admin_on_startup)
            if self.config.default_mode == InputMode.WINDOW_MESSAGE:
                self.radio_message.setChecked(True)
            elif self.config.default_mode == InputMode.DRY_RUN:
                self.radio_dry.setChecked(True)
            else:
                self.radio_system.setChecked(True)

            pid_val = (
                self._bound_target.pid
                if (self._bound_target is not None and self._bound_target.pid is not None)
                else 0
            )
            self.pid_spin.setValue(pid_val)

            self.speed_spin.setValue(self.config.delay_policy.speed_scale)
            self.step_gap_spin.setValue(self.config.delay_policy.step_gap_ms)
            self.step_jitter_spin.setValue(self.config.delay_policy.step_gap_jitter_ms)
            self.high_precision_chk.setChecked(self.config.delay_policy.high_precision)
            self.emergency_hk_combo.setCurrentText(self.config.failsafe_config.emergency_hotkey)
            self.rec_toggle_hk_combo.setCurrentText(
                self.config.failsafe_config.record_toggle_hotkey
            )
            self.rec_pause_hk_combo.setCurrentText(self.config.failsafe_config.record_pause_hotkey)
            self.corner_failsafe_chk.setChecked(self.config.failsafe_config.corner_failsafe)
            self._update_pid_label()
        finally:
            self._loading = False

    def _update_pid_label(self) -> None:
        if self._bound_target is None or self._bound_target.pid is None:
            self.bound_banner.setProperty("card", "banner_neutral")
            self.bound_summary_lbl.setText(
                "<b>未记录 PID</b>　当前为全局模式，搜索窗口名并点击下方行或输入 PID 即可记录。"
            )
            self.clear_bind_btn.setEnabled(False)
        else:
            self.bound_banner.setProperty("card", "banner_ok")
            name_suffix = f"（{self._recorded_pid_label}）" if self._recorded_pid_label else ""
            self.bound_summary_lbl.setText(
                f"<b>✓ 已记录 PID：</b>{self._bound_target.pid}{name_suffix}"
            )
            self.clear_bind_btn.setEnabled(True)
        self.bound_banner.style().unpolish(self.bound_banner)
        self.bound_banner.style().polish(self.bound_banner)

    def refresh_windows(self) -> None:
        """Refresh visible titled windows (read-only EnumWindows, like click project)."""
        try:
            windows = self.backend.list_windows(include_invisible=False)
            if not self.backend.capabilities.is_dry_run:
                own_pid = os.getpid()
                windows = [w for w in windows if w.pid != own_pid]
            windows.sort(key=lambda w: (_clean_title(w.title).casefold(), w.pid, w.hwnd))
            self._windows = windows

            if self._bound_target is not None and self._bound_target.pid is not None:
                matched = next(
                    (w for w in self._windows if w.pid == self._bound_target.pid),
                    None,
                )
                self._recorded_pid_label = _format_window_label(matched) if matched else ""
                self._update_pid_label()

            self._apply_window_filter()
            self.status_message.emit(f"已刷新窗口列表：共 {len(self._windows)} 个可见窗口")
        except Exception as exc:
            self.status_message.emit(f"刷新窗口列表失败：{exc}")

    # Backward-compatible alias
    refresh_processes = refresh_windows

    def _apply_window_filter(self) -> None:
        raw_kw = self.search_edit.text().strip()
        tokens = [tok.casefold() for tok in raw_kw.split() if tok]
        filtered: list[WindowInfo] = []
        for win in self._windows:
            title = _clean_title(win.title)
            if not tokens:
                filtered.append(win)
                continue
            haystack = (
                f"{title} {win.process_name} {win.pid} "
                f"0x{win.hwnd:x} 0x{win.hwnd:08x} {win.hwnd} {win.class_name}"
            ).casefold()
            if all(tok in haystack for tok in tokens):
                filtered.append(win)

        if tokens:
            self.match_count_lbl.setText(f"匹配 {len(filtered)} / {len(self._windows)}")
        else:
            self.match_count_lbl.setText(f"共 {len(self._windows)} 个窗口")

        self.process_table.setRowCount(len(filtered))
        for row, win in enumerate(filtered):
            title = _clean_title(win.title)
            title_item = QTableWidgetItem(title or "-")
            title_item.setData(Qt.ItemDataRole.UserRole, win)
            title_item.setToolTip(title)
            pid_item = QTableWidgetItem(str(win.pid))
            hwnd_item = QTableWidgetItem(f"0x{win.hwnd:08X}")
            self.process_table.setItem(row, 0, title_item)
            self.process_table.setItem(row, 1, pid_item)
            self.process_table.setItem(row, 2, hwnd_item)

    # Backward-compatible alias
    _apply_process_filter = _apply_window_filter

    def _on_table_row_selected(self, row: int, _col: int) -> None:
        item = self.process_table.item(row, 0)
        if item is None:
            return
        win = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(win, WindowInfo):
            self.record_pid(win.pid, _format_window_label(win), hwnd=win.hwnd)

    def _on_apply_manual_pid(self) -> None:
        pid = int(self.pid_spin.value())
        if pid <= 0:
            self._on_clear_pid()
            return
        matched = next((w for w in self._windows if w.pid == pid), None)
        self.record_pid(
            pid,
            _format_window_label(matched) if matched is not None else "",
            hwnd=matched.hwnd if matched is not None else None,
        )

    def record_pid(self, pid: int, name: str = "", *, hwnd: int | None = None) -> None:
        """Record target window PID (and optional HWND) without probing or opening processes."""
        if pid <= 0:
            self._on_clear_pid()
            return
        self._bound_target = WindowTarget(pid=int(pid), hwnd=hwnd)
        self._recorded_pid_label = name
        self.pid_spin.blockSignals(True)
        self.pid_spin.setValue(int(pid))
        self.pid_spin.blockSignals(False)
        self._update_pid_label()
        self.save_settings()
        suffix = f" ({name})" if name else ""
        self.status_message.emit(f"✓ 已记录 PID：{pid}{suffix}")

    def _on_clear_pid(self) -> None:
        self._bound_target = None
        self._recorded_pid_label = ""
        self.pid_spin.blockSignals(True)
        self.pid_spin.setValue(0)
        self.pid_spin.blockSignals(False)
        self._update_pid_label()
        self.save_settings()
        self.status_message.emit("已清除记录的 PID（切换回全局模式）")

    def _on_relaunch_admin(self) -> None:
        if relaunch_as_admin():
            self.status_message.emit("正在请求 UAC 管理员提权重启...")
            window = self.window()
            if window is not None:
                window.close()
        else:
            QMessageBox.warning(
                self, "提权失败", "无法发起管理员提权重启（可能取消了 UAC 或当前非 Windows）。"
            )

    def _selected_mode(self) -> InputMode:
        if self.radio_message.isChecked():
            return InputMode.WINDOW_MESSAGE
        if self.radio_dry.isChecked():
            return InputMode.DRY_RUN
        return InputMode.SYSTEM_SEND_INPUT

    def _on_auto_save(self, *_args) -> None:
        if self._loading:
            return
        self.save_settings()

    def _on_reset_defaults(self) -> None:
        self._bound_target = None
        self._recorded_pid_label = ""
        self.config = AppConfig()
        self._load_config_into_widgets()
        self.save_settings()
        self.status_message.emit("已恢复默认设置")

    def build_config(self) -> AppConfig:
        return AppConfig(
            default_mode=self._selected_mode(),
            default_target=self._bound_target,
            auto_rebind_target=self.config.auto_rebind_target,
            prompt_admin_on_startup=self.prompt_admin_chk.isChecked(),
            log_level=self.config.log_level,
            delay_policy=DelayPolicy(
                speed_scale=round(self.speed_spin.value(), 2),
                step_gap_ms=self.step_gap_spin.value(),
                step_gap_jitter_ms=self.step_jitter_spin.value(),
                high_precision=self.high_precision_chk.isChecked(),
            ),
            failsafe_config=FailsafeConfig(
                emergency_hotkey=self.emergency_hk_combo.currentText().strip() or "ctrl+alt+f12",
                record_toggle_hotkey=(
                    self.rec_toggle_hk_combo.currentText().strip() or "ctrl+alt+r"
                ),
                record_pause_hotkey=self.rec_pause_hk_combo.currentText().strip() or "ctrl+alt+p",
                corner_failsafe=self.corner_failsafe_chk.isChecked(),
            ),
            recording_options=self.config.recording_options,
            recent_workflows=self.config.recent_workflows,
        )

    def save_settings(self) -> AppConfig:
        self.config = self.build_config()
        save_app_config(self.config, self.config_path)
        self.save_hint_lbl.setText("✓ 设置已自动保存")
        self.config_changed.emit(self.config)
        return self.config
