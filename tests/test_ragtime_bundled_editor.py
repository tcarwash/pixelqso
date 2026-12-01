"""Self-contained Ragtime plugin embeds and stages the matching desktop build.

Uses small synthetic executables, never runs RF or installs a Qt application.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "integrations" / "ragtime"
sys.path.insert(0, str(PLUGIN))
import bundled_editor
import editor_command

spec = importlib.util.spec_from_file_location(
    "test_bundled_editor_builder", ROOT / "scripts" / "build_ragtime_plugin.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def arch():
    return "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"


class BundledEditorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.plugin_root = self.home / "installed plugin"
        (self.plugin_root / "editor").mkdir(parents=True)
        self.filename = "PixelQSO.exe" if sys.platform == "win32" else "PixelQSO"
        self.platform = ("windows" if sys.platform == "win32" else
                         "macos" if sys.platform == "darwin" else "linux")
        self.editor = self.plugin_root / "editor" / self.filename
        self.editor.write_bytes(b"#!/bin/sh\nprintf bundled-editor-ready\\n\n")
        self.editor.chmod(0o600)  # Ragtime's ZIP extraction discards +x.
        self.metadata = {
            "format": 1,
            "version": "0.3.4",
            "source_commit": "a" * 40,
            "platform": self.platform,
            "architecture": arch(),
            "file": "editor/" + self.filename,
            "executable": self.filename,
            "size": self.editor.stat().st_size,
            "sha256": hashlib.sha256(self.editor.read_bytes()).hexdigest(),
        }
        (self.plugin_root / "bundled-editor.json").write_text(json.dumps(self.metadata))
        self.local = self.home / "managed editors"
        self.env = patch.dict(os.environ, {
            "PIXELQSO_MANAGED_EDITOR_HOME": str(self.local),
            "PIXELQSO_RAGTIME_EDITOR_CONFIG": str(self.home / "prefs.json"),
        })
        self.env.start()
        self.env_overrides = patch.dict(os.environ, {"PIXELQSO_RAGTIME_APP": ""})
        self.env_overrides.start()
        self.dir_patch = patch.object(bundled_editor, "PLUGIN_DIR", self.plugin_root)
        self.dir_patch.start()

    def tearDown(self):
        self.dir_patch.stop()
        self.env_overrides.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_native_tab_does_not_start_editor_until_clicked(self):
        from main import make_plugin
        from ragtime_plugin import FakeRagtime
        from unittest.mock import Mock
        plugin, bridge = make_plugin(start_bridge=False)
        fake = FakeRagtime(call="N0PXA", app=2, auto=False)
        with patch.dict(os.environ, {
            "PIXELQSO_RAGTIME_EXTERNAL_PID_FILE": str(self.home / "test-editor.pid"),
            "PIXELQSO_RAGTIME_AUTOSTART": "0",
            "PIXELQSO_DATA_DIR": str(self.home / "app-data"),
            "PIXELQSO_RAGTIME_RX_CACHE": str(self.home / "receive-cache.json"),
        }), patch("main.subprocess.Popen") as launch, patch(
                "main._pid_token", return_value=None):
            fake.attach(plugin)
            fake.pump()
            self.assertFalse(launch.called)
            self.assertFalse(self.local.exists(), "plugin startup staged editor unexpectedly")
            process = Mock()
            process.pid = 54321
            process.poll.return_value = None
            launch.return_value = process
            fake.invoke_menu("editor", "N0PXB")
            fake.pump()
            launch.assert_called_once()
            executable = Path(launch.call_args.args[0][0])
            self.assertTrue(executable.is_file())
            self.assertIn("managed editors", str(executable))
            self.assertEqual(launch.call_args.kwargs["env"]["PIXELQSO_DATA2G_HOST"],
                             "127.0.0.1")
            self.assertEqual(fake.errors, [])
            plugin.stop()

    def test_frozen_ragtime_version_matches_standalone_pyproject(self):
        from main import _version
        version_file = self.home / "pyproject.toml"
        version_file.write_text(chr(10).join(('[project]', 'version = "0.4.0b1"', '')))
        with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "_MEIPASS", str(self.home), create=True):
            self.assertEqual(_version(), "0.4.0b1")

    def test_stage_restores_executable_mode_and_keeps_editor_outside_plugin(self):
        location = Path(bundled_editor.stage_editor())
        self.assertEqual(location.read_bytes(), self.editor.read_bytes())
        self.assertTrue(location.is_file())
        self.assertNotIn(str(self.plugin_root), str(location))
        if os.name != "nt":
            self.assertTrue(location.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(bundled_editor.stage_editor(), str(location))

    def test_automatic_resolution_prefers_verified_bundle_to_an_old_saved_path(self):
        editor_command.save_command("/missing/external/editor")
        command, error = editor_command.resolve_command()
        self.assertIsNone(error)
        self.assertEqual(command, [str(Path(bundled_editor.stage_editor()))])

    def test_checksum_mismatch_refuses_external_fallback_and_does_not_stage(self):
        self.editor.write_bytes(self.editor.read_bytes()[:-1] + b"X")
        editor_command.save_command("/a/separate/editor")
        command, error = editor_command.resolve_command()
        self.assertIsNone(command)
        self.assertIn("checksum", error.lower())
        self.assertFalse(list(self.local.rglob(self.filename)))

    def test_damaged_staged_file_is_not_overwritten_in_place(self):
        installed = Path(bundled_editor.stage_editor())
        installed.write_bytes(b"corrupted!")
        with self.assertRaises(bundled_editor.BundleError):
            bundled_editor.stage_editor()
        self.assertEqual(installed.read_bytes(), b"corrupted!")

    def test_upgrade_stages_new_release_without_overwriting_running_old_version(self):
        first = Path(bundled_editor.stage_editor())
        self.editor.write_bytes(self.editor.read_bytes() + b"new release")
        self.metadata.update({
            "version": "0.3.5",
            "size": self.editor.stat().st_size,
            "sha256": hashlib.sha256(self.editor.read_bytes()).hexdigest(),
        })
        (self.plugin_root / "bundled-editor.json").write_text(json.dumps(self.metadata))
        second = Path(bundled_editor.stage_editor())
        self.assertNotEqual(first, second)
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertNotEqual(first.read_bytes(), second.read_bytes())

    def test_wrong_platform_and_malformed_manifest_are_rejected(self):
        self.metadata["platform"] = "windows" if self.platform != "windows" else "linux"
        (self.plugin_root / "bundled-editor.json").write_text(json.dumps(self.metadata))
        command, message = editor_command.resolve_command()
        self.assertIsNone(command)
        self.assertIn("different operating system", message)
        self.metadata["platform"] = self.platform
        self.metadata["file"] = "../../some_other_program"
        (self.plugin_root / "bundled-editor.json").write_text(json.dumps(self.metadata))
        with self.assertRaises(bundled_editor.BundleError):
            bundled_editor.stage_editor()

    def test_absolute_override_wins_for_developers(self):
        separate = self.home / "standalone"
        separate.write_text("#!/bin/sh\nexit 0\n")
        separate.chmod(0o700)
        with patch.dict(os.environ, {"PIXELQSO_RAGTIME_APP": '"' + str(separate) + '"'}):
            command, problem = editor_command.resolve_command()
        self.assertEqual(command, [str(separate)])
        self.assertIsNone(problem)


class PluginBundleBuilder(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sdk = self.root / "ragtime/plugins/python/ragtime_plugin"
        self.sdk.mkdir(parents=True)
        for item in ("__init__.py", "plugin.py", "ui.py", "tabs.py"):
            (self.sdk / item).write_text("# fake test SDK\n")
        (self.root / "ragtime/LICENSE").write_text("Fake license, not for release\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_embed_exact_binary_and_sha256_with_ragtime_installer_size_limit(self):
        app = self.root / "PixelQSO"
        app.write_bytes(b"\x7fELF" + b"pixelqso" * 128)
        app.chmod(0o755)
        target = self.root / "built.zip"
        with patch.object(builder, "git_revision", return_value="b" * 40):
            builder.output_archive(self.root / "ragtime", target, "unix",
                                   bundled_editor=app, architecture=arch())
        with zipfile.ZipFile(target) as package:
            self.assertIsNone(package.testzip())
            meta = json.loads(package.read("pixelqso/bundled-editor.json"))
            self.assertEqual(meta["sha256"], hashlib.sha256(app.read_bytes()).hexdigest())
            self.assertEqual(meta["source_commit"], "b" * 40)
            self.assertEqual(meta["version"], "0.4.0b1")
            self.assertEqual(json.loads(package.read("pixelqso/plugin.json"))["version"],
                             "0.4.0b1")
            self.assertIn(b"def _version()", package.read("pixelqso/main.py"))
            manifest = json.loads(package.read("pixelqso/plugin.json"))
            self.assertEqual(manifest["run"], ["sh", "run-ragtime-plugin.sh"])
            launcher = package.read("pixelqso/run-ragtime-plugin.sh")
            self.assertIn(b"--ragtime-plugin", launcher)
            self.assertIn(meta["sha256"].encode("ascii"), launcher)
            self.assertEqual(package.read("pixelqso/editor/PixelQSO"), app.read_bytes())
            self.assertIn("pixelqso/bundled_editor.py", package.namelist())
            self.assertLess(sum(entry.file_size for entry in package.infolist()),
                            builder.MAX_UNPACKED)

    def test_wrong_file_magic_is_refused_before_packaging(self):
        path = self.root / "PixelQSO"
        path.write_bytes(b"MZ" + b"wrong platform")
        with patch.object(builder, "git_revision", return_value="a" * 40):
            with self.assertRaisesRegex(ValueError, "PE/ELF"):
                builder.output_archive(self.root / "ragtime",
                                       self.root / "wrong.zip",
                                       "unix", bundled_editor=path, architecture=arch())
        self.assertFalse((self.root / "wrong.zip").exists())

    def test_windows_one_executable_serves_both_ragtime_and_editor(self):
        app = self.root / "PixelQSO.exe"
        app.write_bytes(b"MZ" + b"windows executable" * 17)
        with patch.object(builder, "git_revision", return_value="c" * 40):
            archive = builder.output_archive(
                self.root / "ragtime", self.root / "windows-full.zip",
                "windows", bundled_editor=app, architecture="x86_64")
        with zipfile.ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            manifest = json.loads(z.read("pixelqso/plugin.json"))
            metadata = json.loads(z.read("pixelqso/bundled-editor.json"))
            self.assertEqual(manifest["run"],
                             ["editor/PixelQSO.exe", "--ragtime-plugin"])
            self.assertEqual(metadata["platform"], "windows")
            self.assertEqual(metadata["version"], "0.4.0b1")
            self.assertEqual(z.read("pixelqso/editor/PixelQSO.exe"),
                             app.read_bytes())
            self.assertNotIn("pixelqso/run-ragtime-plugin.sh", z.namelist())

    def test_macos_app_archive_preserved_inside_plugin_zip(self):
        app_zip = self.root / "PixelQSO.app.zip"
        with zipfile.ZipFile(app_zip, "w") as app:
            app.writestr("PixelQSO.app/Contents/Info.plist", "synthetic plist")
            app.writestr("PixelQSO.app/Contents/MacOS/PixelQSO", b"synthetic Mach-O")
            app.writestr("PixelQSO.app/Contents/Resources/icon.icns", b"icon")
        with patch.object(builder, "git_revision", return_value="d" * 40):
            zip_path = builder.output_archive(
                self.root / "ragtime", self.root / "macos-full.zip", "macos",
                bundled_editor=app_zip, architecture="arm64")
        with zipfile.ZipFile(zip_path) as archive:
            self.assertIsNone(archive.testzip())
            metadata = json.loads(archive.read("pixelqso/bundled-editor.json"))
            manifest = json.loads(archive.read("pixelqso/plugin.json"))
            self.assertEqual(metadata["platform"], "macos")
            self.assertEqual(metadata["architecture"], "arm64")
            self.assertEqual(metadata["executable"],
                             "PixelQSO.app/Contents/MacOS/PixelQSO")
            self.assertEqual(archive.read("pixelqso/editor/PixelQSO.app.zip"),
                             app_zip.read_bytes())
            self.assertEqual(manifest["run"], ["sh", "run-ragtime-plugin.sh"])
            launcher = archive.read("pixelqso/run-ragtime-plugin.sh").decode()
            self.assertIn("ditto -x -k", launcher)
            self.assertIn("--ragtime-plugin", launcher)
            self.assertIn(metadata["sha256"], launcher)

    def test_macos_archive_rejects_path_traversal(self):
        app_zip = self.root / "PixelQSO.app.zip"
        with zipfile.ZipFile(app_zip, "w") as app:
            app.writestr("PixelQSO.app/Contents/Info.plist", "plist")
            app.writestr("PixelQSO.app/Contents/MacOS/PixelQSO", "exe")
            app.writestr("PixelQSO.app/../../outside", "bad")
        with patch.object(builder, "git_revision", return_value="d" * 40):
            with self.assertRaisesRegex(ValueError, "unsafe paths"):
                builder.output_archive(
                    self.root / "ragtime", self.root / "macos-bad.zip", "macos",
                    bundled_editor=app_zip, architecture="arm64")

    def test_too_large_fails_fast_without_loading_binary(self):
        app = self.root / "PixelQSO"
        with app.open("wb") as f:
            f.truncate(builder.MAX_UNPACKED + 1)
        with patch.object(builder, "git_revision", return_value="a" * 40):
            with self.assertRaisesRegex(ValueError, "200 MiB"):
                builder.output_archive(self.root / "ragtime", self.root / "reject.zip",
                                       "unix", bundled_editor=app, architecture=arch())
        self.assertFalse((self.root / "reject.zip").exists())

    def test_lightweight_plugins_still_work_without_editor(self):
        with patch.object(builder, "git_revision", return_value="a" * 40):
            dest = builder.output_archive(self.root / "ragtime",
                                          self.root / "lightweight.zip", "unix")
        with zipfile.ZipFile(dest) as package:
            self.assertNotIn("pixelqso/bundled-editor.json", package.namelist())


if __name__ == "__main__":
    unittest.main()
