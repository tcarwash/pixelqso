"""Local Data2G/KISS compatibility endpoint for PixelQSO, carried by Ragtime.

No modem, CAT, or audio is controlled here. All on-air traffic goes through
Ragtime App 2, with its pacing and operator controls. Standard library only.
"""
import re
import json
import os
from pathlib import Path
import socket
import threading

from onair_wire import (
    to_air, from_air, status_for_ragtime, segment_v1, budgeted_room,
)

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD
KISS_DATA, KISS_ACKMODE = 0, 12
PORT = 1
MAX_KISS = 65536
MAX_COMMAND = 16384
# Default Ragtime airtime windows are ten minutes. Large cards can need
# several windows; a short per-fragment timeout would abort valid transfers.
MAX_WAIT_S = 1800
# PixelQSO's Data2G mode-capacity model reserves four control codewords and
# two length bytes. These synthetic modes yield 198/256-byte card fragments.
# Broadcast + the first-fragment notice must always fit Ragtime's >=225 bytes.
MODES = {
    "ragtime_broadcast": (1200, 20, 14, 2.0, 15.0),
    "ragtime_session": (1200, 32, 14, 2.0, 15.0),
}
CALL = re.compile(r"^[A-Z0-9/-]{1,10}$")
OPEN = re.compile(r"^BCAST OPEN PIXELQSO(?: FROM ([A-Z0-9/-]+))?$")
MODE = re.compile(r"^BCAST MODE 1 ([a-z0-9_-]+)$")
CLOSE = re.compile(r"^BCAST CLOSE 1$")


def kiss_frame(command, data, port=PORT):
    result = bytearray([FEND])
    for value in bytes([(port << 4) | command]) + bytes(data):
        if value == FEND:
            result.extend((FESC, TFEND))
        elif value == FESC:
            result.extend((FESC, TFESC))
        else:
            result.append(value)
    result.append(FEND)
    return bytes(result)


class KissParser:
    """Bounded streaming KISS parser; rejects malformed escapes."""
    def __init__(self):
        self.buf = bytearray()
        self.inside = False
        self.escaped = False

    def feed(self, data):
        for ch in data:
            if ch == FEND:
                if self.inside and self.buf and not self.escaped:
                    value = bytes(self.buf)
                    yield value[0] >> 4, value[0] & 15, value[1:]
                self.buf.clear()
                self.inside = True
                self.escaped = False
            elif not self.inside:
                continue
            elif self.escaped:
                if ch == TFEND:
                    self.buf.append(FEND)
                elif ch == TFESC:
                    self.buf.append(FESC)
                else:
                    self.buf.clear()
                    self.inside = False
                self.escaped = False
            elif ch == FESC:
                self.escaped = True
            else:
                self.buf.append(ch)
            if len(self.buf) > MAX_KISS:
                self.buf.clear()
                self.inside = False
                self.escaped = False


def first_fragment_notice(payload):
    """Only the initial PQI2 fragment gets a human-readable notice."""
    # PQI2 v1 header's 32-bit offset is at byte 33. Sidecar frames have
    # separate prefixes; the first raster fragment always advertises the card.
    if (len(payload) >= 49 and payload[:5] == b"PQI2\x01" and
            payload[33:37] == b"\0\0\0\0"):
        return "shares PixelQSO artwork"
    return None


class PixelQSOBridge:
    def __init__(self, plugin, command_port=18300, kiss_port=18100):
        self.plugin = plugin
        # A persistent setting outside the installed plugin ZIP.
        base = (os.environ.get("PIXELQSO_DATA_DIR") or
                os.environ.get("XDG_CONFIG_HOME") or
                str(Path.home() / ".config"))
        self.wire_path = Path(os.environ.get("PIXELQSO_RAGTIME_WIRE_PREF") or
                              (Path(base) / "pixelqso" / "ragtime-wire.json"))
        try:
            self.legacy_wire = json.loads(self.wire_path.read_text()) is True
        except (OSError, ValueError):
            self.legacy_wire = False
        self.command_port = int(command_port)
        self.kiss_port = int(kiss_port)
        if (not 1 <= self.command_port <= 65535 or
                not 1 <= self.kiss_port <= 65535 or
                self.command_port == self.kiss_port):
            raise ValueError("distinct TCP ports in 1..65535 are required")
        self._lock = threading.RLock()
        self._command_write_lock = threading.Lock()
        self._stopped = threading.Event()
        self._listeners = []
        self._threads = []
        self._command = None
        self._kiss = None
        self._generation = 0
        self._mode = "ragtime_broadcast"
        self._opened_call = None
        self._pending = None
        self._next_ticket = 0
        self._ingress_count = 0
        self._busy = False
        self.on_activity = None  # optional native-tab callback on plugin thread

    def set_legacy_wire(self, legacy):
        """Older Ragtime PixelQSO peers only understand plain PQI2 v1."""
        self.legacy_wire = bool(legacy)
        try:
            self.wire_path.parent.mkdir(parents=True, exist_ok=True)
            self.wire_path.write_text(json.dumps(self.legacy_wire) + "\n")
        except OSError as exc:
            self.plugin.log("Could not persist PixelQSO wire compatibility preference: %s" % exc)

    def for_air(self, payload, path="broadcast"):
        return (to_air(payload, self.plugin.call or "")
                if path == "broadcast" and not self.legacy_wire else payload)

    def _activity(self, kind, sender, payload, path="broadcast"):
        if self.on_activity is not None:
            try:
                self.on_activity(kind, sender, payload, path)
            except Exception as exc:
                self.plugin.log("PixelQSO tab update failed: %r" % exc)

    def start(self):
        """Bind both sockets before starting either accepting thread."""
        listeners = []
        try:
            for port in (self.command_port, self.kiss_port):
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
                sock.listen(2)
                sock.settimeout(0.25)
                listeners.append(sock)
        except OSError:
            for sock in listeners:
                sock.close()
            raise
        self._listeners = listeners
        for kind, sock in zip(("command", "kiss"), listeners):
            thread = threading.Thread(target=self._accept, args=(kind, sock),
                                      daemon=True, name="pixelqso-" + kind)
            self._threads.append(thread)
            thread.start()
        self.plugin.log("PixelQSO bridge on 127.0.0.1 command %d / KISS %d" %
                        (self.command_port, self.kiss_port))

    def stop(self):
        self._stopped.set()
        with self._lock:
            sockets = list(self._listeners) + [self._command, self._kiss]
            self._command = None
            self._kiss = None
            self._pending = None
        for sock in sockets:
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        with self._lock:
            threads = list(self._threads)
            self._threads.clear()
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=0.5)

    def _accept(self, kind, listener):
        while not self._stopped.is_set():
            try:
                conn, _addr = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            conn.settimeout(0.5)
            with self._lock:
                old = self._command if kind == "command" else self._kiss
                if kind == "command":
                    self._command = conn
                    self._opened_call = None
                    self._mode = "ragtime_broadcast"
                else:
                    self._kiss = conn
                    self._generation += 1
                generation = self._generation
            # All pending/busy state belongs to the plugin event loop. Socket
            # reader threads only change socket handles and generation tokens.
            if kind == "kiss":
                self.plugin.call_soon(self._kiss_reset, generation)
            else:
                self.plugin.call_soon(self._command_reset, conn)
            if old is not None:
                try:
                    old.close()
                except OSError:
                    pass
            thread = threading.Thread(
                target=self._commands if kind == "command" else self._kiss_frames,
                args=(conn, generation) if kind == "kiss" else (conn,),
                daemon=True, name="pixelqso-client-" + kind)
            with self._lock:
                self._threads = [t for t in self._threads if t.is_alive()]
                self._threads.append(thread)
            thread.start()

    def _kiss_reset(self, generation):
        # Runs on the plugin thread, never on a KISS socket thread. Old
        # disconnects must not clear a newer client's pending transfer.
        with self._lock:
            if generation != self._generation:
                return
        self._pending = None
        self._mark_busy(False)
        self._activity("link", "", b"")

    def _command_reset(self, conn):
        with self._lock:
            if conn is not self._command:
                return
        if self._pending is not None:
            self._fail("PixelQSO command client changed during a transfer")
        else:
            self._mark_busy(False)
        self._activity("link", "", b"")

    def _send_bytes(self, conn, data):
        if conn is None:
            return False
        try:
            with self._lock:
                command_socket = conn is self._command
            if command_socket:
                # Command responses and asynchronous BUSY status lines share
                # one TCP stream; bytes must never interleave.
                with self._command_write_lock:
                    conn.sendall(data)
            else:
                conn.sendall(data)
            return True
        except OSError:
            return False

    def _status(self, line):
        with self._lock:
            conn = self._command
        self._send_bytes(conn, line.encode("ascii", "replace") + b"\r")

    def _mark_busy(self, busy):
        if self._busy != busy:
            self._busy = busy
            self._status("BUSY ON" if busy else "BUSY OFF")

    def _commands(self, conn):
        buf = bytearray()
        try:
            while not self._stopped.is_set():
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                buf.extend(data)
                if len(buf) > MAX_COMMAND:
                    break
                while b"\r" in buf:
                    line, _, tail = buf.partition(b"\r")
                    buf = bytearray(tail)
                    try:
                        request = line.decode("ascii").strip()
                    except UnicodeDecodeError:
                        request = ""
                    response = self._command_request(request)
                    if not self._send_bytes(conn, response.encode("ascii") + b"\r"):
                        return
        except OSError:
            pass
        finally:
            with self._lock:
                if self._command is conn:
                    self._command = None
                    self._opened_call = None
            try:
                conn.close()
            except OSError:
                pass
            self.plugin.call_soon(self._activity, "link", "", b"")

    def _command_request(self, request):
        if request == "VERSION":
            return "VERSION Data2G Ragtime-PixelQSO-bridge/0.1"
        if request == "PIXELQSO OPERATOR ACTIVE":
            # Only an explicit manual action in the PixelQSO UI sends this
            # command; automatic cardcasting must never count as presence.
            self.plugin.call_soon(self.plugin.operator_active)
            return "OK"
        if request == "MODES":
            return "\r".join(
                "MODE %s %d %d %d %.1f %.1f" % ((name,) + values)
                for name, values in MODES.items()) + "\rOK"
        match = OPEN.fullmatch(request)
        if match:
            requested = match.group(1)
            configured = self.plugin.call.upper()
            if not requested or not CALL.fullmatch(requested) or requested != configured:
                self.plugin.log("BCAST OPEN refused: PixelQSO and Ragtime callsigns must match")
                return "WRONG"
            with self._lock:
                self._opened_call = requested
            return "BCAST PORT 1"
        match = MODE.fullmatch(request)
        if match:
            with self._lock:
                if self._opened_call is not None and match.group(1) in MODES:
                    self._mode = match.group(1)
                    return "OK"
            return "WRONG"
        if CLOSE.fullmatch(request):
            with self._lock:
                self._opened_call = None
            return "OK"
        return "WRONG"

    def _kiss_frames(self, conn, generation):
        decoder = KissParser()
        try:
            while not self._stopped.is_set():
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                for port, command, payload in decoder.feed(data):
                    if port != PORT or command != KISS_ACKMODE or len(payload) < 3:
                        continue
                    with self._lock:
                        if self._kiss is not conn or self._ingress_count >= 8:
                            self.plugin.log("PixelQSO KISS ingress full; closing link")
                            return
                        self._ingress_count += 1
                    self.plugin.call_soon(self._enqueue, generation, payload[:2], payload[2:])
        except OSError:
            pass
        finally:
            reset_generation = None
            with self._lock:
                if self._kiss is conn:
                    self._kiss = None
                    self._generation += 1
                    reset_generation = self._generation
            if reset_generation is not None:
                self.plugin.call_soon(self._kiss_reset, reset_generation)
            try:
                conn.close()
            except OSError:
                pass
            self.plugin.call_soon(self._activity, "link", "", b"")

    def _enqueue(self, generation, tag, payload):
        # Always invoked on the plugin's thread, never a socket reader.
        with self._lock:
            self._ingress_count -= 1
            if generation != self._generation or self._kiss is None:
                return
            if self._pending is not None:
                self._fail("PixelQSO sent a second frame before its first ACK")
                return
            opened, mode = self._opened_call, self._mode
        if not opened or opened != self.plugin.call.upper():
            self._fail("PixelQSO/Ragtime callsign mismatch or broadcast group not open")
            return
        path = "session" if mode == "ragtime_session" else "broadcast"
        if path == "session" and not (self.plugin.transport.session_up and
                                     self.plugin.partner_has_app is True):
            self._fail("Ragtime session mode requires an active ragchew with PixelQSO")
            return
        notice = (first_fragment_notice(payload)
                  if path == "broadcast" and (self.legacy_wire or
                     not getattr(self.plugin, "has_cards", False))
                  else None)
        try:
            if path == "broadcast" and not self.legacy_wire:
                parts = segment_v1(
                    payload, self.plugin.call,
                    budgeted_room(self.plugin, notice=notice, path=path),
                    budgeted_room(self.plugin, path=path))
            else:
                parts = [(payload, self.for_air(payload, path))]
        except (ValueError, TypeError) as exc:
            self._fail("PixelQSO cannot fit a slow-mode App fragment: %s" % exc)
            return
        if not parts or len(parts[0][1]) > self.plugin.room(path, notice):
            self._fail("PixelQSO frame exceeds Ragtime's current plugin limit")
            return
        self._next_ticket += 1
        ticket = self._next_ticket
        self._pending = {"generation": generation, "ticket": ticket,
                         "tag": tag, "payload": payload, "parts": parts, "index": 0,
                         "notice": notice,
                         "path": path, "partner": self.plugin.partner if path == "session" else None,
                         "since": self.plugin._clock(),
                         "max_wait": max(MAX_WAIT_S, (len(parts) + 1) * 600)}
        self._mark_busy(True)
        self._activity("tx", self.plugin.call, payload, path)
        # Ragtime may budget-throttle or hold a message for several minutes.
        self.plugin.after(self._pending["max_wait"], self._expire, ticket)
        # PixelQSO's automatic cardcasting must NOT manufacture operator
        # presence. Ragtime's away/automatic-station safeguards remain in force.
        # Keep its Data2G GUI informed while airtime budget or channel holds
        # delay transmission: BUSY ON renews PixelQSO's host-ACK timer.
        self.plugin.after(10, self._heartbeat_busy, ticket)
        self._submit()

    def _submit(self, ticket=None):
        pending = self._pending
        if (pending is None or (ticket is not None and pending["ticket"] != ticket)
                or pending.get("sending")):
            return
        if (pending["path"] == "session" and
                (not self.plugin.transport.session_up or
                 self.plugin.partner != pending["partner"] or
                 self.plugin.partner_has_app is not True)):
            self._fail("Ragtime partner/session changed before PixelQSO frame transmission")
            return
        index = pending["index"]
        air = pending["parts"][index][1]
        notice = pending["notice"] if index == 0 else None
        if len(air) > self.plugin.room(pending["path"], notice):
            self._fail("Ragtime App frame limit changed before PixelQSO transmission")
            return
        pending["sending"] = True
        current_ticket = pending["ticket"]
        try:
            self.plugin.send(air, path=pending["path"],
                             notice=notice, start=(index == 0),
                             on_state=lambda out: self._sent_state(current_ticket, index, out))
        except Exception as exc:
            self._fail("Ragtime send failed: %s" % exc)

    def _sent_state(self, ticket, index, out):
        pending = self._pending
        if (pending is None or pending["ticket"] != ticket
                or pending["index"] != index):
            return
        if out.state in ("accepted", "queued"):
            self._activity(
                "wait", self.plugin.call,
                "PixelQSO subfragment %d/%d: %s" % (
                    index + 1, len(pending["parts"]), status_for_ragtime(out)))
        if out.state == "transmitted":
            pending["index"] += 1
            if pending["index"] < len(pending["parts"]):
                pending["sending"] = False
                self._submit(ticket)
                return
            # The original editor's KISS ACK is emitted only after EVERY
            # checked radio subfragment has actually transmitted.
            with self._lock:
                conn = self._kiss if pending["generation"] == self._generation else None
            if conn is None or not self._send_bytes(conn, kiss_frame(KISS_ACKMODE, pending["tag"])):
                self._fail("PixelQSO socket unavailable for transmit ACK")
                return
            self._pending = None
            self._mark_busy(False)
            self._activity("sent", self.plugin.call, pending["payload"])
        elif out.state == "rejected":
            if out.retry == "after":
                delay = max(1.0, float(out.after_s or 1.0))
                if self.plugin._clock() - pending["since"] + delay < pending["max_wait"]:
                    pending["sending"] = False
                    self.plugin.after(delay, self._submit, ticket)
                    return
            if out.retry == "when_ready":
                if out.reason in ("no_session", "session_ended"):
                    self._fail("Ragtime session unavailable for PixelQSO frame")
                    return
                pending["sending"] = False
                pending["wait_ready"] = True
                if self.plugin.transport.ready(pending["path"]):
                    # A request can be declined as not_sent despite transport
                    # already being ready; a change event might never arrive.
                    # Retry with a bounded backoff rather than spinning.
                    retries = pending.get("when_ready_retries", 0) + 1
                    pending["when_ready_retries"] = retries
                    delay = min(30.0, float(2 ** min(retries, 5)))
                    if self.plugin._clock() - pending["since"] + delay < pending["max_wait"]:
                        pending["wait_ready"] = False
                        self.plugin.after(delay, self._submit, ticket)
                    else:
                        self._fail("Ragtime PixelQSO retry deadline exceeded")
                return
            self._fail("Ragtime rejected frame (%s)" % (out.reason or "unknown"))

    def transport_changed(self, transport):
        pending = self._pending
        if not pending or not pending.get("wait_ready"):
            return
        if pending["path"] == "session":
            if (not transport.session_up or
                    transport.partner != pending["partner"]):
                self._fail("Ragtime ragchew changed before PixelQSO frame could send")
                return
            if self.plugin.partner_has_app is not True:
                return
        if transport.ready(pending["path"]):
            pending["wait_ready"] = False
            self._submit(pending["ticket"])

    def session_changed(self, state, _partner, _info):
        pending = self._pending
        if pending is not None and pending["path"] == "session" and state == "ended":
            self._fail("Ragtime ragchew ended during PixelQSO transfer")

    def _heartbeat_busy(self, ticket):
        pending = self._pending
        if pending is not None and pending["ticket"] == ticket:
            # Data2G GUI treats BUSY ON as channel access still in progress
            # and gives its pending KISS ACK a longer timeout. No RF is sent.
            self._status("BUSY ON")
            self.plugin.after(10, self._heartbeat_busy, ticket)

    def _expire(self, ticket):
        pending = self._pending
        if pending is not None and pending["ticket"] == ticket:
            self._fail("Ragtime did not transmit the PixelQSO frame within %ds" %
                       pending["max_wait"])

    def _fail(self, message):
        self.plugin.log(message)
        self._pending = None
        self._mark_busy(False)
        self._activity("error", self.plugin.call, message)
        self._status("BCAST ERROR " + message[:90])
        # NEVER fabricate a KISS ACK when the frame was rejected or timed out.
        # Drop the link so PixelQSO reports a transport failure rather than
        # incorrectly counting a radio transmission.
        with self._lock:
            conn = self._kiss
            self._kiss = None
            self._generation += 1
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def heard(self, message):
        """Feed raw PixelQSO bytes into PixelQSO's existing KISS decoder."""
        if not message.data:
            # Ragtime already renders invitation/notice-only App records.
            return
        try:
            payload = from_air(message.data, message.sender)
        except ValueError as exc:
            self.plugin.log("Ignored invalid PixelQSO short App record: %s" % exc)
            return
        self._activity("rx", message.sender, payload, message.path)
        with self._lock:
            conn = self._kiss
            opened = self._opened_call is not None
        if conn is not None and opened:
            self._send_bytes(conn, kiss_frame(KISS_DATA, payload))
