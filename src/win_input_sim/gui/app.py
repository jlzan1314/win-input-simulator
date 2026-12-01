from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from win_input_sim.backends.win32.ctypes_defs import enable_per_monitor_dpi_awareness
from win_input_sim.backends.win32.uac import (
    AdminStatus,
    get_admin_status,
    relaunch_as_admin,
)
from win_input_sim.core.config import AppConfig, load_app_config, save_app_config
from win_input_sim.core.logging_utils import setup_logging
from win_input_sim.gui.main_window import MainWindow
from win_input_sim.gui.theme import FLUENT_LIGHT_QSS
from win_input_sim.gui.widgets.admin_dialog import AdminElevationDialog


def maybe_prompt_admin_startup(
    config: AppConfig,
    *,
    status: AdminStatus | None = None,
    config_path: Path | None = None,
    dry_run: bool = False,
) -> bool:
    """Prompt user on non-admin Windows startup.

    Returns True if app relaunched as Administrator and caller should exit immediately.
    """
    if dry_run:
        return False
    admin_status = status if status is not None else get_admin_status()
    if admin_status.platform != "win32" or admin_status.is_admin:
        return False
    if not config.prompt_admin_on_startup:
        return False

    dlg = AdminElevationDialog(admin_status)
    choice = dlg.exec()
    if dlg.suppress_future_prompts:
        config.prompt_admin_on_startup = False
        save_app_config(config, config_path)

    if choice == AdminElevationDialog.RESULT_RELAUNCH:
        if relaunch_as_admin():
            return True
    return False


def launch_gui(
    *,
    workflow_path: Path | None = None,
    dry_run: bool = False,
    config_path: Path | None = None,
) -> int:
    """Launch PySide6 desktop GUI with Windows DPI & startup admin prompt."""
    setup_logging("INFO")
    enable_per_monitor_dpi_awareness()

    app = QApplication.instance()
    created_app = app is None
    if app is None:
        app = QApplication(sys.argv)
    assert isinstance(app, QApplication)
    app.setApplicationName("win-input-simulator")
    app.setStyleSheet(FLUENT_LIGHT_QSS)

    config = load_app_config(config_path)
    if maybe_prompt_admin_startup(config, config_path=config_path, dry_run=dry_run):
        return 0

    win = MainWindow(
        dry_run=dry_run,
        config_path=config_path,
        initial_workflow_path=workflow_path,
    )
    win.show()
    if created_app:
        return app.exec()
    return 0


def main() -> None:
    raise SystemExit(launch_gui())


if __name__ == "__main__":
    main()
