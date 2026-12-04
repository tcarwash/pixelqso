# PixelQSO for Ragtime (plugin API 1, tabs + chat cards on current main)

This plugin carries PixelQSO's existing image-card frames through Ragtime's native App record number 2. It is a transport bridge, **not an additional modem**. Ragtime alone owns data2g-host, sound, PTT, RF, channel access and plugin airtime limits. PixelQSO retains its normal card editor, artwork, partial previews, animation links, gallery and QSO workflows.

The bridge exposes an intentionally limited local Data2G command/KISS interface that unmodified PixelQSO can connect to, and carries the resulting bytes as Ragtime App records.

## Install

Requires Ragtime **main** with plugin API 1 and native tabs (Python SDK 1.2+).

**Released plugin v0.3.4:** Lightweight Python 3.8+ Ragtime integration with
an optional separately installed desktop editor.

**Unified installer in development:** One platform-specific Ragtime ZIP
contains both the native PixelQSO integration and the complete matching
frozen desktop editor. Its plugin process uses the *same executable* in
headless JSON-RPC mode, so no separate Python runtime or standalone
PixelQSO installation is required. The full editor opens on demand.
The unified installer has **not yet replaced the public v0.3.4 release**.

Install the appropriate ZIP from Ragtime Settings > Plugins > Install plugin…
or use the source installer from a Ragtime checkout:

    python3 plugins/python/install.py plugins/python/pixelqso

Enable PixelQSO under Ragtime Settings > Plugins. The adapter listens only on loopback **127.0.0.1:18300** (command) and **127.0.0.1:18100** (KISS). Run Ragtime and PixelQSO on the same computer.

The plugin opens its native **PixelQSO** tab in Ragtime without stealing focus. The separate PixelQSO editor launches **only when the operator chooses Open editor** (or explicitly enables legacy autostart). When launched, it connects to the bridge on 127.0.0.1, command 18300 / KISS 18100, using Ragtime's callsign. The plugin does not assume the literal command `pixel-qso` is on PATH: it discovers `pixel-qso` and `pixelqso` executables on PATH, in user-local directories, uv/pipx tool installs, and source virtual environments near the plugin.

### Self-contained plugin builds (implementation in progress)

The new **full Ragtime plugin** uses the exact standalone PyInstaller
executable from the same platform build and stores it under
`pixelqso/editor/PixelQSO[.exe]`, with SHA-256 metadata in
`pixelqso/bundled-editor.json`. The lightweight plugin remains supported for
developers and for existing released plugin ZIPs; it can still locate an
externally installed PixelQSO.

A self-contained plugin starts its native Ragtime tab without launching the
editor. **Open editor** verifies its checksum, stages it outside Ragtime's
replaceable plugin directory at a version-and-hash-qualified path, restores
execute permission on Linux, then launches it with Ragtime's existing bridge
environment. A newer package will not overwrite a running older editor.
`PIXELQSO_RAGTIME_APP` remains an explicit developer override; old saved
external-editor paths do not override a valid bundle.

The build tool can produce a Linux x86-64 bundle from a matching PyInstaller
executable:

```sh
python3 scripts/build_ragtime_plugin.py \
  --ragtime ../ragtime --platform unix --architecture x86_64 \
  --bundled-editor dist/PixelQSO \
  --output dist/pixelqso-ragtime-linux-x86_64.zip
```

Windows uses `--platform windows` and `dist/PixelQSO.exe`. The script enforces
Ragtime's **200 MiB unpacked size limit** and rejects invalid binary signatures
and mismatched platform metadata. It automatically uses the standalone
application version from `pyproject.toml` for the bundled plugin runtime and
manifest. Build this with Python 3.11+.

**Status:** This is a development/CI workflow, not yet a public integrated
installer release. macOS bundle staging and frozen-plugin CI now pass on
an Apple Silicon runner; public distribution still needs Developer ID
signing/notarization and first-user GUI installation verification.
Existing releases through v0.3.4 remain lightweight plugin ZIPs.

**Integrated plugin startup:** The matching frozen PixelQSO executable also
speaks Ragtime's JSON-RPC protocol when launched with
`--ragtime-plugin`. The Linux plugin uses `sh run-ragtime-plugin.sh`,
which verifies SHA-256 and restores its executable bit before starting
that headless mode. The Windows plugin uses
`editor/PixelQSO.exe --ragtime-plugin` and the executable restores its
inherited stdin/stdout pipes without opening a console. This eliminates
a separate Python interpreter requirement for bundled plugin users.
Source/lightweight plugins continue to require Python 3.8+.

Linux has passed an actual frozen executable hello/shutdown test and an
extracted-Ragtime-ZIP test without starting Qt. Windows frozen-plugin CI has passed. macOS now builds a second,
self-contained plugin ZIP using the exact standalone .app (preserving
its metadata via ditto). Native macOS plugin installation and code
signing/notarization are still release gates.

### Installing or locating the editor with the older lightweight plugin

For a new machine, install the full PixelQSO application separately with its platform prerequisites (see the root README). For example, with uv installed:

```sh
uv tool install git+https://github.com/tcarwash/pixelqso.git
```

This creates the `pixel-qso` and `pixelqso` commands. If installed with `uv sync` in an existing source checkout, the launcher normally lives at `/path/to/pixelqso/.venv/bin/pixel-qso` (Windows: `C:/path/to/pixelqso/.venv/Scripts/pixel-qso.exe`).

If automatic discovery cannot find the standalone editor, open Ragtime's **PixelQSO** tab and choose **More > Configure editor…**. Enter the **full executable path**, quoting paths with spaces. The launch preference is saved outside the plugin directory in the user's config directory, so reinstalling or updating the ZIP does not lose it. The **Open editor** action opens the same setup dialog if no application is detected. This setting does **not** install packages or run a shell; it validates the executable before accepting it. Clearing the field returns to automatic discovery.

Advanced users may set `PIXELQSO_RAGTIME_APP` in Ragtime's environment to an executable and optional arguments; it overrides the saved preference. Set `PIXELQSO_RAGTIME_AUTOSTART=0` to disable launching the editor when the plugin starts. The editor may also be started manually. A connected editor is reused rather than replaced; restarting the Ragtime plugin does **not** kill it.

When no editor exists, the plugin logs an **optional editor unavailable** message, provides in-app setup instructions, and keeps Ragtime's native card workflow active. Missing the standalone executable does not fail the Ragtime plugin.

Alternatively start PixelQSO yourself: use the Data2G backend, remote Data2G host, 127.0.0.1, command port 18300, KISS port 18100, and the **same callsign as Ragtime**. Set `PIXELQSO_RAGTIME_OPERATOR_ACTIVITY=1` in PixelQSO's environment when using a version with the bridge's manual-send integration. Older builds still connect, but to authorize a send, first open the native PixelQSO tab and click **I'm here — allow manual send**. A manual PixelQSO Send card click in the updated integration sends an operator-activity notification before its first frame. Automatic cardcasting does *not* impersonate the operator.

## Compact artwork over Ragtime (v0.3.5)

Current PixelQSO Ragtime plugins use the **PQS2** compact transport for
public App 2 card traffic. This is an on-air transport envelope: it does
**not** replace PixelQSO's regular PQI2 file format or the local KISS API.
The receiver immediately restores the original PQI2 fragment before the
PixelQSO native gallery, contact/QSO library, persistent checked-fragment
history, and optional external editor process.

PQS2 removes the repeated callsign when it matches Ragtime's attributed
source, stores variable-length rather than zero-padded grid metadata, and
applies **independent zlib compression per raster fragment** where useful.
Every fragment repeats the full-card dimensions, metadata, CRC32 and
BLAKE2s-8 content ID. Fragments can arrive in any order, be missing, or be
combined across repeated transmissions and plugin restarts. A partial
image stays partial rather than being optimistically labeled verified.
Malformed fragments cannot bypass the existing PixelQSO integrity checks.

The native sender sizes fragments using Ragtime's reported throughput:
on fast modes, a 32×32 card previously sent as three 190/190/163-byte
PQI2 fragments can now fit in one compact App record; on very slow FSK
the sender deliberately chooses smaller fragments that fit below the
host's airtime allowance. The full editor's loopback bridge also splits
oversized PQI2 frames into independently checked short on-air pieces,
**not** acknowledging the editor's original KISS frame until every
piece has been reported transmitted by Ragtime. Automatic cardcasting
never manufactures operator activity.

Ragtime, **not PixelQSO**, enforces the current rolling 60 seconds of
estimated Data2G airtime per 10 minutes. The plugin does not raise this
limit. At exceptionally low bitrates where even a minimal independently
decodable fragment cannot fit under the budget, PixelQSO reports that
constraint before sending rather than queueing an unschedulable packet. Its budget-sized packets are conservative estimates based on
the active modem's reported bytes/second, with room for additional
Ragtime framing; the host still determines acceptance and transmission.
The PixelQSO tab shows actual airtime-budget waits, channel waits,
radio holds and local TX-complete states. Sending a large card on very
slow FSK may still take multiple 10-minute airtime windows.

### Older stations and compatibility

**Older Ragtime PixelQSO plugins cannot decode PQS2.** Both versions of
the *new* plugin can receive legacy plain PQI2 packets. To send to an
older plugin, enable **Legacy artwork packets · older PixelQSO plugins**
in the native PixelQSO tab before sending. This setting is persisted
outside the installed ZIP (under the PixelQSO data/config directory),
and it applies to the standalone editor bridge as well as native sends.
The legacy format is unchanged, but may be impractically large for
slow-FSK Ragtime airtime budgets. No duplicate legacy+compact broadcasts
are emitted automatically. Private Ragtime sessions remain legacy PQI2.

When Ragtime's separate Hello-optimization change is installed, short
plugin bursts may additionally avoid an unnecessary due Hello codeword.
PixelQSO does not depend on that upstream change to decode or send PQS2.

For byte counts, fake-radio qualification and design details, see
`docs/PIXELQSO-RAGTIME-SLOW-FSK.md`.

## Native Ragtime tab (current main)

PixelQSO provides a **native Ragtime tab** through the published plugin UI API. A user can select a saved card, see a large preview, and press **Send card...** to send it from Ragtime (the standalone editor is *not* required for that step). Saved artwork comes from the PixelQSO data directory's `cards` and `sent-cards` folders, with several bundled starter cards for a fresh install. Only static images using PixelQSO's standard palettes are offered in the simple picker; animations and editing stay in the full PixelQSO application.

Choose **PixelQSO > Send a PixelQSO card** from a Ragtime station context menu to prefill the destination callsign. In an incoming image's **chat card**, choose **View in gallery** to inspect the card or **Reply with card** to open the thumbnail picker with the sender already selected as the recipient. Choose artwork visually, then press **Send to CALL...** for an explicit confirmation before transmitting. **Cancel reply** clears the recipient without sending. This stays entirely inside Ragtime. These actions use Ragtime's existing plugin APIs, including `chat.card` from upstream PR #231. The chat card updates in place as checked fragments arrive; only a whole-image checksum/content match is labeled **Verified image**.

**View in gallery** keeps the received card visible until you select something
else. It remembers the outgoing card separately, so late list-selection events
and refreshes cannot snap the preview back to an outgoing starter card. When
viewing received artwork, choose **Choose outgoing** or click a different outgoing
thumbnail to return to preparing a send; the received card stays in Recent
artwork. The action labels and styling remain Ragtime's native controls.

### PixelQSO Contacts / QSO library integration

Every identifiable received Ragtime PixelQSO card is automatically preserved in
the **same QSO library used by the standalone PixelQSO application**:
`~/.local/share/PixelQSO/qso-log/` (or `PIXELQSO_DATA_DIR/qso-log/` if
the data directory is explicitly overridden). PixelQSO's **Contacts** page
shows these as **Recent cards**, grouped under **Stations heard**, and as
received-only entries under **Activity sessions**. This does **not** claim a
completed two-way QSO or automatically copy someone else's artwork into
**My Cards**, which is your outgoing artwork library.

PixelQSO's regular archive policy is retained: whole-raster verified images
are saved, while identifiable unverified partials are saved once at least
**25%** of pixels are received. As checked copies accumulate, the same QSO
entry improves from provisional to verified; duplicate fragments never add
duplicate entries, and different content IDs remain separate. QSO records are
written atomically so the editor can safely read them even while Ragtime is
receiving. Version 0.3.4 also imports cached incomplete receptions already
saved by the v0.3.3 Ragtime plugin, without generating old chat cards again.

The standalone editor is not required for any of this. When the editor is
already open, navigate to **Contacts** to reread newly saved records, or
press **Refresh** if you're already viewing Contacts. There is no radio
transmission, extra ACK, or editor startup associated with archiving.

### Copy combining across retransmissions and plugin restarts

Ragtime passes independently checked PixelQSO PQI2 App fragments into the
receiver. Repeated transmissions of **the same immutable artwork** accumulate
complementary checked byte ranges: for example, one 36% copy plus a disjoint
36% copy becomes 72%, and a complete image is promoted only after both
whole-raster CRC32 and the content digest validate. Receive and transmit previews use separate bounded assembly caches, so a
busy series of outgoing cards cannot evict an incomplete received image.
Receiver state is also saved outside the plugin ZIP for **14 days**, bounded to 24 recent images and
512 KiB, so a Ragtime/plugin restart no longer discards partial reception.
The cache is isolated per local station callsign, uses a private file, and
replays checked frames through the normal protocol decoder. It does not make
a damaged/unverified RF frame into a valid fragment.

By default the cache is under the user's data directory at
`pixelqso/ragtime/receive-cache-CALL.json`. Set
`PIXELQSO_RAGTIME_RX_CACHE=/some/path/receive.json` to choose a specific file,
or `PIXELQSO_RAGTIME_RX_CACHE=off` to disable disk persistence (in-memory
combining continues). The first 0.3.3 run cannot recover partial receptions
from older versions, which did not save them; **later retransmissions** can
then be combined. Historical cards are restored to the gallery without
reposting stale chat cards. Ragtime itself does not preserve the chat-card
update history across a plugin restart, so an old partial chat row may remain;
the *new* chat row will show the combined coverage.

Copies with the same sender and visible card number but **different content
digests or incompatible raster metadata are deliberately kept separate**;
the plugin reports why rather than risking a corrupt combined image. If a
second transmission still shows the old coverage, look for
`different content ID or grid` or `restored ... cached image(s)` in the plugin
log to distinguish changed artwork from a lost prior receiver process.

The gallery lists received and outgoing cards, shows partially verified imagery as fragments arrive, and retains bridge connection and transfer status. A clickable, paged row of saved-card thumbnails sits below the large artwork preview. The native tab draws enlarged artwork as solid **integer-aligned pixel rectangles** directly from PixelQSO palette indices, never by bilinear bitmap enlargement; chat cards use the same pixel-based drawing approach. An operator may queue **up to eight cards** in the native tab without waiting for the receiving station to acknowledge anything. The sender still submits **one App fragment at a time** and waits for Ragtime's **local transmitted** state before dispatching the next, to preserve card ordering and honor airtime/channel holds. This is not a recipient ACK. If Ragtime rejects a fragment, the current card stops and unsent queued cards are canceled with a visible reason. Successful local transmission does **not** imply reception by the destination; Ragtime's channel, operator-presence and airtime controls still apply.

The tab uses the portable standard-library PQI2 decoder (in `pixelqso_transfer.py`) and emits PNG previews for Ragtime's canvas. It introduces no Qt dependency to the plugin. Full composition, animations, detailed artwork metadata and the advanced PixelQSO gallery remain in PixelQSO. Older Ragtime versions without chat-card or native-tab support retain the transport bridge and can open the external editor.

## Routing and behavior

Two logical modes appear in PixelQSO's Data2G modem catalog:

* **ragtime_broadcast:** ordinary Ragtime App 2 broadcast packets to stations that can receive PixelQSO.
* **ragtime_session:** Ragtime's current ragchew stream, only if a session is open and the partner has advertised App 2. Establish the ragchew using Ragtime.

These mode entries are **compatibility capacity hints, not actual physical modulation or bandwidth measurements**. PixelQSO does its usual PQI2 raster fragmentation. A broadcast fragment is limited to 198 bytes, leaving room even at Ragtime's minimum 225-byte App capacity for the notice on the first fragment. Session fragments are capped at PixelQSO's preferred 256 bytes. Artwork content, identity, checked-fragment integrity, metadata and animation messages stay intact.

The **Invite to exchange artwork** menu uses a human-readable Ragtime notice and requests auto-start of a receiving plugin. **Ask for a ragchew** displays Ragtime's usual operator call prompt, not a forced session.

## Delivery, limits and safety

* PixelQSO's KISS ACKMODE is sent only after Ragtime reports the App record **transmitted**, never merely queued or accepted. Broadcast transmission is **not** evidence of remote receipt; PixelQSO's whole-card CRC is still the received-artwork check.
* The bridge keeps one frame outstanding and honors Ragtime's channel, airtime and away holds; BUSY status refreshes PixelQSO's local-ACK timer while waiting. On a terminal rejection, the KISS connection closes without inventing an ACK. Reconnect and retry if necessary.
* An **explicit manual** PixelQSO Send action now notifies Ragtime of recent operator activity through a loopback `PIXELQSO OPERATOR ACTIVE` command. Automatic PixelQSO cardcasts do **not** call operator.active. Ragtime's 10-minute operator-away rule and no-autonomous-TX policy remain authoritative. The native sender's **Send card...** action marks operator presence explicitly, as does the optional **More > Mark operator present** action.
* Ragtime broadcast is best-effort. PixelQSO repeats and checked partial assembly still apply; seals/repair are deliberately **off** for large artwork streams due to overhead. The session stream is more reliable when available.
* The adapter does not expose a radio, PTT, modem, audio devices, transmit power, or DSP. Card content and Ragtime App payloads are public on-air data, not encrypted or private.
* The loopback command/KISS endpoint has no local-user authentication. Do not expose it to untrusted machines; it binds to 127.0.0.1 only.

## Configuration

Optional environment variables in the Ragtime process:

| Variable | Default | Use |
| --- | --- | --- |
| PIXELQSO_RAGTIME_COMMAND_PORT | 18300 | Local command TCP listener |
| PIXELQSO_RAGTIME_KISS_PORT | 18100 | Local KISS TCP listener |
| PIXELQSO_RAGTIME_APP | automatic discovery | Optional command override (wins over saved setup) |
| PIXELQSO_RAGTIME_AUTOSTART | 0 | Set to 1 to opt in to launching the editor at plugin startup |
| PIXELQSO_RAGTIME_EDITOR_CONFIG | user config directory | Override the path used for saved editor setup |

Ports must differ and must be free before enabling the plugin.

## Test

Run from the Ragtime worktree:

    python3 -m unittest discover -s plugins/python/tests -v

The Python tests check KISS stream framing, the socket handshake, callsign enforcement, outgoing state gating, incoming bytes, rejections, and menu actions. Verification against PixelQSO's actual Data2GSession client has passed locally. **No live radio or dummy-load transmit has been performed**.



## Two-station / four-window mock bench

On the development desktop the included harness starts **two real Ragtime
windows and two real PixelQSO windows**, connected through Ragtime's existing
**ragtime_fake_air** simulator. It does not start a real data2g-host, rigctld,
a sound device, PTT or any RF output. It uses a **main-compatible**
Ragtime binary and this plugin directory directly (via --plugin).

Prepare a GUI environment once if PixelQSO is not installed already:

    uv venv --python 3.13 /storage5/dev/.pixelqso-ragtime-mock-runtime/venv
    uv pip install --python /storage5/dev/.pixelqso-ragtime-mock-runtime/venv/bin/python \
       PySide6 numpy pillow scipy qrcode zxing-cpp

Start the interactive desktop mock (automatically uses local X display :0
with your session Xauthority when DISPLAY is absent):

    python3 scripts/pixelqso-two-station-mock.py start

Or run isolated in a virtual Xvfb display for CI/no visible windows:

    python3 scripts/pixelqso-two-station-mock.py start --headless

Inspect / stop:

    python3 scripts/pixelqso-two-station-mock.py status
    python3 scripts/pixelqso-two-station-mock.py stop

The test launcher runs **unmodified upstream Ragtime and `ragtime_fake_air`**.
For isolated test ports on Linux, it compiles a tiny, mock-only
`LD_PRELOAD` bind shim from `scripts/pixelqso-fake-air-port-offset.c` and
injects that shim into **only the fake-air process**. Neither Ragtime nor
PixelQSO nor any live Data2G service loads the shim. No patches to
Ragtime's GUI, core, SDK, or fake-air source are required.

The two simulated identities are **N0PXA** and **N0PXB**. Ragtime A
ordinarily uses fake KISS/command ports **8100/8300**, Ragtime B
**8110/8310**, but the launcher **automatically chooses a free
fake-air port range** if those ports are busy (e.g. a real Data2G GUI is
running). Set `--air-offset 1200` to pin the two hosts to 9300/9500
and 9310/9510. The PixelQSO plugin bridges independently use
**18100/18300** and **18200/18400**; those ports remain exclusive.
Ragtime configs, PixelQSO settings/cards and per-process logs are separate
under /storage5/dev/.pixelqso-ragtime-mock-runtime. Repeated starts keep
those files; stop only terminates processes launched by the harness.

After the four windows connect, pick **ragtime_broadcast** as the Data2G
mode in PixelQSO A, send a card, and look for the verified artwork in
PixelQSO B. Repeat B → A. The mock-only Ragtime station config defaults
to the fake host's `w48-16qam-r1/2` gear to prevent the simulated fast-air
bursts from consuming Ragtime's normal **60-second / 10-minute estimated
airtime budget** before a multiframe card completes. Real station settings
and Ragtime's production airtime safeguards remain unchanged. For ragchew testing, first connect the simulated
Ragtimes in a session, then select **ragtime_session** in the PixelQSO sender.
These synthetic modes describe application capacity, not RF gear.

The launcher now uses **the plugin's normal editor startup** instead of launching PixelQSO itself. On Restart, Ragtime leaves the editor running and its auto-reconnect logic reconnects to the restarted bridge. The harness tracks the PID of each plugin-managed editor for status and reliable cleanup. The companion control API remains disabled unless explicitly passed `--control-api` for automated, localhost-only fake-air tests.\n\nThe harness performs preflight port checks and **refuses to start** if
another service occupies any mock host or plugin port; it will not replace
an active radio process. Override the paths with RAGTIME_MOCK_BIN,
RAGTIME_FAKE_AIR, PIXELQSO_MOCK_SOURCE, PIXELQSO_MOCK_PYTHON or
PIXELQSO_RAGTIME_MOCK_DIR as needed. The visible windows are tiled into
two station rows when a window manager and wmctrl are available.

A **headless full two-station end-to-end test** drove PixelQSO's manual
transmit through Ragtime App 2 and the fake-air channel **in both directions**.
Station B verified the three-fragment N0PXA card and station A verified the
N0PXB card; both receivers reported whole-raster CRC and content tag valid.
The test-only companion HTTP API was enabled solely through `--control-api`
on loopback ports 18765 and 18766, and is **off by default**; it must never
be exposed to a public network. This tests fake-air, **not real RF**.

## Remaining gaps

Ragtime's native tabs can preview and send saved static artwork, but **cannot embed PixelQSO's Qt editor** as a child widget. Full image creation, animations, PixelQSO-specific metadata, and the advanced gallery stay in the separate PixelQSO window; sidecar animation/feedback messages continue to pass through the bridge but are not rendered by the Ragtime tab. Accurate actual-RF airtime figures and PixelQSO's experimental audio modems are not available through the plugin API. End-to-end RF has not been tested.
