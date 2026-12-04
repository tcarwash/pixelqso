# Unified standalone and Ragtime distribution

**Status (2026-12-01):** Implementation in progress on
`feature/unified-install`. Linux x86-64, Windows x86-64, and macOS ARM64
standalone applications and matching Ragtime plugin ZIPs are built from
the same platform-specific executable. Native headless-plugin handshakes
passed on all three GitHub-hosted runners. Linux additionally passes a
real Xvfb editor-opening smoke test with the Qt/XCB dependencies bundled.
macOS signing/notarization and full first-user Ragtime GUI installer
click-through remain release gates. Do not publish an integrated release
until those gates pass.

## Goal

Maintain one application source and one desktop build **per OS/architecture**, publishing that same executable in two products:

- **Standalone PixelQSO:** Independent of Ragtime, keeps its full native modem and editing workflow.
- **PixelQSO Ragtime plugin:** One Ragtime plugin ZIP contains the native integration, Python SDK, and matching bundled desktop editor. No additional application install, virtualenv, pipx, uv, or PATH setup.

Radio Arcade can reuse this exact architecture: its full desktop game/application remains standalone, and its Ragtime plugin becomes a second distribution of the same built application.

## User workflow

A Ragtime user installs a platform-specific ZIP in Ragtime's plugin manager. The native tab handles cards without launching the editor. **Open editor** stages the bundled executable into the per-user managed editor area, restores executable permissions, verifies SHA-256, and launches it with Ragtime's local bridge environment. Upgrading the plugin does not delete artwork, Contacts or existing running editor processes.

A standalone user installs PixelQSO normally, without Ragtime.

The plugin prefers its bundled editor, even if a separate copy is installed. `PIXELQSO_RAGTIME_APP` remains an explicit developer override. Lightweight/developer plugin builds may still discover an external installation; public integrated releases must not require one.

## Files and versioning

- `scripts/build_ragtime_plugin.py --bundled-editor <PyInstaller output> --platform unix|windows --architecture x86_64|arm64`
- `pixelqso/bundled-editor.json`: bundle format, app/plugin version, source revision, OS, architecture, SHA-256, size and relative payload path.
- `pixelqso/editor/PixelQSO[.exe]`: the standalone executable built by the same platform job.
- `pixelqso/bundled_editor.py`: runtime validation and on-demand staging outside the replaceable plugin directory.

A version+checksum directory avoids overwriting running executables (particularly on Windows). Staging happens only on explicit **Open editor**, never on plugin enable/start.

Editor data and application binaries remain separate. Standalone and Ragtime launches use the same existing user-data directory, not two independent copies of user artwork.

## Constraints and safety

Ragtime's `PluginsDialog::MAX_UNZIPPED` is **200 MiB**. The builder checks the **sum of uncompressed ZIP entry sizes**, not just the download size. Oversized bundles must fail at build time.

The bundled executable is hashed when packaged and verified before it is made executable. Staging is atomic, within a versioned per-user location, and does not execute a shell. A corrupt or incompatible bundle is reported clearly; it must not silently fall back to another installed version. A lightweight plugin can still use the legacy executable discovery flow.

The Ragtime plugin starts and provides its native features without any editor process, and its editor continues running during plugin restart. User data must never be removed during plugin uninstall/update.

## Build pipeline

For each platform and architecture:

1. Checkout an exact application revision.
2. Run tests.
3. Build **one** PyInstaller executable.
4. Smoke-test the standalone executable and publish it as a standalone asset.
5. Package that **same binary** into the Ragtime plugin ZIP with checksum metadata.
6. Verify plugin extraction size, manifest, digest, Python support and actual native launcher.
7. Publish both artifacts from the same commit, with version and SHA-256 in diagnostics.

The standalone PyInstaller **application version** is read from pyproject.toml
when constructing an integrated plugin. The bundled plugin's runtime
greeting and manifest use that version, not an older independent
lightweight-plugin version.

**Python-free bundled runtime:** The PyInstaller executable now implements
both standalone GUI mode and --ragtime-plugin JSON-RPC mode. The integrated
Linux plugin manifest uses sh plus a checksum-verifying launcher because
Ragtime's ZIP extractor drops executable bits. Windows directly launches
the same GUI-subsystem .exe in headless mode and restores inherited JSON-RPC
stdin/stdout/stderr pipes when needed. The lightweight 0.3.4 plugin still
requires Python and remains a separate compatibility path.

The Linux and Windows hosted build jobs have passed their frozen Ragtime
JSON-RPC hello/shutdown checks and produced standalone and plugin ZIPs from
the same executable. Linux additionally passed an isolated real Qt GUI test:
opening the bundled editor created a Pixel QSO window, and the plugin could
shut down without killing that editor. This is now an automated CI check.

The macOS-15 ARM64 runner successfully builds **both** the standalone app
and self-contained plugin package using ditto's .app ZIP format to preserve
bundle symlinks/resources. Its frozen plugin passed CI hello/shutdown via
the extracted ZIP. The Apple Developer ID signing and notarization path
remains a separate public-release gate, as does a signed clean-install test.

Linux and Windows support single-file executables. macOS must preserve its signed `.app` bundle structure, executable mode and code-signing/quarantine semantics; treat it as a separately tested packaging target rather than flattening the application bundle.

## Release gates

- Clean standalone install without Ragtime.
- Clean Ragtime ZIP install without standalone PixelQSO or editor Python dependencies.
- Native tab starts with no editor process.
- First **Open editor** stages the bundled executable and connects to Ragtime's bridge.
- Executable SHA-256 verified; checksum mismatch and wrong OS/CPU rejected.
- Plugin upgrade while previous editor runs; old binary untouched.
- Saved artwork and Contacts survive both upgrade paths.
- Missing/busy bridge ports do not make the entire native gallery unavailable.
- Linux, Windows and macOS builds independently verified; signed/notarized macOS app where required.
- Actual radio test and long-run simulator for public-beta readiness.

Do not replace the existing standalone release or claim public integrated install support until the platform-specific smoke tests pass.

## Migration

Existing users with independently installed PixelQSO continue to use it normally. The Ragtime plugin should prefer the matching bundled editor when available, not any older executable on `PATH`. Their artwork and Contacts are shared through the existing per-user PixelQSO data folder. Keep manual command override as a developer escape hatch.
