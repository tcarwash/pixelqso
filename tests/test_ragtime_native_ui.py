"""Ragtime main's native PixelQSO tab: UI, PNG, menu and progressive cards."""
import os
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
import zlib

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "integrations", "ragtime"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "pixelqso"))

from ragtime_plugin import FakeRagtime
from main import make_plugin
from pixelqso_transfer import fragment


class NativePixelQSO(unittest.TestCase):
    def setUp(self):
        # Keep the new persistent receive cache isolated for each test.
        self._cache_dir = tempfile.TemporaryDirectory()
        self._cache_env = patch.dict(os.environ, {
            "PIXELQSO_RAGTIME_RX_CACHE": str(Path(self._cache_dir.name) / "receive.json"),
            "PIXELQSO_DATA_DIR": str(Path(self._cache_dir.name) / "PixelQSO"),
        })
        self._cache_env.start()
        # No ports or modems: use the actual Ragtime SDK's in-memory host.
        self.plugin, self.bridge = make_plugin(19100, 19300, start_bridge=False)
        self.fake = FakeRagtime(call="N0PXA", app=2, auto=False)
        self.fake.attach(self.plugin)
        self.fake.pump()

    def tearDown(self):
        self.plugin.stop()
        self._cache_env.stop()
        self._cache_dir.cleanup()

    def card_frames(self):
        card = SimpleNamespace(callsign="N0PXB", grid="CN85", card_id=12,
                               width=8, height=8, palette=[0] * 8)
        packed = bytes([0x42] * 24)
        return [fragment(card, packed, n, packed[n:n + 12])
                for n in (0, 12)]

    def open(self):
        self.fake.invoke_menu("show", "N0PXB")
        self.fake.pump()
        self.assertIn("pixelqso", self.fake.tabs)

    def test_native_tab_is_available_at_start_without_ragtime_menu_patch(self):
        # tab.open is in the published SDK; no custom View menu is needed.
        self.assertIn("pixelqso", self.fake.tabs)
        self.assertEqual(self.fake.tabs["pixelqso"]["title"], "PixelQSO")
        self.assertEqual(self.fake.errors, [])

    def test_opens_native_tab_and_draws_placeholder(self):
        self.open()
        self.assertEqual(self.fake.tabs["pixelqso"]["title"], "PixelQSO")
        self.assertEqual(self.fake.errors, [])
        ops = self.fake.paint("pixelqso")
        self.assertIn(["text", 22, 18, "PixelQSO  /  Artwork"], ops)
        self.assertIsNotNone(self.fake.find_control("pixelqso", "editor"))
        self.assertIsNotNone(self.fake.find_control("pixelqso", "cards"))

    def test_artwork_fragments_progress_to_verified_png(self):
        self.open()
        a, b = self.card_frames()
        self.fake.hear(a, "N0PXB")
        self.fake.pump()
        rows = self.fake.find_control("pixelqso", "cards")["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIn("50% received", rows[0]["label"])
        self.assertIn("pixelqso-preview", self.fake.images)
        first = self.fake.images["pixelqso-preview"]
        self.assertEqual(first[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", first[16:24]), (32, 32))  # saved card chosen by default
        self.assertFalse(self.bridge._pending)
        # PR #231: one in-chat card progresses without chat spam.
        self.assertEqual(len(self.fake.cards), 1)
        chat_id = self.fake.cards[0]["id"]
        self.assertIn("Receiving image", self.fake.card(chat_id)["text"])
        self.assertGreater(len(self.fake.card(chat_id)["picture"]["ops"]), 0)
        self.assertEqual(self.fake.errors, [])

        self.fake.hear(b, "N0PXB")
        self.fake.pump()
        rows = self.fake.find_control("pixelqso", "cards")["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIn("verified", rows[0]["label"])
        self.assertIn(b"IDAT", self.fake.images["pixelqso-preview"])
        self.assertEqual(len(self.fake.cards), 1)
        self.assertIn("Verified image", self.fake.card(chat_id)["text"])
        self.fake.click_card(chat_id, "view")
        self.fake.pump()
        self.assertEqual(self.fake.errors, [])
        ops = self.fake.paint("pixelqso")
        self.assertFalse(any(op[0] == "image" for op in ops),
                         "enlarged artwork must never pass through bitmap interpolation")
        cells = [op for op in ops if op[0] == "rect" and len(op) == 5]
        self.assertGreater(len(cells), 10)
        self.assertTrue(all(all(int(n) == n for n in op[1:]) for op in cells))
        self.assertTrue(any(op[0] == "text" and "Verified raster" in op[3]
                            for op in ops))

    def test_view_in_gallery_survives_outgoing_list_refresh_and_late_pick(self):
        """A previously selected outgoing row must not reclaim the received preview."""
        self.open()
        tab = self.plugin._handlers["paint"][0].__self__
        outgoing = list(tab.saved)[1]
        self.fake.control("pixelqso", "saved", outgoing, "pick")
        self.fake.pump()
        self.assertEqual(tab.selected_saved, outgoing)

        for frame in self.card_frames():
            self.fake.hear(frame, "N0PXB")
        self.fake.pump()
        incoming = next(key for key in tab.cards if key.startswith("rx:"))
        cid = self.fake.cards[0]["id"]
        self.fake.click_card(cid, "view")
        self.fake.pump()
        self.assertEqual(tab.selected, incoming)

        # Simulate a delayed wxListBox selection notification for the row
        # previously highlighted during tab.update. Before the fix, this
        # replaced the incoming card with the outgoing card immediately.
        self.fake.control("pixelqso", "saved", outgoing, "pick")
        self.fake.pump()
        ops = self.fake.paint("pixelqso")
        self.assertTrue(any(op[0] == "text" and "N0PXB" in op[3] and "8x8" in op[3]
                            for op in ops), "received preview must stay visible")
        self.assertEqual(tab.selected, incoming)
        self.assertEqual(tab.selected_saved, outgoing)
        self.assertEqual(self.fake.errors, [])

    def test_received_view_can_return_to_outgoing_without_sending(self):
        self.open()
        tab = self.plugin._handlers["paint"][0].__self__
        outgoing = list(tab.saved)[1]
        self.fake.control("pixelqso", "saved", outgoing, "pick")
        self.fake.pump()
        for fragment in self.card_frames():
            self.fake.hear(fragment, "N0PXB")
        self.fake.pump()
        self.fake.click_card(self.fake.cards[0]["id"], "view")
        self.fake.pump()
        self.assertEqual(tab.preview_source, "received")
        self.assertEqual(tab.selected_saved, outgoing)
        self.assertIsNotNone(self.fake.find_control("pixelqso", "outgoing"))
        self.assertIsNone(self.fake.find_control("pixelqso", "send"))

        # Refreshes/new local TX events must not change what is being viewed.
        tab.activity("link", "", b"")
        self.fake.control("pixelqso", "refresh")
        self.fake.pump()
        self.assertEqual(tab.preview_source, "received")
        self.assertEqual(tab.selected_saved, outgoing)
        self.assertTrue(any(op[0] == "text" and "N0PXB" in op[3] and "8x8" in op[3]
                            for op in self.fake.paint("pixelqso")))

        self.fake.control("pixelqso", "outgoing")
        self.fake.pump()
        self.assertEqual(tab.preview_source, "saved")
        self.assertEqual(tab.selected_saved, outgoing)
        self.assertIsNotNone(self.fake.find_control("pixelqso", "send"))
        self.assertFalse(self.fake.sent)
        report = tab.saved[outgoing]["report"]
        dimensions = "%dx%d" % (report["width"], report["height"])
        self.assertTrue(any(op[0] == "text" and dimensions in op[3]
                            for op in self.fake.paint("pixelqso")))
        self.assertEqual(self.fake.errors, [])

    def test_received_view_can_switch_to_a_different_outgoing_thumbnail(self):
        self.open()
        tab = self.plugin._handlers["paint"][0].__self__
        original = tab.selected_saved
        for fragment in self.card_frames():
            self.fake.hear(fragment, "N0PXB")
        self.fake.pump()
        self.fake.click_card(self.fake.cards[0]["id"], "view")
        self.fake.pump()
        self.fake.paint("pixelqso", width=550, height=510)
        candidate = next(row for row in tab.thumbnail_hits
                         if row[0] in tab.saved and row[0] != original)
        self.fake.pointer("pixelqso", "up", candidate[1] + 10, candidate[2] + 20)
        self.fake.pump()
        self.assertEqual(tab.preview_source, "saved")
        self.assertEqual(tab.selected_saved, candidate[0])
        self.assertIsNotNone(self.fake.find_control("pixelqso", "send"))
        self.assertFalse(self.fake.sent)
        self.assertEqual(self.fake.errors, [])

    def test_pixel_magnification_is_integer_aligned_and_never_interpolated(self):
        from native_tab import paint_pixel_art
        from ragtime_plugin.tabs import Canvas
        canvas = Canvas("pixelqso", "main", 200, 200)
        report = {"width": 2, "height": 2, "palette_id": 0,
                  "pixels": [0, 1, 2, 3], "pixel_coverage": [True] * 4}
        paint_pixel_art(canvas, report, 5, 9, 7)
        self.assertEqual([op for op in canvas.ops if op[0] == "rect"],
                         [["rect", 5, 9, 7, 7], ["rect", 12, 9, 7, 7],
                          ["rect", 5, 16, 7, 7], ["rect", 12, 16, 7, 7]])
        self.assertFalse(any(op[0] == "image" for op in canvas.ops))
        self.assertTrue(all(op[1].startswith("#") and len(op[1]) == 7
                            for op in canvas.ops if op[0] == "brush"))

    def test_small_preview_uses_nearest_palette_pixels_not_bitmap(self):
        from native_tab import nearest_report
        report = {"width": 4, "height": 2, "palette_id": 0,
                  "pixels": list(range(8)), "pixel_coverage": [True, False]*4}
        reduced = nearest_report(report, 2, 1)
        self.assertEqual(reduced["pixels"], [5, 7])
        self.assertEqual(reduced["pixel_coverage"], [False, False])
        self.open()
        tab = self.plugin._handlers["paint"][0].__self__
        item = tab._preview_item()
        from unittest.mock import patch
        large = dict(item["report"], width=80, height=80,
                     pixels=[0, 1]*3200, pixel_coverage=[True]*6400)
        with patch.object(tab, "_preview_item", return_value=dict(item, report=large)):
            ops = self.fake.paint("pixelqso", width=100, height=200)
        self.assertFalse(any(op[0] == "image" for op in ops))
        self.assertTrue(any(op[0] == "rect" for op in ops))

    def test_thumbnail_picker_selects_card_without_transmitting(self):
        self.open()
        tab = self.plugin._handlers["paint"][0].__self__
        ops = self.fake.paint("pixelqso", width=550, height=510)
        self.assertFalse(any(op[0] == "image" for op in ops))
        choices = [entry for entry in tab.thumbnail_hits if entry[0] in tab.saved]
        self.assertGreaterEqual(len(choices), 2)
        first, second = choices[:2]
        self.assertNotEqual(first[0], second[0])
        self.fake.pointer("pixelqso", "up", second[1] + 15, second[2] + 25)
        self.fake.pump()
        self.assertEqual(tab.selected_saved, second[0])
        self.assertEqual(self.fake.active, 0)
        self.assertEqual(self.fake.sent, [])
        self.assertEqual(self.fake.errors, [])

    def test_status_and_gui_commands(self):
        self.open()
        self.fake.control("pixelqso", "more", "invite")
        self.fake.pump()
        self.assertEqual(len(self.fake.asks), 1)
        self.fake.answer_ask({"call": "N0PXB"})
        self.fake.pump()
        self.assertEqual(self.fake.sent[0].to, "N0PXB")
        self.assertIn("PixelQSO", self.fake.sent[0].notice)
        self.fake.control("pixelqso", "more", "call")
        self.fake.pump()
        self.fake.answer_ask({"call": "N0PXB"})
        self.fake.pump()
        self.assertEqual(self.fake.call_requests[-1][0], "N0PXB")

    def test_chat_reply_prefills_partner_and_uses_native_send(self):
        self.open()
        a, b = self.card_frames()
        self.fake.hear(a, "N0PXB")
        self.fake.hear(b, "N0PXB")
        self.fake.pump()
        cid = self.fake.cards[0]["id"]
        self.fake.click_card(cid, "reply")
        self.fake.pump()
        tab = self.plugin._handlers["paint"][0].__self__
        self.assertEqual(tab.reply_to, "N0PXB")
        self.assertEqual(self.fake.asks, [], "reply should open the picker, not the send dialog")
        self.assertEqual(self.fake.sent, [])
        self.fake.paint("pixelqso", width=550, height=510)
        self.assertGreaterEqual(len([h for h in tab.thumbnail_hits if h[0] not in ("prev", "next")]), 2)
        selected_before = tab.selected_saved
        another = next(h for h in tab.thumbnail_hits if h[0] not in (selected_before, "prev", "next"))
        self.fake.pointer("pixelqso", "up", another[1] + 15, another[2] + 25)
        self.fake.pump()
        self.assertEqual(tab.selected_saved, another[0])
        self.fake.control("pixelqso", "send")
        self.fake.pump()
        self.assertEqual(self.fake.asks[-1].params["fields"][0]["value"], "N0PXB")
        self.assertIn(tab.saved[another[0]]["label"], self.fake.asks[-1].params["text"])
        self.assertEqual(self.fake.sent, [])
        self.fake.cancel_ask()
        self.fake.pump()
        self.assertEqual(self.fake.errors, [])

    def test_station_context_send_prefills_partner(self):
        self.fake.invoke_menu("send", "K7ABC")
        self.fake.pump()
        tab = self.plugin._handlers["paint"][0].__self__
        self.assertEqual(tab.reply_to, "K7ABC")
        self.assertEqual(self.fake.asks, [])
        self.assertEqual(self.fake.sent, [])
        self.fake.control("pixelqso", "send")
        self.fake.pump()
        self.assertEqual(self.fake.asks[-1].params["fields"][0]["value"], "K7ABC")
        self.fake.cancel_ask()
        self.fake.pump()
        self.assertEqual(self.fake.errors, [])

    def test_manual_operator_action_is_explicit(self):
        self.open()
        self.assertEqual(self.fake.active, 0)
        self.fake.control("pixelqso", "more", "active")
        self.fake.pump()
        self.assertEqual(self.fake.active, 1)
        self.assertIn("Operator present", self.fake.tabs["pixelqso"]["status"])

    def test_invalid_call_does_not_transmit(self):
        self.open()
        self.fake.control("pixelqso", "more", "invite")
        self.fake.pump()
        self.fake.answer_ask({"call": "@INVALID!"})
        self.fake.pump()
        self.assertEqual(self.fake.sent, [])
        self.assertEqual(len(self.fake.asks), 1)
        self.fake.cancel_ask()
        self.fake.pump()

    def test_editor_action_raises_existing_mock_window(self):
        pid = os.getpid()
        proc = Path("/proc/%d/stat" % pid)
        if not proc.exists():
            self.skipTest("Linux mock process identity test")
        token = proc.read_text().rsplit(")", 1)[1].split()[19]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pixelqso-editor.pid"
            path.write_text("%d:%s\n" % (pid, token))
            with patch.dict(os.environ, {"PIXELQSO_RAGTIME_EXTERNAL_PID_FILE": str(path)}):
                with patch("main.shutil.which", return_value="/usr/bin/wmctrl"):
                    with patch("main.subprocess.check_output",
                               return_value="0x12345 0 %d host Pixel QSO\n" % pid):
                        with patch("main.subprocess.run") as activated:
                            self.fake.invoke_menu("editor", "N0PXB")
                            self.fake.pump()
                            activated.assert_called_once()
                            self.assertEqual(activated.call_args.args[0],
                                             ["/usr/bin/wmctrl", "-ia", "0x12345"])

    def test_closed_tab_can_reopen(self):
        self.open()
        self.fake.close_tab("pixelqso")
        self.fake.pump()
        self.fake.raise_window()
        self.fake.pump()
        self.assertIn("pixelqso", self.fake.tabs)
        self.assertEqual(self.fake.errors, [])


if __name__ == "__main__":
    unittest.main()
