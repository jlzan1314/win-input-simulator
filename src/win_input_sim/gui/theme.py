from __future__ import annotations

FLUENT_LIGHT_QSS = """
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
