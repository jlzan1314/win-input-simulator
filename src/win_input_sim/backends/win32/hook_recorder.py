from __future__ import annotations

import ctypes
import logging
import queue
import sys
import threading
import time

from win_input_sim.backends.win32.ctypes_defs import (
    KBDLLHOOKSTRUCT,
    LLKHF_INJECTED,
    LLMHF_INJECTED,
    LPARAM,
    LRESULT,
    MSG,
    MSLLHOOKSTRUCT,
    WH_KEYBOARD_LL,
    WH_MOUSE_LL,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MBUTTONDOWN,
    WM_MBUTTONUP,
    WM_MOUSEHWHEEL,
    WM_MOUSEMOVE,
    WM_MOUSEWHEEL,
    WM_QUIT,
    WM_RBUTTONDOWN,
    WM_RBUTTONUP,
    WM_SYSKEYDOWN,
    WM_SYSKEYUP,
    WM_XBUTTONDOWN,
    WM_XBUTTONUP,
    WPARAM,
    XBUTTON1,
    vk_to_name,
)
from win_input_sim.core.errors import BackendUnavailableError
from win_input_sim.core.models import MouseButton, RawInputEvent, ScrollOrientation
from win_input_sim.recorder.base import EventCallback, RecorderBackend

logger = logging.getLogger("win_input_sim.hook_recorder")


def decode_mouse_hook_event(
    wparam: int,
    x: int,
    y: int,
    mouse_data: int,
    flags: int,
    timestamp_ms: float,
    *,
    hwnd: int | None = None,
) -> RawInputEvent | None:
    """Decode raw WH_MOUSE_LL tuple into a normalized RawInputEvent."""
    injected = bool(flags & LLMHF_INJECTED)
    if wparam == WM_MOUSEMOVE:
        return RawInputEvent(
            timestamp_ms=timestamp_ms, kind="mouse_move", x=x, y=y, injected=injected, hwnd=hwnd
        )

    btn_map: dict[int, tuple[str, MouseButton]] = {
        WM_LBUTTONDOWN: ("mouse_down", MouseButton.LEFT),
        WM_LBUTTONUP: ("mouse_up", MouseButton.LEFT),
        WM_RBUTTONDOWN: ("mouse_down", MouseButton.RIGHT),
        WM_RBUTTONUP: ("mouse_up", MouseButton.RIGHT),
        WM_MBUTTONDOWN: ("mouse_down", MouseButton.MIDDLE),
        WM_MBUTTONUP: ("mouse_up", MouseButton.MIDDLE),
    }
    if wparam in btn_map:
        kind, btn = btn_map[wparam]
        return RawInputEvent(
            timestamp_ms=timestamp_ms,
            kind=kind,  # type: ignore[arg-type]
            x=x,
            y=y,
            button=btn,
            injected=injected,
            hwnd=hwnd,
        )

    if wparam in (WM_XBUTTONDOWN, WM_XBUTTONUP):
        xbtn = (mouse_data >> 16) & 0xFFFF
        btn = MouseButton.X1 if xbtn == XBUTTON1 else MouseButton.X2
        kind = "mouse_down" if wparam == WM_XBUTTONDOWN else "mouse_up"
        return RawInputEvent(
            timestamp_ms=timestamp_ms,
            kind=kind,  # type: ignore[arg-type]
            x=x,
            y=y,
            button=btn,
            injected=injected,
            hwnd=hwnd,
        )

    if wparam in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
        delta = ctypes.c_int16((mouse_data >> 16) & 0xFFFF).value
        orient = (
            ScrollOrientation.VERTICAL if wparam == WM_MOUSEWHEEL else ScrollOrientation.HORIZONTAL
        )
        return RawInputEvent(
            timestamp_ms=timestamp_ms,
            kind="mouse_wheel",
            x=x,
            y=y,
            wheel_delta=delta,
            wheel_orientation=orient,
            injected=injected,
            hwnd=hwnd,
        )
    return None


def decode_keyboard_hook_event(
    wparam: int,
    vk_code: int,
    scan_code: int,
    flags: int,
    timestamp_ms: float,
    *,
    hwnd: int | None = None,
) -> RawInputEvent | None:
    """Decode raw WH_KEYBOARD_LL tuple into a normalized RawInputEvent."""
    injected = bool(flags & LLKHF_INJECTED)
    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
        kind = "key_down"
    elif wparam in (WM_KEYUP, WM_SYSKEYUP):
        kind = "key_up"
    else:
        return None
    return RawInputEvent(
        timestamp_ms=timestamp_ms,
        kind=kind,  # type: ignore[arg-type]
        key=vk_to_name(vk_code),
        vk_code=vk_code,
        scan_code=scan_code,
        injected=injected,
        hwnd=hwnd,
    )


class Win32HookRecorder(RecorderBackend):
    """Non-intrusive global Win32 WH_MOUSE_LL + WH_KEYBOARD_LL recorder.

    Hook callbacks only enqueue lightweight tuples to avoid Windows LowLevelHooksTimeout;
    decoding and callback dispatch happen on a separate worker thread.
    """

    def __init__(self, *, record_keyboard: bool = True) -> None:
        self.record_keyboard = record_keyboard
        self._running = False
        self._callback: EventCallback | None = None
        self._queue: queue.SimpleQueue[tuple | None] = queue.SimpleQueue()
        self._hook_thread: threading.Thread | None = None
        self._consumer_thread: threading.Thread | None = None
        self._hook_thread_id: int | None = None
        self._start_mono: float = 0.0
        self._ready = threading.Event()
        self._start_error: Exception | None = None

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self, on_event: EventCallback) -> None:
        if sys.platform != "win32":
            raise BackendUnavailableError(
                f"Win32HookRecorder requires Windows (current platform: {sys.platform}). "
                "Use MockRecorderBackend for dry-run testing."
            )
        if self._running:
            return
        self._callback = on_event
        self._running = True
        self._start_mono = time.perf_counter()
        self._start_error = None
        self._ready.clear()

        self._consumer_thread = threading.Thread(
            target=self._consume_loop, name="win-sim-rec-consumer", daemon=True
        )
        self._consumer_thread.start()

        self._hook_thread = threading.Thread(
            target=self._hook_loop, name="win-sim-rec-hooks", daemon=True
        )
        self._hook_thread.start()
        self._ready.wait(timeout=3.0)
        if self._start_error is not None:
            self.stop()
            raise self._start_error

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if sys.platform == "win32" and self._hook_thread_id is not None:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.PostThreadMessageW(self._hook_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        self._queue.put(None)
        if self._hook_thread is not None and self._hook_thread.is_alive():
            self._hook_thread.join(timeout=2.0)
        if self._consumer_thread is not None and self._consumer_thread.is_alive():
            self._consumer_thread.join(timeout=2.0)
        self._hook_thread = None
        self._consumer_thread = None
        self._hook_thread_id = None

    def _consume_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
        while True:
            item = self._queue.get()
            if item is None:
                break
            tag = item[0]
            fg_hwnd = int(user32.GetForegroundWindow()) if user32 is not None else None
            ev: RawInputEvent | None = None
            if tag == "mouse":
                _, wp, x, y, mdata, flags, ts_ms = item
                ev = decode_mouse_hook_event(wp, x, y, mdata, flags, ts_ms, hwnd=fg_hwnd)
            elif tag == "key":
                _, wp, vk, scan, flags, ts_ms = item
                ev = decode_keyboard_hook_event(wp, vk, scan, flags, ts_ms, hwnd=fg_hwnd)
            if ev is not None and self._callback is not None:
                try:
                    self._callback(ev)
                except Exception:
                    logger.exception("Recorder event callback error")

    def _hook_loop(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._hook_thread_id = int(kernel32.GetCurrentThreadId())

        hook_proc_t = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

        def _mouse_proc(n_code: int, wparam: int, lparam: int) -> int:
            if n_code >= 0 and self._running:
                ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                ts_ms = (time.perf_counter() - self._start_mono) * 1000.0
                self._queue.put(
                    ("mouse", int(wparam), ms.pt.x, ms.pt.y, ms.mouseData, ms.flags, ts_ms)
                )
            return int(user32.CallNextHookEx(None, n_code, wparam, lparam))

        def _kbd_proc(n_code: int, wparam: int, lparam: int) -> int:
            if n_code >= 0 and self._running:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                ts_ms = (time.perf_counter() - self._start_mono) * 1000.0
                self._queue.put(("key", int(wparam), kb.vkCode, kb.scanCode, kb.flags, ts_ms))
            return int(user32.CallNextHookEx(None, n_code, wparam, lparam))

        mouse_cb = hook_proc_t(_mouse_proc)
        kbd_cb = hook_proc_t(_kbd_proc)

        h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_cb, None, 0)
        h_kbd = (
            user32.SetWindowsHookExW(WH_KEYBOARD_LL, kbd_cb, None, 0)
            if self.record_keyboard
            else None
        )

        if not h_mouse or (self.record_keyboard and not h_kbd):
            err = ctypes.get_last_error()
            self._start_error = BackendUnavailableError(
                f"SetWindowsHookExW failed (Win32 err={err}). Try running as Administrator."
            )
            if h_mouse:
                user32.UnhookWindowsHookEx(h_mouse)
            if h_kbd:
                user32.UnhookWindowsHookEx(h_kbd)
            self._ready.set()
            return

        self._ready.set()
        msg = MSG()
        try:
            while self._running:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if h_mouse:
                user32.UnhookWindowsHookEx(h_mouse)
            if h_kbd:
                user32.UnhookWindowsHookEx(h_kbd)
