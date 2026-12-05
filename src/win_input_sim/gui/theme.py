from __future__ import annotations

import sys
from pathlib import Path

_BASE_FLUENT_LIGHT_QSS = """
QWidget {
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 13px;
    color: #1f2328;
}

QMainWindow, QDialog {
    background-color: #f5f7fa;
}

QToolBar {
    background-color: #ffffff;
    border-bottom: 1px solid #e2e6ec;
    spacing: 6px;
    padding: 6px 10px;
}

QTabWidget::pane {
    border: 1px solid #dfe4ea;
    border-radius: 8px;
    background-color: #ffffff;
    padding: 6px;
}

QTabBar::tab {
    background-color: #edf0f5;
    border: 1px solid #dfe4ea;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 16px;
    margin-right: 4px;
    color: #4b5563;
}

QTabBar::tab:selected {
    background-color: #ffffff;
    color: #0067c0;
    font-weight: 600;
}

QTabBar[role="scheme_tabs"]::tab {
    background-color: #f3f5f8;
    border: 1px solid #d7dde6;
    border-radius: 6px;
    padding: 5px 12px;
    margin-right: 6px;
    color: #374151;
}

QTabBar[role="scheme_tabs"]::tab:selected {
    background-color: #e8f1fb;
    border-color: #0067c0;
    color: #005aa8;
    font-weight: 600;
}

QGroupBox {
    background-color: #ffffff;
    border: 1px solid #e2e6ec;
    border-radius: 8px;
    margin-top: 12px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
    color: #1f2328;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #0067c0;
}

QPushButton {
    background-color: #ffffff;
    border: 1px solid #cfd6e0;
    border-radius: 6px;
    padding: 5px 12px;
    min-height: 22px;
}

QPushButton:hover {
    background-color: #f0f4f9;
    border-color: #9eb3cc;
}

QPushButton:pressed {
    background-color: #e4ebf4;
}

QPushButton:disabled {
    color: #9ca3af;
    background-color: #f3f4f6;
    border-color: #e5e7eb;
}

QPushButton[role="primary"] {
    background-color: #0067c0;
    color: #ffffff;
    border: 1px solid #005aa8;
    font-weight: 600;
}

QPushButton[role="primary"]:hover {
    background-color: #005aa8;
}

QPushButton[role="danger"] {
    background-color: #c42b1c;
    color: #ffffff;
    border: 1px solid #a82315;
    font-weight: 600;
}

QPushButton[role="danger"]:hover {
    background-color: #a82315;
}

QPushButton[role="danger"]:disabled {
    background-color: #f3d6d3;
    border-color: #e6c1bd;
    color: #ffffff;
}

QPushButton[role="success"] {
    background-color: #107c10;
    color: #ffffff;
    border: 1px solid #0d680d;
    font-weight: 600;
}

QPushButton[role="success"]:hover {
    background-color: #0d680d;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #cfd6e0;
    border-radius: 6px;
    padding: 4px 8px;
}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {
    border: 1px solid #0067c0;
}

QTableWidget, QListWidget {
    background-color: #ffffff;
    border: 1px solid #dfe4ea;
    border-radius: 6px;
    alternate-background-color: #f8fafc;
    selection-background-color: #dbeafe;
    selection-color: #1e3a8a;
}

QListWidget::item {
    padding: 4px 6px;
}

QHeaderView::section {
    background-color: #f3f5f8;
    border: none;
    border-bottom: 1px solid #dfe4ea;
    padding: 6px 8px;
    font-weight: 600;
    color: #374151;
}

QFrame[card="banner_ok"] {
    background-color: #ecfdf5;
    border: 1px solid #a7f3d0;
    border-radius: 8px;
    padding: 8px 12px;
}

QFrame[card="banner_warn"] {
    background-color: #fffbeb;
    border: 1px solid #fde68a;
    border-radius: 8px;
    padding: 8px 12px;
}

QFrame[card="banner_neutral"] {
    background-color: #f3f5f8;
    border: 1px solid #dfe4ea;
    border-radius: 8px;
    padding: 8px 12px;
}

QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #e2e6ec;
}
"""


def _resolve_gui_assets_dir() -> Path:
    local_dir = Path(__file__).resolve().parent / "assets"
    if local_dir.is_dir():
        return local_dir
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_dir = Path(meipass) / "win_input_sim" / "gui" / "assets"
        if frozen_dir.is_dir():
            return frozen_dir
    return local_dir


def build_fluent_light_qss() -> str:
    """Build the full application stylesheet with explicit spinbox/combo subcontrol styling.

    On Windows 11 with PySide6 6.7+, Qt's default ``windows11`` style lays out QSpinBox
    up/down buttons horizontally and loses arrow glyphs once QSS overrides borders.
    Explicitly styling the subcontrols and binding bundled PNG chevrons guarantees
    consistent, crisp controls across Windows 10/11, PySide6 versions, and frozen builds.
    """
    assets_dir = _resolve_gui_assets_dir()
    up_icon = assets_dir / "chevron_up.png"
    down_icon = assets_dir / "chevron_down.png"
    up_disabled_icon = assets_dir / "chevron_up_disabled.png"
    down_disabled_icon = assets_dir / "chevron_down_disabled.png"

    parts = [
        _BASE_FLUENT_LIGHT_QSS,
        """
QSpinBox, QDoubleSpinBox {
    padding: 4px 26px 4px 8px;
    min-height: 20px;
}

QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    border: none;
    border-left: 1px solid #e2e6ec;
    border-bottom: 1px solid #eef1f5;
    border-top-right-radius: 5px;
    background-color: #f8fafc;
    margin: 1px 1px 0px 0px;
}

QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    border: none;
    border-left: 1px solid #e2e6ec;
    border-bottom-right-radius: 5px;
    background-color: #f8fafc;
    margin: 0px 1px 1px 0px;
}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: #e8f0fe;
}

QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {
    background-color: #dbeafe;
}

QComboBox {
    padding: 4px 28px 4px 8px;
    min-height: 20px;
}

QComboBox::drop-down {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    border-left: 1px solid #e2e6ec;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
    background-color: #f8fafc;
    margin: 1px 1px 1px 0px;
}

QComboBox::drop-down:hover {
    background-color: #e8f0fe;
}

QComboBox::drop-down:pressed {
    background-color: #dbeafe;
}
""",
    ]

    if up_icon.is_file() and down_icon.is_file():
        up_url = up_icon.as_posix().replace('"', '\\"')
        down_url = down_icon.as_posix().replace('"', '\\"')
        up_dis_url = (
            up_disabled_icon.as_posix().replace('"', '\\"')
            if up_disabled_icon.is_file()
            else up_url
        )
        down_dis_url = (
            down_disabled_icon.as_posix().replace('"', '\\"')
            if down_disabled_icon.is_file()
            else down_url
        )
        parts.append(
            f"""
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{up_url}");
    width: 10px;
    height: 10px;
}}

QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::up-arrow:off, QDoubleSpinBox::up-arrow:off {{
    image: url("{up_dis_url}");
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{down_url}");
    width: 10px;
    height: 10px;
}}

QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled,
QSpinBox::down-arrow:off, QDoubleSpinBox::down-arrow:off {{
    image: url("{down_dis_url}");
}}

QComboBox::down-arrow {{
    image: url("{down_url}");
    width: 12px;
    height: 12px;
}}

QComboBox::down-arrow:disabled {{
    image: url("{down_dis_url}");
}}
"""
        )

    return "".join(parts)


FLUENT_LIGHT_QSS = build_fluent_light_qss()
