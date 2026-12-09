"""Validated front-wall geometry for the six selected desk light roles."""

import copy
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from pathlib import Path

ROLES = {
    "govee-left": "left",
    "govee-right": "right",
    "hue-monitor": "hue-monitor",
    "play-left": "play-left",
    "play-center": "play-center",
    "play-right": "play-right",
}
# Every row is addressed by its row (registry light) id.
GOVEE_ROWS = ("govee-left", "govee-right")
PREVIEW_FIELDS = {
    "id",
    "scale",
    "positionCm",
    "orientation",
    "shape",
    "model",
    "name",
    "short",
    "zones",
    "rate",
    "enabled",
    "syncRole",
    "sceneScale",
    "calibration",
}
# Version 4 adds the optional row field ``syncRole``. Version 5 adds the second
# (scene) configuration: row ``sceneScale`` and top-level ``sceneZone``,
# ``syncFalloff`` and ``sceneFalloff``. Stored version 3 and 4 files load and are
# returned as version 5; writes must use LAYOUT_VERSION. Version 6 adds the
# optional Govee row field ``calibration`` (see govee_calibration.py); older
# files load as version 6 without it. Version 7 replaces ``monitorInches`` with the
# ``screen`` object (position and diagonal); older files load with a screen taken
# from their ``hue-monitor`` row and ``monitorInches``. Version 8 replaces ``desk``
# with ``furniture``, a list of desks and cabinets, and makes the screen optional:
# a monitor or a TV standing on a piece (``on``) or hanging on the wall (``on``
# null). Older files load with their desk as the first piece and a monitor on it.
# Version 9 adds depth in cm from the front wall: ``depth`` in every ``positionCm``
# (lights and screen), ``depth`` (the back edge) and ``deep`` (front-to-back size) on
# every piece, and the top-level ``seat`` (the owner's eye), present only with a
# screen. Older files load with realistic defaults (see ``default_depth``).
# Version 10 leaves the owner names of the role lamps to the name store
# (lamp_names.py): a role row carries no ``name``. An older file's role names are
# ignored when it is read; ``legacy_role_names`` still reads them from the file once.
LAYOUT_VERSION = 10
LAYOUT_VERSIONS = (3, 4, 5, 6, 7, 8, 9, LAYOUT_VERSION)
# Calibration controls of a Govee row: name -> (lowest, highest). Zero is neutral;
# an all-zero calibration is not stored. The migrated Govee rows and every enrolled
# device row take one; the layout does not know a device's provider, and the
# adapter applies a calibration only to a Govee light.
CALIBRATION_RANGES = {"warmth": (-100, 100), "tint": (-100, 100), "lowLight": (0, 100)}
CALIBRATION_ROWS = ("govee-left", "govee-right")
DEVICE_ROW = re.compile(r"device-[a-f0-9]{32}\Z")
# A piece of furniture: its id, and the width and height ranges of each kind (cm).
PIECE_ID = re.compile(r"piece-[0-9a-f]{8}\Z")
PIECE_SIZES = {"desk": ((80, 240), (50, 120)), "cabinet": ((20, 300), (20, 150))}
# The front-to-back size ``deep`` of each kind: (lowest, highest), and the default of a
# piece migrated from before version 9 (cm).
PIECE_DEEP = {"desk": ((40, 120), 70), "cabinet": ((20, 80), 40)}
# Depth of the room, from the front wall (cm).
ROOM_DEPTH = 300
# The seat is the owner's eye: height range and the default depth and height (cm).
SEAT_HEIGHT = (80, 200)
SEAT_DEFAULT = {"depth": 130, "height": 115}
# Depth given to a position that has none (files before version 9): in front of the
# back edge of the piece it stands on, a screen on a piece, and anything else (cm).
DEPTH_DEFAULTS = {"on_piece": 20, "free": 30, "screen_on_piece": 15}
MAX_PIECES = 12
# The desk of a layout before version 8 becomes this piece.
MIGRATED_DESK = "piece-00000001"
# The diagonal of the display (a monitor or a TV) in inches.
DISPLAY_INCHES = (19, 100)


def _lamp_types():
    """Import the core's lamp type vocabulary wherever this module runs.

    The adapter archive holds the core package next to this module. The gateway
    gets the archive mounted next to its modules (the development Compose file
    mounts the package there), and a source checkout has the package one level up.
    """
    try:
        from lights_can_communicate_v2_core import lamp_types
    except ModuleNotFoundError:
        here = Path(__file__).resolve().parent
        archive, package = "lights-can-communicate-v2.pyz", "lights_can_communicate_v2_core"
        for path, present in ((here / archive, (here / archive).is_file()),
                              (here, (here / package).is_dir()),
                              (here.parent, (here.parent / package).is_dir())):
            if present and str(path) not in sys.path:
                sys.path.append(str(path))
        from lights_can_communicate_v2_core import lamp_types
    return lamp_types


# Lamp types (the core vocabulary): the drawing of a lamp, stored as its ``shape``.
# A floor-mount type (the floor column, an uplighter, a floor lamp with a shade) is
# anchored FLOOR_ANCHOR_CM above its base, a surface type (a table lamp) at the top it
# stands on; the light strip and the bar (a Play) keep their own anchors, and every
# other type is a point light.
LAMP_TYPES = _lamp_types().TYPES
SHAPES = tuple(LAMP_TYPES)
FLOOR_ANCHOR_CM = 60
# Fade switches are stored only when they differ from these defaults.
FALLOFF_DEFAULTS = {"syncFalloff": True, "sceneFalloff": False}
# "off" switches a role lamp off for each Sync session (see sync_off.py); only the
# six role rows accept it. Discovered and unbound rows keep "sync" or "own".
SYNC_ROLES = ("sync", "own", "off")
# Owner name of a role lamp as an older file stored it ("name" on the six role rows,
# before version 10). The Hue roles are also written to the physical Hue light, whose
# name holds 32 characters.
NAME_LIMIT = 35
HUE_NAME_LIMIT = 32
HUE_LAYOUT_ROLES = ("hue-monitor", "play-left", "play-center", "play-right")


def owner_name(value, key):
    """Return the stripped owner name of role row ``key`` or raise ValueError."""
    limit = HUE_NAME_LIMIT if key in HUE_LAYOUT_ROLES else NAME_LIMIT
    if not isinstance(value, str):
        raise ValueError("Invalid lamp name")
    name = value.strip()
    if (not 1 <= len(name) <= limit
            or any(unicodedata.category(char).startswith("C") for char in name)):
        raise ValueError("Invalid lamp name")
    return name


def layout_event(resource):
    """Match the base bridge's complete Entertainment update event contract."""
    return {
        "creationtime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "id": str(uuid.uuid4()),
        "type": "update",
        "data": [copy.deepcopy(resource)],
    }


def calibration_values(value):
    """Validate a row calibration; missing controls are zero."""
    if not isinstance(value, dict) or set(value) - set(CALIBRATION_RANGES):
        raise ValueError("Invalid calibration")
    result = {}
    for name, (low, high) in CALIBRATION_RANGES.items():
        item = value.get(name, 0)
        if type(item) is not int or not low <= item <= high:
            raise ValueError("Invalid calibration " + name)
        result[name] = item
    return result


def number(value, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("Invalid layout number")
    return value


def grid_position(point, depth_required=True):
    """Return a validated position on the five-cm grid: ``{"x", "height", "depth"}`` in
    version 9, ``{"x", "height"}`` in older files (``depth_required`` false)."""
    keys = {"x", "height", "depth"} if depth_required else {"x", "height"}
    if not isinstance(point, dict) or set(point) != keys:
        raise ValueError("Expected centimeter coordinates")
    x, height = number(point["x"], -200, 400), number(point["height"], 0, 300)
    values = [x, height]
    if depth_required:
        values.append(number(point["depth"], 0, ROOM_DEPTH))
    if any(not math.isclose(v / 5, round(v / 5), abs_tol=1e-7) for v in values):
        raise ValueError("Position must be on the five-centimeter grid")
    result = {"x": x, "height": height}
    if depth_required:
        result["depth"] = values[2]
    return result


def on_grid(value):
    if not math.isclose(value / 5, round(value / 5), abs_tol=1e-7):
        raise ValueError("Position must be on the five-centimeter grid")
    return value


def validate_furniture(value, depth_required=True):
    """Validate the ``furniture`` list: desks and cabinets on the floor. A piece before
    version 9 has no depth: it stands at the wall with its kind's default ``deep``."""
    if not isinstance(value, list) or len(value) > MAX_PIECES:
        raise ValueError("Expected at most twelve pieces of furniture")
    result, seen = [], set()
    keys = {"id", "kind", "x", "width", "height"}
    for piece in value:
        if not isinstance(piece, dict) or set(piece) != (
                keys | {"depth", "deep"} if depth_required else keys):
            raise ValueError("Expected a piece of furniture")
        identifier, kind = piece["id"], piece["kind"]
        if not isinstance(identifier, str) or not PIECE_ID.match(identifier) or identifier in seen:
            raise ValueError("Invalid or duplicate piece of furniture")
        if kind not in PIECE_SIZES:
            raise ValueError("Unknown kind of furniture")
        seen.add(identifier)
        (low_width, high_width), (low_height, high_height) = PIECE_SIZES[kind]
        (low_deep, high_deep), default_deep = PIECE_DEEP[kind]
        depth = (on_grid(number(piece["depth"], 0, ROOM_DEPTH)) if depth_required else 0)
        deep = number(piece["deep"], low_deep, high_deep) if depth_required else default_deep
        if depth + deep > ROOM_DEPTH:
            raise ValueError("The piece of furniture leaves the room")
        result.append({"id": identifier, "kind": kind, "x": on_grid(number(piece["x"], -200, 400)),
                       "width": number(piece["width"], low_width, high_width),
                       "height": number(piece["height"], low_height, high_height),
                       "depth": depth, "deep": deep})
    return result


def default_screen_depth(support, furniture):
    """Depth of a screen from before version 9: on a piece it stands 15 cm in front of
    the piece's back edge; hanging (``support`` None) it is on the wall. A migrated piece
    is at least 20 cm deep (``PIECE_DEEP``), so the default stays on it."""
    if support is None:
        return 0
    piece = next(piece for piece in furniture if piece["id"] == support)
    return piece["depth"] + DEPTH_DEFAULTS["screen_on_piece"]


def default_depth(device, furniture, screen):
    """Depth of a validated row from before version 9 (it has ``positionCm`` x and
    height): the monitor strip takes the screen's depth; a bar (a Play) or a table lamp
    over a piece stands 20 cm in front of its back edge (on the piece, see
    ``default_screen_depth``), a table lamp only when it stands on the top; any other
    light is 30 cm from the wall."""
    position = device["positionCm"]
    if device["id"] == "hue-monitor" and screen is not None:
        return screen["positionCm"]["depth"] if "positionCm" in screen else screen["depth"]
    shape = row_shape(device)
    if shape in ("bar", "table"):
        for piece in furniture:
            if (abs(position["x"] - piece["x"]) <= piece["width"] / 2
                    and (shape == "bar" or position["height"] == piece["height"])):
                return piece["depth"] + DEPTH_DEFAULTS["on_piece"]
    return DEPTH_DEFAULTS["free"]


def validate_screen(value, furniture, depth_required=True):
    """Validate the ``screen``: one display, a monitor or a TV alike, standing on a
    piece or hanging (``on`` null). Its height rises to the minimum. Before version 9
    the position has no depth and gets the default one."""
    if not isinstance(value, dict) or set(value) != {"positionCm", "inches", "on"}:
        raise ValueError("Expected the screen position, size and support")
    inches = number(value["inches"], *DISPLAY_INCHES)
    if value["on"] is not None and value["on"] not in {piece["id"] for piece in furniture}:
        raise ValueError("The screen stands on a piece that is not in the room")
    position = grid_position(value["positionCm"], depth_required)
    position["height"] = max(position["height"],
                             minimum_anchor_height({"id": "hue-monitor"}, inches))
    if not depth_required:
        position["depth"] = default_screen_depth(value["on"], furniture)
    return {"positionCm": position, "inches": inches, "on": value["on"]}


def screen_support(layout):
    """Return the piece the screen of a validated layout stands on, or None."""
    screen = layout.get("screen")
    if screen is None or screen["on"] is None:
        return None
    return next(piece for piece in layout["furniture"] if piece["id"] == screen["on"])


def validate_seat(value, screen):
    """Validate the version 9 ``seat``, the owner's eye: ``{"x", "depth", "height"}`` on
    the five-cm grid. It belongs to a room with a screen; without one it is refused.
    A missing seat (None) becomes the default one, below the screen's centre."""
    if screen is None:
        if value is not None:
            raise ValueError("A seat needs a screen")
        return None
    if value is None:
        return {"x": screen["positionCm"]["x"], **SEAT_DEFAULT}
    if not isinstance(value, dict) or set(value) != {"x", "depth", "height"}:
        raise ValueError("Expected the seat position")
    return {"x": on_grid(number(value["x"], -200, 400)),
            "depth": on_grid(number(value["depth"], 0, ROOM_DEPTH)),
            "height": on_grid(number(value["height"], *SEAT_HEIGHT))}


def validate_sync_box(value):
    """Validate where the Sync Box lies along the desktop: ``{"x"}`` on the five-cm grid.

    Light Studio stores it once the owner drags the box; without it the box sits beside
    the monitor stand.
    """
    if not isinstance(value, dict) or set(value) != {"x"}:
        raise ValueError("Expected the Sync Box position")
    return {"x": on_grid(number(value["x"], -200, 400))}


def screen_size(layout):
    """Return the (width, height) in cm of the 16:9 screen of a validated layout."""
    width = layout["screen"]["inches"] * 2.54 * 16 / math.hypot(16, 9)
    return width, width * 9 / 16


def validate_layout(value):
    allowed = {"version", "gridStepCm", "room", "desk", "monitorInches", "screen", "seat",
               "furniture", "devices", "syncZone", "sceneZone", "syncBox", *FALLOFF_DEFAULTS}
    version = value.get("version") if isinstance(value, dict) else None
    if (not isinstance(value, dict) or set(value) - allowed or type(version) is not int
            or version not in LAYOUT_VERSIONS):
        raise ValueError("Expected a desk layout of version three to ten")
    # Version 9 added depth and the seat; version 10 only left the role names out.
    current = version >= 9
    if "seat" in value and not current:
        raise ValueError("Only version nine and later carry a seat")
    if version >= 8:
        if "desk" in value or "monitorInches" in value or "furniture" not in value:
            raise ValueError("Version eight carries furniture, not a desk")
    elif ("furniture" in value or (version == 7) != ("screen" in value)
          or (version == 7 and "monitorInches" in value)):
        raise ValueError("Version seven carries the screen object, older versions monitorInches")
    if value.get("gridStepCm", 5) != 5:
        raise ValueError("Desk placement requires a five-centimeter grid")
    if version >= 8:
        furniture = validate_furniture(value["furniture"], current)
    else:
        desk = value.get("desk")
        if not isinstance(desk, dict) or set(desk) != {"width", "height"}:
            raise ValueError("Expected desk dimensions")
        # Before version 8 the desk stood at the room axis.
        furniture = validate_furniture([{"id": MIGRATED_DESK, "kind": "desk", "x": 100, **desk}],
                                       False)
    room = value.get("room", "Mykola Office")
    if not isinstance(room, str) or not 1 <= len(room) <= 40:
        raise ValueError("Invalid room name")
    devices = value.get("devices")
    # Any set of lamps: the six migrated rows are optional like every other row.
    if not isinstance(devices, list) or len(devices) > 12:
        raise ValueError("Expected at most twelve layout rows")
    result = {
        "version": LAYOUT_VERSION,
        "gridStepCm": 5,
        "room": room,
        "furniture": furniture,
        "devices": [],
    }
    if version >= 8:
        screen = (validate_screen(value["screen"], furniture, current)
                  if value.get("screen") is not None else None)
    elif version == 7:
        old = value["screen"]
        if not isinstance(old, dict) or set(old) != {"positionCm", "inches"}:
            raise ValueError("Expected the screen position and size")
        # Version 7 knew monitors only: 19-55 inches.
        number(old["inches"], 19, 55)
        screen = validate_screen({**old, "on": MIGRATED_DESK}, furniture, False)
    else:
        # Before version 7 the monitor row carries the screen position (below).
        screen = {"inches": number(value.get("monitorInches"), 19, 55), "on": MIGRATED_DESK,
                  "depth": default_screen_depth(MIGRATED_DESK, furniture)}
    seen = set()
    for row in devices:
        if not isinstance(row, dict) or set(row) - PREVIEW_FIELDS:
            raise ValueError("Unknown layout device fields")
        key = row.get("id")
        if not isinstance(key, str) or key in seen:
            raise ValueError("Invalid or duplicate layout device")
        real = re.fullmatch(r"device-[a-f0-9]{32}", key) is not None
        if key not in ROLES and not re.fullmatch(r"virtual-[a-z0-9]{1,32}", key) and not real:
            raise ValueError("Unknown layout identity")
        seen.add(key)
        position = grid_position(row.get("positionCm"), current)
        x, height = position["x"], position["height"]
        orientation = row.get("orientation", "horizontal")
        if orientation not in ("horizontal", "vertical"):
            raise ValueError("Unknown orientation")
        device = {
            "id": key,
            "scale": number(row.get("scale"), 0, 100),
            "positionCm": {"x": x, "height": height},
            "orientation": orientation,
        }
        enabled = row.get('enabled', True)
        if type(enabled) is not bool:
            raise ValueError('Invalid composition membership')
        if not enabled:
            device['enabled'] = False
        # "sync" is the default and is never stored; "own" keeps the lamp's own
        # light during Sync and "off" switches it off while Sync runs. Both exclude
        # the lamp from the composition; outside Sync it still gets scenes.
        sync_role = row.get("syncRole", "sync")
        if (type(sync_role) is not str or sync_role not in SYNC_ROLES
                or (sync_role == "off" and key not in ROLES)):
            raise ValueError("Invalid Sync role")
        if sync_role != "sync":
            device["syncRole"] = sync_role
        if "calibration" in row:
            if key not in CALIBRATION_ROWS and not DEVICE_ROW.match(key):
                raise ValueError("Only a Govee lamp takes a calibration")
            values = calibration_values(row["calibration"])
            if any(values.values()):
                device["calibration"] = values
        # The without-Sync correction is the row's own value. A row without it
        # (older files and clients) gets a copy of the Sync correction, which is
        # what scenes used before; it then changes independently.
        device["sceneScale"] = (number(row["sceneScale"], 0, 100)
                                if row.get("sceneScale") is not None else device["scale"])
        if key in ROLES and version == LAYOUT_VERSION and "name" in row:
            # Owner names live in the name store; an older file's name is dropped here.
            raise ValueError("A role row carries no name")
        if key.startswith("virtual-"):
            shape, name = row.get("shape"), row.get("name", "Нова лампа")
            if (
                shape not in SHAPES
                or not isinstance(name, str)
                or len(name) > 35
            ):
                raise ValueError("Invalid unbound drawing")
            device.update(shape=shape, name=name)
        if real:
            name, model, shape, zones = (row.get(field) for field in
                                        ("name", "model", "shape", "zones"))
            if (not isinstance(name, str) or not 1 <= len(name) <= 80
                    # A light whose device reports no model keeps an empty one.
                    or not isinstance(model, str) or len(model) > 64
                    or shape not in SHAPES
                    or type(zones) is not int or not 1 <= zones <= 32):
                raise ValueError("Invalid identity-bound layout metadata")
            device.update(name=name, model=model, shape=shape, zones=zones)
        device['positionCm']['height'] = max(height, minimum_anchor_height(
            device, screen["inches"] if screen is not None else None))
        device['positionCm']['depth'] = (position["depth"] if current
                                         else default_depth(device, furniture, screen))
        if key == "hue-monitor" and screen is not None:
            if "positionCm" in screen:
                # The screen is authoritative: its row follows it.
                device["positionCm"] = copy.deepcopy(screen["positionCm"])
            else:
                screen["positionCm"] = copy.deepcopy(device["positionCm"])
        result["devices"].append(device)
    if screen is not None:
        if "positionCm" not in screen:
            # Before version seven the monitor row carried the screen position.
            raise ValueError("An older layout needs its monitor row")
        # One key order for every version: Light Studio compares layouts as JSON text.
        result["screen"] = {key: screen[key] for key in ("positionCm", "inches", "on")}
    seat = validate_seat(value.get("seat"), result.get("screen"))
    if seat is not None:
        result["seat"] = seat
    if value.get("syncBox") is not None:
        result["syncBox"] = validate_sync_box(value["syncBox"])
    if value.get('syncZone') is not None:
        from sync_zone import validate_zone

        result['syncZone'] = validate_zone(value['syncZone'])
    if value.get('sceneZone') is not None:
        from sync_zone import validate_zone

        result['sceneZone'] = validate_zone(value['sceneZone'])
    for field, default in FALLOFF_DEFAULTS.items():
        flag = value.get(field, default)
        if type(flag) is not bool:
            raise ValueError("Invalid fade switch")
        if flag is not default:
            result[field] = flag
    return result


def composed(device):
    """A validated row takes part in the Sync composition ("own" and "off" do not)."""
    return device.get("enabled", True) and device.get("syncRole", "sync") == "sync"


def row_shape(device):
    """The drawing shape of a row: the role rows have theirs, other rows store it."""
    identifier = device['id']
    return ('floor' if identifier in ('govee-left', 'govee-right') else
            'bar' if identifier in ('play-left', 'play-center', 'play-right')
            else device.get('shape'))


def row_mount(device):
    """The mount of a row's type (floor, surface, wall, ceiling or free), or None."""
    entry = LAMP_TYPES.get(row_shape(device))
    return entry["mount"] if entry is not None else None


def minimum_anchor_height(device, monitor_inches):
    """Keep the complete schematic body above the floor on the five-cm grid."""
    identifier = device['id']
    if identifier == 'hue-monitor' and monitor_inches is not None:
        display_height = monitor_inches * 2.54 * 9 / math.hypot(16, 9)
        return math.ceil((display_height / 2 + 4.8) / 5) * 5
    shape = row_shape(device)
    mount = row_mount(device)
    if mount == 'floor':
        return FLOOR_ANCHOR_CM
    if mount == 'surface':
        # A table lamp stands on its foot: the anchor is the surface it stands on.
        return 0
    return 15 if shape == 'bar' and device.get('orientation') == 'vertical' else 5


def positions(layout, gradient=True):
    devices = {row["id"]: row for row in layout["devices"] if row["id"] in ROLES}
    monitor = layout["screen"]["positionCm"]
    width, height = screen_size(layout)

    def point(x, h):
        return (
            round(max(-1, min(1, (x - monitor["x"]) / width * 0.8)), 6),
            0.8,
            round(max(-1, min(1, (h - monitor["height"]) / height * 0.8)), 6),
        )

    result = [(0, 0.8, 0)] * (18 if gradient else 14)
    for key, channels in (("govee-left", [0, 14, 15]), ("govee-right", [1, 16, 17])):
        position = devices[key]["positionCm"]
        # The schematic's floor-lamp anchor is 60 cm above its base.
        base = position["height"] - FLOOR_ANCHOR_CM
        fractions = [0.15, 0.5, 0.85] if gradient else [0.5]
        for channel, fraction in zip(channels, fractions):
            result[channel] = point(position["x"], base + 136 * fraction)
        if gradient:
            low, high = result[channels[0]][2], result[channels[2]][2]
            if high - low < 0.1:
                low = max(-1, min(0.9, (low + high) / 2 - 0.05))
                high = low + 0.1
            for channel, z in zip(channels, (low, (low + high) / 2, high)):
                result[channel] = (result[channel][0], 0.8, round(z, 6))
    result[2:11] = [
        (-0.4, 0.8, -0.4),
        (-0.4, 0.8, 0),
        (-0.4, 0.8, 0.4),
        (-0.22, 0.8, 0.4),
        (0, 0.8, 0.4),
        (0.22, 0.8, 0.4),
        (0.4, 0.8, 0.4),
        (0.4, 0.8, 0),
        (0.4, 0.8, -0.4),
    ]
    for key, channel in (("play-left", 11), ("play-center", 12), ("play-right", 13)):
        position = devices[key]["positionCm"]
        result[channel] = point(position["x"], position["height"])
    return result


class LayoutStore:
    def __init__(self, path, native=None, migrated=None):
        self.path = Path(path)
        # Channel count of each native Hue light outside the migrated rows; its
        # Sync zones follow its channels (see sync_projection.sync_profile).
        self.native = dict(native or {})
        # The migrated Hue lights the registry drives, or None for all of them.
        self.migrated = None if migrated is None else frozenset(migrated)
        self.lock = threading.RLock()
        self.signature = None
        self.data = None
        self.fade_cache = None

    def snapshot(self):
        with self.lock:
            try:
                stat = self.path.stat()
                signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if signature != self.signature:
                    data = validate_layout(json.loads(self.path.read_text()))
                    self.data, self.signature = data, signature
            except (OSError, ValueError, TypeError):
                pass
            return copy.deepcopy(self.data)

    @staticmethod
    def digest(data):
        return (
            hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() if data else None
        )

    def revision(self):
        return self.digest(self.snapshot())

    def generation(self):
        """Changes with every save of the file, also one that writes the same content
        (a light moved away and back), or None without a file."""
        try:
            stat = self.path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size, stat.st_ino)

    def response(self):
        data = self.snapshot()
        return {"layout": data, "revision": self.digest(data)}

    @staticmethod
    def _row(device, key):
        """True when ``key`` is the row's id (a registry light id)."""
        return device["id"] == key

    def scale(self, key, fallback):
        data = self.snapshot()
        if data:
            for device in data["devices"]:
                if self._row(device, key):
                    return device["scale"] / 100
        return fallback

    def legacy_role_names(self):
        """Return ``{light id: name}`` of the role names a file from before version 10
        stores, read from the file itself (the layout in use no longer carries them), or
        ``{}``. A name that the old rules refused is skipped. The name store takes them
        once as its seed. A read error raises ``OSError``: it is not a file without names."""
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}
        version = raw.get("version") if isinstance(raw, dict) else None
        rows = raw.get("devices") if isinstance(raw, dict) else None
        if type(version) is not int or version >= LAYOUT_VERSION or not isinstance(rows, list):
            return {}
        result = {}
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or key not in ROLES or row.get("name") is None:
                continue
            try:
                result[key] = owner_name(row["name"], key)
            except ValueError:
                continue
        return result

    def scene_scale(self, key, fallback):
        """Return the without-Sync correction (row ``sceneScale``)."""
        data = self.snapshot()
        if data:
            for device in data["devices"]:
                if self._row(device, key):
                    return device["sceneScale"] / 100
        return fallback

    def calibration(self, light):
        """Return the calibration of the Govee row ``light`` (zero if none)."""
        data = self.snapshot()
        for device in (data or {}).get("devices", []):
            if device["id"] == light:
                return dict(device.get("calibration") or calibration_values({}))
        return calibration_values({})

    def _member(self, role, fallback, test):
        data = self.snapshot()
        if data:
            for device in data['devices']:
                if self._row(device, role):
                    return test(device)
        elif self.path.exists():
            # A corrupt saved selection is not permission to resume every lamp.
            return False
        return fallback

    def enabled(self, role, fallback=True):
        """Return Sync composition membership: removed and own-light rows are excluded."""
        return self._member(role, fallback, composed)

    def present(self, role, fallback=True):
        """Return scene membership: every lamp that is not removed, own light included."""
        return self._member(role, fallback, lambda device: device.get("enabled", True))

    def sync_off_roles(self):
        """Return the present role lamps that Sync switches off ("off"), in layout order."""
        data = self.snapshot()
        if not data:
            return []
        return [device["id"] for device in data["devices"]
                if device["id"] in ROLES and device.get("enabled", True)
                and device.get("syncRole") == "off"]

    def scene_fade(self):
        """Return the scene fade gains per role (all 1 while the fade is off), or None."""
        from sync_projection import scene_fade

        with self.lock:
            data = self.snapshot()
            if data is None:
                return None
            if self.fade_cache is None or self.fade_cache[0] != self.signature:
                self.fade_cache = (self.signature, scene_fade(data))
            return copy.deepcopy(self.fade_cache[1])

    def layout_for(self, light):
        """The layout that holds ``light``'s row: this store's layout (one room)."""
        return self.snapshot()

    def sync_profile(self):
        from sync_projection import sync_profile

        data = self.snapshot()
        return sync_profile(data, self.native, self.migrated) if data is not None else None

    def save(self, value):
        data = validate_layout(value)
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", prefix="tmp_desk_layout_", dir=self.path.parent, delete=False
                ) as stream:
                    temporary = Path(stream.name)
                    json.dump(data, stream, allow_nan=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            self.signature = None
            self.snapshot()
            return {"layout": copy.deepcopy(data), "revision": self.digest(data)}
