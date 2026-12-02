"""Off-air PQS2 short-raster and slow-FSK PixelQSO integration tests."""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "integrations" / "ragtime"))

from pixelqso_transfer import (
    HEADER, CardTransferReceiver, PALETTES, fragment,
)
from saved_cards import saved_cards, frames, frames_onair
from onair_wire import (
    SHORT_MAGIC, PACKED, to_air, from_air, status_for_ragtime,
)
from ragtime_plugin import FakeRagtime
from main import make_plugin


class ShortRasterCodec(unittest.TestCase):
    def setUp(self):
        self.call = "N0PXA"
        self.card = SimpleNamespace(
            callsign=self.call, grid="CN85", card_id=171, width=32,
            height=32, palette=PALETTES[0],
        )
        self.packed = bytes((i * 59 + 17) % 256 for i in range(384))

    def packet(self, packed=None, *, call=None, offset=0, count=138,
               snr=None):
        card = SimpleNamespace(**vars(self.card))
        if call is not None:
            card.callsign = call
        data = self.packed if packed is None else packed
        return fragment(card, data, offset, data[offset:offset + count],
                        snr_db=snr)

    def test_short_payload_roundtrip_author_locator_and_optional_snr(self):
        for call in (self.call, "W7ABC", "AG7SU/P"):
            for snr in (None, -47, 13):
                raw = self.packet(call=call, snr=snr)
                wire = to_air(raw, self.call)
                self.assertTrue(wire.startswith(SHORT_MAGIC))
                self.assertLess(len(wire), len(raw))
                self.assertEqual(from_air(wire, self.call), raw)
                original = CardTransferReceiver().feed(self.call, raw)[1]
                reconstructed = CardTransferReceiver().feed(
                    self.call, from_air(wire, self.call))[1]
                self.assertEqual(
                    tuple(original[x] for x in ("callsign", "grid", "card_id",
                                                "image_id", "image_crc32",
                                                "snr_db", "color_stage")),
                    tuple(reconstructed[x] for x in ("callsign", "grid", "card_id",
                                                     "image_id", "image_crc32",
                                                     "snr_db", "color_stage")))

    def test_partial_fragment_out_of_order_and_copy_combining(self):
        raws = [
            self.packet(offset=0, count=138),
            self.packet(offset=138, count=138),
            self.packet(offset=276, count=108),
        ]
        receiver = CardTransferReceiver()
        result = None
        for ix in (2, 0, 1):
            wire = to_air(raws[ix], self.call)
            full = from_air(wire, self.call)
            self.assertEqual(full, raws[ix])
            _, result = receiver.feed(self.call, full)
        self.assertIsNotNone(result)
        self.assertTrue(result["exact"])
        self.assertEqual(result["crc_blocks_passed"], 3)

    def test_no_stored_peer_context_needed_for_each_fragment(self):
        raw = self.packet(offset=138, count=138)
        wire = to_air(raw, self.call)
        self.assertEqual(CardTransferReceiver().feed(
            self.call, from_air(wire, self.call))[1]["color_stage"],
            "36% received")

    def test_fallback_and_plain_unrelated_messages(self):
        self.assertEqual(to_air(b"not pixel art", self.call), b"not pixel art")
        self.assertEqual(from_air(b"not pixel art", self.call), b"not pixel art")
        self.assertEqual(to_air(self.packet(), ""), self.packet())
        self.assertEqual(from_air(self.packet(), "AG7SU"), self.packet())

    def test_strict_malformed_header_and_bounded_inflate(self):
        original = self.packet()
        compressed = to_air(original, self.call)
        self.assertTrue(compressed.startswith(SHORT_MAGIC))
        mutation = bytearray(compressed)
        bad = []
        bad.append(b"PQS2")
        bad.append(compressed[:PACKED.size])
        mutation[4] |= 0x80
        bad.append(bytes(mutation))
        mutation = bytearray(compressed)
        mutation[9] = 255  # unsupported palette kind
        bad.append(bytes(mutation))
        mutation = bytearray(compressed)
        # At byte 12, the compact fragment's decoded byte count begins.
        mutation[12:14] = struct.pack(">H", 1)
        bad.append(bytes(mutation))
        bad.append(compressed + b"BAD")  # disallow trailing zlib streams
        if compressed[4] & 1:
            mutation = bytearray(compressed)
            mutation[-1] ^= 0x3A
            bad.append(bytes(mutation))
        for sample in bad:
            with self.subTest(sample=sample[:24].hex()):
                with self.assertRaises(ValueError):
                    from_air(sample, self.call)

    def test_adaptive_frames_are_independently_checked_and_smaller(self):
        starter = next(x for x in saved_cards(self.call).values()
                       if x["label"].startswith("Starter"))
        old = frames(starter, 225)
        new = frames_onair(starter, self.call, 225, 225)
        self.assertLessEqual(len(new), len(old))
        self.assertLess(sum(len(wire) for _, wire in new),
                        sum(len(frame) for frame in old))
        receiver = CardTransferReceiver()
        result = None
        for raw, wire in reversed(new):
            self.assertLessEqual(len(wire), 225)
            self.assertEqual(from_air(wire, self.call), raw)
            _, result = receiver.feed(self.call, from_air(wire, self.call))
        self.assertTrue(result["exact"])
        self.assertEqual(bytes(receiver.assemblies[next(
            iter(receiver.assemblies))].data), starter["packed"])

    def test_incompressible_data_stays_lossless(self):
        packed = bytes(range(256)) + bytes(range(128))
        item = {"packed": packed, "card": self.card}
        new = frames_onair(item, self.call, 225, 225)
        decoder = CardTransferReceiver()
        for raw, wire in new:
            self.assertLessEqual(len(wire), 225)
            self.assertEqual(from_air(wire, self.call), raw)
            result = decoder.feed(self.call, from_air(wire, self.call))[1]
        self.assertTrue(result["exact"])

    def test_extremely_slow_mode_fails_before_sending_an_unschedulable_fragment(self):
        from onair_wire import budgeted_room
        from saved_cards import frames_onair
        from types import SimpleNamespace
        from unittest.mock import Mock
        p = SimpleNamespace(
            room=lambda path, notice=None: 225,
            transport=SimpleNamespace(bytes_per_s=0.5, mode="n4-qpsk-r1/5"))
        cap = budgeted_room(p)
        self.assertLess(cap, PACKED.size + 1)
        item = next(x for x in saved_cards(self.call).values()
                    if x["label"].startswith("Starter"))
        with self.assertRaises(ValueError):
            frames_onair(item, self.call, cap, cap)

    def test_budget_vs_hold_progress(self):
        self.assertIn("9m 12s", status_for_ragtime(SimpleNamespace(
            state="queued", why="budget", after_s=552, held="")))
        self.assertIn("receive only", status_for_ragtime(SimpleNamespace(
            state="queued", why="held", after_s=None, held="receive_only")))


class NativeShortRaster(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.dict(os.environ, {
            "PIXELQSO_DATA_DIR": self.tmp.name,
            "PIXELQSO_RAGTIME_WIRE_PREF": str(Path(self.tmp.name) / "prefs.json"),
            "PIXELQSO_RAGTIME_RX_CACHE": str(Path(self.tmp.name) / "reception.json"),
        })
        self.patch.start()
        self.plugin, self.bridge = make_plugin(start_bridge=False)
        self.host = FakeRagtime(call="N0PXA", app=2, auto=False)
        self.host.attach(self.plugin)
        self.host.pump()

    def tearDown(self):
        self.bridge._kiss = None
        self.plugin.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def test_overheard_short_artwork_updates_gallery_and_persisted_copy(self):
        packed = bytes((i * 59 + 17) % 256 for i in range(384))
        card = SimpleNamespace(callsign="W7ABC", grid="CN85",
                               card_id=112, width=32, height=32,
                               palette=PALETTES[0])
        for offset in (138, 0, 276):
            n = min(138, len(packed) - offset)
            raw = fragment(card, packed, offset, packed[offset:offset + n])
            wire = to_air(raw, "W7ABC")
            self.host.hear(wire, "W7ABC", path="broadcast")
            self.host.pump()
        tab = self.plugin._handlers["paint"][0].__self__
        self.assertEqual(len(tab.cards), 1)
        self.assertTrue(next(iter(tab.cards.values()))["report"]["exact"])
        self.assertEqual(next(iter(tab.cards.values()))["report"]["callsign"], "W7ABC")
        self.assertTrue(Path(os.environ["PIXELQSO_RAGTIME_RX_CACHE"]).is_file())
        self.assertEqual(self.host.errors, [])

    def test_native_fsk_mode_keeps_each_transmission_within_budget_room(self):
        from onair_wire import budgeted_room
        self.host.mode = "fsk8r50-r1/3"
        self.host.set_gear(2.9)
        self.host.pump()
        cap = budgeted_room(self.plugin)
        self.assertGreater(cap, 45)
        self.assertLess(cap, 100)
        tab = self.plugin._handlers["paint"][0].__self__
        key = next(k for k, v in tab.saved.items() if "Starter" in v["label"])
        tab._begin_send({"call": "K7ABC"}, key)
        self.host.pump()
        self.assertIsNotNone(tab.send_job)
        n = len(tab.send_job["frames"])
        self.assertGreater(n, 2)
        for i in range(n):
            self.assertEqual(len(self.host.sent), i + 1)
            item = self.host.sent[-1]
            self.assertLessEqual(len(item.data), cap)
            self.assertTrue(item.data.startswith(SHORT_MAGIC))
            self.host.transmit()
            self.host.pump()
        self.assertEqual(tab._pending_cards(), 0)
        self.assertEqual(len(self.host.sent), n)
        self.assertIn("remote reception not confirmed", self.host.tabs["pixelqso"]["status"])
        self.assertEqual(self.host.errors, [])

    def test_editor_kiss_ack_waits_until_all_fsk_budgeted_subfragments_transmitted(self):
        from bridge import KissParser, KISS_ACKMODE
        from onair_wire import budgeted_room
        self.host.mode = "fsk8r50-r1/3"
        self.host.set_gear(2.9)
        self.host.pump()
        item = next(x for x in saved_cards("N0PXA").values()
                    if x["label"].startswith("Starter"))
        raw = frames(item, 225)[0]
        self.bridge._kiss = object()
        self.bridge._opened_call = "N0PXA"
        self.bridge._generation = 0
        captured = []
        self.bridge._send_bytes = lambda conn, data: captured.append(data) or True
        self.bridge._ingress_count = 1
        self.bridge._enqueue(0, b"\x00\x03", raw)
        self.host.pump()
        parts = self.bridge._pending["parts"]
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(air) <= budgeted_room(self.plugin)
                            for _, air in parts))
        receiver = CardTransferReceiver()
        for ix in range(len(parts)):
            self.assertEqual(len(self.host.sent), ix + 1)
            air = self.host.sent[ix].data
            self.assertEqual(from_air(air, "N0PXA"), parts[ix][0])
            receiver.feed("N0PXA", from_air(air, "N0PXA"))
            self.host.transmit()
            self.host.pump()
            acks = [f for chunk in captured for f in KissParser().feed(chunk)
                    if f[:2] == (1, KISS_ACKMODE)]
            self.assertEqual(len(acks), int(ix == len(parts) - 1))
        self.assertIsNone(self.bridge._pending)
        self.assertEqual(self.host.errors, [])

    def test_legacy_toggle_persists_and_unmodified_full_packets_decode(self):
        import json
        raw_card = next(x for x in saved_cards("N0PXA").values()
                        if x["label"].startswith("Starter"))
        frame = frames(raw_card, 225)[0]
        self.assertFalse(self.bridge.legacy_wire)
        self.assertTrue(self.bridge.for_air(frame).startswith(SHORT_MAGIC))
        self.host.control("pixelqso", "legacy-wire", True)
        self.host.pump()
        self.assertTrue(self.bridge.legacy_wire)
        self.assertEqual(self.bridge.for_air(frame), frame)
        self.assertTrue(json.loads(self.bridge.wire_path.read_text()))
        self.host.control("pixelqso", "legacy-wire", False)
        self.host.pump()
        self.assertFalse(self.bridge.legacy_wire)
        self.assertFalse(json.loads(self.bridge.wire_path.read_text()))
        self.assertEqual(self.bridge.for_air(frame, "session"), frame)
        self.host.hear(frame, "N0PXA")
        self.host.pump()
        self.assertEqual(len(self.plugin._handlers["paint"][0].__self__.cards), 1)
        self.assertEqual(self.host.errors, [])

    def test_rejected_subfragment_never_acks_original_editor_frame(self):
        from bridge import KissParser, KISS_ACKMODE
        self.host.mode = "fsk8r50-r1/3"
        self.host.set_gear(2.9)
        self.host.pump()
        item = next(x for x in saved_cards("N0PXA").values()
                    if x["label"].startswith("Starter"))
        raw = frames(item, 225)[0]
        class DummySocket:
            def shutdown(self, *_args): pass
            def close(self): pass
        self.bridge._kiss = DummySocket()
        self.bridge._opened_call = "N0PXA"
        self.bridge._generation = 0
        captured = []
        self.bridge._send_bytes = lambda conn, data: captured.append(data) or True
        self.bridge._ingress_count = 1
        self.bridge._enqueue(0, b"\x00\x04", raw)
        self.host.pump()
        self.assertGreater(len(self.bridge._pending["parts"]), 1)
        # A host rejection is never equivalent to a completed transmission.
        self.host.reject_next(reason="budget", retry="no")
        self.host.transmit()
        self.host.pump()
        acks = [f for chunk in captured for f in KissParser().feed(chunk)
                if f[:2] == (1, KISS_ACKMODE)]
        self.assertEqual(acks, [])
        self.assertIsNone(self.bridge._pending)
        self.assertEqual(len(self.host.sent), 1)

    def test_external_editor_bridge_sends_short_bytes_and_receives_full_kiss(self):
        from bridge import KissParser, KISS_DATA, KISS_ACKMODE
        item = next(x for x in saved_cards("N0PXA").values()
                    if x["label"].startswith("Starter"))
        raw = frames(item, 225)[0]
        # Simulate an already-connected local PixelQSO editor, without
        # opening sockets or a radio. Ragtime's fake host owns send.state.
        self.bridge._kiss = object()
        self.bridge._opened_call = "N0PXA"
        self.bridge._generation = 0
        transmitted = []
        self.bridge._send_bytes = lambda conn, data: transmitted.append(data) or True
        self.bridge._ingress_count = 1
        self.bridge._enqueue(0, b"\x00\x01", raw)
        self.host.pump()
        self.assertEqual(len(self.host.sent), 1)
        self.assertTrue(self.host.sent[0].data.startswith(SHORT_MAGIC))
        self.assertEqual(from_air(self.host.sent[0].data, "N0PXA"), raw)
        self.assertEqual(self.host.sent[0].state, "queued")
        self.host.transmit()
        self.host.pump()
        self.assertIsNone(self.bridge._pending)
        decoded = [value for chunk in transmitted
                   for value in KissParser().feed(chunk)]
        self.assertTrue(any(value[:2] == (1, KISS_ACKMODE) for value in decoded))
        # Fake an incoming on-air App frame. It should be expanded before
        # either native gallery or the unchanged editor's KISS decoder.
        self.host.hear(to_air(raw, "N0PXA"), "N0PXA")
        self.host.pump()
        decoded = [value for chunk in transmitted
                   for value in KissParser().feed(chunk)]
        received = [value[2] for value in decoded
                    if value[:2] == (1, KISS_DATA)]
        self.assertEqual(received, [raw])
        self.assertEqual(self.host.errors, [])


if __name__ == "__main__":
    unittest.main()
