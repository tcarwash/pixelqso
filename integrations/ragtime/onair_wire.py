"""Ragtime-only short PixelQSO artwork envelope (App 2).

Converts the unchanged standalone PQI2 v1 checked-raster fragments to a
smaller App payload. Each radio fragment remains independently decodable:
no dictionary, earlier fragment, acknowledgement or mutable per-peer state
is needed. The native gallery and external KISS client always see original
PQI2 bytes after reconstruction.

PQS2, flags:u8, card:u16, width:u8, height:u8, palette_kind:u8,
offset:u16, raw_chunk_size:u16, crc32:u32, image_id:8, lengths:u8,
[snr:i8], [author], [grid], [raw or zlib-compressed chunk].

Length's high nibble is author length (0 means *the attributed outer
Ragtime source*); low nibble is grid length. This omits 0-padding for
callsigns and grids while preserving their original exact metadata.
"""
from __future__ import annotations

import struct
import zlib
import math

from pixelqso_transfer import (
    HEADER, MAGIC, VERSION, BITS_PER_PALETTE, MESSAGE_NAMES,
)

SHORT_MAGIC = b"PQS2"
PACKED = struct.Struct(">4sBHBBBHHL8sB")
COMPRESSED = 1
HAS_SNR = 2
SUPPORTED_FLAGS = COMPRESSED | HAS_SNR
MAX_CHUNK = 4096


def _identity(sender: str) -> bytes:
    try:
        result = sender.upper().encode("ascii")
    except (UnicodeEncodeError, AttributeError) as exc:
        raise ValueError("invalid attributed Ragtime callsign") from exc
    if not 1 <= len(result) <= 12 or b"\x00" in result:
        raise ValueError("Ragtime sender cannot reconstruct PixelQSO callsign")
    return result


def to_air(frame: bytes, sender: str) -> bytes:
    """Compress one *already valid* PQI2 fragment, if representation is useful.

    Do not touch frames which are not PQI2, and never change the standalone
    KISS interface. Ragtime's station attribution is only used for an exact
    callsign match; different author callsigns stay on air.
    """
    if not frame.startswith(MAGIC) or len(frame) <= HEADER.size:
        return frame
    try:
        (magic, version, flags, card, width, height, palette, kind, snr,
         call, grid, offset, total, crc, image) = HEADER.unpack_from(frame)
        author = call.rstrip(b"\x00")
        locator = grid.rstrip(b"\x00")
        src = _identity(sender)
        if (magic != MAGIC or version != VERSION or flags != 0 or
                not 1 <= width < 64 or not 1 <= height < 64 or
                palette not in range(4) or kind not in MESSAGE_NAMES or
                len(author) > 12 or len(locator) > 8 or
                call != author.ljust(12, b"\x00") or
                grid != locator.ljust(8, b"\x00") or
                author != author.upper() or locator != locator.upper() or
                total != (width * height * BITS_PER_PALETTE[palette] + 7) // 8):
            return frame
        chunk = frame[HEADER.size:]
        if (not chunk or len(chunk) > MAX_CHUNK or
                offset + len(chunk) > total or total > 4096):
            return frame
    except (struct.error, ValueError, TypeError):
        return frame

    encoded = zlib.compress(chunk, 6)
    compressed = len(encoded) + 2 < len(chunk)
    if not compressed:
        encoded = chunk
    include_snr = snr != -128
    if not author:
        # An anonymous card author cannot be replaced by a callsign.
        return frame
    author_bytes = b"" if author == src else author
    lengths = (len(author_bytes) << 4) | len(locator)
    head = PACKED.pack(
        SHORT_MAGIC, int(compressed) | (HAS_SNR if include_snr else 0),
        card, width, height, (palette << 2) | kind, offset, len(chunk),
        crc, image, lengths)
    result = head + (struct.pack("b", snr) if include_snr else b"") + author_bytes + locator + encoded
    return result if len(result) < len(frame) else frame


def from_air(frame: bytes, sender: str) -> bytes:
    """Turn Ragtime PQS2 into the original canonical PQI2 bytes, strictly."""
    if not frame.startswith(SHORT_MAGIC):
        return frame
    if len(frame) <= PACKED.size:
        raise ValueError("truncated PixelQSO compact frame")
    (magic, flags, card, width, height, info, offset, size,
     crc, image, lengths) = PACKED.unpack_from(frame)
    if flags & ~SUPPORTED_FLAGS:
        raise ValueError("unrecognized PixelQSO compact flags")
    palette, kind = info >> 2, info & 3
    if (palette not in range(4) or kind not in MESSAGE_NAMES or
            not 1 <= width < 64 or not 1 <= height < 64 or
            size < 1 or size > MAX_CHUNK or
            offset + size > (width * height * BITS_PER_PALETTE[palette] + 7) // 8):
        raise ValueError("invalid PixelQSO compact raster dimensions")
    author_len, grid_len = lengths >> 4, lengths & 15
    if author_len > 12 or grid_len > 8:
        raise ValueError("invalid PixelQSO compact metadata lengths")
    at = PACKED.size
    if flags & HAS_SNR:
        if at >= len(frame):
            raise ValueError("truncated PixelQSO SNR")
        (snr,) = struct.unpack_from("b", frame, at)
        if snr == -128:
            raise ValueError("invalid explicit PixelQSO SNR")
        at += 1
    else:
        snr = -128
    if len(frame) < at + author_len + grid_len + 1:
        raise ValueError("truncated PixelQSO callsign or chunk")
    author = (frame[at:at + author_len] if author_len else _identity(sender))
    at += author_len
    locator = frame[at:at + grid_len]
    at += grid_len
    try:
        if (author != author.upper() or locator != locator.upper() or
                not author.isascii() or not locator.isascii() or
                b"\x00" in author or b"\x00" in locator):
            raise ValueError("invalid PixelQSO compact author or locator")
    except AttributeError as exc:
        raise ValueError("bad PixelQSO string metadata") from exc
    packed = frame[at:]
    if flags & COMPRESSED:
        decoder = zlib.decompressobj()
        try:
            chunk = decoder.decompress(packed, size + 1)
            if len(chunk) > size or decoder.unconsumed_tail:
                raise ValueError("compressed PixelQSO raster expanded beyond limit")
            chunk += decoder.flush(size + 1 - len(chunk))
        except zlib.error as exc:
            raise ValueError("invalid compressed PixelQSO raster") from exc
        if (not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
                or len(chunk) != size):
            raise ValueError("compressed PixelQSO raster length mismatch")
    else:
        chunk = packed
        if len(chunk) != size:
            raise ValueError("uncompressed PixelQSO raster length mismatch")
    total = (width * height * BITS_PER_PALETTE[palette] + 7) // 8
    return (HEADER.pack(MAGIC, VERSION, 0, card, width, height, palette,
                        kind, snr, author.ljust(12, b"\x00"),
                        locator.ljust(8, b"\x00"), offset, total, crc, image)
            + chunk)


def status_for_ragtime(out) -> str:
    """Use Ragtime's actual send.state reason, not guessed TX progress."""
    if out.state == "queued":
        if out.why == "budget":
            wait = getattr(out, "after_s", None)
            if isinstance(wait, (int, float)) and wait > 0:
                return "Airtime budget · about %dm %ds remaining" % (int(wait) // 60, int(wait) % 60)
            return "Airtime budget · waiting for allowance"
        if out.why == "held" or out.held:
            return "Radio held · " + str(out.held or "station hold").replace("_", " ")
        if out.why == "session":
            return "Ragtime session busy"
        return "Channel busy / awaiting Ragtime"
    if out.state == "transmitted":
        return "Frame transmitted by Ragtime"
    if out.state == "rejected":
        return "Ragtime rejected · " + str(out.reason or "unknown")
    return str(out.state or "pending")



def budgeted_room(plugin, *, notice=None, path="broadcast"):
    """A conservative per-App payload target under Ragtime's 60-second cap.

    Transport.bytes_per_s is supplied by Ragtime for the current modem
    gear, not an invented bitrate. Its cost includes Data2G codeword and
    control overhead. Aim below the whole budget to leave a margin for the
    periodic Hello. This is packet sizing, *not* a budget override.
    """
    room = int(plugin.room(path, notice))
    if path != "broadcast":
        return room
    transport = plugin.transport
    rate = getattr(transport, "bytes_per_s", None)
    if isinstance(rate, (int, float)) and math.isfinite(rate) and rate > 0:
        # The current Ragtime Outbox counts 29 bytes of estimated App-record
        # overhead; conservatively allow another five bytes. Keep a stable
        # full-window target rather than shrinking every queued fragment
        # as seconds_left approaches zero.
        extra = len(notice.encode("utf-8")) + 1 if notice else 0
        return min(room, max(0, int(rate * 35.0 - 34 - extra)))
    mode = str(getattr(transport, "mode", "") or "").lower()
    if "fsk" in mode or mode.startswith("n4-"):
        return min(room, 72)
    return room


def segment_v1(frame: bytes, sender: str, first_room: int, following_room: int):
    """Split one valid PQI2 v1 fragment into short checked radio fragments.

    For each split, only the original offset changes. The card's full-image
    CRC32/digest, width, palette, original author and grid are repeated,
    allowing any fragment to be received out of order or across restarts.
    Never emit a payload larger than its on-air room target.
    """
    if not frame.startswith(MAGIC) or len(frame) <= HEADER.size:
        air = to_air(frame, sender)
        if len(air) > first_room:
            raise ValueError("non-raster PixelQSO message exceeds slow-mode App budget")
        return [(frame, air)]
    (magic, version, flags, card, width, height, palette, kind, snr,
     call, grid, base, total, crc, image) = HEADER.unpack_from(frame)
    if (version != VERSION or flags or
            palette not in range(4) or kind not in MESSAGE_NAMES or
            not 1 <= width < 64 or not 1 <= height < 64 or
            total != (width * height * BITS_PER_PALETTE[palette] + 7) // 8):
        raise ValueError("unsupported PixelQSO card fragment for safe segmentation")
    data = frame[HEADER.size:]
    if not data or base + len(data) > total:
        raise ValueError("bad source fragment range")
    result = []
    offset = 0
    while offset < len(data):
        room = int(first_room if not result else following_room)
        lo, hi = 1, min(len(data) - offset, MAX_CHUNK)
        chosen = None
        while lo <= hi:
            take = (lo + hi) // 2
            original = (HEADER.pack(
                magic, version, flags, card, width, height, palette, kind,
                snr, call, grid, base + offset, total, crc, image)
                + data[offset:offset + take])
            wire = to_air(original, sender)
            if len(wire) <= room:
                chosen = (original, wire, take)
                lo = take + 1
            else:
                hi = take - 1
        if chosen is None:
            raise ValueError("slow-mode App limit cannot carry any card pixels")
        result.append(chosen[:2])
        offset += chosen[2]
    return result
