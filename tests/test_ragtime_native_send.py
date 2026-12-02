"""Exercise native PixelQSO send from a clean Ragtime profile (no real RF)."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "integrations" / "ragtime")]

from main import make_plugin
from ragtime_plugin import FakeRagtime
from pixelqso_transfer import CardTransferReceiver
from onair_wire import from_air
from saved_cards import read_card


class DirectSend(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"PIXELQSO_DATA_DIR": self.temp.name})
        self.env.start()
        self.plugin, self.bridge = make_plugin(start_bridge=False)
        self.host = FakeRagtime(call="N0PXA", app=2, auto=False, room_broadcast=225)
        self.host.attach(self.plugin)
        self.host.pump()

    def tearDown(self):
        self.plugin.stop()
        self.env.stop()
        self.temp.cleanup()

    def select_starter(self):
        options = self.host.find_control("pixelqso", "saved")["rows"]
        self.assertTrue(any(row["label"].startswith("Starter") for row in options))
        target = next(row["id"] for row in options if row["label"].startswith("Starter"))
        self.host.control("pixelqso", "saved", target)
        self.host.pump()
        return target

    def test_pick_preview_send_and_reassemble(self):
        self.select_starter()
        self.assertTrue(self.host.find_control("pixelqso", "send").get("enabled", True))
        self.assertTrue(self.host.images["pixelqso-preview"].startswith(b"\x89PNG"))
        self.host.control("pixelqso", "send")
        self.host.pump()
        self.assertEqual(len(self.host.sent), 0)
        self.assertEqual(self.host.active, 0)
        self.assertEqual(len(self.host.asks), 1)
        self.host.answer_ask({"call": "N0PXB"})
        self.host.pump()
        self.assertEqual(self.host.active, 1)
        self.assertEqual(len(self.host.sent), 1, "one fragment at a time")
        total = len(self.plugin._handlers["paint"][0].__self__.send_job["frames"])
        self.assertLessEqual(total, 3)
        self.assertEqual(self.host.sent[0].state, "queued")
        self.assertEqual(self.host.sent[0].to, "N0PXB")
        # Current Ragtime chat cards already announce a received image.
        # No duplicate notice is needed in the short on-air App record.
        self.assertIsNone(self.host.sent[0].notice)
        self.assertEqual(len(self.host.sent), 1, "queue does not imply transmission")
        receiver = CardTransferReceiver()
        seen = set()
        report = None
        for _ in range(12):
            self.host.transmit()
            self.host.pump()
            for msg in self.host.sent:
                if msg.id not in seen and msg.state == "transmitted":
                    _, report = receiver.feed("N0PXA", from_air(msg.data, "N0PXA"))
                    seen.add(msg.id)
            if len(seen) == len(self.host.sent) and all(m.state == "transmitted" for m in self.host.sent):
                break
        self.assertEqual(len(self.host.sent), total)
        self.assertEqual(len(seen), total)
        self.assertTrue(report["exact"])
        self.assertEqual(report["callsign"], "N0PXA")
        self.assertIn("remote reception not confirmed", self.host.tabs["pixelqso"]["status"])
        self.assertEqual(self.host.errors, [])

    def send_selected(self, key, recipient="N0PXB"):
        self.host.control("pixelqso", "saved", key)
        self.host.pump()
        self.host.control("pixelqso", "send")
        self.host.pump()
        self.assertEqual(len(self.host.asks), 1)
        self.host.answer_ask({"call": recipient})
        self.host.pump()

    def test_two_cards_queue_without_waiting_for_receiver_ack(self):
        from native_tab import MAX_PENDING_CARDS
        from saved_cards import frames
        tab = self.plugin._handlers["paint"][0].__self__
        keys = list(tab.saved)
        self.assertGreaterEqual(len(keys), 2)
        self.send_selected(keys[0], "N0PXB")
        # Ragtime has only accepted the first *fragment*, with no RF yet.
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.host.sent[0].state, "queued")
        first_fragments = len(tab.send_job["frames"])
        self.send_selected(keys[1], "N0PXC")
        self.assertEqual(len(self.host.sent), 1,
                         "next card is accepted in the UI, not interleaved on the air")
        self.assertEqual(len(tab.send_queue), 1)
        self.assertEqual(tab._pending_cards(), 2)
        self.assertIn("queued", self.host.tabs["pixelqso"]["status"])
        self.assertTrue(self.host.find_control("pixelqso", "send").get("enabled", True))
        second_fragments = len(tab.send_queue[0]["frames"])
        self.assertLessEqual(tab._pending_cards(), MAX_PENDING_CARDS)
        # Deliver no receiver acknowledgments at any point. Only Ragtime's
        # local transmit-complete advances the one-at-a-time frame stream.
        received = []
        seen = set()
        for _ in range(first_fragments + second_fragments + 5):
            self.host.transmit()
            self.host.pump()
            for item in self.host.sent:
                if item.id not in seen and item.state == "transmitted":
                    received.append(item)
                    seen.add(item.id)
            if tab._pending_cards() == 0:
                break
        self.assertEqual(tab._pending_cards(), 0)
        self.assertEqual(len(received), first_fragments + second_fragments)
        self.assertEqual([m.to for m in received],
                         ["N0PXB"] * first_fragments + ["N0PXC"] * second_fragments)
        self.assertEqual([m.start for m in received].count(True), 2)
        self.assertEqual(self.host.active, 2)
        self.assertIn("remote reception not confirmed", self.host.tabs["pixelqso"]["status"])
        self.assertEqual(self.host.errors, [])

    def test_can_start_another_reply_while_first_card_in_flight(self):
        tab = self.plugin._handlers["paint"][0].__self__
        keys = list(tab.saved)
        self.send_selected(keys[0])
        tab.prepare_send("W7ABC")
        self.host.pump()
        self.assertEqual(tab.reply_to, "W7ABC")
        self.host.control("pixelqso", "saved", keys[1])
        self.host.pump()
        self.host.control("pixelqso", "send")
        self.host.pump()
        self.assertEqual(self.host.asks[-1].params["fields"][0]["value"], "W7ABC")
        self.host.answer_ask({"call": "W7ABC"})
        self.host.pump()
        self.assertEqual(tab._pending_cards(), 2)
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.host.errors, [])

    def test_queue_is_bounded_and_does_not_drain_after_rejection(self):
        from native_tab import MAX_PENDING_CARDS
        tab = self.plugin._handlers["paint"][0].__self__
        first = next(iter(tab.saved))
        for _ in range(MAX_PENDING_CARDS):
            self.send_selected(first)
        self.assertEqual(tab._pending_cards(), MAX_PENDING_CARDS)
        self.assertEqual(len(self.host.sent), 1)
        tab._begin_send({"call": "N0PXB"}, first)
        self.host.pump()
        self.assertEqual(tab._pending_cards(), MAX_PENDING_CARDS)
        self.assertEqual(len(self.host.sent), 1)
        # The second fragment of card one is refused by Ragtime. We do not
        # silently retry all queued cards and flood the scheduler.
        self.host.reject_next(reason="budget", retry="no")
        self.host.transmit()
        self.host.pump()
        self.assertEqual(tab._pending_cards(), 0)
        self.assertIn("queued card(s) canceled", self.host.tabs["pixelqso"]["status"])
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.host.errors, [])

    def test_invalid_call_never_transmits(self):
        self.select_starter()
        self.host.control("pixelqso", "send")
        self.host.pump()
        self.host.answer_ask({"call": "@bad!"})
        self.host.pump()
        self.assertEqual(self.host.sent, [])
        self.assertEqual(self.host.active, 0)

    def test_animated_and_invalid_cards_require_editor(self):
        import json
        src = self.select_starter()
        data = json.loads(Path(src).read_text())
        dst = Path(self.temp.name) / "cards" / "bad.json"
        dst.parent.mkdir(exist_ok=True)
        data["animation"] = {"first_card_id": 42}
        dst.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            read_card(dst, "N0PXA")
        data["animation"] = None
        data["pixels"][0] = 99
        dst.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            read_card(dst, "N0PXA")


if __name__ == "__main__":
    unittest.main()
