# PyInstaller spec. Build this file on each target OS; binaries are native to
# the build host, so a Windows executable cannot be produced from Linux.
import os
import sys
import glob

platform_icon = None
if sys.platform == "win32":
    platform_icon = os.path.join(SPECPATH, "icon.ico")
elif sys.platform == "darwin":
    platform_icon = os.path.join(SPECPATH, "icon.icns")

include_data2g_host = True
bundled_datas = [(os.path.join(SPECPATH, "icon.png"), "."),
                 (os.path.join(SPECPATH, "pyproject.toml"), ".")]
bundled_datas.extend(
    (path, "examples/starter-cards")
    for path in glob.glob(os.path.join(SPECPATH, "examples", "starter-cards", "*.json")))
# The same frozen executable also runs Ragtime's stdlib-only native plugin.
# Keep its starter artwork available in the onefile extraction directory;
# never need a separately installed Python runtime or a second executable.
bundled_datas.extend(
    (path, "integrations/ragtime/starter")
    for path in glob.glob(os.path.join(SPECPATH, "integrations", "ragtime",
                                       "starter", "*.json")))
bundled_binaries = []
bundled_datas.extend(
    (path, "examples/stamps")
    for path in glob.glob(os.path.join(SPECPATH, "examples", "stamps", "*.png")))
bundled_hidden = []
# PyInstaller excludes several system XCB libraries by default. Shipping the
# Qt xcb platform plugin without these makes a clean Ubuntu desktop fail
# despite Python and Qt themselves being frozen. Explicitly include the
# small stable XCB dependencies from the Linux build image.
if sys.platform.startswith("linux"):
    # Qt Multimedia FFmpeg also links against VA-API on recent Qt wheels.
    qt_xcb_libraries = (
        "libxcb-cursor.so.0",
        "libxcb-icccm.so.4",
        "libxcb-image.so.0",
        "libxcb-keysyms.so.1",
        "libxcb-render-util.so.0",
        "libxcb-xinerama.so.0",
        "libxcb-xinput.so.0",
        "libxcb-xkb.so.1",
        "libxkbcommon-x11.so.0",
        "libva.so.2",
        "libva-drm.so.2",
        "libva-x11.so.2",
    )
    for library in qt_xcb_libraries:
        choices = (glob.glob("/usr/lib/*-linux-gnu/" + library) +
                   glob.glob("/lib/*-linux-gnu/" + library))
        if not choices:
            raise RuntimeError(
                "Missing Qt runtime library during build: " + library)
        bundled_binaries.append((choices[0], "."))
if include_data2g_host:
    from PyInstaller.utils.hooks import collect_all
    data2g_datas, data2g_binaries, data2g_hidden = collect_all("data2g")
    pyaudio_datas, pyaudio_binaries, pyaudio_hidden = collect_all("pyaudio")
    bundled_datas.extend(data2g_datas)
    bundled_datas.extend(pyaudio_datas)
    bundled_binaries.extend(data2g_binaries)
    bundled_binaries.extend(pyaudio_binaries)
    bundled_hidden.extend(data2g_hidden)
    bundled_hidden.extend(pyaudio_hidden)
hidden = [
    # Local modules are not reliably discovered by the frozen app analysis
    # when the spec is invoked from outside this folder.
    "cardmodem",
    "card_ids",
    "snr",
    "card_backends",
    "data2g_transport",
    "data2g_runtime",
    "card_transfer",
    "card_requests",
    "weak_signal_modem",
    "weak_signal_ldpc",
    "weak_signal_ldpc_data",
    "experimental_burst_modem",
    "experimental_fec",
    "webserver",
    "qr_support",
    "qrcode",
    "zxingcpp",
    "PySide6.QtNetwork",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    # Ragtime's headless plugin runs from this *same* frozen executable.
    # The plugin SDK and parser are imported dynamically from the plugin's
    # own module path, so include those top-level modules in analysis.
    "bridge",
    "native_tab",
    "editor_command",
    "bundled_editor",
    "receive_history",
    "qso_archive",
    "saved_cards",
    "pixelqso_transfer",
    "ragtime_plugin",
    "ragtime_plugin.plugin",
    "ragtime_plugin.tabs",
    "ragtime_plugin.ui",
]
hidden.extend(bundled_hidden)

a = Analysis(
    ["pixelqso_desktop_entry.py"],
    pathex=[SPECPATH, os.path.join(SPECPATH, "integrations", "ragtime")],
    binaries=bundled_binaries,
    datas=bundled_datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # CPU experimental modes ship in this single app and remain UI-gated.
    # Never bundle heavyweight Data2G training/GPU runtimes.
    excludes=["torch", "triton", "nvidia"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PixelQSO",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    icon=platform_icon,
    codesign_identity=None,
    entitlements_file=None,
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name="PixelQSO.app",
        icon=platform_icon,
        bundle_identifier="org.pixelqso.desktop",
        info_plist={"NSHighResolutionCapable": "True"},
    )
