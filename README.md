# Pixel QSO

**Beta 1 · version 0.4.0b1**

Pixel QSO sends small QSO/QSL image cards over digital radio. It handles card
identity, fragment transfer, image assembly, previews, and QSO stages. Modems
with the Data2G label run through Data2G's supported host command and KISS
interfaces.

Local experimental modems share protected, versioned mode/copy headers and
soft copy combining. Choose **Copies per card** in Station settings → Options.
See [copy framing and receiver details](tools/COPY_COMBINING.md) and
[HF benchmarks](tools/HF_BENCHMARKS.md).

## Ragtime native plugin (App 2)

Install the **PixelQSO native Ragtime gallery** using the same installable
plugin ZIP workflow as Radio Arcade. Download the Linux/macOS or Windows ZIP
from [PixelQSO Ragtime Plugin v0.3.4](https://github.com/tcarwash/pixelqso/releases/tag/ragtime-plugin-v0.3.4),
then choose **Ragtime → Settings → Plugins → Install plugin…**, select the ZIP,
and enable or restart PixelQSO.

The native tab handles card selection, pixel-perfect previews, inline received
artwork, replies, and sending through Ragtime **without launching** the standalone
PixelQSO application.
Received Ragtime artwork is saved into PixelQSO's **Contacts/QSO library**,
including provisional partials above 25% that are later upgraded to verified.
 Up to eight cards can be queued without a recipient ACK;
Ragtime still controls local transmission, channel access and airtime limits.

The separate full PixelQSO editor is optional and opens only when the operator
selects **Open editor**. The plugin auto-detects standard installs and provides
**PixelQSO → More → Configure editor…** for a custom executable path. If the
editor is absent, the Ragtime plugin continues operating normally. The
installer does not silently install the full Qt application.

The plugin includes Ragtime's Python SDK and can also be installed from
`integrations/ragtime/plugin.json` on a Ragtime build with the source-folder
installer fix. See [the Ragtime integration guide](integrations/ragtime/README.md)
for the separate editor, optional settings and fake-air verification workflow.

### Self-contained Ragtime editor packaging (in development)

The next integrated release is being developed from the same PyInstaller
build as the standalone application. The Ragtime ZIP will contain the full
editor and launch it only when **Open editor** is selected; it will verify
the embedded executable and stage it in a versioned user directory outside
the replaceable plugin installation. **Existing v0.3.4 downloads remain
lightweight** and do not yet contain the editor. See
[unified distribution design](docs/unified-distribution.md) and the
[Ragtime integration guide](integrations/ragtime/README.md).

## Screenshots

| Operate · disconnected setup | Card editor · 73 Sunset starter |
| --- | --- |
| <img src="screenshots/qso-session.png" alt="Pixel QSO Operate page with station connection guidance and an empty session wall" width="480"> | <img src="screenshots/card-editor.png" alt="Pixel QSO card editor showing the 73 Sunset starter card, pixel tools, palette, and save action" width="480"> |

The Operate screenshot uses an isolated fresh profile and does not show active
reception or transmission. The editor screenshot uses the included 73 Sunset
starter card.

### Provisional artwork becoming verified

These three screenshots use a **synthetic receive report** in an isolated UI
profile, not an on-air test. The decoder's raw image is shown first; checking
**Mark unverified pixels** adds a temporary amber confidence overlay, and a
later verified report upgrades the same card tile without adding another card.

| As heard · 75% received | Confidence overlay · 25% CRC | Verified · 100% |
| --- | --- | --- |
| <img src="screenshots/reception-provisional.png" alt="Raw pixel art at 75 percent reception with provisional label" width="280"> | <img src="screenshots/reception-confidence.png" alt="Amber overlay on raw pixels that have not passed CRC" width="280"> | <img src="screenshots/reception-verified.png" alt="Same received card now marked 100 percent verified" width="280"> |

Example cards made in the editor:

![example card, showing a cat](screenshots/cat.png)
![example card, showing a cat](screenshots/toad.png)

### Artwork-first operating

Operate now defaults to Share on air: choose a card and broadcast a standalone
card message without a CQ or formal exchange. Expand Formal QSO stages to use
one-shot CQ, exchange, reception report and 73; the optional repeating CQ
control is inside that panel. Clicking a received artwork tile focuses the
station for a possible reply, but selecting or flipping never transmits.

Standalone cards are broadcast and do not confirm reception by any specific
station. **Up next** is a manually operated playlist: add saved artwork from
My Cards, reorder it, load a card (without transmitting), or explicitly send
the selected card once. A queue entry is retained for retry or manual removal.
The playlist is restored on restart, with deleted cards pruned when the
library refreshes. It does not schedule automatic transmissions.

Recently received cards show callsign, card type, verification state, and a
preview. Click one to focus its station, draw another card, or open that
station's saved archive. Contacts now defaults to chronological **Recent cards**,
and also offers Stations heard (grouped by callsign) and Activity sessions
(including unconfirmed sent broadcasts). The operating model, limits and next
experiments are explained in docs/ARTWORK_FIRST.md.

**Weak-signal artwork stays visible.** The gallery and live preview show raw
heard pixels even when a partial card might be incorrect, alongside separate
heard-pixel and CRC-verified coverage. When the assembler confirms the whole
card, that same gallery tile visibly upgrades to **VERIFIED**. The optional
**Mark unverified pixels** toggle tints tentative pixels without modifying
saved artwork. **Save partials at** defaults to 25% heard pixels, requiring
an identifiable callsign and card ID. The threshold can be changed in Operate;
qualifying partials persist in Recent Cards and improve in place as stronger
copies arrive. See [Reception confidence and benchmark workflow](docs/RECEPTION-CONFIDENCE.md).

### Card editor

The card editor uses an Aseprite-inspired workbench: select pencil, eraser,
fill, eyedropper, marquee, or stamp movement from the **left tool rail**.
Expand the shape icon for outline/filled rectangles and ellipses. The **canvas**
is centered in a scrollable viewport; use **Fit**, 50–300% zoom, or Ctrl++ /
Ctrl+- to inspect pixels. The top bar holds File, Save, Undo/Redo and clipboard
actions. Mirror or Center-out options appear only for tools that support them.

The **right dock** has collapsible Palette, Stamps and Card properties. The
selected color displays its index and hex value; New stamp offers reusable
text/emoji, drawn or imported stamps. Double-click a stamp to place it.
Card properties contain callsign, grid and technical image-format settings.

Select **Add frame 2** in the timeline beneath the canvas to animate a card.
Frame 2 begins as a copy of frame 1;
draw a change or move a placed stamp, then use the live preview. Onion skin,
frame duration and switching remain visible; **More tools** exposes copying
selections or replacing the other frame. Frame switching does not transmit.

**My Cards** uses a gallery with a selected-card inspector. Selecting a card
reveals edit, send-stage assignment, export, copy and advanced actions without
changing the artwork or transmitting. Use Ctrl+1, Ctrl+2, Ctrl+3 to navigate
Operate, My Cards, and Contacts.

### Two-frame animation

The editor supports paired card frames. This capture shows frame switching and
editing with an animation made in Pixel QSO:

![Creating a two-frame animated card in the Pixel QSO editor](screenshots/CQ_smile.gif)

![Creating a two-frame animated card in the Pixel QSO editor](screenshots/rocket.gif)
The included [Chip series](examples/starter-cards/) has four more editor-made
examples: [Neon Summit](examples/starter-cards/chip-01-neon-summit.json),
[Star Runner](examples/starter-cards/chip-02-star-runner.json),
[Bot Boogie](examples/starter-cards/chip-03-bot-boogie.json), and
[Prism Tracker](examples/starter-cards/chip-04-prism-tracker.json). Open the
JSON files in Pixel QSO to edit or use them as the basis for a card.

## Install and run

Python 3.11 or newer is required. The standard install includes the pinned
Data2G host runtime without PyTorch:

The managed host uses [PyAudio, a PortAudio binding](https://people.csail.mit.edu/hubert/pyaudio/).
On Debian or Ubuntu, install PortAudio's development package before installing
from source. Linux desktop bundles also need the PulseAudio runtime library for
Qt Multimedia. On macOS, install PortAudio with Homebrew first. These are the
system prerequisites used by the desktop build workflow.

```sh
# Debian / Ubuntu, Python install from source
sudo apt-get install portaudio19-dev

# Debian / Ubuntu, frozen desktop bundle
sudo apt-get install libpulse0

# macOS
brew install portaudio
```

```sh
uv sync
uv run python -m pixelqso
```

With pip:

```sh
python -m pip install -r requirements-app.txt
python app.py
```

### Windows (install from Python)

This runs Pixel QSO from its Python package instead of the unsigned Windows
desktop bundle. Install 64-bit Python 3.11 and Git for Windows first. In the
Python installer, enable the Python launcher (`py`); after installing Git,
open a new PowerShell window so `git` is on `PATH`. Then run:

```powershell
git clone https://github.com/tcarwash/pixelqso.git
cd pixelqso
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\pixel-qso.exe
```

To start it again later, open PowerShell in the `pixelqso` folder and run
`.\.venv\Scripts\pixel-qso.exe`. To update, run `git pull` and then
`.\.venv\Scripts\python.exe -m pip install --upgrade .` from that folder.

The app includes 16×16, 32×32, and 64×64 cards; 8-, 16-, and 32-color
palettes; drawing, text, and stamps; manual, automatic, and beacon exchanges;
and local card and QSO storage.

## Modem choices

Data2G is the default backend. After connecting, Pixel QSO lists the host's
advertised modes that its broadcast API accepts for this group and that have
enough frame capacity for a Pixel QSO card fragment. Each entry shows the exact
host mode name, bandwidth, and maximum application-frame size.
Usable QPSK rate-1/2 modes near 1.2 kHz and 500 Hz, and a 16-QAM rate-1/2
mode near 1.2 kHz, appear first as **Everyday HF**, **Narrow HF**, and
**Faster · strong path** when available. A separator puts all other host modes
below this shortlist. Your selected mode is retained; unavailable modes are
never recommended.
The transfer estimate reports RF burst airtime; Data2G host channel-access
waits can make elapsed send time longer.

Pixel QSO's local 8-FSK, QPSK, and progressive 4-FSK modems are available
through **Experimental modems** after enabling **Show experimental modem modes**
in Station settings. The narrow 8-FSK modes have an audio placement control that
sets the lowest tone; 300 Hz is the recommended starting offset. It does not
configure Data2G's audio placement.

Four additional experimental payload formats are available: **8-FSK · soft LDPC**
(5.005 s), **QPSK · LDPC + adaptive equalizer** (4.622 s),
**8-FSK · strong RS + outer parity** (5.480 s), and **16-FSK · soft LDPC**
(5.640 s). These are payload times; protected framing adds 3.2 s per copy.
They carry fixed 32×32, eight-color cards and support the shared copy count. The outer-parity mode
provides checked partial previews; the LDPC modes release pixels after whole-card
verification. See [experimental burst formats and validation](docs/EXPERIMENTAL-BURSTS.md).

The experimental names describe modulation and decoding: **8-FSK · RS + soft Chase**
uses Reed–Solomon with bounded soft recovery; **8-FSK · raw pixels** leaves image
pixels unchecked; **QPSK · soft LDPC** uses iterative soft decoding and shared
copy combining (the older combined-mode ID remains supported). The legacy
**4-FSK · soft Viterbi** format remains receive-compatible, but is no longer
selectable for transmission. Hover over a mode for its
error correction and checksum details. Display names do not change saved mode
IDs. The new common copy-header format is versioned; historical native payloads remain readable.

**8-FSK · black & white · fast** thresholds artwork to two colors and sends a
32×32 raster at one bit per pixel with protected identity and whole-card checks.
It takes about 3 seconds for the card payload, plus framing. In the card editor,
**Make QR card…** under Card file creates a centered QR card, replacing the
current artwork (Undo can restore it); keep the QR inside the canvas. When a
received card is fully verified, **Read QR code** shows its decoded text. New
monochrome and QR features require the same Pixel QSO version at both stations.

To draw a card in Aseprite, create or open a card in the editor and choose
**Export PNG…**. Open that native-size indexed PNG in Aseprite, draw using its
palette, and export a flattened PNG. Back in Pixel QSO, open the same card and
choose **Import PNG…**, then save the card. The image must keep the exact canvas
dimensions, use only the exported palette colors, and be fully opaque. Import
replaces the artwork and flattens placed stamps; Undo restores them. The PNG
contains artwork only, so keep the card JSON for its identity and metadata. For
an animation, repeat the process for each card/frame separately.

Data2G reception is selected and decoded by the connected host; it does not
follow Pixel QSO's transmit-mode selector. The host sends checked application
frames to Pixel QSO, where they enter the shared card assembly path. Receive-all,
waterfall, and local audio-placement controls apply only to Experimental modems.

The receive panel shows **Receiving signal** and an animated activity bar as
soon as the Data2G host reports a busy channel. This identifies modem activity;
card identity and image coverage appear when checked application frames arrive.
The host currently delivers those frames after decoding a burst, so Pixel QSO
cannot preview pixels within an unfinished Data2G burst. Lost-frame notices
show that another copy is needed. The Reed–Solomon 8-FSK modes expose checked identity
headers and provisional pixels before the first image block finishes. Receive-all
publishes its first preview while other decoders continue searching. QPSK tries
the strongest copy before demodulating later copies, combining them if needed;
it releases pixels only after the card checksum passes.

The existing 8-FSK RS modes keep the version 3 on-air format for compatibility
with existing local-modem stations. **8-FSK · RS + soft Chase · 400 baud · v4 CRC32** is a
separate experimental mode and sends a new version 4 format. Version 4 protects
the canonical packed palette raster's CRC32 and content tag in its header, adds
explicit block position/count fields plus a content-tag binding in every block,
and accepts a complete image only after all checked blocks match that raster
identity. Version 3 remains decodable with
its original per-block CRC verification scope; it does not claim whole-image
checksum verification. Version 4 transmissions require a peer with v4 support.

## Data2G host

On a new install, Pixel QSO selects Data2G and guides you through entering your
station identity, personalizing a card, and connecting the host. The placeholder
call sign does not automatically connect. Once you have a valid station identity,
Pixel QSO starts the configured Data2G host when the app opens, using the
configured host audio and rigctld settings. To
change those settings after startup, disconnect the Data2G host in Station
settings, edit its settings, then connect again. To connect to a remote host,
disconnect the managed host, select **Remote Data2G host**, and enter its
address. On a fresh configuration, `PIXELQSO_DATA2G_HOST` selects a remote host
at startup; a saved connection source takes precedence. The defaults are
command port 8300 and KISS port 8100. Pixel QSO discovers the host's mode
catalog, opens the shared `PIXELQSO` broadcast group, and validates the catalog
against that group's `BCAST MODE` support before showing choices.

For Data2G modes, Data2G owns radio audio and PTT. Pixel QSO releases its local
audio receiver and CAT connection while the host is selected. Local 8-FSK
modes continue using Pixel QSO's configured audio and CAT path. Do not connect
Pixel QSO to a Data2G instance whose single-client command port is already
owned by its GUI; use the managed host or a separate host instance instead.
Configure the Data2G host's radio, audio devices, and rigctld endpoint in the
host settings. Its audio selectors list PortAudio devices and pass the selected
device index directly to the managed host; **System default** leaves selection
to PortAudio. A successful command/KISS connection confirms transport access;
it does not confirm that host audio or PTT is ready. If the managed host reports
a PTT-on or PTT-off failure, Pixel QSO stops automatic exchange and blocks
further Data2G transmission and CAT handoff. The fault remains set across app
restarts and host reconnects. After checking that the radio is unkeyed, confirm
the recovery prompt in Pixel QSO before resuming radio control.
The one-shot beacon action sends through Data2G at the frequency configured on
the host; Pixel QSO does not tune a Data2G radio. The local beacon frequency
control applies only to Experimental modems.

For experimental QRP/DX or beacon operation, select **Experimental modems** in
Station settings and choose **resilient_10** or **resilient_5** in the transfer
mode list. Both send checked 8-FSK card payloads near the carrier, at about
90 Hz and 45 Hz respectively. A 32×32 eight-color card takes about 146 seconds
at 10 baud or 289 seconds at 5 baud for one copy. The common identification
markers before and after each copy occupy about 900 Hz of audio by default.
For a transmission confined to the narrow payload tones, turn off **Include
ID markers** in Station settings → Advanced → Modem options. The box is on by
default and applies to all transmitting Experimental modes. Without markers,
select a compatible receive mode; receive-all cannot identify the mode from the
common header. Grouped FSK sends its underlying native burst
format when markers are off. Interlaced copies require markers and are disabled
while the box is off. Marker-free repeats do not have the protected copy
identity needed for copy combining, and animation/report sidecars that use
common markers are omitted. The separate CW ID setting still applies. Choose
a smaller canvas and one copy for shorter beacons; set the beacon interval
longer than the displayed airtime to leave a listening
gap. These modes are experimental and require a receiver with the matching
Pixel QSO mode; on-air weak-signal performance has not yet been measured.

ACKMODE confirms that a local frame finished transmitting; it does not confirm
that another station received the card. Group names and CRC masks are not
encryption or privacy. See [the host protocol notes](DATA2G-BROADCAST-NOTES.md)
for details on group and frame behavior.

Pixel QSO's internal adapter boundary records which component owns radio and
audio, what receive features are available, and what integrity evidence a
backend supplies. Data2G enters as checked application frames; experimental
local modems enter as decoded blocks or candidate pixels. Both feed the same
bounded card assembly service. Adding an experimental backend requires a known
Pixel QSO framing and integrity contract; arbitrary modem formats are not
automatically interoperable.

## On-air capture

Session recording is opt-in. Set `PIXELQSO_ON_AIR_CONFIG` to a JSON config
containing `session_id`, `station_id`, and `output_dir` to create local capture
files. Data2G receive events include the exact application frame in a `.bin`
sidecar alongside the event record, so assembly behavior can be replayed from
the same received frames. If a collector URL is configured, it receives the
event metadata and frame hash; raw frame sidecars stay in the local output
directory. Replay a capture with:

```sh
uv run python tools/replay_data2g_capture.py \
  path/to/session/station/events.jsonl
```

The command checks sidecar hashes, compares direct fragment assembly with the
shared assembly service, and compares replayed card references with the
references recorded by the app. A clean result requires a closed session with
the final `capture-summary.json` written after the recorder drains, with no
recorder drops or write errors; partial captures are reported as inconclusive.

## Build

The frozen app includes the managed Data2G host runtime and experimental CPU
modems, while excluding PyTorch and GPU packages. It uses `icon.png` for the
app window, `icon.ico` for the Windows executable, and `icon.icns` for the macOS
app bundle:

```sh
uv sync
uv run --with PyInstaller python -m PyInstaller --clean --noconfirm pixelqso.spec
```

The one build contains `icon.png` and all CPU modes. Build on each target
operating system; desktop CI builds one package for Linux, Windows, and macOS.
The managed Data2G host is bundled in each platform build. On Linux the output
is `dist/PixelQSO`; on Windows it is `dist/PixelQSO.exe`; on macOS it is
`dist/PixelQSO.app`.

Experimental [grouped FSK modes](docs/GROUPED-FSK.md) send one protected header for 1–20 LDPC payload copies, saving repeated framing airtime. The existing per-copy-framed modes remain available.

Compressed FSK modes are disabled for transmission in Beta 1 because field reliability is not sufficient. Their existing wire formats remain available to the receive decoder for compatibility; existing saved selections fall back to the supported resilient 8-FSK mode.

The [FSK receiver improvements](docs/FSK-RECEIVER.md) add distributed header acquisition, alternate timing retries and pilot-based frequency drift tracking while retaining the existing transmission formats and airtime.


Receive-all acquisition profiling and measured decoder latency: [profiling report](docs/RECEIVE-ALL-PROFILING.md).

On-air receive diagnosis and resume notes: [2026-10-12 HF findings](docs/HF-RX-FINDINGS-2026-10-12.md).

## MCP server

Install the optional MCP dependency with `uv sync --extra mcp` (or
`pip install '.[mcp]'`), then run
`pixel-qso-mcp` (stdio transport). Configure your MCP client to launch that
command from the PixelQSO environment. The server can list and read project and
application data files, inspect personal/sent/starter cards, return a rendered
PNG card image, and create cards from row-major pixels or canvas drawing
commands. Set `PIXELQSO_DATA` when the application uses a non-default data
directory. Created cards are written to `cards/` in that directory.

### Aseprite extension

The [Pixel QSO Card Tools extension](extensions/pixelqso-aseprite/pixelqso-card-tools.aseprite-extension) creates compatible Aseprite canvases and exports single cards or linked two-frame animations directly to JSON. See the [extension instructions](extensions/pixelqso-aseprite/README.md) for installation and use.
