"""Windows process-creation flags.

When the agent runs without a console - which is how Windows startup runs it
- every console program it launches (java.exe, tailscale.exe, icacls.exe,
schtasks.exe) would otherwise be given a brand-new console window. For
Minecraft that is dangerous: closing that stray window kills the server.

CREATE_NO_WINDOW stops that. Output is still captured through pipes, and
input (the Minecraft `stop` command) still goes through stdin.
"""

from __future__ import annotations

import os
import subprocess
import sys

NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
NEW_PROCESS_GROUP: int = (
    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
)


def run_elevated(
    program: str, arguments: list[str], wait_ms: int
) -> int | None:  # pragma: no cover - Windows only
    """Run a program as Administrator (Windows asks first) and wait for it.
    Its exit code, or None when it didn't start (No at the prompt)."""
    if sys.platform != "win32":  # also tells mypy the rest is Windows only
        return None
    import ctypes
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS: keep a handle to wait on
    info.lpVerb = "runas"
    info.lpFile = program
    info.lpParameters = subprocess.list2cmdline(arguments)
    info.nShow = 0  # SW_HIDE
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    kernel = ctypes.windll.kernel32
    try:
        kernel.WaitForSingleObject(info.hProcess, wait_ms)
        code = wintypes.DWORD()
        kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    finally:
        kernel.CloseHandle(info.hProcess)
    return int(code.value)
