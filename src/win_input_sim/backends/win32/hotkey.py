from __future__ import annotations

import ctypes
import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass

from win_input_sim.backends.win32.ctypes_defs import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    MSG,
    WM_HOTKEY,
    WM_QUIT,
    name_to_vk,
)

logger = logging.getLogger("win_input_sim.hotkey")

_MOD_TOKENS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
    "meta": MOD_WIN,
}


def parse_hotkey_spec(spec: str) -> tuple[int, int]:
    """Parse hotkey spec like 'ctrl+alt+f12' into `(modifiers_mask, vk_code)`."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Empty hotkey specification: {spec!r}")
    mods = MOD_NOREPEAT
    key_token: str | None = None
    for part in parts:
        if part in _MOD_TOKENS:
            mods |= _MOD_TOKENS[part]
        else:
            if key_token is not None:
                raise ValueError(f"Multiple non-modifier keys in hotkey spec: {spec!r}")
            key_token = part
    if key_token is None:
        raise ValueError(f"Hotkey spec missing main key: {spec!r}")
    return (mods, name_to_vk(key_token))


@dataclass
class HotkeyRegistration:
    name: str
    spec: str
    hotkey_id: int
    callback: Callable[[], None]
    registered: bool = False
    error: str = ""


class GlobalHotkeyManager:
    """Manages Windows `RegisterHotKey` bindings on a dedicated message-pump thread.

    Degrades gracefully (no-op with warning) on non-Windows platforms.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._registrations: dict[str, HotkeyRegistration] = {}
        self._next_id = 100
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._running = False

    def register(self, name: str, spec: str, callback: Callable[[], None]) -> HotkeyRegistration:
        # Validate syntax on all platforms
        parse_hotkey_spec(spec)
        with self._lock:
            hk_id = self._next_id
            self._next_id += 1
            reg = HotkeyRegistration(name=name, spec=spec, hotkey_id=hk_id, callback=callback)
            self._registrations[name] = reg
            return reg

    def clear(self) -> None:
        with self._lock:
            self._registrations.clear()

    def start(self) -> dict[str, tuple[bool, str]]:
        """Start listener thread and register all configured hotkeys.

        Returns mapping `{name: (ok, error_message)}`.
        """
        if sys.platform != "win32":
            results: dict[str, tuple[bool, str]] = {}
            with self._lock:
                for name, reg in self._registrations.items():
                    reg.registered = False
                    reg.error = f"Global hotkeys unavailable on {sys.platform}"
                    results[name] = (False, reg.error)
            return results

        if self._running:
            return {n: (r.registered, r.error) for n, r in self._registrations.items()}

        self._ready.clear()
        self._running = True
        self._thread = threading.Thread(
            target=self._run_message_loop,
            name="win-sim-hotkeys",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=2.0)
        with self._lock:
            return {n: (r.registered, r.error) for n, r in self._registrations.items()}

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if sys.platform == "win32" and self._thread_id is not None:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = None

    def _run_message_loop(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._thread_id = int(kernel32.GetCurrentThreadId())

        id_to_reg: dict[int, HotkeyRegistration] = {}
        with self._lock:
            regs = list(self._registrations.values())

        for reg in regs:
            mods, vk = parse_hotkey_spec(reg.spec)
            ok = bool(user32.RegisterHotKey(None, reg.hotkey_id, mods, vk))
            reg.registered = ok
            if ok:
                reg.error = ""
                id_to_reg[reg.hotkey_id] = reg
            else:
                err = ctypes.get_last_error()
                reg.error = f"RegisterHotKey failed for '{reg.spec}' (Win32 err={err})"
                logger.warning(reg.error)

        self._ready.set()

        msg = MSG()
        try:
            while self._running:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    hk_reg = id_to_reg.get(int(msg.wParam))
                    if hk_reg is not None:
                        try:
                            hk_reg.callback()
                        except Exception:
                            logger.exception("Hotkey callback failed for %s", hk_reg.name)
        finally:
            for hk_id in id_to_reg:
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
