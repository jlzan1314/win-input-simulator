from __future__ import annotations

import json

from pydantic import TypeAdapter
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from win_input_sim.core.models import (
    ClickStep,
    CoordSpace,
    DelayDistribution,
    DragStep,
    EasingKind,
    HotkeyStep,
    InputMode,
    IntervalClickStep,
    IntervalKeyStep,
    KeyStep,
    LoopStep,
    MouseButton,
    MoveKind,
    MoveProfile,
    MoveStep,
    Point,
    ScrollOrientation,
    ScrollStep,
    Step,
    TypeTextStep,
    WaitKeyStep,
    WaitStep,
    WaitWindowStep,
    WindowStateCondition,
    WindowTarget,
)

_STEP_ADAPTER = TypeAdapter(Step)


def _build_key_catalog() -> list[tuple[str, str]]:
    catalog: list[tuple[str, str]] = [
        ("enter", "enter (回车)"),
        ("space", "space (空格)"),
        ("esc", "esc (退出)"),
        ("tab", "tab (制表符)"),
        ("backspace", "backspace (退格)"),
        ("delete", "delete (删除)"),
        ("insert", "insert (插入)"),
        ("home", "home (行首)"),
        ("end", "end (行尾)"),
        ("pageup", "pageup (上一页)"),
        ("pagedown", "pagedown (下一页)"),
        ("up", "up (方向上 ↑)"),
        ("down", "down (方向下 ↓)"),
        ("left", "left (方向左 ←)"),
        ("right", "right (方向右 →)"),
        ("capslock", "capslock (大写锁定)"),
        ("printscreen", "printscreen (截屏)"),
        ("pause", "pause (暂停)"),
        ("numlock", "numlock (数字锁定)"),
        ("ctrl", "ctrl (控制键)"),
        ("alt", "alt (切换键)"),
        ("shift", "shift (上档键)"),
        ("win", "win (Windows 键)"),
    ]
    for f_num in range(1, 25):
        catalog.append((f"f{f_num}", f"f{f_num} (功能键 F{f_num})"))
    for ch in "abcdefghijklmnopqrstuvwxyz":
        catalog.append((ch, f"{ch} (字母 {ch.upper()})"))
    for d in range(10):
        catalog.append((str(d), f"{d} (数字 {d})"))
    for d in range(10):
        catalog.append((f"num{d}", f"num{d} (小键盘 {d})"))
    for sym, desc in (
        (";", "; (分号 semicolon)"),
        ("=", "= (等号 equal)"),
        (",", ", (逗号 comma)"),
        ("-", "- (减号 minus)"),
        (".", ". (句号 period)"),
        ("/", "/ (斜杠 slash)"),
        ("`", "` (反引号 grave)"),
        ("[", "[ (左括号 lbracket)"),
        ("\\", "\\ (反斜杠 backslash)"),
        ("]", "] (右括号 rbracket)"),
        ("'", "' (引号 quote)"),
    ):
        catalog.append((sym, desc))
    return catalog


KEY_CATALOG: list[tuple[str, str]] = _build_key_catalog()
_KEY_LABEL_TO_CODE: dict[str, str] = {}
for _code, _label in KEY_CATALOG:
    _KEY_LABEL_TO_CODE[_code.lower()] = _code
    _KEY_LABEL_TO_CODE[_label.lower()] = _code


def extract_key_code(cb: QComboBox, *, default: str) -> str:
    """Resolve user-selected or searched text in a key combo to canonical key name."""
    raw = cb.currentText().strip()
    if not raw:
        return default
    low = raw.lower()
    if low in _KEY_LABEL_TO_CODE:
        return _KEY_LABEL_TO_CODE[low]
    idx = cb.findText(raw, Qt.MatchFlag.MatchFixedString)
    if idx >= 0:
        data = cb.itemData(idx)
        if isinstance(data, str) and data:
            return data
    # Substring fallback for Chinese alias search (e.g. typing "回车" or "空格")
    for code, label in KEY_CATALOG:
        if low in label.lower():
            return code
    return raw.split()[0].lower()


_STEP_TITLES = {
    "click": "鼠标点击",
    "move": "鼠标移动",
    "drag": "鼠标拖拽",
    "scroll": "鼠标滚轮",
    "interval_click": "间隔连点",
    "key": "键盘按键",
    "hotkey": "组合热键",
    "type_text": "文本输入",
    "interval_key": "间隔连按",
    "wait": "延时等待",
    "wait_window": "等待目标窗口",
    "wait_key": "等待人工按键",
    "loop": "循环控制",
}


class PropertyPanel(QWidget):
    """Right pane: full visual form editor for every step type + optional collapsed JSON."""

    step_updated = Signal(int, object)  # (index, Step)
    pick_coord_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._index: int = -1
        self._step: Step | None = None
        self._default_target_summary: str = "未绑定（全局屏幕）"
        self._loading = False
        self._emitting = False
        self._specific_readers: list = []
        self._point_widgets: tuple[QSpinBox, QSpinBox, QComboBox] | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self.header_lbl = QLabel("<b>步骤属性编辑</b>（在左侧选择一个步骤即可可视化配置）")
        outer.addWidget(self.header_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        content = QWidget()
        self._root = QVBoxLayout(content)
        self._root.setContentsMargins(2, 2, 6, 6)
        self._root.setSpacing(10)
        scroll.setWidget(content)

        # ---- 1. Type-specific Visual Form ----
        self.specific_box = QGroupBox("动作参数配置")
        self.specific_layout = QFormLayout(self.specific_box)
        self.specific_layout.setSpacing(8)
        self._root.addWidget(self.specific_box)

        # ---- 2. Common & Pre/Post Delay Form ----
        common_box = QGroupBox("名称、模式与前后置延时")
        cform = QFormLayout(common_box)
        cform.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.editingFinished.connect(self._on_visual_changed)
        cform.addRow("步骤备注名:", self.name_edit)

        self.enabled_chk = QCheckBox("启用此步骤（取消勾选则不执行）")
        self.enabled_chk.toggled.connect(self._on_visual_changed)
        cform.addRow("运行开关:", self.enabled_chk)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("跟随设置界面的默认模式", None)
        self.mode_combo.addItem("后台窗口消息 (PostMessage)", InputMode.WINDOW_MESSAGE.value)
        self.mode_combo.addItem("系统真实模拟 (SendInput)", InputMode.SYSTEM_SEND_INPUT.value)
        self.mode_combo.addItem("演练模式 (DryRun)", InputMode.DRY_RUN.value)
        self.mode_combo.currentIndexChanged.connect(self._on_visual_changed)
        cform.addRow("输入模式:", self.mode_combo)

        self.target_hint_lbl = QLabel("未选择（全局）")
        self.target_hint_lbl.setWordWrap(True)
        cform.addRow("目标窗口:", self.target_hint_lbl)

        delay_row = QHBoxLayout()
        self.delay_before_spin = QSpinBox()
        self.delay_before_spin.setRange(0, 3_600_000)
        self.delay_before_spin.setSuffix(" ms")
        self.delay_before_spin.valueChanged.connect(self._on_visual_changed)
        self.delay_after_spin = QSpinBox()
        self.delay_after_spin.setRange(0, 3_600_000)
        self.delay_after_spin.setSuffix(" ms")
        self.delay_after_spin.valueChanged.connect(self._on_visual_changed)
        delay_row.addWidget(QLabel("执行前等:"))
        delay_row.addWidget(self.delay_before_spin)
        delay_row.addWidget(QLabel("执行后等:"))
        delay_row.addWidget(self.delay_after_spin)
        cform.addRow("前后置延时:", delay_row)
        self._root.addWidget(common_box)

        # ---- 3. Collapsible Advanced JSON ----
        self.show_json_chk = QCheckBox("显示高级 JSON 编辑（供进阶/AI 调试）")
        self.show_json_chk.toggled.connect(self._on_toggle_json)
        self._root.addWidget(self.show_json_chk)

        self.json_box = QGroupBox("高级 JSON 参数")
        jlayout = QVBoxLayout(self.json_box)
        self.json_edit = QPlainTextEdit()
        self.json_edit.setMinimumHeight(150)
        jlayout.addWidget(self.json_edit)
        self.apply_json_btn = QPushButton("应用 JSON 更改")
        self.apply_json_btn.clicked.connect(self._on_apply_json)
        jlayout.addWidget(self.apply_json_btn)
        self.json_box.setVisible(False)
        self._root.addWidget(self.json_box)
        self._root.addStretch(1)

        self.setEnabled(False)

    def _on_toggle_json(self, checked: bool) -> None:
        self.json_box.setVisible(checked)

    def set_default_target_info(self, target: WindowTarget | None) -> None:
        self._default_target_summary = (
            target.summary() if (target and not target.is_empty()) else "未选择（全局）"
        )
        if self._step is not None and (self._step.target is None or self._step.target.is_empty()):
            self.target_hint_lbl.setText(f"跟随方案：{self._default_target_summary}")

    def sync_enabled_state(self, index: int, enabled: bool) -> None:
        """Keep PropertyPanel's enabled checkbox in sync when toggled from the step list."""
        if self._step is None or self._index != index:
            return
        self._loading = True
        try:
            self._step.enabled = enabled
            self.enabled_chk.setChecked(enabled)
            self._sync_json_view(self._step)
        finally:
            self._loading = False

    @staticmethod
    def _dispose_layout_item(item) -> None:
        if item is None:
            return
        widget = item.widget()
        if widget is not None:
            widget.blockSignals(True)
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
            return
        sub_layout = item.layout()
        if sub_layout is not None:
            while sub_layout.count() > 0:
                PropertyPanel._dispose_layout_item(sub_layout.takeAt(0))
            sub_layout.deleteLater()

    def _clear_specific_form(self) -> None:
        self._specific_readers.clear()
        self._point_widgets = None
        while self.specific_layout.rowCount() > 0:
            taken = self.specific_layout.takeRow(0)
            self._dispose_layout_item(taken.labelItem)
            self._dispose_layout_item(taken.fieldItem)

    def _make_space_combo(self, current: CoordSpace) -> QComboBox:
        cb = QComboBox()
        cb.addItem("窗口客户区（推荐）", CoordSpace.WINDOW_CLIENT.value)
        cb.addItem("屏幕绝对坐标", CoordSpace.SCREEN_ABSOLUTE.value)
        cb.addItem("相对位移", CoordSpace.RELATIVE.value)
        idx = cb.findData(current.value)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        cb.currentIndexChanged.connect(self._on_visual_changed)
        return cb

    def _make_button_combo(self, current: MouseButton) -> QComboBox:
        cb = QComboBox()
        cb.addItem("鼠标左键", MouseButton.LEFT.value)
        cb.addItem("鼠标右键", MouseButton.RIGHT.value)
        cb.addItem("鼠标中键", MouseButton.MIDDLE.value)
        cb.addItem("侧键 1 (X1)", MouseButton.X1.value)
        cb.addItem("侧键 2 (X2)", MouseButton.X2.value)
        idx = cb.findData(current.value)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        cb.currentIndexChanged.connect(self._on_visual_changed)
        return cb

    def _make_move_kind_combo(self, current: MoveKind) -> QComboBox:
        cb = QComboBox()
        cb.addItem("瞬移到达", MoveKind.INSTANT.value)
        cb.addItem("匀速直线移动", MoveKind.LINEAR.value)
        cb.addItem("类人贝塞尔曲线", MoveKind.BEZIER.value)
        idx = cb.findData(current.value)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        cb.currentIndexChanged.connect(self._on_visual_changed)
        return cb

    def _make_key_combo(self, current: str) -> QComboBox:
        cb = QComboBox()
        cb.setEditable(True)
        cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        cb.setMaxVisibleItems(14)
        for code, label in KEY_CATALOG:
            cb.addItem(label, code)

        completer = QCompleter(cb.model(), cb)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        cb.setCompleter(completer)

        line_edit = cb.lineEdit()
        if line_edit is not None:
            line_edit.setPlaceholderText("输入名称搜索按键（如 enter / 回车 / f5 / 空格）...")
            line_edit.setClearButtonEnabled(True)

        norm = current.strip().lower()
        idx = cb.findData(norm)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        else:
            cb.setCurrentText(current)

        cb.currentIndexChanged.connect(self._on_visual_changed)
        cb.currentTextChanged.connect(self._on_visual_changed)
        return cb

    def _add_point_row(
        self,
        label: str,
        pt: Point | None,
        *,
        allow_none: bool = False,
        register_picker: bool = True,
    ):
        row_w = QWidget()
        row = QHBoxLayout(row_w)
        row.setContentsMargins(0, 0, 0, 0)

        use_pos_chk: QCheckBox | None = None
        if allow_none:
            use_pos_chk = QCheckBox("指定坐标")
            use_pos_chk.setChecked(pt is not None)
            row.addWidget(use_pos_chk)

        x_spin = QSpinBox()
        x_spin.setRange(-20000, 20000)
        x_spin.setValue(pt.x if pt else 0)
        y_spin = QSpinBox()
        y_spin.setRange(-20000, 20000)
        y_spin.setValue(pt.y if pt else 0)
        space_cb = self._make_space_combo(pt.space if pt else CoordSpace.SCREEN_ABSOLUTE)
        pick_btn = QPushButton("⌖ 拾取")
        pick_btn.clicked.connect(self.pick_coord_requested.emit)

        row.addWidget(QLabel("X:"))
        row.addWidget(x_spin)
        row.addWidget(QLabel("Y:"))
        row.addWidget(y_spin)
        row.addWidget(space_cb)
        row.addWidget(pick_btn)

        if use_pos_chk is not None:

            def _toggle_pt(enabled: bool) -> None:
                x_spin.setEnabled(enabled)
                y_spin.setEnabled(enabled)
                space_cb.setEnabled(enabled)
                pick_btn.setEnabled(enabled)
                self._on_visual_changed()

            use_pos_chk.toggled.connect(_toggle_pt)
            _toggle_pt(pt is not None)

        x_spin.valueChanged.connect(self._on_visual_changed)
        y_spin.valueChanged.connect(self._on_visual_changed)
        self.specific_layout.addRow(label, row_w)
        if register_picker:
            self._point_widgets = (x_spin, y_spin, space_cb)

        def _read() -> Point | None:
            if use_pos_chk is not None and not use_pos_chk.isChecked():
                return None
            return Point(
                x=x_spin.value(),
                y=y_spin.value(),
                space=CoordSpace(space_cb.currentData()),
            )

        return _read

    def _build_specific_form(self, step: Step) -> None:
        self._clear_specific_form()
        self.specific_box.setTitle(f"动作参数 · {_STEP_TITLES.get(step.type, step.type)}")

        if isinstance(step, ClickStep):
            read_pos = self._add_point_row("点击位置:", step.pos, allow_none=True)
            btn_cb = self._make_button_combo(step.button)
            self.specific_layout.addRow("鼠标按键:", btn_cb)

            cnt_spin = QSpinBox()
            cnt_spin.setRange(1, 100)
            cnt_spin.setValue(step.count)
            cnt_spin.setSuffix(" 次 (2=双击)")
            cnt_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("点击次数:", cnt_spin)

            hold_spin = QSpinBox()
            hold_spin.setRange(0, 60000)
            hold_spin.setValue(step.hold_ms)
            hold_spin.setSuffix(" ms")
            hold_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("按压保持:", hold_spin)

            gap_spin = QSpinBox()
            gap_spin.setRange(0, 60000)
            gap_spin.setValue(step.click_gap_ms)
            gap_spin.setSuffix(" ms")
            gap_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("多击间隔:", gap_spin)

            mk_cb = self._make_move_kind_combo(step.move_profile.kind)
            dur_spin = QSpinBox()
            dur_spin.setRange(0, 60000)
            dur_spin.setValue(step.move_profile.duration_ms)
            dur_spin.setSuffix(" ms")
            dur_spin.valueChanged.connect(self._on_visual_changed)
            mrow = QHBoxLayout()
            mrow.addWidget(mk_cb)
            mrow.addWidget(QLabel("耗时:"))
            mrow.addWidget(dur_spin)
            self.specific_layout.addRow("移动轨迹:", mrow)

            self._specific_readers.append(
                lambda: {
                    "pos": read_pos(),
                    "button": MouseButton(btn_cb.currentData()),
                    "count": cnt_spin.value(),
                    "hold_ms": hold_spin.value(),
                    "click_gap_ms": gap_spin.value(),
                    "move_profile": MoveProfile(
                        kind=MoveKind(mk_cb.currentData()),
                        duration_ms=dur_spin.value(),
                        easing=step.move_profile.easing,
                        jitter_px=step.move_profile.jitter_px,
                    ),
                }
            )

        elif isinstance(step, MoveStep):
            read_pos = self._add_point_row("目标坐标:", step.pos)
            mk_cb = self._make_move_kind_combo(step.profile.kind)
            self.specific_layout.addRow("移动方式:", mk_cb)

            dur_spin = QSpinBox()
            dur_spin.setRange(0, 60000)
            dur_spin.setValue(step.profile.duration_ms)
            dur_spin.setSuffix(" ms")
            dur_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("移动耗时:", dur_spin)

            ease_cb = QComboBox()
            for ek, lbl in (
                (EasingKind.EASE_IN_OUT, "平滑加减速 (ease_in_out)"),
                (EasingKind.LINEAR, "匀速 (linear)"),
                (EasingKind.EASE_IN, "先慢后快 (ease_in)"),
                (EasingKind.EASE_OUT, "先快后慢 (ease_out)"),
            ):
                ease_cb.addItem(lbl, ek.value)
            eidx = ease_cb.findData(step.profile.easing.value)
            if eidx >= 0:
                ease_cb.setCurrentIndex(eidx)
            ease_cb.currentIndexChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("速度曲线:", ease_cb)

            jit_spin = QSpinBox()
            jit_spin.setRange(0, 50)
            jit_spin.setValue(step.profile.jitter_px)
            jit_spin.setSuffix(" px")
            jit_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("轨迹抖动:", jit_spin)

            self._specific_readers.append(
                lambda: {
                    "pos": read_pos() or step.pos,
                    "profile": MoveProfile(
                        kind=MoveKind(mk_cb.currentData()),
                        duration_ms=dur_spin.value(),
                        easing=EasingKind(ease_cb.currentData()),
                        jitter_px=jit_spin.value(),
                    ),
                }
            )

        elif isinstance(step, DragStep):
            read_start = self._add_point_row("拖拽起点:", step.start, register_picker=True)
            read_end = self._add_point_row("拖拽终点:", step.end, register_picker=False)
            btn_cb = self._make_button_combo(step.button)
            self.specific_layout.addRow("按住按键:", btn_cb)

            dur_spin = QSpinBox()
            dur_spin.setRange(0, 60000)
            dur_spin.setValue(step.duration_ms)
            dur_spin.setSuffix(" ms")
            dur_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("拖拽耗时:", dur_spin)

            self._specific_readers.append(
                lambda: {
                    "start": read_start() or step.start,
                    "end": read_end() or step.end,
                    "button": MouseButton(btn_cb.currentData()),
                    "duration_ms": dur_spin.value(),
                    "move_profile": MoveProfile(kind=MoveKind.LINEAR, duration_ms=dur_spin.value()),
                }
            )

        elif isinstance(step, ScrollStep):
            orient_cb = QComboBox()
            orient_cb.addItem("垂直滚轮", ScrollOrientation.VERTICAL.value)
            orient_cb.addItem("水平滚轮", ScrollOrientation.HORIZONTAL.value)
            oidx = orient_cb.findData(step.orientation.value)
            if oidx >= 0:
                orient_cb.setCurrentIndex(oidx)
            orient_cb.currentIndexChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("滚动方向:", orient_cb)

            delta_spin = QSpinBox()
            delta_spin.setRange(-12000, 12000)
            delta_spin.setSingleStep(120)
            delta_spin.setValue(step.delta)
            delta_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("滚动幅度(+上/-下):", delta_spin)

            steps_spin = QSpinBox()
            steps_spin.setRange(1, 500)
            steps_spin.setValue(step.steps)
            steps_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("分段次数:", steps_spin)

            self._specific_readers.append(
                lambda: {
                    "orientation": ScrollOrientation(orient_cb.currentData()),
                    "delta": delta_spin.value(),
                    "steps": steps_spin.value(),
                }
            )

        elif isinstance(step, IntervalClickStep):
            read_pos = self._add_point_row("点击位置:", step.pos, allow_none=True)
            btn_cb = self._make_button_combo(step.button)
            self.specific_layout.addRow("鼠标按键:", btn_cb)

            iv_spin = QSpinBox()
            iv_spin.setRange(1, 3_600_000)
            iv_spin.setValue(step.interval_ms)
            iv_spin.setSuffix(" ms")
            iv_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("点击间隔:", iv_spin)

            jit_spin = QSpinBox()
            jit_spin.setRange(0, 60000)
            jit_spin.setValue(step.jitter_ms)
            jit_spin.setSuffix(" ms")
            jit_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("随机抖动 ±:", jit_spin)

            cnt_spin = QSpinBox()
            cnt_spin.setRange(0, 1_000_000)
            cnt_spin.setValue(step.count or 0)
            cnt_spin.setSuffix(" 次 (0=一直循环)")
            cnt_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("总点击次数:", cnt_spin)

            dur_spin = QDoubleSpinBox()
            dur_spin.setRange(0.0, 86400.0)
            dur_spin.setValue(step.duration_s or 0.0)
            dur_spin.setSuffix(" 秒 (0=不限时长)")
            dur_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("持续总时长:", dur_spin)

            drift_chk = QCheckBox("开启漂移补偿（保持精确频率）")
            drift_chk.setChecked(step.compensate_drift)
            drift_chk.toggled.connect(self._on_visual_changed)
            self.specific_layout.addRow(drift_chk)

            self._specific_readers.append(
                lambda: {
                    "pos": read_pos(),
                    "button": MouseButton(btn_cb.currentData()),
                    "interval_ms": iv_spin.value(),
                    "jitter_ms": jit_spin.value(),
                    "count": cnt_spin.value(),
                    "duration_s": dur_spin.value() or None,
                    "compensate_drift": drift_chk.isChecked(),
                }
            )

        elif isinstance(step, KeyStep):
            key_cb = self._make_key_combo(step.key)
            self.specific_layout.addRow("按键名:", key_cb)

            act_cb = QComboBox()
            act_cb.addItem("点按（按下并松开）", "tap")
            act_cb.addItem("仅按下 (KeyDown)", "down")
            act_cb.addItem("仅松开 (KeyUp)", "up")
            aidx = act_cb.findData(step.action)
            if aidx >= 0:
                act_cb.setCurrentIndex(aidx)
            act_cb.currentIndexChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("按键动作:", act_cb)

            hold_spin = QSpinBox()
            hold_spin.setRange(0, 60000)
            hold_spin.setValue(step.hold_ms)
            hold_spin.setSuffix(" ms")
            hold_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("按压保持:", hold_spin)

            rep_spin = QSpinBox()
            rep_spin.setRange(1, 1000)
            rep_spin.setValue(step.repeat)
            rep_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("重复次数:", rep_spin)

            self._specific_readers.append(
                lambda: {
                    "key": extract_key_code(key_cb, default="enter"),
                    "action": act_cb.currentData(),
                    "hold_ms": hold_spin.value(),
                    "repeat": rep_spin.value(),
                }
            )

        elif isinstance(step, HotkeyStep):
            lower_keys = [k.lower() for k in step.keys]
            mod_row = QHBoxLayout()
            chk_ctrl = QCheckBox("Ctrl")
            chk_alt = QCheckBox("Alt")
            chk_shift = QCheckBox("Shift")
            chk_win = QCheckBox("Win")
            chk_ctrl.setChecked("ctrl" in lower_keys)
            chk_alt.setChecked("alt" in lower_keys)
            chk_shift.setChecked("shift" in lower_keys)
            chk_win.setChecked("win" in lower_keys)
            for c in (chk_ctrl, chk_alt, chk_shift, chk_win):
                c.toggled.connect(self._on_visual_changed)
                mod_row.addWidget(c)
            self.specific_layout.addRow("修饰键:", mod_row)

            main_keys = [k for k in lower_keys if k not in ("ctrl", "alt", "shift", "win")]
            main_cb = self._make_key_combo(main_keys[0] if main_keys else "s")
            self.specific_layout.addRow("主按键:", main_cb)

            def _read_hk() -> dict:
                combo: list[str] = []
                if chk_ctrl.isChecked():
                    combo.append("ctrl")
                if chk_alt.isChecked():
                    combo.append("alt")
                if chk_shift.isChecked():
                    combo.append("shift")
                if chk_win.isChecked():
                    combo.append("win")
                mk = extract_key_code(main_cb, default="")
                if mk:
                    combo.append(mk)
                return {"keys": combo or ["enter"]}

            self._specific_readers.append(_read_hk)

        elif isinstance(step, TypeTextStep):
            text_edit = QLineEdit(step.text)
            text_edit.editingFinished.connect(self._on_visual_changed)
            self.specific_layout.addRow("输入内容:", text_edit)

            iv_spin = QSpinBox()
            iv_spin.setRange(0, 10000)
            iv_spin.setValue(step.interval_ms)
            iv_spin.setSuffix(" ms/字")
            iv_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("打字间隔:", iv_spin)

            uni_chk = QCheckBox("使用 Unicode 模式（支持中文与特殊符号）")
            uni_chk.setChecked(step.use_unicode)
            uni_chk.toggled.connect(self._on_visual_changed)
            self.specific_layout.addRow(uni_chk)

            self._specific_readers.append(
                lambda: {
                    "text": text_edit.text(),
                    "interval_ms": iv_spin.value(),
                    "use_unicode": uni_chk.isChecked(),
                }
            )

        elif isinstance(step, IntervalKeyStep):
            key_cb = self._make_key_combo(step.key)
            self.specific_layout.addRow("连按按键:", key_cb)

            iv_spin = QSpinBox()
            iv_spin.setRange(1, 3_600_000)
            iv_spin.setValue(step.interval_ms)
            iv_spin.setSuffix(" ms")
            iv_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("按键间隔:", iv_spin)

            cnt_spin = QSpinBox()
            cnt_spin.setRange(0, 1_000_000)
            cnt_spin.setValue(step.count or 0)
            cnt_spin.setSuffix(" 次 (0=一直循环)")
            cnt_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("连按次数:", cnt_spin)

            dur_spin = QDoubleSpinBox()
            dur_spin.setRange(0.0, 86400.0)
            dur_spin.setValue(step.duration_s or 0.0)
            dur_spin.setSuffix(" 秒 (0=不限时长)")
            dur_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("持续总时长:", dur_spin)

            self._specific_readers.append(
                lambda: {
                    "key": extract_key_code(key_cb, default="space"),
                    "interval_ms": iv_spin.value(),
                    "count": cnt_spin.value(),
                    "duration_s": dur_spin.value() or None,
                }
            )

        elif isinstance(step, WaitStep):
            kind_cb = QComboBox()
            kind_cb.addItem("固定延时 (毫秒)", "fixed")
            kind_cb.addItem("随机区间延时 (防机械节奏)", "random")
            kind_cb.addItem("定时等到目标时间点 (HH:MM:SS)", "until")
            kidx = kind_cb.findData(step.kind)
            if kidx >= 0:
                kind_cb.setCurrentIndex(kidx)
            self.specific_layout.addRow("等待方式:", kind_cb)

            ms_spin = QSpinBox()
            ms_spin.setRange(0, 86_400_000)
            ms_spin.setValue(step.ms if step.ms is not None else 500)
            ms_spin.setSuffix(" ms")
            ms_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("固定时长:", ms_spin)

            min_spin = QSpinBox()
            min_spin.setRange(0, 86_400_000)
            min_spin.setValue(step.min_ms if step.min_ms is not None else 100)
            min_spin.setSuffix(" ms")
            max_spin = QSpinBox()
            max_spin.setRange(0, 86_400_000)
            max_spin.setValue(step.max_ms if step.max_ms is not None else 300)
            max_spin.setSuffix(" ms")
            dist_cb = QComboBox()
            dist_cb.addItem("均匀随机", DelayDistribution.UNIFORM.value)
            dist_cb.addItem("类人正态分布", DelayDistribution.GAUSSIAN.value)
            didx = dist_cb.findData(step.distribution.value)
            if didx >= 0:
                dist_cb.setCurrentIndex(didx)
            rrow = QHBoxLayout()
            rrow.addWidget(min_spin)
            rrow.addWidget(QLabel("至"))
            rrow.addWidget(max_spin)
            rrow.addWidget(dist_cb)
            self.specific_layout.addRow("随机区间:", rrow)

            until_edit = QLineEdit(step.until or "12:00:00.000")
            until_edit.editingFinished.connect(self._on_visual_changed)
            self.specific_layout.addRow("目标时间点:", until_edit)

            hp_chk = QCheckBox("启用高精度等待")
            hp_chk.setChecked(step.high_precision)
            hp_chk.toggled.connect(self._on_visual_changed)
            self.specific_layout.addRow(hp_chk)

            def _sync_wait_enabled() -> None:
                k = kind_cb.currentData()
                ms_spin.setEnabled(k == "fixed")
                min_spin.setEnabled(k == "random")
                max_spin.setEnabled(k == "random")
                dist_cb.setEnabled(k == "random")
                until_edit.setEnabled(k == "until")

            _sync_wait_enabled()
            kind_cb.currentIndexChanged.connect(
                lambda _=0: (_sync_wait_enabled(), self._on_visual_changed())
            )
            min_spin.valueChanged.connect(self._on_visual_changed)
            max_spin.valueChanged.connect(self._on_visual_changed)
            dist_cb.currentIndexChanged.connect(self._on_visual_changed)

            def _read_wait() -> dict:
                k = kind_cb.currentData()
                if k == "fixed":
                    return {
                        "kind": "fixed",
                        "ms": ms_spin.value(),
                        "high_precision": hp_chk.isChecked(),
                    }
                if k == "random":
                    lo = min_spin.value()
                    hi = max(lo, max_spin.value())
                    return {
                        "kind": "random",
                        "min_ms": lo,
                        "max_ms": hi,
                        "distribution": DelayDistribution(dist_cb.currentData()),
                        "high_precision": hp_chk.isChecked(),
                    }
                return {
                    "kind": "until",
                    "until": until_edit.text().strip() or "12:00:00.000",
                    "high_precision": hp_chk.isChecked(),
                }

            self._specific_readers.append(_read_wait)

        elif isinstance(step, WaitWindowStep):
            st_cb = QComboBox()
            st_cb.addItem("窗口存在即可", WindowStateCondition.EXISTS.value)
            st_cb.addItem("窗口可见（未最小化）", WindowStateCondition.VISIBLE.value)
            st_cb.addItem("窗口处于前台激活", WindowStateCondition.ACTIVE.value)
            sidx = st_cb.findData(step.state.value)
            if sidx >= 0:
                st_cb.setCurrentIndex(sidx)
            st_cb.currentIndexChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("等待条件:", st_cb)

            to_spin = QSpinBox()
            to_spin.setRange(100, 3_600_000)
            to_spin.setValue(step.timeout_ms)
            to_spin.setSuffix(" ms")
            to_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("超时时间:", to_spin)

            self._specific_readers.append(
                lambda: {
                    "state": WindowStateCondition(st_cb.currentData()),
                    "timeout_ms": to_spin.value(),
                }
            )

        elif isinstance(step, WaitKeyStep):
            key_cb = self._make_key_combo(step.key)
            self.specific_layout.addRow("等待按键:", key_cb)

            to_spin = QSpinBox()
            to_spin.setRange(0, 3_600_000)
            to_spin.setValue(step.timeout_ms or 0)
            to_spin.setSuffix(" ms (0=一直等待)")
            to_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("超时时间:", to_spin)

            self._specific_readers.append(
                lambda: {
                    "key": extract_key_code(key_cb, default="f8"),
                    "timeout_ms": to_spin.value() or None,
                }
            )

        elif isinstance(step, LoopStep):
            inf_chk = QCheckBox("无限循环（直到手动或热键急停）")
            inf_chk.setChecked(step.infinite)
            self.specific_layout.addRow(inf_chk)

            cnt_spin = QSpinBox()
            cnt_spin.setRange(1, 1_000_000)
            cnt_spin.setValue(step.count or 3)
            cnt_spin.setSuffix(" 次")
            cnt_spin.setEnabled(not step.infinite)
            cnt_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("循环次数:", cnt_spin)

            gap_spin = QSpinBox()
            gap_spin.setRange(0, 3_600_000)
            gap_spin.setValue(step.iteration_gap_ms)
            gap_spin.setSuffix(" ms")
            gap_spin.valueChanged.connect(self._on_visual_changed)
            self.specific_layout.addRow("每轮间隔:", gap_spin)

            inf_chk.toggled.connect(
                lambda checked: (cnt_spin.setEnabled(not checked), self._on_visual_changed())
            )
            self._specific_readers.append(
                lambda: {
                    "infinite": inf_chk.isChecked(),
                    "count": None if inf_chk.isChecked() else cnt_spin.value(),
                    "iteration_gap_ms": gap_spin.value(),
                }
            )

    def load_step(self, index: int, step: Step | None) -> None:
        if self._emitting:
            return
        self._loading = True
        try:
            self._index = index
            self._step = step
            if step is None or index < 0:
                self.header_lbl.setText("<b>步骤属性编辑</b>（在左侧选择一个步骤即可可视化配置）")
                self._clear_specific_form()
                self.json_edit.clear()
                self.setEnabled(False)
                return

            self.setEnabled(True)
            title = _STEP_TITLES.get(step.type, step.type)
            self.header_lbl.setText(f"<b>第 {index + 1} 步 · {title}</b>")
            self.name_edit.setText(step.name)
            self.enabled_chk.setChecked(step.enabled)
            mode_idx = self.mode_combo.findData(step.mode.value if step.mode else None)
            self.mode_combo.setCurrentIndex(max(0, mode_idx))
            self.delay_before_spin.setValue(step.delay_before_ms)
            self.delay_after_spin.setValue(step.delay_after_ms)

            if step.target is not None and not step.target.is_empty():
                self.target_hint_lbl.setText(f"单步覆盖：{step.target.summary()}")
            else:
                self.target_hint_lbl.setText(f"跟随方案：{self._default_target_summary}")

            self._build_specific_form(step)
            self._sync_json_view(step)
        finally:
            self._loading = False

    def _sync_json_view(self, step: Step) -> None:
        self.json_edit.setPlainText(
            json.dumps(
                step.model_dump(mode="json", exclude_none=True), ensure_ascii=False, indent=2
            )
        )

    def set_picked_point(self, x: int, y: int, *, space: CoordSpace) -> None:
        if self._step is None or self._point_widgets is None:
            return
        x_spin, y_spin, space_cb = self._point_widgets
        self._loading = True
        try:
            x_spin.setValue(x)
            y_spin.setValue(y)
            s_idx = space_cb.findData(space.value)
            if s_idx >= 0:
                space_cb.setCurrentIndex(s_idx)
        finally:
            self._loading = False
        self._on_visual_changed()

    def _on_visual_changed(self, *_args) -> None:
        if self._loading or self._step is None or self._index < 0:
            return
        mode_val = self.mode_combo.currentData()
        updates: dict = {
            "name": self.name_edit.text().strip(),
            "enabled": self.enabled_chk.isChecked(),
            "mode": InputMode(mode_val) if mode_val else None,
            "delay_before_ms": self.delay_before_spin.value(),
            "delay_after_ms": self.delay_after_spin.value(),
        }
        for reader in self._specific_readers:
            updates.update(reader())
        try:
            data = self._step.model_dump(mode="python")
            data.update(updates)
            updated = _STEP_ADAPTER.validate_python(data)
        except Exception:
            return
        self._step = updated
        self._sync_json_view(updated)
        self._emitting = True
        try:
            self.step_updated.emit(self._index, updated)
        finally:
            self._emitting = False

    def _on_apply_json(self) -> None:
        if self._index < 0:
            return
        try:
            data = json.loads(self.json_edit.toPlainText())
            parsed: Step = _STEP_ADAPTER.validate_python(data)
        except Exception as exc:
            QMessageBox.warning(self, "步骤校验失败", f"JSON 参数不合法：\n{exc}")
            return
        self.load_step(self._index, parsed)
        self.step_updated.emit(self._index, parsed)
