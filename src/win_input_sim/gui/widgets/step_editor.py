from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from win_input_sim.core.models import (
    ClickStep,
    CoordSpace,
    DragStep,
    HotkeyStep,
    IntervalClickStep,
    IntervalKeyStep,
    KeyStep,
    LoopStep,
    MoveKind,
    MoveProfile,
    MoveStep,
    Point,
    ScrollStep,
    Step,
    TypeTextStep,
    WaitKeyStep,
    WaitStep,
    WaitWindowStep,
    Workflow,
)

STEP_TEMPLATES: list[tuple[str, str]] = [
    ("click", "鼠标点击 (Click)"),
    ("move", "鼠标移动 (Move)"),
    ("drag", "鼠标拖拽 (Drag)"),
    ("scroll", "鼠标滚轮 (Scroll)"),
    ("interval_click", "间隔连点 (IntervalClick)"),
    ("key", "键盘按键 (Key)"),
    ("hotkey", "组合热键 (Hotkey)"),
    ("type_text", "文本输入 (TypeText)"),
    ("interval_key", "间隔连按 (IntervalKey)"),
    ("wait_fixed", "固定延时 (Wait Fixed)"),
    ("wait_random", "随机/正态延时 (Wait Random)"),
    ("wait_until", "定时对齐等待 (Wait Until)"),
    ("wait_window", "等待目标窗口 (WaitWindow)"),
    ("wait_key", "等待人工按键 (WaitKey)"),
    ("loop", "循环块 (Loop)"),
]


def create_default_step(template_key: str) -> Step:
    if template_key == "move":
        return MoveStep(
            name="移动鼠标",
            pos=Point(x=300, y=200, space=CoordSpace.SCREEN_ABSOLUTE),
            profile=MoveProfile(kind=MoveKind.BEZIER, duration_ms=200),
        )
    if template_key == "drag":
        return DragStep(
            name="鼠标拖拽",
            start=Point(x=100, y=100),
            end=Point(x=300, y=250),
            duration_ms=300,
        )
    if template_key == "scroll":
        return ScrollStep(name="向下滚动", delta=-120, steps=1)
    if template_key == "interval_click":
        return IntervalClickStep(
            name="间隔连点",
            pos=Point(x=200, y=200),
            interval_ms=500,
            jitter_ms=50,
            count=5,
        )
    if template_key == "key":
        return KeyStep(name="按键 Enter", key="enter", hold_ms=40)
    if template_key == "hotkey":
        return HotkeyStep(name="组合键 Ctrl+S", keys=["ctrl", "s"])
    if template_key == "type_text":
        return TypeTextStep(name="输入文本", text="Hello", interval_ms=20)
    if template_key == "interval_key":
        return IntervalKeyStep(name="间隔连按 Space", key="space", interval_ms=300, count=5)
    if template_key == "wait_fixed":
        return WaitStep(name="固定延时 500ms", kind="fixed", ms=500)
    if template_key == "wait_random":
        return WaitStep(name="随机延时 100~300ms", kind="random", min_ms=100, max_ms=300)
    if template_key == "wait_until":
        return WaitStep(name="等到整点", kind="until", until="12:00:00.000", high_precision=True)
    if template_key == "wait_window":
        return WaitWindowStep(name="等待目标窗口", timeout_ms=5000)
    if template_key == "wait_key":
        return WaitKeyStep(name="等待按下 F8", key="f8", timeout_ms=10000)
    if template_key == "loop":
        return LoopStep(
            name="循环 3 次",
            count=3,
            steps=[ClickStep(name="循环内点击", pos=Point(x=100, y=100))],
        )
    return ClickStep(name="左键点击", pos=Point(x=200, y=200), count=1)


def format_step_summary(idx: int, step: Step) -> str:
    prefix = f"{idx + 1:02d}. {'[启用]' if step.enabled else '[禁用]'} [{step.type}]"
    detail = step.name or ""
    if isinstance(step, ClickStep) and step.pos:
        detail = f"{detail} ({step.pos.x},{step.pos.y}) {step.button.value} x{step.count}"
    elif isinstance(step, MoveStep):
        detail = f"{detail} -> ({step.pos.x},{step.pos.y}) [{step.profile.kind.value}]"
    elif isinstance(step, WaitStep):
        if step.kind == "fixed":
            detail = f"{detail} {step.ms}ms"
        elif step.kind == "random":
            detail = f"{detail} {step.min_ms}..{step.max_ms}ms ({step.distribution.value})"
        else:
            detail = f"{detail} until {step.until}"
    elif isinstance(step, KeyStep):
        detail = f"{detail} [{step.action}] {step.key}"
    elif isinstance(step, HotkeyStep):
        detail = f"{detail} {'+'.join(step.keys)}"
    elif isinstance(step, TypeTextStep):
        detail = f"{detail} {step.text[:24]!r}"
    elif isinstance(step, IntervalClickStep):
        detail = f"{detail} every {step.interval_ms}ms x{step.count or '∞'}"
    elif isinstance(step, IntervalKeyStep):
        detail = f"{detail} '{step.key}' every {step.interval_ms}ms x{step.count or '∞'}"
    elif isinstance(step, WaitKeyStep):
        detail = f"{detail} key={step.key}"
    elif isinstance(step, LoopStep):
        detail = f"{detail} ({'∞' if step.infinite else step.count}次, {len(step.steps)}子步)"
    return f"{prefix} {detail.strip()}"


class StepEditorWidget(QWidget):
    """Middle pane: visual step sequence editor."""

    step_selected = Signal(int)
    steps_changed = Signal()
    step_enabled_changed = Signal(int, bool)
    run_single_step_requested = Signal(int)

    def __init__(self, workflow: Workflow, parent=None) -> None:
        super().__init__(parent)
        self.workflow = workflow
        self._syncing_items = False
        self._build_ui()
        self.refresh_list()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        top_bar = QHBoxLayout()
        self.template_combo = QComboBox()
        for key, label in STEP_TEMPLATES:
            self.template_combo.addItem(label, key)
        top_bar.addWidget(self.template_combo, 1)

        self.add_btn = QPushButton("+ 插入步骤")
        self.add_btn.setToolTip("在当前选中步骤之后插入所选动作")
        self.add_btn.clicked.connect(self._on_add_step)
        top_bar.addWidget(self.add_btn)

        self.quick_wait_btn = QPushButton("+ 插入间隔")
        self.quick_wait_btn.setToolTip("快捷在当前步骤后插入一条 500ms 固定延时")
        self.quick_wait_btn.clicked.connect(self._on_insert_wait)
        top_bar.addWidget(self.quick_wait_btn)
        layout.addLayout(top_bar)

        self.list_widget = QListWidget()
        self.list_widget.setToolTip("勾选每步左侧开关即可控制是否执行（取消勾选则跳过该步）")
        self.list_widget.currentRowChanged.connect(self.step_selected.emit)
        self.list_widget.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.list_widget, 1)

        btn_bar = QHBoxLayout()
        self.up_btn = QPushButton("上移")
        self.up_btn.clicked.connect(lambda: self._move_selected(-1))
        self.down_btn = QPushButton("下移")
        self.down_btn.clicked.connect(lambda: self._move_selected(1))
        self.dup_btn = QPushButton("复制")
        self.dup_btn.clicked.connect(self._on_duplicate)
        self.toggle_btn = QPushButton("启用/禁用")
        self.toggle_btn.clicked.connect(self._on_toggle_enabled)
        self.test_btn = QPushButton("单步试跑")
        self.test_btn.clicked.connect(self._on_test_single)
        self.del_btn = QPushButton("删除")
        self.del_btn.clicked.connect(self._on_delete)

        for btn in (
            self.up_btn,
            self.down_btn,
            self.dup_btn,
            self.toggle_btn,
            self.test_btn,
            self.del_btn,
        ):
            btn_bar.addWidget(btn)
        layout.addLayout(btn_bar)

    def set_workflow(self, workflow: Workflow, *, select_row: int | None = None) -> None:
        self.workflow = workflow
        self.refresh_list(select_row=0 if select_row is None else select_row)

    @staticmethod
    def _configure_item(item: QListWidgetItem, idx: int, step: Step) -> None:
        item.setText(format_step_summary(idx, step))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if step.enabled else Qt.CheckState.Unchecked)
        font = item.font()
        font.setStrikeOut(not step.enabled)
        item.setFont(font)
        item.setForeground(QBrush() if step.enabled else QBrush(QColor("#9ca3af")))
        item.setToolTip("勾选=执行此步骤；取消勾选=跳过不执行")

    def update_step_label(self, row: int) -> None:
        """Update row text/checkbox in-place without rebuilding or emitting step_selected."""
        if 0 <= row < len(self.workflow.steps):
            item = self.list_widget.item(row)
            if item is not None:
                self._syncing_items = True
                self.list_widget.blockSignals(True)
                try:
                    self._configure_item(item, row, self.workflow.steps[row])
                finally:
                    self.list_widget.blockSignals(False)
                    self._syncing_items = False

    def refresh_list(self, *, select_row: int | None = None) -> None:
        prev = self.list_widget.currentRow() if select_row is None else select_row
        self._syncing_items = True
        self.list_widget.blockSignals(True)
        try:
            self.list_widget.clear()
            for idx, step in enumerate(self.workflow.steps):
                item = QListWidgetItem()
                self._configure_item(item, idx, step)
                self.list_widget.addItem(item)
        finally:
            self.list_widget.blockSignals(False)
            self._syncing_items = False
        if self.workflow.steps:
            target_row = max(0, min(prev if prev >= 0 else 0, len(self.workflow.steps) - 1))
            self.list_widget.setCurrentRow(target_row)
            self.step_selected.emit(target_row)
        else:
            self.step_selected.emit(-1)

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._syncing_items:
            return
        row = self.list_widget.row(item)
        if not (0 <= row < len(self.workflow.steps)):
            return
        new_enabled = item.checkState() == Qt.CheckState.Checked
        step = self.workflow.steps[row]
        if step.enabled == new_enabled:
            return
        step.enabled = new_enabled
        self.update_step_label(row)
        self.step_enabled_changed.emit(row, new_enabled)
        self.steps_changed.emit()

    def _on_add_step(self) -> None:
        key = self.template_combo.currentData() or "click"
        self.insert_step_template(key)

    def _on_insert_wait(self) -> None:
        self.insert_step_template("wait_fixed")

    def insert_step_template(self, key: str) -> None:
        step = create_default_step(key)
        row = self.list_widget.currentRow()
        insert_idx = len(self.workflow.steps) if row < 0 else row + 1
        self.workflow.steps.insert(insert_idx, step)
        self.refresh_list(select_row=insert_idx)
        self.steps_changed.emit()

    def _move_selected(self, delta: int) -> None:
        row = self.list_widget.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if not (0 <= new_row < len(self.workflow.steps)):
            return
        self.workflow.steps[row], self.workflow.steps[new_row] = (
            self.workflow.steps[new_row],
            self.workflow.steps[row],
        )
        self.refresh_list(select_row=new_row)
        self.steps_changed.emit()

    def _on_duplicate(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self.workflow.steps)):
            return
        cloned = self.workflow.steps[row].model_copy(deep=True)
        self.workflow.steps.insert(row + 1, cloned)
        self.refresh_list(select_row=row + 1)
        self.steps_changed.emit()

    def _on_toggle_enabled(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self.workflow.steps)):
            return
        new_enabled = not self.workflow.steps[row].enabled
        self.workflow.steps[row].enabled = new_enabled
        self.update_step_label(row)
        self.step_enabled_changed.emit(row, new_enabled)
        self.steps_changed.emit()

    def _on_delete(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self.workflow.steps)):
            return
        del self.workflow.steps[row]
        self.refresh_list(select_row=min(row, len(self.workflow.steps) - 1))
        self.steps_changed.emit()

    def _on_test_single(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.workflow.steps):
            self.run_single_step_requested.emit(row)
