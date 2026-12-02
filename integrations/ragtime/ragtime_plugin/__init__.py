"""ragtime_plugin: write a Ragtime plugin in Python.

A plugin is a program of its own that Ragtime starts and talks to over
stdin and stdout (docs/PLUGINS.md in Ragtime's repository). This package
speaks that wire, with the standard library only:

- `Plugin`: the plugin's end. Give it handlers and `run()` it.
- `ui`, `Canvas`, `Pointer` and `Key`: the plugin's tabs in Ragtime's
  window, with the controls Ragtime makes and the canvas the plugin
  paints.
- `FakeRagtime` and `pair`: Ragtime's end in memory, for a plugin's
  tests, with no Ragtime, radio or process.
- Hands: `send(..., hands=True)` asks the stations that hear a message
  to answer with a Hand each (`raise_hand`), for matching and polls.
"""

from .plugin import (
    API_VERSION,
    HANDS_CHANNELS,
    HANDS_DELAY_MAX_S,
    HANDS_DELAY_MIN_S,
    HANDS_DELAY_S,
    MAX_HAND_VALUE,
    MAX_CARD_BUTTONS,
    MAX_CARD_HEIGHT,
    MAX_CARD_WIDTH,
    MAX_NOTE,
    MAX_NOTICE,
    Hand,
    HandsWindow,
    Message,
    Outgoing,
    Plugin,
    RaisedHand,
    RpcError,
    Timer,
    Transport,
    menu_item,
)
from .tabs import Canvas, Key, Pointer, Theme, linear, radial
from . import ui
from .fake import FakeClock, FakeRagtime, Sent, advance, hand_channel, pair, pump, start_session

__version__ = "1.7.0"

__all__ = [
    "API_VERSION",
    "HANDS_CHANNELS",
    "HANDS_DELAY_MAX_S",
    "HANDS_DELAY_MIN_S",
    "HANDS_DELAY_S",
    "MAX_HAND_VALUE",
    "MAX_CARD_BUTTONS",
    "MAX_CARD_HEIGHT",
    "MAX_CARD_WIDTH",
    "MAX_NOTE",
    "MAX_NOTICE",
    "Hand",
    "HandsWindow",
    "Message",
    "Outgoing",
    "Plugin",
    "RaisedHand",
    "RpcError",
    "Timer",
    "Transport",
    "menu_item",
    "Canvas",
    "Key",
    "Pointer",
    "Theme",
    "linear",
    "radial",
    "ui",
    "FakeClock",
    "FakeRagtime",
    "Sent",
    "advance",
    "hand_channel",
    "pair",
    "pump",
    "start_session",
]
