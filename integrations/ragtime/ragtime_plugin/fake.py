"""A pretend Ragtime for a plugin's tests: no window, no radio, no process.

`FakeRagtime` plays Ragtime's end of the wire (docs/PLUGINS.md) in
memory, as the real one would answer: it answers hello, takes sends and
moves them through their states, keeps the menu and the notes, and lets
a test play the operator (`invoke_menu`, `raise_window`) and the air
(`hear`, `start_session`, `hold`). `pair(a, b)` joins two of them, so
what one transmits the other hears, as two stations on the bench.

It keeps the plugin's tabs as Ragtime would (`tabs`), checks their
controls and the drawing the plugin paints as Ragtime checks them, and
plays the operator on them: `paint` asks for a layer and gives back its
ops, `pointer`, `key`, `control` and `close_tab` use the tab, and forms
and popups wait in `asks` until `answer_ask` or `pick`.

    fake = FakeRagtime(call="AG7EW")
    plugin = make_my_plugin()
    fake.attach(plugin)
    fake.pump()
    fake.invoke_menu("hello", "K7ABC")
    fake.pump()
    assert fake.sent[0].to == "K7ABC"

Nothing runs by itself: `pump()` lets both ends handle what is waiting,
and `advance(seconds)` moves the clock (and the plugin's timers) on.
"""

import hashlib
import json
import re

from .plugin import (
    API_VERSION,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    NOT_STARTED,
    API_NOT_SPOKEN,
    WRONG_APP,
    HANDS_CHANNELS,
    HANDS_DELAY_MAX_S,
    HANDS_DELAY_MIN_S,
    HANDS_DELAY_S,
    HANDS_FIELDS,
    MAX_HAND_VALUE,
    MAX_NOTE,
    MAX_NOTICE,
    b64decode,
    b64encode,
)
from .tabs import Theme
from . import globus

_CALL = re.compile(r"^[A-Z0-9/-]{1,10}$")


def valid_call(call):
    return isinstance(call, str) and bool(_CALL.match(call))


def _plain(text):
    return all(0x20 <= ord(c) != 0x7F for c in text)


# A Hand's own length, and the search either side of it (docs/DATA2G.md,
# "Hands"): a window holds the channel for its delay and these.
HAND_SECONDS = 10.56
HAND_SEARCH_S = 0.6
# A Hand must be with the host this long before its window's Hands go.
RAISE_MARGIN_S = 1.0


def _round_bytes(app, round):
    return bytes([0x02, (app >> 8) & 0xFF, app & 0xFF, (round >> 8) & 0xFF, round & 0xFF])


def hand_channel(call, app, round, channels):
    """The channel `call` raises its Hand in, in a window of `channels`
    for app `app`'s round `round`, as Ragtime picks it (PROTOCOL.md,
    "Plugins' Hands")."""
    if channels <= 0:
        return 0
    d = hashlib.sha256(call.strip().upper().encode("ascii") + _round_bytes(app, round)).digest()
    return int.from_bytes(d[:4], "big") % channels


def hand_tag(caller, app, round):
    """The tag a window of `caller`'s is armed with, and its Hands sent
    under (PROTOCOL.md, "Plugins' Hands")."""
    return hashlib.sha256(caller.strip().upper().encode("ascii") + _round_bytes(app, round)).digest()[4]


class FakeClock:
    """A clock that moves only when told: `monotonic()` for the plugin's
    timers, `wall()` for the Unix times Ragtime would send."""

    def __init__(self, wall=1795905000.0):
        self.now = 0.0
        self.wall_start = float(wall)

    def __call__(self):
        return self.now

    def wall(self):
        return int(self.wall_start + self.now)


class Sent:
    """A message the plugin sent, as the fake took it."""

    def __init__(self, mid, path, to, data, notice, start, sealed=False):
        self.id = mid
        self.path = path
        self.to = to
        self.data = data
        self.notice = notice
        self.start = start
        self.sealed = sealed
        self.state = "accepted"
        self.time = None
        self.made = None
        self.lost = False       # the paired fake didn't hear it (lose_next)
        self.ride_until = None  # waits for a burst going anyway until then
        self.hands = None       # the Hand window asked for: {"delay_s", "channels"}
        self.round = None       # its round, once it went

    def __repr__(self):
        return "Sent(%d, %s to %s, %r, %s)" % (self.id, self.path, self.to, self.data, self.state)


class FakeRagtime:
    """Ragtime's end of one plugin's wire, in memory.

    `call` and `locator` are this station's. `app` (optional) is the app
    number the plugin's manifest would name; a hello with another is
    refused, as Ragtime refuses it. `auto=True` (the default) transmits
    what waits on each `pump()`; `auto=False` leaves that to
    `transmit()`. `seals=True` lets the plugin send sealed, as a manifest
    with "seals": true and the operator's May seal would: a sealed
    message's seal goes `SEAL_AFTER_S` after it, or at `seal()`, and a
    paired fake that lost it (`lose_next`) then hears it mended.

    `hands=True` lets it use Hands, as a manifest with "hands": true and
    the operator's May raise hands would (`hands_here=False` plays a host
    with none). A send with a window goes alone, one window at a time; a
    paired fake hears the window and may answer it with a Hand, which
    goes `delay_s` after the burst and is heard in our window, which ends
    `HAND_SECONDS` and the search after that (or at `end_window()`).
    `hand()` plays a third station's Hand in our window, and `hear(...,
    hands=...)` a third station's window."""

    SEAL_AFTER_S = 60

    VERSION = "0.0-fake"

    def __init__(self, call="AG7EW", locator="CN85pm", app=None, clock=None, auto=True,
                 room_broadcast=229, room_session=4096, seals=False, hands=False, hands_here=True,
                 hand_channels=40):
        self.call = call
        self.locator = locator
        self.app = app
        self.clock = clock or FakeClock()
        self.auto = auto
        self.room = {"broadcast": room_broadcast, "session": room_session}
        self.plugin = None
        self.peer = None
        self.started = False
        self.stopped = False
        self.hello = None
        self.max_data = None

        # The link, as `transport` says it.
        self.host_up = True
        self.held = {"broadcast": None, "session": None}
        self.mode = "n10-r1/2"
        self.partner = None
        self.partner_has_app = None
        self.seconds_left = 60.0
        self.window_s = 600
        self.bytes_per_s = 20.0     # a slow gear's
        self.seals = seals
        self.hands = hands
        self.hands_here = hands_here
        self.hand_channels = hand_channels
        self._lose = 0
        self._round = 0
        self._window = None      # our window open: Sent, round, channels, ends, calls heard
        self._theirs = []        # windows heard: from, app, round, delay_s, channels, at, raised
        self._hand = None        # our Hand with the host: from, round, value, channel, goes
        self.raised = []         # every Hand of ours that went: (from, round, value, channel)

        # What the plugin did.
        self.sent = []          # every Sent, in order
        self.notes = []         # (tab, text, call)
        self.cards = []         # chat.card params as shown; one sent again under its id replaces it
        self.menu = []
        self.menu_for = {}
        # Globus (PLUGINS.md, "Globus"): the plugin's layers, layer id ->
        # globus.layer's params, in the order first drawn; whether it
        # listens for clicks and hover; its items on the globe's menu.
        self.globus_layers = {}
        self.globus_clicks = False
        self.globus_hover_on = False
        self.globus_menu_items = []
        self._hover_key = None
        self.call_requests = []  # (call, why)
        self.active = 0          # operator.active calls
        self.errors = []         # (method, code) of requests refused
        self.answers = {}        # id of a request of ours -> result or error

        # The plugin's tabs, as Ragtime keeps them.
        self.tabs = {}           # tab id -> its layout (the params of tab.open, with updates)
        self.refreshed = []      # (tab, [layers]) asked for by tab.refresh
        self.images = {}         # image id -> PNG bytes
        self.asks = []           # FakeAsk: forms and popups up, unanswered
        self.bells = 0
        self.theme = Theme()     # light, until set_theme

        self._from_plugin = []
        self._deliver = None
        self._next_id = 1
        self._next_request = 1
        self._reject_next = None

    # --- The wire, as the plugin sees it ----------------------------------

    def start(self, deliver):
        self._deliver = deliver

    def write(self, line):
        self._from_plugin.append(line)

    def _to_plugin(self, obj):
        if self.stopped:
            return
        self._deliver(json.dumps(obj, separators=(",", ":")))

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._to_plugin(msg)

    def request(self, method, params=None):
        rid = "rt%d" % self._next_request
        self._next_request += 1
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self._to_plugin(msg)
        return rid

    def _answer(self, rid, result):
        self._to_plugin({"jsonrpc": "2.0", "id": rid, "result": result})

    def _refuse(self, rid, method, code, message):
        self.errors.append((method, code))
        self._to_plugin({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    # --- Joining ----------------------------------------------------------

    def attach(self, plugin):
        """Give the plugin this fake as its wire (and the fake's clock),
        and start it: its hello is waiting."""
        self.plugin = plugin
        plugin._clock = self.clock
        plugin.start(wire=self)

    # --- Turning the handle -----------------------------------------------

    def pump(self, limit=1000):
        """Let both ends handle everything waiting, until quiet."""
        pump(self, limit=limit)

    def advance(self, seconds):
        """Move the clock on, pumping as the plugin's timers come due."""
        advance(seconds, self)

    def _step(self):
        did = False
        while self._from_plugin:
            did = True
            line = self._from_plugin.pop(0)
            self._line(line)
        if self.plugin is not None and self.plugin.running:
            if self.plugin._step(0.0):
                did = True
        if self.auto and self.transmit():
            did = True
        if self.auto and self._seal_due():
            did = True
        if self._hands_due():
            did = True
        return did

    # --- Lines from the plugin --------------------------------------------

    def _line(self, line):
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        assert line.endswith("\n"), "a line must end with a newline"
        assert "\n" not in line[:-1], "one message per line"
        msg = json.loads(line)
        assert msg.get("jsonrpc") == "2.0", "every message says jsonrpc 2.0"
        if "method" not in msg:
            rid = msg.get("id")
            self.answers[rid] = msg.get("error") or msg.get("result")
            return
        rid = msg.get("id")
        method = msg["method"]
        p = msg.get("params") or {}
        if rid is None:
            # Ragtime takes notifications only for tabs.
            if method.startswith("tab.") and self.started and isinstance(p, dict):
                self._tab(None, method, p)
            return
        if method != "hello" and not self.started:
            return self._refuse(rid, method, NOT_STARTED, "hello first")
        handler = {
            "hello": self._hello,
            "ping": lambda rid, p: self._answer(rid, {}),
            "send": self._send,
            "transport.get": lambda rid, p: self._answer(rid, self.transport()),
            "menu.set": self._menu_set,
            "menu.set_for": self._menu_set_for,
            "menu.set_globus": self._menu_set_globus,
            "globus.layer": self._globus_layer,
            "globus.remove": self._globus_remove,
            "globus.listen": self._globus_listen,
            "chat.note": self._note,
            "chat.card": self._card,
            "session.request_call": self._request_call,
            "hands.raise": self._raise_hand,
            "operator.active": self._operator_active,
        }.get(method)
        if handler is None and method.startswith("tab."):
            handler = lambda rid, p: self._tab(rid, method, p)     # noqa: E731
        if handler is None:
            return self._refuse(rid, method, METHOD_NOT_FOUND, "no such method")
        if not isinstance(p, dict):
            return self._refuse(rid, method, INVALID_REQUEST, "params must be an object")
        handler(rid, p)

    def _hello(self, rid, p):
        if p.get("api") != API_VERSION:
            return self._refuse(rid, "hello", API_NOT_SPOKEN, "this Ragtime speaks 1")
        if self.app is not None and p.get("app") != self.app:
            return self._refuse(rid, "hello", WRONG_APP, "not the manifest's app")
        if not isinstance(p.get("app"), int):
            return self._refuse(rid, "hello", INVALID_PARAMS, "hello needs api and app")
        self.hello = p
        self.max_data = p.get("max_data")
        self.started = True
        self._answer(rid, {
            "api": API_VERSION,
            "ragtime": self.VERSION,
            "call": self.call,
            "locator": self.locator,
            "max_data": self.limits(),
            "seals": bool(self.seals),
            "hands": bool(self.hands),
            "tabs": True,
            "cards": True,
            "globus": True,
            "theme": self._theme_value(),
        })
        self.notify("transport", self.transport())

    def limits(self):
        cap = self.max_data
        return {path: (min(room, cap) if cap else room) for path, room in self.room.items()}

    def _send(self, rid, p):
        path = p.get("path")
        if path not in ("broadcast", "session"):
            return self._refuse(rid, "send", INVALID_PARAMS, "path")
        try:
            data = b64decode(p.get("data", ""))
        except ValueError:
            return self._refuse(rid, "send", INVALID_PARAMS, "data must be base64")
        to = p.get("to", "")
        notice = p.get("notice", "")
        start = p.get("start", False)
        sealed = p.get("sealed", False)
        ride_s = p.get("ride_s", 0)
        if not isinstance(to, str) or not isinstance(notice, str) or not isinstance(start, bool) \
                or not isinstance(sealed, bool):
            return self._refuse(rid, "send", INVALID_PARAMS, "to, notice, start, sealed")
        if isinstance(ride_s, bool) or not isinstance(ride_s, (int, float)) or not 0 <= ride_s <= 600:
            return self._refuse(rid, "send", INVALID_PARAMS, "ride_s must be a number of seconds from 0 to 600")
        hands = p.get("hands")
        if hands is not None:
            if not isinstance(hands, dict):
                return self._refuse(rid, "send", INVALID_PARAMS, "hands must be an object")
            delay = hands.get("delay_s", HANDS_DELAY_S)
            channels = hands.get("channels", 0)
            if isinstance(delay, bool) or not isinstance(delay, (int, float)):
                return self._refuse(rid, "send", INVALID_PARAMS, "hands.delay_s must be a number of seconds")
            if isinstance(channels, bool) or not isinstance(channels, (int, float)) or channels != int(channels):
                return self._refuse(rid, "send", INVALID_PARAMS, "hands.channels must be 8, 20 or 40")
            hands = {"delay_s": float(delay), "channels": int(channels)}
        sealed = sealed and path == "broadcast"
        mid = self._next_id
        self._next_id += 1

        def reject(reason, retry, after_s=None):
            r = {"id": mid, "state": "rejected", "reason": reason, "retry": retry}
            if after_s is not None:
                r["after_s"] = after_s
            self._answer(rid, r)

        taken = len(data) + (len(notice.encode("utf-8")) + 1 if notice else 0) + (HANDS_FIELDS if hands else 0)
        if len(notice.encode("utf-8")) > MAX_NOTICE or not _plain(notice):
            return reject("bad_notice", "no")
        if taken > self.limits()[path] or (not data and not notice):
            return reject("too_big", "no")
        if to and not valid_call(to):
            return reject("bad_to", "no")
        if not self.host_up or not self.call:
            return reject("host_down", "when_ready")
        if path == "session":
            if not self.partner:
                return reject("no_session", "when_ready")
            if to and to != self.partner:
                return reject("bad_to", "no")
        if hands is not None:
            if path == "session" or sealed or not HANDS_DELAY_MIN_S <= hands["delay_s"] <= HANDS_DELAY_MAX_S \
                    or hands["channels"] not in (0,) + HANDS_CHANNELS:
                return reject("bad_hands", "no")
            if not self.hands:
                return reject("no_hands", "no")
            if not self.hands_here:
                return reject("hands_unavailable", "when_ready")
            ride_s = 0
        if sealed and not self.seals:
            return reject("no_seals", "no")
        if self._waiting() >= 8:
            return reject("queue_full", "after", 5.0)
        if self._reject_next is not None:
            reason, retry, after_s = self._reject_next
            self._reject_next = None
            return reject(reason, retry, after_s)

        s = Sent(mid, path, to or None, data, notice or None, start, sealed)
        s.hands = hands
        if ride_s and path == "broadcast" and not sealed:
            s.ride_until = self.clock.wall() + ride_s
        self.sent.append(s)
        self._answer(rid, {"id": mid, "state": "accepted"})
        self._queue(s)

    def _queue(self, s):
        held = self.held.get(s.path)
        state = {"id": s.id, "state": "queued", "why": "held" if held else "channel"}
        if held:
            state["held"] = held
        s.state = "queued"
        self.notify("send.state", state)

    def _waiting(self):
        return sum(1 for s in self.sent if s.state in ("accepted", "queued"))

    def _menu_set(self, rid, p):
        items = p.get("items")
        why = _check_items(items, top=True)
        if why:
            return self._refuse(rid, "menu.set", INVALID_PARAMS, why)
        self.menu = items
        self._answer(rid, {})

    def _menu_set_for(self, rid, p):
        call = p.get("call")
        items = p.get("items")
        why = _check_items(items, top=True)
        if not valid_call(call):
            why = "call must be a callsign"
        if why:
            return self._refuse(rid, "menu.set_for", INVALID_PARAMS, why)
        if items:
            if call not in self.menu_for and len(self.menu_for) >= 32:
                return self._refuse(rid, "menu.set_for", INVALID_PARAMS, "items for more than 32 stations")
            self.menu_for[call] = items
        else:
            self.menu_for.pop(call, None)
        self._answer(rid, {})

    # --- Globus -------------------------------------------------------------

    def _menu_set_globus(self, rid, p):
        items = p.get("items")
        why = _check_items(items, top=True, globus=True)
        if why:
            return self._refuse(rid, "menu.set_globus", INVALID_PARAMS, why)
        self.globus_menu_items = items
        self._answer(rid, {})

    def _globus_layer(self, rid, p):
        why = globus.check_layer(p)
        if not why:
            others = [l for k, l in self.globus_layers.items() if k != p["layer"]]
            if p["layer"] not in self.globus_layers and len(self.globus_layers) >= globus.MAX_LAYERS:
                why = "a plugin may have 4 layers"
            elif len(p["marks"]) + sum(len(l["marks"]) for l in others) > globus.MAX_MARKS:
                why = "more than 500 marks in the plugin's layers"
            elif globus.places_in(p["marks"]) + sum(globus.places_in(l["marks"]) for l in others) > globus.MAX_PLACES:
                why = "more than 2,000 places in the plugin's layers"
        if why:
            return self._refuse(rid, "globus.layer", INVALID_PARAMS, why)
        self.globus_layers[p["layer"]] = dict(p)
        self._answer(rid, {})

    def _globus_remove(self, rid, p):
        if not isinstance(p.get("layer"), str):
            return self._refuse(rid, "globus.remove", INVALID_PARAMS, "layer missing")
        self.globus_layers.pop(p["layer"], None)
        self._answer(rid, {})

    def _globus_listen(self, rid, p):
        if not isinstance(p.get("on"), bool) or not isinstance(p.get("hover", False), bool):
            return self._refuse(rid, "globus.listen", INVALID_PARAMS, "on must be true or false, and hover too")
        self.globus_clicks = p["on"]
        hover = p.get("hover", False)
        if hover != self.globus_hover_on:
            self._hover_key = None
        self.globus_hover_on = hover
        self._answer(rid, {})

    def hears_globus_clicks(self):
        return self.globus_clicks or any(l.get("clicks") for l in self.globus_layers.values())

    def _spot(self, lat, lon, mark, station):
        spot = {"lat": round(lat, 2), "lon": round(lon, 2), "locator": globus.locator_of(lat, lon)}
        if mark is not None:
            layer, id = mark
            assert layer in self.globus_layers, "no layer %r" % layer
            assert any(m.get("id") == id for m in self.globus_layers[layer]["marks"]), "no mark %r" % id
            spot["mark"] = {"layer": layer, "id": id}
        if station:
            spot["station"] = station
        return spot

    def globus_click(self, lat, lon, mark=None, station=None, shift=False, ctrl=False, alt=False):
        """The operator clicks the globe at lat, lon: on the plugin's own
        mark (layer, id), on a station's dot, or neither. Heard only while
        the plugin listens. True when it was sent."""
        if not self.hears_globus_clicks():
            return False
        spot = self._spot(lat, lon, mark, station)
        spot.update({"shift": shift, "ctrl": ctrl, "alt": alt})
        self.active += 1
        self.notify("globus.clicked", spot)
        return True

    def globus_hover(self, lat, lon, mark=None, station=None):
        """The pointer rests at lat, lon. Sent while the plugin listens
        with hover, when the square, mark or station there is new. True
        when it was sent."""
        if not self.globus_hover_on:
            return False
        spot = self._spot(lat, lon, mark, station)
        key = (spot["locator"], json.dumps(spot.get("mark")), station)
        if key == self._hover_key:
            return False
        self._hover_key = key
        self.notify("globus.hover", spot)
        return True

    def globus_hover_off(self):
        """The pointer leaves the globe."""
        if not self.globus_hover_on or self._hover_key in (None, "off"):
            return False
        self._hover_key = "off"
        self.notify("globus.hover", {"off": True})
        return True

    def globus_menu(self, item, lat, lon, station=None, mark=None):
        """The operator picks one of the plugin's items on the globe's
        menu, opened at lat, lon."""
        ids = [i.get("id") for i in self.globus_menu_items]
        ids += [j.get("id") for i in self.globus_menu_items for j in i.get("items", [])]
        assert item in ids, "no item %r on the globe's menu" % item
        spot = self._spot(lat, lon, mark, None)
        spot.update({"item": item, "call": station or "", "from": "globus"})
        self.active += 1
        self.notify("menu.invoked", spot)

    def _note(self, rid, p):
        tab, text = p.get("tab"), p.get("text")
        if tab not in ("broadcast", "session") or not isinstance(text, str) or not text \
                or len(text) > MAX_NOTE or not _plain(text):
            return self._refuse(rid, "chat.note", INVALID_PARAMS, "tab and text")
        self.notes.append((tab, text, p.get("call")))
        self._answer(rid, {})

    def _card(self, rid, p):
        why = check_card(p)
        if why:
            return self._refuse(rid, "chat.card", INVALID_PARAMS, why)
        card = dict(p)
        for i, shown in enumerate(self.cards):
            if card.get("id") and shown.get("id") == card["id"]:
                self.cards[i] = card
                break
        else:
            self.cards.append(card)
        self._answer(rid, {})

    def card(self, id):
        """The card shown under `id`, as last sent, or None."""
        for c in self.cards:
            if c.get("id") == id:
                return c
        return None

    def click_card(self, id, button="", tab=None):
        """The operator clicks card `id`'s picture, or its button `button`."""
        card = self.card(id)
        if tab is None:
            tab = card.get("tab", "broadcast") if card else "broadcast"
        self.notify("card.clicked", {"tab": tab, "id": id, "button": button})

    def _request_call(self, rid, p):
        call = p.get("call")
        if not valid_call(call) or call == self.call:
            return self._answer(rid, {"asked": False, "reason": "bad_call"})
        if self.partner:
            return self._answer(rid, {"asked": False, "reason": "busy"})
        if not self.host_up:
            return self._answer(rid, {"asked": False, "reason": "host_down"})
        self.call_requests.append((call, p.get("why", "")))
        self._answer(rid, {"asked": True})

    def _operator_active(self, rid, p):
        self.active += 1
        self._answer(rid, {})

    # --- Tabs ---------------------------------------------------------------

    def _tab(self, rid, method, p):
        def fail(why):
            if rid is not None:
                self._refuse(rid, method, INVALID_PARAMS, why)
            else:
                self.errors.append((method, INVALID_PARAMS))

        def ok(result=None):
            if rid is not None:
                self._answer(rid, {} if result is None else result)

        tab = p.get("tab")
        if method == "tab.open":
            if not _valid_id(tab):
                return fail("a tab needs an id")
            why = _check_layout(p, new=True)
            if why:
                return fail(why)
            if tab not in self.tabs and len(self.tabs) >= MAX_TABS:
                return fail("8 tabs at most")
            self.tabs[tab] = {k: v for k, v in p.items() if k not in ("tab", "focus")}
            self.tabs[tab].setdefault("canvas", None)
            return ok()
        if method in ("tab.update", "tab.close", "tab.refresh") and tab not in self.tabs:
            return fail("no tab %s" % tab)
        if method == "tab.update":
            why = _check_layout(p, new=False)
            if why:
                return fail(why)
            for k, v in p.items():
                if k not in ("tab", "focus"):
                    self.tabs[tab][k] = v
            return ok()
        if method == "tab.close":
            del self.tabs[tab]
            return ok()
        if method == "tab.refresh":
            layers = p.get("layers") or []
            known = _layers(self.tabs[tab])
            if not isinstance(layers, list) or any(l not in known for l in layers):
                return fail("no such layer")
            self.refreshed.append((tab, list(layers)))
            return ok()
        if method == "tab.image":
            try:
                png = b64decode(p.get("png", ""))
            except ValueError:
                return fail("png isn't base64")
            if not _valid_id(p.get("image")) or not png or len(png) > MAX_IMAGE_BYTES:
                return fail("an image needs an id and a PNG of 2 MB at most")
            self.images[p["image"]] = png
            return ok()
        if method in ("tab.ask", "tab.popup"):
            if rid is None:
                return fail("wants an answer")
            if tab and tab not in self.tabs:
                return fail("no tab %s" % tab)
            if len(self.asks) >= MAX_ASKS:
                return fail("busy")
            why = _check_form(p) if method == "tab.ask" else _check_popup(p.get("items"))
            if why:
                return fail(why)
            self.asks.append(FakeAsk(rid, method[4:], p))
            return
        if method == "tab.measure":
            font = p.get("font")
            texts = p.get("texts")
            if rid is None or not isinstance(font, dict) or not _number(font.get("size")) \
                    or not isinstance(texts, list) or len(texts) > MAX_MEASURE:
                return fail("measure needs a font and texts")
            size = float(font["size"])
            # Roughly as a sans font comes out.
            return ok({"sizes": [[round(0.55 * size * len(t if isinstance(t, str) else ""), 1),
                                  round(1.25 * size, 1)] for t in texts]})
        if method == "tab.bell":
            self.bells += 1
            return ok()
        if rid is not None:
            self._refuse(rid, method, METHOD_NOT_FOUND, "no such method")

    def paint(self, tab, layer=None, width=800, height=600, scale=1.0):
        """Ask the plugin to paint a layer of the tab (its first when not
        named), as Ragtime does when it shows it: returns the ops, checked
        as Ragtime checks them."""
        assert tab in self.tabs, "no tab %s" % tab
        if layer is None:
            layer = _layers(self.tabs[tab])[0]
        rid = self.request("tab.paint", {"tab": tab, "layer": layer, "width": width, "height": height,
                                         "scale": scale, "theme": self._theme_value()})
        self.pump()
        answer = self.answers.pop(rid, None)
        assert answer is not None, "the plugin didn't answer the paint"
        assert "ops" in answer, "the paint failed: %r" % (answer,)
        why = check_ops(answer["ops"])
        assert why is None, why
        return answer["ops"]

    def pointer(self, tab, what, x, y, button="left", wheel=0, shift=False, ctrl=False, alt=False):
        """The operator's mouse on the tab's canvas."""
        assert tab in self.tabs, "no tab %s" % tab
        p = {"tab": tab, "what": what, "button": button,
             "x": x, "y": y, "shift": shift, "ctrl": ctrl, "alt": alt}
        if what == "wheel":
            p["wheel"] = wheel
        self.notify("tab.pointer", p)

    def drag(self, tab, points, button="left"):
        """Down at the first point, moves through the rest, up at the
        last."""
        (x, y), rest = points[0], points[1:]
        self.pointer(tab, "down", x, y, button)
        for x, y in rest:
            self.pointer(tab, "move", x, y, button)
        self.pointer(tab, "up", x, y, button)

    def key(self, tab, key, text=None, shift=False, ctrl=False, alt=False, repeat=False):
        assert tab in self.tabs, "no tab %s" % tab
        p = {"tab": tab, "key": key, "shift": shift, "ctrl": ctrl, "alt": alt, "repeat": repeat}
        if text:
            p["text"] = text
        self.notify("tab.key", p)

    def control(self, tab, control, value=None, what=None):
        """The operator uses a control: presses a button (no value), picks
        an option or a menu's item, ticks a box, types into an entry."""
        assert tab in self.tabs, "no tab %s" % tab
        found = self.find_control(tab, control)
        assert found is not None, "tab %s has no control %s" % (tab, control)
        assert found.get("enabled", True), "control %s is greyed" % control
        p = {"tab": tab, "control": control, "value": value}
        if what:
            p["what"] = what
        self.notify("tab.control", p)

    def find_control(self, tab, control):
        """A control of the tab by its id, as last laid out."""
        layout = self.tabs.get(tab) or {}
        for section in ("toolbar", "side", "bottom"):
            for c in layout.get(section) or ():
                if c.get("id") == control:
                    return c
        return None

    def close_tab(self, tab):
        """The operator closes the tab."""
        assert tab in self.tabs, "no tab %s" % tab
        del self.tabs[tab]
        self.notify("tab.closed", {"tab": tab})

    def answer_ask(self, values=None, ask=None):
        """The operator presses OK on the oldest form up (or `ask`), with
        these values over the form's own."""
        ask = ask or self._oldest("ask")
        self.asks.remove(ask)
        out = ask.values()
        out.update(values or {})
        self._answer(ask.rid, {"values": out})

    def cancel_ask(self, ask=None):
        """The operator presses Cancel, or closes the form."""
        ask = ask or self._oldest("ask")
        self.asks.remove(ask)
        self._answer(ask.rid, {"cancelled": True})

    def pick(self, item, ask=None):
        """The operator picks an item of the oldest popup up (None: clicks
        away)."""
        ask = ask or self._oldest("popup")
        if item is not None:
            ids = [i.get("id") for i in ask.params.get("items") or () if not i.get("separator")]
            assert item in ids, "the popup has no item %s: %s" % (item, ids)
        self.asks.remove(ask)
        self._answer(ask.rid, {"item": item})

    def _oldest(self, kind):
        for a in self.asks:
            if a.kind == kind:
                return a
        raise AssertionError("no %s is up" % kind)

    # --- The air ----------------------------------------------------------

    def transmit(self, riding=False):
        """Send everything waiting that isn't held: transmitted, and in a
        ragchew delivered too. A paired fake hears it. A message waiting to
        ride along (ride_s) goes only with another on D2G, or once its
        time is up. True if anything went."""
        did = False
        now = self.clock.wall()
        burst = riding
        for rider in (False, True):
            if rider and not burst:
                break
            for s in self.sent:
                if s.state != "queued" or self.held.get(s.path):
                    continue
                if not self.host_up or (s.path == "session" and not self.partner):
                    continue
                waits = s.ride_until is not None and now < s.ride_until
                if waits != rider:
                    continue
                if s.hands is not None:
                    # Alone in its burst, once the one window is free.
                    if riding or rider or self._window is not None or self._hand is not None:
                        continue
                    self._go(s)
                    did = True
                    continue
                if s.path == "broadcast":
                    burst = True
                self._go(s)
                did = True
        return did

    def chat_line(self):
        """The operator sends a chat line on D2G: what waits to ride along
        goes in its burst."""
        return self.transmit(riding=True)

    def _go(self, s):
        s.state = "transmitted"
        s.time = self.clock.wall()
        s.made = s.time
        self.notify("send.state", {"id": s.id, "state": "transmitted", "time": s.time, "made": s.made})
        if s.hands is not None:
            self._open_window(s)
        if self._lose > 0 and s.path == "broadcast":
            self._lose -= 1
            s.lost = True
        elif self.peer is not None:
            self.peer._heard_from(self, s)
        if s.path == "session":
            s.state = "delivered"
            self.notify("send.state", {"id": s.id, "state": "delivered"})

    def lose_next(self, n=1):
        """The next `n` messages on D2G go on the air but the paired fake
        doesn't hear them (a sealed one comes to it mended at its seal)."""
        self._lose += n

    def seal(self):
        """The seal over every sealed message transmitted goes now: each is
        `sealed`, and one the pair lost comes to it, repaired. True if any
        was."""
        did = False
        for s in self.sent:
            if not s.sealed or s.state != "transmitted":
                continue
            did = True
            s.state = "sealed"
            self.notify("send.state", {"id": s.id, "state": "sealed"})
            if s.lost and self.peer is not None:
                s.lost = False
                self.peer._heard_from(self, s, repaired=True)
        return did

    def _seal_due(self):
        now = self.clock.wall()
        if any(s.sealed and s.state == "transmitted" and now - s.time >= self.SEAL_AFTER_S for s in self.sent):
            return self.seal()
        return False

    def _heard_from(self, other, s, repaired=False):
        if s.path == "session" and self.partner != other.call:
            return
        window = None
        if s.hands is not None and not repaired:
            window = {"round": s.round, "delay_s": s.hands["delay_s"], "channels": s.hands["channels"]}
        self.hear(s.data, other.call, to=s.to, path=s.path, notice=s.notice, start=s.start,
                  locator=other.locator, time=s.made, sealed=s.sealed, repaired=repaired, hands=window)

    def hear(self, data, sender, to=None, path="broadcast", notice=None, start=False, snr=None,
             locator=None, time=None, sealed=False, repaired=False, hands=None):
        """Another station's App record for this plugin, heard. `hands`
        ({"round", "delay_s", "channels"}) gives it a Hand window, which
        the plugin may answer with `raise_hand`."""
        p = {
            "path": path,
            "from": sender,
            "for_me": not to or to == self.call,
            "data": b64encode(data),
            "start": bool(start),
            "time": self.clock.wall() if time is None else time,
            "heard": self.clock.wall(),
        }
        if to:
            p["to"] = to
        if notice:
            p["notice"] = notice
        if snr is not None:
            p["snr"] = snr
        if locator:
            p["locator"] = locator
        if sealed:
            p["sealed"] = True
        if repaired:
            p["repaired"] = True
        if hands is not None and path == "broadcast":
            p["hands"] = self._heard_window(sender, hands)
        self.notify("message", p)

    # --- Hands --------------------------------------------------------------

    def _app(self):
        return int(self.hello.get("app", 0)) if self.hello else 0

    def _open_window(self, s):
        self._round = (self._round * 40503 + 7919) & 0xFFFF or 1
        s.round = self._round
        channels = self.hand_channels if not s.hands["channels"] else min(self.hand_channels, s.hands["channels"])
        s.hands["channels"] = channels
        self._window = {"sent": s, "round": s.round, "channels": channels, "delay_s": s.hands["delay_s"],
                        "ends": self.clock.now + s.hands["delay_s"] + HAND_SECONDS + 2 * HAND_SEARCH_S,
                        "calls": [], "heard": 0}

    def _heard_window(self, sender, hands):
        delay = float(hands.get("delay_s", HANDS_DELAY_S))
        w = {"from": sender, "app": self._app(), "round": int(hands["round"]), "delay_s": delay,
             "channels": int(hands.get("channels") or self.hand_channels), "at": self.clock.now, "raised": False}
        if not any(t["from"] == w["from"] and t["round"] == w["round"] for t in self._theirs):
            self._theirs.append(w)
        out = {"round": w["round"], "delay_s": delay, "channels": w["channels"],
               "can_raise": bool(self.hands)}
        if self.hands:
            out["raise_within_s"] = max(0.0, delay - RAISE_MARGIN_S)
        else:
            out["why"] = "no_hands"
        return out

    def _raise_hand(self, rid, p):
        sender, round, value = p.get("from"), p.get("round"), p.get("value")
        if not isinstance(sender, str) or not _whole(round) or not _whole(value):
            return self._refuse(rid, "hands.raise", INVALID_PARAMS, "hands.raise needs from, round and value")
        if not 1 <= round <= 0xFFFF:
            return self._refuse(rid, "hands.raise", INVALID_PARAMS, "round must be the window's")
        if not 0 <= value <= MAX_HAND_VALUE:
            return self._refuse(rid, "hands.raise", INVALID_PARAMS, "value must be 0 to 4294967295")

        def refuse(reason):
            self._answer(rid, {"state": "refused", "reason": reason})

        if not self.hands:
            return refuse("no_hands")
        if not self.hands_here:
            return refuse("hands_unavailable")
        t = next((w for w in reversed(self._theirs) if w["from"] == sender and w["round"] == round), None)
        if t is None:
            return refuse("no_window")
        if t["raised"]:
            return refuse("raised")
        if self.clock.now > t["at"] + max(0.0, t["delay_s"] - RAISE_MARGIN_S):
            return refuse("too_late")
        if self._hand is not None:
            return refuse("busy")
        if self.partner:
            return refuse("in_ragchew")
        if self.held["broadcast"]:
            return refuse("held")
        t["raised"] = True
        channel = hand_channel(self.call, t["app"], round, min(t["channels"], self.hand_channels))
        self._hand = {"from": sender, "round": round, "value": int(value), "channel": channel,
                      "goes": t["at"] + t["delay_s"]}
        self._answer(rid, {"state": "waiting", "channel": channel})

    def hand(self, sender, value, snr=None, hash=None, late_ms=0):
        """A third station's Hand, heard in our window that is open: it
        comes to the plugin as hands.heard. `hash` instead of `sender`
        plays a call too long for a Hand. False if no window is open, or
        that station was heard in it already."""
        w = self._window
        if w is None:
            return False
        key = sender if sender else "#%s" % hash
        if key in w["calls"]:
            return False
        w["calls"].append(key)
        w["heard"] += 1
        p = {"id": w["sent"].id, "round": w["round"], "value": int(value), "late_ms": int(late_ms),
             "channel": hand_channel(sender, self._app(), w["round"], w["channels"]) if sender else 0}
        if sender:
            p["from"] = sender
        else:
            p["hash"] = int(hash)
        if snr is not None:
            p["snr"] = snr
        self.notify("hands.heard", p)
        return True

    def end_window(self, outcome="done", short_ms=None):
        """Our window is over now ("done", "no_window", "lost",
        "not_sent"). False if none was open."""
        w = self._window
        if w is None:
            return False
        self._window = None
        p = {"id": w["sent"].id, "round": w["round"], "outcome": outcome, "heard": w["heard"]}
        if short_ms:
            p["short_ms"] = int(short_ms)
        self.notify("hands.end", p)
        return True

    def drop_hand(self):
        """The host gives up on our Hand waiting (its window's burst was
        never heard to end). False if none waits."""
        h = self._hand
        if h is None:
            return False
        self._hand = None
        self.notify("hands.raised", {"from": h["from"], "round": h["round"], "state": "dropped",
                                     "channel": h["channel"]})
        return True

    def _hands_due(self):
        did = False
        now = self.clock.now
        h = self._hand
        if h is not None and now >= h["goes"]:
            self._hand = None
            self.raised.append((h["from"], h["round"], h["value"], h["channel"]))
            self.notify("hands.raised", {"from": h["from"], "round": h["round"], "state": "sent",
                                         "channel": h["channel"]})
            other = self.peer
            if other is not None and other.call == h["from"] and other._window is not None \
                    and other._window["round"] == h["round"]:
                other.hand(self.call, h["value"])
            did = True
        if self._window is not None and now >= self._window["ends"]:
            self.end_window("done")
            did = True
        return did

    # --- The operator and the link ----------------------------------------

    def transport(self):
        b = {"ready": self.host_up and not self.held["broadcast"], "mode": self.mode}
        if self.held["broadcast"]:
            b["held"] = self.held["broadcast"]
        s = {"up": bool(self.partner)}
        if self.partner:
            s["partner"] = self.partner
            s["ready"] = self.host_up and not self.held["session"]
            if self.held["session"]:
                s["held"] = self.held["session"]
        else:
            s["ready"] = False
        return {
            "host": "up" if self.host_up else "down",
            "broadcast": b,
            "session": s,
            "budget": {"seconds_left": self.seconds_left, "window_s": self.window_s,
                       "bytes_per_s": self.bytes_per_s},
        }

    def _transport_changed(self):
        if self.started:
            self.notify("transport", self.transport())

    def invoke_menu(self, item, call, source="stations"):
        self.notify("menu.invoked", {"item": item, "call": call, "from": source})

    def raise_window(self):
        self.notify("window.raise", {})

    def open_notice(self, data, sender, notice="", to=None, path="broadcast", time=None, ours=False):
        """The operator clicks the plugin's name on a notice line: one
        heard from `sender`, or ours (`ours`, sender our call)."""
        p = {
            "path": path,
            "from": sender,
            "notice": notice,
            "time": self.clock.wall() if time is None else time,
            "data": b64encode(data),
            "ours": bool(ours),
        }
        if to:
            p["to"] = to
        self.notify("notice.opened", p)

    def set_host(self, up):
        self.host_up = bool(up)
        self._transport_changed()

    def hold(self, reason, path=None):
        """Hold sending ("paused", "away", ...) on one path or both."""
        for p in ([path] if path else ["broadcast", "session"]):
            self.held[p] = reason
            for s in self.sent:
                if s.path == p and s.state == "queued":
                    self.notify("send.state", {"id": s.id, "state": "queued", "why": "held", "held": reason})
        self._transport_changed()

    def release(self, path=None):
        for p in ([path] if path else ["broadcast", "session"]):
            self.held[p] = None
        self._transport_changed()

    def reject_next(self, reason="budget", retry="after", after_s=30.0):
        """The next send is rejected, whatever it is."""
        self._reject_next = (reason, retry, after_s if retry == "after" else None)

    def set_station(self, call=None, locator=None):
        if call is not None:
            self.call = call
        if locator is not None:
            self.locator = locator
        self.notify("station", {"call": self.call, "locator": self.locator})

    def set_room(self, broadcast=None, session=None):
        if broadcast is not None:
            self.room["broadcast"] = broadcast
        if session is not None:
            self.room["session"] = session
        self.notify("limits", self._limits_value())

    def set_theme(self, dark=True, **colours):
        """The operator switches Ragtime light or dark: the plugin hears
        theme.changed. Colours not given are a plain light or dark set's."""
        base = dict(Theme.LIGHT) if not dark else dict(_DARK)
        base.update(colours)
        base["dark"] = bool(dark)
        self.theme = Theme(base)
        self.notify("theme.changed", {"theme": self._theme_value()})

    def _theme_value(self):
        v = {"dark": self.theme.dark}
        for name in Theme.NAMES:
            v[name] = getattr(self.theme, name)
        return v

    def set_gear(self, bytes_per_s):
        """The gear changes: `budget.bytes_per_s` (None for unknown)."""
        self.bytes_per_s = bytes_per_s
        self._transport_changed()

    def set_seals(self, may):
        """The operator ticks or unticks May seal."""
        self.seals = bool(may)
        self.notify("limits", self._limits_value())

    def set_hands(self, may):
        """The operator ticks or unticks May raise hands."""
        self.hands = bool(may)
        self.notify("limits", self._limits_value())

    def _limits_value(self):
        return {"max_data": self.limits(), "seals": bool(self.seals), "hands": bool(self.hands)}

    def start_session(self, partner, has_app=None):
        """A ragchew with `partner` starts. With `has_app` given, the
        partner's Hello comes too, saying whether it runs this app."""
        self.partner = partner
        self.partner_has_app = has_app
        self.notify("session", {"state": "started", "partner": partner})
        if has_app is not None:
            self.notify("session", {"state": "started", "partner": partner, "has_app": bool(has_app)})
        self._transport_changed()

    def end_session(self, reason="left"):
        partner = self.partner
        self.partner = None
        self.partner_has_app = None
        undelivered = [s.id for s in self.sent if s.path == "session" and s.state == "transmitted"]
        for s in self.sent:
            if s.path == "session" and s.state == "queued":
                s.state = "rejected"
                self.notify("send.state", {"id": s.id, "state": "rejected", "reason": "session_ended",
                                           "retry": "when_ready"})
        p = {"state": "ended", "partner": partner, "reason": reason}
        if undelivered:
            p["undelivered"] = undelivered
        self.notify("session", p)
        self._transport_changed()

    def ping(self):
        return self.request("ping")

    def shutdown(self):
        """Ragtime's shutdown request; then stdin closes."""
        rid = self.request("shutdown")
        self.pump()
        self.close()
        return rid

    def close(self):
        """Close the plugin's stdin, as when Ragtime goes away."""
        if not self.stopped:
            self._deliver(None)
            self.stopped = True


class FakeAsk:
    """A form (`kind` "ask") or popup up, waiting for the operator."""

    def __init__(self, rid, kind, params):
        self.rid = rid
        self.kind = kind
        self.params = params

    @property
    def title(self):
        return self.params.get("title", "")

    @property
    def text(self):
        return self.params.get("text", "")

    def field(self, id):
        for f in self.params.get("fields") or ():
            if f.get("id") == id:
                return f
        return None

    def values(self):
        """What the form says before the operator changes anything."""
        out = {}
        for f in self.params.get("fields") or ():
            kind = f.get("kind")
            if kind == "check":
                out[f["id"]] = bool(f.get("checked", False))
            elif kind in ("text", "choice"):
                out[f["id"]] = f.get("value", "")
        return out

    def __repr__(self):
        return "FakeAsk(%s %r)" % (self.kind, self.title or self.params.get("items"))


# What Ragtime takes (core's plugin/Tab.h).
MAX_TABS = 8
MAX_LAYERS = 8
MAX_PAINT_OPS = 200000
MAX_CONTROLS = 64
MAX_LIST_ROWS = 2000
MAX_MEASURE = 200
MAX_ASKS = 3
MAX_IMAGE_BYTES = 2 * 1024 * 1024

_DARK = {"window": "#2d2d2d", "text": "#ffffff", "face": "#242424", "face_text": "#ffffff",
         "grey": "#919191", "highlight": "#15539e", "highlight_text": "#ffffff"}
_ID = re.compile(r"^[A-Za-z0-9._:-]{1,32}$")
_COLOUR = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_KINDS = ("button", "choice", "menu", "check", "label", "entry", "slider", "list", "table", "space", "stretch")
_NEEDS_ID = ("button", "choice", "menu", "check", "entry", "slider", "list", "table")
MAX_TABLE_COLUMNS = 12
_ANCHORS = ("nw", "n", "ne", "w", "c", "e", "sw", "s", "se")


def _valid_id(v):
    return isinstance(v, str) and bool(_ID.match(v))


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _colour(v, none=True):
    if v is None:
        return none
    if isinstance(v, str) and v.startswith("@"):
        return v[1:] in Theme.NAMES
    return isinstance(v, str) and bool(_COLOUR.match(v))


def _layers(layout):
    canvas = layout.get("canvas") or {}
    return list(canvas.get("layers") or ["main"])


def _check_popup(items):
    if not isinstance(items, list) or len(items) > MAX_CONTROLS:
        return "items isn't a list of at most 64"
    for i in items:
        if not isinstance(i, dict):
            return "an item isn't an object"
        if i.get("separator"):
            continue
        if not isinstance(i.get("id"), str) or not i["id"] or not isinstance(i.get("label"), str) or not i["label"]:
            return "an item needs an id and a label"
    return None


def _check_controls(controls, where):
    if not isinstance(controls, list) or len(controls) > MAX_CONTROLS:
        return "%s: not a list of at most 64 controls" % where
    for c in controls:
        if not isinstance(c, dict) or c.get("kind") not in _KINDS:
            return "%s: no such control kind: %r" % (where, c.get("kind") if isinstance(c, dict) else c)
        kind = c["kind"]
        if kind in _NEEDS_ID and not (isinstance(c.get("id"), str) and c["id"]):
            return "%s: a %s needs an id" % (where, kind)
        for o in c.get("options") or ():
            if not isinstance(o, dict) or ("colour" in o and not _colour(o["colour"])):
                return "%s: an option's colour isn't #rrggbb" % where
        if kind == "slider":
            lo, hi, step = c.get("lo", 0), c.get("hi", 100), c.get("step", 1)
            if not (_number(lo) and _number(hi) and _number(step)) or hi <= lo or step <= 0 \
                    or (hi - lo) / step > 100000:
                return "%s: a slider needs lo < hi and a step" % where
        if kind == "list":
            rows = c.get("rows") or []
            if len(rows) > MAX_LIST_ROWS or any(not isinstance(r, dict) or not r.get("id") for r in rows):
                return "%s: a list's rows need ids, 2000 at most" % where
        elif kind == "table":
            columns = c.get("columns")
            if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_TABLE_COLUMNS \
                    or any(not isinstance(k, (str, dict)) for k in columns):
                return "%s: a table has 1 to 12 columns" % where
            rows = c.get("rows") or []
            if len(rows) > MAX_LIST_ROWS or any(not isinstance(r, dict) or not r.get("id")
                                                or not isinstance(r.get("cells"), list) for r in rows):
                return "%s: a table's rows need ids and cells, 2000 at most" % where
        elif "items" in c:
            why = _check_popup(c["items"])
            if why:
                return "%s: %s" % (where, why)
    return None


def _check_layout(p, new):
    if new and not (isinstance(p.get("title"), str) and p["title"]):
        return "a tab needs a title"
    if "title" in p and not (isinstance(p["title"], str) and p["title"]):
        return "a tab needs a title"
    for section in ("toolbar", "side", "bottom"):
        if p.get(section) is not None:
            why = _check_controls(p[section], section)
            if why:
                return why
    canvas = p.get("canvas")
    if canvas is not None:
        if not isinstance(canvas, dict):
            return "canvas isn't an object"
        if "background" in canvas and not _colour(canvas["background"]):
            return "canvas background isn't #rrggbb"
        layers = canvas.get("layers", ["main"])
        if not isinstance(layers, list) or not 1 <= len(layers) <= MAX_LAYERS \
                or any(not _valid_id(l) for l in layers) or len(set(layers)) != len(layers):
            return "a canvas has 1 to 8 layers, each named once"
    return None


def _check_form(p):
    fields = p.get("fields") or []
    if not isinstance(fields, list) or len(fields) > 16:
        return "more than 16 fields"
    for f in fields:
        if not isinstance(f, dict) or f.get("kind") not in ("text", "check", "choice", "note"):
            return "no such field kind"
        if f["kind"] != "note" and not (isinstance(f.get("id"), str) and f["id"]):
            return "a %s field needs an id" % f["kind"]
    return None


def _nums(op, start, count):
    return len(op) >= start + count and all(_number(v) for v in op[start:start + count])


def _points(v, least):
    return isinstance(v, list) and len(v) % 2 == 0 and len(v) >= 2 * least and all(_number(n) for n in v)


def _check_op(op):
    if not isinstance(op, list) or not op or not isinstance(op[0], str):
        return False
    name, n = op[0], len(op)
    if name == "pen":
        if n < 2 or not _colour(op[1]):
            return False
        if n > 2 and not (_number(op[2]) and 0 <= op[2] <= 1000):
            return False
        if n > 3:
            o = op[3]
            if not isinstance(o, dict):
                return False
            if "dash" in o and not (isinstance(o["dash"], list) and _nums(o["dash"], 0, 2)
                                    and o["dash"][0] >= 0 and o["dash"][1] >= 0):
                return False
        return True
    if name == "brush":
        if n != 2:
            return False
        b = op[1]
        if isinstance(b, dict):
            at = b.get("linear") if "linear" in b else b.get("radial")
            want = 4 if "linear" in b else 3
            stops = b.get("stops")
            return isinstance(at, list) and _nums(at, 0, want) and isinstance(stops, list) \
                and 2 <= len(stops) <= 16 and all(isinstance(s, list) and len(s) == 2 and _number(s[0])
                                                  and 0 <= s[0] <= 1 and _colour(s[1], none=False) for s in stops)
        return _colour(b)
    if name == "font":
        return _nums(op, 1, 1) and 0 < op[1] <= 2000 and (n == 2 or (n == 3 and isinstance(op[2], dict)))
    if name == "textcolour":
        return n == 2 and _colour(op[1])
    if name in ("lines", "polygon"):
        return n == 2 and _points(op[1], 1 if name == "lines" else 3)
    if name == "rect":
        return _nums(op, 1, 4) and (n == 5 or (n == 6 and _number(op[5])))
    if name in ("ellipse", "clip"):
        return n == 5 and _nums(op, 1, 4)
    if name == "text":
        return n in (4, 5) and _nums(op, 1, 2) and isinstance(op[3], str) and len(op[3]) <= 4000 \
            and (n == 4 or op[4] in _ANCHORS)
    if name == "image":
        return n == 6 and _valid_id(op[1]) and _nums(op, 2, 4)
    if name in ("push", "pop"):
        return n == 1
    if name in ("translate", "scale"):
        return n == 3 and _nums(op, 1, 2)
    if name == "rotate":
        return n == 2 and _number(op[1])
    return False


def check_ops(ops):
    """None when Ragtime would take these paint ops, else why not."""
    if not isinstance(ops, list):
        return "ops isn't a list"
    if len(ops) > MAX_PAINT_OPS:
        return "more than %d ops" % MAX_PAINT_OPS
    depth = 0
    for i, op in enumerate(ops):
        if not _check_op(op):
            return "op %d isn't one: %r" % (i, op)
        if op[0] == "push":
            depth += 1
        elif op[0] == "pop":
            depth -= 1
            if depth < 0:
                return "op %d pops more than was pushed" % i
    return None


MAX_CARD_WIDTH = 480
MAX_CARD_HEIGHT = 360
MAX_CARD_OPS = 20000
MAX_CARD_BUTTONS = 4
MAX_CARD_LABEL = 24


def check_card(p):
    """None when Ragtime would take these chat.card params, else why not."""
    tab, text = p.get("tab"), p.get("text")
    if tab not in ("broadcast", "session"):
        return "chat.card needs tab, broadcast or session"
    if not isinstance(text, str) or len(text) > MAX_NOTE or not _plain(text):
        return "a card's text is plain, at most 200 characters"
    if p.get("id") is not None and not _valid_id(p["id"]):
        return "a card's id is letters, digits and -_.: (32 at most)"
    pic = p.get("picture")
    if pic is not None:
        w = pic.get("width") if isinstance(pic, dict) else None
        h = pic.get("height") if isinstance(pic, dict) else None
        if not (_number(w) and _number(h) and 1 <= w <= MAX_CARD_WIDTH and 1 <= h <= MAX_CARD_HEIGHT):
            return "a card's picture is 1 to 480 units wide and 1 to 360 high"
        if "ops" not in pic:
            return "a card's picture needs ops"
        ops = pic["ops"]
        if isinstance(ops, list) and len(ops) > MAX_CARD_OPS:
            return "a card's picture: more than %d ops" % MAX_CARD_OPS
        why = check_ops(ops)
        if why:
            return "a card's picture: " + why
        if "background" in pic and not _colour(pic["background"]):
            return "a card's background is a colour"
    buttons = p.get("buttons")
    if buttons is not None:
        if not isinstance(buttons, list) or len(buttons) > MAX_CARD_BUTTONS:
            return "a card has at most 4 buttons"
        for b in buttons:
            label = b.get("label") if isinstance(b, dict) else None
            if not (isinstance(b, dict) and _valid_id(b.get("id")) and isinstance(label, str) and label
                    and len(label) <= MAX_CARD_LABEL and _plain(label)):
                return "a card's button has an id and a label of at most 24 characters"
    if not text and pic is None:
        return "a card needs text or a picture"
    if not p.get("id") and buttons:
        return "a card with buttons needs an id"
    return None


def _check_items(items, top, globus=False):
    if not isinstance(items, list):
        return "items must be a list"
    if len(items) > 12:
        return "at most 12 items"
    for item in items:
        if not isinstance(item, dict):
            return "an item must be an object"
        if not isinstance(item.get("id"), str) or not item["id"] or len(item["id"]) > 32:
            return "an item's id: a string of at most 32 characters"
        if not isinstance(item.get("label"), str) or not item["label"] or len(item["label"]) > 48:
            return "an item's label: a string of at most 48 characters"
        needs = ("any", "broadcast", "session", "station") if globus else ("any", "broadcast", "session")
        if item.get("needs", "any") not in needs:
            return "needs: " + ", ".join(needs)
        if "check" in item and not isinstance(item["check"], bool):
            return "check must be true or false"
        if "items" in item:
            if not top:
                return "submenus are one level deep"
            why = _check_items(item["items"], top=False, globus=globus)
            if why:
                return why
    return None


def pair(a, b):
    """Join two fakes as two stations on one air: what either transmits,
    the other hears (in a ragchew, when each has the other as partner).
    They share `a`'s clock."""
    a.peer = b
    b.peer = a
    b.clock = a.clock
    if b.plugin is not None:
        b.plugin._clock = a.clock


def start_session(a, b, has_app=True):
    """A ragchew between two paired fakes."""
    a.start_session(b.call, has_app)
    b.start_session(a.call, has_app)


def pump(*fakes, limit=1000):
    """Let every fake and its plugin handle what is waiting, until all are
    quiet. Pumping one fake pumps its pair too."""
    seen = []
    for f in fakes:
        for g in (f, f.peer):
            if g is not None and g not in seen:
                seen.append(g)
    for _ in range(limit):
        if not any([f._step() for f in seen]):
            return
    raise AssertionError("still busy after %d rounds: do the two ends answer each other for ever?" % limit)


def advance(seconds, *fakes, step=0.1):
    """Move the shared clock on by `seconds`, in small steps, pumping as
    the plugins' timers come due."""
    clock = fakes[0].clock
    end = clock.now + seconds
    pump(*fakes)
    while clock.now < end:
        clock.now = min(end, clock.now + step)
        pump(*fakes)
