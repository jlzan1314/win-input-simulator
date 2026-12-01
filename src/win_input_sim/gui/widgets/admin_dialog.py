from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from win_input_sim.backends.win32.uac import AdminStatus


class AdminElevationDialog(QDialog):
    """Startup prompt advising user to run as Windows Administrator when needed."""

    RESULT_RELAUNCH = 100
    RESULT_CONTINUE = 101

    def __init__(self, status: AdminStatus, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("管理员权限启动提示")
        self.setModal(True)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title_lbl = QLabel("<b>建议以超级管理员身份启动 win-input-simulator</b>")
        layout.addWidget(title_lbl)

        desc = QLabel(
            f"{status.message}\n\n"
            "• 向管理员权限运行的目标窗口发送后台消息（PostMessage/SendMessage）\n"
            "• 启用 Windows 全局低级钩子脚本录制（WH_MOUSE_LL / WH_KEYBOARD_LL）\n"
            "• 在高权限前台窗口中稳定触发全局急停热键（RegisterHotKey）\n\n"
            "注：本工具严格仅使用 Windows 标准公开 API，不做任何进程注入或驱动修改。"
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        self.dont_ask_checkbox = QCheckBox("下次启动不再提示（可随时在「设置」界面重新开启）")
        layout.addWidget(self.dont_ask_checkbox)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.continue_btn = QPushButton("以普通权限继续运行")
        self.continue_btn.clicked.connect(self._on_continue)
        btn_row.addWidget(self.continue_btn)

        self.relaunch_btn = QPushButton("以管理员身份重新启动 (UAC)")
        self.relaunch_btn.setDefault(True)
        self.relaunch_btn.setEnabled(status.can_elevate)
        self.relaunch_btn.clicked.connect(self._on_relaunch)
        btn_row.addWidget(self.relaunch_btn)

        layout.addLayout(btn_row)
        self.choice = self.RESULT_CONTINUE

    @property
    def suppress_future_prompts(self) -> bool:
        return self.dont_ask_checkbox.isChecked()

    def _on_relaunch(self) -> None:
        self.choice = self.RESULT_RELAUNCH
        self.done(self.RESULT_RELAUNCH)

    def _on_continue(self) -> None:
        self.choice = self.RESULT_CONTINUE
        self.done(self.RESULT_CONTINUE)
