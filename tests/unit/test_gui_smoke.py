from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from win_input_sim.backends.win32.uac import AdminStatus
from win_input_sim.core.config import load_app_config
from win_input_sim.core.models import InputMode
from win_input_sim.gui.main_window import MainWindow
from win_input_sim.gui.theme import FLUENT_LIGHT_QSS
from win_input_sim.gui.widgets.admin_dialog import AdminElevationDialog


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    app.setStyleSheet(FLUENT_LIGHT_QSS)
    return app


def test_admin_elevation_dialog_controls() -> None:
    _get_qapp()
    status = AdminStatus(
        is_admin=False,
        platform="win32",
        can_elevate=True,
        message="需要管理员权限",
    )
    dlg = AdminElevationDialog(status)
    assert dlg.relaunch_btn.isEnabled() is True
    assert dlg.suppress_future_prompts is False
    dlg.dont_ask_checkbox.setChecked(True)
    assert dlg.suppress_future_prompts is True
    dlg.close()


def test_main_window_friendly_settings_visual_editor_and_templates(tmp_path: Path) -> None:
    app = _get_qapp()
    cfg_path = tmp_path / "app_config.json"

    win = MainWindow(dry_run=True, config_path=cfg_path)
    # 1. Verify settings panel populated mock windows
    assert win.settings_panel.window_table.rowCount() >= 3

    # 2. Double-click first window row in Settings to immediately bind & auto-save
    win.settings_panel._on_table_double_clicked(0, 0)
    app.processEvents()

    # 3. Switch mode radio to WINDOW_MESSAGE & speed to 2.0x -> auto-saved
    win.settings_panel.radio_message.setChecked(True)
    win.settings_panel.speed_spin.setValue(2.0)
    app.processEvents()

    reloaded = load_app_config(cfg_path)
    assert reloaded.default_target is not None
    assert reloaded.default_target.process_name == "notepad.exe"
    assert reloaded.default_mode == InputMode.WINDOW_MESSAGE
    assert reloaded.delay_policy.speed_scale == 2.0
    assert "notepad.exe" in win.target_status_lbl.text()

    # 4. Load quick-start template and verify visual PropertyPanel loads without showing JSON
    win.load_preset_template("click_and_type")
    app.processEvents()
    assert len(win.workflow.steps) == 3
    assert win.property_panel.isEnabled() is True
    assert win.property_panel.json_box.isVisible() is False

    # Select each step to ensure visual form builder works for Click/Wait/TypeText
    for row in range(len(win.workflow.steps)):
        win.step_editor.list_widget.setCurrentRow(row)
        app.processEvents()
        assert win.property_panel.specific_layout.rowCount() >= 2

    # 5. Run workflow in dry-run worker thread and wait for completion
    win.start_workflow()
    assert win._run_worker is not None
    assert win._run_worker.wait(5000)
    app.processEvents()
    assert "执行完成" in win.log_console.toPlainText()

    win.close()
