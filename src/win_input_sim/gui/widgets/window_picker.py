from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from win_input_sim.backends.base import InputBackend
from win_input_sim.backends.win32 import window as win_window
from win_input_sim.core.models import CoordSpace, WindowInfo


class WindowPickerDialog(QDialog):
    """Live crosshair window & coordinate inspector.

    On Windows, polls real cursor + WindowFromPoint; on non-Windows, provides
    cursor tracking with the mock backend windows for cross-platform testing.
    """

    window_picked = Signal(object)  # WindowInfo
    coord_picked = Signal(int, int, object)  # (x, y, CoordSpace)

    def __init__(self, backend: InputBackend, parent=None) -> None:
        super().__init__(parent)
        self.backend = backend
        self.setWindowTitle("窗口与坐标实时拾取器")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(420)

        self._frozen = False
        self._last_screen = (0, 0)
        self._last_client = (0, 0)
        self._last_window: WindowInfo | None = None

        layout = QVBoxLayout(self)
        tip = QLabel(
            "将鼠标移动到目标窗口或坐标处，点击「锁定当前位置」或按空格键冻结，"
            "然后一键回填到设置界面目标窗口或当前编排步骤："
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        form = QFormLayout()
        self.screen_lbl = QLabel("(0, 0)")
        self.client_lbl = QLabel("(0, 0)")
        self.hwnd_lbl = QLabel("-")
        self.title_lbl = QLabel("-")
        self.class_lbl = QLabel("-")
        self.proc_lbl = QLabel("-")

        form.addRow("屏幕坐标:", self.screen_lbl)
        form.addRow("窗口客户区坐标:", self.client_lbl)
        form.addRow("HWND:", self.hwnd_lbl)
        form.addRow("窗口标题:", self.title_lbl)
        form.addRow("窗口类名:", self.class_lbl)
        form.addRow("进程名:", self.proc_lbl)
        layout.addLayout(form)

        row1 = QHBoxLayout()
        self.freeze_btn = QPushButton("锁定 / 解锁 (Space)")
        self.freeze_btn.clicked.connect(self._toggle_freeze)
        row1.addWidget(self.freeze_btn)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.apply_win_btn = QPushButton("回填到设置界面目标窗口")
        self.apply_win_btn.clicked.connect(self._on_apply_window)
        self.apply_screen_btn = QPushButton("回填屏幕坐标到当前步骤")
        self.apply_screen_btn.clicked.connect(lambda: self._emit_coord(CoordSpace.SCREEN_ABSOLUTE))
        self.apply_client_btn = QPushButton("回填客户区坐标到当前步骤")
        self.apply_client_btn.clicked.connect(lambda: self._emit_coord(CoordSpace.WINDOW_CLIENT))
        row2.addWidget(self.apply_win_btn)
        row2.addWidget(self.apply_screen_btn)
        row2.addWidget(self.apply_client_btn)
        layout.addLayout(row2)

        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self._poll()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._toggle_freeze()
            return
        super().keyPressEvent(event)

    def _toggle_freeze(self) -> None:
        self._frozen = not self._frozen
        self.freeze_btn.setText(
            "已锁定 - 点击解锁 (Space)" if self._frozen else "锁定 / 解锁 (Space)"
        )

    def _poll(self) -> None:
        if self._frozen:
            return
        pt = QCursor.pos()
        sx, sy = pt.x(), pt.y()
        self._last_screen = (sx, sy)

        win: WindowInfo | None = None
        if sys.platform == "win32" and not self.backend.capabilities.is_dry_run:
            try:
                win = win_window.window_from_point(sx, sy)
            except Exception:
                win = None
        else:
            wins = self.backend.list_windows()
            win = wins[0] if wins else None

        self._last_window = win
        if win is not None:
            cx = sx - win.client_origin[0]
            cy = sy - win.client_origin[1]
            self._last_client = (cx, cy)
            self.hwnd_lbl.setText(hex(win.hwnd))
            self.title_lbl.setText(win.title or "(无标题)")
            self.class_lbl.setText(win.class_name)
            self.proc_lbl.setText(f"{win.process_name} (PID={win.pid})")
        else:
            self._last_client = (sx, sy)
            self.hwnd_lbl.setText("-")
            self.title_lbl.setText("-")
            self.class_lbl.setText("-")
            self.proc_lbl.setText("-")

        self.screen_lbl.setText(f"({sx}, {sy})")
        self.client_lbl.setText(f"({self._last_client[0]}, {self._last_client[1]})")

    def _on_apply_window(self) -> None:
        if self._last_window is not None:
            self.window_picked.emit(self._last_window)
            self.accept()

    def _emit_coord(self, space: CoordSpace) -> None:
        x, y = self._last_client if space == CoordSpace.WINDOW_CLIENT else self._last_screen
        self.coord_picked.emit(x, y, space)
        self.accept()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
