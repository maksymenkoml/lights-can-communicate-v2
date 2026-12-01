"""Where the Hue app places each light of the desk Entertainment area.

The Hue app shows and edits a light's place in an Entertainment area: a gradient
light by its start and end (two positions), any other light at one position. Until
a light has such a place, the app does not let the owner finish the placement ("One
or more of your gradient lights aren't set up yet"). The place is only shown: the
stream channels and their positions stay as the desk layout fixes them, so the Sync
Box and the calibration never change with it.

``state/hue-placement.json`` holds ``{light id_v1: [positions]}`` as the app last
sent it; diyHue does not keep the positions of an Entertainment area update.
"""

import json

from hue_identity import _replace

FILE = "hue-placement.json"
AXES = ("x", "y", "z")


class InvalidPlacement(ValueError):
    """A placement the Hue app would not send."""


def default(channels, gradient):
    """The channels that place a light: a gradient light from its first to its last
    channel, any other light at its first channel."""
    return [channels[0], channels[-1]] if gradient else [channels[0]]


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
