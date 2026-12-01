"""Copy combining for repeat PixelQSO images in Ragtime; no RF required."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "integrations" / "ragtime"
sys.path.insert(0, str(ROOT))
from main import make_plugin
from ragtime_plugin import FakeRagtime
from pixelqso_transfer import fragment, CardTransferReceiver

class CopyCombining(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "PIXELQSO_RAGTIME_RX_CACHE": str(Path(self.tmp.name) / "receive.json"),
            "PIXELQSO_DATA_DIR": str(Path(self.tmp.name) / "PixelQSO"),
            "PIXELQSO_RAGTIME_AUTOSTART": "0",
        })
        self.env.start()
        self.instances = []
        self.call = "AG7EW"
        self.card = SimpleNamespace(callsign=self.call, grid="CN85",
                                    card_id=41001, width=32, height=32,
                                    palette=[None] * 8)
        self.packed = bytes((i * 59 + 17) % 256 for i in range(384))

    def tearDown(self):
        for plugin in reversed(self.instances):
            plugin.stop()
        self.env.stop()
        self.tmp.cleanup()

    def station(self):
        plugin, bridge = make_plugin(start_bridge=False)
        fake = FakeRagtime(call="N0PXA", app=2, auto=False)
        fake.attach(plugin)
        fake.pump()
        tab = plugin._handlers["paint"][0].__self__
        self.instances.append(plugin)
        return fake, tab

    def packet(self, offset, size, packed=None):
        packed = self.packed if packed is None else packed
        return fragment(self.card, packed, offset, packed[offset:offset + size])

    def test_complementary_copies_within_one_process_update_one_chat_card(self):
        fake, tab = self.station()
        fake.hear(self.packet(0, 138), self.call)
        fake.pump()
        self.assertEqual(len(fake.cards), 1)
        card_id = fake.cards[0]["id"]
        self.assertIn("36% received", fake.card(card_id)["text"])
        fake.hear(self.packet(246, 138), self.call)
        fake.pump()
        self.assertEqual(len(fake.cards), 1)
        self.assertEqual(fake.cards[0]["id"], card_id)
        self.assertIn("72% received", fake.card(card_id)["text"])
        self.assertEqual(len(tab.cards), 1)
        fake.hear(self.packet(138, 108), self.call)
        fake.pump()
        self.assertEqual(len(fake.cards), 1)
        self.assertIn("Verified image", fake.card(card_id)["text"])

    def test_complementary_copies_survive_plugin_restart(self):
        fake1, tab1 = self.station()
        fake1.hear(self.packet(0, 138), self.call)
        fake1.pump()
        self.assertEqual(next(iter(tab1.cards.values()))["report"]["color_stage"], "36% received")
        self.instances.pop().stop()
        fake2, tab2 = self.station()
        # The first copy must have been restored without republishing a stale
        # chat card; only a newly received fragment produces one.
        self.assertEqual(len(fake2.cards), 0)
        self.assertEqual(len(tab2.cards), 1)
        fake2.hear(self.packet(246, 138), self.call)
        fake2.pump()
        self.assertEqual(len(tab2.cards), 1)
        self.assertEqual(len(fake2.cards), 1)
        self.assertIn("72% received", fake2.cards[0]["text"])
        fake2.hear(self.packet(138, 108), self.call)
        fake2.pump()
        self.assertIn("Verified image", fake2.cards[0]["text"])
        self.assertEqual(fake2.errors, [])

    def test_distinct_artwork_with_same_card_number_is_never_combined(self):
        fake, tab = self.station()
        fake.hear(self.packet(0, 138), self.call)
        fake.pump()
        changed = bytes([self.packed[0] ^ 1]) + self.packed[1:]
        fake.hear(self.packet(246, 138, changed), self.call)
        fake.pump()
        self.assertEqual(len(tab.cards), 2)
        self.assertEqual(len(fake.cards), 2)
        self.assertTrue(all(not item["report"]["exact"] for item in tab.cards.values()))
        self.assertTrue(all(item["report"]["color_stage"] == "36% received"
                            for item in tab.cards.values()))
        self.assertIn("different", tab.progress.lower())

    def test_duplicate_copy_does_not_expand_persistent_history(self):
        import json
        fake, tab = self.station()
        fragment = self.packet(0, 138)
        for _ in range(5):
            fake.hear(fragment, self.call)
            fake.pump()
        saved = json.loads(Path(os.environ["PIXELQSO_RAGTIME_RX_CACHE"]).read_text())
        self.assertEqual(len(saved["images"]), 1)
        self.assertEqual(len(saved["images"][0]["parts"]), 1)
        self.assertEqual(len(fake.cards), 1)
        self.assertIn("36% received", fake.cards[0]["text"])

    def test_corrupt_replayed_copy_does_not_contaminate_valid_next_copy(self):
        import base64
        import json
        fake1, _ = self.station()
        fake1.hear(self.packet(0, 138), self.call)
        fake1.pump()
        path = Path(os.environ["PIXELQSO_RAGTIME_RX_CACHE"])
        data = json.loads(path.read_text())
        self.assertEqual(len(data["images"]), 1)
        bad = bytearray(self.packet(246, 138))
        # A different (still parseable) image tag must invalidate this cache.
        bad[48] ^= 1
        data["images"][0]["parts"].append(base64.b64encode(bad).decode())
        path.write_text(json.dumps(data))
        self.instances.pop().stop()
        fake2, tab2 = self.station()
        self.assertEqual(len(tab2.cards), 0)
        self.assertEqual(len(tab2.receiver.assemblies), 0)
        fake2.hear(self.packet(246, 138), self.call)
        fake2.pump()
        self.assertEqual(next(iter(tab2.cards.values()))["report"]["color_stage"],
                         "36% received")
        self.assertEqual(fake2.errors, [])

    def test_expired_history_does_not_mix_stale_receptions(self):
        import json
        import time
        fake1, _ = self.station()
        fake1.hear(self.packet(0, 138), self.call)
        fake1.pump()
        path = Path(os.environ["PIXELQSO_RAGTIME_RX_CACHE"])
        data = json.loads(path.read_text())
        data["images"][0]["updated"] = time.time() - 15 * 86400
        path.write_text(json.dumps(data))
        self.instances.pop().stop()
        fake2, tab2 = self.station()
        self.assertEqual(len(tab2.cards), 0)
        fake2.hear(self.packet(246, 138), self.call)
        fake2.pump()
        self.assertEqual(next(iter(tab2.cards.values()))["report"]["color_stage"],
                         "36% received")
        self.assertEqual(fake2.errors, [])

    def test_many_outgoing_cards_do_not_evict_a_partial_receive(self):
        fake, tab = self.station()
        fake.hear(self.packet(0, 138), self.call)
        fake.pump()
        original = next(iter(tab.receiver.assemblies.values()))
        for n in range(28):
            changed = bytes(((value + n + 1) & 255) for value in self.packed)
            tab.activity("tx", "N0PXA", self.packet(0, 138, changed))
        self.assertIn(original, tab.receiver.assemblies.values())
        fake.hear(self.packet(246, 138), self.call)
        fake.pump()
        self.assertIn("72% received", fake.cards[0]["text"])
        self.assertEqual(len(fake.cards), 1)

    def test_bad_cached_data_is_ignored(self):
        path = Path(os.environ["PIXELQSO_RAGTIME_RX_CACHE"])
        path.write_text('{"version":1,"images":[{"parts":["NOT BASE64!"]}]}')
        fake, tab = self.station()
        self.assertEqual(tab.cards, {})
        fake.hear(self.packet(0, 138), self.call)
        fake.pump()
        self.assertEqual(next(iter(tab.cards.values()))["report"]["color_stage"], "36% received")
        self.assertEqual(fake.errors, [])

if __name__ == "__main__":
    unittest.main()
