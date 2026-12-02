"""Regression for installable PixelQSO Ragtime plugin.json and ZIPs."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_ragtime_plugin.py"
SPEC = importlib.util.spec_from_file_location("_pixelqso_release", SCRIPT)
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def local_ragtime():
    for sibling in ("ragtime", "ragtime-pixelqso-integration"):
        path = ROOT.parent / sibling
        if (path / "plugins/python/install.py").is_file():
            return path
    return None


class RagtimePluginDelivery(unittest.TestCase):
    def test_parser_and_manifest_are_synchronized(self):
        self.assertEqual((ROOT / "pixelqso/transfer.py").read_bytes(),
                         (ROOT / "integrations/ragtime/pixelqso_transfer.py").read_bytes())
        manifest = json.loads((ROOT / "integrations/ragtime/plugin.json").read_text())
        self.assertEqual((manifest["id"], manifest["api"], manifest["app"]), ("pixelqso", 1, 2))
        self.assertIn("tabs", manifest["uses"])
        self.assertEqual(manifest["version"], "0.3.5")

    def test_source_manifest_bundles_complete_sdk_and_license(self):
        """Ragtime's plugin.json picker copies the folder, not a ZIP."""
        plugin_dir = ROOT / "integrations/ragtime"
        sdk = plugin_dir / "ragtime_plugin"
        for file in ("__init__.py", "plugin.py", "ui.py", "tabs.py", "fake.py"):
            self.assertTrue((sdk / file).is_file(), "source install is missing " + file)
        license_text = (plugin_dir / "LICENSE-RAGTIME-SDK").read_text()
        self.assertIn("MIT License", license_text)
        self.assertIn("Jeffrey Baitis", license_text)
        ragtime = local_ragtime()
        if ragtime:
            for file in ("__init__.py", "plugin.py", "ui.py", "tabs.py", "fake.py"):
                self.assertEqual((sdk / file).read_bytes(),
                                 (ragtime / "plugins/python/ragtime_plugin" / file).read_bytes(),
                                 "vendored SDK drifted from Ragtime: " + file)

    def test_source_manifest_folder_runs_without_ragtime_checkout(self):
        """Emulate the GUI's folder copy and use only packaged Python code."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "pixelqso"
            shutil.copytree(ROOT / "integrations/ragtime", target,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            self.assertEqual(json.loads((target / "plugin.json").read_text())["run"],
                             ["python3", "main.py"])
            self.assertTrue((target / "ragtime_plugin/__init__.py").is_file())
            self.assertTrue((target / "saved_cards.py").is_file())
            self.assertTrue((target / "editor_command.py").is_file())
            self.assertTrue((target / "receive_history.py").is_file())
            self.assertTrue((target / "qso_archive.py").is_file())
            self.assertTrue((target / "starter/cq-radio.json").is_file())
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            env["PYTHONNOUSERSITE"] = "1"
            env["PIXELQSO_RAGTIME_AUTOSTART"] = "0"
            smoke = """from pathlib import Path
from main import make_plugin
from ragtime_plugin import FakeRagtime
import ragtime_plugin
assert Path(ragtime_plugin.__file__).resolve().parent == Path.cwd() / 'ragtime_plugin'
p, bridge = make_plugin(start_bridge=False)
host = FakeRagtime(call='N0PXA', app=2, auto=False)
host.attach(p); host.pump()
assert host.tabs['pixelqso']['title'] == 'PixelQSO'
assert not host.errors
p.stop()
print('Manifest-installed PixelQSO works without an external Ragtime SDK')
"""
            result = subprocess.run([sys.executable, "-c", smoke], cwd=target,
                                    env=env, text=True, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("without an external Ragtime SDK", result.stdout)

    def test_both_platform_zips_reproducible_and_self_contained(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            sdk = path / "ragtime/plugins/python/ragtime_plugin"
            sdk.mkdir(parents=True)
            for name in ("__init__.py", "plugin.py", "ui.py", "tabs.py"):
                (sdk / name).write_text("# synthetic SDK test fixture\n")
            (path / "ragtime/LICENSE").write_text("Synthetic license fixture, not for distribution\n")
            # This fixture has no git metadata; the real packaging uses the
            # actual PixelQSO and Ragtime commits instead.
            with patch.object(builder, "git_revision", return_value="a" * 40):
                for platform in ("unix", "windows"):
                    a = builder.output_archive(path / "ragtime", path / (platform + "-1.zip"), platform)
                    b = builder.output_archive(path / "ragtime", path / (platform + "-2.zip"), platform)
                    self.assertEqual(a.read_bytes(), b.read_bytes())
                    with zipfile.ZipFile(a) as z:
                        self.assertIsNone(z.testzip())
                        manifest = json.loads(z.read("pixelqso/plugin.json"))
                        self.assertEqual(manifest["app"], 2)
                        self.assertEqual(manifest["commit"], "a" * 40)
                        self.assertEqual(manifest["run"], ["py", "-3", "main.py"]
                                         if platform == "windows" else ["python3", "main.py"])
                        files = set(z.namelist())
                        self.assertTrue(all(file.startswith("pixelqso/") for file in files))
                        self.assertIn("pixelqso/native_tab.py", files)
                        self.assertIn("pixelqso/saved_cards.py", files)
                        self.assertIn("pixelqso/editor_command.py", files)
                        self.assertIn("pixelqso/receive_history.py", files)
                        self.assertIn("pixelqso/qso_archive.py", files)
                        self.assertIn("pixelqso/onair_wire.py", files)
                        self.assertIn("pixelqso/starter/cq-radio.json", files)
                        self.assertIn("pixelqso/pixelqso_transfer.py", files)
                        self.assertIn("pixelqso/bridge.py", files)
                        self.assertIn("pixelqso/ragtime_plugin/plugin.py", files)
                        self.assertIn("pixelqso/LICENSE-RAGTIME-SDK", files)
                        self.assertFalse(any("__pycache__" in file or file.endswith(".pyc")
                                             for file in files))

    @unittest.skipUnless(local_ragtime(), "Integration checkout of Ragtime isn't available")
    def test_real_sdk_install_and_extracted_zip_opens_native_tab(self):
        ragtime = local_ragtime()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = builder.output_archive(ragtime, root / "pixelqso.zip", "unix")
            with zipfile.ZipFile(artifact) as zip_file:
                zip_file.extractall(root / "extract")
            plugin_dir = root / "extract/pixelqso"
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            env["PYTHONNOUSERSITE"] = "1"
            smoke = """from main import make_plugin
from ragtime_plugin import FakeRagtime
p, bridge = make_plugin(start_bridge=False)
host = FakeRagtime(call='N0PXA', app=2, auto=False)
host.attach(p); host.pump()
host.invoke_menu('show', 'N0PXB'); host.pump()
assert host.tabs['pixelqso']['title'] == 'PixelQSO'
assert not host.errors
p.stop()
print('extracted ZIP opens native Ragtime PixelQSO tab')
"""
            result = subprocess.run([sys.executable, "-c", smoke],
                                    cwd=plugin_dir, env=env, capture_output=True,
                                    text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("opens native Ragtime", result.stdout)
            from integrations.ragtime.install import install
            dest = install(ragtime, to=root / "installed")
            self.assertEqual(dest.name, "pixelqso")
            self.assertTrue((dest / "ragtime_plugin/plugin.py").is_file())
            self.assertTrue((dest / "LICENSE-RAGTIME-SDK").is_file())
            manifest = json.loads((dest / "plugin.json").read_text())
            self.assertEqual(manifest["run"][0], sys.executable)


if __name__ == "__main__":
    unittest.main()
