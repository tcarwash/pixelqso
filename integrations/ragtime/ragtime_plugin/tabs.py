"""A plugin's tabs in Ragtime's window (docs/PLUGINS.md, "Tabs").

Ragtime keeps the tab's controls, standard widgets the plugin describes
(`ui`), and its canvas. It never draws the plugin's picture itself: when a
layer of the canvas needs drawing it asks the plugin, which answers with
drawing ops made on a `Canvas`. The mouse and keys on the canvas come back
as `Pointer` and `Key` events, and the plugin works out what they meant.
"""

import contextlib


def _n(v):
    """A number for the wire, kept short."""
    v = float(v)
    r = round(v)
    if abs(v - r) < 1e-9:
        return int(r)
    return round(v, 2)


def _flat(points):
    """[x, y, x, y, ...] from that or from [(x, y), ...]."""
    points = list(points)
    if points and isinstance(points[0], (tuple, list)):
        return [_n(v) for p in points for v in p[:2]]
    return [_n(v) for v in points]


def linear(x0, y0, x1, y1, stops):
    """A brush that shades from (x0, y0) to (x1, y1). `stops` is
    [(0.0, "#rrggbb"), ..., (1.0, "#rrggbb")], 2 to 16 of them."""
    return {"linear": [_n(x0), _n(y0), _n(x1), _n(y1)], "stops": [[float(at), c] for at, c in stops]}


def radial(cx, cy, r, stops):
    """A brush that shades out from (cx, cy) to radius r."""
    return {"radial": [_n(cx), _n(cy), _n(r)], "stops": [[float(at), c] for at, c in stops]}


class Theme:
    """Ragtime's theme: `dark`, and its colours as "#rrggbb" by name.

    `window` and `text` are a list's or a text field's; `face` and
    `face_text` the tab's own background and its labels; `grey` greyed
    text; `highlight` and `highlight_text` a selection. Rather than read
    them, a plugin may draw with their names, "@window", "@text" and so
    on: Ragtime fills in the colour as it draws, so they follow the theme.
    """

    NAMES = ("window", "text", "face", "face_text", "grey", "highlight", "highlight_text")
    LIGHT = {"dark": False, "window": "#ffffff", "text": "#000000", "face": "#efefef", "face_text": "#000000",
             "grey": "#808080", "highlight": "#3584e4", "highlight_text": "#ffffff"}

    def __init__(self, p=None):
        p = p if isinstance(p, dict) else {}
        self.raw = dict(p)
        self.dark = bool(p.get("dark", False))
        for name in self.NAMES:
            v = p.get(name)
            setattr(self, name, v if isinstance(v, str) else self.LIGHT[name])

    def __eq__(self, other):
        return isinstance(other, Theme) and self.dark == other.dark and all(
            getattr(self, n) == getattr(other, n) for n in self.NAMES)

    def __repr__(self):
        return "Theme(%s)" % ("dark" if self.dark else "light")


class Canvas:
    """One layer's drawing, in answer to Ragtime's paint.

    `width` and `height` are the layer's size, in the units pointer events
    use (Ragtime's pixels, before the screen's own scaling); `pixel_ratio`
    is how many screen pixels each holds, for a plugin that wants to draw
    finer on a HiDPI screen. Everything starts with a black pen 1 wide, no
    brush, a 14 pixel font and black text. Colours are "#rgb", "#rrggbb"
    or "#rrggbbaa", a theme colour's name ("@text", `Theme`), or None for
    nothing. `theme` is Ragtime's theme as it asked.
    """

    def __init__(self, tab, layer, width, height, pixel_ratio=1.0, theme=None):
        self.tab = tab
        self.theme = theme if isinstance(theme, Theme) else Theme(theme)
        self.layer = layer
        self.width = float(width)
        self.height = float(height)
        self.pixel_ratio = float(pixel_ratio or 1.0)
        self.ops = []

    def __len__(self):
        return len(self.ops)

    # --- State ------------------------------------------------------------

    def pen(self, colour, width=1, dash=None, cap=None, join=None):
        """The outline for what follows: None draws none. `dash` is
        (on, off) in pixels; `cap` "round", "butt" or "square"; `join`
        "round", "miter" or "bevel"."""
        op = ["pen", colour, _n(width)]
        extra = {}
        if dash:
            extra["dash"] = [_n(dash[0]), _n(dash[1])]
        if cap:
            extra["cap"] = cap
        if join:
            extra["join"] = join
        if extra:
            op.append(extra)
        self.ops.append(op)

    def brush(self, fill):
        """The fill for what follows: a colour, None, or a `linear()` or
        `radial()` shading."""
        self.ops.append(["brush", fill])

    def font(self, size, bold=False, italic=False, family=None):
        """Text's font: `size` in pixels; `family` "sans", "serif" or
        "mono", or the system's own when not given."""
        extra = {}
        if bold:
            extra["bold"] = True
        if italic:
            extra["italic"] = True
        if family:
            extra["family"] = family
        self.ops.append(["font", _n(size), extra] if extra else ["font", _n(size)])

    def text_colour(self, colour):
        self.ops.append(["textcolour", colour])

    # --- Shapes -----------------------------------------------------------

    def lines(self, points):
        """A line through the points, with the pen."""
        self.ops.append(["lines", _flat(points)])

    def line(self, x0, y0, x1, y1):
        self.ops.append(["lines", [_n(x0), _n(y0), _n(x1), _n(y1)]])

    def polygon(self, points):
        """Filled with the brush, outlined with the pen."""
        self.ops.append(["polygon", _flat(points)])

    def rect(self, x, y, w, h, radius=0):
        op = ["rect", _n(x), _n(y), _n(w), _n(h)]
        if radius:
            op.append(_n(radius))
        self.ops.append(op)

    def ellipse(self, x, y, w, h):
        self.ops.append(["ellipse", _n(x), _n(y), _n(w), _n(h)])

    def circle(self, cx, cy, r):
        self.ellipse(cx - r, cy - r, 2 * r, 2 * r)

    def text(self, x, y, words, anchor="nw"):
        """Words at (x, y): `anchor` says which of their corners or sides
        is there ("nw", "n", "ne", "w", "c", "e", "sw", "s" or "se")."""
        op = ["text", _n(x), _n(y), str(words)]
        if anchor != "nw":
            op.append(anchor)
        self.ops.append(op)

    def image(self, image, x, y, w, h):
        """A picture handed over with `Plugin.set_image`, scaled into the
        box."""
        self.ops.append(["image", image, _n(x), _n(y), _n(w), _n(h)])

    # --- Transforms and clipping ------------------------------------------

    def push(self):
        """Keep the pen, brush, font, transform and clip, for `pop()`."""
        self.ops.append(["push"])

    def pop(self):
        self.ops.append(["pop"])

    @contextlib.contextmanager
    def saved(self):
        """`with canvas.saved():` pushes, then pops at the end."""
        self.push()
        try:
            yield self
        finally:
            self.pop()

    def translate(self, dx, dy):
        self.ops.append(["translate", _n(dx), _n(dy)])

    def scale(self, sx, sy=None):
        self.ops.append(["scale", float(sx), float(sx if sy is None else sy)])

    def rotate(self, radians):
        self.ops.append(["rotate", float(radians)])

    def clip(self, x, y, w, h):
        """Draw only inside this box (and the clip so far)."""
        self.ops.append(["clip", _n(x), _n(y), _n(w), _n(h)])


class Pointer:
    """The mouse on a tab's canvas.

    `what` is "down", "up", "double", "move" (with a button held, or with
    the canvas's hover on), "wheel" or "leave". `button` is "left",
    "middle", "right" or "" for none; `wheel` is the wheel's turn, in
    notches (positive away from the operator)."""

    def __init__(self, p):
        self.raw = p
        self.tab = p.get("tab", "")
        self.what = p.get("what", "")
        self.button = p.get("button", "")
        self.x = float(p.get("x", 0))
        self.y = float(p.get("y", 0))
        self.wheel = float(p.get("wheel", 0))
        self.shift = bool(p.get("shift", False))
        self.ctrl = bool(p.get("ctrl", False))
        self.alt = bool(p.get("alt", False))

    def __repr__(self):
        return "Pointer(%s %s at %g, %g)" % (self.what, self.button, self.x, self.y)


class Key:
    """A key pressed on a tab's canvas (its canvas has keys on).

    `key` names it: a character as typed ("a", "A", "7"), or "Enter",
    "Escape", "Backspace", "Delete", "Tab", "Left", "Right", "Up", "Down",
    "Home", "End", "PageUp", "PageDown", "Insert", "Space" or "F1" to
    "F12". `text` is what it types, when it types something."""

    def __init__(self, p):
        self.raw = p
        self.tab = p.get("tab", "")
        self.key = p.get("key", "")
        self.text = p.get("text", "")
        self.shift = bool(p.get("shift", False))
        self.ctrl = bool(p.get("ctrl", False))
        self.alt = bool(p.get("alt", False))
        self.repeat = bool(p.get("repeat", False))

    def __repr__(self):
        return "Key(%r)" % (self.key,)


__all__ = ["Canvas", "Key", "Pointer", "linear", "radial"]
