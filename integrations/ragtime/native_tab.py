"""Native Ragtime PixelQSO gallery/status tab (plugin SDK 1.2+).

Receives exactly the same PQI2 fragments the standalone PixelQSO GUI sees.
PixelQSO's portable transfer decoder is vendored as pixelqso_transfer.py;
only stdlib is needed, including for generating the PNG preview.
"""
from collections import OrderedDict, deque
import hashlib
import struct
import zlib

from ragtime_plugin import ui

from pixelqso_transfer import CardTransferReceiver, PALETTES
from saved_cards import saved_cards, frames, frames_onair
from onair_wire import status_for_ragtime, budgeted_room
from receive_history import ReceiveHistory, frame_key
from qso_archive import RagtimeQsoArchive

TAB = "pixelqso"
IMAGE = "pixelqso-preview"
# An operator can queue a few complete cards, without waiting for anyone to
# acknowledge reception. Ragtime still determines when each frame can go on air.
MAX_PENDING_CARDS = 8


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


def nearest_report(report, width, height):
    """Reduce palette indices and coverage together, never interpolate colors."""
    sw, sh = report["width"], report["height"]
    indices = [min(sh - 1, (2*y + 1)*sh//(2*height))*sw +
               min(sw - 1, (2*x + 1)*sw//(2*width))
               for y in range(height) for x in range(width)]
    return dict(report, width=width, height=height,
                pixels=[report["pixels"][i] for i in indices],
                pixel_coverage=[report["pixel_coverage"][i] for i in indices])


def paint_pixel_art(canvas, report, x, y, scale):
    """Draw checked pixels as integer-sized solid cells, never as scaled PNG.

    Each horizontal run of identical colours becomes a single rectangle, so
    a 32x32 card with large solid areas remains inexpensive to repaint.
    This also works for partially received raster data: unrecovered pixels
    retain the original checkerboard and are never mistaken for verified art.
    """
    assert int(scale) == scale and scale >= 1
    width, height = report["width"], report["height"]
    palette = PALETTES[report["palette_id"]]
    pixels = report["pixels"]
    checked = report["pixel_coverage"]
    x, y, scale = int(x), int(y), int(scale)
    canvas.pen(None)
    previous_brush = None
    for row in range(height):
        start = 0
        previous_colour = None
        for col in range(width + 1):
            colour = None
            if col < width:
                i = row * width + col
                pix = pixels[i]
                if checked[i] and 0 <= pix < len(palette):
                    colour = "#%02x%02x%02x" % tuple(c * 17 for c in palette[pix])
                else:
                    colour = "#dcdcdc" if ((col // 4 + row // 4) % 2) else "#efefef"
            if col > 0 and (colour != previous_colour or col == width):
                if previous_colour != previous_brush:
                    canvas.brush(previous_colour)
                    previous_brush = previous_colour
                canvas.rect(x + start * scale, y + row * scale,
                            (col - start) * scale, scale)
                start = col
            previous_colour = colour


class PixelQSOTab:
    """In-Ragtime companion gallery: full editing still lives in PixelQSO."""

    def __init__(self, plugin, bridge, open_editor, configure_editor=None):
        self.plugin = plugin
        self.bridge = bridge
        self.open_editor = open_editor
        self.configure_editor = configure_editor
        # RX partial copies must not be evicted by a busy operator sending
        # many distinct cards. Give outgoing progress its own bounded decoder.
        self.receiver = CardTransferReceiver()
        self.outgoing_receiver = CardTransferReceiver()
        self.receive_history = None
        self.receive_history_error = False
        self.qso_archive = None
        self.qso_archive_error = False
        self.cards = OrderedDict()     # identity -> {report, assembly, direction, sender}
        self.selected = None
        self.chat_card_keys = {}  # stable chat ids -> most recent artwork
        self.saved = OrderedDict()
        self.selected_saved = None
        # The outgoing card selection and the artwork being *viewed* are
        # independent. Ragtime can re-send a list pick while updating its UI;
        # that must not replace a card opened from an inline chat action.
        self.preview_source = "saved"
        self.send_job = None
        self.send_queue = deque()
        self.reply_to = None
        self.page_start = 0
        self.thumbnail_hits = []
        self.opened = False
        self.image_ready = False
        self.sent_frames = 0
        self.received_frames = 0
        self.progress = "Ragtime artwork gallery ready — editor opens on demand"
        self._status = ""
        plugin.on_control(self.control)
        plugin.on_paint(self.paint)
        plugin.on_pointer(self.pointer)
        plugin.on_tab_closed(self.closed)
        if hasattr(plugin, "on_card_clicked"):
            plugin.on_card_clicked(self.chat_clicked)

    @staticmethod
    def _card_key(kind, sender, report):
        # Use the *full* transport identity, not just a visible card number.
        # Matching copies share one Ragtime card; different artwork cannot
        # masquerade as a verified combined image.
        identity = frame_key(sender, report).encode("utf-8")
        tag = hashlib.blake2s(identity, digest_size=12).hexdigest()
        return "%s:%s" % (kind, tag)

    def restore_receive_history(self):
        """Rehydrate prior checked copies before Ragtime opens the tab.

        Restoring the gallery is intentionally silent: old partial receptions
        must not create new chat messages at every plugin restart.
        """
        if self.receive_history is not None:
            return
        self.receive_history = ReceiveHistory(self.plugin.call or "N0CALL")
        self.qso_archive = RagtimeQsoArchive(self.plugin.call or "N0CALL")
        restored = self.receive_history.replay(self.receiver)
        for sender, path, assembly, report in restored:
            key = self._card_key("rx", sender, report)
            self.cards[key] = {"direction": "rx", "sender": sender,
                               "assembly": assembly, "report": report, "path": path}
            # A v0.3.3 receive cache may predate QSO-library integration.
            # Backfill it without reposting a historical chat card.
            self._archive_received(sender, report)
            self.cards.move_to_end(key)
        while len(self.cards) > 40:
            self.cards.popitem(last=False)
        if restored:
            self.plugin.log("PixelQSO restored %d cached image(s) for copy combining" %
                            len(restored))

    def _archive_received(self, sender, report):
        if self.qso_archive is None:
            return False
        try:
            saved, path = self.qso_archive.record(sender, report)
        except (OSError, ValueError, TypeError) as exc:
            if not self.qso_archive_error:
                self.plugin.log("PixelQSO QSO library could not save reception: %s" % exc)
                self.qso_archive_error = True
            return False
        if saved:
            self.plugin.log("PixelQSO saved %s's card #%s to QSO library (%s)" %
                            (sender, report["card_id"],
                             "verified" if report["exact"] else report["color_stage"]))
        return saved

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
        if self.selected_saved not in self.saved:
            self.selected_saved = next(iter(self.saved), None)

    def _preview_item(self):
        if self.preview_source == "received":
            return self.cards.get(self.selected)
        return self.saved.get(self.selected_saved)

    def _toolbar(self):
        ready = self.plugin.transport.host_up
        primary = (ui.button("outgoing", "Choose outgoing",
                             tip="Return to the outgoing-card picker") if
                   self.preview_source == "received" else
                   ui.button("send", ("Send to %s..." % self.reply_to) if self.reply_to else "Send card...",
                             enabled=bool(self.selected_saved and ready and
                                          self._pending_cards() < MAX_PENDING_CARDS),
                             tip="Confirm artwork and queue it; no receiver ACK is needed"))
        return [
            primary,
            ui.button("editor", "Open editor", tip="Create or change artwork in PixelQSO"),
            *([ui.button("cancel_reply", "Cancel reply")] if self.reply_to else []),
            ui.menu("more", "More", [
                ui.item("setup", "Configure editor..."),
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
            ui.check("legacy-wire", "Legacy artwork packets · older PixelQSO plugins",
                     checked=self.bridge.legacy_wire,
                     tip="Use full PQI2 on air; new plugins decode both formats. Compact mode saves FSK airtime."),
            ui.label("RX %d  ·  TX %d frames" % (self.received_frames, self.sent_frames)),
            ui.label("Cards sending / queued: %d / %d" %
                     (int(self.send_job is not None), len(self.send_queue))),
            ui.label(("Reply to " + self.reply_to) if self.reply_to else "Outgoing cards"),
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
            decoder = self.receiver if kind == "rx" else self.outgoing_receiver
            assembly, report = decoder.feed(sender, data)
        except ValueError as exc:
            self.progress = "Ignored invalid artwork fragment: %s" % str(exc)[:80]
            self.updated()
            return
        key = self._card_key(kind, sender, report)
        # Same callsign and displayed card number alone are insufficient for
        # copy combining. A changed image digest, dimensions or grid means
        # different content; retaining separate partial pictures is safer.
        other_content = (kind == "rx" and any(
            prior["direction"] == "rx" and
            prior["sender"].upper() == sender.upper() and
            prior["report"]["card_id"] == report["card_id"] and
            previous_key != key
            for previous_key, prior in self.cards.items()))
        if other_content:
            report["combine_note"] = "different content identity; copies kept separate"
        self.cards[key] = {
            "direction": kind, "sender": sender, "assembly": assembly, "report": report,
            "path": path,
        }
        if kind == "rx":
            if self.receive_history is not None:
                try:
                    self.receive_history.record(sender, path, data, report)
                except OSError as exc:
                    if not self.receive_history_error:
                        self.plugin.log("PixelQSO receive cache unavailable: %s" % exc)
                        self.receive_history_error = True
            self._archive_received(sender, report)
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
        if other_content:
            self.progress += " — different content; not combined"
            self.plugin.log("PixelQSO card #%s from %s has a different content ID or grid; "
                            "not combining checked fragments" %
                            (report["card_id"], sender))
        self.updated()
        if kind == "rx" and getattr(self.plugin, "has_cards", False):
            self._chat_artwork(key, item=self.cards[key], path=path)
        if self.opened and self.preview_source == "received" and self.selected == key:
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
        if report.get("combine_note"):
            state += " · different content; not combined"
        text = "PixelQSO from %s · card #%s · %s" % (item["sender"], report["card_id"], state)
        self.plugin.card(text[:200], tab=path if path in ("session", "broadcast") else "broadcast",
                         id=chat_id, call=item["sender"], picture=picture,
                         buttons=[("view", "View in gallery"), ("reply", "Reply with card")])

    def chat_clicked(self, _tab, id, button):
        key = self.chat_card_keys.get(id)
        if key is None or key not in self.cards:
            return
        if button == "reply":
            self.prepare_send(self.cards[key]["sender"])
            return
        self.selected = key
        self.preview_source = "received"
        # Keep the saved outgoing choice so wxListBox does not need to clear
        # or re-select it when the gallery is focused.
        self.show()

    def prepare_send(self, target=""):
        """Show the card picker even while earlier cards are queued for transmission."""
        self.reply_to = str(target or "").strip().upper() or None
        self.selected = None
        self.preview_source = "saved"
        self.show()
        self.progress = ("Choose artwork to reply to %s; nothing sent yet" % self.reply_to
                         if self.reply_to else "Choose artwork, then press Send card")
        self.updated()

    def request_send(self):
        """Confirm the selected artwork; no receiver ACK is required."""
        if self._pending_cards() >= MAX_PENDING_CARDS:
            self.plugin.tell("The PixelQSO card queue is full; try again after a card transmits.",
                             tab=TAB)
            return
        key = self.selected_saved
        if key not in self.saved:
            self.plugin.tell("Choose a saved card before sending.", tab=TAB)
            return
        label = self.saved[key]["label"]
        target = self.reply_to or ""
        self.plugin.ask("Send PixelQSO card",
                        fields=[ui.text_field("call", "To station (optional)",
                                              value=target, max=10)],
                        text=("Send %s to %s?" % (label, target) if target else
                              "Send %s to everyone listening?" % label),
                        tab=TAB, on_answer=lambda values: self._begin_send(values, key))

    def _upload_preview(self):
        item = self._preview_item()
        if item is None or not self.opened:
            return
        self.image_ready = False
        data = png_preview(item.get("assembly"), item["report"])
        current = (self.preview_source, self.selected, self.selected_saved)

        def ready(_answer):
            if self.opened and (self.preview_source, self.selected, self.selected_saved) == current:
                self.image_ready = True
                self.plugin.refresh(TAB, "main")

        self.plugin.set_image(IMAGE, data, on_result=ready)

    def _draw_thumbnails(self, canvas, w, h):
        """Compact clickable card gallery; draw pixel art without bitmap scaling."""
        self.thumbnail_hits = []
        if not self.saved or h < 230 or w < 165:
            return
        entries = list(self.saved.items())
        tile_w, gap, left = 106, 8, 48
        count = max(1, int((w - 90) // (tile_w + gap)))
        start = max(0, (self.page_start // count) * count)
        start = min(start, max(0, ((len(entries) - 1) // count) * count))
        self.page_start = start
        top = int(h - 112)
        canvas.pen(None)
        canvas.brush("@window")
        canvas.rect(10, top - 20, w - 20, 124)
        canvas.font(12, bold=True)
        canvas.text_colour("@face_text")
        canvas.text(18, top - 17, "CHOOSE A CARD   ·   %d saved" % len(entries))
        canvas.font(11)
        for n, (key, item) in enumerate(entries[start:start + count]):
            tx = left + n * (tile_w + gap)
            active = key == self.selected_saved
            canvas.brush("@highlight" if active else "@face")
            canvas.rect(tx - 2, top, tile_w, 89, 4)
            canvas.brush("#14151a")
            canvas.rect(tx + 19, top + 4, 65, 65)
            r = item["report"]
            if max(r["width"], r["height"]) > 62:
                ratio = 62 / max(r["width"], r["height"])
                r = nearest_report(r, max(1, int(r["width"] * ratio)),
                                   max(1, int(r["height"] * ratio)))
            step = max(1, min(2, 62 // max(r["width"], r["height"])))
            art_w, art_h = r["width"] * step, r["height"] * step
            paint_pixel_art(canvas, r, int(tx + 51 - art_w // 2),
                            int(top + 36 - art_h // 2), step)
            name = item["label"].split(": ", 1)[-1]
            canvas.text_colour("@highlight_text" if active else "@face_text")
            canvas.text(tx + 3, top + 72, name[:15])
            self.thumbnail_hits.append((key, tx - 2, top, tile_w, 89))
        canvas.text_colour("@face_text")
        if start:
            canvas.text(23, top + 33, "‹")
            self.thumbnail_hits.append(("prev", 11, top + 5, 31, 75))
        if start + count < len(entries):
            nx = left + count * (tile_w + gap) - 13
            canvas.text(nx, top + 33, "›")
            self.thumbnail_hits.append(("next", nx - 5, top + 5, 26, 75))

    def pointer(self, event):
        if event.tab != TAB or event.what != "up" or event.button != "left":
            return
        w = getattr(self, "_gallery_width", 560)
        count = max(1, int((w - 90) // 114))
        for key, x, y, width, height in self.thumbnail_hits:
            if x <= event.x < x + width and y <= event.y < y + height:
                if key == "prev":
                    self.page_start = max(0, self.page_start - count)
                elif key == "next":
                    self.page_start += count
                elif key in self.saved:
                    self.selected_saved = key
                    self.selected = None
                    self.preview_source = "saved"
                    self._upload_preview()
                    self.updated()
                self.plugin.refresh(TAB, "main")
                return

    def paint(self, canvas):
        if canvas.tab != TAB or canvas.layer != "main":
            return
        w, h = canvas.width, canvas.height
        self._gallery_width = w
        canvas.text_colour("@face_text")
        canvas.font(20, bold=True)
        canvas.text(22, 18, "PixelQSO  /  Artwork")
        item = self._preview_item()
        if item is None:
            canvas.font(15)
            canvas.text_colour("@grey")
            canvas.text(24, 70, "Choose a saved card or receive a PixelQSO image to see it here.")
            canvas.text(24, 98, "Create new artwork using Open editor.")
            return
        r = item["report"]
        height_for_preview = max(40, int(h) - (270 if self.saved and h >= 230 else 170))
        width_for_preview = max(40, int(w) - 50)
        factor = min(width_for_preview // r["width"], height_for_preview // r["height"])
        if factor >= 1:
            # Do not scale an image through wxGraphicsContext: that path
            # interpolates bitmap edges and makes PixelQSO artwork blurry.
            # Draw the original colour indices as pixel-aligned rectangles.
            # Integer magnification preserves every square pixel and prevents
            # seams between adjacent cells at arbitrary window sizes.
            draw_w, draw_h = r["width"] * factor, r["height"] * factor
        else:
            # When the window is too small for even 1:1, we must reduce it.
            factor = min(width_for_preview / r["width"],
                         height_for_preview / r["height"])
            draw_w, draw_h = max(1, int(r["width"] * factor)), max(1, int(r["height"] * factor))
        x, y = int(max(12, (w - draw_w) // 2)), 70
        canvas.pen("@grey", 1)
        canvas.brush("#dddddd")
        canvas.rect(x - 2, y - 2, draw_w + 4, draw_h + 4, 3)
        if factor >= 1:
            paint_pixel_art(canvas, r, x, y, factor)
        else:
            paint_pixel_art(canvas, nearest_report(r, draw_w, draw_h), x, y, 1)
        canvas.font(14)
        canvas.text_colour("@face_text")
        caption_limit = h - 145 if self.saved and h >= 230 else h - 67
        canvas.text(22, min(caption_limit, y + draw_h + 15),
                    "%s  ·  %s  ·  %s  ·  %dx%d" % (
                        item.get("sender", self.plugin.call), r["message_type"],
                        r["color_stage"], r["width"], r["height"]))
        canvas.font(12)
        canvas.text_colour("@grey")
        canvas.text(22, min(caption_limit + 27, y + draw_h + 44),
                    "Ready to send — select Send card..." if self.preview_source == "saved" else
                    ("Verified raster" if r["exact"] else "Partial image — awaiting checked fragments"))
        self._draw_thumbnails(canvas, w, h)

    def closed(self, tab):
        if tab == TAB:
            self.opened = False
            self.image_ready = False

    def control(self, tab, control, value, what):
        if tab != TAB:
            return
        if control == "editor":
            self.open_editor()
        elif control == "setup" and self.configure_editor:
            self.configure_editor()
        elif control == "send":
            if self.preview_source == "saved":
                self.request_send()
        elif control == "outgoing":
            self.preview_source = "saved"
            self.selected = None
            self._upload_preview()
            self.updated()
        elif control == "cancel_reply":
            self.reply_to = None
            self.progress = "Reply cancelled; no card sent"
            self.updated()
        elif control == "more":
            if value in ("setup", "active", "invite", "call"):
                self.control(tab, value, None, what)
        elif control == "active":
            self.plugin.operator_active()
            self.progress = "Operator present — manual PixelQSO sending permitted by Ragtime"
            self.updated()
        elif control == "legacy-wire":
            self.bridge.set_legacy_wire(value is True)
            self.progress = ("Using legacy PQI2 packets for older stations" if self.bridge.legacy_wire
                             else "Compact Ragtime PixelQSO packets enabled")
            self.updated()
        elif control == "refresh":
            self._refresh_saved()
            self.updated()
            if self.selected is not None or self.selected_saved is not None:
                self._upload_preview()
        elif control == "saved":
            if value in self.saved:
                # A listbox can report the *previously selected* row after
                # tab.update. Ignore that duplicate while viewing received
                # artwork; only a genuinely new outgoing choice (or explicit
                # double-click) should switch the preview.
                if (self.preview_source == "received" and
                        value == self.selected_saved and what != "open"):
                    return
                self.selected_saved = value
                self.selected = None
                self.preview_source = "saved"
                self._upload_preview()
                self.updated()
        elif control == "cards":
            if value in self.cards:
                self.selected = value
                self.preview_source = "received"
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

    def _pending_cards(self):
        return int(self.send_job is not None) + len(self.send_queue)

    def _begin_send(self, values, chosen_key=None):
        if not values:
            return
        if self._pending_cards() >= MAX_PENDING_CARDS:
            self.plugin.tell("The PixelQSO card queue is full; nothing was added.",
                             tab=TAB)
            return
        from bridge import CALL
        target = str(values.get("call", "")).strip().upper()
        if target and not CALL.fullmatch(target):
            self.plugin.tell("Enter a valid callsign, or leave it blank for everyone.", tab=TAB)
            return
        chosen_key = chosen_key or self.selected_saved
        if chosen_key not in self.saved or not self.plugin.transport.host_up:
            self.plugin.tell("No card selected or Ragtime is offline.", tab=TAB)
            return
        path = ("session" if self.plugin.transport.session_up and
                self.plugin.partner_has_app is True and
                (not target or target == self.plugin.partner) else "broadcast")
        notice = ("shares PixelQSO artwork" if path == "broadcast"
                  and (self.bridge.legacy_wire or
                       not getattr(self.plugin, "has_cards", False)) else None)
        try:
            if path == "broadcast" and not self.bridge.legacy_wire:
                paired = frames_onair(
                    self.saved[chosen_key], self.plugin.call,
                    budgeted_room(self.plugin, notice=notice, path=path),
                    budgeted_room(self.plugin, path=path))
                payloads, onair = zip(*paired)
            else:
                payloads = frames(self.saved[chosen_key], self.plugin.room(path, notice))
                onair = payloads
        except ValueError as exc:
            self.plugin.tell("Cannot send this card: " + str(exc), tab=TAB)
            return
        self.plugin.operator_active()  # Explicit user action only, not later queue progress.
        job = {"frames": payloads, "air_frames": onair, "index": 0, "path": path,
               "to": target or None, "card": chosen_key, "notice": notice}
        self.reply_to = None
        self.send_queue.append(job)
        if self.send_job is None:
            self._start_next_card()
        else:
            self.progress = "Card queued (%d waiting); no receiver ACK needed" % len(self.send_queue)
            self.updated()

    def _start_next_card(self):
        if self.send_job is None and self.send_queue:
            self.send_job = self.send_queue.popleft()
            self._send_next()
        else:
            self.updated()

    def _stop_card_queue(self, problem):
        canceled = len(self.send_queue)
        self.send_queue.clear()
        self.send_job = None
        self.progress = problem
        if canceled:
            self.progress += " — %d queued card(s) canceled" % canceled
        self.updated()

    def _send_next(self):
        job = self.send_job
        if job is None:
            return
        i = job["index"]
        if i == len(job["frames"]):
            self.send_job = None
            self.progress = "All card fragments transmitted locally; remote reception not confirmed"
            self._start_next_card()
            return
        payload = job["frames"][i]
        onair = job["air_frames"][i]
        self.progress = "Sending fragment %d/%d · %d B on air (original %d B)" % (
            i + 1, len(job["frames"]), len(onair), len(payload))
        self.activity("tx", self.plugin.call, payload, job["path"])
        self.updated()
        try:
            self.plugin.send(onair, path=job["path"], to=job["to"],
                             notice=(job["notice"] if i == 0 else None),
                             start=(i == 0),
                             on_state=lambda out: self._send_state(job, i, out))
        except Exception as exc:
            self._stop_card_queue("Card send failed: %s" % exc)

    def _send_state(self, job, index, out):
        if self.send_job is not job or job["index"] != index:
            return
        if out.state == "transmitted":
            job["index"] += 1
            self._send_next()
        elif out.state == "rejected":
            # Do not cascade rejected airtime/away requests into more cards.
            # Preserve control of the radio in Ragtime; pending jobs are not sent.
            self._stop_card_queue("Card not transmitted: " +
                                  (out.reason or "Ragtime rejected it"))
        elif out.state in ("queued", "accepted"):
            self.progress = "Card fragment %d/%d: %s" % (
                index + 1, len(job["frames"]), status_for_ragtime(out))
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
