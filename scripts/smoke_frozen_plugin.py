#!/usr/bin/env python3
"""Smoke-test the real frozen PixelQSO executable as a Ragtime plugin.

No Ragtime, Qt window, real modem or radio hardware is required. The frozen
executable must emit a valid protocol hello on redirected stdout and answer a
shutdown request. Works with Linux, Windows and macOS GUI-subsystem executables.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import tomllib


def run(executable=None, *, plugin_dir=None, timeout=45):
    if plugin_dir is not None:
        plugin_dir = Path(plugin_dir).resolve()
        manifest = json.loads((plugin_dir / "plugin.json").read_text())
        argv = list(manifest["run"])
        if os.name == "nt" and "/" in argv[0]:
            argv[0] = str(plugin_dir / argv[0])
        cwd = str(plugin_dir)
    else:
        argv = [str(Path(executable).resolve()), "--ragtime-plugin"]
        cwd = None
    with tempfile.TemporaryDirectory(prefix="pixelqso-frozen-ragtime-") as root:
        env = os.environ.copy()
        env["PIXELQSO_DATA_DIR"] = os.path.join(root, "data")
        env["PIXELQSO_RAGTIME_RX_CACHE"] = os.path.join(root, "receive.json")
        env["PIXELQSO_RAGTIME_AUTOSTART"] = "0"
        # The bridge requires distinct nonzero ports, even for a local test.
        # Select ephemeral loopback ports and release them before the handshake.
        with socket.socket() as a, socket.socket() as b:
            a.bind(("127.0.0.1", 0))
            b.bind(("127.0.0.1", 0))
            env["PIXELQSO_RAGTIME_COMMAND_PORT"] = str(a.getsockname()[1])
            env["PIXELQSO_RAGTIME_KISS_PORT"] = str(b.getsockname()[1])
        if plugin_dir is not None:
            env["RAGTIME_PLUGIN_DIR"] = str(plugin_dir)
        proc = subprocess.Popen(argv,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, bufsize=1,
                                cwd=cwd, env=env)
        first = queue.Queue(maxsize=1)
        reader = threading.Thread(target=lambda: first.put(proc.stdout.readline()),
                                  daemon=True)
        reader.start()
        try:
            try:
                line = first.get(timeout=timeout)
            except queue.Empty:
                raise AssertionError("Frozen PixelQSO did not send Ragtime hello")
            if not line:
                stdout, error = proc.communicate(timeout=5)
                raise AssertionError("Frozen PixelQSO exited without Ragtime hello: " +
                                     error[-2000:])
            hello = json.loads(line)
            assert hello["method"] == "hello", hello
            assert hello["params"]["app"] == 2, hello
            assert hello["params"]["name"] == "PixelQSO", hello
            with (Path(__file__).resolve().parents[1] / "pyproject.toml").open("rb") as f:
                expected_version = tomllib.load(f)["project"]["version"]
            assert hello["params"]["version"] == expected_version, (
                "Frozen plugin version disagrees with standalone release",
                hello["params"]["version"], expected_version)
            ident = hello["id"]
            response = {
                "jsonrpc": "2.0",
                "id": ident,
                "result": {
                    "api": 1, "ragtime": "smoke", "call": "N0PXA",
                    "tabs": True, "cards": True,
                    "max_data": {"broadcast": 4096, "session": 4096},
                },
            }
            proc.stdin.write(json.dumps(response) + "\n")
            proc.stdin.flush()
            proc.stdin.write(json.dumps({
                "jsonrpc": "2.0", "method": "shutdown",
                "id": 98765, "params": {},
            }) + "\n")
            proc.stdin.flush()
            rest, error = proc.communicate(timeout=timeout)
            messages = [json.loads(row) for row in rest.splitlines() if row.strip()]
            assert proc.returncode == 0, (proc.returncode, error[-2000:])
            assert any(m.get("id") == 98765 for m in messages), messages
            print("Frozen PixelQSO Ragtime hello/shutdown OK:",
                  hello["params"].get("version"), "no external Python runtime")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--executable", help="Full path to frozen desktop build")
    group.add_argument("--plugin-dir", help="Extracted Ragtime plugin directory")
    args = parser.parse_args(argv)
    run(args.executable, plugin_dir=args.plugin_dir)


if __name__ == "__main__":
    main()
