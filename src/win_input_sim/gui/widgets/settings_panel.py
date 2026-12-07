from __future__ import annotations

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
from win_input_sim.backends.win32.hotkey import parse_hotkey_spec
from win_input_sim.backends.win32.uac import get_admin_status, relaunch_as_admin
from win_input_sim.backends.win32.window import format_window_info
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


def build_remembered_target(win: WindowInfo) -> WindowTarget:
    """Build a WindowTarget that binds the current HWND and remembers the window title."""
    title = _clean_title(win.title) or None
    return WindowTarget(hwnd=int(win.hwnd), title_contains=title)


def match_window_target(
    target: WindowTarget | None,
    windows: list[WindowInfo],
    *,
    exclude_hwnds: set[int] | None = None,
) -> tuple[WindowInfo | None, bool]:
    """Match a remembered WindowTarget against refreshed windows.

    Returns ``(matched_window, rebound_by_title)``:
    1. Prefer an exact live HWND match (``rebound_by_title=False``).
    2. If the old HWND no longer exists (e.g. target app restarted with a new PID),
       match by the remembered window title (exact first, then case-insensitive),
       preferring windows not yet claimed by another slot (``rebound_by_title=True``).
    """
    if target is None or target.is_empty():
        return None, False

    if target.hwnd is not None:
        exact_hwnd = next((w for w in windows if w.hwnd == target.hwnd), None)
        if exact_hwnd is not None:
            return exact_hwnd, False

    saved_title = _clean_title(target.title_contains or "")
    if not saved_title:
        return None, False

    excluded = exclude_hwnds or set()
    saved_cf = saved_title.casefold()

    for pool in (
        [w for w in windows if w.hwnd not in excluded],
        windows,
    ):
        exact = next((w for w in pool if _clean_title(w.title) == saved_title), None)
        if exact is not None:
            return exact, True
        ci = next((w for w in pool if _clean_title(w.title).casefold() == saved_cf), None)
        if ci is not None:
            return ci, True

    return None, False


class SettingsPanel(QWidget):
    """Settings panel whose window selector matches click/auto_clicker.py 1:1."""

    config_changed = Signal(object)  # AppConfig
    status_message = Signal(str)
    windows_refreshed = Signal(list)  # list[WindowInfo]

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
        self._window_handles: dict[str, int] = {}
        self._bound_target: WindowTarget | None = config.default_target
        self._selected_display: str = ""
        self._loading = False
        self._build_ui()
        self._load_config_into_widgets()

    def selected_window_display(self) -> str:
        """Return the click-style display string of the selected window, if any."""
        return self._selected_display

    def available_windows(self) -> list[WindowInfo]:
        """Return the last manually refreshed visible windows (zero Win32 calls)."""
        return list(self._windows)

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

        # ---- 2. Target Window Selector (1:1 identical to click/auto_clicker.py) ----
        win_group = QGroupBox(
            "1. 目标窗口选择（手动刷新可见窗口；记忆窗口名称，进程重启后刷新自动重绑）"
        )
        win_layout = QVBoxLayout(win_group)
        win_layout.setSpacing(8)

        # Current selected window banner
        self.bound_banner = QFrame()
        self.bound_banner.setProperty("card", "banner_neutral")
        banner_row = QHBoxLayout(self.bound_banner)
        self.bound_summary_lbl = QLabel("未选择目标窗口（全局模式）")
        self.bound_summary_lbl.setWordWrap(True)
        banner_row.addWidget(self.bound_summary_lbl, 1)

        self.clear_bind_btn = QPushButton("清除选择")
        self.clear_bind_btn.clicked.connect(self._on_clear_window)
        banner_row.addWidget(self.clear_bind_btn)
        win_layout.addWidget(self.bound_banner)

        # click-identical row: 目标窗口 Combobox + 刷新 button
        combo_row = QHBoxLayout()
        combo_row.addWidget(QLabel("目标窗口:"))
        self.window_combo = QComboBox()
        self.window_combo.setMinimumWidth(420)
        self.window_combo.activated.connect(self._on_combo_activated)
        combo_row.addWidget(self.window_combo, 1)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setProperty("role", "primary")
        self.refresh_btn.clicked.connect(self.refresh_windows)
        combo_row.addWidget(self.refresh_btn)
        win_layout.addLayout(combo_row)

        # In-memory search filter (zero Win32 calls)
        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "搜索已刷新的窗口名 / PID / HWND（纯内存筛选，支持空格多关键词）..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_window_filter)
        search_row.addWidget(self.search_edit, 1)

        self.match_count_lbl = QLabel("未刷新（点右侧刷新）")
        self.match_count_lbl.setProperty("role", "muted")
        search_row.addWidget(self.match_count_lbl)
        win_layout.addLayout(search_row)

        # Visible titled windows table synced with window_combo (Window Title + PID + HWND)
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
        self.process_table.setMinimumHeight(200)
        win_layout.addWidget(self.process_table)

        root.addWidget(win_group)

        # ---- 3. Input Mode & Timing Presets Card ----
        mode_group = QGroupBox("2. 默认模拟方式与节奏设置（修改后自动生效）")
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setSpacing(8)

        self.mode_btn_group = QButtonGroup(self)
        self.radio_system = QRadioButton(
            "系统真实模拟模式（移动真实鼠标并发送标准系统键鼠输入，不操作目标窗口）"
        )
        self.radio_message = QRadioButton(
            "后台窗口消息模式（与 click 一致：按已选 HWND 直接 PostMessageW，不重扫）"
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
        safety_group = QGroupBox("3. 全局快捷键与安全保护")
        sform = QFormLayout(safety_group)

        run_hk_row = QHBoxLayout()
        self.run_toggle_hk_combo = self._make_hotkey_combo(
            ["f10", "f9", "f8", "f7", "f6", "f11", "ctrl+alt+f10", "ctrl+alt+s"]
        )
        self.emergency_hk_combo = self._make_hotkey_combo(
            ["ctrl+alt+f12", "ctrl+shift+f12", "ctrl+alt+end", "f11", "f9"]
        )
        run_hk_row.addWidget(QLabel("启动/停止流程:"))
        run_hk_row.addWidget(self.run_toggle_hk_combo)
        run_hk_row.addWidget(QLabel("紧急停止:"))
        run_hk_row.addWidget(self.emergency_hk_combo)
        run_hk_row.addStretch(1)
        sform.addRow("流程热键:", run_hk_row)

        rec_hk_row = QHBoxLayout()
        self.rec_toggle_hk_combo = self._make_hotkey_combo(["ctrl+alt+r", "f9", "ctrl+shift+r"])
        self.rec_pause_hk_combo = self._make_hotkey_combo(["ctrl+alt+p", "f8", "ctrl+shift+p"])
        rec_hk_row.addWidget(QLabel("开始/停止录制:"))
        rec_hk_row.addWidget(self.rec_toggle_hk_combo)
        rec_hk_row.addWidget(QLabel("暂停/继续录制:"))
        rec_hk_row.addWidget(self.rec_pause_hk_combo)
        rec_hk_row.addStretch(1)
        sform.addRow("录制热键:", rec_hk_row)

        hk_hint = QLabel(
            "支持下拉选择或直接输入（如 f10、f9、ctrl+alt+s），修改后立即生效并自动保存。"
        )
        hk_hint.setProperty("role", "muted")
        sform.addRow("", hk_hint)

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
        cb.currentTextChanged.connect(self._on_hotkey_text_changed)
        return cb

    def _on_hotkey_text_changed(self, text: str) -> None:
        if self._loading:
            return
        spec = text.strip()
        if not spec:
            return
        try:
            parse_hotkey_spec(spec)
        except Exception:
            return
        self.save_settings()

    @staticmethod
    def _valid_hotkey_or_fallback(raw: str, previous: str, default: str) -> str:
        spec = raw.strip()
        if spec:
            try:
                parse_hotkey_spec(spec)
                return spec
            except Exception:
                pass
        return previous or default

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

            self.speed_spin.setValue(self.config.delay_policy.speed_scale)
            self.step_gap_spin.setValue(self.config.delay_policy.step_gap_ms)
            self.step_jitter_spin.setValue(self.config.delay_policy.step_gap_jitter_ms)
            self.high_precision_chk.setChecked(self.config.delay_policy.high_precision)
            self.run_toggle_hk_combo.setCurrentText(self.config.failsafe_config.run_toggle_hotkey)
            self.emergency_hk_combo.setCurrentText(self.config.failsafe_config.emergency_hotkey)
            self.rec_toggle_hk_combo.setCurrentText(
                self.config.failsafe_config.record_toggle_hotkey
            )
            self.rec_pause_hk_combo.setCurrentText(self.config.failsafe_config.record_pause_hotkey)
            self.corner_failsafe_chk.setChecked(self.config.failsafe_config.corner_failsafe)
            self._update_window_label()
        finally:
            self._loading = False

    def _update_window_label(self) -> None:
        if self._bound_target is None or self._bound_target.is_empty():
            self.bound_banner.setProperty("card", "banner_neutral")
            self.bound_summary_lbl.setText(
                "<b>未选择目标窗口</b>　当前为全局模式；点击「刷新」后在下拉框或列表中选择窗口。"
            )
            self.clear_bind_btn.setEnabled(False)
        else:
            self.bound_banner.setProperty("card", "banner_ok")
            text = self._selected_display or self._bound_target.summary()
            self.bound_summary_lbl.setText(f"<b>✓ 已选目标窗口：</b>{text}")
            self.clear_bind_btn.setEnabled(True)
        self.bound_banner.style().unpolish(self.bound_banner)
        self.bound_banner.style().polish(self.bound_banner)

    def _own_window_hwnd(self) -> int:
        if self.backend.capabilities.is_dry_run:
            return 0
        try:
            top = self.window()
            return int(top.winId()) if top is not None else 0
        except Exception:
            return 0

    def refresh_windows(self) -> None:
        """Refresh visible windows and auto-rebind remembered window title across PID changes."""
        try:
            windows = self.backend.list_windows(
                include_invisible=False,
                exclude_hwnd=self._own_window_hwnd(),
            )
            windows.sort(key=lambda item: _clean_title(item.title).casefold())
            self._windows = windows
            self._window_handles = {format_window_info(w): w.hwnd for w in windows}

            rebound = False
            matched, rebound = match_window_target(self._bound_target, self._windows)
            if matched is not None:
                new_target = build_remembered_target(matched)
                needs_persist = (
                    rebound
                    or self._bound_target is None
                    or self._bound_target.hwnd != new_target.hwnd
                    or self._bound_target.title_contains != new_target.title_contains
                )
                self._bound_target = new_target
                self._selected_display = format_window_info(matched)
                self._update_window_label()
                if needs_persist:
                    self._persist_config_silently()

            self._apply_window_filter()
            self.windows_refreshed.emit(list(self._windows))
            if matched is not None and rebound:
                self.status_message.emit(
                    f"已刷新窗口列表：{len(self._windows)} 个；"
                    f"已按窗口名称自动重绑：{self._selected_display}"
                )
            else:
                self.status_message.emit(f"已刷新窗口列表：{len(self._windows)} 个")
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
                f"{title} {win.pid} 0x{win.hwnd:x} 0x{win.hwnd:08x} {win.hwnd} {win.class_name}"
            ).casefold()
            if all(tok in haystack for tok in tokens):
                filtered.append(win)

        if not self._windows:
            self.match_count_lbl.setText("未刷新（点右侧刷新）")
        elif tokens:
            self.match_count_lbl.setText(f"匹配 {len(filtered)} / {len(self._windows)}")
        else:
            self.match_count_lbl.setText(f"共 {len(self._windows)} 个窗口")

        selected_hwnd = self._bound_target.hwnd if self._bound_target is not None else None

        self.window_combo.blockSignals(True)
        self.window_combo.clear()
        combo_select_idx = -1
        for idx, win in enumerate(filtered):
            display = format_window_info(win)
            self.window_combo.addItem(display, win)
            if selected_hwnd is not None and win.hwnd == selected_hwnd:
                combo_select_idx = idx
        if combo_select_idx >= 0:
            self.window_combo.setCurrentIndex(combo_select_idx)
        else:
            self.window_combo.setCurrentIndex(-1)
        self.window_combo.blockSignals(False)

        self.process_table.setRowCount(len(filtered))
        selected_row = -1
        for row, win in enumerate(filtered):
            title = _clean_title(win.title)
            title_item = QTableWidgetItem(title or "-")
            title_item.setData(Qt.ItemDataRole.UserRole, win)
            title_item.setToolTip(format_window_info(win))
            pid_item = QTableWidgetItem(str(win.pid))
            hwnd_item = QTableWidgetItem(f"0x{win.hwnd:08X}")
            self.process_table.setItem(row, 0, title_item)
            self.process_table.setItem(row, 1, pid_item)
            self.process_table.setItem(row, 2, hwnd_item)
            if selected_hwnd is not None and win.hwnd == selected_hwnd:
                selected_row = row
        if selected_row >= 0:
            self.process_table.selectRow(selected_row)
        else:
            self.process_table.clearSelection()

    # Backward-compatible alias
    _apply_process_filter = _apply_window_filter

    def _on_combo_activated(self, index: int) -> None:
        win = self.window_combo.itemData(index)
        if isinstance(win, WindowInfo):
            self.select_window(win)

    def _on_table_row_selected(self, row: int, _col: int) -> None:
        item = self.process_table.item(row, 0)
        if item is None:
            return
        win = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(win, WindowInfo):
            self.select_window(win)

    def select_window(self, win: WindowInfo) -> None:
        """Select a target window, binding current HWND and remembering its window title."""
        display = format_window_info(win)
        self._bound_target = build_remembered_target(win)
        self._selected_display = display

        # Sync combo selection if visible in current filtered items
        self.window_combo.blockSignals(True)
        for i in range(self.window_combo.count()):
            data = self.window_combo.itemData(i)
            if isinstance(data, WindowInfo) and data.hwnd == win.hwnd:
                self.window_combo.setCurrentIndex(i)
                break
        self.window_combo.blockSignals(False)

        # Sync table row selection if visible
        for row in range(self.process_table.rowCount()):
            item = self.process_table.item(row, 0)
            data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            if isinstance(data, WindowInfo) and data.hwnd == win.hwnd:
                self.process_table.selectRow(row)
                break

        self._update_window_label()
        self.save_settings()
        self.status_message.emit(f"✓ 已选目标窗口：{display}")

    def sync_bound_target_silently(self, win: WindowInfo | None) -> None:
        """Persist a workflow-bar window selection without re-emitting config_changed."""
        if win is None:
            self._bound_target = None
            self._selected_display = ""
            self.window_combo.blockSignals(True)
            self.window_combo.setCurrentIndex(-1)
            self.window_combo.blockSignals(False)
            self.process_table.clearSelection()
        else:
            self._bound_target = build_remembered_target(win)
            self._selected_display = format_window_info(win)
            self.window_combo.blockSignals(True)
            matched_idx = -1
            for i in range(self.window_combo.count()):
                data = self.window_combo.itemData(i)
                if isinstance(data, WindowInfo) and data.hwnd == win.hwnd:
                    matched_idx = i
                    break
            self.window_combo.setCurrentIndex(matched_idx)
            self.window_combo.blockSignals(False)
            for row in range(self.process_table.rowCount()):
                item = self.process_table.item(row, 0)
                data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
                if isinstance(data, WindowInfo) and data.hwnd == win.hwnd:
                    self.process_table.selectRow(row)
                    break

        self._update_window_label()
        self._persist_config_silently()

    def _persist_config_silently(self) -> AppConfig:
        self.config = self.build_config()
        save_app_config(self.config, self.config_path)
        self.save_hint_lbl.setText("✓ 设置已自动保存")
        return self.config

    def _on_clear_window(self) -> None:
        self._bound_target = None
        self._selected_display = ""
        self.window_combo.blockSignals(True)
        self.window_combo.setCurrentIndex(-1)
        self.window_combo.blockSignals(False)
        self._update_window_label()
        self.save_settings()
        self.status_message.emit("已清除目标窗口（切换回全局模式）")

    # Backward-compatible aliases
    _on_clear_pid = _on_clear_window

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
        self._selected_display = ""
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
                run_toggle_hotkey=self._valid_hotkey_or_fallback(
                    self.run_toggle_hk_combo.currentText(),
                    self.config.failsafe_config.run_toggle_hotkey,
                    "f10",
                ),
                emergency_hotkey=self._valid_hotkey_or_fallback(
                    self.emergency_hk_combo.currentText(),
                    self.config.failsafe_config.emergency_hotkey,
                    "ctrl+alt+f12",
                ),
                record_toggle_hotkey=self._valid_hotkey_or_fallback(
                    self.rec_toggle_hk_combo.currentText(),
                    self.config.failsafe_config.record_toggle_hotkey,
                    "ctrl+alt+r",
                ),
                record_pause_hotkey=self._valid_hotkey_or_fallback(
                    self.rec_pause_hk_combo.currentText(),
                    self.config.failsafe_config.record_pause_hotkey,
                    "ctrl+alt+p",
                ),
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
