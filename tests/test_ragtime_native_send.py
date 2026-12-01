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
        self.assertEqual(self.host.sent[0].state, "queued")
        self.assertEqual(self.host.sent[0].to, "N0PXB")
        self.assertIn("PixelQSO", self.host.sent[0].notice)
        self.assertEqual(len(self.host.sent), 1, "queue does not imply transmission")
        receiver = CardTransferReceiver()
        seen = set()
        report = None
        for _ in range(12):
            self.host.transmit()
            self.host.pump()
            for msg in self.host.sent:
                if msg.id not in seen and msg.state == "transmitted":
                    _, report = receiver.feed("N0PXA", msg.data)
                    seen.add(msg.id)
            if len(seen) == len(self.host.sent) and all(m.state == "transmitted" for m in self.host.sent):
                break
        self.assertEqual(len(self.host.sent), 3)
        self.assertEqual(len(seen), 3)
        self.assertTrue(report["exact"])
        self.assertEqual(report["callsign"], "N0PXA")
        self.assertIn("remote reception not confirmed", self.host.tabs["pixelqso"]["status"])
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
