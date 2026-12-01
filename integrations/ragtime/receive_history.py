"""Bounded, validated PQI2 receive history for copy combining across plugin restarts.

The native Ragtime receiver normally merges independently checked fragments in
memory. Save only frames the protocol decoder accepted so a later plugin
process can replay them into that same decoder. No GUI or third-party modules.
"""
import base64
import binascii
import json
import os
import re
import tempfile
import time
from collections import OrderedDict
from pathlib import Path

from pixelqso_transfer import HEADER, CardTransferReceiver

CACHE_VERSION = 1
MAX_IMAGES = 24
MAX_PARTS_PER_IMAGE = 128
MAX_FRAME_BYTES = 4096
MAX_FILE_BYTES = 512 * 1024
MAX_AGE_SECONDS = 14 * 86400


def history_path(receiving_call):
    """Use an operator-specific location outside the installed plugin ZIP."""
    given = os.environ.get("PIXELQSO_RAGTIME_RX_CACHE", "").strip()
    if given.lower() == "off":
        return None
    if given:
        return Path(given).expanduser()
    if os.name == "nt":
        home = Path(os.environ.get("APPDATA") or
                    str(Path.home() / "AppData" / "Roaming"))
    else:
        home = Path(os.environ.get("XDG_DATA_HOME") or
                    str(Path.home() / ".local" / "share"))
    safe = re.sub(r"[^A-Z0-9-]", "_", str(receiving_call).upper())[:16] or "N0CALL"
    return home / "pixelqso" / "ragtime" / ("receive-cache-" + safe + ".json")


def frame_key(sender, report):
    """Only matching content tags and full raster identity may be combined."""
    return "|".join((
        str(sender).upper(), str(report["callsign"]), str(report["grid"]),
        str(report["width"]), str(report["height"]), str(report["palette_id"]),
        str(report["image_crc32"]), str(report["image_id"]),
    ))


class ReceiveHistory:
    def __init__(self, receiving_call, *, now=None):
        self.path = history_path(receiving_call)
        self.now = now or time.time
        self.images = OrderedDict()
        self._load()

    def _load(self):
        if self.path is None:
            return
        try:
            with self.path.open("rb") as f:
                raw = f.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                return
            data = json.loads(raw.decode("utf-8"))
            if data.get("version") != CACHE_VERSION or not isinstance(data.get("images"), list):
                return
            current = self.now()
            for item in data["images"][:MAX_IMAGES]:
                if not isinstance(item, dict):
                    continue
                key, sender, path, updated, parts = (
                    item.get("key"), item.get("sender"), item.get("path"),
                    item.get("updated"), item.get("parts"))
                if (not isinstance(key, str) or len(key) > 160 or
                        not isinstance(sender, str) or not 1 <= len(sender) <= 24 or
                        not isinstance(updated, (int, float)) or
                        not -300 <= current - updated <= MAX_AGE_SECONDS or
                        path not in ("broadcast", "session") or
                        not isinstance(parts, list) or len(parts) > MAX_PARTS_PER_IMAGE):
                    continue
                valid = []
                for value in parts:
                    if not isinstance(value, str):
                        continue
                    try:
                        frame = base64.b64decode(value, validate=True)
                    except (ValueError, binascii.Error):
                        continue
                    if HEADER.size < len(frame) <= MAX_FRAME_BYTES and frame.startswith(b"PQI2\x01"):
                        valid.append(value)
                if valid:
                    self.images[key] = dict(key=key, sender=sender, path=path,
                                            updated=updated, parts=valid)
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            # A damaged or absent cache must never prevent the radio bridge
            # from starting. On the next valid frame it can be replaced.
            self.images.clear()

    def replay(self, receiver):
        """Reconstruct only protocol-verified fragments. Never emit chat cards."""
        restored = OrderedDict()
        for key, item in list(self.images.items()):
            frames = []
            # Validate the *whole* persisted copy in a scratch receiver.
            # A corrupt later frame must not leave earlier, untrusted cache
            # bytes in the live receiver before the image is rejected.
            scratch = CardTransferReceiver(max_assemblies=1)
            try:
                for text in item["parts"]:
                    frame = base64.b64decode(text, validate=True)
                    _, report = scratch.feed(item["sender"], frame)
                    if frame_key(item["sender"], report) != key:
                        raise ValueError("cache identity mismatch")
                    frames.append(frame)
            except (ValueError, binascii.Error):
                self.images.pop(key, None)
                continue
            final = None
            for frame in frames:
                assembly, report = receiver.feed(item["sender"], frame)
                final = (item["sender"], item["path"], assembly, report)
            if final is not None:
                restored[key] = final
        return list(restored.values())

    def record(self, sender, path, frame, report):
        """Persist a checked, accepted RX fragment and keep a fixed-size LRU."""
        if self.path is None or len(frame) > MAX_FRAME_BYTES:
            return
        key = frame_key(sender, report)
        item = self.images.pop(key, dict(key=key, sender=sender, path=path,
                                         updated=0, parts=[]))
        encoded = base64.b64encode(frame).decode("ascii")
        if encoded not in item["parts"]:
            if len(item["parts"]) >= MAX_PARTS_PER_IMAGE:
                item["parts"].pop(0)
            item["parts"].append(encoded)
        item["updated"] = self.now()
        item["path"] = path
        self.images[key] = item
        while len(self.images) > MAX_IMAGES:
            self.images.popitem(last=False)
        self._save()

    def _save(self):
        if self.path is None:
            return
        doc = {"version": CACHE_VERSION, "images": list(self.images.values())}
        encoded = json.dumps(doc, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        while len(encoded) > MAX_FILE_BYTES and self.images:
            self.images.popitem(last=False)
            doc["images"] = list(self.images.values())
            encoded = json.dumps(doc, separators=(",", ":")).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temp = tempfile.mkstemp(prefix=".receive-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(encoded)
            if os.name != "nt":
                os.chmod(temp, 0o600)
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
