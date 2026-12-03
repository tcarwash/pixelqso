"""Marks for a plugin's layers on Globus (PLUGINS.md, "Globus").

Places are given as `place("CN85pm")` (the middle of a Maidenhead field,
square or subsquare) or `place(45.5, -122.6)` (degrees, north and east
positive). The marks are dicts for `Plugin.globus_layer`:

    from ragtime_plugin import globus
    plugin.globus_layer("games", "Games", [
        globus.point("FN31pr", label="W1AW", id="w1aw", tip="W1AW wants chess"),
        globus.path("CN85pm", "FN31pr", dash=True),
        globus.ring("CN85pm", 1000),
        globus.square("CN85", fill="@highlight"),
    ], clicks=True)

Anything a mark function takes as a place may be a locator string, a
(lat, lon) pair or what `place` made. `check_layer` checks a layer as
Ragtime does; FakeRagtime uses it.
"""

import math
import re

MAX_LAYERS = 4
MAX_MARKS = 500
MAX_PLACES = 2000
MAX_ID = 32
MAX_TITLE = 32
MAX_LABEL = 32
MAX_TIP = 80
MAX_POINTS = 64
SIZE_MIN, SIZE_MAX = 3, 12
WIDTH_MIN, WIDTH_MAX = 1, 4
RING_KM_MIN, RING_KM_MAX = 1, 20000

_LAYER_ID = re.compile(r"^[A-Za-z0-9._:-]{1,32}$")
_LOCATOR = re.compile(r"^[A-Ra-r]{2}([0-9]{2}([A-Xa-x]{2})?)?$")
_COLOUR = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_THEME = ("window", "text", "face", "face_text", "grey", "highlight", "highlight_text")
_KINDS = ("point", "path", "line", "area", "ring", "square")


def place(where, lon=None):
    """A place: place("CN85pm") or place(45.5, -122.6)."""
    if lon is not None:
        return {"lat": float(where), "lon": float(lon)}
    if isinstance(where, dict):
        return dict(where)
    if isinstance(where, str):
        return {"locator": where}
    lat, lon = where
    return {"lat": float(lat), "lon": float(lon)}


def _mark(kind, fields, id=None, colour=None, fill=None, width=None, dash=None, tip=None):
    m = {"kind": kind}
    m.update(fields)
    for key, value in (("id", id), ("colour", colour), ("fill", fill), ("width", width), ("dash", dash), ("tip", tip)):
        if value is not None:
            m[key] = value
    return m


def point(at, label=None, size=None, **style):
    """A dot, with its label beside it."""
    fields = {"at": place(at)}
    if label is not None:
        fields["label"] = label
    if size is not None:
        fields["size"] = size
    return _mark("point", fields, **style)


def path(a, b, **style):
    """The great circle from a to b, the short way round."""
    return _mark("path", {"from": place(a), "to": place(b)}, **style)


def line(points, **style):
    """Great circles from each place to the next (2 to 64 places)."""
    return _mark("line", {"points": [place(p) for p in points]}, **style)


def area(points, **style):
    """The area the places bound (3 to 64), its edges great circles."""
    return _mark("area", {"points": [place(p) for p in points]}, **style)


def ring(at, km, **style):
    """Every point km from at: a circle on the earth."""
    return _mark("ring", {"at": place(at), "km": km}, **style)


def square(locator, **style):
    """A grid square's outline (2, 4 or 6 characters)."""
    return _mark("square", {"locator": locator}, **style)


def locator_of(lat, lon):
    """The 6-character locator a position is in, as Ragtime says it
    ("CN85pm"); a pole counts in the subsquare beside it, 180 E is 180 W."""
    lon = ((lon + 180.0) % 360.0) - 180.0
    lat = min(max(lat, -90.0), 90.0 - 1e-9)
    x = (lon + 180.0)
    y = (lat + 90.0)
    a, x = divmod(x, 20.0)
    b, y = divmod(y, 10.0)
    c, x = divmod(x, 2.0)
    d, y = divmod(y, 1.0)
    e = int(x / (2.0 / 24.0))
    f = int(y / (1.0 / 24.0))
    return "%s%s%d%d%s%s" % (chr(65 + int(a)), chr(65 + int(b)), int(c), int(d), chr(97 + min(e, 23)), chr(97 + min(f, 23)))


def _plain(text, most):
    return isinstance(text, str) and 0 < len(text) <= most and not any(ord(c) < 0x20 or ord(c) == 0x7F for c in text)


def _number(v, lo, hi):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def _colour(v):
    if v is None:
        return True
    if isinstance(v, str) and v.startswith("@"):
        return v[1:] in _THEME
    return isinstance(v, str) and bool(_COLOUR.match(v))


def check_place(p):
    """None when p is a place, else why not."""
    if not isinstance(p, dict):
        return "a place must be an object"
    if "locator" in p:
        if not isinstance(p["locator"], str) or not _LOCATOR.match(p["locator"]):
            return "a locator must be 2, 4 or 6 characters of a Maidenhead square"
        return None
    if not _number(p.get("lat"), -90, 90) or not _number(p.get("lon"), -180, 180):
        return "a place is a locator, or lat from -90 to 90 and lon from -180 to 180"
    return None


def _places(m):
    return 1 if m.get("kind") == "square" else len(m.get("points") or []) or (2 if m.get("kind") == "path" else 1)


def check_mark(m):
    """None when m is a mark Ragtime takes, else why not."""
    if not isinstance(m, dict):
        return "a mark must be an object"
    kind = m.get("kind")
    if kind not in _KINDS:
        return "kind must be point, path, line, area, ring or square"
    needs = {"point": ("at",), "path": ("from", "to"), "ring": ("at",)}.get(kind, ())
    for key in needs:
        why = check_place(m.get(key)) if key in m else "a %s is needed" % key
        if why:
            return "%s: %s" % (key, why)
    if kind in ("line", "area"):
        least = 3 if kind == "area" else 2
        pts = m.get("points")
        if not isinstance(pts, list) or not least <= len(pts) <= MAX_POINTS:
            return "points must be %d to %d places" % (least, MAX_POINTS)
        for p in pts:
            why = check_place(p)
            if why:
                return "points: " + why
    if kind == "ring" and not _number(m.get("km"), RING_KM_MIN, RING_KM_MAX):
        return "km must be a number from 1 to 20000"
    if kind == "square" and (not isinstance(m.get("locator"), str) or not _LOCATOR.match(m["locator"])):
        return "a square needs a locator of 2, 4 or 6 characters"
    if kind == "point":
        if "label" in m and not _plain(m["label"], MAX_LABEL):
            return "label must be plain text of at most 32 characters"
        if "size" in m and not _number(m["size"], SIZE_MIN, SIZE_MAX):
            return "size must be a number from 3 to 12"
    if "id" in m and not _plain(m["id"], MAX_ID):
        return "id must be plain text of at most 32 characters"
    if "colour" in m and not _colour(m["colour"]):
        return "colour must be \"#rrggbb\" or a theme colour (\"@highlight\")"
    if "fill" in m:
        if kind not in ("area", "ring", "square"):
            return "only an area, square or ring has a fill"
        if not _colour(m["fill"]):
            return "fill must be \"#rrggbb\" or a theme colour (\"@highlight\")"
    if "width" in m and not _number(m["width"], WIDTH_MIN, WIDTH_MAX):
        return "width must be a number from 1 to 4"
    if "dash" in m and not isinstance(m["dash"], bool):
        return "dash must be true or false"
    if "tip" in m and not _plain(m["tip"], MAX_TIP):
        return "tip must be plain text of at most 80 characters"
    return None


def check_layer(p):
    """None when globus.layer's params p are right on their own, else why
    not. The limits across a plugin's layers are the caller's."""
    if not isinstance(p.get("layer"), str) or not _LAYER_ID.match(p["layer"]):
        return "layer must be 1 to 32 letters, digits or -_.:"
    if not _plain(p.get("title"), MAX_TITLE):
        return "title must be plain text of 1 to 32 characters"
    for key in ("visible", "clicks"):
        if key in p and not isinstance(p[key], bool):
            return "%s must be true or false" % key
    marks = p.get("marks")
    if not isinstance(marks, list):
        return "marks must be an array"
    if len(marks) > MAX_MARKS:
        return "more than 500 marks"
    for i, m in enumerate(marks):
        why = check_mark(m)
        if why:
            return "mark %d: %s" % (i, why)
    if places_in(marks) > MAX_PLACES:
        return "more than 2,000 places"
    return None


def places_in(marks):
    """How many places marks count against MAX_PLACES."""
    return sum(_places(m) for m in marks)
