"""Hue compatibility probe with an optional allowlisted host-side live adapter."""

import hmac
import json
import logging
import os
import secrets
import sys
import threading
import time
import uuid
from pathlib import Path
from types import FunctionType

# The upstream pairing handler logs generated API keys at INFO. Keep them private.
logging.disable(logging.CRITICAL)
sys.path.insert(0, "/opt/hue-emulator")

from hue_contract import CONTRACT  # noqa: E402
from hue_runtime_guard import GUARD_EXIT, check, report  # noqa: E402

# Stop before any diyHue import when the runtime no longer has every name the
# bridge modules patch (see hue_contract); Light Studio reads the reason.
runtime_problems = check(CONTRACT["patch_points"], "/opt/hue-emulator")
report(os.environ.get("CONFIG_PATH") or None, runtime_problems)
if runtime_problems:
    for problem in runtime_problems:
        print(f"Hue runtime changed: {problem}", file=sys.stderr)
    sys.exit(GUARD_EXIT)

from hue_events import install_event_journal, install_event_route  # noqa: E402

# Capture publication before configManager loads Hue object modules and their
# imported StreamEvent aliases. The original legacy queue remains intact.
event_journal = install_event_journal()

import hue_identity  # noqa: E402
import hue_parity  # noqa: E402
import hue_placement  # noqa: E402
from hue_refusals import WRITES, Refusals, hue_path, refusal  # noqa: E402

# diyHue cannot start with a config.yaml it cannot load; without it, diyHue starts
# with its defaults and the users come back from the snapshot.
if os.environ.get("CONFIG_PATH"):
    hue_identity.set_aside_unloadable_settings(
        Path(os.environ["CONFIG_PATH"]) / "config.yaml")

import configManager  # noqa: E402
import room_groups  # noqa: E402
import scene_edits  # noqa: E402
from entertainment_stream import (  # noqa: E402
    AREA_ID,
    CAPTURE_POSITIONS,
    GRADIENT_MODE,
    GROUP_ID,
    IDENTITY_NAMESPACE,
    SLOT_CHANNELS,
)
from flask import abort, g, has_request_context, jsonify, request  # noqa: E402
from gradient_profile import configure_hue_gradient, configure_signe, validate_gradient  # noqa: E402
from hue_names import (  # noqa: E402
    AREA_NAME,
    MONITOR_NAME,
    ROOM_NAME,
    SLOT_ROLES,
    OwnerNames,
    hue_play_name,
    project_default_names,
    rename_legacy,
)
from hue_resource_compat import canonical_collection, install_resource_compat  # noqa: E402
from HueObjects import (  # noqa: E402
    ApiUser,
    EntertainmentConfiguration,
    Group,
    Light,
    Scene,
    StreamEvent,
)
from lamp_names import GOVEE_LIMIT, HUE_LIMIT, LampNames  # noqa: E402
from rooms import FIRST_ROOM, Rooms  # noqa: E402
from stream_diagnostics import StreamDiagnostics  # noqa: E402
from virtual_lights import default_name, hue_plan, migrated_hue_slots, plan  # noqa: E402
from virtual_lights import load as load_registry  # noqa: E402
from virtual_lights import signature as registry_signature  # noqa: E402
from werkzeug.exceptions import RequestEntityTooLarge  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402
from werkzeug.wsgi import ClosingIterator  # noqa: E402

# The owner's time zone comes from the environment (TZ in the project file).
timezone = os.environ.get("TZ") or "Etc/UTC"
state = Path(configManager.runtimeConfig.arg["CONFIG_PATH"])
state.chmod(0o700)
layout_store = Rooms(state)
# The core name store keeps one name per lamp. It takes the names an older layout
# holds before anything saves a layout: a save rewrites the layout without them. A
# seed that fails at start is retried, and every room change waits until it is stored.
lamp_names = LampNames(state / "lamp-names.json", seed=layout_store.legacy_role_names)
layout_store.before_write = lamp_names.ensure_seeded
try:
    lamp_names.ensure_seeded()
except OSError as error:
    print(f"Lamp names: older names not stored at start: {error}", file=sys.stderr)


def local_secret(name, size):
    path = state / name
    if not path.exists():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(secrets.token_hex(size) + "\n")
    return path.read_text().strip()


token = local_secret("probe-token", 24)
api_key = local_secret("probe-api-key", 16)
config = configManager.bridgeConfig.yaml_config
settings = config["config"]
# Hue clients keep their pairing and scenes when diyHue's files are lost: the users
# (config.yaml) and the scenes are rebuilt from the identity snapshot, but only from
# a snapshot of this bridge, and never merged into a file diyHue has.
identity = hue_identity.read(state)
identity_files = configManager.bridgeConfig.CONFIG_FILES
identity_lost = {resource for resource in ("groups", "lights", "scenes")
                 if hue_identity.lost(state / identity_files[resource])}
if hue_identity.lost_users(state / identity_files["config"]):
    identity_lost.add("config")
if identity_lost:
    hue_identity.keep_previous(state)
if identity is not None and identity["bridgeid"] != settings["bridgeid"]:
    identity = None
    print("Hue identity: snapshot of another bridge id, not restored", file=sys.stderr)
if identity is not None and "config" in identity_lost:
    restored = hue_identity.restore_users(config, identity, ApiUser.ApiUser)
    print(f"Hue identity: restored {restored} API users", file=sys.stderr)
settings.update(
    {
        "discovery": False,
        "Remote API enabled": False,
        "timezone": timezone,
        "apiversion": "1.78.0",
        "swversion": "1978545030",
        "users": {"probe@localhost": {"password": generate_password_hash(token)}},
    }
)
for protocol in (
    "mqtt",
    "deconz",
    "homeassistant",
    "yeelight",
    "native_multi",
    "tasmota",
    "wled",
    "shelly",
    "esphome",
    "hyperion",
    "tpkasa",
    "elgato",
    "govee",
    "hue_bl",
):
    settings[protocol] = {"enabled": False}
settings["hue"] = {}
settings["tradfri"] = {}
include_strip = os.environ.get("PROBE_HUE_STRIP", "false").lower() == "true"
include_hue_play = os.environ.get("PROBE_HUE_PLAY", "false").lower() == "true"
include_entertainment = os.environ.get("PROBE_ENTERTAINMENT", "false").lower() == "true"
# One virtual light per enrolled Govee light (see virtual_lights). The migrated
# lamps keep slots 1 and 2; a light enrolled later gets its registry slot and a
# UUID seeded from its registry id. A segmented light is a gradient light in the
# gradient mode, any other one a color bulb.
registry_at_start = registry_signature(state)
registry_data = load_registry(state)
govee_lights, _retired = plan(registry_data)
govee_slots = {item["slot"]: item["light"] for item in govee_lights}
# A Hue light enrolled after the migration (see virtual_lights.hue_plan) gets its
# registry slot and seed. It mirrors its native light: a gradient light for a
# gradient model or several channels, else a color bulb. Like a later Govee light it
# joins the room only.
hue_lights = hue_plan(registry_data) if include_strip and include_hue_play else []
hue_slots = {item["slot"]: item["light"] for item in hue_lights}
gradient_slots = {item["slot"] for item in govee_lights if GRADIENT_MODE and item["segmented"]}
# A migrated Hue light that the owner removed keeps its virtual light in the Sync
# Box's Entertainment area, so the stream topology stays; nothing drives it.
migrated_hue = migrated_hue_slots(registry_data)
selected_slots = (
    set(govee_slots)
    | set(hue_slots)
    | ({"3"} & set(migrated_hue) if include_strip else set())
    | ({"4", "5", "6"} & set(migrated_hue) if include_hue_play else set())
)
if any(light.protocol != "dummy" for light in config["lights"].values()):
    raise RuntimeError("This probe refuses physical-device protocols")
for item in govee_lights:
    identifier = item["slot"]
    if identifier not in config["lights"]:
        lamp = Light.Light(
            {
                "id_v1": identifier,
                "id_v2": str(uuid.uuid5(uuid.NAMESPACE_URL,
                                        f"{IDENTITY_NAMESPACE}/{item['seed']}")),
                "name": default_name(item),
                "modelid": "LCT015",
                "protocol": "dummy",
            }
        )
        lamp.state.update({"on": True, "bri": 200, "reachable": True})
        config["lights"][identifier] = lamp
        config["groups"]["0"].add_light(lamp)
    lamp = config["lights"][identifier]
    lamp.state["reachable"] = True
    configure_signe(lamp, identifier in gradient_slots)
for item in hue_lights:
    identifier = item["slot"]
    gradient = item["gradient"]
    if identifier not in config["lights"]:
        neutral = {"x": 0.3127, "y": 0.3290}
        lamp = Light.Light(
            {
                "id_v1": identifier,
                "id_v2": str(uuid.uuid5(uuid.NAMESPACE_URL,
                                        f"{IDENTITY_NAMESPACE}/{item['seed']}")),
                "name": default_name(item),
                "modelid": "LCX006" if gradient else "LCT015",
                "protocol": "dummy",
                "protocol_cfg": ({"points_capable": 5, "proxy_color_kind": "gradient"}
                                 if gradient else {"proxy_color_kind": "xy"}),
            }
        )
        lamp.state.update({"on": True, "bri": 200, "colormode": "xy",
                           "xy": [neutral["x"], neutral["y"]]})
        if gradient:
            lamp.state["gradient"] = {
                "points": [{"color": {"xy": dict(neutral)}} for _ in range(5)]}
        config["lights"][identifier] = lamp
        config["groups"]["0"].add_light(lamp)
    elif gradient:
        # A gradient light that an earlier gateway made a color bulb becomes one.
        configure_hue_gradient(config["lights"][identifier])
    config["lights"][identifier].state["reachable"] = True
for identifier, lamp in config["lights"].items():
    # A removed light keeps its virtual light for a rejoin, and so does a light
    # of a registry that is gone or invalid. Neither is driven.
    if identifier not in selected_slots:
        lamp.state["reachable"] = False
if "1" not in config["groups"] and FIRST_ROOM in layout_store.index()["rooms"]:
    room_data = {"id_v1": "1", "name": ROOM_NAME, "type": "Room", "class": "Office"}
    # The first room was created with a random id; a lost groups file keeps it.
    if hue_identity.group_id(identity, "1") is not None:
        room_data["id_v2"] = hue_identity.group_id(identity, "1")
    room = Group.Group(room_data)
    for lamp in config["lights"].values():
        room.add_light(lamp)
    config["groups"]["1"] = room
if include_strip:
    if "3" not in config["lights"]:
        lamp = Light.Light(
            {
                "id_v1": "3",
                "id_v2": str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"{IDENTITY_NAMESPACE}/HueMonitorStrip")
                ),
                "name": MONITOR_NAME,
                "modelid": "LCX006",
                "protocol": "dummy",
                "protocol_cfg": {"points_capable": 5, "proxy_color_kind": "gradient"},
            }
        )
        neutral = {"x": 0.3127, "y": 0.3290}
        lamp.state.update(
            {
                "on": True,
                "bri": 200,
                "colormode": "xy",
                "xy": [neutral["x"], neutral["y"]],
                "gradient": {"points": [{"color": {"xy": dict(neutral)}} for _ in range(5)]},
            }
        )
        config["lights"]["3"] = lamp
        config["groups"]["0"].add_light(lamp)
if include_hue_play:
    for identifier, side in (("4", "Left"), ("5", "Center"), ("6", "Right")):
        if identifier not in config["lights"]:
            lamp = Light.Light(
                {
                    "id_v1": identifier,
                    "id_v2": str(
                        uuid.uuid5(uuid.NAMESPACE_URL, f"{IDENTITY_NAMESPACE}/HuePlay" + side)
                    ),
                    "name": hue_play_name(side),
                    "modelid": "LCT015",
                    "protocol": "dummy",
                    "protocol_cfg": {"proxy_color_kind": "xy"},
                }
            )
            lamp.state.update({"on": True, "bri": 200, "reachable": True})
            config["lights"][identifier] = lamp
            config["groups"]["0"].add_light(lamp)
# diyHue shows these models as gradient lights.
GRADIENT_MODELS = ("LCX002", "915005987201", "LCX004", "LCX006")
# The desk area's entertainment services ({rid: (slot, gradient)}) and the place the
# Hue app keeps for each of its lights (see hue_placement).
desk_services = {}
desk_rids = {}  # {slot: the slot's entertainment service id}
desk_placement = {}
# What each Hue app key last read or sent ({key: {slot: (baseline, remainder,
# generation)}}): where it puts each light, the part of its moves the grid step left,
# and, with a remainder, the generation of the light's room layout it was left in (see
# desk_moves).
# The app sends every light: a light counts as moved only if it changed against what
# that app knows, so an app that read before a Light Studio move does not undo it.
desk_seen = {}
# The number of placement updates each Hue app key has had accepted: a read made while
# one was saved must not replace what the app knows after it (see keep_desk_read).
desk_updates = {}
# The last placement update each Hue app key had accepted ({key: {slot: positions}}),
# until that key reads the area again with nothing in between: the same update sent again
# is a retry, which moves nothing, whatever reads overlapped it (see apply_desk_placement).
desk_last = {}
# One placement update at a time saves every update accepted before it.
desk_placement_lock = threading.Lock()


# The Light Studio row of each desk slot: the migrated lights by role, an enrolled
# light by its registry id.
desk_rows = {"1": "govee-left", "2": "govee-right", "3": "hue-monitor", "4": "play-left",
             "5": "play-center", "6": "play-right", **govee_slots, **hue_slots}


def desk_generation(slot):
    """Changes whenever the layout of the slot's room is saved, by anyone: None for a
    light without a row."""
    light = desk_rows.get(slot)
    store = layout_store.store(layout_store.room_of(light)) if light is not None else None
    return None if store is None else store.generation()


def desk_row(slot):
    """The slot's Light Studio row and its room's screen, or None without a row."""
    light = desk_rows.get(slot)
    layout = layout_store.layout_for(light) if light is not None else None
    row = next((row for row in (layout or {}).get("devices", ()) if row["id"] == light), None)
    return None if row is None else (row, layout.get("screen"))


def desk_place(slot, found=None):
    """Where the Hue app shows a desk light: where Light Studio places it (wall point
    and depth), else as the app last placed it, else from the light's capture
    channels. ``found`` is the slot's ``desk_row`` when the caller has it."""
    found = desk_row(slot) if found is None else found
    stored = desk_placement.get(slot)
    if found is not None:
        row, screen = found
        gradient = config["lights"][slot].modelid in GRADIENT_MODELS
        return hue_placement.shown(row, screen, gradient, len(SLOT_CHANNELS[slot]))
    if stored is not None:
        return [dict(position) for position in stored]
    # A gradient light from its first to its last channel, any other light at its
    # first channel.
    channels = SLOT_CHANNELS[slot]
    gradient = config["lights"][slot].modelid in GRADIENT_MODELS
    endpoints = (channels[0], channels[-1]) if gradient else (channels[0],)
    return [dict(zip(("x", "y", "z"), CAPTURE_POSITIONS[channel])) for channel in endpoints]


def desk_service(slot):
    return {"rtype": "entertainment", "rid": desk_rids[slot]}


def desk_locations(places):
    """The ``service_locations`` of the area for ``places``, ``{slot: positions}``."""
    return [{"service": desk_service(slot), "positions": place, "position": place[0],
             "equalization_factor": 1}
            for slot, place in places.items()]


def desk_snapshot(reader):
    """``(places, updates)``: where the app is shown each desk light, and the number of
    updates ``reader`` has had accepted. The caller holds the placement lock, under
    which an update is accepted: both come from one state."""
    return {slot: desk_place(slot) for slot in SLOT_CHANNELS}, desk_updates.get(reader, 0)


if include_entertainment:
    if not include_strip or not include_hue_play:
        raise RuntimeError("Desk Entertainment requires all six virtual lights")
    identifier = "90"
    if identifier not in config["groups"]:
        config["groups"][identifier] = EntertainmentConfiguration.EntertainmentConfiguration(
            {
                "id_v1": identifier,
                "id_v2": GROUP_ID,
                "name": AREA_NAME,
                "configuration_type": "monitor",
            }
        )
    area = config["groups"][identifier]
    if area.id_v2 != GROUP_ID:
        raise RuntimeError("Desk Entertainment group ID is occupied")
    area.lights = []
    for slot in SLOT_CHANNELS:
        lamp = config["lights"][slot]
        area.add_light(lamp)
        rid = str(uuid.uuid5(uuid.NAMESPACE_URL, lamp.id_v2 + "entertainment"))
        desk_services[rid] = (slot, lamp.modelid in GRADIENT_MODELS)
        desk_rids[slot] = rid
    desk_placement.update(hue_placement.load(state, desk_services))
    for slot in SLOT_CHANNELS:
        area.locations[config["lights"][slot]] = desk_place(slot)

    original_area_api = EntertainmentConfiguration.EntertainmentConfiguration.getV2Api

    def desk_reader():
        """The Hue app key a GET of the area or of the listing answers, or None."""
        if not has_request_context() or request.method != "GET":
            return None
        rule = request.url_rule.rule if request.url_rule is not None else None
        if rule not in ("/clip/v2/resource", RESOURCE_RULE, SINGLE_RESOURCE_RULE):
            return None
        # The listing has no resource; a single resource must be the area's type.
        resource = (request.view_args or {}).get("resource", "entertainment_configuration")
        if resource != "entertainment_configuration":
            return None
        return request.headers.get("hue-application-key")

    def desk_area_api(area):
        result = original_area_api(area)
        if area.id_v2 == GROUP_ID:
            # What the app reads is what it knows: a read of the area keeps it.
            reader = desk_reader()
            with desk_placement_lock:
                places, updates = desk_snapshot(reader)
            # Capture anchors stay fixed; physical geometry is projected by the
            # host from Light Studio without changing the Box's stream topology.
            coordinates = CAPTURE_POSITIONS
            result["channels"] = []
            for slot, channels in SLOT_CHANNELS.items():
                service = desk_service(slot)
                for index, channel in enumerate(channels):
                    result["channels"].append(
                        {
                            "channel_id": channel,
                            "members": [{"index": index, "service": dict(service)}],
                            "position": dict(zip(("x", "y", "z"), coordinates[channel])),
                        }
                    )
            result["channels"].sort(key=lambda channel: channel["channel_id"])
            result["locations"] = {"service_locations": desk_locations(places)}
            if reader is not None:
                # Kept only if the answer sent holds the desk area (see keep_desk_read).
                g.desk_read = (reader, places, result["id"], updates)
        return result

    EntertainmentConfiguration.EntertainmentConfiguration.getV2Api = desk_area_api
    original_light_entertainment = Light.Light.getV2Entertainment

    def desk_light_entertainment(lamp):
        result = original_light_entertainment(lamp)
        if lamp.id_v1 == "3":
            result["segments"] = {
                "configurable": False,
                "max_segments": 10,
                "segments": [{"start": i, "length": 1} for i in range(9)],
            }
        return result

    Light.Light.getV2Entertainment = desk_light_entertainment

if api_key not in config["apiUsers"]:
    config["apiUsers"][api_key] = ApiUser.ApiUser(
        api_key, "LightsCanCommunicateV2Probe#selftest", None)
# A removed pairing stays removed: diyHue acknowledges a whitelist delete before its
# debounced save, so config.yaml or the snapshot may still hold a revoked key. Its
# objects pass to the bridge's own user, as diyHue's delete passes them on; the start
# save below writes the files without it.
revoked_users = hue_identity.revoked(state)
if revoked_users is None:
    # Without the record a removed pairing could come back from a stale config.yaml
    # or snapshot; the bridge stays stopped, like a changed runtime, until the owner
    # repairs or removes the file.
    print("Hue identity: state/hue-revoked.json cannot be read; not starting",
          file=sys.stderr)
    report(state, ["hue-revoked.json:revocation record:unreadable"])
    sys.exit(GUARD_EXIT)
revoked_names = set()
if revoked_users:
    revoked_names = set(hue_identity.drop_revoked(config, revoked_users,
                                                  config["apiUsers"][api_key]))
    if revoked_names:
        print(f"Hue identity: removed {len(revoked_names)} revoked API users",
              file=sys.stderr)
# With its users file lost, diyHue loaded the groups without an owner.
if "config" in identity_lost:
    hue_identity.restore_group_owners(config, state / identity_files["groups"])
rename_legacy(config)


def publish_light_names(lamps):
    """Tell Hue clients about renamed lights the way diyHue announces other updates."""
    for lamp in lamps:
        resource = lamp.getV2Api()
        StreamEvent({
            "creationtime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "id": str(uuid.uuid4()), "type": "update",
            "data": [{key: resource[key] for key in ("id", "id_v1", "type", "metadata")
                      if key in resource}],
        })


# Each room is a Room group with the virtual lights of its connected lights (#78);
# a light enrolled later joins its room's group, but not the Entertainment area:
# the Sync Box pairing stays as it is. A removed light's virtual light stays.
room_index = layout_store.index()
room_owned = room_groups.load_owned(state, FIRST_ROOM)
room_group_ids, room_deleted = room_groups.plan(room_index["rooms"], room_owned,
                                                set(config["groups"]))
room_slots = {slot: light for slot, light in
              {**govee_slots, **hue_slots, **migrated_hue}.items() if slot in selected_slots}
room_scene_states = room_groups.load_kept(state)
# diyHue's loader drops a scene whose owner, room group or lights it lost. The scenes
# file still has its record, so it comes back from there; a lost scenes file comes
# back from the snapshot. Scenes go back into their room groups before the rooms
# trim scene states.
scene_records = hue_identity.saved_scenes(state / identity_files["scenes"])
if scene_records is None and identity is not None:
    scene_records = identity["scenes"]
room_names = room_groups.room_names(layout_store)
if scene_records:
    room_groups.create_missing(config, Group.Group, IDENTITY_NAMESPACE, room_group_ids,
                               room_names)
    restored = hue_identity.restore_scenes(config, scene_records, Scene.Scene,
                                           dropped=revoked_names,
                                           heir=config["apiUsers"][api_key])
    if restored:
        print(f"Hue identity: restored {restored} scenes", file=sys.stderr)
room_groups.apply(
    config, Group.Group, IDENTITY_NAMESPACE, room_group_ids, room_deleted,
    room_groups.members(room_index["rooms"],
                        lambda light: layout_store.room_of(light, room_index), room_slots),
    room_names, room_scene_states)
room_groups.save_owned(state, room_group_ids)
room_groups.save_kept(state, room_scene_states)
# From here every primary save of users or scenes rewrites the snapshot; the start
# save below creates it on an existing install.
hue_identity.install(configManager.bridgeConfig, state)
rooms_at_start = room_groups.signature(layout_store, room_slots.values())

# The virtual light follows the core name store and a rename in the Hue app goes back
# into it. Resource IDs stay.
name_slots = {**govee_slots, **hue_slots,
              **{slot: role for slot, role in SLOT_ROLES.items()
                 if slot in selected_slots and role not in govee_slots.values()}}
owner_names = OwnerNames(
    config["lights"], name_slots, lamp_names,
    {slot: GOVEE_LIMIT if slot in govee_slots else HUE_LIMIT for slot in name_slots},
    project_default_names([*govee_lights, *hue_lights]),
    save=lambda: configManager.bridgeConfig.save_config(backup=False),
    publish=publish_light_names,
)
owner_names.apply(announce=False)  # Nothing listens before the bridge starts.
configManager.bridgeConfig.save_config(backup=False)

from bridge_output import BridgeOutput, PlayGuard, desk_palette_index  # noqa: E402
from entertainment_receiver import EntertainmentReceiver, UdpPortGuard  # noqa: E402
from flaskUI import restful, v2restapi  # noqa: E402
from hue_power_requests import HuePowerRequests, HuePowerUnavailable  # noqa: E402
from HueEmulator3 import app, main  # noqa: E402
from lights.protocols import protocols  # noqa: E402
from power_feedback import PowerFeedback  # noqa: E402
from scene_play_intent import install_scene_play_intent  # noqa: E402
from services import updateManager  # noqa: E402

install_resource_compat(
    v2restapi, Group.Group, settings["bridgeid"], config["groups"], Group, Light.Light
)

udp_guard = UdpPortGuard() if include_entertainment else None
if udp_guard is not None:
    udp_guard.start()
entertainment_receiver = EntertainmentReceiver(
    os.environ["PROBE_ADAPTER_URL"],
    local_secret("adapter-token", 24),
    enabled=include_entertainment and not (state / "live-output-hold").exists(),
    udp_guard=udp_guard,
    diagnostics=StreamDiagnostics(state / 'bridge-stream-health.jsonl'),
)
if include_entertainment:
    entertainment_receiver.bind(area)
restful.entertainmentService = entertainment_receiver.serve

original_build_config = restful.buildConfig


def bridge_v2_config():
    """The full v1 config with the fields a Hue Bridge v2 reports and diyHue leaves
    out; the Hue app reads them with the bridge's network settings."""
    result = original_build_config()
    result.update(analyticsconsent=False, httpblocked=False, starterkitid="")
    return result


restful.buildConfig = bridge_v2_config
v2restapi.entertainmentService = entertainment_receiver.serve


def hold_probe_capability_versions():
    """Keep the public BSB002 version fixture independent of online release scraping."""


updateManager.startupCheck = hold_probe_capability_versions


def keep_bundled_runtime():
    """The image pins diyHue and the declared bridge version. The bridge never asks
    Philips or GitHub for updates and never installs one: not from the daily scheduler
    and not when the Hue app checks for or installs a bridge update."""


for name in ("versionCheck", "githubCheck", "githubInstall"):
    setattr(updateManager, name, keep_bundled_runtime)
    # restful imports these names, so its own bindings are replaced too.
    setattr(restful, name, keep_bundled_runtime)

# An earlier start may have found a diyHue update; the Hue app must not offer it.
software_update = settings.get("swupdate2")
if software_update is not None:
    software_update.update(checkforupdate=False, install=False, state="noupdates")
    if isinstance(software_update.get("bridge"), dict):
        software_update["bridge"]["state"] = "noupdates"
    if isinstance(software_update.get("autoinstall"), dict):
        software_update["autoinstall"]["on"] = False


def reject_physical_output(*args, **kwargs):
    raise RuntimeError("Physical output is disabled in the compatibility probe")


for protocol in protocols:
    protocol.set_light = reject_physical_output

live_output = None
if (
    os.environ.get("PROBE_LIVE_OUTPUT", "false").lower() == "true"
    and not (state / "live-output-hold").exists()
):
    live_output = BridgeOutput(
        os.environ["PROBE_ADAPTER_URL"],
        local_secret("adapter-token", 24),
        include_strip=include_strip,
        include_hue_play=include_hue_play,
        govee_slots=govee_slots,
        hue_slots=hue_slots,
        migrated_hue=migrated_hue,
    )

original_set_state = Light.Light._setV1State
original_dynamic_play = Light.Light.dynamicScenePlay
play_guard = PlayGuard()
power_feedback = None
power_requests = None


Scene.Thread = play_guard.thread_factory(
    Scene.Thread,
    original_dynamic_play,
    index_selector=desk_palette_index if include_strip else None,
)
original_activate = Scene.Scene.activate


def serialized_activate(scene, values):
    with play_guard.lock:
        if values.get("recall", {}).get("action") == "deactivate":
            for reference in scene.lights:
                lamp = reference()
                if lamp is not None:
                    play_guard.cancel(lamp)
                    if live_output is not None and lamp.id_v1 in selected_slots:
                        live_output.submit(lamp.id_v1, {"on": False}, 0)
        return original_activate(scene, values)


Scene.Scene.activate = serialized_activate


def forward_selected_state(lamp, values, advertise=True):
    if lamp.id_v1 in gradient_slots and "gradient" in values:
        try:
            validate_gradient(values["gradient"])
        except ValueError:
            abort(400)
    transitiontime = values.get("transitiontime", 4)
    changed = bool(set(values) & {"on", "bri", "xy", "ct", "hue", "sat", "gradient"})
    with play_guard.lock:
        generation = play_guard.worker_generation(lamp)
        if generation is not None and not play_guard.current(lamp, generation):
            return None
        if changed and generation is None:
            play_guard.cancel(lamp)
        if power_feedback is not None:
            values = power_feedback.constrain(lamp, values)
        result = original_set_state(lamp, values, advertise)
        if changed and lamp.id_v1 in selected_slots:
            # Retain the current virtual color mode even while physical output
            # is excluded, so a later rejoin cannot revive an older palette.
            for field, kind in (
                ('gradient','gradient'), ('xy','xy'), ('ct','ct'), ('hue','hs'), ('sat','hs'),
            ):
                if field in values:
                    lamp.protocol_cfg['proxy_color_kind'] = kind
                    break
        if changed and lamp.id_v1 in selected_slots and live_output is not None:
            # Keep the Core's desired-state cache current while excluded; its
            # hardware membership gates prevent physical writes until rejoin.
            selected = {
                key: lamp.state[key]
                for key in ("on", "bri", "colormode", "xy", "ct", "hue", "sat", "gradient")
                if key in lamp.state
            }
            if (lamp.id_v1 in {"3", "4", "5", "6"} or lamp.id_v1 in hue_slots
                    or lamp.id_v1 in gradient_slots):
                selected["_changed"] = sorted(values)
                selected["_color_kind"] = lamp.protocol_cfg.get(
                    "proxy_color_kind", "ct" if lamp.state.get("colormode") == "ct" else "xy"
                )
            live_output.submit(lamp.id_v1, selected, transitiontime)
        return result


Light.Light._setV1State = forward_selected_state


def resume_power_color(lamp, full=False):
    if (live_output is None
            or not layout_store.present(live_output.slots.get(lamp.id_v1, ''))):
        return
    selected = {
        key: lamp.state[key]
        for key in ("on", "bri", "colormode", "xy", "ct", "hue", "sat", "gradient")
        if key in lamp.state
    }
    selected["_color_kind"] = lamp.protocol_cfg.get(
        "proxy_color_kind", "ct" if lamp.state.get("colormode") == "ct" else "xy"
    )
    color_fields = {'gradient':['gradient'], 'ct':['ct'], 'xy':['xy'], 'hs':['hue','sat']}
    selected['_changed'] = (
        ['on','bri'] + color_fields[selected['_color_kind']] if full else ['on'])
    live_output.submit(lamp.id_v1, selected, 0)


def reconcile_membership(previous):
    current = {role:layout_store.present(role) for role in live_output.slots.values()}
    if previous is not None:
        for slot, role in live_output.slots.items():
            if current[role] and not previous.get(role, True):
                # Rejoin uses the current virtual scene with a new envelope.
                resume_power_color(config['lights'][slot], full=True)
    return current


def watch_layout():
    previous = None
    while True:
        try:
            previous = reconcile_membership(previous)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(.25)


if live_output is not None:
    threading.Thread(target=watch_layout, daemon=True, name='desk-composition').start()


def watch_owner_names():
    while True:
        try:
            owner_names.apply()
            # A renamed room renames its group without a restart.
            if room_groups.rename(config, room_group_ids, room_groups.room_names(layout_store)):
                with play_guard.lock:
                    configManager.bridgeConfig.save_config(backup=False)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        time.sleep(.5)


threading.Thread(target=watch_owner_names, daemon=True, name='desk-names').start()


def watch_registry():
    """Restart the bridge when the enrolled lights or the rooms change (see
    light_enrollment and room_groups).

    The adapter changes the registry only while Sync output is off. Docker
    restarts the finished container, and the bootstrap creates the new virtual
    lights from the registry.
    """
    while True:
        time.sleep(2)
        try:
            changed = (registry_signature(state) != registry_at_start
                       or room_groups.signature(layout_store, room_slots.values())
                       != rooms_at_start)
        except (OSError, ValueError):
            continue
        if changed:
            print("Light registry or rooms changed; restarting the bridge.", flush=True)
            with play_guard.lock:
                configManager.bridgeConfig.save_config(backup=False)
            os._exit(0)


threading.Thread(target=watch_registry, daemon=True, name='desk-registry').start()


def publish_power_groups(changed_slots):
    for group in config["groups"].values():
        if group.id_v1 != "0" and group.type not in {"Room", "Zone"}:
            continue
        if not any(ref() is not None and ref().id_v1 in changed_slots for ref in group.lights):
            continue
        resource = group.getV2GroupedLight()
        StreamEvent({
            "creationtime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "id": str(uuid.uuid4()), "type": "update",
            "data": [{key: resource[key] for key in
                      ("id", "id_v1", "type", "owner", "on", "dimming")}],
        })


original_light_event = Light.Light.genStreamEvent
original_light_api = Light.Light.getV2Api


def advertise_selected_power(lamp, values):
    with play_guard.lock:
        if power_feedback is not None:
            values = power_feedback.constrain_v2(lamp, values)
        return original_light_event(lamp, values)


def gradient_pixels(lamp, points):
    try:
        segments = lamp.getV2Entertainment()["segments"]["segments"]
        return max(points, sum(segment["length"] for segment in segments))
    except (KeyError, TypeError):
        return points


def with_gradient_mounting(lamp, result):
    """A gradient light as a real bridge reports it: its pixels, its one gradient
    mode, and its mounting set (the Hue app does not place a gradient light whose
    mounting is not set)."""
    gradient = result.get("gradient")
    if not isinstance(gradient, dict):
        return result
    points = gradient.get("points_capable", len(gradient.get("points", [])))
    gradient.update(mode="interpolated_palette", mode_values=["interpolated_palette"],
                    pixel_count=gradient_pixels(lamp, points))
    archetype = (result.get("metadata") or {}).get("archetype")
    result["content_configuration"] = {
        # A lightstrip behind a screen is associated with it, as on a real bridge.
        "association": {"association": "screen" if archetype == "hue_lightstrip"
                        else "not_associated"},
        "orientation": {"status": "set", "configurable": True, "orientation": "horizontal"},
        "order": {"status": "set", "configurable": True, "order": "forward"},
    }
    return result


def power_aware_light_api(lamp):
    with play_guard.lock:
        result = with_gradient_mounting(lamp, original_light_api(lamp))
        return power_feedback.constrain_v2(lamp, result) if power_feedback is not None else result


Light.Light.genStreamEvent = advertise_selected_power
Light.Light.getV2Api = power_aware_light_api
if live_output is not None:
    # Every native Hue light routed for color also gets power, from one map.
    native_power_slots = {slot: role for slot, role in live_output.slots.items()
                          if role in live_output.hue_roles}
    power_feedback = PowerFeedback(
        live_output.url, live_output.token, config["lights"], play_guard.lock,
        resume=resume_power_color, publish_groups=publish_power_groups,
        native_slots=native_power_slots, slots=govee_slots,
    )
    power_feedback.refresh_once()
    power_requests = HuePowerRequests(
        live_output.url, live_output.token, config["lights"], config["groups"], power_feedback,
        enabled=lambda: not (state / "live-output-hold").exists(),
        native_slots=native_power_slots, slots=govee_slots, scenes=config["scenes"],
    )
    power_feedback.start(enabled=lambda: not (state / "live-output-hold").exists())
    live_output.start()

scene_play_intent = install_scene_play_intent(
    Scene, Light.Light, play_guard, config["lights"], config["scenes"], selected_slots,
    state / "scene-play-intent.json",
)
if not (state / "live-output-hold").exists():
    scene_play_intent.replay()


install_event_route(app, event_journal,
                    authorize=lambda headers: "user" in v2restapi.authorizeV2(headers))


# A scene recall or edit holds this from before its power snapshot until its
# request ends: diyHue's recall, then the power the recall switches. Two recalls,
# of one scene or of two scenes that share a lamp, then never compare against a
# power state that the other changed meanwhile. A busy bridge answers 503.
scene_power_lock = threading.Lock()
SCENE_POWER_WAIT = 5


def scene_power_request():
    """Whether this is an authorized request that recalls or edits a scene.

    The key is checked as diyHue checks it, before the lock: a request that diyHue
    will refuse never waits for the lock, nor holds it.
    """
    if request.method != "PUT" or request.url_rule is None:
        return False
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return False
    arguments = request.view_args or {}
    if request.url_rule.rule.startswith("/clip/v2/resource/"):
        return (arguments.get("resource") == "scene"
                and ("recall" in payload or "actions" in payload)
                and "user" in v2restapi.authorizeV2(request.headers))
    return (request.url_rule.rule.startswith("/api/") and "scene" in payload
            and arguments.get("resource") == "groups" and arguments.get("param") == "action"
            and (arguments.get("username") in config["apiUsers"]
                 or request.remote_addr == "127.0.0.1"))


# Requests outside the contract are logged as unsupported; with enforcement on, an
# unsupported write from a Hue client gets a Hue error and never reaches diyHue.
hue_refusals = Refusals(CONTRACT)
hue_enforce = os.environ.get("PROBE_HUE_ENFORCE") == "true"


def request_key():
    parts = request.path.split("/")
    if len(parts) > 2 and parts[1] == "api":
        return parts[2]
    return request.headers.get("hue-application-key")


# Registered first: a refused write runs no other hook.
@app.before_request
def refuse_unsupported():
    rule = request.url_rule.rule if request.url_rule is not None else None
    g.hue_unsupported = not hue_refusals.supported(rule, request.method,
                                                   request.view_args or {})
    # A write that no route serves is refused too, but only on a Hue path; the
    # bridge's own user is project traffic, not a Hue client.
    if (not hue_enforce or not g.hue_unsupported or request.method not in WRITES
            or not hue_path(request.path) or request_key() == api_key):
        return None
    g.hue_refused = True
    body, status = refusal(request.path, request.method)
    response = jsonify(body)
    response.status_code = status
    return response


revocation_lock = threading.Lock()


# A pairing body is small ({"devicetype": ..., "generateclientkey": true}).
PAIRING_BODY_LIMIT = 64 * 1024


def take_revocation_lock():
    revocation_lock.acquire()
    g.revocation_lock = revocation_lock


def release_revocation_lock(_error=None):
    lock = g.pop("revocation_lock", None)
    if lock is not None:
        lock.release()


def restart_gateway():
    """The disk may hold either revocation record; the start applies the one it holds
    (the supervisor starts the gateway again). Called once the answer is sent."""
    print("Hue identity: revocation record state unknown; restarting the gateway",
          file=sys.stderr)
    os._exit(75)


RESTART_KEY = "lights_can_communicate_v2.restart_gateway"


def request_restart():
    # In the WSGI environment, not on a response: Flask may replace the response
    # (an error in a later hook), the environment stays with the request.
    request.environ[RESTART_KEY] = True


def restart_after_response(wsgi_app):
    """Restart the gateway once the final answer of a request that asked for it has
    been sent and closed by the server, whatever response Flask sent."""
    def application(environ, start_response):
        # Flask has run every hook (and any error handling) when wsgi_app returns.
        answer = wsgi_app(environ, start_response)
        if environ.get(RESTART_KEY):
            return ClosingIterator(answer, restart_gateway)
        return answer
    return application


app.wsgi_app = restart_after_response(app.wsgi_app)


def pairing_name_taken(name):
    digests = g.get("pairing_digests") if has_request_context() else None
    return name in config["apiUsers"] or (digests is not None
                                          and hue_identity.is_revoked(digests, name))


# A new pairing never gets the name (the key) of a removed one.
restful.uuid = hue_identity.PairingNames(uuid, pairing_name_taken)


@app.before_request
def check_pairing():
    """Hold pairings and removals apart, and pair only while the record is readable."""
    if request.method != "POST" or request.path not in ("/api", "/api/"):
        return None
    # The bounded body is read before the lock: a client that sends it slowly, or
    # sends too much, never holds the lock.
    # One byte over the limit: a stream without a length stops at the bound without an
    # error, so only a longer read shows that more was sent.
    request.max_content_length = PAIRING_BODY_LIMIT + 1
    try:
        oversized = len(request.get_data(cache=True)) > PAIRING_BODY_LIMIT
    except RequestEntityTooLarge:
        oversized = True
    if oversized:
        g.body_refused = True
        response = jsonify([{"error": {"type": 2, "address": "/",
                                       "description": "body contains invalid json"}}])
        response.status_code = 413
        return response
    take_revocation_lock()
    digests = hue_identity.revoked(state)
    if digests is not None:
        g.pairing_digests = digests
        return None
    response = jsonify([{"error": {"type": 901, "address": "/",
                                   "description": "The pairing removal record can't be "
                                                  "read; pairing is off"}}])
    response.status_code = 503
    return response


@app.before_request
def record_revocation():
    """Record a pairing removal before diyHue acknowledges it (see hue_identity.revoke).

    diyHue answers a v1 whitelist delete before it saves; the record makes the removal
    hold after a stop before that save, and after a restore from the snapshot. When
    it cannot be written, the delete is refused and the key stays valid.
    """
    arguments = request.view_args or {}
    if not (request.method == "DELETE" and arguments.get("resource") == "config"
            and arguments.get("resourceid") == "whitelist"):
        return None
    # One pairing removal at a time, from the check to diyHue's answer, so a removal
    # recorded here is the one diyHue carries out (see settle_revocation).
    take_revocation_lock()
    users = config["apiUsers"]
    # Only a delete diyHue would carry out; any other gets diyHue's own answer. The
    # bridge's own user comes back at every start, so its removal is not recorded.
    if (arguments.get("param") not in users or arguments.get("param") == api_key
            or (arguments.get("username") not in users and request.remote_addr != "127.0.0.1")):
        return None
    user = users[arguments["param"]]
    recorded = hue_identity.revoke(state, user)
    if recorded:
        g.revoked_user = user
        return None
    if recorded is None:
        request_restart()
    response = jsonify([{"error": {"type": 901, "address": "/config/whitelist",
                                   "description": "The pairing removal could not be "
                                                  "recorded; try again"}}])
    response.status_code = 503
    return response


# Registered before remember_power_state, so that the snapshot follows the wait.
@app.before_request
def hold_scene_power():
    if not scene_power_request():
        return None
    if not scene_power_lock.acquire(timeout=SCENE_POWER_WAIT):
        description = "Scenes are busy; try again"
        response = (jsonify([{"error": {"type": 901, "description": description}}])
                    if request.path.startswith("/api/")
                    else jsonify({"errors": [{"description": description}], "data": []}))
        response.status_code = 503
        return response
    g.scene_power_lock = scene_power_lock
    return None


app.teardown_request(release_revocation_lock)


@app.teardown_request
def release_scene_power(error=None):
    lock = g.pop("scene_power_lock", None)
    if lock is not None:
        lock.release()


@app.before_request
def remember_power_state():
    if power_requests is not None:
        g.power_request_before = power_requests.snapshot()


@app.before_request
def keep_scene_edit():
    """Store the light actions of an edited scene before diyHue handles the edit.

    diyHue drops them (see scene_edits). A refused edit ends here with 400, so
    diyHue neither renames nor recalls the scene; a recall in the same request
    then uses the edited states.
    """
    # hold_scene_power took the lock only for an authorized scene PUT on
    # diyHue's own routes, so no other recall or edit runs until this one ends.
    if "scene_power_lock" not in g:
        return None
    arguments = request.view_args or {}
    payload = request.get_json(silent=True)
    if (arguments.get("resource") != "scene" or not isinstance(arguments.get("resourceid"), str)
            or "actions" not in payload):
        return None
    rid = arguments["resourceid"]
    scene = next((item for item in list(config["scenes"].values())
                  if getattr(item, "id_v2", None) == rid), None)
    if scene is None:
        return None
    try:
        states = scene_edits.edited_states(scene, payload["actions"], config["lights"])
    except scene_edits.InvalidEdit as error:
        response = jsonify({"errors": [{"description": str(error)}], "data": []})
        response.status_code = 400
        return response
    g.scene_edited = scene_edits.replace(scene, states)
    return None


# The parity capture (see bridge/hue_parity.py): the client exchanges of one owner
# session, normalized, as material for new flows in tests/golden/hue. It is off
# unless core.json turns it on, and it never changes or fails a client's answer.
hue_capture = None
capture_normalizer = None
capture_seeding = False


# Registered before settle_revocation, so it runs after it (Flask runs after-request
# hooks in reverse): the revocation lock is free again before the request is logged.
@app.after_request
def record_request(response):
    if request.method == "GET" and request.path.rstrip("/") == "/clip/v2/resource":
        payload = response.get_json(silent=True)
        if response.status_code == 200 and isinstance(payload, dict):
            response.set_data(json.dumps(canonical_collection(payload)))
    if request.path.startswith("/probe/") or capture_seeding:
        return response
    parts = request.path.split("/")
    if len(parts) > 2 and parts[1] == "api" and parts[2] not in ("", "config"):
        parts[2] = "<key>"
        # A pairing removal names the removed user, which is a key as well.
        if parts[3:5] == ["config", "whitelist"] and len(parts) > 5 and parts[5]:
            parts[5] = "<key>"
    # A body refused as too large is not read again.
    payload = None if g.get("body_refused") else request.get_json(silent=True)
    # A refused write never reached diyHue: no power or feedback bookkeeping.
    refused = g.get("hue_refused", False)
    if getattr(g, "scene_edited", False) and response.status_code == 200:
        configManager.bridgeConfig.save_config(backup=False, resource="scenes")
    if power_requests is not None and not refused:
        try:
            power_requests.after_request(request.method, request.path, response.status_code,
                                         payload, response.get_json(silent=True),
                                         previous=getattr(g, "power_request_before", None))
        except HuePowerUnavailable:
            error = {"description": "Power request was not confirmed"}
            response = (jsonify([{"error": {"type": 901, **error}}])
                        if request.path.startswith("/api/")
                        else jsonify({"errors": [error], "data": []}))
            response.status_code = 503
    if power_feedback is not None and not refused:
        power_feedback.after_request(request.method, request.path, response.status_code, payload)
    event = {
        "time": time.time(),
        "method": request.method,
        "path": "/".join(parts),
        "status": response.status_code,
        "fields": sorted(payload) if isinstance(payload, dict) else [],
        "user_agent": request.headers.get("User-Agent", ""),
    }
    if g.get("hue_unsupported", False):
        event["unsupported"] = True
    if refused:
        event["refused"] = True
    with (state / "requests.jsonl").open("a") as stream:
        stream.write(json.dumps(event) + "\n")
    if hue_capture is not None:
        capture_exchange(response, payload)
    return response


@app.after_request
def settle_revocation(response):
    """Withdraw a recorded removal that diyHue did not carry out, then free the lock."""
    user = g.pop("revoked_user", None)
    if user is not None:
        answer = response.get_json(silent=True)
        if not (isinstance(answer, list) and any(
                isinstance(item, dict) and "success" in item for item in answer)):
            withdrawn = hue_identity.unrevoke(state, user)
            if withdrawn is None:
                request_restart()
            elif not withdrawn:
                print("Hue identity: a removal diyHue refused stays recorded",
                      file=sys.stderr)
    release_revocation_lock()
    return response


def placement_answer(description, status):
    response = jsonify({"errors": [{"description": description}], "data": []})
    response.status_code = status
    return response


@app.before_request
def check_desk_placement():
    """Check the light placement of a desk area update before diyHue takes it."""
    arguments = request.view_args or {}
    if (request.method != "PUT" or not desk_services
            or arguments.get("resource") != "entertainment_configuration"
            or arguments.get("resourceid") != AREA_ID):
        return None
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or "locations" not in payload:
        return None
    # A caller diyHue refuses gets its refusal, whichever lights the update names.
    if "user" not in v2restapi.authorizeV2(request.headers):
        return None
    try:
        g.desk_placement = hue_placement.validate(payload["locations"], desk_services)
    except hue_placement.InvalidPlacement as error:
        return placement_answer(str(error), 400)
    return None


def desk_moves(placement, seen):
    """``(changes, known)``: ``changes`` is ``{room: {row id: positionCm}}`` for each
    light the Hue app moved: changed against ``seen``, what the app knows, else against
    what the bridge shows now (see hue_placement.moved). The move applies to the row's
    current place. ``known`` is ``{light: (baseline, remainder)}``, what the app knows
    next: where it puts the light (see hue_placement.baseline), which its next update is
    measured from, and the part of its moves the grid step left, which the next update
    adds to its own. ``seen`` adds the generation of the light's room layout the
    remainder was left in (see desk_generation), or None without a remainder: the
    remainder, under half a grid step, ends when anyone else has saved that layout
    since, which includes a light moved away and back. A light without a row, or on
    the monitor strip, has no remainder."""
    changes, known = {}, {}
    for slot, positions in placement.items():
        found = desk_row(slot)
        if found is None:
            known[slot] = (hue_placement.baseline(positions), {})
            continue
        before, remainder, generation = seen.get(slot) or (
            hue_placement.baseline(desk_place(slot, found)), {}, None)
        if remainder and generation != desk_generation(slot):
            remainder = {}
        position, remainder, baseline = hue_placement.moved(
            found[0], found[1], before, positions, remainder)
        known[slot] = (baseline, remainder)
        if position is not None:
            room = layout_store.room_of(desk_rows[slot])
            changes.setdefault(room, {})[desk_rows[slot]] = position
    # When this update saves a room, a light it leaves out keeps its pending remainder
    # if no one else has saved that room since: the save would otherwise end it.
    if changes:
        for slot, (baseline, remainder, generation) in seen.items():
            if slot not in known and remainder and generation == desk_generation(slot):
                known[slot] = (baseline, remainder)
    return changes, known


def move_desk_rows(changes):
    """Save the rooms of ``desk_moves``; the caller holds the rooms edit lock."""
    for room, rows in changes.items():
        layout = layout_store.store(room).snapshot()
        for row in layout["devices"]:
            if row["id"] in rows:
                row["positionCm"] = rows[row["id"]]
        layout_store.save(room, layout)


@app.after_request
def keep_desk_read(response):
    """What the app reads is what it knows: kept only when the answer holds the desk
    area (a lookup of another area is answered from the listing, which serializes it
    without sending it). Registered before ``find_listed_resource``, so it sees the
    final answer. An update the app's key has had accepted since the area was serialized
    has made the positions in the answer stale: they are replaced by the current ones,
    which are what is kept, so the app echoes what the bridge holds. Such a read does
    not end the retry tracking of that update (see desk_last): a read with no update
    in between does."""
    read = g.pop("desk_read", None)
    if read is None or response.status_code != 200 or response.is_streamed:
        return response
    answer = response.get_json(silent=True)
    data = answer.get("data") if isinstance(answer, dict) else None
    areas = [item for item in data if isinstance(item, dict) and item.get("id") == read[2]
             ] if isinstance(data, list) else []
    if not areas:
        return response
    reader, places, _, updates = read
    with desk_placement_lock:
        if desk_updates.get(reader, 0) != updates:
            places, _ = desk_snapshot(reader)
            for item in areas:
                item["locations"] = {"service_locations": desk_locations(places)}
            response.set_data(json.dumps(answer))
        else:
            desk_last.pop(reader, None)
        desk_seen[reader] = {slot: (hue_placement.baseline(place), {}, None)
                             for slot, place in places.items()}
    return response


@app.after_request
def keep_desk_placement(response):
    """Keep the placement diyHue accepted (it drops the positions of an update)."""
    placement = g.pop("desk_placement", None)
    if not placement or response.status_code != 200:
        return response
    reader = request.headers.get("hue-application-key")
    try:
        # The edit lock opens a file of the state folder, which may not be writable.
        with desk_placement_lock, layout_store.editing:
            return apply_desk_placement(placement, reader, response)
    except OSError:
        return placement_answer("The light placement could not be saved; try again", 503)


def apply_desk_placement(placement, reader, response):
    """Save a placement the app sent; the caller holds both locks."""
    rooms_before = None
    try:
        # The same update again is a retry: it moves nothing and changes what the app
        # knows of no light.
        retry = desk_last.get(reader) == placement
        changes, known = ({}, {}) if retry else desk_moves(placement, desk_seen.get(reader, {}))
        if changes:
            # First, so a refusal here restores nothing: a restore rewrites the layouts
            # without the role names that the name store could not take.
            layout_store.ensure_names()
            rooms_before = layout_store.state()
            move_desk_rows(changes)
        hue_placement.save(state, {**desk_placement, **placement})
    except (OSError, ValueError):
        # All or nothing: the rooms saved before the failure go back.
        if rooms_before is not None:
            try:
                layout_store.restore(rooms_before)
            except (OSError, ValueError) as error:
                print(f"Hue placement: the rooms could not be put back: {error}",
                      file=sys.stderr)
        return placement_answer("The light placement could not be saved; try again", 503)
    desk_placement.update(placement)
    desk_updates[reader] = desk_updates.get(reader, 0) + 1
    desk_last[reader] = placement
    # A remainder carries the generation after this update's own save: a later one is
    # someone else's.
    desk_seen[reader] = {**desk_seen.get(reader, {}),
                         **{slot: (*entry, desk_generation(slot) if entry[1] else None)
                            for slot, entry in known.items()}}
    area = config["groups"].get("90")
    for slot in placement:
        area.locations[config["lights"][slot]] = desk_place(slot)
    return response


RESOURCE_RULE = "/clip/v2/resource/<string:resource>"
SINGLE_RESOURCE_RULE = "/clip/v2/resource/<string:resource>/<string:resourceid>"


# Registered after settle_revocation, so the log and the capture see the answer sent.
@app.after_request
def find_listed_resource(response):
    """Answer a resource the bridge lists by its id, as a real bridge does.

    diyHue finds only lights, groups, scenes and sensors by id: the bridge's own
    device, its services, its home and the other built-in resources answer an empty
    list (the bridge home a 500), although the listing has them. An unauthorized
    request keeps diyHue's answer."""
    if (request.method != "GET" or request.url_rule is None
            or request.url_rule.rule != SINGLE_RESOURCE_RULE
            or response.status_code not in (200, 500)):
        return response
    answer = response.get_json(silent=True)
    if response.status_code == 200 and not (isinstance(answer, dict) and answer.get("data") == []):
        return response
    arguments = request.view_args or {}
    endpoint = next((rule.endpoint for rule in app.url_map.iter_rules()
                     if rule.rule == RESOURCE_RULE and "GET" in rule.methods), None)
    listed = app.make_response(app.view_functions[endpoint](resource=arguments["resource"]))
    found = [item for item in ((listed.get_json(silent=True) or {}).get("data") or [])
             if isinstance(item, dict) and item.get("id") == arguments["resourceid"]]
    if listed.status_code != 200 or len(found) != 1:
        return response
    response.status_code = 200
    response.set_data(json.dumps({"errors": [], "data": found}))
    response.mimetype = "application/json"
    return response


# Registered last, so it runs first: the log and the capture see the answer sent.
@app.after_request
def answer_wifi_connectivity(response):
    """Answer wifi_connectivity as a Hue Bridge v2 (BSB002) does: it has no Wi-Fi, and
    the service is unavailable (503). diyHue's 'Not Found' without a data list makes
    the Hue app fail to fetch the bridge's network settings. An unauthorized request
    keeps diyHue's answer."""
    if (request.method != "GET" or request.path.rstrip("/") != "/clip/v2/resource/wifi_connectivity"
            or response.status_code != 200):
        return response
    response.status_code = 503
    response.set_data(json.dumps({"errors": [{"description": "Service Unavailable"}]}))
    response.mimetype = "application/json"
    return response


def capture_secrets():
    values = {token, api_key}
    for name, user in list(configManager.bridgeConfig.yaml_config["apiUsers"].items()):
        values |= {name, user.client_key}
    values.discard(None)
    return values


def capture_clients():
    """The paired clients' names ("Hue#<owner's phone>"): recorded as ``<client>``."""
    return [user.name for user in list(configManager.bridgeConfig.yaml_config["apiUsers"].values())]


def capture_exchange(response, payload):
    global capture_normalizer, hue_capture
    capture, normalizer = hue_capture, capture_normalizer
    if capture is None or normalizer is None or capture.full:
        # Once the writer stops, release the capture: no more work on any request.
        hue_capture = capture_normalizer = None
        return
    try:
        sent = {"method": request.method, "path": request.path}
        headers = {name: request.headers[name] for name in hue_parity.CAPTURE_HEADERS
                   if name in request.headers}
        if headers:
            sent["headers"] = headers
        secrets = capture_secrets()
        # A key this bridge does not know (stale, foreign, mistyped) is masked in
        # this exchange only, so rejected requests leave no state behind.
        masked = hue_parity.mask_credentials(sent, known=secrets)
        # A stream (the event stream) is recorded without its body: reading it here
        # would hold the client's connection.
        answer = None if response.is_streamed else response.get_data()
        # The request's size comes from its headers: the body is never read for it.
        # A chunked body has no trustworthy length short of reading it: not recorded,
        # whatever Content-Length says.
        if "chunked" in request.headers.get("Transfer-Encoding", "").lower():
            return
        size = request.content_length or 0
        if masked is None or size + len(answer or b"") > hue_parity.EXCHANGE_LIMIT:
            return
        sent, echoes = masked
        received = {"status": response.status_code, "mimetype": response.mimetype}
        if answer is not None:
            text = answer.decode("utf-8", "replace")
            try:
                received["body"] = json.loads(text)
            except ValueError:
                received["body"] = text
        normalizer.add_secrets(secrets)
        normalizer.add_private(capture_clients())
        # Echoes of a rejected key are masked in the bodies, never in the route (its
        # key segment and header are masked above).
        recorded = normalizer.normalize(sent)
        if payload is not None:
            recorded["body"] = normalizer.normalize(payload, local=echoes)
        capture.record({"kind": "exchange", "time": time.time(), "request": recorded,
                        "response": normalizer.normalize(received, local=echoes)})
    except OverflowError:
        # A session that names too many ids ends its capture; requests go on.
        capture.stop("too many ids")
        print("Hue capture: stopped: too many ids", file=sys.stderr)
    except Exception as error:
        print(f"Hue capture: exchange not recorded: {type(error).__name__}", file=sys.stderr)


def start_capture():
    """Name this bridge's resources by role and record them as the session's seed."""
    global capture_normalizer, capture_seeding, hue_capture
    capture_seeding = True
    try:
        listing = app.test_client().get(
            "/clip/v2/resource", headers={"hue-application-key": api_key}).get_json()["data"]
    finally:
        capture_seeding = False
    capture_normalizer = hue_parity.Normalizer(hue_parity.roles(listing),
                                               bridge_id=settings["bridgeid"],
                                               secrets=capture_secrets())
    capture_normalizer.add_private(capture_clients())
    hue_capture = hue_parity.Capture(state / "hue-capture.jsonl")
    seed = [item for item in listing if item["type"] in hue_parity.STATE_TYPES]
    hue_capture.record({"kind": "seed", "time": time.time(),
                        "state": capture_normalizer.normalize(seed)})



@app.post("/probe/link")
def link_probe():
    if not hmac.compare_digest(request.headers.get("X-Probe-Token", ""), token):
        abort(403)
    settings["linkbutton"]["lastlinkbuttonpushed"] = time.time()
    return jsonify({"pairing_window_seconds": 30})


@app.get("/probe/status")
def probe_status():
    return jsonify(
        {
            "name": settings["name"],
            "bridgeid": settings["bridgeid"],
            "simulation_only": live_output is None,
            "live_output_hold": (state / "live-output-hold").exists(),
            "live_output": live_output.snapshot() if live_output else {"enabled": False},
            "power_feedback": power_feedback.snapshot() if power_feedback else {"enabled": False},
            "scene_play": scene_play_intent.snapshot(),
            "entertainment": entertainment_receiver.snapshot(),
            "clients": [
                getattr(client, "name", "unknown") for client in config["apiUsers"].values()
            ],
            "lights": [
                {
                    "id": lamp.id_v2,
                    "name": lamp.name,
                    "protocol": lamp.protocol,
                    "state": lamp.state,
                    "dynamics": lamp.dynamics,
                }
                for lamp in config["lights"].values()
            ],
            "scenes": [
                {"name": getattr(scene, "name", "unknown"), "speed": getattr(scene, "speed", None)}
                for scene in config["scenes"].values()
            ],
        }
    )


def receiver_shutdown_main(upstream_main, receiver):
    """Chain receiver cleanup before the vendor's signal handler and hard exit.

    Give only this main invocation a signal facade. Other modules retain the
    original signal module, registration function and os._exit behavior.
    """
    signals = upstream_main.__globals__["signal"]

    class ReceiverSignals:
        def __getattr__(self, name):
            return getattr(signals, name)

        def signal(self, signum, handler):
            if signum in (signals.SIGTERM, signals.SIGINT) and callable(handler):
                vendor_handler = handler

                def shutdown(signum, frame):
                    try:
                        receiver.shutdown()
                    finally:
                        # Preserve vendor config saves and exit even on timeout.
                        # The receiver retains its guard if workers cannot stop.
                        vendor_handler(signum, frame)

                handler = shutdown
            return signals.signal(signum, handler)

    namespace = dict(upstream_main.__globals__, signal=ReceiverSignals())
    return FunctionType(upstream_main.__code__, namespace, upstream_main.__name__,
                        upstream_main.__defaults__, upstream_main.__closure__)


main = receiver_shutdown_main(main, entertainment_receiver)
# After every route exists: Flask refuses new routes once it has answered a request.
if os.environ.get("PROBE_HUE_CAPTURE") == "true":
    try:
        start_capture()
    except Exception as error:
        # A diagnostics setting never keeps the bridge from serving its clients.
        hue_capture = None
        print(f"Hue capture: not started: {type(error).__name__}", file=sys.stderr)
os.environ["TZ"] = timezone
time.tzset()
try:
    main()
finally:
    entertainment_receiver.shutdown()
