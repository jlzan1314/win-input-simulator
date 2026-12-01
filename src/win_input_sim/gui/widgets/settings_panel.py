from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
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


class SettingsPanel(QWidget):
    """User-friendly scrollable settings panel with double-click window binding & auto-save."""

    config_changed = Signal(object)  # AppConfig
    pick_window_requested = Signal()
    status_message = Signal(str)

    def __init__(
        self,
        backend: InputBackend,
        config: AppConfig,
        *,
        config_path: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.backend = backend
        self.config = config.model_copy(deep=True)
        self.config_path = config_path
        self._windows: list[WindowInfo] = []
        self._selected_window: WindowInfo | None = None
        self._bound_target: WindowTarget | None = (
            config.default_target.model_copy(deep=True) if config.default_target else None
        )
        self._loading = False

        self._build_ui()
        self._load_config_into_widgets()
        self.refresh_windows()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)
        scroll.setWidget(content)

        # ---- 1. Admin Privilege Banner ----
        status = get_admin_status()
        admin_card = QFrame()
        admin_card.setProperty("card", "banner_ok" if status.is_admin else "banner_warn")
        admin_layout = QHBoxLayout(admin_card)
        admin_layout.setSpacing(10)

        badge_text = "✓ 已以超级管理员运行" if status.is_admin else "⚠ 当前为普通权限"
        self.admin_status_lbl = QLabel(f"<b>{badge_text}</b>　{status.message}")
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

        # ---- 2. Target Window Selector Card ----
        win_group = QGroupBox("1. 选择要控制的目标窗口（双击列表任意一行即可绑定）")
        win_layout = QVBoxLayout(win_group)
        win_layout.setSpacing(8)

        # Current bound target summary banner
        self.bound_banner = QFrame()
        self.bound_banner.setProperty("card", "banner_neutral")
        banner_row = QHBoxLayout(self.bound_banner)
        self.bound_summary_lbl = QLabel("当前目标窗口：未绑定（全局屏幕模式）")
        self.bound_summary_lbl.setWordWrap(True)
        banner_row.addWidget(self.bound_summary_lbl, 1)

        self.highlight_btn = QPushButton("高亮闪烁确认")
        self.highlight_btn.setToolTip("在目标窗口外框闪烁红框，确认没有选错窗口")
        self.highlight_btn.clicked.connect(self._on_highlight_selected)
        banner_row.addWidget(self.highlight_btn)

        self.test_conn_btn = QPushButton("测试连通性")
        self.test_conn_btn.clicked.connect(self._on_test_connection)
        banner_row.addWidget(self.test_conn_btn)

        self.clear_bind_btn = QPushButton("取消绑定")
        self.clear_bind_btn.clicked.connect(self._on_clear_binding)
        banner_row.addWidget(self.clear_bind_btn)
        win_layout.addWidget(self.bound_banner)

        # Search + Refresh + Picker toolbar
        toolbar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "输入窗口标题或软件名快速筛选（如：记事本、chrome、game）..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_window_filter)
        toolbar.addWidget(self.search_edit, 1)

        self.refresh_btn = QPushButton("↻ 刷新列表")
        self.refresh_btn.clicked.connect(self.refresh_windows)
        toolbar.addWidget(self.refresh_btn)

        self.pick_btn = QPushButton("⌖ 准星直接点选")
        self.pick_btn.setProperty("role", "primary")
        self.pick_btn.clicked.connect(self.pick_window_requested.emit)
        toolbar.addWidget(self.pick_btn)
        win_layout.addLayout(toolbar)

        # Running windows table
        self.window_table = QTableWidget(0, 7)
        self.window_table.setHorizontalHeaderLabels(
            ["窗口标题", "程序名", "PID", "类名", "HWND", "客户区尺寸", "权限状态"]
        )
        self.window_table.setAlternatingRowColors(True)
        self.window_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.window_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.window_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.window_table.verticalHeader().setVisible(False)
        self.window_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.window_table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.window_table.cellDoubleClicked.connect(self._on_table_double_clicked)
        self.window_table.setMinimumHeight(200)
        win_layout.addWidget(self.window_table)

        # Bind action & simple options row
        bind_row = QHBoxLayout()
        self.bind_btn = QPushButton("✓ 绑定选中窗口")
        self.bind_btn.setProperty("role", "primary")
        self.bind_btn.clicked.connect(self._on_bind_selected)
        bind_row.addWidget(self.bind_btn)

        self.auto_rebind_chk = QCheckBox("软件重启后自动重绑（推荐）")
        self.auto_rebind_chk.setToolTip("按程序名+类名+标题匹配，目标窗口重启后无需重新选择")
        self.auto_rebind_chk.toggled.connect(self._on_auto_save)
        bind_row.addWidget(self.auto_rebind_chk)

        bind_row.addStretch(1)

        bind_row.addWidget(QLabel("子控件:"))
        self.child_combo = QComboBox()
        self.child_combo.setMinimumWidth(160)
        bind_row.addWidget(self.child_combo)

        self.include_invisible_chk = QCheckBox("显示隐藏窗口")
        self.include_invisible_chk.toggled.connect(self.refresh_windows)
        bind_row.addWidget(self.include_invisible_chk)
        win_layout.addLayout(bind_row)
        root.addWidget(win_group)

        # ---- 3. Input Mode & Timing Presets Card ----
        mode_group = QGroupBox("2. 默认模拟方式与节奏设置（修改后自动生效）")
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setSpacing(8)

        self.mode_btn_group = QButtonGroup(self)
        self.radio_message = QRadioButton(
            "后台窗口消息模式（推荐：直接向选中窗口发消息，不抢占你的鼠标）"
        )
        self.radio_system = QRadioButton(
            "系统真实模拟模式（移动真实鼠标光标并模拟系统输入，兼容所有游戏与现代应用）"
        )
        self.radio_dry = QRadioButton("演练预览模式（Dry-Run，不产生真实点击，仅记录日志）")
        self.mode_btn_group.addButton(self.radio_message)
        self.mode_btn_group.addButton(self.radio_system)
        self.mode_btn_group.addButton(self.radio_dry)
        for rb in (self.radio_message, self.radio_system, self.radio_dry):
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
        sform.addRow("急停保护:", self.corner_failsafe_chk)
        root.addWidget(safety_group)
        root.addStretch(1)

        # ---- Sticky Footer ----
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 4, 10, 8)
        self.save_hint_lbl = QLabel("✓ 所有设置更改会自动保存")
        footer.addWidget(self.save_hint_lbl)
        footer.addStretch(1)

        self.reset_btn = QPushButton("恢复默认设置")
        self.reset_btn.clicked.connect(self._on_reset_defaults)
        footer.addWidget(self.reset_btn)

        self.save_btn = QPushButton("立即保存")
        self.save_btn.setProperty("role", "primary")
        self.save_btn.clicked.connect(self.save_settings)
        footer.addWidget(self.save_btn)
        outer.addLayout(footer)

    def _make_hotkey_combo(self, presets: list[str]) -> QComboBox:
        cb = QComboBox()
        cb.setEditable(True)
        for p in presets:
            cb.addItem(p)
        cb.currentTextChanged.connect(self._on_auto_save)
        return cb

    def _load_config_into_widgets(self) -> None:
        self._loading = True
        try:
            self.prompt_admin_chk.setChecked(self.config.prompt_admin_on_startup)
            self.auto_rebind_chk.setChecked(self.config.auto_rebind_target)
            if self.config.default_mode == InputMode.WINDOW_MESSAGE:
                self.radio_message.setChecked(True)
            elif self.config.default_mode == InputMode.DRY_RUN:
                self.radio_dry.setChecked(True)
            else:
                self.radio_system.setChecked(True)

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
            self._update_bound_label()
        finally:
            self._loading = False

    def _update_bound_label(self) -> None:
        if self._bound_target is None or self._bound_target.is_empty():
            self.bound_banner.setProperty("card", "banner_neutral")
            self.bound_summary_lbl.setText(
                "<b>未绑定目标窗口</b>　当前为全局屏幕模式，可在下方列表双击任意窗口进行绑定。"
            )
            self.clear_bind_btn.setEnabled(False)
        else:
            self.bound_banner.setProperty("card", "banner_ok")
            self.bound_summary_lbl.setText(
                f"<b>✓ 已绑定默认目标窗口：</b>{self._bound_target.summary()}"
            )
            self.clear_bind_btn.setEnabled(True)
        # Re-polish QFrame so dynamic QSS card property takes effect immediately
        self.bound_banner.style().unpolish(self.bound_banner)
        self.bound_banner.style().polish(self.bound_banner)

    def refresh_windows(self) -> None:
        try:
            self._windows = self.backend.list_windows(
                include_invisible=self.include_invisible_chk.isChecked()
            )
            self._apply_window_filter()
            self.status_message.emit(f"已刷新窗口列表：共 {len(self._windows)} 个窗口")
        except Exception as exc:
            self.status_message.emit(f"刷新窗口列表失败：{exc}")

    def _apply_window_filter(self) -> None:
        kw = self.search_edit.text().strip().lower()
        filtered = [
            w
            for w in self._windows
            if not kw
            or kw in w.title.lower()
            or kw in w.process_name.lower()
            or kw in w.class_name.lower()
            or kw in hex(w.hwnd).lower()
        ]
        self.window_table.setRowCount(len(filtered))
        for row, w in enumerate(filtered):
            if w.uipi_blocked:
                uipi_txt = "⚠ 需管理员"
            elif w.is_elevated is True:
                uipi_txt = "管理员"
            elif w.is_elevated is False:
                uipi_txt = "✓ 正常"
            else:
                uipi_txt = "纯窗口消息"
            cells = [
                w.title or "(无标题)",
                w.process_name or "-",
                str(w.pid),
                w.class_name,
                hex(w.hwnd),
                f"{w.client_width}×{w.client_height}",
                uipi_txt,
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, w)
                if w.uipi_blocked:
                    item.setBackground(QColor("#fffbeb"))
                self.window_table.setItem(row, col, item)

    def _on_table_selection_changed(self) -> None:
        rows = self.window_table.selectionModel().selectedRows()
        if not rows:
            self._selected_window = None
            return
        item = self.window_table.item(rows[0].row(), 0)
        if item is None:
            return
        win = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(win, WindowInfo):
            self._selected_window = win
            self._populate_children(win.hwnd)

    def _on_table_double_clicked(self, row: int, _col: int) -> None:
        item = self.window_table.item(row, 0)
        if item is None:
            return
        win = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(win, WindowInfo):
            self._selected_window = win
            self._populate_children(win.hwnd)
            self._on_bind_selected()

    def _populate_children(self, parent_hwnd: int) -> None:
        self.child_combo.clear()
        self.child_combo.addItem("主窗口本身（默认）", None)
        try:
            for c in self.backend.list_child_windows(parent_hwnd):
                label = f"{c.class_name} ({hex(c.hwnd)})"
                if c.title:
                    label += f" - {c.title}"
                self.child_combo.addItem(label, c.class_name)
        except Exception:
            pass

    def select_window_info(self, win: WindowInfo) -> None:
        """Programmatically select and bind a window (called by picker or tests)."""
        self._selected_window = win
        self._populate_children(win.hwnd)
        self._on_bind_selected()

    def _on_bind_selected(self) -> None:
        if self._selected_window is None:
            QMessageBox.information(self, "提示", "请先在窗口列表中点击或双击选择一个目标窗口。")
            return
        win = self._selected_window
        child_cls = self.child_combo.currentData()
        keep_hwnd = not self.auto_rebind_chk.isChecked()
        target = WindowTarget(
            hwnd=win.hwnd if keep_hwnd else None,
            title_contains=win.title or None,
            class_name=win.class_name or None,
            process_name=win.process_name or None,
            child_path=[child_cls] if child_cls else [],
        )
        self._bound_target = target
        self._update_bound_label()
        self.save_settings()
        self.status_message.emit(f"✓ 已绑定默认目标窗口：{target.summary()}")

    def _on_clear_binding(self) -> None:
        self._bound_target = None
        self._update_bound_label()
        self.save_settings()
        self.status_message.emit("已取消默认目标窗口绑定")

    def _on_highlight_selected(self) -> None:
        info = self._selected_window
        if info is None and self._bound_target is not None:
            try:
                info = self.backend.resolve_window(self._bound_target)
            except Exception:
                info = None
        if info is None:
            QMessageBox.information(self, "提示", "请先在列表中选中或绑定一个窗口。")
            return
        # Refresh latest window rect using read-only user32 GetWindowRect (no GetWindowDC)
        try:
            info = self.backend.resolve_window(WindowTarget(hwnd=info.hwnd))
        except Exception:
            pass
        left, top, right, bottom = info.rect
        w = max(0, right - left)
        h = max(0, bottom - top)
        if w <= 0 or h <= 0:
            self.status_message.emit("目标窗口已最小化或无有效区域，无法显示红框提示")
            return
        self._show_overlay_highlight(left, top, w, h, duration_ms=700)
        self.status_message.emit(
            f"已叠加独立红框提示窗口 {hex(info.hwnd)} ({left}, {top}, {w}×{h})"
        )

    def _show_overlay_highlight(
        self, x: int, y: int, width: int, height: int, *, duration_ms: int = 700
    ) -> None:
        """Show a transient click-through Qt border owned by this app (never calls GetWindowDC)."""

        class _HighlightOverlay(QWidget):
            def paintEvent(self, _event) -> None:  # noqa: N802
                painter = QPainter(self)
                pen = QPen(QColor("#dc2626"), 4)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(2, 2, max(1, self.width() - 4), max(1, self.height() - 4))

        overlay = _HighlightOverlay()
        overlay.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        overlay.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        overlay.setGeometry(x, y, width, height)
        overlay.show()
        self._active_overlay = overlay
        QTimer.singleShot(duration_ms, overlay.close)

    def _on_test_connection(self) -> None:
        target = self._bound_target
        if target is None or target.is_empty():
            if self._selected_window is not None:
                target = self._selected_window.to_target(keep_hwnd=True)
            else:
                QMessageBox.information(self, "提示", "请先选中或绑定一个目标窗口。")
                return
        try:
            res = self.backend.test_window_connection(target)
            if res.get("ok"):
                msg = f"✓ 连通正常：HWND={hex(res['hwnd'])}，程序={res['process_name']}"
            else:
                msg = (
                    "⚠ 目标窗口被 UIPI 保护拦截（请点击顶部「以管理员身份重启」）："
                    f"HWND={hex(res['hwnd'])}"
                )
            self.status_message.emit(msg)
        except Exception as exc:
            self.status_message.emit(f"连通性测试失败：{exc}")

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
        self.config = AppConfig()
        self._load_config_into_widgets()
        self.save_settings()
        self.status_message.emit("已恢复默认设置")

    def build_config(self) -> AppConfig:
        return AppConfig(
            default_mode=self._selected_mode(),
            default_target=self._bound_target,
            auto_rebind_target=self.auto_rebind_chk.isChecked(),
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
