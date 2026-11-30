"""Native Ragtime PixelQSO gallery/status tab (plugin SDK 1.2+).

Receives exactly the same PQI2 fragments the standalone PixelQSO GUI sees.
PixelQSO's portable transfer decoder is vendored as pixelqso_transfer.py;
only stdlib is needed, including for generating the PNG preview.
"""
from collections import OrderedDict
import struct
import zlib

from ragtime_plugin import ui

from pixelqso_transfer import CardTransferReceiver, PALETTES

TAB = "pixelqso"
IMAGE = "pixelqso-preview"


def png_preview(assembly, report):
    """Build an RGB PNG of the checked raster, including partial coverage."""
    width = report["width"]
    height = report["height"]
    colours = PALETTES[report["palette_id"]]
    pixels = report["pixels"]
    covered = report["pixel_coverage"]
    scanlines = bytearray()
    for y in range(height):
        scanlines.append(0)   # PNG filter: none
        for x in range(width):
            i = y * width + x
            if covered[i] and 0 <= pixels[i] < len(colours):
                scanlines.extend(c * 17 for c in colours[pixels[i]])
            else:
                shade = 220 if (x // 4 + y // 4) % 2 else 239
                scanlines.extend((shade, shade, shade))

    def chunk(name, data):
        return (struct.pack(">I", len(data)) + name + data +
                struct.pack(">I", zlib.crc32(name + data)))

    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(scanlines, 6)) + chunk(b"IEND", b""))


class PixelQSOTab:
    """In-Ragtime companion gallery: full editing still lives in PixelQSO."""

    def __init__(self, plugin, bridge, open_editor):
        self.plugin = plugin
        self.bridge = bridge
        self.open_editor = open_editor
        self.receiver = CardTransferReceiver()
        self.cards = OrderedDict()     # identity -> {report, assembly, direction, sender}
        self.selected = None
        self.opened = False
        self.image_ready = False
        self.sent_frames = 0
        self.received_frames = 0
        self.progress = "Waiting for PixelQSO"
        self._status = ""
        plugin.on_control(self.control)
        plugin.on_paint(self.paint)
        plugin.on_tab_closed(self.closed)

    def _tab_supported(self):
        return self.plugin.ready and self.plugin.has_tabs

    def show(self, focus=True):
        if not self._tab_supported():
            # An API 1 host predating tabs still runs the KISS bridge.
            self.open_editor()
            return
        if self.opened:
            self.plugin.update_tab(TAB, focus=focus)
        else:
            self.opened = True
            self.plugin.open_tab(TAB, "PixelQSO", toolbar=self._toolbar(),
                                 side=self._side(), status=self._status_line(),
                                 canvas=ui.canvas(background="@face"),
                                 focus=focus)
        if self.selected is not None:
            self._upload_preview()

    def _toolbar(self):
        return [
            ui.button("editor", "Open PixelQSO editor",
                      tip="Full card/animation editing remains in PixelQSO's own window"),
            ui.button("active", "I'm here — allow manual send",
                      tip="Records an explicit operator action for Ragtime's airtime guard"),
            ui.button("invite", "Invite station...", enabled=self.plugin.transport.broadcast_ready),
            ui.button("call", "Request ragchew...", enabled=self.plugin.transport.broadcast_ready),
            ui.stretch(),
            ui.button("refresh", "Refresh"),
        ]

    def _side(self):
        link = ("Online" if self.plugin.transport.host_up else "Offline")
        with self.bridge._lock:
            attached = self.bridge._command is not None and self.bridge._kiss is not None
            mode = self.bridge._mode
        rows = []
        for key, item in reversed(list(self.cards.items())[-40:]):
            report = item["report"]
            prefix = "RX" if item["direction"] == "rx" else "TX"
            name = item["sender"]
            row = "%s  %s  #%s  %s" % (prefix, name, report["card_id"],
                                       report["color_stage"])
            rows.append(ui.row(key, row))
        if not rows:
            rows.append(ui.row("empty", "No cards yet — send one using PixelQSO"))
        return [
            ui.label("Ragtime: %s" % link),
            ui.label("Editor bridge: %s · %s" %
                     ("connected" if attached else "not connected", mode)),
            ui.label("Received %d fragments · sent %d fragments" %
                     (self.received_frames, self.sent_frames)),
            ui.label("Recent artwork"),
            ui.rows("cards", rows, value=self.selected, follow=False),
            ui.label("Select artwork to preview; missing pixels show as a checkerboard."),
        ]

    def _status_line(self):
        return self.progress if self._status == "" else self._status

    def updated(self):
        if not self.opened:
            return
        self.plugin.update_tab(TAB, side=self._side(),
                               toolbar=self._toolbar(), status=self._status_line())
        self.plugin.refresh(TAB, "main")

    def transport_changed(self):
        self.updated()

    def activity(self, kind, sender, data):
        """Called only on the plugin's event thread, not socket worker threads."""
        if kind == "sent":
            self.progress = "Frame transmitted by Ragtime"
            self.updated()
            return
        if kind == "wait":
            self.progress = ("Ragtime is holding this frame: operator action needed"
                             if "away" in str(data) else
                             "Waiting for Ragtime to transmit: " + str(data))
            self.updated()
            return
        if kind == "error":
            self.progress = "PixelQSO transmit error: " + str(data)
            self.updated()
            return
        if kind not in ("rx", "tx") or not data.startswith(b"PQI2\x01"):
            return
        if kind == "rx":
            self.received_frames += 1
        else:
            self.sent_frames += 1
        try:
            assembly, report = self.receiver.feed(sender, data)
        except ValueError as exc:
            self.progress = "Ignored invalid artwork fragment: %s" % str(exc)[:80]
            self.updated()
            return
        key = "%s:%s:%s" % (kind, sender, report["image_id"])
        self.cards[key] = {
            "direction": kind, "sender": sender, "assembly": assembly, "report": report,
        }
        self.cards.move_to_end(key)
        # Keep up to 40 recent cards in the UI. The decoder bounds its own
        # 24 assemblies separately to avoid excessive memory use.
        while len(self.cards) > 40:
            self.cards.popitem(last=False)
        if self.selected is None or self.selected not in self.cards:
            self.selected = key
        direction = "Received" if kind == "rx" else "Sending"
        self.progress = "%s card #%s from %s: %s" % (
            direction, report["card_id"], sender, report["color_stage"])
        self.updated()
        if self.opened and self.selected == key:
            self._upload_preview()

    def _upload_preview(self):
        item = self.cards.get(self.selected)
        if item is None or not self.opened:
            return
        self.image_ready = False
        data = png_preview(item["assembly"], item["report"])
        current = self.selected

        def ready(_answer):
            if self.opened and self.selected == current:
                self.image_ready = True
                self.plugin.refresh(TAB, "main")

        self.plugin.set_image(IMAGE, data, on_result=ready)

    def paint(self, canvas):
        if canvas.tab != TAB or canvas.layer != "main":
            return
        w, h = canvas.width, canvas.height
        canvas.text_colour("@face_text")
        canvas.font(20, bold=True)
        canvas.text(22, 18, "PixelQSO  /  Artwork")
        if self.selected not in self.cards:
            canvas.font(15)
            canvas.text_colour("@grey")
            canvas.text(24, 70, "Send or receive a PixelQSO image to preview it here.")
            canvas.text(24, 98, "The standalone PixelQSO editor remains available above.")
            return
        item = self.cards[self.selected]
        r = item["report"]
        height_for_preview = max(40, h - 170)
        width_for_preview = max(40, w - 50)
        factor = min(width_for_preview / r["width"], height_for_preview / r["height"])
        draw_w = max(1, r["width"] * factor)
        draw_h = max(1, r["height"] * factor)
        x, y = max(12, (w - draw_w) / 2), 70
        canvas.pen("@grey", 1)
        canvas.brush("#dddddd")
        canvas.rect(x - 2, y - 2, draw_w + 4, draw_h + 4, 3)
        if self.image_ready:
            canvas.image(IMAGE, x, y, draw_w, draw_h)
        canvas.font(14)
        canvas.text_colour("@face_text")
        canvas.text(22, min(h - 67, y + draw_h + 15),
                    "%s  ·  %s  ·  %s  ·  %dx%d" % (
                        item["sender"], r["message_type"],
                        r["color_stage"], r["width"], r["height"]))
        canvas.font(12)
        canvas.text_colour("@grey")
        canvas.text(22, min(h - 38, y + draw_h + 44),
                    "Verified raster" if r["exact"] else "Partial image — awaiting checked fragments")

    def closed(self, tab):
        if tab == TAB:
            self.opened = False
            self.image_ready = False

    def control(self, tab, control, value, what):
        if tab != TAB:
            return
        if control == "editor":
            self.open_editor()
        elif control == "active":
            self.plugin.operator_active()
            self.progress = "Operator present — manual PixelQSO sending permitted by Ragtime"
            self.updated()
        elif control == "refresh":
            self.updated()
            if self.selected is not None:
                self._upload_preview()
        elif control == "cards":
            if value in self.cards:
                self.selected = value
                self._upload_preview()
                self.updated()
        elif control in ("invite", "call"):
            if not self.plugin.transport.broadcast_ready:
                self.plugin.note("Ragtime isn't ready to contact another PixelQSO station.")
                return
            self.plugin.ask("PixelQSO station",
                            fields=[ui.text_field("call", "Callsign", max=10)],
                            text="Enter the station to invite or call.",
                            tab=TAB,
                            on_answer=lambda values: self._contact(control, values))

    def _contact(self, action, values):
        if not values:
            return
        from bridge import CALL
        call = str(values.get("call", "")).strip().upper()
        if not CALL.fullmatch(call):
            self.plugin.tell("Enter a callsign of up to 10 letters, digits, / or -.",
                             tab=TAB)
            return
        if action == "call":
            self.plugin.request_call(call, "to exchange PixelQSO artwork")
        else:
            self.plugin.send(b"", path="broadcast", to=call, start=True,
                             notice="invites %s to swap PixelQSO cards" % call)
