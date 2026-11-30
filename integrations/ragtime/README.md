# PixelQSO for Ragtime (plugin API 1)

This plugin carries PixelQSO's existing image-card frames through Ragtime's native App record number 2. It is a transport bridge, **not an additional modem**. Ragtime alone owns data2g-host, sound, PTT, RF, channel access and plugin airtime limits. PixelQSO retains its normal card editor, artwork, partial previews, animation links, gallery and QSO workflows.

The bridge exposes an intentionally limited local Data2G command/KISS interface that unmodified PixelQSO can connect to, and carries the resulting bytes as Ragtime App records.

## Install directly from `plugin.json` (source checkout)

For Ragtime builds that accept a selected `plugin.json` file, clone or download
this PixelQSO repository and use **Settings → Plugins → Install plugin…** to
select **`integrations/ragtime/plugin.json`**. Ragtime copies the complete
plugin directory to its data folder; this source tree now carries the
`ragtime_plugin` Python SDK 1.2.0 and its original MIT license **inside**
`integrations/ragtime/`, so no Ragtime checkout or manual Python package
installation is needed. Enable PixelQSO in the Plugins list after installation.
Python 3.8+ must be available as `python3` on PATH; installing the optional
full PixelQSO editor is separate.

**Compatibility note:** Ragtime `main` at commit `7e2ed21` has an installer
file-picker bug: the GUI passes the selected filename to a helper that expects
a directory, so a raw `plugin.json` can be rejected before PixelQSO is copied.
This is an upstream Ragtime issue, not a plugin API requirement. A minimal
[upstream fix has been proposed as Ragtime PR #227](https://github.com/baitisj/ragtime/pull/227).
Until that fix is available in your Ragtime build, use the existing **ZIP
installation** (below) or the source `install.py` command (further below).
On Windows, the Windows ZIP is also the recommended method because it specifies the `py -3`
launcher instead of requiring `python3` on PATH.

## Install from a downloadable ZIP

Download the Ragtime plugin from the
[PixelQSO Ragtime plugin v0.2.0 release](https://github.com/tcarwash/pixelqso/releases/tag/ragtime-plugin-v0.2.0):

- **Linux/macOS:** `pixelqso-ragtime-0.2.0.zip` (Python command `python3`)
- **Windows:** `pixelqso-ragtime-0.2.0-windows.zip` (Python Launcher command `py -3`)

Open **Ragtime → Settings → Plugins → Install plugin…**, select the downloaded
ZIP, then enable **PixelQSO**. This uses the same installable ZIP contract as
[Radio Arcade for Ragtime](https://github.com/tcarwash/radio_arcade/releases/tag/ragtime-plugin-v0.2.0):
exactly one plugin-ID root folder, App/API manifest, native-tab Python code,
compatible Ragtime SDK, upstream SDK license and platform-specific launcher.
No checkout, pip installation or Qt library is needed to **receive and preview
artwork in the Ragtime tab**. Python 3.8 or newer must be installed and
available as `python3` or `py -3` from Ragtime's environment.

Both installation methods copy the complete Ragtime Python SDK alongside
the plugin. The source manifest carries the SDK directly; ZIPs explicitly
bundle Ragtime's SDK from the checkout supplied to the release builder.

The ZIP deliberately **does not include the full PixelQSO desktop editor**.
To compose/send cards, separately install or run [PixelQSO](https://github.com/tcarwash/pixelqso)
with Python 3.11+ and its desktop dependencies. The native tab's **Open PixelQSO
editor** command launches `pixel-qso` from PATH. Set `PIXELQSO_RAGTIME_APP`
in Ragtime's environment if the editor is elsewhere. The plugin automatically
configures the launched editor's local command/KISS port, callsign, manual-send
operator activity and unexpected-disconnect reconnect. Existing manual editor
sessions can connect to the plugin's loopback Data2G endpoint instead.

Installing a newer ZIP through Ragtime updates the plugin program without
deleting saved per-plugin data. If a previous install is running, restart it
from Ragtime's plugin settings. The addon itself never controls sound, modem,
PTT, radio or RF: Ragtime retains that authority.

## Install from a working tree (development)

From the **PixelQSO** repository, install the same App 2 native-tab plugin
against a Ragtime checkout with the Python SDK:

```sh
python3 integrations/ragtime/install.py --ragtime ../ragtime
```

To build reproducible release ZIPs (no machine-specific interpreter path):

```sh
python3 scripts/build_ragtime_plugin.py --ragtime ../ragtime
python3 scripts/build_ragtime_plugin.py --ragtime ../ragtime --platform windows
```

The result is under `dist/`. Use `--to /path/to/plugin/folder` or
`--config /path/to/ragtime.ini` with the development installer as needed.
For the two-station fake-air test use the separate Ragtime integration
worktree's `scripts/pixelqso-two-station-mock.py`.

The adapter listens only on loopback **127.0.0.1:18300** (command) and
**127.0.0.1:18100** (KISS); both applications must run on the same machine.
Alternatively start PixelQSO yourself with the Data2G backend, remote host
127.0.0.1, these ports, and **Ragtime's same callsign**. Set
`PIXELQSO_RAGTIME_OPERATOR_ACTIVITY=1` for manual-send integration in current
PixelQSO; older editors may require pressing **I'm here — allow manual send**
in the Ragtime tab before sending. Automatic cardcasting never counts as
operator activity.

The plugin opens its **PixelQSO** native tab using Ragtime's documented
`tab.open` API with `focus=false` when it starts, so the tab is accessible
without selecting a station or changing Ragtime itself. The **PixelQSO →
PixelQSO gallery in Ragtime** station context menu still focuses it.
**Open PixelQSO editor** starts or raises the optional standalone editor.
Enabling or restarting the plugin automatically launches the editor when it
is installed and not already running; process creation tokens prevent
launching a second editor over an active command/KISS connection. Set
`PIXELQSO_RAGTIME_AUTOSTART=0` in Ragtime's environment to opt out.
This v0.3.0 source is newer than the existing downloadable v0.2.0 release
ZIPs; build an updated ZIP from source until a new release is published.

## Native Ragtime tab (main)

PixelQSO now provides a **native Ragtime tab** using Ragtime's plugin UI API. It lists received and outgoing cards, paints real **PQI2 artwork previews** as fragments arrive, distinguishes partial/checkerboard pixels from verified images, and shows each card's originating station, ID and completion status. The tab also displays the bridge connection, logical mode and transfer activity. Controls open the full external editor, invite a callsign to exchange artwork or request a Ragtime ragchew; Ragtime keeps its own normal confirmation and airtime limits.

The tab uses PixelQSO's existing portable, standard-library PQI2 transfer/reassembly decoder (copied into `pixelqso_transfer.py`), and encodes the raster into a small PNG for Ragtime's native canvas. No Qt dependency is introduced into the plugin. The companion tab is **a viewer/status surface, not a second editor**: animations, the detailed gallery, composition and PixelQSO-specific metadata stay in PixelQSO's separate GUI. A Ragtime version predating tabs can still use the transport bridge and open the external editor.

## Routing and behavior

Two logical modes appear in PixelQSO's Data2G modem catalog:

* **ragtime_broadcast:** ordinary Ragtime App 2 broadcast packets to stations that can receive PixelQSO.
* **ragtime_session:** Ragtime's current ragchew stream, only if a session is open and the partner has advertised App 2. Establish the ragchew using Ragtime.

These mode entries are **compatibility capacity hints, not actual physical modulation or bandwidth measurements**. PixelQSO does its usual PQI2 raster fragmentation. A broadcast fragment is limited to 198 bytes, leaving room even at Ragtime's minimum 225-byte App capacity for the notice on the first fragment. Session fragments are capped at PixelQSO's preferred 256 bytes. Artwork content, identity, checked-fragment integrity, metadata and animation messages stay intact.

The **Invite to exchange artwork** menu uses a human-readable Ragtime notice and requests auto-start of a receiving plugin. **Ask for a ragchew** displays Ragtime's usual operator call prompt, not a forced session.

## Delivery, limits and safety

* PixelQSO's KISS ACKMODE is sent only after Ragtime reports the App record **transmitted**, never merely queued or accepted. Broadcast transmission is **not** evidence of remote receipt; PixelQSO's whole-card CRC is still the received-artwork check.
* The bridge keeps one frame outstanding and honors Ragtime's channel, airtime and away holds; BUSY status refreshes PixelQSO's local-ACK timer while waiting. On a terminal rejection, the KISS connection closes without inventing an ACK. Reconnect and retry if necessary.
* An **explicit manual** PixelQSO Send action now notifies Ragtime of recent operator activity through a loopback `PIXELQSO OPERATOR ACTIVE` command. Automatic PixelQSO cardcasts do **not** call operator.active. Ragtime's 10-minute operator-away rule and no-autonomous-TX policy remain authoritative. The native gallery also offers an explicit **I'm here — allow manual send** button.
* Ragtime broadcast is best-effort. PixelQSO repeats and checked partial assembly still apply; seals/repair are deliberately **off** for large artwork streams due to overhead. The session stream is more reliable when available.
* The adapter does not expose a radio, PTT, modem, audio devices, transmit power, or DSP. Card content and Ragtime App payloads are public on-air data, not encrypted or private.
* The loopback command/KISS endpoint has no local-user authentication. Do not expose it to untrusted machines; it binds to 127.0.0.1 only.

## Configuration

Optional environment variables in the Ragtime process:

| Variable | Default | Use |
| --- | --- | --- |
| PIXELQSO_RAGTIME_COMMAND_PORT | 18300 | Local command TCP listener |
| PIXELQSO_RAGTIME_KISS_PORT | 18100 | Local KISS TCP listener |
| PIXELQSO_RAGTIME_APP | pixel-qso | Command used by Open PixelQSO |

Ports must differ and must be free before enabling the plugin.

## Test

The repository's `tests/test_ragtime_plugin_delivery.py` checks both ZIP
manifests, included modules, SDK license, reproducibility, and clean installed
startup. Use the exact same controls and test scripts as Radio Arcade:

```sh
python3 -m unittest discover -s tests -p 'test_ragtime_plugin_delivery.py' -v
```

The transport integration and two-station off-air regression live in the
Ragtime integration branch `integration/pixelqso-plugin-20261130`. That bench
runs two real Ragtime and PixelQSO processes through `ragtime_fake_air`, and
on 2026-11-30 **both A → B and B → A delivered CRC-verified whole cards**.
It is a simulated link; it does **not** demonstrate real RF or PTT.

The plugin source is maintained under **PixelQSO** `integrations/ragtime/`,
the same ownership and release model as Radio Arcade's `integrations/ragtime/`.
Ragtime's standalone integration worktree is the development/compatibility
bench, not a second release source. The portable decoder at
`integrations/ragtime/pixelqso_transfer.py` must match
`pixelqso/transfer.py`; the ZIP builder enforces this.

## Remaining gaps

Ragtime's native tabs can display incoming artwork, verified raster progress and plugin controls, but **cannot embed PixelQSO's Qt editor** as a child widget. Full image creation, animations, PixelQSO-specific metadata, and the advanced gallery stay in the separate PixelQSO window; sidecar animation/feedback messages continue to pass through the bridge but are not rendered by the Ragtime tab. Accurate actual-RF airtime figures and PixelQSO's experimental audio modems are not available through the plugin API. End-to-end RF has not been tested.
