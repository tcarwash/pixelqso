"""Ragtime API 1 plugin for PixelQSO (App number 2)."""
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import ragtime_plugin  # noqa: F401
except ImportError:
    sys.path.insert(0, os.path.dirname(HERE))

from ragtime_plugin import Plugin, menu_item  # noqa: E402
from bridge import PixelQSOBridge  # noqa: E402
from native_tab import PixelQSOTab  # noqa: E402

APP = 2
VERSION = "0.3.0"


def _pid_token(pid):
    """Process creation identity, so a recycled PID won't match an editor.

    Works without third-party dependencies on Linux, Windows and macOS.
    """
    if not isinstance(pid, int) or pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        try:
            fields = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()
            return fields[19] if fields[0] != "Z" else None
        except (OSError, ValueError, IndexError):
            return None
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.GetProcessTimes.argtypes = (
                wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME))
            kernel.GetProcessTimes.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                created = wintypes.FILETIME()
                exited = wintypes.FILETIME()
                kernel_time = wintypes.FILETIME()
                user_time = wintypes.FILETIME()
                if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                              ctypes.byref(kernel_time), ctypes.byref(user_time)):
                    return None
                return str((created.dwHighDateTime << 32) | created.dwLowDateTime)
            finally:
                kernel.CloseHandle(handle)
        except (OSError, AttributeError, ValueError):
            return None
    # POSIX without /proc, notably macOS. Record ps' process start date,
    # not just a PID which might be recycled during a plugin restart.
    try:
        token = subprocess.check_output(["ps", "-p", str(pid), "-o", "lstart="],
                                        stderr=subprocess.DEVNULL, text=True, timeout=3).strip()
        return token or None
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None


def _editor_pid_file(bridge):
    configured = os.environ.get("PIXELQSO_RAGTIME_EXTERNAL_PID_FILE", "").strip()
    if configured:
        return Path(configured).expanduser()
    runtime = os.environ.get("XDG_RUNTIME_DIR") or os.path.join(Path.home(), ".cache")
    return Path(runtime) / ("ragtime-pixelqso-editor-%d-%d.pid" % (bridge.command_port, bridge.kiss_port))


def _existing_editor(pid_file):
    try:
        pid_text, token = pid_file.read_text().strip().split(":", 1)
        pid = int(pid_text)
        return pid if pid > 0 and token and _pid_token(pid) == token else None
    except (OSError, ValueError):
        return None


def _raise_editor(pid):
    wmctrl = shutil.which("wmctrl")
    if not wmctrl:
        return False
    try:
        windows = subprocess.check_output([wmctrl, "-lp"], stderr=subprocess.DEVNULL,
                                          text=True, timeout=3)
        for line in windows.splitlines():
            fields = line.split(maxsplit=4)
            if len(fields) >= 3 and fields[2] == str(pid):
                subprocess.run([wmctrl, "-ia", fields[0]], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
                return True
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        pass
    return False


def make_plugin(command_port=None, kiss_port=None, *, start_bridge=True, auto_start_editor=True):
    """Construct the plugin; no ports are bound until Ragtime answers hello."""
    command_port = command_port or os.environ.get("PIXELQSO_RAGTIME_COMMAND_PORT", "18300")
    kiss_port = kiss_port or os.environ.get("PIXELQSO_RAGTIME_KISS_PORT", "18100")
    plugin = Plugin(app=APP, name="PixelQSO", version=VERSION, max_data=4096)
    bridge = PixelQSOBridge(plugin, command_port, kiss_port)
    process = [None]

    def launch(*, focus=True):
        # Keep the PID record across plugin restarts: the editor may contain
        # unsaved artwork and should not be killed/replaced by Restart.
        pid_file = _editor_pid_file(bridge)
        running_pid = _existing_editor(pid_file)
        if process[0] is not None and process[0].poll() is None:
            running_pid = process[0].pid
        if running_pid is not None:
            if focus and not _raise_editor(running_pid):
                plugin.note("PixelQSO editor is already running in its own window.")
            return
        # A manually opened PixelQSO may have connected without any PID file.
        # Don't replace its active single-client command/KISS connection.
        with bridge._lock:
            attached = bridge._command is not None or bridge._kiss is not None
        if attached:
            if focus:
                plugin.note("PixelQSO is already connected to the local bridge.")
            return
        configured = os.environ.get("PIXELQSO_RAGTIME_APP", "").strip()
        command = shlex.split(configured) if configured else [shutil.which("pixel-qso") or "pixel-qso"]
        if not command:
            plugin.log("PIXELQSO_RAGTIME_APP is empty")
            return
        env = os.environ.copy()
        # PixelQSO connects to the plugin's loopback bridge, not a separate
        # physical radio host. Its manual Send actions mark operator presence.
        env["PIXELQSO_DATA2G_HOST"] = "127.0.0.1"
        env["PIXELQSO_DATA2G_LOCAL_HOST"] = "false"
        env["PIXELQSO_DATA2G_COMMAND_PORT"] = str(bridge.command_port)
        env["PIXELQSO_DATA2G_KISS_PORT"] = str(bridge.kiss_port)
        env["PIXELQSO_RAGTIME_OPERATOR_ACTIVITY"] = "1"
        env["PIXELQSO_RAGTIME_AUTO_RECONNECT"] = "1"
        if plugin.call:
            env["PIXELQSO_CALLSIGN"] = plugin.call
        try:
            # Keep the JSON-RPC pipes private to Ragtime. Do not kill the
            # editor when this Python plugin stops or restarts.
            proc = subprocess.Popen(
                command, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, close_fds=True)
            process[0] = proc
            token = _pid_token(proc.pid)
            if token:
                try:
                    pid_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    pid_file.write_text("%d:%s\n" % (proc.pid, token))
                    pid_file.chmod(0o600)
                except OSError as exc:
                    plugin.log("PixelQSO launched, but PID file couldn't be written: %s" % exc)
            plugin.log("PixelQSO editor launched (pid %d)" % proc.pid)
        except (OSError, ValueError) as exc:
            plugin.log("Cannot start PixelQSO: %s" % exc)
            if focus:
                plugin.note("PixelQSO is not installed or couldn't start. Configure "
                            "PIXELQSO_RAGTIME_APP or start it manually; loopback ports %d / %d." %
                            (bridge.command_port, bridge.kiss_port))

    tab = PixelQSOTab(plugin, bridge, launch)
    bridge.on_activity = tab.activity

    @plugin.on_ready
    def ready():
        plugin.set_menu([
            menu_item("show", "PixelQSO gallery in Ragtime"),
            menu_item("editor", "Open PixelQSO editor"),
            menu_item("send", "Send a PixelQSO card", needs="broadcast"),
            menu_item("invite", "Invite to exchange artwork", needs="broadcast"),
            menu_item("ragchew", "Ask for a ragchew", needs="broadcast"),
        ])
        if start_bridge:
            try:
                bridge.start()
                if auto_start_editor and os.environ.get("PIXELQSO_RAGTIME_AUTOSTART", "1").strip() != "0":
                    launch(focus=False)
            except OSError as exc:
                plugin.log("PixelQSO loopback bind failed: %s" % exc)
                plugin.failed = exc
                plugin.stop()
                return
        # This is the existing SDK's tab.open API, not a custom Ragtime
        # menu. Add the tab to the strip without stealing the operator's
        # current view; it can be focused from its label or station menu.
        if plugin.has_tabs:
            tab.show(focus=False)

    @plugin.on_message
    def receive(message):
        bridge.heard(message)

    @plugin.on_transport
    def transport_changed(transport):
        bridge.transport_changed(transport)
        tab.transport_changed()

    @plugin.on_session
    def session_changed(state, partner, info):
        bridge.session_changed(state, partner, info)
        tab.transport_changed()

    @plugin.on_menu
    def menu(item, call, _source):
        if item == "show":
            tab.show()
        elif item == "editor":
            launch()
        elif item == "send":
            tab.request_send(call)
        elif item == "invite" and call:
            plugin.send(b"", path="broadcast", to=call, start=True,
                        notice="invites %s to swap PixelQSO cards" % call)
        elif item == "ragchew" and call:
            plugin.request_call(call, "to exchange PixelQSO artwork")

    @plugin.on_window_raise
    def raise_window():
        tab.show()

    @plugin.on_shutdown
    def shutdown():
        bridge.stop()

    return plugin, bridge


def main():
    plugin, _bridge = make_plugin()
    return plugin.run()


if __name__ == "__main__":
    raise SystemExit(main())
