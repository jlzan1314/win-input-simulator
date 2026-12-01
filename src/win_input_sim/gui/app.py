from __future__ import annotations

import sys
import traceback
from pathlib import Path

from win_input_sim.gui import preload_pyside6_msvc_runtime

preload_pyside6_msvc_runtime()

from PySide6.QtWidgets import QApplication  # noqa: E402

from win_input_sim.backends.win32.ctypes_defs import enable_per_monitor_dpi_awareness  # noqa: E402
from win_input_sim.backends.win32.uac import (  # noqa: E402
    AdminStatus,
    get_admin_status,
    relaunch_as_admin,
)
from win_input_sim.core.config import (  # noqa: E402
    AppConfig,
    get_default_config_path,
    load_app_config,
    save_app_config,
)
from win_input_sim.core.logging_utils import setup_logging  # noqa: E402
from win_input_sim.gui.main_window import MainWindow  # noqa: E402
from win_input_sim.gui.theme import FLUENT_LIGHT_QSS  # noqa: E402
from win_input_sim.gui.widgets.admin_dialog import AdminElevationDialog  # noqa: E402


def _install_exception_hook() -> None:
    def _hook(exc_type, exc_val, exc_tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        try:
            log_path = get_default_config_path().parent / "crash.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(text, encoding="utf-8")
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_val, exc_tb)

    sys.excepthook = _hook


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
    _install_exception_hook()
    setup_logging("INFO")
    enable_per_monitor_dpi_awareness()

    app = QApplication.instance()
    created_app = app is None
    if app is None:
        app = QApplication(sys.argv)
    assert isinstance(app, QApplication)
    app.setApplicationName("点击器")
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
