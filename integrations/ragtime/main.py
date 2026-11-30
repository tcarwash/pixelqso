"""Ragtime API 1 plugin for PixelQSO (App number 2)."""
import os
import shlex
import shutil
import subprocess
import sys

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
VERSION = "0.2.0"


def make_plugin(command_port=None, kiss_port=None, *, start_bridge=True):
    """Construct the plugin; no ports are bound until Ragtime answers hello."""
    command_port = command_port or os.environ.get("PIXELQSO_RAGTIME_COMMAND_PORT", "18300")
    kiss_port = kiss_port or os.environ.get("PIXELQSO_RAGTIME_KISS_PORT", "18100")
    plugin = Plugin(app=APP, name="PixelQSO", version=VERSION, max_data=4096)
    bridge = PixelQSOBridge(plugin, command_port, kiss_port)
    process = [None]

    def launch():
        # The two-station bench starts the editor itself. In that case,
        # raise its existing window rather than launching a second client
        # that would replace the active local KISS socket.
        shared_pid = os.environ.get("PIXELQSO_RAGTIME_EXTERNAL_PID_FILE")
        if shared_pid:
            try:
                with open(shared_pid, encoding="ascii") as file:
                    pid_str, token = file.read().strip().split(":", 1)
                pid = int(pid_str)
                with open("/proc/%d/stat" % pid, encoding="ascii") as file:
                    current = file.read().rsplit(")", 1)[1].split()[19]
                if token == current:
                    wmctrl = shutil.which("wmctrl")
                    if wmctrl:
                        windows = subprocess.check_output([wmctrl, "-lp"],
                                                          stderr=subprocess.DEVNULL,
                                                          text=True, timeout=3)
                        for line in windows.splitlines():
                            fields = line.split(maxsplit=4)
                            if len(fields) >= 3 and fields[2] == str(pid):
                                subprocess.run([wmctrl, "-ia", fields[0]], check=False,
                                               stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL, timeout=3)
                                return
                    plugin.note("PixelQSO editor is already running in its own window.")
                    return
            except (OSError, ValueError, subprocess.CalledProcessError,
                    subprocess.TimeoutExpired):
                pass
        if process[0] is not None and process[0].poll() is None:
            plugin.note("PixelQSO is already running; select its window.")
            return
        configured = os.environ.get("PIXELQSO_RAGTIME_APP", "").strip()
        command = shlex.split(configured) if configured else [shutil.which("pixel-qso") or "pixel-qso"]
        env = os.environ.copy()
        # PixelQSO already reads these overrides on startup and auto-connects
        # when the station callsign is valid; don't need to patch its GUI.
        env["PIXELQSO_DATA2G_HOST"] = "127.0.0.1"
        env["PIXELQSO_DATA2G_LOCAL_HOST"] = "false"
        env["PIXELQSO_DATA2G_COMMAND_PORT"] = str(bridge.command_port)
        env["PIXELQSO_DATA2G_KISS_PORT"] = str(bridge.kiss_port)
        env["PIXELQSO_RAGTIME_OPERATOR_ACTIVITY"] = "1"
        env["PIXELQSO_RAGTIME_AUTO_RECONNECT"] = "1"
        if plugin.call:
            env["PIXELQSO_CALLSIGN"] = plugin.call
        try:
            # Child GUI must not inherit Ragtime's JSON-RPC stdin/stdout.
            # stderr remains in the plugin log for launch-time diagnostics.
            process[0] = subprocess.Popen(
                command, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, close_fds=True)
        except (OSError, ValueError) as exc:
            plugin.log("Cannot start PixelQSO: %s" % exc)
            plugin.note("PixelQSO is not installed or couldn't start. Run it separately and connect to 127.0.0.1, ports %d / %d." %
                        (bridge.command_port, bridge.kiss_port))

    tab = PixelQSOTab(plugin, bridge, launch)
    bridge.on_activity = tab.activity

    @plugin.on_ready
    def ready():
        plugin.set_menu([
            menu_item("show", "PixelQSO gallery in Ragtime"),
            menu_item("editor", "Open PixelQSO editor"),
            menu_item("invite", "Invite to exchange artwork", needs="broadcast"),
            menu_item("ragchew", "Ask for a ragchew", needs="broadcast"),
        ])
        if start_bridge:
            try:
                bridge.start()
            except OSError as exc:
                plugin.log("PixelQSO loopback bind failed: %s" % exc)
                plugin.failed = exc
                plugin.stop()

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
