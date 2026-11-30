#!/usr/bin/env python3
"""Install the PixelQSO App 2 native-tab plugin from a source checkout.

For end-user delivery prefer the ZIP produced by scripts/build_ragtime_plugin.py,
installed through Ragtime's Settings > Plugins > Install plugin... command.
"""
from __future__ import annotations

import argparse
import importlib.util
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
    _manifest, destination = mod.install(str(here), str(destination_root))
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
