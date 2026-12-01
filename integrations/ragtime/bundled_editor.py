"""Stage a verified, versioned PixelQSO executable bundled inside a Ragtime plugin.

The native Ragtime tab never needs this module or the editor. Staging happens
only when the operator chooses "Open editor". A staged editor lives outside
Ragtime's replaceable plugin directory, so plugin upgrades don't overwrite a
running executable (especially on Windows).
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import tempfile
from pathlib import Path

# In the frozen --ragtime-plugin process, __file__ is inside PyInstaller's
# ephemeral extraction directory. Ragtime supplies the *installed* plugin
# directory in its child environment. GUI/editor subprocesses do not use this.
PLUGIN_DIR = Path(os.environ.get("RAGTIME_PLUGIN_DIR") or
                  Path(__file__).resolve().parent)
MANIFEST_NAME = "bundled-editor.json"
MAX_EDITOR_BYTES = 200 * 1024 * 1024
COPY_CHUNK = 1024 * 1024


class BundleError(ValueError):
    """The package cannot safely provide its advertised desktop editor."""


def bundle_present():
    return (PLUGIN_DIR / MANIFEST_NAME).is_file()


def _platform_id():
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return "unknown"


def _architecture():
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        return "x86_64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return machine


def managed_home():
    custom = os.environ.get("PIXELQSO_MANAGED_EDITOR_HOME", "").strip()
    if custom:
        return Path(custom).expanduser()
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or
                    Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Caches"
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or
                    Path.home() / ".cache")
    return root / "PixelQSO" / "managed-editors"


def read_manifest():
    """Validate metadata before writing or executing anything."""
    try:
        doc = json.loads((PLUGIN_DIR / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise BundleError("Bundled editor manifest is missing or unreadable") from exc
    if not isinstance(doc, dict) or doc.get("format") != 1:
        raise BundleError("Unsupported bundled editor manifest")
    if doc.get("platform") != _platform_id() or doc.get("architecture") != _architecture():
        raise BundleError("Bundled editor is for a different operating system or CPU")
    name = doc.get("file")
    filename = doc.get("executable")
    checksum = doc.get("sha256")
    length = doc.get("size")
    version = doc.get("version")
    if (not isinstance(name, str) or
            name not in ("editor/PixelQSO", "editor/PixelQSO.exe",
                         "editor/PixelQSO.app.zip") or
            not isinstance(filename, str) or
            filename not in ("PixelQSO", "PixelQSO.exe",
                             "PixelQSO.app/Contents/MacOS/PixelQSO") or
            (doc["platform"] == "macos" and
             (name, filename) != ("editor/PixelQSO.app.zip",
                                  "PixelQSO.app/Contents/MacOS/PixelQSO")) or
            (doc["platform"] != "macos" and name.split("/")[-1] != filename) or
            not isinstance(checksum, str) or
            re.fullmatch("[0-9a-f]{64}", checksum) is None or
            type(length) is not int or not 1 <= length <= MAX_EDITOR_BYTES or
            not isinstance(version, str) or
            re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,63}", version) is None):
        raise BundleError("Bundled editor metadata is malformed")
    if (doc["platform"] == "windows") != filename.endswith(".exe"):
        raise BundleError("Bundled editor executable does not match platform")
    return doc


def _hash_file(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(COPY_CHUNK), b""):
            sha.update(block)
    return sha.hexdigest()


def _stage_macos(source, home, target_dir, executable, doc):
    """Preserve signed .app resources and permissions via macOS ditto.

    The native Ragtime process can have staged this same app already.
    Never delete or replace an existing running application bundle.
    """
    if _hash_file(source) != doc["sha256"]:
        raise BundleError("Bundled macOS editor checksum does not match release metadata")
    if target_dir.is_symlink() or home.is_symlink():
        raise BundleError("Managed editor directory must not contain symbolic links")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if executable.is_file() and os.access(executable, os.X_OK):
        return str(executable)
    if target_dir.exists():
        for _ in range(100):
            if executable.is_file() and os.access(executable, os.X_OK):
                return str(executable)
            time.sleep(.25)
        raise BundleError("Incomplete macOS editor staging; check managed app directory")
    # One installer claims this version/hash directory. Other concurrent
    # callers wait for the executable to appear instead of overwriting it.
    try:
        target_dir.mkdir(mode=0o700)
    except FileExistsError:
        return _stage_macos(source, home, target_dir, executable, doc)
    try:
        subprocess.run(["ditto", "-x", "-k", str(source), str(target_dir)],
                       check=True, timeout=180, stdout=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise BundleError("Could not unpack the bundled macOS application") from exc
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise BundleError("macOS app bundle missing executable after staging")
    return str(executable)


def stage_editor():
    """Return absolute executable path after SHA-256 verification.

    Never run an unverified file. The staged artifact is unique to version and
    hash; older versions stay in place while their processes are still alive.
    """
    doc = read_manifest()
    source = PLUGIN_DIR / doc["file"]
    if source.is_symlink() or not source.is_file():
        raise BundleError("Bundled editor payload is missing or is a symbolic link")
    if source.stat().st_size != doc["size"]:
        raise BundleError("Bundled editor payload size does not match release metadata")
    home = managed_home()
    edition = "v%s-%s" % (doc["version"], doc["sha256"][:16])
    target_dir = home / edition
    target = target_dir / doc["executable"]
    if doc["platform"] == "macos":
        return _stage_macos(source, home, target_dir, target, doc)
    if home.is_symlink() or target_dir.is_symlink() or target.is_symlink():
        raise BundleError("Managed editor directory must not contain symbolic links")
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    if target.exists():
        if (target.is_file() and target.stat().st_size == doc["size"] and
                _hash_file(target) == doc["sha256"]):
            if os.name != "nt":
                target.chmod(0o700)
            return str(target)
        raise BundleError("Staged editor was changed; remove the damaged managed copy")

    fd, temporary = tempfile.mkstemp(prefix=".pixelqso-editor-", dir=target_dir)
    try:
        hasher = hashlib.sha256()
        size = 0
        with os.fdopen(fd, "wb") as dest, source.open("rb") as src:
            for chunk in iter(lambda: src.read(COPY_CHUNK), b""):
                size += len(chunk)
                if size > doc["size"]:
                    raise BundleError("Bundled editor payload exceeds its declared size")
                dest.write(chunk)
                hasher.update(chunk)
            dest.flush()
            os.fsync(dest.fileno())
        if size != doc["size"] or hasher.hexdigest() != doc["sha256"]:
            raise BundleError("Bundled editor checksum does not match release metadata")
        if os.name != "nt":
            os.chmod(temporary, 0o700)
        try:
            # Publish *only if absent*. Unlike os.replace, an exclusive hard
            # link never overwrites a binary another plugin instance launched.
            # The temporary file is on the same filesystem.
            os.link(temporary, target)
        except FileExistsError:
            # A second Ragtime instance may have installed it first.
            if not (target.is_file() and target.stat().st_size == doc["size"] and
                    _hash_file(target) == doc["sha256"]):
                raise BundleError("Concurrent staged editor did not verify")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return str(target)
