#!/usr/bin/env python3
"""Install the PixelQSO App 2 native-tab plugin from a source checkout.

The source plugin directory includes the SDK for direct plugin.json GUI
installation (on Ragtime versions with fixed file-picker handling). This
legacy CLI installs via Ragtime's own Python source installer and remains a
fallback on older Ragtime builds. ZIP installation also works.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import tempfile
from pathlib import Path
import sys


def install(ragtime: Path, config: Path | None = None, to: Path | None = None) -> Path:
    here = Path(__file__).resolve().parent
    source = here.parents[1]
    if (here / "pixelqso_transfer.py").read_bytes() != (source / "pixelqso" / "transfer.py").read_bytes():
        raise ValueError("Vendored PQI2 decoder is out of sync with PixelQSO")
    installer = ragtime / "plugins" / "python" / "install.py"
    if not installer.is_file():
        raise FileNotFoundError("Missing Ragtime plugin installer: " + str(installer))
    spec = importlib.util.spec_from_file_location("_ragtime_plugin_install", installer)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot import Ragtime's plugin installer")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    destination_root = to or Path(mod.plugins_dir(str(config) if config else None))
    destination_root.mkdir(parents=True, exist_ok=True)
    # The native Ragtime GUI installer copies our bundled SDK directly.
    # The legacy Python installer instead *always* copies its own SDK,
    # so stage the plugin without its vendored copy to avoid a collision.
    # Preserve the source checkout's revision in the staged manifest.
    with tempfile.TemporaryDirectory(prefix="pixelqso-ragtime-install-") as tmp:
        stage = Path(tmp) / "pixelqso"
        shutil.copytree(here, stage,
                        ignore=shutil.ignore_patterns("ragtime_plugin", "__pycache__", "*.pyc"))
        manifest_path = stage / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        revision = mod.git_commit(str(here))
        if revision and not manifest.get("commit"):
            manifest = dict([("commit", revision)] + list(manifest.items()))
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        _manifest, destination = mod.install(str(stage), str(destination_root))
    return Path(destination)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ragtime", type=Path, default=Path(__file__).resolve().parents[3] / "ragtime")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--to", type=Path)
    args = parser.parse_args()
    try:
        folder = install(args.ragtime.resolve(), args.config, args.to)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, "Could not install PixelQSO Ragtime plugin: %s\n" % exc)
    print("Installed PixelQSO App 2 in", folder)
    print("Enable it under Ragtime > Settings > Plugins; newly installed plugins are initially off")
    print("Python interpreter:", sys.executable)
    # The bridge cannot silently install the separate Qt application.
    from editor_command import resolve_command
    command, reason = resolve_command()
    if command:
        print("Optional PixelQSO editor detected:", command[0])
    else:
        print("Optional PixelQSO editor unavailable:", reason)
        print("The native card picker works. Install the standalone app if you")
        print("want the editor, then choose PixelQSO > More > Configure editor.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
