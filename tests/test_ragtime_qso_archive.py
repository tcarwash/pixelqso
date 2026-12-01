"""Verify Ragtime receptions persist into PixelQSO's existing Contacts/QSO library."""
import json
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
from pixelqso_transfer import fragment
from ragtime_plugin import FakeRagtime


class RagtimeQsoArchive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.env = patch.dict(os.environ, {
            "PIXELQSO_DATA_DIR": str(self.base / "PixelQSO"),
            "PIXELQSO_RAGTIME_RX_CACHE": str(self.base / "rx-cache.json"),
            "PIXELQSO_RAGTIME_AUTOSTART": "0",
        })
        self.env.start()
        self.instances = []
        self.peer = "AG7EW"
        self.card = SimpleNamespace(callsign=self.peer, grid="CN85",
                                    card_id=41001, width=32, height=32,
                                    palette=[None] * 8)
        self.packed = bytes((i * 31 + 7) % 256 for i in range(384))

    def tearDown(self):
        for plugin in reversed(self.instances):
            plugin.stop()
        self.env.stop()
        self.temp.cleanup()

    def station(self):
        plugin, _bridge = make_plugin(start_bridge=False)
        fake = FakeRagtime(call="N0PXA", app=2, auto=False)
        fake.attach(plugin)
        fake.pump()
        self.instances.append(plugin)
        tab = plugin._handlers["paint"][0].__self__
        return fake, tab

    def packet(self, offset, size, packed=None):
        packed = self.packed if packed is None else packed
        return fragment(self.card, packed, offset, packed[offset:offset + size])

    def archives(self):
        return sorted((self.base / "PixelQSO" / "qso-log").glob("*.json"))

    def document(self):
        paths = self.archives()
        self.assertEqual(len(paths), 1)
        return json.loads(paths[0].read_text())

    def test_partial_reception_enters_contacts_only_above_normal_25_percent_threshold(self):
        fake, tab = self.station()
        fake.hear(self.packet(0, 90), self.peer)  # 23.4%; not archivable
        fake.pump()
        self.assertEqual(self.archives(), [])
        fake.hear(self.packet(90, 48), self.peer)  # 35.9%; provisional
        fake.pump()
        doc = self.document()
        self.assertEqual(doc["peer_callsign"], self.peer)
        self.assertEqual(doc["peer_grid"], "CN85")
        self.assertEqual(doc["status"], "Partial artwork heard")
        self.assertEqual(doc["sent_cards"], [])
        received, = doc["received_cards"]
        self.assertEqual(received["card"]["callsign"], self.peer)
        self.assertEqual(received["card"]["card_id"], 41001)
        self.assertEqual(received["card"]["width"], 32)
        self.assertEqual(received["card"]["height"], 32)
        self.assertEqual(len(received["pixels"]), 1024)
        self.assertEqual(len(received["card"]["palette"]), 8)
        self.assertEqual(received["receive_profile"], "Ragtime App 2")
        self.assertFalse(received["card"]["exact"])
        self.assertEqual(sum(received["card"]["pixel_coverage"]), 368)
        self.assertEqual(fake.errors, [])

    def test_verified_completion_upgrades_the_same_qso_library_entry(self):
        fake, tab = self.station()
        fake.hear(self.packet(0, 138), self.peer)
        fake.pump()
        partial = self.document()
        logged_at = partial["received_cards"][0]["logged_at"]
        self.assertEqual(partial["status"], "Partial artwork heard")
        fake.hear(self.packet(246, 138), self.peer)
        fake.pump()
        second = self.document()
        self.assertEqual(len(second["received_cards"]), 1)
        self.assertGreater(sum(second["received_cards"][0]["card"]["pixel_coverage"]),
                           sum(partial["received_cards"][0]["card"]["pixel_coverage"]))
        fake.hear(self.packet(138, 108), self.peer)
        fake.pump()
        final = self.document()
        self.assertEqual(final["status"], "Verified artwork heard")
        self.assertTrue(final["received_cards"][0]["card"]["exact"])
        self.assertTrue(final["received_cards"][0]["card"]["whole_raster_crc32_valid"])
        self.assertTrue(final["received_cards"][0]["card"]["content_tag_valid"])
        self.assertEqual(final["received_cards"][0]["logged_at"], logged_at)
        self.assertEqual(len(final["received_cards"]), 1)
        self.assertEqual(len(self.archives()), 1)
        self.assertEqual(fake.errors, [])

    def test_replayed_old_receive_cache_backfills_qso_library_silently(self):
        fake1, tab1 = self.station()
        fake1.hear(self.packet(0, 138), self.peer)
        fake1.pump()
        first_path, = self.archives()
        first_path.unlink()  # simulate installing the new feature on 0.3.3
        self.instances.pop().stop()
        fake2, tab2 = self.station()
        self.assertEqual(fake2.cards, [])
        self.assertEqual(len(tab2.cards), 1)
        restored = self.document()
        self.assertEqual(restored["status"], "Partial artwork heard")
        self.assertEqual(sum(restored["received_cards"][0]["card"]["pixel_coverage"]), 368)
        fake2.hear(self.packet(246, 138), self.peer)
        fake2.pump()
        self.assertEqual(len(self.archives()), 1)
        self.assertEqual(len(self.document()["received_cards"]), 1)
        self.assertEqual(fake2.errors, [])

    def test_different_content_with_same_card_id_is_archived_separately(self):
        fake, tab = self.station()
        fake.hear(self.packet(0, 138), self.peer)
        fake.pump()
        alternate = bytes([self.packed[0] ^ 1]) + self.packed[1:]
        fake.hear(self.packet(246, 138, alternate), self.peer)
        fake.pump()
        self.assertEqual(len(self.archives()), 2)
        self.assertTrue(all(json.loads(p.read_text())["status"] == "Partial artwork heard"
                            for p in self.archives()))
        self.assertEqual(fake.errors, [])

    def test_repeated_or_outgoing_frames_do_not_pollute_qso_library(self):
        fake, tab = self.station()
        tab.activity("tx", "N0PXA", self.packet(0, 138))
        self.assertEqual(self.archives(), [])
        packet = self.packet(0, 138)
        for _ in range(5):
            fake.hear(packet, self.peer)
            fake.pump()
        doc = self.document()
        self.assertEqual(len(doc["received_cards"]), 1)
        self.assertEqual(len(self.archives()), 1)
        self.assertEqual(doc["received_cards"][0]["receive_attempts"], 1)
        self.assertEqual(fake.errors, [])


if __name__ == "__main__":
    unittest.main()
