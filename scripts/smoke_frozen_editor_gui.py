#!/usr/bin/env python3
"""Exercise the frozen Ragtime plugin's on-demand editor GUI on an isolated X11 display.

Requires DISPLAY to point to a disposable Xvfb screen. The caller must ensure
the test profile has no radio devices and no real data2g host connection.
This is a local integration test, not a unit test. It leaves the normal
Ragtime profile and noVNC desktop untouched.
"""
import argparse
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import tempfile
import threading
import time
import signal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    plugin_dir = args.plugin_dir.resolve()
    manifest = json.loads((plugin_dir / "plugin.json").read_text())
    with tempfile.TemporaryDirectory(prefix="ragtime-frozen-editor-") as root:
        env = os.environ.copy()
        root = Path(root)
        env.update({
            "HOME": str(root),
            "PIXELQSO_DATA_DIR": str(root / "data"),
            "PIXELQSO_RAGTIME_RX_CACHE": str(root / "rx.json"),
            "PIXELQSO_RAGTIME_AUTOSTART": "0",
            "PIXELQSO_MANAGED_EDITOR_HOME": str(root / "managed"),
            "PIXELQSO_RAGTIME_EXTERNAL_PID_FILE": str(root / "editor.pid"),
            "PIXELQSO_DATA2G_LOCAL_HOST": "false",
            "PIXELQSO_DATA2G_HOST": "127.0.0.1",
            "RAGTIME_PLUGIN_DIR": str(plugin_dir),
        })
        with socket.socket() as first, socket.socket() as second:
            first.bind(("127.0.0.1", 0))
            second.bind(("127.0.0.1", 0))
            env["PIXELQSO_RAGTIME_COMMAND_PORT"] = str(first.getsockname()[1])
            env["PIXELQSO_RAGTIME_KISS_PORT"] = str(second.getsockname()[1])

        proc = subprocess.Popen(manifest["run"], cwd=str(plugin_dir), env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, bufsize=1)
        messages = queue.Queue()
        def receive():
            for line in proc.stdout:
                try:
                    messages.put(json.loads(line))
                except ValueError as exc:
                    messages.put(exc)
        reader = threading.Thread(target=receive, daemon=True)
        reader.start()
        editor_pid = None
        try:
            hello = messages.get(timeout=args.timeout)
            if isinstance(hello, Exception):
                raise hello
            assert hello["method"] == "hello", hello
            assert hello["params"]["version"] == manifest["version"], hello
            response = {
                "jsonrpc": "2.0", "id": hello["id"],
                "result": {
                    "api": 1, "call": "N0PXS", "ragtime": "smoke",
                    "tabs": True, "cards": True,
                    "max_data": {"broadcast": 4096, "session": 4096},
                },
            }
            proc.stdin.write(json.dumps(response) + "\n")
            proc.stdin.flush()
            # The only operator action: explicitly choose Open editor.
            proc.stdin.write(json.dumps({
                "jsonrpc": "2.0", "method": "menu.invoked",
                "params": {"item": "editor", "call": "N0PXS", "from": "other"},
            }) + "\n")
            proc.stdin.flush()

            deadline = time.monotonic() + args.timeout
            pid_file = root / "editor.pid"
            while time.monotonic() < deadline:
                if pid_file.exists():
                    editor_pid = int(pid_file.read_text().split(":", 1)[0])
                    try:
                        os.kill(editor_pid, 0)
                    except OSError:
                        editor_pid = None
                    if editor_pid:
                        break
                if proc.poll() is not None:
                    break
                time.sleep(.25)
            assert editor_pid, "Open editor did not spawn a frozen executable"
            staged = list((root / "managed").rglob("PixelQSO"))
            assert len(staged) == 1 and staged[0].is_file(), staged
            print("EDITOR_BUNDLED_AND_RUNNING", editor_pid, staged[0])
            if os.environ.get("DISPLAY"):
                title = "Pixel QSO"
                # Frozen onefile extraction can be much slower on the hosted
                # Ubuntu runner than on our warm local development machine.
                deadline = time.monotonic() + args.timeout
                while time.monotonic() < deadline:
                    try:
                        os.kill(editor_pid, 0)
                    except OSError:
                        proc.kill()
                        _, diagnostics = proc.communicate(timeout=5)
                        raise AssertionError("Frozen editor exited before Qt window: " +
                                             diagnostics[-5000:])
                    # os.kill(pid, 0) also succeeds for Linux zombies.
                    proc_stat = Path("/proc/%d/stat" % editor_pid)
                    if proc_stat.exists():
                        try:
                            state = proc_stat.read_text().rsplit(")", 1)[1].strip().split()[0]
                        except (OSError, IndexError):
                            state = ""
                        if state == "Z":
                            proc.kill()
                            _, diagnostics = proc.communicate(timeout=5)
                            raise AssertionError("Frozen editor crashed before Qt window: " +
                                                 diagnostics[-5000:])
                    tree = subprocess.run(["xwininfo", "-root", "-tree"],
                                          capture_output=True, text=True,
                                          env=env, timeout=4)
                    if title in tree.stdout:
                        print("REAL_EDITOR_WINDOW_CONFIRMED", title)
                        break
                    time.sleep(.5)
                else:
                    proc.kill()
                    _, errors = proc.communicate(timeout=5)
                    raise AssertionError("Frozen PixelQSO window missing after %ds. "
                                         "Plugin diagnostics: %s" %
                                         (args.timeout, errors[-5000:]))

            proc.stdin.write(json.dumps({
                "jsonrpc": "2.0", "method": "shutdown", "id": 12345,
                "params": {},
            }) + "\n")
            proc.stdin.flush()
            proc.wait(timeout=10)
            assert proc.returncode == 0, "Plugin shutdown failed"
            os.kill(editor_pid, 0)  # editor is intentionally independent
            print("PLUGIN_SHUTDOWN_KEEPS_EDITOR_ALIVE")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if editor_pid is not None:
                try:
                    os.kill(editor_pid, signal.SIGTERM)
                except OSError:
                    pass


if __name__ == "__main__":
    main()
