"""Resolve the bundled PixelQSO editor first; use external installations
only for a lightweight/developer plugin or explicit user override.

Discovery never installs packages or runs a shell. A full plugin stages its
checksum-verified editor lazily when the operator selects Open editor.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from bundled_editor import bundle_present, stage_editor, BundleError

COMMAND_NAMES = ("pixel-qso", "pixelqso")
CONFIG_ENV = "PIXELQSO_RAGTIME_EDITOR_CONFIG"
OVERRIDE_ENV = "PIXELQSO_RAGTIME_APP"


def config_path():
    override = os.environ.get(CONFIG_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        folder = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        folder = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(folder) / "pixelqso" / "ragtime-editor.json"


def saved_command():
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
        return raw.get("command", "") if isinstance(raw.get("command"), str) else ""
    except (OSError, ValueError, TypeError, AttributeError):
        return ""


def save_command(value):
    """Persist an explicitly selected launch command across plugin upgrades."""
    value = value.strip()
    if len(value) > 512 or "\n" in value or "\r" in value or "\0" in value:
        raise ValueError("Editor command must be one line of at most 512 characters")
    path = config_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".ragtime-editor-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"command": value}, stream, indent=2)
            stream.write("\n")
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _program_path(value):
    """Find an executable, including an absolute executable omitted from PATH."""
    if not value:
        return None
    expanded = os.path.expandvars(os.path.expanduser(value))
    candidate = Path(expanded)
    has_path = candidate.is_absolute() or ("/" in expanded or "\\" in expanded)
    if has_path:
        if not candidate.is_absolute():
            candidate = (Path.cwd() / candidate).resolve()
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return str(candidate)
        return None
    found = shutil.which(expanded)
    return found if found and Path(found).is_file() else None


def parse_command(value):
    """Validate an explicit executable and keep arguments separate from a shell."""
    if not isinstance(value, str) or not value.strip():
        return None
    if len(value) > 512 or any(c in value for c in "\n\r\0"):
        return None
    try:
        tokens = shlex.split(value, posix=(os.name != "nt"))
    except ValueError:
        return None
    if os.name == "nt":
        tokens = [token[1:-1] if token.startswith('"') and token.endswith('"')
                  else token for token in tokens]
    if not tokens:
        return None
    program = _program_path(tokens[0])
    return [program, *tokens[1:]] if program else None


def _candidate_dirs():
    """Places used by pipx, uv, standard user installs and source venvs."""
    home = Path.home()
    yield Path(sys.executable).parent
    yield Path(os.environ.get("UV_TOOL_BIN_DIR") or home / ".local" / "bin")
    yield home / ".local" / "bin"
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    uv_tools = Path(os.environ.get("UV_TOOL_DIR") or data_home / "uv" / "tools")
    pipx_home = Path(os.environ.get("PIPX_HOME") or data_home / "pipx")
    for name in COMMAND_NAMES:
        yield uv_tools / name / ("Scripts" if os.name == "nt" else "bin")
        yield pipx_home / "venvs" / name / ("Scripts" if os.name == "nt" else "bin")
    yield home / ".local" / "pipx" / "venvs" / "pixel-qso" / "bin"
    if sys.platform == "darwin":
        for name in COMMAND_NAMES:
            yield (home / "Library" / "Application Support" / "uv" /
                   "tools" / name / "bin")
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA") or
                       (home / "AppData" / "Roaming"))
        for name in COMMAND_NAMES:
            yield appdata / "uv" / "tools" / name / "Scripts"
            yield appdata / "pipx" / "venvs" / name / "Scripts"
        local_appdata = Path(os.environ.get("LOCALAPPDATA") or
                             (home / "AppData" / "Local"))
        yield local_appdata / "Programs" / "PixelQSO"
        yield local_appdata / "Programs" / "Python" / "Scripts"
        yield home / "AppData" / "Roaming" / "Python" / "Scripts"
    else:
        yield Path("/usr/local/bin")
        yield Path("/usr/bin")
    # Running directly from an unpacked source checkout:
    # the editor often lives in that checkout's local .venv.
    for ancestor in Path(__file__).resolve().parents:
        if ancestor == ancestor.parent:
            break
        if ancestor == home:
            break
        yield ancestor / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    if sys.platform == "darwin":
        yield Path("/Applications/PixelQSO.app/Contents/MacOS")


def discover_command():
    suffixes = (".exe", "") if os.name == "nt" else ("",)
    for name in COMMAND_NAMES:
        found = _program_path(name)
        if found:
            return [found]
    seen = set()
    for directory in _candidate_dirs():
        if directory in seen:
            continue
        seen.add(directory)
        for name in COMMAND_NAMES:
            for suffix in suffixes:
                found = _program_path(str(directory / (name + suffix)))
                if found:
                    return [found]
    return None


def resolve_command():
    """(argv, error). Explicit settings win; missing editor is not a plugin error."""
    override = os.environ.get(OVERRIDE_ENV, "").strip()
    if override:
        found = parse_command(override)
        return found, None if found else "Invalid PIXELQSO_RAGTIME_APP; choose an installed executable."
    if bundle_present():
        try:
            return [stage_editor()], None
        except (BundleError, OSError) as exc:
            # Do NOT silently run some other PixelQSO executable when the
            # plugin advertised a specific matched editor.
            return None, "Bundled PixelQSO editor could not be verified: %s" % exc
    saved = saved_command().strip()
    if saved:
        found = parse_command(saved)
        return found, None if found else "Configured PixelQSO editor command no longer exists."
    found = discover_command()
    return found, None if found else "Standalone PixelQSO editor not found."
