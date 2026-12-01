"""What a plugin's tab holds, and its forms and popup menus, as Ragtime
takes them (docs/PLUGINS.md, "Tabs"). Each function gives the plain dict
that goes on the wire; Ragtime makes standard widgets of them.

    from ragtime_plugin import ui

    plugin.open_tab("board", "Board", toolbar=[
        ui.choice("tool", [ui.option("pen", "Pen"), ui.option("box", "Box")], value="pen"),
        ui.stretch(),
        ui.button("send", "Send now"),
    ], canvas=ui.canvas(background="#e4e4e4"))
"""


def _common(d, tip, enabled):
    if tip:
        d["tip"] = tip
    if not enabled:
        d["enabled"] = False
    return d


# --- Controls ---------------------------------------------------------------


def button(id, label, tip=None, enabled=True):
    """Pressed: `on_control(tab, id, None, "")`."""
    return _common({"kind": "button", "id": id, "label": label}, tip, enabled)


def option(value, label="", colour=None, tip=None):
    """One of a choice's buttons: words, or a swatch of `colour`, or both."""
    o = {"value": value, "label": label}
    if colour:
        o["colour"] = colour
    if tip:
        o["tip"] = tip
    return o


def choice(id, options, value=None, tip=None, enabled=True):
    """Buttons in a row, one of them down: `on_control` gets the option's
    value."""
    d = {"kind": "choice", "id": id, "options": list(options)}
    if value is not None:
        d["value"] = value
    return _common(d, tip, enabled)


def item(id, label, enabled=True, checked=None):
    """An item of a menu or a popup: `checked` True or False gives it a
    tick box."""
    d = {"id": id, "label": label}
    if not enabled:
        d["enabled"] = False
    if checked is not None:
        d["checked"] = bool(checked)
    return d


def separator():
    return {"separator": True}


def menu(id, label, items, tip=None, enabled=True):
    """A button with a menu: `on_control` gets the item's id."""
    return _common({"kind": "menu", "id": id, "label": label, "items": list(items)}, tip, enabled)


def check(id, label, checked=False, tip=None, enabled=True):
    """A tick box: `on_control` gets True or False."""
    return _common({"kind": "check", "id": id, "label": label, "checked": bool(checked)}, tip, enabled)


def label(text, tip=None):
    return _common({"kind": "label", "label": text}, tip, True)


def entry(id, value="", placeholder="", max=200, live=False, tip=None, enabled=True):
    """A typing line. Enter sends what was typed, with `what` "done", and
    empties it; with `live`, each change comes too, as "change"."""
    d = {"kind": "entry", "id": id, "value": value, "max": int(max)}
    if placeholder:
        d["placeholder"] = placeholder
    if live:
        d["live"] = True
    return _common(d, tip, enabled)


def slider(id, lo, hi, value=None, step=1, label="", live=False, tip=None, enabled=True):
    """A number from lo to hi in steps: sent with `what` "done" once the
    operator lets it rest, and with `live` as it moves too ("change")."""
    d = {"kind": "slider", "id": id, "lo": lo, "hi": hi, "step": step, "value": lo if value is None else value}
    if label:
        d["label"] = label
    if live:
        d["live"] = True
    return _common(d, tip, enabled)


def row(id, label):
    """One row of a `rows` list."""
    return {"id": id, "label": label}


def rows(id, items, value=None, follow=False, tip=None, enabled=True):
    """A scrolling list of rows (`row()`), at most 2000. A click sends the
    row's id with `what` "pick", a double click with "open". `follow`
    keeps it scrolled to the last row as rows come."""
    d = {"kind": "list", "id": id, "rows": list(items)}
    if value is not None:
        d["value"] = value
    if follow:
        d["follow"] = True
    return _common(d, tip, enabled)


def column(label, align="left"):
    """A table's column: its heading, and "right" for numbers."""
    d = {"label": label}
    if align == "right":
        d["align"] = "right"
    return d


def cells(id, *words):
    """One row of a `table`: its id, then a cell for each column (words or
    numbers)."""
    return {"id": id, "cells": list(words)}


def table(id, columns, items, value=None, tip=None, enabled=True):
    """Rows in columns under headings, at most 2000 rows and 12 columns.
    `columns` are words or `column()`s, `items` are `cells()`. A click
    sends the row's id with `what` "pick", a double click "open", a right
    click "menu" (the plugin may answer with `popup()`), and the Delete key
    "delete"."""
    d = {"kind": "table", "id": id, "columns": [column(k) if isinstance(k, str) else k for k in columns],
         "rows": list(items)}
    if value is not None:
        d["value"] = value
    return _common(d, tip, enabled)


def space():
    """A small gap."""
    return {"kind": "space"}


def stretch():
    """Pushes what follows to the far end of the row."""
    return {"kind": "stretch"}


def canvas(background="#ffffff", layers=("main",), hover=False, keys=False):
    """A tab's canvas, which the plugin paints. `layers` are painted in
    order, the first lowest, and each is asked for on its own, so a busy
    layer can be painted often over a still one. `hover` sends pointer
    moves with no button down; `keys` sends keys pressed on it."""
    d = {"background": background, "layers": list(layers)}
    if hover:
        d["hover"] = True
    if keys:
        d["keys"] = True
    return d


# --- Form fields: Plugin.ask --------------------------------------------------


def _when(d, when):
    if when:
        d["when"] = {"field": when[0], "is": when[1]}
    return d


def text_field(id, label="", value="", max=200, enabled=True, when=None):
    """A line to type in. `when` is (field id, value): enabled only while
    that field has that value (True or False for a check)."""
    d = {"kind": "text", "id": id, "label": label, "value": value, "max": int(max)}
    if not enabled:
        d["enabled"] = False
    return _when(d, when)


def check_field(id, label, checked=False, enabled=True, when=None):
    d = {"kind": "check", "id": id, "label": label, "checked": bool(checked)}
    if not enabled:
        d["enabled"] = False
    return _when(d, when)


def choice_field(id, options, value=None, label="", enabled=True, when=None):
    """Radio buttons, one per `option()`."""
    d = {"kind": "choice", "id": id, "label": label, "options": list(options)}
    if value is not None:
        d["value"] = value
    if not enabled:
        d["enabled"] = False
    return _when(d, when)


def note_field(text):
    """Words in the form, greyed: what a choice costs, say."""
    return {"kind": "note", "label": text}


__all__ = [
    "button", "canvas", "check", "check_field", "choice", "choice_field", "entry", "item", "label", "menu",
    "note_field", "option", "row", "rows", "separator", "slider", "space", "stretch", "text_field",
]
