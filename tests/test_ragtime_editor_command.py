"""Optional PixelQSO editor discovery and first-run setup tests.

No real Qt, radios, network access or application processes are started.
"""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1] / "integrations" / "ragtime"
sys.path.insert(0, str(ROOT))

import editor_command as editor
from main import make_plugin
from ragtime_plugin import FakeRagtime


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


class EditorDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {
            "HOME": self.tmp.name,
            editor.CONFIG_ENV: str(self.root / "prefs.json"),
        })
        self.env.start()
        os.environ.pop(editor.OVERRIDE_ENV, None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_install_on_path(self):
        path = executable(self.root / "bin" / "pixel-qso")
        with patch.object(editor.shutil, "which", side_effect=lambda name: path if name == "pixel-qso" else None):
            self.assertEqual(editor.resolve_command(), ([path], None))

    def test_an_alternate_script_name_also_works(self):
        path = executable(self.root / "bin" / "pixelqso")
        with patch.object(editor.shutil, "which", side_effect=lambda name: path if name == "pixelqso" else None):
            self.assertEqual(editor.resolve_command(), ([path], None))

    def test_uv_local_bin_not_on_ragtime_path(self):
        path = executable(self.root / ".local" / "bin" / "pixel-qso")
        with patch.object(editor.shutil, "which", return_value=None), patch.object(
                editor, "_candidate_dirs", return_value=[Path(path).parent]):
            self.assertEqual(editor.resolve_command(), ([path], None))

    def test_source_venv_not_on_path(self):
        path = executable(self.root / "pixelqso" / ".venv" / "bin" / "pixel-qso")
        with patch.object(editor.shutil, "which", return_value=None), patch.object(
                editor, "_candidate_dirs", return_value=[Path(path).parent]):
            self.assertEqual(editor.resolve_command(), ([path], None))

    def test_override_with_spaces_and_args(self):
        path = executable(self.root / "My PixelQSO" / "pixel-qso")
        with patch.dict(os.environ, {editor.OVERRIDE_ENV: '"%s" --test' % path}):
            self.assertEqual(editor.resolve_command(), ([path, "--test"], None))

    def test_invalid_override_does_not_silently_fall_back(self):
        path = executable(self.root / "bin" / "pixel-qso")
        with patch.dict(os.environ, {editor.OVERRIDE_ENV: "/not/installed/pixel-qso"}):
            with patch.object(editor.shutil, "which", return_value=path):
                command, problem = editor.resolve_command()
        self.assertIsNone(command)
        self.assertIn("PIXELQSO_RAGTIME_APP", problem)

    def test_saved_command_survives_plugin_reinstall(self):
        path = executable(self.root / "external install" / "pixel-qso")
        with patch.object(editor.shutil, "which", return_value=None):
            editor.save_command('"%s"' % path)
            self.assertEqual(editor.resolve_command(), ([path], None))
        self.assertTrue(editor.config_path().is_file())
        if os.name != "nt":
            self.assertEqual(editor.config_path().stat().st_mode & 0o777, 0o600)

    def test_missing_editor_is_optional(self):
        with patch.object(editor.shutil, "which", return_value=None), patch.object(
                editor, "_candidate_dirs", return_value=[]):
            command, problem = editor.resolve_command()
            self.assertIsNone(command)
            self.assertIn("not found", problem)

    def test_reject_command_injection_and_unterminated_quotes(self):
        self.assertIsNone(editor.parse_command("'unterminated"))
        self.assertIsNone(editor.parse_command("pixel-qso\nother"))
        self.assertIsNone(editor.parse_command("pixel-qso\0other"))
        with self.assertRaises(ValueError):
            editor.save_command("bad\nname")


class EditorSetupUI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            editor.CONFIG_ENV: str(Path(self.tmp.name) / "config.json"),
            "PIXELQSO_RAGTIME_AUTOSTART": "0",
            "PIXELQSO_RAGTIME_EXTERNAL_PID_FILE": str(Path(self.tmp.name) / "editor.pid"),
        })
        self.env.start()
        os.environ.pop(editor.OVERRIDE_ENV, None)
        self.plugin, self.bridge = make_plugin(start_bridge=False)
        self.fake = FakeRagtime(call="N0PXA", app=2, auto=False)
        self.fake.attach(self.plugin)
        self.fake.pump()

    def tearDown(self):
        self.plugin.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_missing_editor_open_provides_setup_without_trying_to_start_it(self):
        with patch("main.resolve_command", return_value=(None, "Standalone editor not found.")):
            self.fake.invoke_menu("editor", "N0PXB")
            self.fake.pump()
        self.assertEqual(len(self.fake.asks), 1)
        self.assertIn("editor setup", self.fake.asks[0].params["title"].lower())
        self.assertEqual(self.fake.sent, [])
        self.assertEqual(self.fake.errors, [])
        self.fake.cancel_ask()
        self.fake.pump()

    def test_setup_saves_command_and_launches_using_an_explicit_choice(self):
        path = executable(Path(self.tmp.name) / "app with spaces" / "pixel-qso")
        self.fake.control("pixelqso", "more", "setup")
        self.fake.pump()
        self.assertEqual(len(self.fake.asks), 1)
        process = Mock()
        process.pid = 321123
        process.poll.return_value = None
        with patch("main.subprocess.Popen", return_value=process) as launched, patch(
                "main._pid_token", return_value=None):
            self.fake.answer_ask({"command": '"%s"' % path})
            self.fake.pump()
        self.assertEqual(editor.saved_command(), '"%s"' % path)
        launched.assert_called_once()
        self.assertEqual(launched.call_args.args[0], [path])
        self.assertEqual(launched.call_args.kwargs["env"]["PIXELQSO_DATA2G_HOST"], "127.0.0.1")
        self.assertEqual(self.fake.errors, [])

    def test_default_startup_leaves_editor_closed_until_explicit_open(self):
        plugin, bridge = make_plugin(start_bridge=True)
        fake = FakeRagtime(call="N0PXC", app=2, auto=False)
        process = Mock()
        process.pid = 345672
        process.poll.return_value = None
        with patch.object(bridge, "start") as started, patch(
                "main.resolve_command", return_value=(["/mock/pixel-qso"], None)
        ) as resolve, patch("main.subprocess.Popen", return_value=process) as spawn, patch(
                "main._pid_token", return_value=None
        ), patch.dict(os.environ, {"PIXELQSO_RAGTIME_AUTOSTART": ""}):
            # Empty/unset is treated as the default, never as opt-in.
            fake.attach(plugin)
            fake.pump()
            started.assert_called_once()
            resolve.assert_not_called()
            spawn.assert_not_called()
            self.assertIn("pixelqso", fake.tabs)
            self.assertIn("editor opens on demand", fake.tabs["pixelqso"]["status"])
            self.assertEqual(fake.errors, [])
            fake.invoke_menu("editor", "N0PXB")
            fake.pump()
            resolve.assert_called_once()
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[0], ["/mock/pixel-qso"])
        plugin.stop()

    def test_busy_editor_port_does_not_prevent_native_startup(self):
        import socket
        with socket.socket() as busy, socket.socket() as other:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            other.bind(("127.0.0.1", 0))
            port = other.getsockname()[1]
            other.close()
            plugin, bridge = make_plugin(port, busy.getsockname()[1])
            fake = FakeRagtime(call="N0PXD", app=2, auto=False)
            try:
                fake.attach(plugin)
                fake.pump()
                self.assertIn("pixelqso", fake.tabs)
                self.assertFalse(plugin.failed)
                self.assertEqual(fake.errors, [])
                # First port must have been released after second bind failed.
                with socket.socket() as check:
                    check.bind(("127.0.0.1", port))
                busy.close()
                with patch("main.resolve_command", return_value=(None, "Not installed")):
                    fake.invoke_menu("editor", "N0PXB")
                    fake.pump()
                self.assertEqual(len(bridge._listeners), 2)
                self.assertFalse(plugin.failed)
            finally:
                plugin.stop()

    def test_explicit_autostart_opt_in_still_works(self):
        plugin, bridge = make_plugin(start_bridge=True)
        fake = FakeRagtime(call="N0PXC", app=2, auto=False)
        process = Mock()
        process.pid = 345673
        process.poll.return_value = None
        with patch.object(bridge, "start"), patch(
                "main.resolve_command", return_value=(["/mock/pixel-qso"], None)
        ) as resolve, patch("main.subprocess.Popen", return_value=process) as spawn, patch(
                "main._pid_token", return_value=None
        ), patch.dict(os.environ, {"PIXELQSO_RAGTIME_AUTOSTART": "1"}):
            fake.attach(plugin)
            fake.pump()
            resolve.assert_called_once()
            spawn.assert_called_once()
            self.assertEqual(fake.errors, [])
        plugin.stop()

    def test_first_run_without_editor_starts_native_plugin_normally(self):
        plugin, bridge = make_plugin(start_bridge=True, auto_start_editor=True)
        fake = FakeRagtime(call="N0PXC", app=2, auto=False)
        with patch.object(bridge, "start") as started, patch(
                "main.resolve_command", return_value=(None, "Standalone editor not found.")
        ), patch("main.subprocess.Popen") as launched, patch.dict(
                os.environ, {"PIXELQSO_RAGTIME_AUTOSTART": "1"}):
            fake.attach(plugin)
            fake.pump()
            started.assert_called_once()
            launched.assert_not_called()
        self.assertIn("pixelqso", fake.tabs)
        self.assertIn("Configure editor", fake.tabs["pixelqso"]["status"])
        self.assertEqual(fake.errors, [])
        plugin.stop()

    def test_empty_setup_does_not_reopen_dialog(self):
        self.fake.control("pixelqso", "more", "setup")
        self.fake.pump()
        with patch("main.resolve_command", return_value=(None, "Standalone editor not found.")):
            self.fake.answer_ask({"command": ""})
            self.fake.pump()
        self.assertEqual(len(self.fake.asks), 1,
                         "saving an empty auto-discover setting must not reopen setup")
        self.assertEqual(editor.saved_command(), "")
        self.assertEqual(self.fake.errors, [])

    def test_invalid_entry_does_not_save_or_spawn(self):
        self.fake.control("pixelqso", "more", "setup")
        self.fake.pump()
        with patch("main.subprocess.Popen") as launched:
            self.fake.answer_ask({"command": "/no/such/pixel-qso"})
            self.fake.pump()
        launched.assert_not_called()
        self.assertEqual(editor.saved_command(), "")
        self.assertEqual(self.fake.errors, [])


if __name__ == "__main__":
    unittest.main()
