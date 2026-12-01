#!/usr/bin/env python3
"""Single source entry point for both standalone PixelQSO and Ragtime.

When frozen by PyInstaller, the same executable is used as the desktop editor
and the native Ragtime plugin. The headless branch deliberately avoids
importing Qt, audio/radio backends, or the desktop application's main module.
Its standard output is reserved exclusively for Ragtime JSON-RPC responses.
"""
from __future__ import annotations

import sys


def _plugin_stdio():
    """Restore inherited JSON-RPC pipes in a Windows GUI-subsystem executable.

    PyInstaller's windowed bootloader sets sys.stdin/stdout/stderr to None
    without a console. Ragtime creates redirected pipes even though there is
    no console, so connect those Win32 standard handles to text streams.
    Standalone GUI mode must never change its console/window behavior.
    """
    if sys.platform != "win32":
        return
    import ctypes
    import io
    import msvcrt
    import os

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = [ctypes.c_ulong]
    kernel.GetStdHandle.restype = ctypes.c_void_p
    for name, number, flags, mode in (
            ("stdin", -10, os.O_RDONLY, "r"),
            ("stdout", -11, os.O_WRONLY, "w"),
            ("stderr", -12, os.O_WRONLY, "w")):
        if getattr(sys, name, None) is not None:
            continue
        raw = kernel.GetStdHandle(number & 0xffffffff)
        if not raw or raw == ctypes.c_void_p(-1).value:
            raise RuntimeError("Ragtime did not provide a %s pipe" % name)
        stream = os.fdopen(msvcrt.open_osfhandle(raw, flags | os.O_BINARY),
                           mode + "b", buffering=0)
        setattr(sys, name, io.TextIOWrapper(
            stream, encoding="utf-8", errors="replace",
            newline="\n", line_buffering=True))


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--ragtime-plugin":
        _plugin_stdio()
        # Remove our process-mode argument; never pass it through to Ragtime's
        # protocol. All other plugin configuration comes through the existing
        # Ragtime plugin environment and stdin handshake.
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        if getattr(sys, "frozen", False):
            # PyInstaller ships importable modules in its PYZ archive, but
            # Ragtime's SDK imports bridge/native_tab as top-level modules.
            import os
            sys.path.insert(0, os.path.join(sys._MEIPASS, "integrations", "ragtime"))
        from integrations.ragtime.main import main as ragtime_main
        return ragtime_main()

    from app import main as application_main
    return application_main()


if __name__ == "__main__":
    raise SystemExit(main())
