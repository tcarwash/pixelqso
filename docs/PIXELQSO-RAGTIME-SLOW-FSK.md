# PixelQSO Ragtime slow-FSK packet optimization

**Plugin release:** 0.3.5 · Ragtime App 2 · no firmware changes.

## Ownership and scheduling

Ragtime owns data2g-host, modulation selection, PTT, radio channel access,
station Hello, and the rolling **60-second Data2G airtime budget per 10 minutes**.
PixelQSO does **not** alter this limit. Ragtime's Plugin API supplies its
current transport mode and estimated `bytes_per_s`, and reports send states,
including airtime-budget waits, holds, and transmission completion.

The main reason PixelQSO sometimes appears stuck on low-speed FSK is that
a *single* 190-byte raster fragment can already require more airtime than
the 60-second allowance. Merely reducing the *number* of fragments by
compressing a whole image into a 200-byte App record is insufficient. A
sender must choose a frame size the host can actually schedule.

## Wire format

Existing PixelQSO PQI2 v1 packets have a 53-byte header repeated on
every independently decodable raster fragment. Ragtime's sender attribution
already provides the source callsign, and typical callsigns and grid
locators don't require zero-padded 12+8 byte fields.

Ragtime App 2 in broadcast mode can instead send the **PQS2** short envelope:

| Field | Format |
| --- | --- |
| Magic | `PQS2` (4 bytes) |
| Flags | 1 byte: zlib compressed, optional SNR |
| Card | 16-bit card ID |
| Raster | 1 byte each width, height, packed palette+message kind |
| Position | 16-bit raster byte offset, 16-bit decoded chunk size |
| Whole image | CRC32 plus BLAKE2s-8 content ID |
| Author and locator | 1 byte for their lengths, then variable bytes |
| Optional SNR | signed byte if present |
| Checked bytes | raw chunk, or independent zlib chunk |

The fixed header is **27 bytes** rather than **53 bytes**. When the card's
authored callsign equals Ragtime's authenticated sender, the callsign does
not need to appear again. If the authored callsign differs, it is explicitly
preserved (not silently replaced by the sender). Existing grids, card
IDs, palette choices, optional SNR, full-raster checksums, and content
identity survive a lossless round trip.

Every short radio frame can be decoded independently, **including frames
received out of order or without the first frame**. No persistent zlib
dictionary or earlier frame is required. Short frames are expanded into
original PQI2 before feeding the native gallery, cached partial-fragment
combiner, QSO library or standalone editor KISS receiver. Whole-raster CRC
and BLAKE2s checks still gate the 'Verified image' status; partial
receptions remain partial.

Invalid widths, palettes, ranges, lengths, unknown flags, compressed stream
junk, oversized decompressed data, and inconsistent decoded byte counts are
rejected before the original PQI2 processing.

## Frame sizing

On faster modes, the native Ragtime card sender greedily chooses the largest
*independently decodable* compressed fragment fitting the App room. Several
real 32x32 test cards previously needing three PQI2 frames
(190 + 190 + 163 = 543 application bytes) now need only **one compact
message of about 184–211 bytes**; harder images may use two.

On slow FSK, the packet-size target is additionally reduced using the
mode's reported `bytes_per_s`: roughly 35 seconds' estimated byte budget
minus Ragtime's App-record allowance and any visible notice, leaving margin
for control and periodic Hello. Ragtime always makes the final scheduling
decision; this is deliberately a conservative heuristic, not a way to
override its budget.

For illustration with a simulated FSK rate of **2.9 bytes/second**, the
resulting App payload limit is **67 bytes**. A 32x32 card that could be
one compact 184-byte record at a faster rate is instead split into seven
short self-contained records of **67 bytes or fewer**. That is more
fragments but each individual record is schedulable within the constrained
slow-modulation budget. A complete card on extremely slow FSK may still
require **many 10-minute airtime windows**.

At extreme ultra-narrow rates, the host may have insufficient airtime
for even one complete independently checked short header plus a pixel.
In this case the plugin refuses the operation before keying rather than
sending a packet that cannot ever clear Ragtime's airtime allowance.

The standalone PixelQSO app still sends ordinary PQI2 over its local KISS
socket. The Ragtime bridge converts/splits that original fragment into
one or more budget-sized PQS2 App records. The editor's one KISS ACK comes
**only after every on-air subfragment is reported transmitted** by Ragtime,
never on acceptance into a queue or as a fake receiver ACK. This also
preserves the standalone editor's existing expected TX progress semantics.

The first-fragment `shares PixelQSO artwork` notice is suppressed on newer
Ragtime versions that support in-chat image cards, avoiding a duplicate
announcement and saving a little airtime.

## Interoperability

New plugin receivers accept both old, full PQI2 v1 and new PQS2 messages.
**Older Ragtime PixelQSO plugins do not understand PQS2.** If exchanging
with one, enable the persistent **Legacy artwork packets · older PixelQSO
plugins** checkbox in the native PixelQSO tab before sending. This also
applies to the external editor's Ragtime bridge. Legacy mode sends normal
PQI2 without automatic double-transmissions. Private Ragtime session
traffic stays on the original PQI2 format.

No assumptions are made about a peer's plugin version from a callsign;
there is currently no capability negotiation. Mixed-version operators
must explicitly choose legacy mode.

Ragtime's independently developed `feature/plugin-hello-airtime` branch
further reduces Hello-related extra codewords when integrated. PixelQSO
does not require that Ragtime patch to read or produce PQS2.

## Qualification

Tests cover lossless codec roundtrips with different authored callsigns,
grid/SNR metadata, malicious/truncated input, limited decompression,
incompressible artwork, old format fallback, out-of-order fragment assembly,
copy-combining, QSO-history persistence, native sender and external editor,
slow FSK room limits, multi-App KISS ACK discipline, and compatibility
preference persistence. They run via Ragtime's FakeRagtime offline; no
on-air keying, radio flash, or modem setting changes were performed.
