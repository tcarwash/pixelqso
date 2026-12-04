"""Ragtime API 1 plugin for PixelQSO (App number 2)."""
import os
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

from ragtime_plugin import Plugin, menu_item, ui  # noqa: E402
from bridge import PixelQSOBridge  # noqa: E402
from native_tab import PixelQSOTab  # noqa: E402
from editor_command import (resolve_command, parse_command, saved_command,
                            save_command)  # noqa: E402

APP = 2
VERSION = "0.3.5"  # Lightweight plugin's independent release version.


def _version():
    # The PyInstaller executable is also the headless Ragtime plugin.
    # Its authoritative app version is embedded from the same pyproject.toml
    # used by the standalone build, never a separately installed PixelQSO.
    if getattr(sys, "frozen", False):
        import tomllib
        with (Path(sys._MEIPASS) / "pyproject.toml").open("rb") as f:
            return str(tomllib.load(f)["project"]["version"])
    return VERSION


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
    plugin = Plugin(app=APP, name="PixelQSO", version=_version(), max_data=4096)
    bridge = PixelQSOBridge(plugin, command_port, kiss_port)
    process = [None]
    bridge_ready = False

    def ensure_bridge():
        nonlocal bridge_ready
        if bridge_ready or not start_bridge:
            return True
        try:
            bridge.start()
        except OSError as exc:
            plugin.log("PixelQSO optional editor bridge unavailable: %s" % exc)
            tab.progress = "Editor bridge unavailable; native card exchange still works"
            tab.updated()
            return False
        bridge_ready = True
        return True

    def launch(*, focus=True):
        if not ensure_bridge():
            if focus:
                plugin.note("Editor bridge ports are busy. Close the conflicting application and retry Open PixelQSO editor.")
            return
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
        command, error = resolve_command()
        if not command:
            # This is an optional application, not a failed Ragtime plugin.
            # The native card picker, sending and inline receiving still work.
            tab.progress = ("Editor unavailable; use More > Configure editor"
                            if error else "Editor not installed")
            tab.updated()
            plugin.log("%s Native PixelQSO card exchange remains available. "
                       "Install the standalone app or choose More > Configure editor." %
                       (error or "Editor not installed."))
            if focus:
                configure_editor()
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
            plugin.log("Cannot launch configured PixelQSO editor: %s" % exc)
            tab.progress = "Cannot launch editor; use More > Configure editor"
            tab.updated()
            if focus:
                configure_editor()

    def configure_editor():
        """A normal Ragtime dialog, not a system package installer."""
        if not plugin.has_tabs:
            plugin.note("Set PIXELQSO_RAGTIME_APP to the standalone editor's absolute path.")
            return
        tab.show()
        existing = os.environ.get("PIXELQSO_RAGTIME_APP", "").strip() or saved_command()
        plugin.ask(
            "PixelQSO editor setup",
            fields=[ui.text_field("command", "Launch command",
                                  value=existing, max=512)],
            text=("PixelQSO's editor is optional and installed separately. "
                  "Enter its executable path (for example /home/user/pixelqso/.venv/bin/pixel-qso). "
                  "Leave blank to use automatic detection. No packages are installed."),
            tab="pixelqso", on_answer=save_editor_setup)

    def save_editor_setup(values):
        if not values:
            return
        raw = str(values.get("command", "")).strip()
        if raw and not parse_command(raw):
            plugin.tell("That executable was not found. Install PixelQSO first, then "
                        "choose its full executable path (not the project directory).",
                        tab="pixelqso")
            return
        try:
            save_command(raw)
        except (OSError, ValueError) as exc:
            plugin.tell("Could not save PixelQSO editor setup: %s" % exc,
                        tab="pixelqso")
            return
        # A process-level override remains authoritative by design.
        if os.environ.get("PIXELQSO_RAGTIME_APP", "").strip():
            plugin.note("PIXELQSO_RAGTIME_APP overrides saved editor setup. "
                        "Unset it and restart Ragtime to use this preference.")
            return
        command, issue = resolve_command()
        if command:
            launch()
        else:
            tab.progress = "Editor unavailable; use More > Configure editor"
            tab.updated()
            plugin.tell((issue or "No editor found.") +
                        " The native card picker works without the external app.",
                        tab="pixelqso")

    tab = PixelQSOTab(plugin, bridge, launch, configure_editor)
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
        # The editor bridge is optional; a port conflict must never stop
        # the native Ragtime plugin. Opening the editor retries the bind.
        if start_bridge and ensure_bridge():
            if auto_start_editor and os.environ.get("PIXELQSO_RAGTIME_AUTOSTART", "0").strip() == "1":
                launch(focus=False)
        # Keep checked PixelQSO fragments across plugin restarts. The receive
        # cache is operator-scoped and never publishes its old chat cards
        # when restored; new copies advance the existing assembly.
        tab.restore_receive_history()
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
            tab.prepare_send(call)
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
