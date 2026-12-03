"""A plugin's end of Ragtime's plugin API, version 1 (docs/PLUGINS.md).

`Plugin` speaks JSON-RPC 2.0 to Ragtime over the process's stdin and
stdout, one message per line. It says hello, answers Ragtime's pings and
shutdown, keeps what Ragtime last said of the link and the station, and
follows each message the plugin sends through its states. The plugin's
own code sees plain Python: bytes, callsigns and callbacks.

Handlers run on one thread: the one that calls `run()` (or `poll()`,
from a loop of the plugin's own). The calls that ask Ragtime for
something (`send`, `request`, the tab calls) may be made from any thread;
their answers come back on the plugin's thread. Another thread hands
other work over with `call_soon()`.

A plugin shows itself in tabs of Ragtime's window (`open_tab`), with
controls from `ui` and a canvas it paints when asked (`on_paint`): it
needs no window toolkit of its own.
"""

import base64
import binascii
import heapq
import itertools
import json
import os
import queue
import sys
import threading
import time

from .tabs import Canvas, Key, Pointer, Theme

API_VERSION = 1

# What one notice may hold, in bytes of UTF-8 (PLUGINS.md, "Sending").
MAX_NOTICE = 48
# What one chat.note may hold, in characters.
MAX_NOTE = 200
# A card's picture, in units a side, and its buttons (PLUGINS.md, "Cards in chat").
MAX_CARD_WIDTH = 480
MAX_CARD_HEIGHT = 360
MAX_CARD_BUTTONS = 4
# A Hand window after a message (PLUGINS.md, "Hands"): its delay in
# seconds, the channels it may ask for, and the largest value a Hand holds.
HANDS_DELAY_MIN_S = 3.0
HANDS_DELAY_MAX_S = 20.0
HANDS_DELAY_S = 5.0
HANDS_CHANNELS = (8, 20, 40)
MAX_HAND_VALUE = 0xFFFFFFFF
HANDS_FIELDS = 4        # what a window takes of a message's room, in bytes

# Ragtime's error codes, beside JSON-RPC's own (PLUGINS.md, "Errors").
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
NOT_STARTED = -32002
API_NOT_SPOKEN = -32003
WRONG_APP = -32004
INTERNAL_ERROR = -32603


class RpcError(Exception):
    """A JSON-RPC error answer: `code`, `message` and maybe `data`."""

    def __init__(self, code, message, data=None):
        super().__init__("%s (%d)" % (message, code))
        self.code = code
        self.message = message
        self.data = data


def b64encode(data):
    return base64.b64encode(bytes(data)).decode("ascii")


def b64decode(text):
    if not isinstance(text, str):
        raise ValueError("base64 must be a string")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as e:
        raise ValueError("not base64: %s" % e)


def menu_item(id, label, needs=None, check=None, items=None):
    """One item for `set_menu`, `set_menu_for` or `set_globus_menu`
    (PLUGINS.md, "The callsign menu"). `needs` is "any", "broadcast" or
    "session", or on the globe's menu "station"; `check`
    makes it a tick box, ticked or not; `items` makes it a submenu."""
    item = {"id": id, "label": label}
    if needs is not None:
        item["needs"] = needs
    if check is not None:
        item["check"] = bool(check)
    if items is not None:
        item["items"] = list(items)
    return item


class Message:
    """An App record for this plugin that Ragtime heard."""

    def __init__(self, params):
        self.raw = params
        self.path = params.get("path", "broadcast")
        self.sender = params.get("from", "")
        self.to = params.get("to")
        self.for_me = bool(params.get("for_me", False))
        self.data = b64decode(params.get("data", ""))
        self.notice = params.get("notice")
        self.start = bool(params.get("start", False))
        self.sealed = bool(params.get("sealed", False))
        self.repaired = bool(params.get("repaired", False))
        self.time = params.get("time")
        self.heard = params.get("heard")
        self.snr = params.get("snr")
        self.locator = params.get("locator")
        # notice.opened only: this was our own send's notice.
        self.ours = bool(params.get("ours", False))
        # A Hand window after its burst, when the sender asked for one.
        h = params.get("hands")
        self.hands = HandsWindow(h) if isinstance(h, dict) else None

    def __repr__(self):
        return "Message(%s from %s to %s, %d bytes)" % (self.path, self.sender, self.to, len(self.data))


class GlobusClick:
    """Where the operator clicked, pointed or right-clicked on Globus
    (PLUGINS.md, "Globus"): `lat` and `lon` in degrees, to 0.01;
    `locator`, the 6-character square there; `mark`, (layer, id) of this
    plugin's own mark there, or None; `station`, the callsign of a
    station's dot there, or None; `shift`, `ctrl`, `alt`, the keys held
    (clicks only). A hover's `off` is True when the pointer left the
    globe, with no place."""

    def __init__(self, params):
        self.raw = params
        self.off = bool(params.get("off", False))
        self.lat = params.get("lat")
        self.lon = params.get("lon")
        self.locator = params.get("locator")
        m = params.get("mark")
        self.mark = (m.get("layer", ""), m.get("id", "")) if isinstance(m, dict) else None
        self.station = params.get("station") or params.get("call") or None
        self.shift = bool(params.get("shift", False))
        self.ctrl = bool(params.get("ctrl", False))
        self.alt = bool(params.get("alt", False))

    def __repr__(self):
        if self.off:
            return "GlobusClick(off)"
        return "GlobusClick(%s %.2f %.2f%s%s)" % (
            self.locator, self.lat or 0.0, self.lon or 0.0,
            " mark %s/%s" % self.mark if self.mark else "",
            " station %s" % self.station if self.station else "")


# A hover is told as a click is, with `off` when the pointer left.
GlobusHover = GlobusClick


class HandsWindow:
    """The Hand window a heard message came with (PLUGINS.md, "Hands"):
    `round` names it, `delay_s` is how long after the burst the Hands go,
    `channels` how many it has. `can_raise` says whether this station may
    answer it with `raise_hand`, within `raise_within_s` of hearing it,
    and `why` why not when it can't."""

    def __init__(self, params):
        self.raw = params
        self.round = int(params.get("round", 0))
        self.delay_s = params.get("delay_s")
        self.channels = params.get("channels")
        self.can_raise = bool(params.get("can_raise", False))
        self.raise_within_s = params.get("raise_within_s")
        self.why = params.get("why")

    def __repr__(self):
        return "HandsWindow(round %d, %s)" % (self.round, "can raise" if self.can_raise else self.why)


class Hand:
    """A Hand heard in a window of ours: `sender` raised it (None when only
    a hash of a call too long for a Hand came, in `hash`) with `value`.
    `outgoing` is the send whose window it was."""

    def __init__(self, params, outgoing=None):
        self.raw = params
        self.id = params.get("id")
        self.round = params.get("round")
        self.sender = params.get("from")
        self.hash = params.get("hash")
        self.value = int(params.get("value", 0))
        self.snr = params.get("snr")
        self.channel = params.get("channel")
        self.late_ms = params.get("late_ms")
        self.outgoing = outgoing

    def __repr__(self):
        return "Hand(%s, %d)" % (self.sender or "#%s" % self.hash, self.value)


class RaisedHand:
    """A Hand of ours answering someone's window, followed as `Outgoing`
    follows a send. `state` is "asking" until Ragtime answers, then
    "waiting" (with the host, in `channel`), and at last "sent", "dropped"
    (the host gave up on it) or "refused" (`reason` says why)."""

    def __init__(self, sender, round, value, on_state):
        self.sender = sender
        self.round = round
        self.value = value
        self.on_state = on_state
        self.state = "asking"
        self.channel = None
        self.reason = None

    @property
    def done(self):
        return self.state in ("sent", "dropped", "refused")

    def __repr__(self):
        return "RaisedHand(%s round %d, %s)" % (self.sender, self.round, self.state)


class Transport:
    """What Ragtime last said of the link (the `transport` notification)."""

    def __init__(self, params=None):
        self.raw = params or {}
        b = self.raw.get("broadcast") or {}
        s = self.raw.get("session") or {}
        budget = self.raw.get("budget") or {}
        self.host_up = self.raw.get("host") == "up"
        self.broadcast_ready = bool(b.get("ready", False))
        self.broadcast_held = b.get("held")
        self.mode = b.get("mode")
        self.session_up = bool(s.get("up", False))
        self.partner = s.get("partner")
        self.session_ready = bool(s.get("ready", False))
        self.session_held = s.get("held")
        self.seconds_left = budget.get("seconds_left")
        self.window_s = budget.get("window_s")
        self.bytes_per_s = budget.get("bytes_per_s")   # at the gear in use; None when unknown

    def ready(self, path):
        """Would a message on `path` ("broadcast" or "session") go now?"""
        return self.session_ready if path == "session" else self.broadcast_ready

    def held(self, path):
        return self.session_held if path == "session" else self.broadcast_held

    def __repr__(self):
        return "Transport(%r)" % (self.raw,)


class Outgoing:
    """One message the plugin sent, followed through its states.

    `state` is "sending" until Ragtime answers, then "accepted", "queued",
    "transmitted", "sealed" (sent sealed on D2G: its seal has gone),
    "delivered" (ragchew only) or "rejected". A send with a Hand window
    (`hands`) also gets the Hands heard in it (`hands_heard`, `on_hand`)
    and then how the window ended (`hands_outcome`, `on_hands_end`). `lost` is set when a ragchew
    ended with it transmitted and never delivered. Once transmitted,
    `time` is when it went and `made` the time in its record's header, as
    the far end hears it.
    """

    def __init__(self, path, to, data, notice, start, on_state, sealed=False, hands=None, on_hand=None,
                 on_hands_end=None):
        self.path = path
        self.to = to
        self.data = data
        self.notice = notice
        self.start = start
        self.sealed = sealed and path == "broadcast"
        self.on_state = on_state
        self.id = None
        self.state = "sending"
        self.why = None
        self.held = None
        self.reason = None
        self.retry = None
        self.after_s = None
        self.time = None
        self.made = None
        self.lost = False
        # A Hand window after it (PLUGINS.md, "Hands"): what was asked, the
        # Hands heard in it, and how it ended ("done", "no_window",
        # "lost", "not_sent"; None while it may still come).
        self.hands = hands
        self.on_hand = on_hand
        self.on_hands_end = on_hands_end
        self.round = None
        self.hands_heard = []
        self.hands_outcome = None
        self.hands_short_ms = None

    @property
    def rejected(self):
        return self.state == "rejected"

    @property
    def gone(self):
        """It went on the air (it may still be delivered, or sealed)."""
        return self.state in ("transmitted", "sealed", "delivered")

    @property
    def done(self):
        """Nothing more will happen to it."""
        if self.state in ("rejected", "delivered", "sealed") or self.lost:
            return True
        return self.state == "transmitted" and self.path == "broadcast" and not self.sealed

    def _apply(self, params):
        self.state = params.get("state", self.state)
        self.why = params.get("why") if self.state == "queued" else None
        self.held = params.get("held") if self.state == "queued" else None
        if self.state == "transmitted":
            self.time = params.get("time")
            self.made = params.get("made")
        if self.state == "rejected" or "reason" in params:
            self.reason = params.get("reason")
            self.retry = params.get("retry")
        self.after_s = params.get("after_s")

    def __repr__(self):
        return "Outgoing(id=%s, %s, %s)" % (self.id, self.path, self.state)


class Timer:
    """A callback due later, from `Plugin.after`. `cancel()` stops it."""

    def __init__(self, due, fn):
        self.due = due
        self.fn = fn
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _StdioWire:
    """The real wire: Ragtime's lines on stdin, ours on stdout.

    The plugin's stdout belongs to the wire, so anything else printed
    there would break it: stdout's file descriptor is moved aside for the
    wire, and descriptor 1 and `sys.stdout` then go to stderr, the
    plugin's log."""

    def __init__(self):
        try:
            sys.stdout.flush()
            fd = os.dup(1)
            os.dup2(2, 1)
            self._out = os.fdopen(fd, "wb", buffering=0)
        except (OSError, ValueError, AttributeError):
            self._out = sys.stdout.buffer
        sys.stdout = sys.stderr

    def start(self, deliver):
        # Read the descriptor itself, not sys.stdin's buffer: a thread
        # blocked in a buffered read would stop the interpreter exiting.
        try:
            fd = sys.stdin.fileno()
        except (OSError, ValueError, AttributeError):
            fd = 0

        def read():
            pending = b""
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    if pending:
                        deliver(pending)
                    deliver(None)
                    return
                pending += chunk
                while True:
                    end = pending.find(b"\n")
                    if end < 0:
                        break
                    deliver(pending[:end + 1])
                    pending = pending[end + 1:]

        threading.Thread(target=read, name="ragtime-plugin-stdin", daemon=True).start()

    def write(self, line):
        self._out.write(line)
        try:
            self._out.flush()
        except OSError:
            pass


class Plugin:
    """A Ragtime plugin. Make one, give it handlers, then `run()` it::

        plugin = Plugin(app=0xF000, name="Hello", version="1.0")

        @plugin.on_menu
        def menu(item, call, source):
            plugin.send(b"hi", to=call, notice="says hello")

        raise SystemExit(plugin.run())

    Handlers (each a decorator; several may be given for one event):

    - `on_ready()`: hello is answered; `call`, `max_data` and the rest
      are known, and the plugin may send.
    - `on_message(message)`: a `Message` for this app was heard.
    - `on_transport(transport)`: the link changed (`Transport`).
    - `on_session(state, partner, info)`: a ragchew "started" or
      "ended"; `info` is the notification's params (has_app, reason,
      undelivered).
    - `on_menu(item, call, source)`: the operator picked an item.
    - `on_window_raise()`: the operator picked Show (the plugin's
      submenu): show the plugin's tab, opening it if it isn't open.
    - `on_station(call, locator)`: this station's callsign or locator
      changed.
    - `on_limits(max_data)`: the most a message may hold changed, or
      whether it may send sealed (`seals`) or use Hands (`hands`).
    - `on_theme(theme)`: Ragtime went light or dark (`Theme`, also
      `plugin.theme`). Every layer painted is asked for again after it.
    - `on_shutdown()`: Ragtime is stopping the plugin, or went away.

    Hands (docs/PLUGINS.md, "Hands"):

    - `on_hand(hand)`: a `Hand` was heard in the window after one of our
      sends (`send(..., hands=True)`).
    - `on_hands_end(outgoing)`: that window is over;
      `outgoing.hands_outcome` says how, `outgoing.hands_heard` holds
      what came.
    - `on_hand_raised(raised)`: a Hand of ours (`raise_hand`) went, or
      didn't (`RaisedHand`).

    Tabs (docs/PLUGINS.md, "Tabs"):

    - `on_paint(canvas)`: draw one layer of a tab's canvas on the
      `Canvas` given (`canvas.tab`, `canvas.layer`, its size). Ragtime asks
      when the layer is first shown, when it changes size and after
      `refresh()`, and draws nothing of its own.
    - `on_pointer(pointer)`: the mouse on a canvas (`Pointer`).
    - `on_key(key)`: a key on a canvas whose `keys` is on (`Key`).
    - `on_control(tab, control, value, what)`: the operator used a control
      (`ui`): its id, its value, and for an entry, a slider or a list what
      happened ("done", "change", "pick", "open"; "" otherwise).
    - `on_tab_closed(tab)`: the operator closed the tab.
    """

    def __init__(self, app, name, version, max_data=None, wire=None, clock=None, commit=None):
        self.app = int(app)
        self.name = name
        self.version = version
        self.commit = commit            # the git commit it was built from, if it knows
        self.requested_max_data = max_data
        self._wire = wire
        self._clock = clock or time.monotonic
        self._inbox = queue.Queue()
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending = {}              # our request id -> (on_result, on_error)
        self._outgoing = {}             # Ragtime's message id -> Outgoing
        self._early = {}                # send.state for an id not yet answered
        self._timers = []
        self._timer_order = itertools.count()
        self._handlers = {}
        self._stop_hooks = []
        self._started = False
        self.running = False
        self.ready = False
        self.failed = None
        self.api = None
        self.ragtime_version = None
        self.call = ""
        self.locator = ""
        self.max_data = {"broadcast": 0, "session": 0}
        self.seals = False          # it may send sealed: hello's answer and limits say
        self.hands = False          # it may use Hands: hello's answer and limits say
        self._windows = {}          # Ragtime's message id -> Outgoing with a Hand window to come
        self._raised = {}           # (sender, round) -> RaisedHand not yet done
        self.transport = Transport()
        self.partner = None
        self.partner_has_app = None
        self.has_tabs = False       # this Ragtime shows plugins' tabs: hello's answer says
        self.has_cards = False      # and cards in chat (chat.card)
        self.has_globus = False     # and layers, clicks, hover and a menu on Globus
        self.theme = Theme()        # light or dark: hello's answer and theme.changed say
        self.open_tabs = set()      # tabs opened and not closed since
        self.plugin_dir = os.environ.get("RAGTIME_PLUGIN_DIR") or os.getcwd()
        self.data_dir = os.environ.get("RAGTIME_DATA_DIR")

    # --- Handlers ---------------------------------------------------------

    def _register(self, event, fn):
        self._handlers.setdefault(event, []).append(fn)
        return fn

    def on_ready(self, fn):
        return self._register("ready", fn)

    def on_message(self, fn):
        return self._register("message", fn)

    def on_transport(self, fn):
        return self._register("transport", fn)

    def on_session(self, fn):
        return self._register("session", fn)

    def on_menu(self, fn):
        return self._register("menu", fn)

    def on_window_raise(self, fn):
        return self._register("window_raise", fn)

    def on_station(self, fn):
        return self._register("station", fn)

    def on_limits(self, fn):
        return self._register("limits", fn)

    def on_theme(self, fn):
        return self._register("theme", fn)

    def on_shutdown(self, fn):
        return self._register("shutdown", fn)

    def on_paint(self, fn):
        return self._register("paint", fn)

    def on_pointer(self, fn):
        return self._register("pointer", fn)

    def on_key(self, fn):
        return self._register("key", fn)

    def on_control(self, fn):
        return self._register("control", fn)

    def on_tab_closed(self, fn):
        return self._register("tab_closed", fn)

    def on_notice_opened(self, fn):
        """The operator clicked this plugin's name on one of its notice
        lines in a chat: fn(message) gets the record's bytes (a Message,
        with `ours` set for our own send's), to show what the line is
        about, in a tab."""
        return self._register("notice_opened", fn)

    def on_hand(self, fn):
        """fn(hand): a Hand heard in a window of ours (`Hand`)."""
        return self._register("hand", fn)

    def on_hands_end(self, fn):
        """fn(outgoing): the window after one of our sends is over."""
        return self._register("hands_end", fn)

    def on_hand_raised(self, fn):
        """fn(raised): a Hand of ours went, or didn't (`RaisedHand`)."""
        return self._register("hand_raised", fn)

    def on_card_clicked(self, fn):
        """The operator clicked one of this plugin's cards in a chat:
        fn(tab, id, button), `button` "" for the picture, else the
        button's id."""
        return self._register("card_clicked", fn)

    def on_globus_click(self, fn):
        """fn(click): a click on Globus (a `GlobusClick`), while this
        plugin listens (`globus_listen`, or a layer with clicks=True)."""
        return self._register("globus_click", fn)

    def on_globus_hover(self, fn):
        """fn(hover): the pointer over Globus moved onto something new
        (a `GlobusClick`, `off` when it left), after
        `globus_listen(hover=True)`."""
        return self._register("globus_hover", fn)

    def on_globus_menu(self, fn):
        """fn(item, click): an item of `set_globus_menu` picked on the
        globe's menu, with where it was opened (a `GlobusClick`). With no
        handler here, `on_menu`'s handlers hear it, from "globus"."""
        return self._register("globus_menu", fn)

    def _fire(self, event, *args):
        for fn in list(self._handlers.get(event, ())):
            try:
                fn(*args)
            except Exception as e:      # a handler's mistake mustn't stop the plugin
                self._report(event, e)

    def _report(self, where, e):
        import traceback

        self.log("error in %s handler: %r" % (where, e))
        traceback.print_exc(file=sys.stderr)

    # --- Running ----------------------------------------------------------

    def start(self, wire=None):
        """Open the wire and say hello. `run()` and `poll()` call this;
        tests hand in a wire of their own (`FakeRagtime`)."""
        if self._started:
            return
        self._started = True
        self.running = True
        if wire is not None:
            self._wire = wire
        if self._wire is None:
            self._wire = _StdioWire()
        self._wire.start(self._inbox.put)
        params = {"api": API_VERSION, "app": self.app, "name": self.name, "version": self.version}
        if self.requested_max_data is not None:
            params["max_data"] = int(self.requested_max_data)
        if self.commit:
            params["commit"] = self.commit
        self.request("hello", params, self._hello_answered, self._hello_failed, before_ready=True)

    def run(self):
        """Run until Ragtime stops the plugin. Returns an exit status: 0,
        or 1 when hello was refused."""
        self.start()
        while self.running:
            self._step(self._wait_time())
        return 1 if self.failed else 0

    def poll(self, timeout=0.0):
        """Handle what has come and the timers that are due, waiting up to
        `timeout` seconds for something. For a GUI's own loop. Returns
        False once the plugin has stopped."""
        if not self._started:
            self.start()
        if self.running:
            self._step(min(timeout, self._wait_time()) if timeout else 0.0)
        return self.running

    def stop(self):
        """Stop running, as after Ragtime's shutdown."""
        if not self.running:
            return
        self.running = False
        self._fire("shutdown")
        for hook in self._stop_hooks:
            try:
                hook()
            except Exception:
                pass

    def call_soon(self, fn, *args):
        """Run `fn(*args)` on the plugin's thread, soon. Safe from any
        thread."""
        self._inbox.put(("call", fn, args))

    def after(self, seconds, fn, *args):
        """Run `fn(*args)` on the plugin's thread in `seconds`."""
        t = Timer(self._clock() + max(0.0, seconds), lambda: fn(*args))
        heapq.heappush(self._timers, (t.due, next(self._timer_order), t))
        return t

    def log(self, *words):
        """A line in the plugin's log (stderr), which Ragtime keeps."""
        print(*words, file=sys.stderr, flush=True)

    def _wait_time(self):
        while self._timers and self._timers[0][2].cancelled:
            heapq.heappop(self._timers)
        if not self._timers:
            return 1.0
        return max(0.0, min(1.0, self._timers[0][0] - self._clock()))

    def _step(self, timeout):
        """One turn: what came, then the timers due. True if anything
        happened."""
        did = False
        try:
            item = self._inbox.get(timeout=timeout) if timeout > 0 else self._inbox.get_nowait()
            while True:
                did = True
                self._take(item)
                if not self.running:
                    return did
                item = self._inbox.get_nowait()
        except queue.Empty:
            pass
        now = self._clock()
        while self.running and self._timers and self._timers[0][0] <= now:
            _, _, t = heapq.heappop(self._timers)
            if t.cancelled:
                continue
            did = True
            try:
                t.fn()
            except Exception as e:
                self._report("timer", e)
        return did

    def _take(self, item):
        if item is None:                # Ragtime closed our stdin
            self.stop()
            return
        if isinstance(item, tuple):
            _, fn, args = item
            try:
                fn(*args)
            except Exception as e:
                self._report("call_soon", e)
            return
        if isinstance(item, (bytes, bytearray)):
            item = item.decode("utf-8", "replace")
        if isinstance(item, str):
            item = item.strip()
            if not item:
                return
            try:
                item = json.loads(item)
            except ValueError:
                self.log("ignored a line from Ragtime that isn't JSON: %r" % item[:80])
                return
        if not isinstance(item, dict):
            return
        if "method" in item:
            if "id" in item and item["id"] is not None:
                self._request_from_ragtime(item)
            else:
                self._notification(item.get("method"), item.get("params") or {})
        elif "id" in item:
            self._answer(item)

    # --- The wire ---------------------------------------------------------

    @staticmethod
    def _line(obj):
        return (json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")

    def _write(self, obj):
        line = self._line(obj)
        with self._lock:
            self._wire.write(line)

    def request(self, method, params=None, on_result=None, on_error=None, before_ready=False):
        """Send Ragtime a request. `on_result(result)` gets the answer,
        `on_error(RpcError)` a refusal (logged when none is given), both
        on the plugin's thread. Safe from any thread."""
        if not before_ready and not self.ready:
            raise RuntimeError("Ragtime hasn't answered hello yet: wait for on_ready")
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        with self._lock:
            rid = next(self._ids)
            msg["id"] = rid
            self._pending[rid] = (on_result, on_error, method)
            line = self._line(msg)
            self._wire.write(line)
        return rid

    def notify(self, method, params=None):
        """Send Ragtime a notification: no answer comes. Safe from any
        thread."""
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    def _answer(self, item):
        with self._lock:
            entry = self._pending.pop(item.get("id"), None)
        if entry is None:
            return
        on_result, on_error, method = entry
        if "error" in item:
            err = item.get("error") or {}
            e = RpcError(err.get("code", 0), err.get("message", ""), err.get("data"))
            if on_error is not None:
                on_error(e)
            else:
                self.log("Ragtime refused %s: %s" % (method, e))
        elif on_result is not None:
            on_result(item.get("result"))

    def _reply(self, rid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": rid}
        if error is not None:
            msg["error"] = {"code": error[0], "message": error[1]}
        else:
            msg["result"] = {} if result is None else result
        self._write(msg)

    def _request_from_ragtime(self, item):
        method = item.get("method")
        if method == "ping":
            self._reply(item["id"])
        elif method == "shutdown":
            self._reply(item["id"])
            self.stop()
        elif method == "tab.paint":
            self._paint(item)
        else:
            self._reply(item["id"], error=(METHOD_NOT_FOUND, "no such method: %s" % method))

    def _paint(self, item):
        p = item.get("params") or {}
        theme = Theme(p["theme"]) if isinstance(p.get("theme"), dict) else self.theme
        canvas = Canvas(p.get("tab", ""), p.get("layer", "main"), p.get("width", 0), p.get("height", 0),
                        p.get("scale", 1.0), theme)
        for fn in list(self._handlers.get("paint", ())):
            try:
                fn(canvas)
            except Exception as e:
                self._report("paint", e)
                self._reply(item["id"], error=(INTERNAL_ERROR, "paint failed: %r" % (e,)))
                return
        self._reply(item["id"], {"ops": canvas.ops})

    # --- hello ------------------------------------------------------------

    def _hello_answered(self, result):
        result = result or {}
        self.api = result.get("api")
        self.ragtime_version = result.get("ragtime")
        self.call = result.get("call", "")
        self.locator = result.get("locator", "")
        self._set_max_data(result.get("max_data"))
        self.seals = bool(result.get("seals", False))
        self.hands = bool(result.get("hands", False))
        self.has_tabs = bool(result.get("tabs", False))
        self.has_cards = bool(result.get("cards", False))
        self.has_globus = bool(result.get("globus", False))
        if isinstance(result.get("theme"), dict):
            self.theme = Theme(result["theme"])
        self.ready = True
        self._fire("ready")

    def _hello_failed(self, e):
        self.failed = e
        self.log("Ragtime refused hello: %s" % e)
        self.stop()

    def _set_max_data(self, m):
        if isinstance(m, dict):
            self.max_data = {"broadcast": int(m.get("broadcast", 0)), "session": int(m.get("session", 0))}

    # --- Notifications ----------------------------------------------------

    def _notification(self, method, p):
        if method == "transport":
            self.transport = Transport(p)
            self._fire("transport", self.transport)
        elif method == "limits":
            self._set_max_data(p.get("max_data"))
            if "seals" in p:
                self.seals = bool(p.get("seals"))
            if "hands" in p:
                self.hands = bool(p.get("hands"))
            self._fire("limits", self.max_data)
        elif method == "station":
            self.call = p.get("call", self.call)
            self.locator = p.get("locator", self.locator)
            self._fire("station", self.call, self.locator)
        elif method == "theme.changed":
            self.theme = Theme(p.get("theme"))
            self._fire("theme", self.theme)
        elif method == "message":
            try:
                m = Message(p)
            except ValueError as e:
                self.log("ignored a message with bad data: %s" % e)
                return
            self._fire("message", m)
        elif method == "notice.opened":
            try:
                m = Message(p)
            except ValueError as e:
                self.log("ignored an opened notice with bad data: %s" % e)
                return
            self._fire("notice_opened", m)
        elif method == "card.clicked":
            self._fire("card_clicked", p.get("tab", ""), p.get("id", ""), p.get("button", ""))
        elif method == "send.state":
            self._send_state(p)
        elif method == "hands.heard":
            self._hand_heard(p)
        elif method == "hands.end":
            self._hands_end(p)
        elif method == "hands.raised":
            self._hand_raised(p)
        elif method == "session":
            self._session(p)
        elif method == "menu.invoked":
            if p.get("from") == "globus" and "lat" in p and self._handlers.get("globus_menu"):
                self._fire("globus_menu", p.get("item", ""), GlobusClick(p))
            else:
                self._fire("menu", p.get("item", ""), p.get("call", ""), p.get("from", "other"))
        elif method == "globus.clicked":
            self._fire("globus_click", GlobusClick(p))
        elif method == "globus.hover":
            self._fire("globus_hover", GlobusClick(p))
        elif method == "window.raise":
            self._fire("window_raise")
        elif method == "tab.pointer":
            self._fire("pointer", Pointer(p))
        elif method == "tab.key":
            self._fire("key", Key(p))
        elif method == "tab.control":
            self._fire("control", p.get("tab", ""), p.get("control", ""), p.get("value"), p.get("what", ""))
        elif method == "tab.closed":
            self.open_tabs.discard(p.get("tab"))
            self._fire("tab_closed", p.get("tab", ""))
        # Anything else is from a later API version: ignored.

    def _send_state(self, p):
        out = self._outgoing.get(p.get("id"))
        if out is None:
            self._early.setdefault(p.get("id"), []).append(p)
            return
        out._apply(p)
        self._changed(out)

    def _changed(self, out):
        if out.done:
            self._outgoing.pop(out.id, None)
        if out.hands is not None and out.state == "rejected":
            self._windows.pop(out.id, None)
        if out.on_state is not None:
            try:
                out.on_state(out)
            except Exception as e:
                self._report("send state", e)

    def _hand_heard(self, p):
        out = self._windows.get(p.get("id"))
        hand = Hand(p, out)
        if out is not None:
            if out.round is None:
                out.round = hand.round
            out.hands_heard.append(hand)
            if out.on_hand is not None:
                try:
                    out.on_hand(hand)
                except Exception as e:
                    self._report("hand", e)
        self._fire("hand", hand)

    def _hands_end(self, p):
        out = self._windows.pop(p.get("id"), None)
        if out is None:
            return
        out.round = p.get("round", out.round)
        out.hands_outcome = p.get("outcome", "done")
        out.hands_short_ms = p.get("short_ms")
        if out.on_hands_end is not None:
            try:
                out.on_hands_end(out)
            except Exception as e:
                self._report("hands end", e)
        self._fire("hands_end", out)

    def _hand_raised(self, p):
        key = (p.get("from"), p.get("round"))
        raised = self._raised.pop(key, None)
        if raised is None:
            raised = RaisedHand(p.get("from"), p.get("round"), None, None)
        raised.state = p.get("state", "sent")
        if p.get("channel") is not None:
            raised.channel = p.get("channel")
        self._raised_changed(raised)

    def _raised_changed(self, raised):
        if raised.on_state is not None:
            try:
                raised.on_state(raised)
            except Exception as e:
                self._report("hand state", e)
        if raised.done:
            self._fire("hand_raised", raised)

    def _session(self, p):
        state = p.get("state")
        partner = p.get("partner")
        if state == "started":
            self.partner = partner
            self.partner_has_app = p.get("has_app")
        elif state == "ended":
            self.partner = None
            self.partner_has_app = None
            for mid in p.get("undelivered") or ():
                out = self._outgoing.get(mid)
                if out is not None:
                    out.lost = True
                    self._changed(out)
        self._fire("session", state, partner, p)

    # --- What the plugin asks of Ragtime ----------------------------------

    def send(self, data=b"", path="broadcast", to=None, notice=None, start=False, on_state=None, sealed=False,
             ride_s=0, hands=None, on_hand=None, on_hands_end=None):
        """Send `data` (bytes) on D2G ("broadcast") or in the ragchew
        ("session"). Returns an `Outgoing`; `on_state(outgoing)` is called
        each time its state changes. `sealed=True` seals it on D2G, when
        `seals` says this plugin may (docs/PLUGINS.md, "Sealed sends").
        `ride_s` (D2G, unsealed, up to 600) lets it wait that long for a
        burst going anyway, a chat line or another message, before it goes
        on its own.

        `hands` (D2G, unsealed, when `hands` says this plugin may) asks
        for a Hand window after its burst (docs/PLUGINS.md, "Hands"):
        True, or {"delay_s": 3 to 20, "channels": 8, 20 or 40}. The
        plugins that hear it may answer with `raise_hand`; each Hand
        heard comes to `on_hand(hand)` (and `on_hand` handlers), and the
        window's end to `on_hands_end(outgoing)`."""
        if path not in ("broadcast", "session"):
            raise ValueError('path must be "broadcast" or "session"')
        ask = None
        if hands is not None and hands is not False:
            ask = {} if hands is True else dict(hands)
            unknown = set(ask) - {"delay_s", "channels"}
            if unknown:
                raise ValueError("hands takes delay_s and channels, not %s" % ", ".join(sorted(unknown)))
        data = bytes(data)
        out = Outgoing(path, to, data, notice, bool(start), on_state, sealed=bool(sealed), hands=ask,
                       on_hand=on_hand, on_hands_end=on_hands_end)
        params = {"path": path, "data": b64encode(data)}
        if to:
            params["to"] = to
        if notice:
            params["notice"] = notice
        if start:
            params["start"] = True
        if out.sealed:
            params["sealed"] = True
        if ride_s:
            params["ride_s"] = ride_s
        if ask is not None:
            params["hands"] = ask

        def answered(result):
            result = result or {}
            out.id = result.get("id")
            out._apply(result)
            self._outgoing[out.id] = out
            if ask is not None and not out.rejected:
                self._windows[out.id] = out
            early = self._early.pop(out.id, [])
            self._changed(out)
            for p in early:
                if out.done:
                    break
                out._apply(p)
                self._changed(out)

        def refused(e):
            out.state = "rejected"
            out.reason = "error"
            out.retry = "no"
            self.log("Ragtime refused a send: %s" % e)
            self._changed(out)

        self.request("send", params, answered, refused)
        return out

    def raise_hand(self, message, value=0, on_state=None, round=None):
        """Answer the Hand window a heard message came with (its `hands`)
        with a Hand carrying `value`, 0 to 4294967295 (docs/PLUGINS.md,
        "Hands"). `message` is the `Message`, or the sender's callsign
        with `round` given. Returns a `RaisedHand`; `on_state(raised)` is
        called as it waits and as it goes. Raise within the window's
        `raise_within_s` of hearing it; one Hand a window."""
        if isinstance(message, Message):
            sender = message.sender
            if round is None:
                if message.hands is None:
                    raise ValueError("that message came with no Hand window")
                round = message.hands.round
        else:
            sender = message
        if round is None:
            raise ValueError("raise_hand needs the window's round")
        value = int(value)
        if not 0 <= value <= MAX_HAND_VALUE:
            raise ValueError("a Hand's value is 0 to 4294967295")
        raised = RaisedHand(sender, int(round), value, on_state)

        def answered(result):
            result = result or {}
            raised.state = result.get("state", "refused")
            raised.channel = result.get("channel")
            raised.reason = result.get("reason")
            if raised.state == "waiting":
                self._raised[(raised.sender, raised.round)] = raised
            self._raised_changed(raised)

        def refused(e):
            raised.state = "refused"
            raised.reason = "error"
            self.log("Ragtime refused a Hand: %s" % e)
            self._raised_changed(raised)

        self.request("hands.raise", {"from": sender, "round": raised.round, "value": value}, answered, refused)
        return raised

    def room(self, path="broadcast", notice=None, hands=False):
        """How many bytes of data one message on `path` may carry with
        this notice (and a Hand window, which takes 4)."""
        room = self.max_data.get(path, 0)
        if notice:
            room -= len(notice.encode("utf-8")) + 1
        if hands:
            room -= HANDS_FIELDS
        return max(0, room)

    def get_transport(self, on_result=None):
        def answered(result):
            self.transport = Transport(result)
            if on_result is not None:
                on_result(self.transport)

        self.request("transport.get", None, answered)

    def set_menu(self, items):
        """The items every station's menu gets (`menu_item()` makes them)."""
        self.request("menu.set", {"items": list(items)})

    def set_menu_for(self, call, items):
        """Extra items for one station; an empty list removes them."""
        self.request("menu.set_for", {"call": call, "items": list(items)})

    # --- Globus (PLUGINS.md, "Globus") -------------------------------------

    def globus_layer(self, layer, title, marks, visible=True, clicks=False, on_result=None):
        """Draw a layer of marks on Globus (`ragtime_plugin.globus` makes
        them), or draw it again: what it held before is replaced. At most
        4 layers, 500 marks and 2,000 places in all. `clicks` has this
        plugin hear every click on the globe (`on_globus_click`)."""
        params = {"layer": layer, "title": title, "marks": list(marks), "visible": bool(visible),
                  "clicks": bool(clicks)}
        self.request("globus.layer", params, on_result)

    def globus_remove(self, layer):
        """Take a layer off the globe and out of the Layers list."""
        self.request("globus.remove", {"layer": layer})

    def globus_listen(self, on=True, hover=False):
        """Hear clicks on Globus (`on_globus_click`) and, with hover, the
        pointer over it (`on_globus_hover`)."""
        self.request("globus.listen", {"on": bool(on), "hover": bool(hover)})

    def set_globus_menu(self, items):
        """This plugin's items on the globe's right-click menu (`menu_item`
        makes them; `needs` may also be "station", for a station's dot
        under the pointer). An empty list takes them off."""
        self.request("menu.set_globus", {"items": list(items)})

    def note(self, text, tab="broadcast", call=None):
        """A line in the Broadcast or Session tab, on this station only."""
        params = {"tab": tab, "text": text}
        if call:
            params["call"] = call
        self.request("chat.note", params)

    def card_canvas(self, width, height):
        """A Canvas for a card's picture, `width` by `height` units (at
        most MAX_CARD_WIDTH by MAX_CARD_HEIGHT), drawn on as a tab's layer
        is, in the theme as it stands."""
        return Canvas(None, "card", width, height, theme=self.theme)

    def card(self, text="", tab="broadcast", id=None, call=None, picture=None, background=None, buttons=()):
        """A card in the Broadcast or Session tab, on this station only: a
        line like a note's, with a picture under it (a Canvas from
        `card_canvas`, on `background`, the list's own colour when None)
        and up to four buttons, (id, label) pairs. `id` names the card:
        shown again under it, it replaces the card where it stands, and a
        click on it comes to `on_card_clicked`. Cards with buttons need an
        id."""
        params = {"tab": tab, "text": text}
        if id:
            params["id"] = id
        if call:
            params["call"] = call
        if picture is not None:
            pic = {"width": int(round(picture.width)), "height": int(round(picture.height)), "ops": list(picture.ops)}
            if background is not None:
                pic["background"] = background
            params["picture"] = pic
        if buttons:
            params["buttons"] = [{"id": b[0], "label": b[1]} if isinstance(b, (tuple, list)) else dict(b)
                                 for b in buttons]
        self.request("chat.card", params)

    def request_call(self, call, why="", on_result=None):
        """Ask the operator to call `call` for a ragchew. `on_result` gets
        `(asked, reason)`."""

        def answered(result):
            result = result or {}
            if on_result is not None:
                on_result(bool(result.get("asked")), result.get("reason"))

        self.request("session.request_call", {"call": call, "why": why}, answered)

    def operator_active(self):
        """The operator used the plugin's own window."""
        self.request("operator.active")

    # --- Tabs (docs/PLUGINS.md, "Tabs") -----------------------------------

    @staticmethod
    def _layout(params, title=None, toolbar=None, side=None, bottom=None, status=None, canvas=None, focus=None):
        if title is not None:
            params["title"] = title
        for key, value in (("toolbar", toolbar), ("side", side), ("bottom", bottom)):
            if value is not None:
                params[key] = list(value)
        if status is not None:
            params["status"] = status
        if canvas is not None:
            params["canvas"] = canvas
        if focus is not None:
            params["focus"] = bool(focus)
        return params

    def open_tab(self, tab, title, toolbar=None, side=None, bottom=None, status=None, canvas=None, focus=None,
                 on_result=None, on_error=None):
        """Open a tab in Ragtime's window, after its own, or lay an open one
        out again. `tab` is the plugin's own id for it (letters, digits and
        "-_.:", 32 at most); `toolbar`, `side` and `bottom` are lists of
        controls (`ui`), `status` the line at its foot, `canvas` a
        `ui.canvas()` for a picture the plugin paints. A new tab is shown
        at once unless `focus` is False; an open one is shown only when
        `focus` is True. A plugin may have 8 open."""
        params = self._layout({"tab": tab}, title, toolbar, side, bottom, status, canvas, focus)
        self.open_tabs.add(tab)

        def refused(e):
            self.open_tabs.discard(tab)
            if on_error is not None:
                on_error(e)
            else:
                self.log("Ragtime refused tab %s: %s" % (tab, e))

        self.request("tab.open", params, on_result, refused)

    def update_tab(self, tab, title=None, toolbar=None, side=None, bottom=None, status=None, canvas=None,
                   focus=None):
        """Change what is given of an open tab; the rest stays. Controls
        that keep their shape are changed in place (the operator's typing
        and the list's scrolling stay)."""
        params = self._layout({"tab": tab}, title, toolbar, side, bottom, status, canvas, focus)
        self.request("tab.update", params)

    def close_tab(self, tab):
        self.open_tabs.discard(tab)
        self.request("tab.close", {"tab": tab})

    def refresh(self, tab, *layers):
        """Ask Ragtime to have these layers of the tab's canvas painted
        again (all of them when none are named). Asking again before the
        paint comes is free: Ragtime asks once, for the latest."""
        params = {"tab": tab}
        if layers:
            params["layers"] = list(layers)
        self.notify("tab.refresh", params)

    def set_image(self, image, png, on_result=None):
        """Hand Ragtime a PNG (bytes) to draw with `Canvas.image`, under
        the id `image`; giving the same id again replaces it. 2 MB each,
        16 MB for all of a plugin's."""
        self.request("tab.image", {"image": image, "png": b64encode(png)}, on_result)

    def ask(self, title, fields=(), text="", ok="OK", cancel="Cancel", tab=None, on_answer=None):
        """A form in a small window of Ragtime's (`ui.text_field` and the
        rest). `on_answer(values)` gets {id: value} when the operator
        presses `ok` (a check's value is True or False, the others'
        strings), or None when they cancel. `cancel=None` leaves only the
        one button. Three forms and popups may be up at once."""
        params = {"title": title, "text": text, "fields": list(fields), "ok": ok, "cancel": cancel}
        if tab:
            params["tab"] = tab

        def answered(result):
            result = result or {}
            if on_answer is not None:
                on_answer(None if result.get("cancelled") else (result.get("values") or {}))

        def refused(e):
            self.log("Ragtime refused a form: %s" % e)
            if on_answer is not None:
                on_answer(None)

        self.request("tab.ask", params, answered, refused)

    def confirm(self, text, ok="OK", cancel="Cancel", title="", tab=None, on_answer=None):
        """A yes or no: `on_answer(True)` for `ok`, False for `cancel`."""
        self.ask(title or self.name, text=text, ok=ok, cancel=cancel, tab=tab,
                 on_answer=lambda values: on_answer(values is not None) if on_answer else None)

    def tell(self, text, title="", tab=None):
        """Words with one button."""
        self.ask(title or self.name, text=text, cancel=None, tab=tab)

    def popup(self, items, tab=None, on_pick=None):
        """A popup menu at the pointer (`ui.item`, `ui.separator`).
        `on_pick(id)` gets the item picked, or None."""
        params = {"items": list(items)}
        if tab:
            params["tab"] = tab

        def answered(result):
            if on_pick is not None:
                on_pick((result or {}).get("item"))

        def refused(e):
            self.log("Ragtime refused a popup: %s" % e)
            if on_pick is not None:
                on_pick(None)

        self.request("tab.popup", params, answered, refused)

    def measure(self, texts, size=14, bold=False, italic=False, family=None, on_result=None):
        """How big words come out in a font, as the canvas draws them:
        `on_result([(width, height), ...])`, one for each of `texts` (200 at
        most)."""
        font = {"size": size}
        if bold:
            font["bold"] = True
        if italic:
            font["italic"] = True
        if family:
            font["family"] = family

        def answered(result):
            if on_result is not None:
                on_result([tuple(s) for s in (result or {}).get("sizes", [])])

        self.request("tab.measure", {"font": font, "texts": list(texts)}, answered)

    def bell(self):
        """The system's beep: no, that can't be done."""
        self.notify("tab.bell")
