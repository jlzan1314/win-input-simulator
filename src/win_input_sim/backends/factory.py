from __future__ import annotations

import sys

from win_input_sim.backends.base import Clock, InputBackend
from win_input_sim.backends.dry_run import DryRunBackend
from win_input_sim.backends.win32.send_input import SendInputBackend
from win_input_sim.backends.win32.win_message import WindowMessageBackend
from win_input_sim.core.models import InputMode


def create_backend(
    mode: InputMode,
    *,
    dry_run: bool = False,
    clock: Clock | None = None,
    fallback_dry_run_on_non_windows: bool = False,
) -> InputBackend:
    """Instantiate the appropriate InputBackend for the requested mode."""
    if dry_run or mode == InputMode.DRY_RUN:
        return DryRunBackend(clock=clock, simulated_mode=mode)
    if sys.platform != "win32" and fallback_dry_run_on_non_windows:
        return DryRunBackend(clock=clock, simulated_mode=mode)
    if mode == InputMode.SYSTEM_SEND_INPUT:
        return SendInputBackend(clock=clock)
    if mode == InputMode.WINDOW_MESSAGE:
        return WindowMessageBackend(clock=clock)
    raise ValueError(f"Unsupported InputMode: {mode}")
