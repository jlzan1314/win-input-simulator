from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from win_input_sim.core.models import (
    InputMode,
    MouseMoveRecordMode,
    RecordingOptions,
    WindowTarget,
    Workflow,
)
from win_input_sim.gui.widgets.step_editor import format_step_summary
from win_input_sim.recorder.codegen import PythonScriptGenerator
from win_input_sim.recorder.session import RecorderSession


class RecordingOptionsDialog(QDialog):
    """Configure recording options before starting a recording session."""

    def __init__(
        self,
        initial: RecordingOptions,
        *,
        default_target: WindowTarget | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("脚本录制配置")
        self.setMinimumWidth(420)
        self._default_target = default_target

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.move_combo = QComboBox()
        self.move_combo.addItem(
            "仅记录点击起终点与拖拽（推荐）", MouseMoveRecordMode.ENDPOINTS_AND_DRAG.value
        )
        self.move_combo.addItem(
            "按时间与位移抽稀记录鼠标轨迹", MouseMoveRecordMode.SAMPLED_PATH.value
        )
        self.move_combo.addItem("不记录鼠标移动轨迹", MouseMoveRecordMode.NONE.value)
        idx = self.move_combo.findData(initial.record_mouse_move.value)
        if idx >= 0:
            self.move_combo.setCurrentIndex(idx)
        form.addRow("鼠标轨迹录制:", self.move_combo)

        self.rec_kbd_chk = QCheckBox("录制键盘按键与组合键")
        self.rec_kbd_chk.setChecked(initial.record_keyboard)
        form.addRow(self.rec_kbd_chk)

        self.merge_hk_chk = QCheckBox("自动归并 Ctrl/Alt/Shift/Win 组合键")
        self.merge_hk_chk.setChecked(initial.merge_hotkeys)
        form.addRow(self.merge_hk_chk)

        target_text = (
            default_target.summary()
            if (default_target and not default_target.is_empty())
            else "未绑定"
        )
        self.use_target_chk = QCheckBox(
            f"绑定设置界面默认目标窗口（客户区相对坐标）：{target_text}"
        )
        self.use_target_chk.setEnabled(default_target is not None and not default_target.is_empty())
        self.use_target_chk.setChecked(default_target is not None and not default_target.is_empty())
        form.addRow(self.use_target_chk)

        self.min_delay_spin = QSpinBox()
        self.min_delay_spin.setRange(0, 10000)
        self.min_delay_spin.setValue(initial.min_delay_ms)
        self.min_delay_spin.setSuffix(" ms")
        form.addRow("最小延时记录阈值:", self.min_delay_spin)

        self.minimize_main_chk = QCheckBox("开始录制时自动最小化主窗口")
        self.minimize_main_chk.setChecked(True)
        form.addRow(self.minimize_main_chk)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("开始录制")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def build_options(self, *, ignore_app_hwnd: int | None = None) -> RecordingOptions:
        use_target = self.use_target_chk.isChecked() and self._default_target is not None
        return RecordingOptions(
            record_mouse_move=MouseMoveRecordMode(self.move_combo.currentData()),
            record_keyboard=self.rec_kbd_chk.isChecked(),
            merge_hotkeys=self.merge_hk_chk.isChecked(),
            min_delay_ms=self.min_delay_spin.value(),
            ignore_injected=True,
            ignore_app_hwnd=ignore_app_hwnd,
            target_window=self._default_target if use_target else None,
            backend_mode=(InputMode.WINDOW_MESSAGE if use_target else InputMode.SYSTEM_SEND_INPUT),
        )


class MiniRecorderBar(QWidget):
    """Always-on-top compact floating recording control bar."""

    stop_requested = Signal()
    pause_toggled = Signal(bool)

    def __init__(self, session: RecorderSession, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.setWindowTitle("正在录制 - win-sim")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        self.status_lbl = QLabel("● 录制中 | 0.0s | 0 事件")
        layout.addWidget(self.status_lbl)

        self.pause_btn = QPushButton("暂停")
        self.pause_btn.clicked.connect(self._on_toggle_pause)
        layout.addWidget(self.pause_btn)

        self.stop_btn = QPushButton("停止并生成")
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        layout.addWidget(self.stop_btn)

        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._refresh_stats)
        self._timer.start()

    def _refresh_stats(self) -> None:
        state = "已暂停" if self.session.is_paused else "● 录制中"
        secs = self.session.elapsed_ms() / 1000.0
        cnt = self.session.event_count
        self.status_lbl.setText(f"{state} | {secs:.1f}s | {cnt} 事件")

    def _on_toggle_pause(self) -> None:
        if self.session.is_paused:
            self.session.resume()
            self.pause_btn.setText("暂停")
            self.pause_toggled.emit(False)
        else:
            self.session.pause()
            self.pause_btn.setText("继续")
            self.pause_toggled.emit(True)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)


class RecordingPreviewDialog(QDialog):
    """Preview & trim recorded steps before inserting into workflow or exporting .py."""

    def __init__(self, workflow: Workflow, raw_count: int, parent=None) -> None:
        super().__init__(parent)
        self.workflow = workflow.model_copy(deep=True)
        self.setWindowTitle("录制结果预览与清理")
        self.setMinimumSize(540, 400)

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                f"共捕获 {raw_count} 条原始事件，已归并为 {len(self.workflow.steps)} 个编排步骤。"
                "可删除误录步骤后再插入当前流程或导出独立 Python 脚本："
            )
        )

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)
        self._refresh()

        btn_row = QHBoxLayout()
        del_btn = QPushButton("删除选中步骤")
        del_btn.clicked.connect(self._on_delete_step)
        btn_row.addWidget(del_btn)

        export_btn = QPushButton("导出独立 .py 脚本")
        export_btn.clicked.connect(self._on_export_py)
        btn_row.addWidget(export_btn)

        btn_row.addStretch(1)
        cancel_btn = QPushButton("放弃")
        cancel_btn.clicked.connect(self.reject)
        insert_btn = QPushButton("插入当前编排")
        insert_btn.setDefault(True)
        insert_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(insert_btn)
        layout.addLayout(btn_row)

    def _refresh(self) -> None:
        self.list_widget.clear()
        for idx, step in enumerate(self.workflow.steps):
            self.list_widget.addItem(QListWidgetItem(format_step_summary(idx, step)))

    def _on_delete_step(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.workflow.steps):
            del self.workflow.steps[row]
            self._refresh()

    def _on_export_py(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出独立 Python 脚本", "recorded_flow.py", "Python (*.py)"
        )
        if not path:
            return
        code = PythonScriptGenerator().generate(self.workflow)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(code)
        QMessageBox.information(self, "导出成功", f"已导出 Python 脚本至：\n{path}")
