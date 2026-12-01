from __future__ import annotations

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
from win_input_sim.core.models import CoordSpace


class WindowPickerDialog(QDialog):
    """Pure screen-coordinate picker using QCursor.pos() only (never probes windows/processes)."""

    coord_picked = Signal(int, int, object)  # x, y, CoordSpace

    def __init__(self, backend: InputBackend, parent=None) -> None:
        super().__init__(parent)
        self.backend = backend
        self._frozen = False
        self._last_screen: tuple[int, int] = (0, 0)

        self.setWindowTitle("屏幕坐标拾取器")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.resize(380, 170)

        layout = QVBoxLayout(self)
        tip = QLabel(
            "移动鼠标到目标位置，按 <b>Space 空格键</b> 锁定坐标，然后点击下方按钮回填。<br>"
            "<small>仅读取鼠标屏幕坐标，不对任何进程或窗口做探测。</small>"
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        form = QFormLayout()
        self.screen_lbl = QLabel("(0, 0)")
        form.addRow("当前屏幕坐标:", self.screen_lbl)
        layout.addLayout(form)

        row1 = QHBoxLayout()
        self.freeze_btn = QPushButton("锁定 / 解锁 (Space)")
        self.freeze_btn.clicked.connect(self._toggle_freeze)
        row1.addWidget(self.freeze_btn)

        self.apply_screen_btn = QPushButton("回填屏幕坐标到当前步骤")
        self.apply_screen_btn.setProperty("role", "primary")
        self.apply_screen_btn.clicked.connect(lambda: self._emit_coord(CoordSpace.SCREEN_ABSOLUTE))
        row1.addWidget(self.apply_screen_btn)
        layout.addLayout(row1)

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
        self._last_screen = (pt.x(), pt.y())
        self.screen_lbl.setText(f"({pt.x()}, {pt.y()})")

    def _emit_coord(self, space: CoordSpace) -> None:
        x, y = self._last_screen
        self.coord_picked.emit(x, y, space)
        self.accept()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
