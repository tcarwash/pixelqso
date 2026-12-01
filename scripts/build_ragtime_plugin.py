#!/usr/bin/env python3
"""Build reproducible ZIPs for Ragtime Settings > Plugins > Install plugin.

The lightweight archive contains the native Ragtime tab, Data2G bridge and
complete Ragtime Python SDK. With --bundled-editor, it also includes a
PyInstaller desktop executable from the *same build* as the standalone app.
Staging happens on the first Open editor action, never during installation.

    python3 scripts/build_ragtime_plugin.py --ragtime ../ragtime
    python3 scripts/build_ragtime_plugin.py --ragtime ../ragtime \
        --platform unix --architecture x86_64 --bundled-editor dist/PixelQSO

Ragtime's Python SDK is redistributed under the upstream MIT license. The
200 MiB uncompressed plugin cap is enforced before any ZIP is published.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform as host_platform
import re
import stat
import tomllib
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "integrations" / "ragtime"
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "tests", "test"}
SKIP_EXT = {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".log"}
PYTHON_COMMANDS = {"unix": ["python3", "main.py"],
                   "windows": ["py", "-3", "main.py"],
                   "macos": ["python3", "main.py"]}
MAX_UNPACKED = 200 * 1024 * 1024  # Ragtime PluginsDialog::MAX_UNZIPPED
ARCHITECTURES = {"x86_64", "arm64"}


def default_architecture():
    machine = host_platform.machine().lower()
    return "arm64" if machine in ("aarch64", "arm64") else "x86_64"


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


def output_archive(ragtime: Path, output: Path | None, platform: str,
                   *, bundled_editor: Path | None = None,
                   architecture: str | None = None) -> Path:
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
        "pixelqso-ragtime-" + version + ("-windows" if platform == "windows" else "-macos" if platform == "macos" else "") + ".zip")
    destination.parent.mkdir(parents=True, exist_ok=True)
    entries = {
        "pixelqso/plugin.json": (json.dumps(manifest, indent=2) + "\n").encode("utf-8"),
        "pixelqso/LICENSE-RAGTIME-SDK": (ragtime / "LICENSE").read_bytes(),
    }
    if bundled_editor is not None:
        # One authoritative application version for both deliverables.
        # The legacy lightweight plugin keeps its existing independent
        # version, but a self-contained package is an application release.
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        app_version = str(project["project"]["version"])
        if re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,63}", app_version) is None:
            raise ValueError("Invalid standalone PixelQSO application version")
        manifest["version"] = version = app_version
        architecture = architecture or default_architecture()
        if architecture not in ARCHITECTURES:
            raise ValueError("Unsupported editor CPU architecture: " + architecture)
        if bundled_editor.is_symlink() or not bundled_editor.is_file():
            raise ValueError("Editor must be an ordinary bundled executable file")
        size = bundled_editor.stat().st_size
        if not 1 <= size < MAX_UNPACKED:
            raise ValueError("Bundled editor exceeds Ragtime's 200 MiB unpacked limit")
        executable = ("PixelQSO.exe" if platform == "windows" else
                      "PixelQSO.app/Contents/MacOS/PixelQSO" if platform == "macos"
                      else "PixelQSO")
        payload_name = ("PixelQSO.app.zip" if platform == "macos" else executable)
        if platform == "windows" and bundled_editor.suffix.lower() != ".exe":
            raise ValueError("Windows plugin needs a PixelQSO.exe build")
        if platform == "unix" and bundled_editor.suffix.lower() == ".exe":
            raise ValueError("Linux plugin needs an ELF PixelQSO build")
        if platform == "macos" and not bundled_editor.name.endswith(".zip"):
            raise ValueError("macOS plugin needs a ditto-packed PixelQSO.app.zip")
        if platform == "unix" and sys.platform == "darwin":
            raise ValueError("Use --platform macos for macOS .app bundles")
        if platform == "unix" and architecture != default_architecture():
            raise ValueError("Cross-architecture executable packaging is unsupported")
        with bundled_editor.open("rb") as source:
            signature = source.read(4)
        if platform == "macos":
            if signature[:2] != b"PK":
                raise ValueError("macOS editor payload must be an application ZIP")
            with zipfile.ZipFile(bundled_editor) as nested:
                members = nested.infolist()
                if len(members) > 10000:
                    raise ValueError("macOS app archive has too many members")
                if sum(m.file_size for m in members) > 1024 * 1024 * 1024:
                    raise ValueError("macOS app archive would expand beyond 1 GiB")
                required = {"PixelQSO.app/Contents/MacOS/PixelQSO",
                            "PixelQSO.app/Contents/Info.plist"}
                names = set()
                for member in members:
                    name = member.filename
                    parts = Path(name).parts
                    if (not name.startswith(("PixelQSO.app/", "__MACOSX/PixelQSO.app/")) or
                            name.startswith("/") or "\\" in name or
                            ".." in parts):
                        raise ValueError("macOS app archive has unsafe paths")
                    # ditto --sequesterRsrc stores Apple resource forks under
                    # __MACOSX; it is not an application executable path.
                    if name.startswith("__MACOSX/"):
                        continue
                    if stat.S_ISLNK(member.external_attr >> 16):
                        target = nested.read(member).decode("utf-8")
                        if target.startswith("/") or "\\" in target:
                            raise ValueError("macOS app archive has unsafe symlink")
                        path = list(parts[:-1])
                        for component in target.split("/"):
                            if component == "..":
                                if len(path) <= 1:
                                    raise ValueError("macOS app symlink escapes bundle")
                                path.pop()
                            elif component not in ("", "."):
                                path.append(component)
                    names.add(name)
                if not required <= names or nested.testzip() is not None:
                    raise ValueError("macOS bundle is incomplete or damaged")
        elif signature[:2] != (b"MZ" if platform == "windows" else b"\x7fE"):
            raise ValueError("Bundled editor does not match expected PE/ELF platform")
        payload = bundled_editor.read_bytes()
        checksum = hashlib.sha256(payload).hexdigest()
        editor_metadata = {
            "format": 1,
            "version": version,
            "source_commit": manifest["commit"],
            "platform": "windows" if platform == "windows" else "macos" if platform == "macos" else "linux",
            "architecture": architecture,
            "file": "editor/" + payload_name,
            "executable": executable,
            "size": size,
            "sha256": checksum,
        }
        # Ragtime launches the *same frozen application* in its protocol
        # mode. Do not require a separately installed Python interpreter.
        # Its ZIP extractor doesn't preserve executable permissions on Unix:
        # invoke a tiny /bin/sh script which hashes before chmod + exec.
        if platform == "windows":
            manifest["run"] = ["editor/PixelQSO.exe", "--ragtime-plugin"]
        elif platform == "macos":
            # Outer Ragtime ZIP cannot preserve .app symlinks, signing metadata,
            # or executable flags. The inner ditto archive can, and is checked
            # in full before staging outside Ragtime's replaceable plugin dir.
            script = (
                "#!/bin/sh\n"
                "set -eu\n"
                "cd \"${RAGTIME_PLUGIN_DIR:-.}\"\n"
                "bundle=./editor/PixelQSO.app.zip\n"
                "test -f \"$bundle\" || exit 1\n"
                "actual=$(shasum -a 256 \"$bundle\" | cut -d ' ' -f1)\n"
                "test \"$actual\" = '%s' || { echo 'PixelQSO app checksum mismatch' >&2; exit 1; }\n"
                "home=\"${PIXELQSO_MANAGED_EDITOR_HOME:-$HOME/Library/Caches/PixelQSO/managed-editors}\"\n"
                "stage=\"$home/v%s-%s\"\n"
                "binary=\"$stage/PixelQSO.app/Contents/MacOS/PixelQSO\"\n"
                "if [ ! -x \"$binary\" ]; then\n"
                "  mkdir -p \"$home\"\n"
                "  if mkdir \"$stage\" 2>/dev/null; then\n"
                "    ditto -x -k \"$bundle\" \"$stage\"\n"
                "  else\n"
                "    attempts=0\n"
                "    until [ -x \"$binary\" ] || [ \"$attempts\" -ge 100 ]; do\n"
                "      sleep 0.25\n"
                "      attempts=$((attempts + 1))\n"
                "    done\n"
                "  fi\n"
                "fi\n"
                "test -x \"$binary\" || { echo 'PixelQSO app staging failed' >&2; exit 1; }\n"
                "exec \"$binary\" --ragtime-plugin\n"
            ) % (checksum, version, checksum[:16])
            entries["pixelqso/run-ragtime-plugin.sh"] = script.encode("utf-8")
            manifest["run"] = ["sh", "run-ragtime-plugin.sh"]
        else:
            script = (
                "#!/bin/sh\n"
                "set -eu\n"
                "cd \"${RAGTIME_PLUGIN_DIR:-.}\"\n"
                "bundle=./editor/PixelQSO\n"
                "test -f \"$bundle\" || { echo 'PixelQSO plugin executable missing' >&2; exit 1; }\n"
                "actual=$(sha256sum \"$bundle\")\n"
                "actual=${actual%%%% *}\n"
                "test \"$actual\" = '%s' || { echo 'PixelQSO plugin checksum mismatch' >&2; exit 1; }\n"
                "chmod u+x \"$bundle\"\n"
                "exec \"$bundle\" --ragtime-plugin\n"
            ) % checksum
            entries["pixelqso/run-ragtime-plugin.sh"] = script.encode("utf-8")
            manifest["run"] = ["sh", "run-ragtime-plugin.sh"]
        entries["pixelqso/editor/" + payload_name] = payload
        entries["pixelqso/bundled-editor.json"] = (
            json.dumps(editor_metadata, sort_keys=True, indent=2) + "\n"
        ).encode("utf-8")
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
    if bundled_editor is not None:
        # The headless *frozen* plugin reads pyproject.toml embedded in the
        # executable for its hello version. It ignores the lightweight
        # Python plugin's independent VERSION constant.
        entries["pixelqso/plugin.json"] = (
            json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    unpacked = sum(len(data) for data in entries.values())
    if unpacked > MAX_UNPACKED:
        raise ValueError("Plugin unpacks to %d bytes, exceeding Ragtime's 200 MiB limit" %
                         unpacked)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in sorted(entries):
            member = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            member.external_attr = 0o100644 << 16
            zf.writestr(member, entries[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(destination) as zf:
        if zf.testzip() is not None:
            raise ValueError("Plugin ZIP failed CRC integrity check")
        if sum(item.file_size for item in zf.infolist()) != unpacked:
            raise ValueError("Unexpected unpacked size in ZIP")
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
                        help="Target launcher/platform (unix, windows or macos)")
    parser.add_argument("--output", type=Path, help="Override output ZIP filename")
    parser.add_argument("--bundled-editor", type=Path,
                        help="Optional PyInstaller executable or ditto-created macOS .app ZIP")
    parser.add_argument("--architecture", choices=sorted(ARCHITECTURES),
                        help="Editor CPU architecture, default host architecture")
    args = parser.parse_args(argv)
    try:
        output_archive(args.ragtime.resolve(), args.output, args.platform,
                       bundled_editor=args.bundled_editor,
                       architecture=args.architecture)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, "Cannot package PixelQSO Ragtime plugin: %s\n" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
