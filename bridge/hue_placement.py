"""Where the Hue app places each light of the desk Entertainment area.

The Hue app shows and edits a light's place in an Entertainment area: a gradient
light by its start and end (two positions), any other light at one position. Until
a light has such a place, the app does not let the owner finish the placement ("One
or more of your gradient lights aren't set up yet"). The stream channels and their
positions stay fixed.

``state/hue-placement.json`` holds ``{light id_v1: [positions]}`` as the app last
sent it; diyHue does not keep the positions of an Entertainment area update. A light
without a Light Studio row is shown from it.

A light with a Light Studio row is shown where Light Studio places it, and a move
in the app moves its row (see docs/design/2026-12-01-hue-placement-sync.md). The
Hue area's left-right axis ``x`` spans the Light Studio wall from -200 to 400 cm,
its height ``z`` 0 to 300 cm; its depth ``y`` runs from the front wall (1) to 300 cm
(-1): ``y = 1 - depth / 150``. A light's place is its row's ``positionCm``. An end of
a light past the wall shows at the area's edge.
"""

import json

from desk_layout import ROOM_DEPTH, screen_size
from hue_identity import _replace
from light_geometry import geometry_for, zone_points

FILE = "hue-placement.json"
AXES = ("x", "y", "z")
# Light Studio wall (cm): x from -200 to 400, height from 0 to 300.
WALL_X, WALL_HEIGHT = (-200, 400), (0, 300)
GRID_CM = 5
# A move of an axis below this (centimeters) is the same number sent again.
SAME_CM = 0.05


def _area(value):
    # A light's end can reach past the wall (a strip along a screen at its edge); the
    # Hue area ends at 1, and the app refuses a position beyond it.
    return min(1, max(-1, round(value, 6)))


def to_hue(x, height, depth):
    """A Hue position from a Light Studio place in centimeters, inside the Hue area:
    the wall point (``x``, ``height``) and the ``depth`` from the front wall."""
    return {"x": _area((2 * x - sum(WALL_X)) / (WALL_X[1] - WALL_X[0])),
            "y": _area(1 - depth / (ROOM_DEPTH / 2)),
            "z": _area((2 * height - sum(WALL_HEIGHT)) / (WALL_HEIGHT[1] - WALL_HEIGHT[0]))}


def from_hue(position):
    """The Light Studio (x, height, depth) place in centimeters of a Hue position."""
    return (position["x"] * (WALL_X[1] - WALL_X[0]) / 2 + sum(WALL_X) / 2,
            position["z"] * (WALL_HEIGHT[1] - WALL_HEIGHT[0]) / 2 + sum(WALL_HEIGHT) / 2,
            (1 - position["y"]) * (ROOM_DEPTH / 2))


def on_screen(row):
    return geometry_for(row)["kind"] == "screen"


def follows_screen(row, screen):
    """True for the monitor strip of a room with a screen: it shows along the screen.
    Without a screen it stands at its own place like any light."""
    return on_screen(row) and screen is not None


def _places(row, screen, gradient, zones):
    """The (x, height, depth) places a light shows at: the monitor strip from the
    screen's left to its right edge at its middle and depth, a gradient light by its
    first and last zone, any other light at its zone."""
    if follows_screen(row, screen):
        center = screen["positionCm"]
        half = screen_size({"screen": screen})[0] / 2
        return [(center["x"] - half, center["height"], center["depth"]),
                (center["x"] + half, center["height"], center["depth"])]
    depth = row["positionCm"]["depth"]
    points = zone_points(row, screen, zones)
    points = [points[0], points[-1]] if gradient else [points[len(points) // 2]]
    return [(x, height, depth) for x, height in points]


def shown(row, screen, gradient, zones):
    """Where the Hue app shows a light of Light Studio ``row``."""
    return [to_hue(*place) for place in _places(row, screen, gradient, zones)]


def _middle(positions):
    places = [from_hue(position) for position in positions]
    return tuple(sum(axis) / len(places) for axis in zip(*places))


# Each axis of a row's ``positionCm`` with the range it moves in.
AXIS_RANGES = (("x", WALL_X), ("height", WALL_HEIGHT), ("depth", (0, ROOM_DEPTH)))


def _wall(value, bounds):
    """``(snapped, left over)``: ``value`` inside ``bounds`` (both on the grid), on the
    grid, and what the grid step left of it. A part past the wall is not left over."""
    clamped = min(bounds[1], max(bounds[0], value))
    snapped = round(clamped / GRID_CM) * GRID_CM
    return snapped, clamped - snapped


def baseline(positions):
    """``{axis: centimeters}``: where the app puts a light, the middle of its positions
    on each axis of a row's ``positionCm``."""
    return {axis: middle for (axis, _), middle in zip(AXIS_RANGES, _middle(positions))}


def moved(row, screen, before, after, remainder=None):
    """``(position, remainder, baseline)`` for a light the app moved from the
    ``baseline`` ``before`` to the positions ``after``.

    ``position`` is the row's new ``positionCm``, or None when it stays: an echo, a
    move below the grid step, or the monitor strip of a room with a screen, which
    follows the screen (``screen`` is the room's, or None).
    ``remainder`` is what the grid step left of the move on each axis, ``{axis: (at,
    left)}``: ``left`` centimeters (at most half a step), which the next update adds to
    its own move while the row still holds the coordinate ``at`` on that axis. An update
    that sees another coordinate there, moved or not, ends it. ``remainder`` is the one
    the previous update returned. The returned ``baseline`` is what the next update is
    measured from: ``after``, except for an axis the app moved by less than ``SAME_CM``
    (so resent numbers cannot matter): that one keeps its ``before`` value and its
    remainder, and the row's place on it, which Light Studio may have changed. Small
    moves of such an axis add up against that value until they pass ``SAME_CM``. A
    baseline holds the middle of the positions, so a change of their number alone moves
    nothing."""
    if follows_screen(row, screen):
        return None, dict(remainder or {}), baseline(after)
    remainder, kept = dict(remainder or {}), dict(before)
    position = row["positionCm"]
    result = dict(position)
    for (axis, bounds), new in zip(AXIS_RANGES, _middle(after)):
        at, owed = remainder.get(axis, (None, 0))
        if at != position[axis]:
            # Light Studio moved the light here: whatever the grid step left is gone,
            # whether or not the app moves this axis now.
            remainder.pop(axis, None)
            owed = 0
        shift = new - before[axis]
        if abs(shift) >= SAME_CM:
            snapped, left = _wall(position[axis] + owed + shift, bounds)
            result[axis], remainder[axis] = snapped, (snapped, left)
            kept[axis] = new
    return (None if result == position else result), remainder, kept


class InvalidPlacement(ValueError):
    """A placement the Hue app would not send."""


def _position(value):
    if not isinstance(value, dict) or set(AXES) - set(value):
        raise InvalidPlacement("A position needs x, y and z")
    result = {}
    for axis in AXES:
        number = value[axis]
        # The comparison also refuses NaN, infinities and integers too large for
        # a float.
        if (isinstance(number, bool) or not isinstance(number, (int, float))
                or not -1 <= number <= 1):
            raise InvalidPlacement("A position is a number from -1 to 1 on each axis")
        result[axis] = number
    return result


def _positions(value, gradient):
    if not isinstance(value, list) or len(value) != (2 if gradient else 1):
        raise InvalidPlacement("A gradient light has two positions, any other light one")
    return [_position(item) for item in value]


def validate(locations, services):
    """``{light id_v1: positions}`` from the ``locations`` of an area update.

    ``services`` maps each entertainment service id of the area to ``(light id_v1,
    gradient)``.
    """
    rows = locations.get("service_locations") if isinstance(locations, dict) else None
    if not isinstance(rows, list):
        raise InvalidPlacement("The locations need service_locations")
    placement = {}
    for row in rows:
        service = row.get("service") if isinstance(row, dict) else None
        rid = service.get("rid") if isinstance(service, dict) else None
        if not isinstance(rid, str) or rid not in services:
            raise InvalidPlacement("A location names a light outside the area")
        light, gradient = services[rid]
        placement[light] = _positions(row.get("positions"), gradient)
    return placement


def load(state, services):
    """The saved placement, or ``{}`` when there is none or it is not valid."""
    try:
        data = json.loads((state / FILE).read_text())
    except (OSError, ValueError):
        return {}
    gradients = dict(services.values())
    if not isinstance(data, dict) or set(data) - set(gradients):
        return {}
    try:
        return {light: _positions(positions, gradients[light])
                for light, positions in data.items()}
    except InvalidPlacement:
        return {}


def save(state, placement):
    _replace(state / FILE, json.dumps(placement, sort_keys=True).encode())
