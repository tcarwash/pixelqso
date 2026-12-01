#!/usr/bin/env python3
"""Build reproducible ZIPs for Ragtime Settings > Plugins > Install plugin.

The archive contains one pixelqso/ folder with an App 2 manifest, native
Ragtime tab, PixelQSO Data2G bridge and complete Ragtime Python SDK.
No executable path, virtualenv or local application state is distributed.

    python3 scripts/build_ragtime_plugin.py --ragtime ../ragtime
    python3 scripts/build_ragtime_plugin.py --ragtime ../ragtime --platform windows

Ragtime's Python SDK is redistributed under the upstream MIT license.
PixelQSO's editor is a separate optional application; its runtime is not
embedded in this lightweight plugin distribution.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "integrations" / "ragtime"
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "tests", "test"}
SKIP_EXT = {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".log"}
PYTHON_COMMANDS = {"unix": ["python3", "main.py"],
                   "windows": ["py", "-3", "main.py"]}


def git_revision(path: Path) -> str:
    return subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()


def module_files(root: Path):
    if not root.is_dir():
        raise FileNotFoundError(root)
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Refusing symlink in plugin ZIP: " + str(path))
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part.startswith(".") or part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix.lower() in SKIP_EXT:
            continue
        yield rel, path


def output_archive(ragtime: Path, output: Path | None, platform: str) -> Path:
    if platform not in PYTHON_COMMANDS:
        raise ValueError("Unknown target platform: " + platform)
    sdk = ragtime / "plugins" / "python" / "ragtime_plugin"
    if not (sdk / "__init__.py").is_file():
        raise FileNotFoundError("Missing Ragtime Python SDK: " + str(sdk))
    if not (ragtime / "LICENSE").is_file():
        raise FileNotFoundError("Missing Ragtime SDK license: " + str(ragtime / "LICENSE"))
    manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
    if (manifest.get("id"), manifest.get("api"), manifest.get("app")) != ("pixelqso", 1, 2):
        raise ValueError("Unexpected PixelQSO Ragtime plugin identity")
    if "tabs" not in manifest.get("uses", []):
        raise ValueError("The plugin must declare Ragtime native tabs")
    if (PLUGIN / "pixelqso_transfer.py").read_bytes() != (ROOT / "pixelqso" / "transfer.py").read_bytes():
        raise ValueError("Bundled PQI2 parser is out of sync with PixelQSO; refresh from pixelqso/transfer.py")
    manifest["commit"] = git_revision(ROOT)
    manifest["run"] = PYTHON_COMMANDS[platform]
    version = str(manifest["version"])
    destination = output or ROOT / "dist" / (
        "pixelqso-ragtime-" + version + ("-windows" if platform == "windows" else "") + ".zip")
    destination.parent.mkdir(parents=True, exist_ok=True)
    entries = {
        "pixelqso/plugin.json": (json.dumps(manifest, indent=2) + "\n").encode("utf-8"),
        "pixelqso/LICENSE-RAGTIME-SDK": (ragtime / "LICENSE").read_bytes(),
    }
    for folder, prefix in ((PLUGIN, "pixelqso"), (sdk, "pixelqso/ragtime_plugin")):
        for relative, path in module_files(folder):
            # The source plugin bundles Ragtime's SDK for a direct
            # plugin.json install. The ZIP deliberately takes its SDK and
            # MIT license from the Ragtime checkout supplied to this
            # builder, as before, without duplicate ZIP members.
            if folder == PLUGIN and (relative.parts[0] == "ragtime_plugin" or
                                     relative.as_posix() == "LICENSE-RAGTIME-SDK"):
                continue
            key = (PurePosixPath(prefix) / PurePosixPath(relative.as_posix())).as_posix()
            if key in entries:
                if key == "pixelqso/plugin.json":
                    continue  # Release metadata (commit and platform) replaces source manifest
                raise ValueError("Duplicate plugin ZIP member: " + key)
            entries[key] = path.read_bytes()
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in sorted(entries):
            member = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            member.external_attr = 0o100644 << 16
            zf.writestr(member, entries[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(destination) as zf:
        if zf.testzip() is not None:
            raise ValueError("Plugin ZIP failed CRC integrity check")
        names = set(zf.namelist())
        essential = ("pixelqso/plugin.json", "pixelqso/main.py",
                     "pixelqso/bridge.py", "pixelqso/native_tab.py",
                     "pixelqso/pixelqso_transfer.py", "pixelqso/editor_command.py",
                     "pixelqso/ragtime_plugin/plugin.py",
                     "pixelqso/ragtime_plugin/ui.py", "pixelqso/LICENSE-RAGTIME-SDK")
        for key in essential:
            if key not in names:
                raise ValueError("Missing plugin ZIP member: " + key)
        if any(not name.startswith("pixelqso/") for name in names):
            raise ValueError("Plugin ZIP may contain only the pixelqso/ root")
    print("Built %s (%s bytes, %d files)" % (destination, destination.stat().st_size, len(entries)))
    print("PixelQSO %s @ %s; Ragtime SDK @ %s" % (
        version, manifest["commit"][:7], git_revision(ragtime)[:7]))
    print("Install from Ragtime > Settings > Plugins > Install plugin... > select ZIP")
    return destination


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ragtime", type=Path, default=ROOT.parent / "ragtime",
                        help="Ragtime checkout containing plugins/python/ragtime_plugin")
    parser.add_argument("--platform", choices=tuple(PYTHON_COMMANDS), default="unix",
                        help="Target launcher, not host platform (unix or windows)")
    parser.add_argument("--output", type=Path, help="Override output ZIP filename")
    args = parser.parse_args(argv)
    try:
        output_archive(args.ragtime.resolve(), args.output, args.platform)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, "Cannot package PixelQSO Ragtime plugin: %s\n" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
