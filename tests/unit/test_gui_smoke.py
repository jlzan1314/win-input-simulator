from __future__ import annotations

import os
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QPushButton

from win_input_sim import __version__
from win_input_sim.backends.win32.uac import AdminStatus
from win_input_sim.core.config import load_app_config
from win_input_sim.core.models import ClickStep, InputMode, KeyStep, MouseButton, WaitStep
from win_input_sim.gui.main_window import MainWindow
from win_input_sim.gui.theme import FLUENT_LIGHT_QSS
from win_input_sim.gui.widgets.admin_dialog import AdminElevationDialog
from win_input_sim.gui.widgets.property_panel import extract_key_code
from win_input_sim.gui.widgets.recorder_bar import RecordingPreviewDialog
from win_input_sim.orchestrator.engine import ExecutionResult, WorkflowEngine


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
    # 0. Verify title is 点击器 and version info is shown in both window title and status bar
    assert win.windowTitle() == f"点击器 v{__version__}"
    assert f"v{__version__}" in win.version_lbl.text()

    # 1. Settings does NOT auto-scan on startup; manual refresh populates click-style combo & table
    assert win.settings_panel.process_table.columnCount() == 3
    assert win.settings_panel.process_table.rowCount() == 0
    assert win.settings_panel.window_combo.count() == 0
    for removed_attr in ("highlight_btn", "test_conn_btn", "pick_btn", "bind_btn", "child_combo"):
        assert not hasattr(win.settings_panel, removed_attr)

    win.settings_panel.refresh_btn.click()
    app.processEvents()
    assert win.settings_panel.process_table.rowCount() >= 3
    assert win.settings_panel.window_combo.count() >= 3
    # Verify exact click format: "{title}  [PID {pid}, HWND 0x{hwnd:08X}]"
    first_combo_text = win.settings_panel.window_combo.itemText(0)
    assert "[PID " in first_combo_text and ", HWND 0x" in first_combo_text

    # 1b. Pure-memory search by window title, multi-keyword, and PID
    win.settings_panel.search_edit.setText("记事本")
    app.processEvents()
    assert win.settings_panel.process_table.rowCount() == 1
    assert win.settings_panel.window_combo.count() == 1
    assert "记事本" in win.settings_panel.process_table.item(0, 0).text()

    win.settings_panel.search_edit.setText("目标 Demo")
    app.processEvents()
    assert win.settings_panel.process_table.rowCount() == 1
    assert "DemoApp" in win.settings_panel.process_table.item(0, 0).text()

    win.settings_panel.search_edit.setText("4120")
    app.processEvents()
    assert win.settings_panel.process_table.rowCount() == 1

    win.settings_panel.search_edit.clear()
    app.processEvents()
    assert win.settings_panel.process_table.rowCount() >= 3

    # 2. Click notepad window row in Settings to record HWND only (click-identical) & auto-save
    notepad_row = next(
        r
        for r in range(win.settings_panel.process_table.rowCount())
        if "记事本" in win.settings_panel.process_table.item(r, 0).text()
    )
    first_hwnd = int(win.settings_panel.process_table.item(notepad_row, 2).text(), 16)
    win.settings_panel._on_table_row_selected(notepad_row, 0)
    app.processEvents()

    # 3. Switch mode radio to WINDOW_MESSAGE & speed to 2.0x -> auto-saved
    win.settings_panel.radio_message.setChecked(True)
    win.settings_panel.speed_spin.setValue(2.0)
    app.processEvents()

    reloaded = load_app_config(cfg_path)
    assert reloaded.default_target is not None
    assert reloaded.default_target.hwnd == first_hwnd
    assert reloaded.default_target.pid is None
    assert reloaded.default_target.process_name is None
    assert reloaded.default_mode == InputMode.WINDOW_MESSAGE
    assert reloaded.delay_policy.speed_scale == 2.0
    assert "记事本" in win.target_status_lbl.text()

    # Clear selection returns to global mode
    win.settings_panel._on_clear_window()
    app.processEvents()
    assert load_app_config(cfg_path).default_target is None
    # Re-select via click-style combo so dry-run WINDOW_MESSAGE workflow below resolves target
    win.settings_panel._on_table_row_selected(notepad_row, 0)
    app.processEvents()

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

    # 5. Run workflow via merged toggle button in dry-run worker and verify state reset
    assert not hasattr(win, "pause_btn")
    assert not hasattr(win, "stop_btn")
    assert win.config.failsafe_config.run_toggle_hotkey == "f10"
    assert win.run_btn.text() == "▶ 运行流程 (F10)"
    assert win.run_btn.property("role") == "success"

    win.run_btn.click()
    assert win._run_worker is not None
    assert win.run_btn.text() == "■ 停止流程 (F10)"
    assert win.run_btn.property("role") == "danger"
    assert win._run_worker.wait(5000)
    app.processEvents()
    assert "执行完成" in win.log_console.toPlainText()
    assert win.run_btn.text() == "▶ 运行流程 (F10)"
    assert win.run_btn.property("role") == "success"
    assert win.run_btn.isEnabled() is True

    win.close()


def test_selecting_key_and_mouse_button_does_not_crash_and_supports_search(
    tmp_path: Path,
) -> None:
    app = _get_qapp()
    win = MainWindow(dry_run=True, config_path=tmp_path / "cfg.json")

    # Add a KeyStep and a ClickStep
    win.workflow.steps = [
        KeyStep(name="按键步骤", key="enter"),
        ClickStep(name="点击步骤", button=MouseButton.LEFT),
    ]
    win.step_editor.refresh_list(select_row=0)
    app.processEvents()

    # Locate the searchable key QComboBox inside PropertyPanel
    combos = win.property_panel.specific_box.findChildren(QComboBox)
    assert len(combos) >= 1
    key_cb = combos[0]
    assert key_cb.completer() is not None

    # Change key by selecting another index and by typing Chinese alias search
    f5_idx = key_cb.findData("f5")
    assert f5_idx >= 0
    key_cb.setCurrentIndex(f5_idx)
    app.processEvents()

    # Regression check: combo box must NOT have been destroyed during signal handling
    assert key_cb.currentData() == "f5"
    assert isinstance(win.workflow.steps[0], KeyStep)
    assert win.workflow.steps[0].key == "f5"
    assert "f5" in win.step_editor.list_widget.item(0).text()

    # Search by Chinese name ("空格" -> "space")
    key_cb.setCurrentText("空格")
    app.processEvents()
    assert extract_key_code(key_cb, default="enter") == "space"
    assert win.workflow.steps[0].key == "space"

    # Switch to ClickStep and change mouse button combo (must not crash)
    win.step_editor.list_widget.setCurrentRow(1)
    app.processEvents()
    click_combos = win.property_panel.specific_box.findChildren(QComboBox)
    btn_cb = next(c for c in click_combos if c.findData(MouseButton.RIGHT.value) >= 0)
    btn_cb.setCurrentIndex(btn_cb.findData(MouseButton.RIGHT.value))
    app.processEvents()
    assert isinstance(win.workflow.steps[1], ClickStep)
    assert win.workflow.steps[1].button == MouseButton.RIGHT

    win.close()


def test_gui_workflow_loop_controls_combo_preset_and_quick_wait(tmp_path: Path) -> None:
    app = _get_qapp()
    win = MainWindow(dry_run=True, config_path=tmp_path / "cfg.json")

    # Load combo_loop preset: F1 -> IntervalClick -> Wait -> F12 with loop_count=0 (infinite)
    win.load_preset_template("combo_loop")
    app.processEvents()
    assert len(win.workflow.steps) == 4
    assert win.workflow.loop_count == 0
    assert win.wf_loop_spin.value() == 0
    assert win.workflow.loop_gap_ms == 500
    assert win.wf_loop_gap_spin.value() == 500

    # Insert a wait step right after step 0 using the "+ 插入间隔" button
    win.step_editor.list_widget.setCurrentRow(0)
    win.step_editor.quick_wait_btn.click()
    app.processEvents()
    assert len(win.workflow.steps) == 5
    assert win.workflow.steps[1].type == "wait"

    # Change workflow loop count to 2 and run in dry-run worker
    win.wf_loop_spin.setValue(2)
    win.wf_loop_gap_spin.setValue(0)
    app.processEvents()
    assert win.workflow.loop_count == 2
    assert win.workflow.loop_gap_ms == 0

    win.close()


def test_theme_includes_explicit_spinbox_and_combobox_arrows() -> None:
    assert "QSpinBox::up-button" in FLUENT_LIGHT_QSS
    assert "QSpinBox::down-button" in FLUENT_LIGHT_QSS
    assert "QSpinBox::up-arrow" in FLUENT_LIGHT_QSS
    assert "QSpinBox::down-arrow" in FLUENT_LIGHT_QSS
    assert "QComboBox::drop-down" in FLUENT_LIGHT_QSS
    assert "QComboBox::down-arrow" in FLUENT_LIGHT_QSS
    assert "chevron_up.png" in FLUENT_LIGHT_QSS
    assert "chevron_down.png" in FLUENT_LIGHT_QSS


def test_merged_run_stop_button_stops_active_workflow(tmp_path: Path, monkeypatch) -> None:
    app = _get_qapp()
    started = threading.Event()

    def _blocking_run(self: WorkflowEngine, workflow, *, speed_scale=None) -> ExecutionResult:
        started.set()
        while not self.control.is_cancelled:
            time.sleep(0.01)
        return ExecutionResult(
            workflow_name=workflow.name,
            status="cancelled",
            steps_executed=0,
            steps_skipped=0,
            rounds_completed=0,
            elapsed_ms=10.0,
        )

    monkeypatch.setattr(WorkflowEngine, "run", _blocking_run)

    win = MainWindow(dry_run=True, config_path=tmp_path / "cfg.json")
    assert not hasattr(win, "pause_btn")
    assert not hasattr(win, "stop_btn")

    win.workflow.steps = [WaitStep(name="长延时", ms=5000)]
    win.step_editor.refresh_list()

    win.run_btn.click()
    assert started.wait(2.0)
    assert win._run_worker is not None
    assert win._run_worker.isRunning() is True
    assert win.run_btn.text() == "■ 停止流程 (F10)"
    assert win.run_btn.property("role") == "danger"

    # Clicking the same button again stops the active workflow
    win.run_btn.click()
    assert win._run_worker.wait(5000)
    app.processEvents()

    assert win.run_btn.text() == "▶ 运行流程 (F10)"
    assert win.run_btn.property("role") == "success"
    assert win.run_btn.isEnabled() is True
    assert "急停信号" in win.log_console.toPlainText()

    win.close()


def test_global_run_toggle_hotkey_default_f10_update_and_dedup(tmp_path: Path, monkeypatch) -> None:
    app = _get_qapp()
    started = threading.Event()

    def _blocking_run(self: WorkflowEngine, workflow, *, speed_scale=None) -> ExecutionResult:
        started.set()
        while not self.control.is_cancelled:
            time.sleep(0.01)
        return ExecutionResult(
            workflow_name=workflow.name,
            status="cancelled",
            steps_executed=0,
            steps_skipped=0,
            rounds_completed=0,
            elapsed_ms=10.0,
        )

    monkeypatch.setattr(WorkflowEngine, "run", _blocking_run)

    cfg_path = tmp_path / "cfg.json"
    # Pre-seed an existing config whose emergency_hotkey is already "f10"
    cfg_path.write_text(
        '{"failsafe_config": {"emergency_hotkey": "f10"}}',
        encoding="utf-8",
    )

    win = MainWindow(dry_run=True, config_path=cfg_path)
    assert win.config.failsafe_config.run_toggle_hotkey == "f10"
    assert win.settings_panel.run_toggle_hk_combo.currentText() == "f10"
    # Duplicate emergency_hotkey matching run_toggle_hotkey is skipped so run_toggle wins
    assert "run_toggle" in win.hotkey_manager._registrations
    assert win.hotkey_manager._registrations["run_toggle"].spec == "f10"
    assert "emergency_stop" not in win.hotkey_manager._registrations

    # Triggering global run_toggle hotkey starts workflow, triggering again stops it
    win.workflow.steps = [WaitStep(name="热键测试延时", ms=5000)]
    win.step_editor.refresh_list()

    win._hotkey_run_toggle_sig.emit()
    app.processEvents()
    assert started.wait(2.0)
    assert win._run_worker is not None
    assert win._run_worker.isRunning() is True
    assert win.run_btn.text() == "■ 停止流程 (F10)"

    win._hotkey_run_toggle_sig.emit()
    app.processEvents()
    assert win._run_worker.wait(5000)
    app.processEvents()
    assert win.run_btn.text() == "▶ 运行流程 (F10)"

    # Changing hotkey in settings saves config, updates button label, and re-registers hotkeys
    win.settings_panel.run_toggle_hk_combo.setCurrentText("f9")
    app.processEvents()
    assert load_app_config(cfg_path).failsafe_config.run_toggle_hotkey == "f9"
    assert win.run_btn.text() == "▶ 运行流程 (F9)"
    assert win.hotkey_manager._registrations["run_toggle"].spec == "f9"
    # Now emergency_stop ("f10") is distinct and registered again
    assert "emergency_stop" in win.hotkey_manager._registrations
    assert win.hotkey_manager._registrations["emergency_stop"].spec == "f10"

    win.close()


def test_step_inline_checkbox_skips_disabled_step_and_syncs_property_panel(tmp_path: Path) -> None:
    app = _get_qapp()
    win = MainWindow(dry_run=True, config_path=tmp_path / "cfg.json")
    win.workflow.steps = [
        KeyStep(name="步骤一 F1", key="f1"),
        KeyStep(name="步骤二 F2", key="f2"),
    ]
    win.step_editor.refresh_list(select_row=0)
    app.processEvents()

    item0 = win.step_editor.list_widget.item(0)
    item1 = win.step_editor.list_widget.item(1)
    assert item0 is not None and item1 is not None
    assert item0.checkState() == Qt.CheckState.Checked
    assert item1.checkState() == Qt.CheckState.Checked
    assert win.property_panel.enabled_chk.isChecked() is True

    # Uncheck step 0 directly in the step list -> disables step 0 & syncs right panel
    item0.setCheckState(Qt.CheckState.Unchecked)
    app.processEvents()
    assert win.workflow.steps[0].enabled is False
    assert "[禁用]" in item0.text()
    assert item0.font().strikeOut() is True
    assert win.property_panel.enabled_chk.isChecked() is False

    # Run workflow: step 0 must be skipped, step 1 executed
    win.run_btn.click()
    assert win._run_worker is not None
    assert win._run_worker.wait(5000)
    app.processEvents()
    log_text = win.log_console.toPlainText()
    assert "steps=1, skipped=1" in log_text
    assert "跳过步骤: 步骤一 F1" in log_text

    # Re-enable from PropertyPanel -> list item checkbox syncs back to Checked
    win.property_panel.enabled_chk.setChecked(True)
    app.processEvents()
    assert win.workflow.steps[0].enabled is True
    assert item0.checkState() == Qt.CheckState.Checked
    assert "[启用]" in item0.text()
    assert item0.font().strikeOut() is False

    win.close()


def test_multi_scheme_independent_windows_parallel_run_and_hotkeys(
    tmp_path: Path, monkeypatch
) -> None:
    app = _get_qapp()
    lock = threading.Lock()
    started_targets: dict[str, int | None] = {}
    both_started = threading.Event()

    def _blocking_run(self: WorkflowEngine, workflow, *, speed_scale=None) -> ExecutionResult:
        eff_target = workflow.default_target or self.fallback_target
        hwnd = eff_target.hwnd if eff_target is not None else None
        with lock:
            started_targets[workflow.name] = hwnd
            if len(started_targets) >= 2:
                both_started.set()
        while not self.control.is_cancelled:
            time.sleep(0.01)
        return ExecutionResult(
            workflow_id=workflow.id,
            workflow_name=workflow.name,
            status="cancelled",
            steps_executed=0,
            steps_skipped=0,
            rounds_completed=0,
            elapsed_ms=10.0,
        )

    monkeypatch.setattr(WorkflowEngine, "run", _blocking_run)

    win = MainWindow(dry_run=True, config_path=tmp_path / "cfg.json")
    assert len(win.workflow_slots) == 1
    assert win.run_all_action.isVisible() is False

    # Refresh windows once (shared list, no extra Win32 calls)
    win.scheme_refresh_win_btn.click()
    app.processEvents()
    assert win.scheme_window_combo.count() >= 4  # item 0 + >=3 mock windows

    # Configure Scheme 1 -> Window 1
    win.wf_name_edit.setText("窗口一脚本")
    win.workflow.steps = [WaitStep(name="W1延时", ms=5000)]
    win.step_editor.refresh_list()
    win._on_scheme_window_activated(1)
    hwnd_1 = win.workflow.default_target.hwnd
    assert hwnd_1 is not None

    # Add Scheme 2 -> Window 2 (independent target!)
    slot2 = win.add_workflow_slot()
    app.processEvents()
    assert len(win.workflow_slots) == 2
    assert win.run_all_action.isVisible() is True
    assert slot2.workflow.default_target is None

    win.wf_name_edit.setText("窗口二脚本")
    win.workflow.steps = [WaitStep(name="W2延时", ms=5000)]
    win.step_editor.refresh_list()
    win._on_scheme_window_activated(2)
    hwnd_2 = win.workflow.default_target.hwnd
    assert hwnd_2 is not None and hwnd_2 != hwnd_1

    # Switch back to Scheme 1 and verify its target & steps remained intact
    win.switch_workflow_slot(0)
    app.processEvents()
    assert win.workflow.name == "窗口一脚本"
    assert win.workflow.default_target is not None
    assert win.workflow.default_target.hwnd == hwnd_1

    # Run ALL schemes concurrently via global F10 / run_all_btn
    win.run_all_btn.click()
    assert both_started.wait(3.0)
    app.processEvents()
    assert started_targets == {"窗口一脚本": hwnd_1, "窗口二脚本": hwnd_2}
    assert len(win._running_slots()) == 2
    assert "全部停止 (2)" in win.run_all_btn.text()
    assert "运行中：2 / 2 方案" in win.running_status_lbl.text()

    # Stop ALL via global F10 hotkey
    win._hotkey_run_toggle_sig.emit()
    for s in win.workflow_slots:
        assert s.worker is not None
        assert s.worker.wait(5000)
    app.processEvents()
    assert len(win._running_slots()) == 0
    assert "全部运行" in win.run_all_btn.text()

    # Disable Scheme 2 from batch run, verify start_all only starts Scheme 1
    started_targets.clear()
    win.switch_workflow_slot(1)
    win.scheme_enabled_chk.setChecked(False)
    app.processEvents()
    assert win.start_all_workflows() == 1
    assert win.workflow_slots[0].is_running() is True
    assert win.workflow_slots[1].is_running() is False
    win.stop_all_workflows()
    assert win.workflow_slots[0].worker is not None
    assert win.workflow_slots[0].worker.wait(5000)
    app.processEvents()

    # Per-scheme dedicated hotkey toggles only that scheme
    win.scheme_hotkey_combo.setCurrentText("f11")
    app.processEvents()
    slot2_id = win.workflow_slots[1].slot_id
    assert f"slot_toggle:{slot2_id}" in win.hotkey_manager._registrations
    win._hotkey_slot_toggle_sig.emit(slot2_id)
    app.processEvents()
    assert win.workflow_slots[1].is_running() is True
    assert win.workflow_slots[0].is_running() is False
    win._hotkey_slot_toggle_sig.emit(slot2_id)
    assert win.workflow_slots[1].worker is not None
    assert win.workflow_slots[1].worker.wait(5000)
    app.processEvents()

    # Close Scheme 2 tab cleanly
    win.close_workflow_slot(1)
    app.processEvents()
    assert len(win.workflow_slots) == 1
    assert win.run_all_action.isVisible() is False

    win.close()


def test_save_as_writes_new_file_without_overwriting_original(tmp_path: Path, monkeypatch) -> None:
    app = _get_qapp()
    orig_file = tmp_path / "传奇.json"
    new_file = tmp_path / "传奇_号2.json"

    win = MainWindow(dry_run=True, config_path=tmp_path / "cfg.json")
    win.wf_name_edit.setText("传奇方案1")
    win.workflow.steps = [KeyStep(name="按 F1", key="f1")]
    win._current_file = orig_file
    win._on_save_workflow()
    orig_content = orig_file.read_text(encoding="utf-8")

    # Modify workflow and invoke Save As -> original file remains untouched, new file written
    win.wf_name_edit.setText("传奇方案2")
    win.workflow.steps.append(KeyStep(name="按 F2", key="f2"))
    captured_args: list[tuple[str, str]] = []

    def _fake_save_dialog(_parent, title: str, suggested: str, _filter: str) -> tuple[str, str]:
        captured_args.append((title, suggested))
        return (str(new_file), "JSON (*.json)")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", _fake_save_dialog)
    win.save_as_btn.click()
    app.processEvents()

    assert len(captured_args) == 1
    assert captured_args[0][0] == "另存为编排方案"
    assert orig_file.read_text(encoding="utf-8") == orig_content
    assert new_file.is_file()
    assert "传奇方案2" in new_file.read_text(encoding="utf-8")
    assert win._current_file == new_file
    assert "已另存为方案" in win.log_console.toPlainText()
    assert not hasattr(win, "export_py_btn")

    preview = RecordingPreviewDialog(win.workflow, raw_count=2)
    btn_texts = [b.text() for b in preview.findChildren(QPushButton)]
    assert all(".py" not in txt and "导出" not in txt for txt in btn_texts)
    preview.close()

    win.close()


def test_remember_window_title_and_auto_rebind_across_pid_change(tmp_path: Path) -> None:
    """Remember bound window title and auto-select on refresh even when PID/HWND change."""
    from win_input_sim.core.models import WindowInfo

    app = _get_qapp()
    cfg_path = tmp_path / "remember_cfg.json"

    # Session 1: bind "无标题 - 记事本" via workflow bar combo (PID 4120, HWND 0x00100100)
    win1 = MainWindow(dry_run=True, config_path=cfg_path)
    win1.scheme_refresh_win_btn.click()
    app.processEvents()

    notepad_idx = next(
        i
        for i in range(win1.scheme_window_combo.count())
        if "无标题 - 记事本" in win1.scheme_window_combo.itemText(i)
    )
    win1._on_scheme_window_activated(notepad_idx)
    app.processEvents()

    saved = load_app_config(cfg_path)
    assert saved.default_target is not None
    assert saved.default_target.hwnd == 0x00100100
    assert saved.default_target.title_contains == "无标题 - 记事本"
    assert saved.default_target.pid is None
    win1.close()

    # Session 2: target restarted with a brand-new PID (98765) and new HWND (0x00AA0001)
    win2 = MainWindow(dry_run=True, config_path=cfg_path)
    new_notepad = WindowInfo(
        hwnd=0x00AA0001,
        title="无标题 - 记事本",
        class_name="Notepad",
        pid=98765,
        process_name="notepad.exe",
    )
    other_win = WindowInfo(
        hwnd=0x00BB0002,
        title="目标测试窗口 - DemoApp",
        class_name="DemoAppMainWnd",
        pid=54321,
        process_name="demo_app.exe",
    )
    win2.settings_panel.backend._windows = [other_win, new_notepad]

    win2.scheme_refresh_win_btn.click()
    app.processEvents()

    assert win2.workflow.default_target is not None
    assert win2.workflow.default_target.hwnd == 0x00AA0001
    assert win2.workflow.default_target.title_contains == "无标题 - 记事本"
    assert "98765" in win2.scheme_window_combo.currentText()
    assert "0x00AA0001" in win2.scheme_window_combo.currentText()
    assert "98765" in win2.settings_panel.window_combo.currentText()
    assert "已按窗口名称自动重绑" in win2.log_console.toPlainText()

    reloaded = load_app_config(cfg_path)
    assert reloaded.default_target is not None
    assert reloaded.default_target.hwnd == 0x00AA0001
    assert reloaded.default_target.title_contains == "无标题 - 记事本"
    win2.close()


def test_multi_window_slots_auto_rebind_by_title_with_different_pids(tmp_path: Path) -> None:
    """Multiple slots (including duplicate window titles) rebind cleanly to new PIDs/HWNDs."""
    from win_input_sim.core.models import WindowInfo

    app = _get_qapp()
    win = MainWindow(dry_run=True, config_path=tmp_path / "multi_rebind.json")
    win.settings_panel.backend._windows = [
        WindowInfo(hwnd=0x1001, title="游戏客户端", pid=1001),
        WindowInfo(hwnd=0x1002, title="游戏客户端", pid=1002),
    ]
    win.scheme_refresh_win_btn.click()
    app.processEvents()

    # Bind slot 0 -> first instance, slot 1 -> second instance
    win._on_scheme_window_activated(1)
    slot2 = win.add_workflow_slot()
    win._on_scheme_window_activated(2)
    app.processEvents()
    assert win.workflow_slots[0].workflow.default_target.hwnd == 0x1001
    assert slot2.workflow.default_target.hwnd == 0x1002

    # Both instances restart with new PIDs and HWNDs
    win.settings_panel.backend._windows = [
        WindowInfo(hwnd=0x2001, title="游戏客户端", pid=2001),
        WindowInfo(hwnd=0x2002, title="游戏客户端", pid=2002),
    ]
    win.scheme_refresh_win_btn.click()
    app.processEvents()

    hwnds = {
        win.workflow_slots[0].workflow.default_target.hwnd,
        win.workflow_slots[1].workflow.default_target.hwnd,
    }
    assert hwnds == {0x2001, 0x2002}
    win.close()
