from __future__ import annotations

import ctypes
import importlib.util
import sys
from pathlib import Path


def preload_pyside6_msvc_runtime() -> None:
    """Preload PySide6's bundled MSVC C++ runtime DLLs on Windows before shiboken6 loads.

    PySide6 6.10+ builds against MSVC >=14.40 (constexpr std::mutex ABI). When Windows
    System32 only has an older msvcp140.dll (<14.40), importing PySide6 loads shiboken6
    first, which pulls System32's older msvcp140.dll and causes PySide6.QtCore to crash
    with 0xC0000005. Preloading PySide6's bundled msvcp140*.dll avoids the mismatch
    without touching system DLLs.
    """
    if sys.platform != "win32" or getattr(sys, "frozen", False):
        return
    if "PySide6" in sys.modules or "shiboken6" in sys.modules:
        return

    pyside_dir: Path | None = None
    try:
        spec = importlib.util.find_spec("PySide6")
        if spec and spec.submodule_search_locations:
            pyside_dir = Path(next(iter(spec.submodule_search_locations)))
    except Exception:
        pyside_dir = None

    if pyside_dir is None:
        candidate = Path(sys.prefix) / "Lib" / "site-packages" / "PySide6"
        if candidate.is_dir():
            pyside_dir = candidate

    if pyside_dir is None or not pyside_dir.is_dir():
        return

    for dll_name in (
        "msvcp140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
        "msvcp140_codecvt_ids.dll",
    ):
        dll_path = pyside_dir / dll_name
        if dll_path.is_file():
            try:
                ctypes.CDLL(str(dll_path))
            except OSError:
                pass


preload_pyside6_msvc_runtime()
