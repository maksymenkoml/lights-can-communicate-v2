"""Loopback setup UI with validated desk geometry and calibration persistence."""

import argparse
import itertools
import json
import math
import os
import re
import socket
import stat
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
# This file is also loaded by path (the launcher, the tests): its siblings must import.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import homekit_bridge  # noqa: E402
from desk_layout import LAMP_TYPES, LAYOUT_VERSION, ROLES, SHAPES  # noqa: E402
from first_run import FirstRun  # noqa: E402
from homebridge_pairing import HomebridgePairing, PairingRefused, external_active, external_paired  # noqa: E402
from hue_bridge_pairing import (  # noqa: E402
    BridgeError,
    Configured,
    HueBridgePairing,
    OtherBridge,
)
from hue_bridge_pairing import discover as discover_hue_bridges  # noqa: E402
from lamp_names import GOVEE_LIMIT, HUE_LIMIT, LampNames  # noqa: E402
from light_changes import LightChanges  # noqa: E402
from rooms import NamesUnavailable, RoomRefused, Rooms  # noqa: E402
from sync_box import BoxError, SyncBox  # noqa: E402
from sync_box import discover as discover_sync_boxes  # noqa: E402
from sync_guard import SyncGuard, stream_state_of  # noqa: E402
from sync_health import derive as derive_sync_health  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    # Self-hosted Commissioner (SIL OFL 1.1, fonts/OFL.txt): no runtime font requests.
    "/fonts/commissioner-latin.woff2": ("fonts/commissioner-latin.woff2", "font/woff2"),
}
DEVICE_ID = re.compile(r"device-[a-f0-9]{32}\Z")
# How many (lamp, open page) pairs keep the number of their newest rename.
RENAME_ORDER_MAX = 256
# Adapter refusal reasons passed through to the UI; anything else is "refused".
# Owner enrollment of a discovered light (adapter /lights/enroll and /lights/remove).
# Room management (#78): each route names an action of ``Rooms``.
ROOM_ROUTES = ("/api/rooms/create", "/api/rooms/rename", "/api/rooms/order",
               "/api/rooms/delete", "/api/rooms/move", "/api/rooms/sync-box")
# Changes that restart the virtual bridge or change the Entertainment area; they wait
# until Sync is off.
ROOM_CHANGES_OUTSIDE_SYNC = ("create", "delete", "move", "sync-box")
ROOM_REASONS = ("invalid_name", "room_limit", "unknown_room", "unknown_light", "last_room",
                "has_sync_box", "has_lights", "layout_full", "no_screen", "sync_active",
                "restarting", "unavailable")
LIGHT_ROUTES = {"/api/lights/enroll": "/lights/enroll", "/api/lights/remove": "/lights/remove"}
OUTSIDE_REASONS = ("room", "channels_shared", "area_full")
LIGHT_REASONS = ("sync_active", "restarting", "enrolled", "not_enrolled", "unavailable",
                 "area_full", "channels_shared")
IDENTIFY_REASONS = ("lamp off", "writer closed", "sync active", "busy", "unavailable",
                    "brightness unknown", "paused")
# Calibration refusals passed through to the UI; anything else is "refused".
CALIBRATION_REASONS = ("sync active", "lamp off", "reference off", "busy", "writer closed",
                       "paused")
CALIBRATION_ROUTES = {"/api/calibration": "/calibration",
                      "/api/calibration/end": "/calibration/end"}
HUE_BRIDGE_ROUTES = ("/api/hue-bridge/find", "/api/hue-bridge/pair",
                     "/api/hue-bridge/cancel")
# The virtual Hue bridge's link button: GET /api/bridge reads it, this route presses it.
BRIDGE_ROUTES = ("/api/bridge/pairing",)
# The gateway keeps the link button down for this long (bridge/bootstrap.py /probe/link).
PAIRING_SECONDS = 30
HOMEBRIDGE_ROUTES = ("/api/homebridge/code", "/api/homebridge/pair",
                     "/api/homebridge/revoke")
APPLE_HOME_ROUTES = ("/api/homekit/move", "/api/homekit/new")
# A Homebridge backup without plugin folders is small; plugin data can make it larger.
BACKUP_LIMIT = 256 * 1024 * 1024
# A backup upload that stops sending for this long ends, and any upload at the deadline.
UPLOAD_TIMEOUT = 60.0
UPLOAD_DEADLINE = 600.0
BACKUP_TYPES = ("application/gzip", "application/x-gzip", "application/octet-stream")


def hap_reachable(address):
    """Whether the built-in bridge accepts connections on its HAP port."""
    try:
        socket.create_connection((address, homekit_bridge.HAP_PORT), timeout=0.5).close()
        return True
    except OSError:
        return False
SYNC_BOX_ROUTES = ("/api/sync-box/find", "/api/sync-box/pair", "/api/sync-box/cancel",
                   "/api/sync-box/sync", "/api/sync-box/forget")
# A new placement repeats these catalog values. Its lamp type (``shape``) is the
# owner's choice: the catalog type is only the default, and a light may have none.
CANONICAL_FIELDS = ("name", "model", "zones")
# Enrolled lights shown at once: the registry and layout limits stay below this.
MAX_LAMPS = 32
DISCOVERY_FIELDS = (
    "id", "provider", "name", "model", "shape", "zones", "supported", "online",
    "selectable", "ambiguous", "blocked", "layout_id", "height_cm", "width_cm",
)
# Why a listed light cannot be added (see the core's discovery catalog).
BLOCKED_REASONS = ("white_only", "ambiguous")


def lamp_types():
    """The lamp type vocabulary Light Studio draws and places lights with."""
    return {key: dict(value) for key, value in LAMP_TYPES.items()}


def public_catalog(data):
    """Project only bounded discovery metadata; adapter internals stay server-side.

    Every listed row is a light (``supported``). Its type (``shape``) is a known
    type id or None when the owner has to choose one; ``blocked`` says why a light
    cannot be added. The response carries the type vocabulary as ``types``.
    """
    devices = []
    for row in data.get("devices", [])[:128]:
        if not isinstance(row, dict) or not DEVICE_ID.fullmatch(str(row.get("id", ""))):
            continue
        if row.get("provider") not in ("govee", "hue"):
            continue
        if not isinstance(row.get("name"), str) or not 1 <= len(row["name"]) <= 80:
            continue
        # A Hue device can report no model id; its light is listed with an empty
        # model. A Govee light is driven by its model, so it still needs one.
        if (not isinstance(row.get("model"), str) or len(row["model"]) > 64
                or (row["provider"] == "govee" and not row["model"])):
            continue
        if row.get("shape") is not None and row["shape"] not in SHAPES:
            continue
        zones = row.get("zones")
        if zones is not None and (type(zones) is not int or not 1 <= zones <= 32):
            continue
        if any(type(row.get(key)) is not bool
               for key in ("supported", "online", "selectable", "ambiguous")):
            continue
        if row["supported"] and zones is None:
            continue
        if row.get("blocked") is not None and row["blocked"] not in BLOCKED_REASONS:
            continue
        if row["selectable"] and row.get("blocked") is not None:
            continue
        if row.get("layout_id") is not None and not _light_id(row["layout_id"]):
            continue
        if any(row.get(key) is not None and
               (type(row[key]) not in (int, float) or not math.isfinite(row[key])
                or not 0 < row[key] <= 400) for key in ("height_cm", "width_cm")):
            continue
        devices.append({key: row.get(key) for key in DISCOVERY_FIELDS})
    providers = data.get("providers", {})
    return {
        "connected": data.get("connected") is True,
        "devices": devices,
        "providers": {
            key: providers.get(key) if providers.get(key) in
            ("discovering", "ready", "unavailable", "not_configured", "stale")
            else "unavailable" for key in ("govee", "hue")
        },
        "types": lamp_types(),
    }


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def _fresh(value, limit):
    return _number(value, 0, limit)


def _rgb_colors(value):
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= 9
        or any(
            not isinstance(row, (list, tuple))
            or len(row) != 3
            or any(type(c) is not int or not 0 <= c <= 255 for c in row)
            for row in value
        )
    ):
        return []
    return [list(row) for row in value]


def _sample_zones(colors, count):
    if not colors or len(colors) == count:
        return colors
    if len(colors) == 1:
        return [list(colors[0]) for _ in range(count)]
    result = []
    for index in range(count):
        position = index * (len(colors) - 1) / max(1, count - 1)
        start = int(position)
        end = min(start + 1, len(colors) - 1)
        result.append([round(a + (b - a) * (position - start))
                       for a, b in zip(colors[start], colors[end])])
    return result


def _light_id(value):
    return isinstance(value, str) and (value in ROLES or DEVICE_ID.fullmatch(value) is not None)


def _registry_lights(value):
    """The enrolled lights that the adapter lists, bounded to UI metadata."""
    result = {}
    for row in (value if isinstance(value, list) else [])[:MAX_LAMPS]:
        if (not isinstance(row, dict) or not _light_id(row.get("id"))
                or row.get("provider") not in ("govee", "hue")
                or type(row.get("zones")) is not int or not 1 <= row["zones"] <= 32
                or type(row.get("migrated")) is not bool
                or not (row.get("model") is None or isinstance(row["model"], str)
                        and 1 <= len(row["model"]) <= 64)):
            continue
        result[row["id"]] = {key: row.get(key)
                             for key in ("id", "provider", "model", "zones", "migrated")}
        # A Hue light for scenes only, outside the Entertainment area, and why (#78).
        if row["provider"] == "hue" and row.get("outside") in OUTSIDE_REASONS:
            result[row["id"]]["outside"] = row["outside"]
    return result


def _unavailable(mode="unknown"):
    return {"version": 1, "connected": False, "mode": mode, "sync": {"state": mode}, "lamps": {},
            "lights": []}


# Written by the gateway's start-up guard (bridge/hue_runtime_guard.py).
HUE_RUNTIME_FILE = "hue-runtime.json"


HUE_RUNTIME_LIMIT = 64 * 1024


def hue_runtime_stop(state_dir):
    """The Sync status of a gateway stopped by its runtime guard, or None.

    Only a small regular file counts: a link or a device in the state folder is ignored.
    """
    try:
        handle = os.open(Path(state_dir) / HUE_RUNTIME_FILE,
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        # Check before fdopen: it refuses a folder without closing the descriptor.
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            return None
        stream, handle = os.fdopen(handle, "rb"), None
        with stream:
            raw = stream.read(HUE_RUNTIME_LIMIT + 1)
    except OSError:
        return None
    finally:
        if handle is not None:
            os.close(handle)
    if len(raw) > HUE_RUNTIME_LIMIT:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("state") != "incompatible":
        return None
    problems = data.get("problems")
    if not isinstance(problems, list) or not problems or not all(
            isinstance(item, str) for item in problems):
        return None
    # "<file>:<dotted name>: <problem>" -> the dotted name.
    name = problems[0].split(":")[1] if problems[0].count(":") >= 2 else problems[0]
    return {"state": "hue-runtime", "reason": name[:120]}


def power_paths(data):
    """Map each lamp Light Studio can switch to its owner power path in the adapter.

    A Govee lamp the power authority lists goes through the Hue app path
    (``/power-request``): under the HomeKit authority it sets the same intent as a
    HomeKit write, and under the remote owner it needs a live grant. A native Hue
    lamp with a bridge proxy goes through ``/native-power``.
    """
    paths = {}
    if not isinstance(data, dict):
        return paths
    authority = data.get("power_owner") if isinstance(data.get("power_owner"), dict) else {}
    rows = authority.get("lights") if isinstance(authority.get("lights"), dict) else {}
    local = authority.get("authority") == "homekit"
    for light, row in rows.items():
        if _light_id(light) and isinstance(row, dict) and (
                local or _number(row.get("grant_remaining"), 0.001, math.inf)):
            paths[light] = "/power-request"
    hue = data.get("hue") if isinstance(data.get("hue"), dict) else {}
    for light in itertools.islice(hue, MAX_LAMPS):
        if _light_id(light):
            paths[light] = "/native-power"
    return paths


def project_status(data, source_active=None):
    """Read-only, bounded UI projection of emitted colors and observed power."""
    if not isinstance(data, dict):
        return _unavailable()
    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    preview = data.get("preview")
    if (
        not isinstance(preview, dict)
        or type(preview.get("version")) is not int
        or preview.get("version") != 1
    ):
        preview = {}
    preview_lamps = preview.get("lamps") if isinstance(preview.get("lamps"), dict) else {}
    lamps = {}
    tiers = {}
    rows = data.get("targets") if isinstance(data.get("targets"), list) else []
    for target in rows[:MAX_LAMPS]:
        if not isinstance(target, dict) or not _light_id(target.get("light")):
            continue
        native = target.get("native") if isinstance(target.get("native"), dict) else {}
        online = native.get("identity_verified") is True and _fresh(target.get("status_age"), 0.75)
        power = native.get("onOff")
        tiers[target["light"]] = target.get("tier")
        lamps[target["light"]] = {
            "online": online,
            "on": bool(power) if online and type(power) is int and power in (0, 1) else None,
            "brightness": native.get("brightness")
            if _number(native.get("brightness"), 0, 100)
            else None,
        }
    selected = data.get("hue") if isinstance(data.get("hue"), dict) else {}
    # Native Hue lamps by registry light id: the four migrated ones and enrolled ones.
    names = {lamp: lamp for lamp in ("hue-monitor", "play-left", "play-center", "play-right")}
    names.update({lamp: lamp for lamp in list(selected)[:MAX_LAMPS]
                  if _light_id(lamp) and lamp not in lamps})
    role_lamps = {'left': 'govee-left', 'right': 'govee-right',
                  **{lamp: lamp for lamp in ("hue-monitor", "play-left", "play-center",
                                             "play-right")}}
    registry = _registry_lights(data.get("lights"))
    composition = data.get('composition')
    included = set(role_lamps.values()) | set(lamps) | set(names) | set(registry)
    if composition is not None:
        selected_roles = (composition.get('enabled_roles')
                          if isinstance(composition, dict) else None)
        composed = composition.get('lights') if isinstance(composition, dict) else None
        included = ({role_lamps[role] for role in selected_roles}
                    if isinstance(selected_roles, list) and len(selected_roles) <= 6
                    and all(type(role) is str and role in role_lamps for role in selected_roles)
                    else set())
        # A light enrolled later is in Sync while its layout row is composed.
        if isinstance(composed, list):
            included |= {light for light in composed
                         if _light_id(light) and light not in ROLES}
    for role, identifier in names.items():
        state = selected.get(role) if isinstance(selected.get(role), dict) else {}
        online = state.get("healthy") is True and _fresh(state.get("native_age"), 2)
        lamps[identifier] = {
            "online": online,
            "on": state.get("native_on")
            if online and type(state.get("native_on")) is bool
            else None,
            "brightness": state.get("native_brightness")
            if _number(state.get("native_brightness"), 0, 100)
            else None,
        }
    emitted = (
        video.get("active") is True
        and video.get("ready") is True
        and _fresh(video.get("frame_age"), 0.5)
        and video.get("last_result", "streaming") == "streaming"
    )
    if preview and preview.get("mode") != "sync":
        emitted = False
    if emitted:
        sync_state, mode = "active", "sync"
    elif (preview.get("mode") == "foreign" and video.get("native_owned") is not True
          and video.get("cleanup_pending") is not True):
        sync_state = mode = "foreign"
    elif (video.get("active") is True or video.get("cleanup_pending") is True
          or video.get("ready") is True or video.get("native_owned") is True
          or preview.get("mode") == "waiting"):
        sync_state = mode = "waiting"
    elif preview.get("mode") == "foreign" or any(
        isinstance(selected.get(role), dict)
        and identifier in included
        and selected[role].get("native_mode") == "streaming"
        and lamps[identifier]["online"]
        and lamps[identifier]["on"] is not None
        for role, identifier in names.items()
    ):
        sync_state = mode = "foreign"
    elif source_active is True:
        sync_state = mode = "waiting"
    elif source_active is False:
        sync_state, mode = "off", "scene"
    else:
        sync_state = mode = "unknown"
    # The adapter lists the registry lights: exactly those are shown, in registry
    # order. An older adapter without the list shows the six migrated lamps first.
    switchable = power_paths(data)
    known = (list(registry) if isinstance(data.get("lights"), list)
             else [*ROLES, *sorted(set(lamps) - set(ROLES))])[:MAX_LAMPS]
    for identifier in known:
        lamp = lamps.setdefault(identifier, {"online": False, "on": None, "brightness": None})
        row = preview_lamps.get(identifier)
        row = row if isinstance(row, dict) else {}
        source = (
            row.get("source") if row.get("source") in ("scene-output", "sync-output") else "unknown"
        )
        stale = (row.get("stale") is not False or not lamp["online"]
                 or row.get("online") is not True or row.get("on") is not True)
        colors = _rgb_colors(row.get("colors"))
        if (
            lamp["on"] is not True
            or stale
            or source == "unknown"
            or source == "sync-output"
            and (not emitted or identifier not in included)
            or mode == "foreign"
            and identifier in names.values()
            and identifier in included
        ):
            colors = []
        # A segmented Govee lamp shows seven zones; a basic-tier lamp is one color. A
        # light enrolled later shows the zone count that the adapter reports for it.
        count = (9 if identifier == "hue-monitor"
                 else 1 if tiers.get(identifier) == "basic"
                 else 7 if identifier.startswith("govee-")
                 else registry.get(identifier, {}).get("zones", 1))
        # A native Hue lamp in a running Sync is held on by the Entertainment stream:
        # its Off would stop Sync, so only its "Off during Sync" role switches it off.
        held = (switchable.get(identifier) == "/native-power" and identifier in included
                and sync_state in ("active", "waiting") and lamp["on"] is True)
        lamp.update(colors=_sample_zones(colors, count), source=source, stale=stale,
                    included=identifier in included,
                    power=lamp["online"] is True and identifier in switchable and not held)
        if held:
            lamp["power_reason"] = "sync"
    # Verified cause only; the existing state label keeps its meaning.
    health = derive_sync_health(data)
    blockers = [item for item in health["blockers"] if item.get("role") in lamps]
    return {
        "version": 1,
        "connected": True,
        "mode": mode,
        "sync": {"state": sync_state, "reason": health["reason"],
                 "blockers": blockers},
        "lamps": {identifier: lamps[identifier] for identifier in known},
        "lights": list(registry.values()),
    }


class SourceActivityCache:
    """Single-flight receiver metadata, independent from physical device IO."""

    def __init__(self, fetch, clock=time.monotonic, ttl=1):
        self.fetch, self.clock, self.ttl = fetch, clock, ttl
        self.lock = threading.Lock()
        self.next_refresh = float("-inf")
        self.value = None

    def get(self):
        with self.lock:
            now = self.clock()
            if now >= self.next_refresh:
                try:
                    value = self.fetch()
                    self.value = value if type(value) is bool else None
                except Exception as error:
                    if isinstance(error, urllib.error.HTTPError):
                        error.close()
                    self.value = None
                self.next_refresh = now + self.ttl
            return self.value


class _NoLocalRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_local_json(url, timeout, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoLocalRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("Oversize local status")
        return json.loads(raw)
    except urllib.error.HTTPError as error:
        error.close()
        raise


def _asset(name):
    """Read a static asset from a source tree or from the executable archive."""
    path = STATIC / name
    loader = globals().get("__loader__")
    if not path.is_file() and hasattr(loader, "get_data"):
        # An archive member key, independent of symlinks in the archive path.
        return loader.get_data("static/" + name)
    return path.read_bytes()


def _post_local_json(url, body, timeout, headers):
    """POST to the loopback adapter; return (status, JSON body) including refusals."""
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoLocalRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, json.loads(response.read(4096))
    except urllib.error.HTTPError as error:
        with error:
            try:
                return error.code, json.loads(error.read(4096))
            except ValueError:
                return error.code, {}


def handler_for(token_file, state_dir=None, catalog_fetch=None, live_fetch=None,
                source_fetch=None, adapter_url="http://127.0.0.1:19880",
                bridge_url="http://127.0.0.1", identify_post=None, calibration_post=None,
                sync_box=None, hosts=(), lights_post=None, hue_bridge=None,
                hue_config=None, power_post=None, pairing=None, homekit=None,
                homekit_reachable=hap_reachable, bridge_address=None, clock=time.time,
                light_change_timing=None):
    state_dir = Path(state_dir) if state_dir is not None else Path(token_file).parent

    # One staging at a time: the pending check and the staged files go together.
    staging = threading.Lock()
    # One backup upload at a time: at most one temporary file on the data volume.
    uploading = threading.Lock()

    def apple_home():
        """What Light Studio shows about Apple Home, from the built-in bridge."""
        return homekit_bridge.apple_home(
            homekit["directory"], authority=homekit["authority"],
            external=external_paired(state_dir),
            active=lambda: external_active(state_dir, power_owner_status()[1], time.time()),
            reachable=lambda: homekit_reachable(homekit["address"]))

    def power_owner_status():
        """(authority, last signed HomeKit request) from the adapter, or (None, None)."""
        try:
            data = (live_fetch() if live_fetch is not None
                    else _read_local_json(adapter_url + "/status", 0.5,
                                          {"X-Adapter-Token": token_file.read_text().strip()}))
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return None, None
        owner = data.get("power_owner") if isinstance(data, dict) else None
        if not isinstance(owner, dict):
            return None, None
        authority = owner.get("authority") if owner.get("authority") in ("owner", "homekit") \
            else None
        seen = owner.get("last_seen")
        return authority, seen if _number(seen, 0, math.inf) else None
    rooms = Rooms(state_dir)
    # The core name store takes the names an older layout holds before anything saves a
    # layout: a save rewrites it without them. A seed that fails at start is retried, and
    # every room change is refused until it is stored.
    lamp_names = LampNames(state_dir / "lamp-names.json", seed=rooms.legacy_role_names)
    rooms.before_write = lamp_names.ensure_seeded
    rename_order = {}  # {(light, page): number of its newest rename}
    try:
        lamp_names.ensure_seeded()
    except OSError as error:
        print(f"Lamp names: older names not stored at start: {error}", file=sys.stderr)

    def registry_lights(provider=None):
        """The ids of the connected lights (the light registry), of ``provider`` only
        when it is given; None when the registry cannot be read (no registry: none)."""
        try:
            data = json.loads((state_dir / "lights.json").read_text())
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            return None
        items = data.get("lights") if isinstance(data, dict) else None
        # Malformed contents prove nothing about the connected lights.
        if not isinstance(items, list) or any(
                not isinstance(item, dict) or not _light_id(item.get("id"))
                or item.get("provider") not in ("govee", "hue") for item in items):
            return None
        return [item["id"] for item in items if provider in (None, item["provider"])]

    def fresh_install():
        # Without any layout file the Sync Box is in no room. An unreadable registry is
        # not a fresh install.
        return (not rooms.materialized() and rooms.sync_room() is None
                and registry_lights() == [])

    try:
        first_run = FirstRun(state_dir / "setup.json", fresh_install)
    except OSError as error:
        first_run = None
        print(f"First-run setup is off: {error}", file=sys.stderr)

    def first_run_status():
        """The setup card's state, with whether a Hue app and a Sync Box are paired with
        the virtual bridge (None while the bridge does not answer). The clients' names name
        the owner's devices and stay here."""
        card = first_run.read() if first_run is not None else {"open": False}
        if not card["open"]:
            return {"open": False}
        try:
            data = _read_local_json(bridge_url + "/probe/status", 1)
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            data = None
        clients = data.get("clients") if isinstance(data, dict) else None
        if not isinstance(clients, list):
            return {**card, "app": None, "box": None}
        names = [name for name in clients if isinstance(name, str)]
        return {**card,
                "app": any(name.startswith("Hue#") for name in names),
                "box": any(name.startswith("HueSyncBox#") for name in names)}

    def rooms_payload():
        index = rooms.index()
        names, placed = {}, {}
        for room in index["rooms"]:
            store = rooms.store(room)
            data = store.snapshot() if store is not None else None
            names[room] = data.get("room") if isinstance(data, dict) else None
            if data is None and store is not None and not store.path.exists():
                # A fresh install: the page saves this room's first layout.
                names[room] = "Office"
            # Where each light's row is, so Found lists only lights that no room shows.
            for row in data.get("devices", ()) if isinstance(data, dict) else ():
                if isinstance(row, dict) and _light_id(row.get("id")):
                    placed.setdefault(row["id"], room)
        return {"rooms": [{"id": room, "name": names[room]} for room in index["rooms"]],
                "sync": index["sync"],
                "lights": {light: rooms.room_of(light, index)
                           for light in registry_lights() or ()},
                # Every recorded room of a light; any other light is in the default room.
                "assigned": index["lights"],
                "default": index["default"],
                "placed": placed}

    # The Sync Box token lives with the other private state, never in the layout.
    def lan_search(path, local):
        """Addresses that the adapter finds by mDNS on the LAN; without the adapter,
        this process searches itself (a source run on the LAN)."""
        def find():
            try:
                token = token_file.read_text().strip()
                answer = _read_local_json(adapter_url + path, 5, {"X-Adapter-Token": token})
                addresses = answer.get("addresses") if isinstance(answer, dict) else None
                if isinstance(addresses, list):
                    return [item for item in addresses if isinstance(item, str)][:16]
            except (OSError, ValueError):
                pass
            return local()
        return find

    box = sync_box or SyncBox(state_dir / "sync-box.json",
                              find=lan_search("/lan/sync-boxes", discover_sync_boxes))

    def has_hue_lights():
        """True when the light registry holds a Hue light (of the pinned bridge)."""
        try:
            data = json.loads((state_dir / "lights.json").read_text())
            return any(isinstance(item, dict) and item.get("provider") == "hue"
                       for item in data.get("lights", ()))
        except (OSError, ValueError, AttributeError, TypeError):
            # An unreadable registry cannot prove that no Hue light depends on the pin.
            return True

    # The paired bridge keys live with the other private state; the adapter restarts
    # when the file changes and then uses this bridge.
    bridge = hue_bridge or HueBridgePairing(state_dir / "hue-bridge.json",
                                            state_dir / "hue-bridge-id",
                                            has_hue_lights=has_hue_lights,
                                            configured=hue_config,
                                            find=lan_search("/lan/hue-bridges",
                                                            discover_hue_bridges))

    def default_source_fetch():
        data = _read_local_json(bridge_url + "/probe/status", 0.25)
        receiver = data.get("entertainment") if isinstance(data, dict) else None
        return receiver.get("active") if isinstance(receiver, dict) else None

    source_cache = SourceActivityCache(source_fetch or default_source_fetch)

    def live():
        # The adapter keeps running while the gateway is stopped: its lamps and power
        # stay, only Sync reports why nothing comes through the Hue bridge.
        result = adapter_live()
        stopped = hue_runtime_stop(state_dir)
        if stopped is not None:
            result = {**result, "sync": stopped}
        return {**result, "light_changes": changes.status()}

    def adapter_live():
        if (state_dir / "live-output-hold").exists():
            return _unavailable("paused")
        try:
            if live_fetch is not None:
                data = live_fetch()
            else:
                token = token_file.read_text().strip()
                data = _read_local_json(
                    adapter_url + "/status", 0.5, {"X-Adapter-Token": token}
                )
            result = project_status(data)
            if not result["connected"] or result["sync"]["state"] != "unknown":
                return result
            return project_status(data, source_active=source_cache.get())
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return _unavailable()


    def discovery():
        try:
            if catalog_fetch is not None:
                return public_catalog(catalog_fetch())
            token = token_file.read_text().strip()
            request = urllib.request.Request(
                adapter_url + "/discovery", headers={"X-Adapter-Token": token}
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=1) as response:
                return public_catalog(json.load(response))
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return {"connected": False, "devices": [],
                    "providers": {"govee": "unavailable", "hue": "unavailable"},
                    "types": lamp_types()}

    def identify(role):
        """Forward an owner Blink to the adapter; return (status, public body)."""
        if (state_dir / "live-output-hold").exists():
            return 409, {"accepted": False, "reason": "paused"}
        try:
            if identify_post is not None:
                status, body = identify_post(role)
            else:
                token = token_file.read_text().strip()
                # A Govee blink takes about 1.2 s before the adapter answers.
                status, body = _post_local_json(adapter_url + "/identify", {"role": role}, 3,
                                                 {"X-Adapter-Token": token})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return 503, {"accepted": False, "reason": "adapter unavailable"}
        reason = body.get("reason") if isinstance(body, dict) else None
        if status == 200:
            return 200, {"accepted": True}
        if status == 409:
            return 409, {"accepted": False,
                         "reason": reason if reason in IDENTIFY_REASONS else "refused"}
        return 503, {"accepted": False, "reason": "adapter unavailable"}

    # The gateway does not report its link button, so the window Light Studio opened is
    # kept here: a page that reloads inside it still counts down.
    link = {"until": None}
    linking = threading.Lock()

    def bridge_window():
        now = clock()
        with linking:
            until = link["until"]
            if until is not None and until <= now:
                until = link["until"] = None
        return {"pairing_until": until, "now": now}

    def bridge_status():
        """The virtual bridge's name, its LAN address and the open pairing window."""
        try:
            data = _read_local_json(bridge_url + "/probe/status", 1)
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            # The window is Light Studio's own: it still counts down without the name.
            return 503, {"error": "bridge unavailable", "reason": "unavailable",
                         "ip": bridge_address, **bridge_window()}
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str) or not 1 <= len(name) <= 80:
            name = None
        return 200, {"name": name, "ip": bridge_address, **bridge_window()}

    def press_link_button():
        """Press the bridge's link button with the probe token, which stays on this side."""
        try:
            with open(state_dir / "probe-token", "rb") as stream:
                token = stream.read(257).decode("ascii").strip()
            if not 0 < len(token) <= 256:
                raise ValueError("Invalid probe token")
        except (OSError, ValueError):
            return 503, {"error": "bridge token missing", "reason": "token"}
        try:
            status, answer = _post_local_json(bridge_url + "/probe/link", {}, 3,
                                              {"X-Probe-Token": token})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return 503, {"error": "bridge unavailable", "reason": "unavailable"}
        if status == 403:
            return 503, {"error": "bridge refused the token", "reason": "token"}
        if status != 200:
            return 503, {"error": "bridge unavailable", "reason": "unavailable"}
        seconds = answer.get("pairing_window_seconds") if isinstance(answer, dict) else None
        if type(seconds) is not int or not 1 <= seconds <= 300:
            seconds = PAIRING_SECONDS
        with linking:
            link["until"] = clock() + seconds
        # The card already has the name and address from GET /api/bridge.
        return 200, bridge_window()

    def calibrate(route, body):
        """Forward a calibration request to the adapter; return (status, public body)."""
        if (state_dir / "live-output-hold").exists():
            return 409, {"active": False, "reason": "paused"}
        try:
            if calibration_post is not None:
                status, answer = calibration_post(route, body)
            else:
                token = token_file.read_text().strip()
                status, answer = _post_local_json(adapter_url + route, body, 2,
                                                  {"X-Adapter-Token": token})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return 503, {"active": False, "reason": "adapter unavailable"}
        if status == 200 and isinstance(answer, dict):
            return 200, {"active": answer.get("active") is True}
        if status == 409:
            reason = answer.get("reason") if isinstance(answer, dict) else None
            return 409, {"active": False,
                         "reason": reason if reason in CALIBRATION_REASONS else "refused"}
        if status == 400:
            return 400, {"error": "invalid calibration request"}
        return 503, {"active": False, "reason": "adapter unavailable"}

    def switch(lamp, on):
        """Switch a lamp as the owner would; return (status, public body).

        The adapter's status names the lamp's owner power path, so Apple Home, the
        Hue app and Sync see the change as owner intent (see ``power_paths``).
        """
        if (state_dir / "live-output-hold").exists():
            return 409, {"accepted": False, "reason": "paused"}
        try:
            token = None if live_fetch is not None else token_file.read_text().strip()
            data = (live_fetch() if live_fetch is not None
                    else _read_local_json(adapter_url + "/status", 0.5,
                                          {"X-Adapter-Token": token}))
            lamp_state = project_status(data).get("lamps", {}).get(lamp)
            route = power_paths(data).get(lamp)
            if lamp_state is None:
                return 404, {"error": "unknown lamp"}
            if lamp_state.get("power_reason") == "sync":
                return 409, {"accepted": False, "reason": "sync active"}
            if route is None or lamp_state.get("power") is not True:
                return 409, {"accepted": False, "reason": "unavailable"}
            body = ({"lights": {lamp: on}} if route == "/native-power"
                    else {"id": uuid.uuid4().hex, "issued_at": time.time(),
                          "states": {lamp: on}})
            if power_post is not None:
                status, answer = power_post(route, body)
            else:
                # A confirmed Govee or bridge write takes up to a few seconds.
                status, answer = _post_local_json(adapter_url + route, body, 6,
                                                  {"X-Adapter-Token": token})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return 503, {"accepted": False, "reason": "adapter unavailable"}
        if status == 200 and isinstance(answer, dict) and answer.get("accepted") is True:
            return 200, {"accepted": True}
        return 503, {"accepted": False, "reason": "not confirmed"}

    def adapter_post(route, body):
        if lights_post is not None:
            return lights_post(route, body)
        token = token_file.read_text().strip()
        return _post_local_json(adapter_url + route, body, 10, {"X-Adapter-Token": token})

    def change_lights(route, light_id):
        """Forward an owner enrollment or removal to the adapter; return (status, body)."""
        try:
            status, answer = adapter_post(route, {"id": light_id})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return 503, {"accepted": False, "reason": "adapter unavailable"}
        if status == 200 and isinstance(answer, dict) and answer.get("accepted") is True:
            # The adapter restarts with the new light set. An enrollment names the
            # registry id: a migrated lamp that rejoins gets its migrated id back.
            result = {"accepted": True, "restarting": True}
            if _light_id(answer.get("id")):
                result["id"] = answer["id"]
            return 200, result
        if status == 409:
            reason = answer.get("reason") if isinstance(answer, dict) else None
            return 409, {"accepted": False,
                         "reason": reason if reason in LIGHT_REASONS else "refused"}
        if status == 400:
            return 400, {"error": "invalid light request"}
        return 503, {"accepted": False, "reason": "adapter unavailable"}

    def sync_busy():
        """True while the adapter's Sync output owns the lights or releases them, None
        when that is unknown."""
        try:
            if live_fetch is not None:
                data = live_fetch()
            else:
                token = token_file.read_text().strip()
                data = _read_local_json(adapter_url + "/status", 0.5,
                                        {"X-Adapter-Token": token})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return None
        if not isinstance(data, dict):
            return None
        # An adapter without Sync output lists no video state.
        video = data.get("video")
        if video is None:
            return False
        return isinstance(video, dict) and any(
            video.get(key) is True for key in ("active", "cleanup_pending", "native_owned"))

    def follow_rooms():
        """Let the adapter move the Hue lights into or out of the area; return None or
        a refusal (status, body)."""
        try:
            status, answer = adapter_post("/lights/rooms", {})
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            return 503, {"accepted": False, "reason": "unavailable"}
        if status == 200 and isinstance(answer, dict) and answer.get("accepted") is True:
            return None
        reason = answer.get("reason") if isinstance(answer, dict) else None
        return (409 if status == 409 else 503), {
            "accepted": False, "reason": reason if reason in ROOM_REASONS else "unavailable"}

    def change_rooms(action, data):
        """Apply a room change; return (status, body)."""
        if action in ROOM_CHANGES_OUTSIDE_SYNC:
            busy = sync_busy()
            if busy is None:
                # Without the adapter's state such a change could meet a running Sync.
                return 503, {"accepted": False, "reason": "unavailable"}
            if busy:
                return 409, {"accepted": False, "reason": "sync_active"}
        hue = registry_lights("hue") if action == "move" else ()
        if hue is None:
            # An unreadable registry cannot tell whether the area must follow.
            return 503, {"accepted": False, "reason": "unavailable"}
        with rooms.editing:
            before = rooms.state()
            try:
                if action == "create":
                    rooms.create(data["name"])
                elif action == "rename":
                    rooms.rename(data["room"], data["name"])
                elif action == "order":
                    rooms.reorder(data["rooms"])
                elif action == "delete":
                    connected = registry_lights()
                    if connected is None:
                        # An unreadable registry cannot prove that the room is empty.
                        return 503, {"accepted": False, "reason": "unavailable"}
                    rooms.delete(data["room"], connected)
                elif action == "move":
                    rooms.move(data["light"], data["room"])
                else:
                    rooms.place_sync_box(data["room"])
            except RoomRefused as refused:
                return 409, {"accepted": False, "reason": refused.reason}
            # The Hue lights follow their rooms into or out of the area; a Govee light
            # has no area, so its move needs no adapter (which may be restarting).
            follow = action == "sync-box" or (
                action == "move" and data["light"] in hue)
            refusal = follow_rooms() if follow else None
            if refusal is not None:
                rooms.restore(before)
                return refusal
        return 200, {"accepted": True, **rooms_payload()}

    def stream_state():
        return stream_state_of(live())

    def bridge_frames():
        data = _read_local_json(bridge_url + "/probe/status", 0.5)
        receiver = data.get("entertainment") if isinstance(data, dict) else None
        frames = receiver.get("frames_received") if isinstance(receiver, dict) else None
        return frames if type(frames) is int else None

    # Restarts Sync on the box after a bridge restart or a stall (see sync_guard).
    guard = SyncGuard(box, stream_state, bridge_frames)

    def box_status():
        return {**box.status(), **guard.public()}

    def set_sync(active):
        code, status = box.set_sync(active)
        if code == 200:
            (guard.started if active else guard.stopped)()
            if active:
                changes.sync_started()
        return code, {**status, **guard.public()}

    def sync_driving():
        """True while Sync drives the lamps or the box says it is syncing (it may not
        have sent frames yet)."""
        return sync_busy() is True or box.status().get("syncing") is True

    def enrolled_lights():
        """The ids the adapter lists as enrolled, None while it is unreachable."""
        result = adapter_live()
        if not result["connected"]:
            return None
        return {row["id"] for row in result["lights"]}

    def layout_row(light, room):
        """``room``'s saved layout and ``light``'s row in it (None when it has none)."""
        store = rooms.store(room)
        data = store.snapshot() if store is not None else None
        row = next((row for row in (data or {}).get("devices", ()) if row["id"] == light),
                   None)
        return data, row

    def drop_layout_row(light, room):
        """Take ``light``'s row out of ``room``'s saved layout; the caller holds
        ``rooms.editing``, as a layout save does. A role row (a migrated lamp's slot)
        stays as removed (``enabled: false``): its place survives, and the page offers
        to return it. Any other row is deleted.

        Return whether the light keeps a row there: it then keeps its room record too,
        since a row belongs to its light's room and the room saves only then."""
        data, row = layout_row(light, room)
        if row is None:
            return False
        if light in ROLES:
            if row.get("enabled", True) is not False:
                row["enabled"] = False
                rooms.save(room, data)
            return True
        data["devices"] = [item for item in data["devices"] if item["id"] != light]
        rooms.save(room, data)
        return False

    # One worker runs every enrollment and removal, with Sync paused around them.
    changes = LightChanges(change_lights, sync_driving, set_sync, enrolled_lights,
                           box_syncing=lambda: box.status().get("syncing") is True,
                           **(light_change_timing or {}))

    def validate_bindings(data, store):
        if not isinstance(data, dict) or not isinstance(data.get("devices"), list):
            raise ValueError("Expected layout devices")
        previous = {row["id"]: row for row in (store.snapshot() or {}).get("devices", [])}
        catalog = None
        seen = set()
        for row in data.get("devices", []):
            if not isinstance(row, dict):
                raise ValueError("Expected placement")
            identifier = row.get("id")
            if identifier in seen:
                raise ValueError("Duplicate placement")
            seen.add(identifier)
            if not isinstance(identifier, str) or not DEVICE_ID.fullmatch(identifier):
                continue
            canonical = previous.get(identifier)
            if canonical is None:
                if catalog is None:
                    snapshot = discovery()
                    catalog = {item["id"]: item for item in snapshot["devices"]}
                    if not snapshot["connected"]:
                        raise ValueError("Discovery unavailable")
                canonical = catalog.get(identifier)
                if (not canonical or canonical.get("selectable") is not True
                        or canonical.get("online") is not True
                        or canonical.get("supported") is not True
                        or canonical.get("ambiguous") is not False
                        or canonical.get("layout_id") is not None):
                    raise ValueError("Unavailable placement")
            if any(row.get(key) != canonical.get(key) for key in CANONICAL_FIELDS):
                raise ValueError("Invalid canonical placement metadata")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body, kind="application/json; charset=utf-8"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.local_request():
                return self.respond(403, {"error": "local origin required"})
            path = urlsplit(self.path).path
            if path in ASSETS:
                name, kind = ASSETS[path]
                return self.respond(200, _asset(name), kind)
            if path == "/api/layout":
                store = self.room_store()
                if store is None:
                    return self.respond(404, {"error": "unknown room"})
                return self.respond(200, store.response())
            if path == "/api/rooms":
                return self.respond(200, rooms_payload())
            if path == "/api/names":
                try:
                    return self.respond(200, {"names": lamp_names.names()})
                except OSError:
                    return self.respond(503, {"error": "names unavailable"})
            if path == "/api/discovery":
                return self.respond(200, discovery())
            if path == "/api/live":
                return self.respond(200, live())
            if path == "/api/sync-box":
                return self.respond(200, box_status())
            if path == "/api/hue-bridge":
                return self.respond(200, bridge.status())
            if path == "/api/bridge":
                return self.respond(*bridge_status())
            if path == "/api/setup":
                return self.respond(200, first_run_status())
            if path == "/api/homekit" and homekit is not None:
                return self.respond(200, apple_home())
            if path == "/api/homebridge" and pairing is not None:
                authority, seen = power_owner_status()
                return self.respond(200, pairing.status(seen, authority))
            self.respond(404, {"error": "not found"})

        def do_POST(self):
            path = urlsplit(self.path).path
            if path not in ("/api/layout", "/api/identify", "/api/power", "/api/names",
                            "/api/setup", *CALIBRATION_ROUTES,
                            *SYNC_BOX_ROUTES, *HUE_BRIDGE_ROUTES, *BRIDGE_ROUTES,
                            *LIGHT_ROUTES, *ROOM_ROUTES, *HOMEBRIDGE_ROUTES,
                            *APPLE_HOME_ROUTES):
                return self.respond(405, {"error": "unsupported write route"})
            if not self.local_request():
                return self.respond(403, {"error": "local origin required"})
            if path == "/api/homekit/move":
                return self.move_bridge()
            if self.headers.get_content_type() != "application/json":
                return self.respond(415, {"error": "JSON required"})
            if path == "/api/identify":
                return self.identify()
            if path == "/api/power":
                return self.power()
            if path == "/api/names":
                return self.rename()
            if path == "/api/setup":
                return self.first_run()
            if path in CALIBRATION_ROUTES:
                return self.calibrate(CALIBRATION_ROUTES[path])
            if path in SYNC_BOX_ROUTES:
                return self.sync_box(path.rsplit("/", 1)[1])
            if path in HUE_BRIDGE_ROUTES:
                return self.hue_bridge(path.rsplit("/", 1)[1])
            if path in BRIDGE_ROUTES:
                return self.bridge_pairing()
            if path in LIGHT_ROUTES:
                return self.lights(LIGHT_ROUTES[path])
            if path in ROOM_ROUTES:
                return self.rooms(path.rsplit("/", 1)[1])
            if path in HOMEBRIDGE_ROUTES:
                return self.homebridge(path.rsplit("/", 1)[1])
            if path == "/api/homekit/new":
                return self.new_bridge()
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384:
                    return self.respond(413, {"error": "layout payload too large"})
                data = json.loads(self.rfile.read(size))
                with rooms.editing:
                    store = self.room_store()
                    if store is None:
                        return self.respond(404, {"error": "unknown room"})
                    # Every write names the revision it edits ("" when none is saved), so
                    # a page loaded before an upgrade or another edit cannot overwrite it.
                    expected = self.headers.get("If-Match")
                    if expected is None:
                        return self.respond(428, {"error": "If-Match required"})
                    if expected.strip('"') != (store.revision() or ""):
                        return self.respond(409, {"error": "layout changed"})
                    # Older formats are migrated when the stored file is read, never
                    # accepted from a write.
                    if not isinstance(data, dict) or data.get("version") != LAYOUT_VERSION:
                        raise ValueError("Writes must use the current layout version")
                    previous = store.snapshot()
                    for zone in ('syncZone', 'sceneZone'):
                        if (isinstance(data, dict) and zone not in data
                                and previous and zone in previous):
                            # A stale client cannot silently erase a newer custom zone.
                            # New clients send explicit null to return to automatic.
                            data = {**data, zone: previous[zone]}
                    validate_bindings(data, store)
                    result = rooms.save(self.room_id(), data)
                return self.respond(200, result)
            except RoomRefused as refused:
                return self.respond(409, {"accepted": False, "reason": refused.reason})
            except (ValueError, TypeError, KeyError):
                return self.respond(400, {"error": "invalid desk layout"})
            except NamesUnavailable:
                return self.respond(503, {"error": "names unavailable"})
            except OSError:
                return self.respond(503, {"error": "layout storage unavailable"})

        def room_id(self):
            """The room that ``?room=`` names, or the first room."""
            values = parse_qs(urlsplit(self.path).query).get("room")
            return values[0] if values else rooms.index()["rooms"][0]

        def room_store(self):
            return rooms.store(self.room_id())

        def rooms(self, action):
            fields = {"create": {"name"}, "rename": {"room", "name"}, "order": {"rooms"},
                      "delete": {"room"}, "move": {"light", "room"},
                      "sync-box": {"room"}}[action]
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024:
                    return self.respond(413, {"error": "room payload too large"})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict) or set(data) != fields:
                    raise ValueError("Expected the room fields")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid room request"})
            try:
                return self.respond(*change_rooms(action, data))
            except (ValueError, TypeError):
                # A rooms layout that a room's rows no longer fit.
                return self.respond(400, {"error": "invalid room request"})
            except NamesUnavailable:
                return self.respond(503, {"error": "names unavailable"})
            except OSError:
                return self.respond(503, {"error": "room storage unavailable"})

        def first_run(self):
            if first_run is None:
                return self.respond(503, {"error": "setup storage unavailable"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "setup payload too large"})
                first_run.change(json.loads(self.rfile.read(size)))
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid setup request"})
            except OSError:
                return self.respond(503, {"error": "setup storage unavailable"})
            return self.respond(200, first_run_status())

        def identify(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024:
                    return self.respond(413, {"error": "identify payload too large"})
                data = json.loads(self.rfile.read(size))
                if (not isinstance(data, dict) or set(data) != {"lamp"}
                        or not isinstance(data["lamp"], str)):
                    raise ValueError("Expected a lamp")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid identify request"})
            # The adapter takes a registry light id and refuses a light it does not drive.
            role = data["lamp"] if _light_id(data["lamp"]) else None
            if role is None:
                return self.respond(404, {"error": "unknown lamp"})
            return self.respond(*identify(role))

        def power(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "power payload too large"})
                data = json.loads(self.rfile.read(size))
                if (not isinstance(data, dict) or set(data) != {"lamp", "on"}
                        or not _light_id(data["lamp"]) or type(data["on"]) is not bool):
                    raise ValueError("Expected a lamp and on")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid power request"})
            return self.respond(*switch(data["lamp"], data["on"]))

        def rename(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024:
                    return self.respond(413, {"error": "name payload too large"})
                data = json.loads(self.rfile.read(size))
                if (not isinstance(data, dict)
                        or set(data) not in ({"light", "name"}, {"light", "name", "client", "seq"})
                        or not isinstance(data["light"], str)
                        or not isinstance(data["name"], str)
                        or not isinstance(data.get("client", ""), str)
                        or type(data.get("seq", 0)) is not int):
                    raise ValueError("Expected a light and a name")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid name request"})
            light = data["light"]
            # Only an enrolled light has a name here; a drawn lamp's name is a layout edit.
            hue, govee = registry_lights("hue"), registry_lights("govee")
            if hue is None or govee is None:
                return self.respond(503, {"error": "names unavailable"})
            if light not in hue and light not in govee:
                return self.respond(404, {"error": "unknown light"})
            def current():
                # Asked under the store's lock: a page's older request that was held up
                # does not replace the name of its newer one.
                if "seq" not in data:
                    return True
                key = (light, data["client"])
                if data["seq"] < rename_order.get(key, data["seq"]):
                    return False
                rename_order.pop(key, None)
                rename_order[key] = data["seq"]
                if len(rename_order) > RENAME_ORDER_MAX:
                    del rename_order[next(iter(rename_order))]
                return True

            try:
                lamp_names.set(light, data["name"], "studio",
                               HUE_LIMIT if light in hue else GOVEE_LIMIT, current)
                return self.respond(200, {"names": lamp_names.names()})
            except ValueError:
                return self.respond(400, {"error": "invalid lamp name"})
            except OSError:
                return self.respond(503, {"error": "names unavailable"})

        def lights(self, route):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "light payload too large"})
                data = json.loads(self.rfile.read(size))
                # Only a discovered light is enrolled; any enrolled light, a migrated
                # one too, can be removed.
                known = (_light_id if route == "/lights/remove"
                         else lambda value: DEVICE_ID.fullmatch(value) is not None)
                # An enrollment may name the room the light joins (#78), and say that
                # the owner just placed it there ("placed").
                fields = ([{"id"}, {"id", "room"}, {"id", "placed"}, {"id", "room", "placed"}]
                          if route == "/lights/enroll" else [{"id"}])
                if (not isinstance(data, dict) or set(data) not in fields
                        or not isinstance(data["id"], str) or not known(data["id"])
                        or type(data.get("placed", False)) is not bool):
                    raise ValueError("Expected a light id")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid light request"})
            changes.start()
            # The room records follow the change when it ends, with its real answer: a
            # request that timed out answers before a change that may still finish.
            light = data["id"]

            def turned_down(status, answer):
                """A definitive refusal of the enrollment: an "enrolled" answer means
                the lamp is connected already."""
                return status != 200 and not (status == 409
                                              and answer.get("reason") == "enrolled")

            def drop_placed_rows(room):
                """The owner just placed the lamp, and the core refused it: the page
                saved its row while the change ran and may have closed since, so its
                rows go here, the lamp's own and, for a migrated lamp, the role row
                that discovery names (asked before the room lock). A lamp the core
                lists now (another page connected it), or whose state is unknown,
                keeps its rows: the row of a connected lamp is never wrong. The caller
                must not hold ``rooms.editing``."""
                if not data.get("placed"):
                    return
                connected = enrolled_lights()
                if connected is None or light in connected:
                    return
                # Discovery only names a migrated lamp's role row (its alias).
                rows = [light] + [row["layout_id"] for row in discovery()["devices"]
                                  if row["id"] == light and row.get("layout_id")]
                if any(row in connected for row in rows):
                    return
                with rooms.editing:
                    for row in rows:
                        try:
                            drop_layout_row(row, rooms.room_of(light) if room is None
                                            else room)
                        except (OSError, ValueError, TypeError, KeyError) as error:
                            print(f"light change: layout row of {row} not removed: "
                                  f"{type(error).__name__}", flush=True)

            if "room" not in data:
                # True once the worker takes the enrollment: one that never started
                # (queue full, not sent) only answers, with no cleanup.
                started = False

                def start():
                    nonlocal started
                    started = True

                def removed(status, answer):
                    if route == "/lights/enroll":
                        if started and turned_down(status, answer):
                            drop_placed_rows(None)
                        return
                    if not (
                            status == 200 or answer.get("reason") == "not_enrolled"):
                        return
                    with rooms.editing:
                        index = rooms.index()
                        # Its saved row goes as a layout write: an open page sees a
                        # newer revision. A row that stays (a role row kept as removed,
                        # or one that could not be written) keeps the light's room.
                        kept = True
                        try:
                            kept = drop_layout_row(light, rooms.room_of(light, index))
                        except (OSError, ValueError, TypeError, KeyError) as error:
                            print(f"light change: layout row of {light} not removed: "
                                  f"{type(error).__name__}", flush=True)
                        # A disconnected light without a row is in no room: every room
                        # offers it again.
                        room = index["lights"].get(light)
                        try:
                            if room is not None and not kept:
                                rooms.unplace(light, room, None)
                        except (OSError, ValueError) as error:
                            print(f"light change: room of {light} not cleared: "
                                  f"{type(error).__name__}", flush=True)

                return self.respond(*changes.submit(
                    route, light, on_start=start if route == "/lights/enroll" else None,
                    on_end=removed))
            # Staged by the worker when it takes the change, after the change before it
            # ended (a removal of this light clears its room then); a change refused at
            # once or never sent leaves the rooms untouched.
            staged = {}

            def stage():
                with rooms.editing:
                    before = rooms.state()
                    saved = (before["layouts"].get(data["room"]) or {}).get("devices", ())
                    try:
                        # The adapter reads the light's room to decide its area
                        # membership.
                        rooms.place(light, data["room"])
                    except RoomRefused as refused:
                        return 409, {"accepted": False, "reason": refused.reason}
                    except NamesUnavailable:
                        return 503, {"error": "names unavailable"}
                    except OSError:
                        return 503, {"error": "room storage unavailable"}
                    try:
                        after = rooms.state()
                    except (OSError, ValueError, TypeError, KeyError) as error:
                        # Without the state to compare later, take the placement back
                        # now: the change is not sent.
                        print(f"light change: room of {light} not staged: "
                              f"{type(error).__name__}", flush=True)
                        rooms.unplace(light, data["room"],
                                      before["index"]["lights"].get(light))
                        return 503, {"error": "room storage unavailable"}
                    # A row of this lamp saved in the room from now on is this
                    # placement's (see the refused room move below).
                    staged.update(before=before, after=after,
                                  had_row=any(row["id"] == light for row in saved))
                return None

            def take_back(before, after):
                """Undo the staged room record; edits made meanwhile survive."""
                if rooms.state() == after:
                    rooms.restore(before)
                else:
                    rooms.unplace(light, data["room"], before["index"]["lights"].get(light))

            def enrolled(status, answer):
                """Make the room records follow the change; return the answer to give
                instead, if any."""
                if not staged:
                    return None
                before, after = staged["before"], staged["after"]
                if turned_down(status, answer):
                    # Also when the request answered in time: the page may be gone.
                    drop_placed_rows(data["room"])
                move = False
                # The change may wait for Sync to stop: the room edit lock is not held
                # then, so other edits can land meanwhile and must survive a refusal.
                with rooms.editing:
                    if status == 200:
                        if answer.get("id", light) != light:
                            # A migrated lamp that rejoins keeps its migrated id.
                            try:
                                rooms.place(answer["id"], data["room"])
                            except (RoomRefused, NamesUnavailable) as error:
                                print(f"light change: room of {answer['id']} not "
                                      f"recorded: {type(error).__name__}", flush=True)
                    elif status == 409 and answer.get("reason") == "enrolled":
                        # Already connected: the placement stands. Placed by the owner
                        # in another room, it moves there by the room rules (below);
                        # a retry's staged room goes back when it is new to the lamp
                        # and no saved row needs it.
                        if rooms.room_of(light, before["index"]) != data["room"]:
                            if data.get("placed"):
                                take_back(before, after)
                                move = True
                            elif layout_row(light, data["room"])[1] is None:
                                take_back(before, after)
                    else:
                        # Refused: a lamp placed before keeps its row (dropped above
                        # for a new placement); the staged room goes back.
                        take_back(before, after)
                if not move:
                    return None
                # The owner's room move, as /api/rooms/move makes it: its row and
                # corrections go along, and a Hue light's area follows. A refused move
                # answers the connect with its refusal, so the page takes the row out.
                try:
                    moved = change_rooms("move", {"light": light, "room": data["room"]})
                except (OSError, ValueError, TypeError) as error:
                    print(f"light change: {light} not moved: {type(error).__name__}",
                          flush=True)
                    moved = 503, {"accepted": False, "reason": "unavailable"}
                if moved[0] == 200:
                    return None
                # The lamp stays in its room: a row this placement saved in the new room
                # (none was there when it started) belongs to no lamp there now.
                if not staged["had_row"]:
                    with rooms.editing:
                        try:
                            if rooms.room_of(light) != data["room"]:
                                drop_layout_row(light, data["room"])
                        except (OSError, ValueError, TypeError, KeyError) as error:
                            print(f"light change: layout row of {light} not removed: "
                                  f"{type(error).__name__}", flush=True)
                return moved

            return self.respond(*changes.submit(route, light, on_start=stage,
                                                on_end=enrolled))

        def calibrate(self, route):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024:
                    return self.respond(413, {"error": "calibration payload too large"})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected a calibration object")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid calibration request"})
            return self.respond(*calibrate(route, data))

        def sync_box(self, action):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "Sync Box payload too large"})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected an object")
                if action == "pair":
                    if set(data) != {"ip"}:
                        raise ValueError("Expected an address")
                    return self.respond(200, box.pair(data["ip"]))
                if action == "sync":
                    if set(data) != {"active"} or not isinstance(data["active"], bool):
                        raise ValueError("Expected active")
                    if data["active"] and changes.status()["sync_paused"]:
                        # A light change holds Sync stopped; it starts Sync after it.
                        return self.respond(409, {"accepted": False, "reason": "light_change"})
                    if not data["active"]:
                        # Stopped by the owner during a light change: it stays stopped,
                        # and is sent after an automatic Start already on its way.
                        return self.respond(*changes.owner_stop(lambda: set_sync(False)))
                    return self.respond(*set_sync(data["active"]))
                if data:
                    raise ValueError("Expected an empty object")
                return self.respond(200, {"find": box.find, "cancel": box.cancel,
                                          "forget": box.forget}[action]())
            except BoxError:
                return self.respond(503, {"error": "Sync Box not found"})
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid Sync Box request"})
            except OSError:
                return self.respond(503, {"error": "Sync Box unavailable"})

        def hue_bridge(self, action):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "Hue bridge payload too large"})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected an object")
                if action == "pair":
                    if set(data) != {"ip"}:
                        raise ValueError("Expected an address")
                    return self.respond(200, bridge.pair(data["ip"]))
                if data:
                    raise ValueError("Expected an empty object")
                return self.respond(200, {"find": bridge.find, "cancel": bridge.cancel}[action]())
            except Configured:
                return self.respond(409, {"error": "the service configuration names a Hue bridge",
                                          "reason": "configured"})
            except OtherBridge:
                return self.respond(409, {"error": "another Hue bridge has connected lights",
                                          "reason": "other_bridge"})
            except BridgeError:
                return self.respond(503, {"error": "Hue bridge not found"})
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid Hue bridge request"})
            except OSError:
                return self.respond(503, {"error": "Hue bridge unavailable"})

        def bridge_pairing(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "bridge payload too large"})
                if json.loads(self.rfile.read(size)) != {}:
                    raise ValueError("Expected an empty object")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid bridge request"})
            return self.respond(*press_link_button())

        def move_bridge(self):
            """Stage the plugin's bridge identity from an uploaded Homebridge backup."""
            if homekit is None:
                return self.respond(404, {"error": "not found"})
            if self.headers.get_content_type() not in BACKUP_TYPES:
                return self.respond(415, {"error": "Homebridge backup required"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = 0
            if size > BACKUP_LIMIT:
                return self.respond(413, {"error": "too-large"})
            if size <= 0:
                return self.respond(400, {"error": "not-a-backup"})
            if homekit["authority"] != "homekit":
                return self.respond(409, {"error": "off"})
            if not uploading.acquire(blocking=False):
                self.close_connection = True  # the body stays unread
                return self.respond(409, {"error": "busy"})
            try:
                return self.receive_backup(size)
            finally:
                uploading.release()

        def receive_backup(self, size):
            try:
                with staging:
                    homekit_bridge.refuse_move(homekit["directory"])
            except homekit_bridge.ImportRefused as refused:
                self.close_connection = True
                return self.respond(409, {"error": refused.code})
            descriptor, name = tempfile.mkstemp(prefix="tmp-homebridge-backup-",
                                                dir=state_dir)
            previous = self.connection.gettimeout()
            deadline = time.monotonic() + UPLOAD_DEADLINE
            try:
                with os.fdopen(descriptor, "wb") as upload:
                    left = size
                    while left:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("upload deadline")
                        self.connection.settimeout(min(UPLOAD_TIMEOUT, remaining))
                        chunk = self.rfile.read1(min(left, 1 << 20))
                        if not chunk:
                            self.close_connection = True
                            return self.respond(400, {"error": "not-a-backup"})
                        upload.write(chunk)
                        left -= len(chunk)
                self.connection.settimeout(previous)
                with staging:
                    homekit_bridge.stage_import(homekit["directory"], Path(name),
                                                homekit["address"])
            except TimeoutError:
                self.close_connection = True
                return self.respond(400, {"error": "not-a-backup"})
            except homekit_bridge.ImportRefused as refused:
                return self.respond(409, {"error": refused.code})
            except OSError:
                return self.respond(503, {"error": "unavailable"})
            finally:
                Path(name).unlink(missing_ok=True)
            return self.respond(200, apple_home())

        def new_bridge(self):
            """Add the lamps to Apple Home as new instead of moving the plugin's bridge."""
            if homekit is None:
                return self.respond(404, {"error": "not found"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "payload too large"})
                if json.loads(self.rfile.read(size)) != {}:
                    raise ValueError("Unexpected fields")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid request"})
            try:
                with staging:
                    if apple_home()["state"] != "external":
                        return self.respond(409, {"error": "state"})
                    homekit_bridge.stage_new(homekit["directory"], homekit["address"])
            except homekit_bridge.ImportRefused as refused:
                return self.respond(409, {"error": refused.code})
            except OSError:
                return self.respond(503, {"error": "unavailable"})
            return self.respond(200, apple_home())

        def homebridge(self, action):
            if pairing is None:
                return self.respond(404, {"error": "not found"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.respond(413, {"error": "Homebridge payload too large"})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict) or set(data) != ({"code"} if action == "pair"
                                                                else set()):
                    raise ValueError("Unexpected fields")
            except (ValueError, TypeError):
                return self.respond(400, {"error": "invalid Homebridge request"})
            try:
                if action == "pair":
                    return self.respond(200, pairing.pair(data["code"]))
                if action == "revoke":
                    pairing.revoke()
                else:
                    authority, _ = power_owner_status()
                    if authority is None:
                        return self.respond(503, {"accepted": False, "reason": "unavailable"})
                    if authority != "homekit":
                        # /homekit is closed under the remote owner: a code would pair nothing.
                        return self.respond(409, {"accepted": False, "reason": "authority"})
                    if pairing.address is None:
                        # The plugin pairs only within the core network of a container install.
                        return self.respond(409, {"accepted": False, "reason": "network"})
                    return self.respond(200, pairing.issue())
            except PairingRefused:
                return self.respond(403, {"error": "wrong or expired code"})
            except OSError:
                return self.respond(503, {"error": "power key unavailable"})
            authority, seen = power_owner_status()
            return self.respond(200, pairing.status(seen, authority))

        def local_request(self):
            port = self.server.server_port
            # Loopback plus the LAN names the owner listed; any other Host
            # (DNS rebinding) or a cross-site Origin is refused.
            accepted = {f"{name}:{port}" for name in ("127.0.0.1", "localhost", *hosts)}
            if self.headers.get("Host", "").lower() not in accepted:
                return False
            origin = self.headers.get("Origin")
            origins = {"http://" + host for host in accepted}
            return (origin is None or origin.lower() in origins) and (
                self.headers.get("Sec-Fetch-Site") != "cross-site"
            )

    Handler.guard = guard
    Handler.light_changes = changes
    Handler.has_hue_lights = staticmethod(has_hue_lights)
    Handler.lan_search = staticmethod(lan_search)
    return Handler


def serve(token_file, state_dir, bind="127.0.0.1", port=19881,
          adapter_url="http://127.0.0.1:19880", bridge_url="http://127.0.0.1",
          hosts=(), hue_config=None, power_key_file=None, homekit=None, bridge_address=None):
    """Serve until interrupted; SIGTERM handling belongs to the caller.

    ``homekit`` describes the built-in HomeKit bridge: ``directory``, ``authority``
    and ``address`` (the LAN address it advertises on). ``bridge_address`` is the LAN
    address of the virtual Hue bridge, shown where the owner pairs a Hue app.
    """
    pairing = None
    if power_key_file is not None:
        # The plugin reaches the adapter at the same origin Light Studio uses.
        pairing = HomebridgePairing(state_dir, power_key_file, adapter_url,
                                    forbidden_file=token_file, studio_port=port)
    handler = handler_for(
        Path(token_file), Path(state_dir), adapter_url=adapter_url, bridge_url=bridge_url,
        hosts=hosts, hue_config=hue_config, pairing=pairing, homekit=homekit,
        bridge_address=bridge_address)
    server = ThreadingHTTPServer((bind, port), handler)
    stop = threading.Event()
    threading.Thread(target=handler.guard.run, args=(stop,), daemon=True).start()
    handler.light_changes.start()
    print(f"Setup studio: http://{bind}:{port} (autosaved desk setup)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        handler.light_changes.stop()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=19881)
    args = parser.parse_args()
    # Development entry point; the packaged service passes explicit paths.
    token = Path(__file__).resolve().parents[1] / "bridge/state/adapter-token"
    serve(token, token.parent, port=args.port)


if __name__ == "__main__":
    main()
