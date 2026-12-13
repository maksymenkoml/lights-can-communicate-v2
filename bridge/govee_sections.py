"""LAN frames and state rules for the three sections of the Govee H60B0 floor lamp.

The lamp has a top ripple, a side ring and a lower light. Each section switches and
changes alone; the lamp keeps at most two sections lit and turns the one lit longest
off when a third turns on. Its LAN status reports no section state, so the caller
keeps the state of the zones and applies the same rule in the same order.

Frame layout: govee-lan-bridge (https://github.com/SamWiIIiams/govee-lan-bridge, MIT)
and a live check on the owner's lamp on 2026-12-12. A frame is a 20-byte ``ptReal``
packet: the data, zero padding and a XOR checksum. The lower light is white only.
"""

import base64
import colorsys
import math
import threading
from functools import reduce
from operator import xor

ZONES = ("top", "ring", "lower")
SECTION = {"top": 1, "ring": 2, "lower": 3}
COLOUR_ZONES = ("top", "ring")
KELVIN = (2700, 6500)
MAX_LIT = 2

# The lamp can drop a datagram that arrives within about 0.15 s of the previous
# one (govee-lan-bridge spaces its datagrams this far apart), and nothing resends
# a dropped section frame, so every datagram to the lamp waits for its slot.
GAP = 0.15
# The longest a sender waits for its slot; a longer queue is sent at this bound.
WAIT_LIMIT = 1.0

_HEADER = (0x33, 0x05, 0x2C)
_COLOUR, _BRIGHTNESS = 0x01, 0x02
# The ring takes a segment mask: all eight segments as one.
_RING_MASK = 0xFF


def _zone(zone):
    if zone not in SECTION:
        raise ValueError("Unknown H60B0 zone")
    return SECTION[zone]


def frame(*data):
    """A 20-byte frame: ``data`` (up to 19 bytes), zero padding and the XOR checksum."""
    if len(data) > 19 or any(type(value) is not int or not 0 <= value <= 255 for value in data):
        raise ValueError("Expected up to 19 bytes")
    body = bytes(data) + bytes(19 - len(data))
    return body + bytes([reduce(xor, body, 0)])


def switch(zone, on):
    """Switch one section on or off."""
    return frame(0x33, 0x30, _zone(zone), 1 if on else 0)


def _rgb(rgb):
    if (
        not isinstance(rgb, (list, tuple))
        or len(rgb) != 3
        or any(type(value) is not int or not 0 <= value <= 255 for value in rgb)
    ):
        raise ValueError("Expected integer RGB channels in 0..255")
    return tuple(rgb)


def colour(zone, rgb):
    """Set a colour on the top or the ring; the lower light has no colour."""
    section = _zone(zone)
    if zone not in COLOUR_ZONES:
        raise ValueError("The lower light is white only")
    data = [*_HEADER, section, _COLOUR, *_rgb(rgb), 0, 0]
    if zone == "ring":
        data.append(_RING_MASK)
    return frame(*data)


def white(zone, kelvin):
    """Set a white: the lamp takes the kelvin, the top and the ring an approximate RGB too."""
    section = _zone(zone)
    low, high = KELVIN
    kelvin = max(low, min(high, round(kelvin)))
    pair = kelvin.to_bytes(2, "big")
    if zone == "lower":
        return frame(*_HEADER, section, _COLOUR, *pair)
    data = [*_HEADER, section, _COLOUR, *kelvin_rgb(kelvin), *pair]
    if zone == "ring":
        data.append(_RING_MASK)
    return frame(*data)


def brightness(zone, percent):
    """Set the brightness of one section, 1..100."""
    section = _zone(zone)
    data = [*_HEADER, section, _BRIGHTNESS, max(1, min(100, round(percent)))]
    if zone == "ring":
        data.append(_RING_MASK)
    return frame(*data)


def kelvin_rgb(kelvin):
    """Approximate RGB of a white of ``kelvin`` (Tanner Helland's approximation)."""
    temperature = kelvin / 100
    if temperature <= 66:
        red = 255.0
        green = 99.4708025861 * math.log(temperature) - 161.1195681661
    else:
        red = 329.698727446 * (temperature - 60) ** -0.1332047592
        green = 288.1221695283 * (temperature - 60) ** -0.0755148492
    if temperature >= 66:
        blue = 255.0
    elif temperature <= 19:
        blue = 0.0
    else:
        blue = 138.5177312231 * math.log(temperature - 10) - 305.0447927307
    return tuple(max(0, min(255, round(value))) for value in (red, green, blue))


def command(frames):
    """The ``data`` of a ``ptReal`` message that carries ``frames``."""
    return {"command": [base64.b64encode(item).decode("ascii") for item in frames]}


def _default_zone(on, colourful):
    zone = {"on": on, "brightness": 100, "kelvin": KELVIN[0]}
    if colourful:
        zone.update(hue=None, saturation=None)
    return zone


def default_zones():
    """The state of a lamp nobody changed: top and ring lit in a warm white."""
    return {
        "top": _default_zone(True, True),
        "ring": _default_zone(True, True),
        "lower": _default_zone(False, False),
        "order": ["top", "ring"],
    }


def _number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _load_zone(name, saved):
    zone = default_zones()[name]
    if not isinstance(saved, dict):
        return zone
    if type(saved.get("on")) is bool:
        zone["on"] = saved["on"]
    if type(saved.get("brightness")) is int and 1 <= saved["brightness"] <= 100:
        zone["brightness"] = saved["brightness"]
    kelvin = saved.get("kelvin")
    if type(kelvin) is int and KELVIN[0] <= kelvin <= KELVIN[1]:
        zone["kelvin"] = kelvin
    elif kelvin is None and name in COLOUR_ZONES and "kelvin" in saved:
        zone["kelvin"] = None
    if name in COLOUR_ZONES:
        if _number(saved.get("hue"), 0, 360):
            zone["hue"] = saved["hue"]
        if _number(saved.get("saturation"), 0, 100):
            zone["saturation"] = saved["saturation"]
    return zone


def load_zones(value):
    """Validate saved zones; each invalid part falls back to its default.

    ``order`` keeps the lit zones, oldest first, at most two; a lit zone the saved
    order does not name counts as the oldest.
    """
    value = value if isinstance(value, dict) else {}
    zones = {name: _load_zone(name, value.get(name)) for name in ZONES}
    saved_order = value.get("order") if isinstance(value.get("order"), list) else []
    order = []
    for name in saved_order:
        if isinstance(name, str) and name in ZONES and zones[name]["on"] and name not in order:
            order.append(name)
    order = [name for name in ZONES if zones[name]["on"] and name not in order] + order
    for name in order[:-MAX_LIT]:
        zones[name]["on"] = False
    zones["order"] = order[-MAX_LIT:]
    return zones


def lit(zones):
    """The lit zones, the one lit longest first."""
    return [name for name in zones["order"] if zones[name]["on"]]


def turn_on(zones, zone):
    """Light ``zone`` as the lamp does; return the zones the lamp turned off for it."""
    zones[zone]["on"] = True
    zones["order"] = [name for name in lit(zones) if name != zone] + [zone]
    dropped = zones["order"][:-MAX_LIT]
    for name in dropped:
        zones[name]["on"] = False
    zones["order"] = zones["order"][-MAX_LIT:]
    return dropped


def turn_off(zones, zone):
    zones[zone]["on"] = False
    zones["order"] = [name for name in zones["order"] if name != zone]


def _look(zones, zone):
    """The frames that set the colour or the white of a lit zone."""
    state = zones[zone]
    if state.get("kelvin"):
        return [white(zone, state["kelvin"])]
    if zone in COLOUR_ZONES and state.get("hue") is not None:
        saturation = state.get("saturation") or 0
        rgb = colorsys.hsv_to_rgb(state["hue"] / 360, saturation / 100, 1)
        return [colour(zone, tuple(round(value * 255) for value in rgb))]
    return []


def zone_frames(zones, zone):
    """The frames that make the lamp show the current state of one zone."""
    if not zones[zone]["on"]:
        return [switch(zone, False)]
    return [switch(zone, True), *_look(zones, zone), brightness(zone, zones[zone]["brightness"])]


def section_set(zones):
    """The frames that make the lamp show every zone: the offs first, then each lit zone."""
    active = lit(zones)
    frames = [switch(name, False) for name in ZONES if name not in active]
    for name in active:
        frames.extend(zone_frames(zones, name))
    return frames


def section_switches(zones):
    """The frames that switch every zone as the state says, with no colour or brightness.

    A power-only On sends these, so the lamp keeps its own mode (such as a Govee app
    scene) on the sections it lights.
    """
    active = lit(zones)
    return ([switch(name, False) for name in ZONES if name not in active]
            + [switch(name, True) for name in active])


def paint(zones, rgb, kelvin, percent):
    """Sync frames: every lit colour zone takes the colour (or the white) and the brightness."""
    frames = []
    for name in COLOUR_ZONES:
        if zones[name]["on"]:
            frames.append(white(name, kelvin) if kelvin else colour(name, rgb))
            frames.append(brightness(name, percent))
    return frames


class Pacer:
    """Spaces the datagrams to each sectioned lamp at least ``gap`` seconds apart.

    One pacer is shared by every writer to the lamp: the HomeKit authority books
    a slot and waits for it, while the render loop only takes a slot that is free
    now and otherwise leaves the lamp to a later tick, so it never waits.
    """

    def __init__(self, gap=GAP, wait_limit=WAIT_LIMIT):
        self.gap, self.wait_limit = gap, wait_limit
        self.lock = threading.Lock()
        self.free = {}

    def try_claim(self, key, now):
        """Take the slot at ``now`` when it is free; False leaves it untouched."""
        with self.lock:
            if now + 1e-9 < self.free.get(key, float("-inf")):
                return False
            self.free[key] = now + self.gap
            return True

    def reserve(self, key, now):
        """Book the next free slot and return the seconds to wait for it."""
        with self.lock:
            wait = max(0.0, min(self.free.get(key, float("-inf")) - now, self.wait_limit))
            self.free[key] = now + wait + self.gap
            return wait
