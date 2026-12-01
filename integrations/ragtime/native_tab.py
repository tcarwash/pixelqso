"""Native Ragtime PixelQSO gallery/status tab (plugin SDK 1.2+).

Receives exactly the same PQI2 fragments the standalone PixelQSO GUI sees.
PixelQSO's portable transfer decoder is vendored as pixelqso_transfer.py;
only stdlib is needed, including for generating the PNG preview.
"""
from collections import OrderedDict
import hashlib
import struct
import zlib

from ragtime_plugin import ui

from pixelqso_transfer import CardTransferReceiver, PALETTES
from saved_cards import saved_cards, frames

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
        self.chat_card_keys = {}  # stable chat ids -> most recent artwork
        self.saved = OrderedDict()
        self.selected_saved = None
        self.send_job = None
        self.opened = False
        self.image_ready = False
        self.sent_frames = 0
        self.received_frames = 0
        self.progress = "Waiting for PixelQSO"
        self._status = ""
        plugin.on_control(self.control)
        plugin.on_paint(self.paint)
        plugin.on_tab_closed(self.closed)
        if hasattr(plugin, "on_card_clicked"):
            plugin.on_card_clicked(self.chat_clicked)

    def _tab_supported(self):
        return self.plugin.ready and self.plugin.has_tabs

    def show(self, focus=True):
        if not self._tab_supported():
            # An API 1 host predating tabs still runs the KISS bridge.
            self.open_editor()
            return
        self._refresh_saved()
        if self.opened:
            self.plugin.update_tab(TAB, focus=focus,
                                   side=self._side(), toolbar=self._toolbar())
        else:
            self.opened = True
            self.plugin.open_tab(TAB, "PixelQSO", toolbar=self._toolbar(),
                                 side=self._side(), status=self._status_line(),
                                 canvas=ui.canvas(background="@face"),
                                 focus=focus)
        if self.selected is not None or self.selected_saved is not None:
            self._upload_preview()

    def _refresh_saved(self):
        self.saved = OrderedDict(saved_cards(self.plugin.call or "N0CALL"))
        if self.selected_saved not in self.saved and self.selected is None:
            self.selected_saved = next(iter(self.saved), None)

    def _toolbar(self):
        ready = self.plugin.transport.host_up
        return [
            ui.button("send", "Send card...", enabled=bool(self.selected_saved and ready and not self.send_job),
                      tip="Send the selected saved card through Ragtime; no separate editor required"),
            ui.button("editor", "Open editor", tip="Create or change artwork in PixelQSO"),
            ui.menu("more", "More", [
                ui.item("active", "Mark operator present"),
                ui.item("invite", "Invite a station", enabled=self.plugin.transport.broadcast_ready),
                ui.item("call", "Request ragchew", enabled=self.plugin.transport.broadcast_ready),
            ]),
            ui.stretch(),
            ui.button("refresh", "Refresh"),
        ]

    def _side(self):
        link = "Online" if self.plugin.transport.host_up else "Offline"
        with self.bridge._lock:
            attached = self.bridge._command is not None and self.bridge._kiss is not None
        saved_rows = [ui.row(k, item["label"][:24]) for k, item in self.saved.items()]
        if not saved_rows:
            saved_rows = [ui.row("empty_saved", "No saved cards")]
        received_rows = []
        for key, item in reversed(list(self.cards.items())[-40:]):
            report = item["report"]
            prefix = "RX" if item["direction"] == "rx" else "TX"
            state = "verified" if report["exact"] else report["color_stage"]
            received_rows.append(ui.row(key, "%s %s #%s %s" %
                                        (prefix, item["sender"], report["card_id"], state)))
        if not received_rows:
            received_rows = [ui.row("empty", "No artwork yet")]
        return [
            ui.label("Radio: " + link),
            ui.label("Editor: " + ("connected" if attached else "not connected")),
            ui.label("RX %d  ·  TX %d frames" % (self.received_frames, self.sent_frames)),
            ui.label("Ready to send"),
            ui.rows("saved", saved_rows, value=self.selected_saved, follow=False),
            ui.label("Recent artwork"),
            ui.rows("cards", received_rows, value=self.selected, follow=False),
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

    def activity(self, kind, sender, data, path="broadcast"):
        """Called only on the plugin's event thread, not socket worker threads."""
        if kind == "link":
            with self.bridge._lock:
                attached = self.bridge._command is not None and self.bridge._kiss is not None
            self.progress = "PixelQSO editor connected" if attached else "Editor not connected — Ragtime artwork viewer ready"
            self.updated()
            return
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
        if kind == "rx" and getattr(self.plugin, "has_cards", False):
            self._chat_artwork(key, item=self.cards[key], path=path)
        if self.opened and self.selected == key and self.selected_saved is None:
            self._upload_preview()

    def _chat_artwork(self, key, item, path):
        """Update one in-chat picture as checked fragments arrive (PR #231).

        Canvas rectangles, not a native image blob, are required by chat.card.
        Downsample to a bounded 48x48 preview for small JSON-RPC messages.
        """
        report = item["report"]
        width, height = report["width"], report["height"]
        sw, sh = min(width, 48), min(height, 48)
        scale = max(1, min(12, int(144 / max(sw, sh))))
        x0 = (184 - sw * scale) // 2
        y0 = (184 - sh * scale) // 2
        picture = self.plugin.card_canvas(184, 184)
        picture.pen(None)
        picture.brush("#e1e4e7")
        picture.rect(14, 12, 156, 156)
        colors = PALETTES[report["palette_id"]]
        previous = None
        for y in range(sh):
            source_y = min(height - 1, int(y * height / sh))
            for x in range(sw):
                source_x = min(width - 1, int(x * width / sw))
                index = source_y * width + source_x
                pix = report["pixels"][index]
                if report["pixel_coverage"][index] and 0 <= pix < len(colors):
                    rgb = colors[pix]
                    color = "#%02x%02x%02x" % tuple(17 * c for c in rgb)
                else:
                    color = "#d1d5d9" if ((x // 4 + y // 4) % 2) else "#f3f4f5"
                if color != previous:
                    picture.brush(color)
                    previous = color
                picture.rect(x0 + x * scale, y0 + y * scale, scale, scale)
        chat_id = "px." + hashlib.blake2s(key.encode(), digest_size=10).hexdigest()
        self.chat_card_keys[chat_id] = key
        while len(self.chat_card_keys) > 40:
            self.chat_card_keys.pop(next(iter(self.chat_card_keys)))
        complete = bool(report["exact"])
        state = "Verified image" if complete else "Receiving image - " + report["color_stage"]
        text = "PixelQSO from %s · card #%s · %s" % (item["sender"], report["card_id"], state)
        self.plugin.card(text[:200], tab=path if path in ("session", "broadcast") else "broadcast",
                         id=chat_id, call=item["sender"], picture=picture,
                         buttons=[("view", "View in gallery"), ("reply", "Reply with card")])

    def chat_clicked(self, _tab, id, button):
        key = self.chat_card_keys.get(id)
        if key is None or key not in self.cards:
            return
        if button == "reply":
            self.request_send(self.cards[key]["sender"])
            return
        self.selected = key
        self.selected_saved = None
        self.show()

    def request_send(self, target=""):
        """Open the native send flow, optionally addressing a station from Ragtime."""
        if self.send_job is not None:
            self.plugin.note("A PixelQSO card is already being sent.")
            return
        self.selected = None
        self.show()
        if not self.selected_saved:
            self.plugin.tell("Save a card in PixelQSO before sending artwork.", tab=TAB)
            return
        self.plugin.ask("Send PixelQSO card",
                        fields=[ui.text_field("call", "To station (optional)",
                                              value=target or "", max=10)],
                        text=("Sending %s. To choose different artwork, cancel and "
                              "select it in the gallery first." %
                              self.saved[self.selected_saved]["label"][:70]),
                        tab=TAB, on_answer=self._begin_send)

    def _upload_preview(self):
        item = self.saved.get(self.selected_saved) if self.selected_saved else self.cards.get(self.selected)
        if item is None or not self.opened:
            return
        self.image_ready = False
        data = png_preview(item.get("assembly"), item["report"])
        current = (self.selected, self.selected_saved)

        def ready(_answer):
            if self.opened and (self.selected, self.selected_saved) == current:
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
        if self.selected_saved in self.saved:
            item = self.saved[self.selected_saved]
        elif self.selected in self.cards:
            item = self.cards[self.selected]
        else:
            canvas.font(15)
            canvas.text_colour("@grey")
            canvas.text(24, 70, "Choose a saved card or receive a PixelQSO image to see it here.")
            canvas.text(24, 98, "Create new artwork using Open editor.")
            return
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
                        item.get("sender", self.plugin.call), r["message_type"],
                        r["color_stage"], r["width"], r["height"]))
        canvas.font(12)
        canvas.text_colour("@grey")
        canvas.text(22, min(h - 38, y + draw_h + 44),
                    "Ready to send — select Send card..." if self.selected_saved else
                    ("Verified raster" if r["exact"] else "Partial image — awaiting checked fragments"))

    def closed(self, tab):
        if tab == TAB:
            self.opened = False
            self.image_ready = False

    def control(self, tab, control, value, what):
        if tab != TAB:
            return
        if control == "editor":
            self.open_editor()
        elif control == "send":
            self.request_send()
        elif control == "more":
            if value in ("active", "invite", "call"):
                self.control(tab, value, None, what)
        elif control == "active":
            self.plugin.operator_active()
            self.progress = "Operator present — manual PixelQSO sending permitted by Ragtime"
            self.updated()
        elif control == "refresh":
            self._refresh_saved()
            self.updated()
            if self.selected is not None or self.selected_saved is not None:
                self._upload_preview()
        elif control == "saved":
            if value in self.saved:
                self.selected_saved = value
                self.selected = None
                self._upload_preview()
                self.updated()
        elif control == "cards":
            if value in self.cards:
                self.selected_saved = None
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

    def _begin_send(self, values):
        if not values or self.send_job is not None:
            return
        from bridge import CALL
        target = str(values.get("call", "")).strip().upper()
        if target and not CALL.fullmatch(target):
            self.plugin.tell("Enter a valid callsign, or leave it blank for everyone.", tab=TAB)
            return
        if self.selected_saved not in self.saved or not self.plugin.transport.host_up:
            self.plugin.tell("No card selected or Ragtime is offline.", tab=TAB)
            return
        if self.bridge._pending is not None:
            self.plugin.tell("The PixelQSO editor is already sending a card.", tab=TAB)
            return
        path = ("session" if self.plugin.transport.session_up and
                self.plugin.partner_has_app is True and
                (not target or target == self.plugin.partner) else "broadcast")
        notice = "shares PixelQSO artwork" if path == "broadcast" else None
        try:
            payloads = frames(self.saved[self.selected_saved], self.plugin.room(path, notice))
        except ValueError as exc:
            self.plugin.tell("Cannot send this card: " + str(exc), tab=TAB)
            return
        self.plugin.operator_active()  # This button + dialog are explicit operator actions.
        self.send_job = {"frames": payloads, "index": 0, "path": path,
                         "to": target or None, "card": self.selected_saved}
        self._send_next()

    def _send_next(self):
        job = self.send_job
        if job is None:
            return
        i = job["index"]
        if i == len(job["frames"]):
            self.send_job = None
            self.progress = "All card fragments transmitted locally; remote reception not confirmed"
            self.updated()
            return
        payload = job["frames"][i]
        self.progress = "Sending card fragment %d of %d" % (i + 1, len(job["frames"]))
        self.activity("tx", self.plugin.call, payload, job["path"])
        self.updated()
        try:
            self.plugin.send(payload, path=job["path"], to=job["to"],
                             notice="shares PixelQSO artwork" if i == 0 and job["path"] == "broadcast" else None,
                             start=(i == 0),
                             on_state=lambda out: self._send_state(job, i, out))
        except Exception as exc:
            self.send_job = None
            self.progress = "Card send failed: %s" % exc
            self.updated()

    def _send_state(self, job, index, out):
        if self.send_job is not job or job["index"] != index:
            return
        if out.state == "transmitted":
            job["index"] += 1
            self._send_next()
        elif out.state == "rejected":
            self.send_job = None
            self.progress = "Card not transmitted: " + (out.reason or "Ragtime rejected it")
            self.updated()
        elif out.state in ("queued", "accepted"):
            self.progress = "Card fragment %d/%d: %s" % (index + 1, len(job["frames"]), out.held or "queued")
            self.updated()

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
