"""Small, dependency-free PixelQSO saved-card reader for Ragtime's native UI.

Only standard PixelQSO palettes and ordinary static raster cards are emitted;
full editing, animations and other content stay in the PixelQSO application.
"""
import json
import os
from pathlib import Path
from types import SimpleNamespace

from pixelqso_transfer import BITS_PER_PALETTE, PALETTES, fragment

HERE = Path(__file__).resolve().parent


def pack_pixels(pixels, bits):
    packed = bytearray()
    held = 0
    nbits = 0
    for pixel in pixels:
        held = (held << bits) | pixel
        nbits += bits
        while nbits >= 8:
            nbits -= 8
            packed.append((held >> nbits) & 255)
            held &= (1 << nbits) - 1
    if nbits:
        packed.append(held << (8 - nbits))
    return bytes(packed)


def read_card(path, callsign):
    """Return a bounded validated card, or raise ValueError for malformed data."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        width, height = int(raw["width"]), int(raw["height"])
        palette = tuple(tuple(rgb) for rgb in raw["palette"])
        pixels = raw["pixels"]
        if raw.get("animation"):
            raise ValueError("animated card requires the full editor")
        card_id = int(raw.get("card_id", 0xC0DE))
        grid = str(raw.get("grid", "AA00")).strip().upper() or "AA00"
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise ValueError("unreadable card") from exc
    if not 1 <= width <= 63 or not 1 <= height <= 63 or len(pixels) != width * height:
        raise ValueError("invalid card dimensions or raster")
    if not 0 <= card_id <= 65535 or not 1 <= len(grid) <= 8 or not grid.isascii():
        raise ValueError("invalid card identity")
    if palette not in PALETTES:
        raise ValueError("unsupported palette; open in the PixelQSO editor")
    palette_id = PALETTES.index(palette)
    if any(type(pixel) is not int or not 0 <= pixel < len(palette) for pixel in pixels):
        raise ValueError("invalid card pixel")
    bits = BITS_PER_PALETTE[palette_id]
    packed = pack_pixels(pixels, bits)
    card = SimpleNamespace(callsign=callsign, grid=grid, card_id=card_id,
                           width=width, height=height, palette=palette)
    return {
        "card": card, "packed": packed,
        "report": {"width": width, "height": height, "palette_id": palette_id,
                   "pixels": pixels, "pixel_coverage": [True] * len(pixels),
                   "card_id": card_id, "message_type": "card",
                   "color_stage": "Saved card", "exact": True},
    }


def library_dirs():
    base = Path(os.environ.get("PIXELQSO_DATA_DIR") or
                (Path.home() / ".local" / "share" / "PixelQSO")).expanduser()
    return (base / "cards", base / "sent-cards", HERE / "starter")


def saved_cards(callsign, limit=200):
    """Validated card library in stable display order, with starters last."""
    items = {}
    for directory, kind in zip(library_dirs(), ("My", "Sent", "Starter")):
        if not directory.is_dir():
            continue
        def sort_key(path):
            if kind == "Starter":
                preferred = ("cq-radio", "exchange-signal", "73-sunset", "mountain-signal")
                return (preferred.index(path.stem) if path.stem in preferred else len(preferred),
                        path.stem.casefold())
            try:
                return (-path.stat().st_mtime, path.stem.casefold())
            except OSError:
                return (0, path.stem.casefold())
        files = sorted(directory.glob("*.json"), key=sort_key)
        cap = limit if kind == "Starter" else max(0, limit - 2)
        for path in files:
            if len(items) >= cap:
                break
            try:
                item = read_card(path, callsign)
            except ValueError:
                continue
            item["label"] = "%s: %s" % (kind, path.stem)
            items[str(path)] = item
    return items


def frames(item, max_bytes):
    """Split a saved raster into PQI2 frames no larger than Ragtime permits."""
    from pixelqso_transfer import HEADER
    size = min(190, int(max_bytes)) - HEADER.size
    if size < 1:
        raise ValueError("Ragtime's current app payload capacity is too small")
    packed, card = item["packed"], item["card"]
    return [fragment(card, packed, offset, packed[offset:offset + size])
            for offset in range(0, len(packed), size)]





def frames_onair(item, sender, room_first, room_later):
    """Greedy, independent checked fragments sized *after* air compression."""
    from onair_wire import segment_v1
    packed, card = item["packed"], item["card"]
    if not packed:
        raise ValueError("card raster is empty")
    # Segment against on-air size, not the old uncompressed PQI2 size.
    original = fragment(card, packed, 0, packed)
    return segment_v1(original, sender, room_first, room_later)
