"""Persist Ragtime PixelQSO receptions in the standalone application's QSO library.

A received-only card is not evidence of a completed two-way contact. This
standard-library-only adapter uses the same DATA/qso-log JSON schema read by
PixelQSO's Contacts view, without requiring or starting the Qt editor.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

from pixelqso_transfer import PALETTES
from receive_history import frame_key

MIN_PARTIAL_COVERAGE = 25


def qso_directory():
    """Match the native PixelQSO app's DATA/qso-log location by default."""
    root = Path(os.environ.get("PIXELQSO_DATA_DIR") or
                (Path.home() / ".local" / "share" / "PixelQSO")).expanduser()
    return root / "qso-log"


def _slug(value):
    return re.sub(r"[^A-Z0-9-]", "_", str(value).upper())[:24] or "UNKNOWN"


def _valid_station(value):
    call = str(value).upper()
    return (3 <= len(call) <= 16 and call not in
            ("UNKNOWN", "STATION", "N0CALL", "NO-CALL", "NOCALL") and
            call.isascii() and any(c.isdigit() for c in call) and
            any(c.isalpha() for c in call) and
            all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/-" for c in call))


def _quality(card):
    coverage = card.get("pixel_coverage") or []
    checked = card.get("verified_pixel_coverage") or []
    return (int(bool(card.get("exact"))),
            sum(bool(x) for x in checked),
            sum(bool(x) for x in coverage))


class RagtimeQsoArchive:
    def __init__(self, local_call, *, directory=None, partial_minimum=MIN_PARTIAL_COVERAGE):
        self.local_call = str(local_call).upper()
        self.directory = Path(directory) if directory is not None else qso_directory()
        self.partial_minimum = max(1, min(100, int(partial_minimum)))

    def _target(self, sender, report):
        tag = frame_key(sender, report)
        identity = self.local_call + "|" + tag
        # Same content sent as a different QSO stage is a distinct entry.
        identity += "|" + str(report.get("message_type") or "card")
        digest = hashlib.blake2s(identity.encode("utf-8"), digest_size=12).hexdigest()
        return self.directory / ("ragtime-rx-%s-%s-%s.json" %
                                 (_slug(self.local_call), _slug(sender), digest))

    @staticmethod
    def _snapshot(sender, report):
        width, height = int(report["width"]), int(report["height"])
        count = width * height
        palette_id = int(report["palette_id"])
        palette = PALETTES[palette_id]
        pixels = list(report["pixels"])
        coverage = list(report["pixel_coverage"])
        checked = list(report["verified_pixel_coverage"])
        if (not 1 <= width <= 63 or not 1 <= height <= 63 or
                len(pixels) != count or len(coverage) != count or
                len(checked) != count or
                any(not isinstance(p, int) or not 0 <= p < len(palette)
                    for p in pixels)):
            raise ValueError("invalid PixelQSO image for QSO library")
        if not _valid_station(sender) or not _valid_station(report["callsign"]):
            return None
        verified = bool(report["exact"] and report["whole_raster_crc32_valid"] and
                        report["content_tag_valid"])
        card = {
            "callsign": str(report["callsign"]).upper(),
            "grid": str(report["grid"]).upper(),
            "card_id": int(report["card_id"]),
            "width": width,
            "height": height,
            "palette": [list(color) for color in palette],
            "palette_id": palette_id,
            "message_type": str(report["message_type"]),
            "snr_db": report.get("snr_db"),
            "image_id": str(report["image_id"]),
            "image_crc32": int(report["image_crc32"]),
            "avatar_burst": True,
            "application_protocol_version": int(report["application_protocol_version"]),
            "pixel_coverage": [bool(x) for x in coverage],
            "verified_pixel_coverage": [bool(x) for x in checked],
            "whole_raster_crc32_valid": bool(report["whole_raster_crc32_valid"]),
            "content_tag_valid": bool(report["content_tag_valid"]),
            "exact": verified,
            "color_stage": "Verified image" if verified else str(report["color_stage"]),
            "crc_blocks_passed": int(report.get("crc_blocks_passed") or 0),
            "crc_block_kind": str(report.get("crc_block_kind") or "transport_fragment"),
            "ragtime_sender": str(sender).upper(),
        }
        return {
            "receive_profile": "Ragtime App 2",
            "sample_rate": 0,
            "valid_packet_count": card["crc_blocks_passed"],
            "errors": [],
            "card": card,
            "pixels": pixels,
        }

    def record(self, sender, report):
        """Save an incoming snapshot only when identifiable and worth archiving.

        Returns (written, path) or (False, None). Repeated frames and poorer
        snapshots never downgrade a verified or more complete QSO entry.
        """
        snapshot = self._snapshot(sender, report)
        if snapshot is None:
            return False, None
        card = snapshot["card"]
        if (not card["exact"] and
                sum(card["pixel_coverage"]) * 100 <
                len(card["pixel_coverage"]) * self.partial_minimum):
            return False, None

        target = self._target(sender, report)
        previous = None
        if target.exists():
            previous = json.loads(target.read_text(encoding="utf-8"))
            if (not isinstance(previous, dict) or
                    previous.get("peer_callsign") != str(sender).upper() or
                    not isinstance(previous.get("received_cards"), list) or
                    len(previous["received_cards"]) != 1):
                raise ValueError("unrecognized existing Ragtime QSO archive")
            saved = previous["received_cards"][0]
            saved_card = saved.get("card") or {}
            if (saved_card.get("image_id") != card["image_id"] or
                    saved_card.get("image_crc32") != card["image_crc32"] or
                    saved_card.get("grid") != card["grid"] or
                    saved_card.get("message_type") != card["message_type"]):
                raise ValueError("existing Ragtime QSO archive has different image identity")
            if _quality(card) <= _quality(saved_card):
                return False, target

        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        snapshot["logged_at"] = (previous["received_cards"][0].get("logged_at", stamp)
                                 if previous is not None else stamp)
        snapshot["order"] = 1
        snapshot["receive_attempts"] = 1
        document = {
            "peer_callsign": str(sender).upper(),
            "peer_grid": card["grid"],
            "started_at": (previous.get("started_at") or stamp) if previous else stamp,
            "updated_at": stamp,
            "status": "Verified artwork heard" if card["exact"] else "Partial artwork heard",
            "sent_cards": [],
            "received_cards": [snapshot],
        }
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".ragtime-qso-", suffix=".tmp",
                                         dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(document, output, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return True, target
