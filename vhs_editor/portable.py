"""Configure the bundled Tcl/Tk runtime before importing tkinter."""
from __future__ import annotations

import os
import sys
from pathlib import Path


# Keep the DLL handles alive for the life of the frozen application.
_dll_handles = []


def configure_tk_paths(base: Path) -> tuple[Path, Path]:
    """Only use the Tcl/Tk scripts packaged with the matching DLLs."""
    base = base.resolve()
    tcl, tk = base / "_tcl_data", base / "_tk_data"
    for file in (tcl / "init.tcl", tk / "tk.tcl", tk / "ttk" / "ttk.tcl"):
        if not file.is_file():
            raise RuntimeError(f"Встроенная библиотека Tcl/Tk повреждена или отсутствует: {file.name}. Скачай EXE заново.")
    os.environ["TCL_LIBRARY"] = str(tcl)
    os.environ["TK_LIBRARY"] = str(tk)
    # A user-installed version of Tcl may otherwise inject incompatible packages.
    os.environ.pop("TCLLIBPATH", None)
    return tcl, tk


def configure_frozen_tk() -> None:
    if not getattr(sys, "frozen", False):
        return
    base = Path(sys._MEIPASS)
    configure_tk_paths(base)
    if os.name == "nt":
        # Load the exact matching bundled DLLs before importing _tkinter.
        # Absolute paths also avoid an unrelated Tcl/Tk install in PATH.
        import ctypes
        for name in ("tcl86t.dll", "tk86t.dll"):
            dll = base / name
            if not dll.is_file():
                raise RuntimeError(f"Отсутствует встроенная библиотека {name}. Скачай EXE заново.")
            _dll_handles.append(ctypes.WinDLL(str(dll.resolve()), winmode=0x1100))


def verify_bundled_tk(root) -> str:
    """CI checks the interpreter actually loaded our extracted scripts."""
    tcl_dir = Path(str(root.tk.call("info", "library")))
    tk_dir = Path(str(root.tk.call("set", "tk_library")))
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS)
        if not tcl_dir.samefile(base / "_tcl_data") or not tk_dir.samefile(base / "_tk_data"):
            raise RuntimeError(f"Tcl/Tk did not use bundled scripts: {tcl_dir}, {tk_dir}")
    return f"Tcl {root.tk.call('info', 'patchlevel')}; Tk {root.tk.call('package', 'provide', 'Tk')}"
