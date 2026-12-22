"""Local HomeKit power authority: the adapter is the only writer to the Govee lights.

It replaces the remote owner heartbeat when the Homebridge plugin owns the
accessories. HomeKit sends intent; this module executes power itself and keeps
the color permission closed until native On is confirmed. It exposes the same
gate interface as ``PowerOwner`` (``allowed``, ``revision``, ``wrap``,
``snapshot``) so every color writer stays unchanged.
"""

import colorsys
import copy
import hashlib
import hmac
import json
import math
import os
import re
import threading
import time
from collections import deque
from contextlib import nullcontext
from pathlib import Path

import govee_sections as sections
from govee_models import (
    HOMEKIT_MIRED,
    WHITE_LIMITS,
    clamp_kelvin,
    mired_range,
    sectioned,
    white_range,
)
from lamp_names import GOVEE_LIMIT, clean_name
from power_history import PowerHistory, timestamp
from power_owner import GRANT_SECONDS, MAX_MESSAGE_AGE, switch_power
from power_requests import PowerRequestUnavailable

import lights_can_communicate_v2 as lan
from lights_can_communicate_v2_core.light_registry import LEGACY_SIDES

STATE_VERSION = 2
# Version of the signed /homekit API: lamps keyed by their Govee device ID.
HOMEKIT_API = 4
CONFIRM_SECONDS = 3.0
RESEND_SECONDS = 1.0
SETTLE_SECONDS = 3.0
ADOPT_SECONDS = 2.0
_FIELDS = {"on", "brightness", "hue", "saturation", "color_temperature"}
_LOOK = _FIELDS - {"on"}


def _number(value, low, high):
    return (type(value) in (int, float) and math.isfinite(value) and low <= value <= high)


def _empty():
    return {"on": None, "brightness": None, "hue": None, "saturation": None, "kelvin": None}


def _zone_mired(kelvin):
    """The mired that Home shows for the white of a zone."""
    low, high = mired_range(sections.KELVIN)
    return max(low, min(high, round(1e6 / kelvin)))


class HomeKitPower:
    def __init__(self, targets, state_file, sender, observe, idle=lambda light: True,
                 clock=time.monotonic, sleep=time.sleep, names=dict, wall_clock=time.time,
                 release=lambda light: None, core_version=None):
        self.by_device = {lan.device_key(device): device["light"] for device in targets}
        self.devices = {device["light"]: device for device in targets}
        if len(self.by_device) != len(targets) or len(self.devices) != len(targets):
            raise ValueError("HomeKit power requires distinct Govee lights")
        self.lights = tuple(self.devices)
        # The white range of each lamp's model: Home's color temperature is moved
        # into it, and the HomeKit accessory advertises it in mired.
        self.white = {light: white_range(device) for light, device in self.devices.items()}
        # Lamps made of sections (govee_sections): HomeKit shows and sets each zone.
        self.sections = {light for light, device in self.devices.items() if sectioned(device)}
        # Spaces the datagrams to a sectioned lamp; the render loop shares it.
        self.pacer = sections.Pacer()
        # Sectioned lamps switched off by their last lit zone: the lamp keeps that
        # section lit for its next power-on, while Home showed it off.
        self.zone_off = set()
        # Zones whose changed look has not reached the lamp (it was off, held or
        # owned by Sync, or the zone unlit): the next On that shows the zone sends
        # it. An On otherwise sends no stored look.
        self.unsent = {light: set() for light in self.sections}
        self.state_file = state_file
        self.sender, self.observe, self.idle = sender, observe, idle
        # Ends a Hue scene on a lamp so that an explicit Home brightness or
        # color takes over; it leaves Sync output alone.
        self.release = release
        self.clock, self.sleep = clock, sleep
        # Owner names of the lamps from Light Studio: {light id: name}, possibly empty.
        self.names = names
        self.core_version = core_version
        self.lock = threading.RLock()
        self.transitions = {light: threading.Lock() for light in self.lights}
        self.migrated = False
        # The sections the lamp itself has lit, as last switched by a delivered
        # frame: it keeps them while it is off.
        self.wired = {}
        # Sectioned lamps that came on without the section frames they needed.
        self.unrestored = set()
        self.intent = self._load()
        if self.migrated:
            # Rewrite the converted state once; the old keys are never read again.
            try:
                self._save()
            except OSError:
                pass
        self.confirmed = {light: False for light in self.lights}
        # A power command that native state has not confirmed (yet).
        self.unconfirmed = {light: False for light in self.lights}
        self.revisions = {light: 0 for light in self.lights}
        self.last_command = {light: float("-inf") for light in self.lights}
        self.disagree_since = {light: None for light in self.lights}
        # Sync holds (sync_off.py): lamps switched off for a Sync session. A hold
        # is not HomeKit intent, is never adopted by tick() and closes the gate.
        self.holds = set()
        self.history = PowerHistory(clock, wall_clock)
        # The latest Home intents of the sectioned lamps, for diagnostics: the lamp
        # reports neither its sections nor an app scene.
        self.wall_clock = wall_clock
        self.zone_intents = deque(maxlen=32)

    def _changed(self, light, cause):
        """Advance the gate revision and record it; the caller holds the lock."""
        self.revisions[light] += 1
        self.history.record(light, cause, self.intent[light]["on"], self.allowed(light),
                            light in self.holds)

    # Persistence ----------------------------------------------------------

    def _load(self):
        result = {light: _empty() for light in self.lights}
        for light in self.sections:
            result[light]["zones"] = sections.default_zones()
        try:
            with open(self.state_file, "rb") as stream:
                data = json.loads(stream.read(65536))
            if data.get("version") == STATE_VERSION:
                saved_lights = data["lights"]
            elif data.get("version") == 1:
                # Version 1 keyed the two lamps by side; convert it once.
                saved_lights = {light: data["roles"][side]
                                for light, side in LEGACY_SIDES.items() if side in data["roles"]}
                self.migrated = True
            else:
                saved_lights = {}
            for light in self.lights:
                saved = saved_lights.get(light, {})
                if type(saved.get("on")) is bool:
                    result[light]["on"] = saved["on"]
                for key, low, high in (("brightness", 1, 100), ("hue", 0, 360),
                                       ("saturation", 0, 100), ("kelvin", *WHITE_LIMITS)):
                    if _number(saved.get(key), low, high):
                        result[light][key] = saved[key]
                if result[light]["kelvin"] is not None:
                    # A value saved before the lamp's range was known.
                    result[light]["kelvin"] = clamp_kelvin(result[light]["kelvin"],
                                                           self.white[light])
                if light in self.sections:
                    result[light]["zones"] = sections.load_zones(saved.get("zones"))
                    self._load_lamp(light, saved.get("lamp"))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # Unknown intent is adopted from the next fresh native reading.
            self.migrated = False
        for light in self.sections:
            self.wired.setdefault(light, set(sections.lit(result[light]["zones"])))
        return result

    def _load_lamp(self, light, saved):
        """What the lamp kept and what it has not taken yet; a restart must not lose it."""
        saved = saved if isinstance(saved, dict) else {}
        if saved.get("zone_off") is True:
            self.zone_off.add(light)
        for key, known in (("unsent", self.unsent), ("wired", self.wired)):
            names = saved.get(key)
            if isinstance(names, list) and all(name in sections.ZONES for name in names):
                known[light] = set(names)

    def _save(self):
        lights = {light: intent if light not in self.sections else {**intent, "lamp": {
            "zone_off": light in self.zone_off, "unsent": sorted(self.unsent[light]),
            "wired": sorted(self.wired[light])}} for light, intent in self.intent.items()}
        data = (json.dumps({"version": STATE_VERSION, "lights": lights},
                           sort_keys=True) + "\n").encode()
        temporary = f"{self.state_file}.{os.getpid()}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
            os.replace(temporary, self.state_file)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    # PowerOwner-compatible gate -------------------------------------------

    def revision(self, light):
        with self.lock:
            return self.revisions.get(light, 0)

    def allowed(self, light):
        with self.lock:
            return (self.intent.get(light, {}).get("on") is True and light not in self.holds
                    and self.confirmed.get(light, False))

    def settled(self, light, on):
        """Whether Home already wants, and the lamp already has, this power state."""
        observed = self.observe().get(light, {})
        with self.lock:
            return (self.intent[light]["on"] is on and not self.unconfirmed[light]
                    and (self.confirmed[light] or not on) and observed.get("on") is on
                    # On, but without its look or with other sections lit than wanted.
                    and not (on and light in self.sections and (
                        light in self.unrestored or self.wired[light]
                        != set(sections.lit(self.intent[light]["zones"])))))

    def wrap(self, sender):
        def send(device, command, data):
            # Closing the gate takes this lock, so it waits for an in-flight send.
            with self.lock:
                if not self.allowed(self.by_device.get(lan.device_key(device))):
                    return False
                return sender(device, command, data)

        return send

    def snapshot(self):
        with self.lock:
            return {
                "enforced": True,
                "authority": "homekit",
                "events": self.history.snapshot(),
                "zone_intents": copy.deepcopy(list(self.zone_intents)),
                "lights": {
                    light: {"requested_on": self.intent[light]["on"] is True,
                           "color_allowed": self.allowed(light),
                           "revision": self.revisions[light],
                           "sync_hold": light in self.holds,
                           # A local authority never expires; unknown intent is not published.
                           "grant_remaining": GRANT_SECONDS
                           if self.intent[light]["on"] is not None else 0}
                    for light in self.lights
                },
            }

    # HomeKit state and intent ---------------------------------------------

    def state(self):
        observed = self.observe()
        names = self.names()
        with self.lock:
            lights = {}
            for light in self.lights:
                intent = self.intent[light]
                native = observed.get(light, {}).get("on")
                kelvin = intent["kelvin"]
                low, high = mired_range(self.white[light])
                # HomeKit shows the verified lamp, not an unconfirmed request.
                shown = native if self.unconfirmed[light] and native is not None else intent["on"]
                lights[light] = {
                    "on": shown,
                    "requested_on": intent["on"],
                    "confirmed": self.confirmed[light],
                    "native_on": native,
                    "reachable": native is not None,
                    "brightness": intent["brightness"],
                    "hue": intent["hue"],
                    "saturation": intent["saturation"],
                    # Inside the advertised range, so Home reads back what it may write.
                    "color_temperature": max(low, min(high, round(1e6 / kelvin)))
                    if kelvin else None,
                }
                if light in self.sections:
                    lights[light]["zones"] = self._zone_state(intent["zones"], shown)
                if light in names:
                    # Only an owner name is reported; without one HomeKit keeps its own.
                    lights[light]["name"] = names[light]
            return {"version": 1, "lights": lights}

    @staticmethod
    def _zone_state(zones, shown):
        """Each zone as HomeKit shows it: a zone is on only while the lamp is."""
        result = {}
        for name in sections.ZONES:
            zone = zones[name]
            kelvin = zone["kelvin"]
            result[name] = {
                "on": zone["on"] and shown is True,
                "brightness": zone["brightness"],
                "color_temperature": _zone_mired(kelvin) if kelvin else None,
            }
            if name in sections.COLOUR_ZONES:
                result[name].update(hue=zone["hue"], saturation=zone["saturation"])
        return result

    def lit_colour_zones(self, light):
        """The lit top and ring of a sectioned lamp, else None."""
        with self.lock:
            if light not in self.sections:
                return None
            zones = self.intent[light]["zones"]
            return tuple(name for name in sections.COLOUR_ZONES if zones[name]["on"])

    def wire_state(self):
        """The ``/homekit`` document: every Govee lamp keyed by its device ID.

        Each lamp carries its model and a ``label`` for a new HomeKit accessory:
        the lamp's name in the core name store, else the discovery naming (model
        and the last four digits of the device ID). ``name`` stays the stored name
        only, since the plugin renames an existing accessory to it.
        ``color_temperature_range`` is the model's white range in mired
        (``[min, max]``), which the accessory advertises.
        """
        lights = self.state()["lights"]
        wire = {}
        for light, value in lights.items():
            key = lan.device_key(self.devices[light])
            model = self.devices[light].get("model")
            model = model if isinstance(model, str) and model else None
            suffix = key.replace(":", "")[-4:]
            wire[key] = {**value, "model": model,
                         "label": value.get("name") or f"{model or 'Govee'} {suffix}",
                         "color_temperature_range": list(mired_range(self.white[light]))}
        return {"version": HOMEKIT_API, "core": self.core_version, "lights": wire}

    def wire_name(self, payload):
        """``(light, name)`` of a ``/homekit`` rename ``{"device": ..., "name": ...}``."""
        if (type(payload) is not dict or set(payload) != {"device", "name"}
                or type(payload["device"]) is not str):
            raise ValueError("Invalid HomeKit name")
        try:
            light = self.by_device.get(lan.device_key(payload))
        except ValueError:
            light = None
        if light is None:
            raise ValueError("Unknown HomeKit lamp")
        name = clean_name(payload["name"], GOVEE_LIMIT)
        if name is None:
            raise ValueError("Invalid HomeKit name")
        return light, name

    def wire_intent(self, payload):
        """Light-keyed intent from a ``/homekit`` intent that names the Govee ``device``."""
        # The wire names a lamp only by its device ID; a light id is refused.
        if (type(payload) is not dict or type(payload.get("device")) is not str
                or "light" in payload):
            raise ValueError("Invalid HomeKit intent")
        try:
            light = self.by_device.get(lan.device_key(payload))
        except ValueError:
            light = None
        if light is None:
            raise ValueError("Unknown HomeKit lamp")
        result = {key: value for key, value in payload.items() if key != "device"}
        result["light"] = light
        return result

    def _valid(self, payload):
        if (type(payload) is not dict or payload.get("light") not in self.devices
                or not set(payload) - {"light"}
                or set(payload) - _FIELDS - {"light", "zone", "zones"}
                or ("on" in payload and type(payload["on"]) is not bool)
                or ("brightness" in payload and (type(payload["brightness"]) is not int
                                                 or not 0 <= payload["brightness"] <= 100))
                or ("hue" in payload and not _number(payload["hue"], 0, 360))
                or ("saturation" in payload and not _number(payload["saturation"], 0, 100))
                or ("color_temperature" in payload
                    and (type(payload["color_temperature"]) is not int
                         or not HOMEKIT_MIRED[0] <= payload["color_temperature"]
                         <= HOMEKIT_MIRED[1]))):
            return False
        light = payload["light"]
        if "zones" in payload:
            zones = payload["zones"]
            return (light in self.sections and set(payload) == {"light", "zones"}
                    and type(zones) is dict and bool(zones)
                    and not set(zones) - set(sections.ZONES)
                    and all(type(on) is bool for on in zones.values()))
        if "zone" in payload:
            zone = payload["zone"]
            return (light in self.sections and type(zone) is str and zone in sections.ZONES
                    and bool(set(payload) - {"light", "zone"})
                    # The lower light is white only.
                    and (zone in sections.COLOUR_ZONES
                         or not set(payload) & {"hue", "saturation"}))
        # A sectioned lamp changes its look per zone; the whole lamp only switches.
        return light not in self.sections or set(payload) == {"light", "on"}

    def set(self, payload):
        if not self._valid(payload):
            raise ValueError("Invalid HomeKit intent")
        light = payload["light"]
        if "zone" in payload or "zones" in payload:
            return self._set_zones(light, payload)
        with self.transitions[light]:
            if payload.get("brightness") == 0:
                # Like the Govee plugin: 0% is a coordinated Off, not a brightness.
                payload = {**payload, "on": False}
                del payload["brightness"]
            if "on" in payload:
                # An owner power change during Sync ends the Sync hold: it wins.
                self.owner_power(light)
            with self.lock:
                intent = self.intent[light]
                previous = dict(intent)
                if "brightness" in payload:
                    intent["brightness"] = payload["brightness"]
                if "hue" in payload or "saturation" in payload:
                    intent["hue"] = payload.get("hue", intent["hue"] or 0)
                    intent["saturation"] = payload.get("saturation", intent["saturation"] or 0)
                    intent["kelvin"] = None
                if "color_temperature" in payload:
                    # The lamp turns dark outside its model's range; Home then
                    # reads back the clamped value.
                    intent["kelvin"] = clamp_kelvin(1e6 / payload["color_temperature"],
                                                    self.white[light])
                    intent["hue"] = intent["saturation"] = None
                self._save()
            confirmed = True
            if "on" in payload:
                confirmed = self._power(light, payload["on"])
            if confirmed and set(payload) & {"brightness", "hue", "saturation",
                                             "color_temperature"}:
                # The last explicit setting wins, as in the Hue App: a Home
                # brightness or color ends the Hue scene on this lamp. Power
                # alone keeps the scene, so Home On resumes it.
                self.release(light)
            if (confirmed and light not in self.sections and self.allowed(light)
                    and self.idle(light)):
                failed = self._apply_static(light, payload)
                if failed:
                    # HomeKit must keep showing what the lamp actually has:
                    # restore only the values whose command was not delivered.
                    keys = {"brightness": ("brightness",),
                            "color": ("hue", "saturation", "kelvin")}
                    with self.lock:
                        for name in failed:
                            for key in keys[name]:
                                self.intent[light][key] = previous[key]
                        self._save()
                    confirmed = False
            return confirmed

    def _set_zones(self, light, payload):
        """Apply a Home intent for the zones of a sectioned lamp.

        ``zone`` names one zone with its On and look; ``zones`` is one On or Off for
        each zone that Home switched together. A section switch ends a Govee app
        scene, even for a section that is already lit, while the lamp's own power
        keeps it. So zones that go off together only power the lamp off, and a
        power-on switches the sections only when the lamp kept other ones lit.

        The zones follow the lamp's own rule (at most two lit, the one lit
        longest goes off), so Home shows what the lamp does. A request to light
        all three keeps the lit ones. A zone On powers an Off lamp, or one held
        off for Sync; after a last-zone Off it lights only the zones it names.
        Like any power-only On, it sends no stored look. The last lit zone Off
        powers the lamp off and keeps the zone lit in the state, as the lamp does
        for its next power-on. Another zone Off during a Sync hold changes only
        the state: the Sync release switches the sections in step. A new look
        reaches the lamp only while the zone is lit and, for the top and the
        ring, no scene or Sync owns the lamp; the lower light takes no Sync
        colour, so it applies at once. A changed look that could not be sent goes
        out with the next On that shows the zone.
        """
        zone = payload.get("zone")
        with self.lock:
            self.zone_intents.append({"timestamp": timestamp(self.wall_clock()), **payload})
        with self.transitions[light]:
            if payload.get("brightness") == 0:
                payload = {**payload, "on": False}
                del payload["brightness"]
            look = bool(set(payload) & _LOOK)
            changes = payload.get("zones", {zone: payload["on"]} if "on" in payload else {})
            ons = [name for name in sections.ZONES if changes.get(name) is True]
            with self.lock:
                held = light in self.holds
                # The last zone Off switched the lamp off; the lamp keeps those
                # sections lit, but Home shows them off.
                dark = self.intent[light]["on"] is False and light in self.zone_off
                kept = [] if dark else [name for name in sections.lit(self.intent[light]["zones"])
                                        if changes.get(name) is not False]
            last = bool(changes) and not ons and not kept
            if ons or (changes and (last or not held)):
                # An owner power change during Sync ends the Sync hold: it wins.
                self.owner_power(light)
            with self.lock:
                zones = self.intent[light]["zones"]
                previous = copy.deepcopy(zones)
                if look:
                    showing = zones[zone]["on"] and self.allowed(light)
                    self._store_look(zones[zone], zone, payload)
                    if not showing and zones[zone] == previous[zone]:
                        # An Apple Home automation repeats the look it recorded with
                        # its On. A look Home already has is no change, so it must not
                        # replace the mode the lamp kept, such as a Govee app scene.
                        look = False
                power = None
                if last:
                    # The lamp goes off and keeps its sections lit for its next
                    # power-on (the Govee app, its button); Home shows every zone
                    # off while the lamp is off.
                    power = False
                elif changes:
                    for name in sections.lit(zones):
                        if changes.get(name) is False or (dark and name not in ons):
                            sections.turn_off(zones, name)
                    if len(ons) > sections.MAX_LIT:
                        lit = sections.lit(zones)
                        ons = (lit + [name for name in ons if name not in lit])[:sections.MAX_LIT]
                    for name in ons:
                        if not zones[name]["on"]:
                            sections.turn_on(zones, name)
                    # A lamp held off for Sync is physically off, though the
                    # ended hold opened the gate: it needs power too.
                    if ons and (held or not self.allowed(light)):
                        power = True
                lit = sections.lit(zones)
                new_look = look and zone not in self.unsent[light]
                if look:
                    self.unsent[light].add(zone)
                self._save()
            confirmed = True
            if power is not None:
                confirmed = self._switch(light, power)
                if power is False:
                    with self.lock:
                        self.zone_off.add(light)
                        try:
                            self._save()
                        except OSError:
                            pass
            if confirmed and look and zone in lit and zone in sections.COLOUR_ZONES:
                # Only a new look on a lit top or ring ends the Hue scene: the
                # scene paints only those, and an unlit zone shows nothing yet.
                self.release(light)
            if not confirmed or power is False or not self.allowed(light):
                return confirmed
            wired = self.wired[light]
            if power is True:
                frames, shown = self._power_on_frames(light, zones)
            elif changes and set(lit) != wired:
                new = [name for name in lit if name not in wired]
                frames, shown = self._on_frames(
                    light, [*(sections.switch(name, False) for name in sections.ZONES
                              if name in wired and name not in lit),
                            *(sections.switch(name, True) for name in new)],
                    [*new, *([zone] if look and zone in lit and zone not in new else [])])
            elif zone in lit and look and (zone not in sections.COLOUR_ZONES or self.idle(light)):
                frames = [sections.switch(zone, True), *sections.look_frames(zones, zone)]
                shown = [zone]
            else:
                return True
            if self._deliver(light, frames, shown):
                return True
            # HomeKit must keep showing what the lamp actually has.
            with self.lock:
                self.intent[light]["zones"] = previous
                if new_look:
                    self.unsent[light].discard(zone)
                self._save()
            return False

    @staticmethod
    def _store_look(state, zone, payload):
        if "brightness" in payload:
            state["brightness"] = payload["brightness"]
        if "hue" in payload or "saturation" in payload:
            state["hue"] = payload.get("hue", state["hue"] or 0)
            state["saturation"] = payload.get("saturation", state["saturation"] or 0)
            state["kelvin"] = None
        if "color_temperature" in payload:
            # Home shows whole mired: the value it shows repeats the stored white.
            if state["kelvin"] is None or (_zone_mired(1e6 / payload["color_temperature"])
                                           != _zone_mired(state["kelvin"])):
                state["kelvin"] = clamp_kelvin(1e6 / payload["color_temperature"],
                                               sections.KELVIN)
            if zone in sections.COLOUR_ZONES:
                state["hue"] = state["saturation"] = None

    def _power_on_frames(self, light, zones):
        """``(frames, zones)`` that follow a power-on: none when the lamp needs none.

        The lamp comes back with the sections it had lit and its own mode; any
        section switch would end a Govee app scene.
        """
        lit = sections.lit(zones)
        frames, shown = self._on_frames(light, sections.section_switches(zones), lit)
        if not shown and set(lit) == self.wired[light]:
            return [], []
        return frames, shown

    def _deliver(self, light, frames, shown):
        """Send section frames and note what the lamp now has; True when delivered."""
        if frames and not self._send_frames(light, frames):
            return False
        with self.lock:
            wired = set(sections.lit(self.intent[light]["zones"]))
            changed = wired != self.wired[light] or not self.unsent[light].isdisjoint(shown)
            self.unsent[light].difference_update(shown)
            self.wired[light] = wired
            if changed:
                try:
                    self._save()
                except OSError:
                    pass
        return True

    def _on_frames(self, light, switches, lit):
        """``(frames, zones)``: the switches of an On, then each unsent look.

        Only a look Home changed and the lamp has not taken is sent, for the top
        and the ring only while no scene or Sync owns the lamp. ``zones`` names
        the zones whose look the frames carry.
        """
        idle = self.idle(light)
        with self.lock:
            zones = self.intent[light]["zones"]
            shown = [name for name in lit if name in self.unsent[light]
                     and (idle or name not in sections.COLOUR_ZONES)]
            return [*switches, *(frame for name in shown
                                 for frame in sections.look_frames(zones, name))], shown

    def _slot(self, light):
        """The send slot of a sectioned lamp; every other lamp is not paced.

        The caller must not hold the gate lock while it waits: the render loop checks
        the gate for every lamp and must not wait for this one.
        """
        if light in self.sections:
            return self.pacer.slot(light, self.clock, self.sleep)
        return nullcontext(True)

    def _send_frames(self, light, frames):
        """Send section frames as one ``ptReal``; True when they were delivered."""
        with self._slot(light), self.lock:
            try:
                return self.sender(self.devices[light], "ptReal",
                                   sections.command(frames)) is True
            except OSError:
                return False

    def _apply_static(self, light, payload):
        """Home color applies only while no scene or Sync owns the lamp.

        An explicit Home brightness or color has already ended a Hue scene
        (``release``); Sync output still keeps the lamp. A power-only On sends
        the stored brightness but never the stored color: the lamp resumes its
        own last mode, such as a Govee app scene, and Home's remembered color
        must not override it. Color is sent only when the intent carries hue,
        saturation or color_temperature.

        Returns the names ("brightness", "color") of commands that were not
        delivered to a verified route.
        """
        device, intent = self.devices[light], self.intent[light]
        commands = []
        if ("brightness" in payload or payload.get("on") is True) and intent["brightness"]:
            commands.append(("brightness", "brightness", {"value": intent["brightness"]}))
        if set(payload) & {"hue", "saturation", "color_temperature"}:
            if intent["kelvin"] is not None:
                commands.append(("color", "colorwc", {"color": {"r": 255, "g": 255, "b": 255},
                                                      "colorTemInKelvin": intent["kelvin"]}))
            elif intent["hue"] is not None:
                red, green, blue = (round(channel * 255) for channel in colorsys.hsv_to_rgb(
                    intent["hue"] / 360, intent["saturation"] / 100, 1))
                commands.append(("color", "colorwc", {"color": {"r": red, "g": green, "b": blue},
                                                      "colorTemInKelvin": 0}))
        failed = set()
        with self.lock:
            for name, command, data in commands:
                try:
                    if self.sender(device, command, data) is not True:
                        failed.add(name)
                except OSError:
                    failed.add(name)
        return failed

    def _power(self, light, on):
        confirmed = self._switch(light, on)
        if confirmed and on and light in self.sections:
            # Like any power-only On it sends no stored colour or brightness, and it
            # switches the sections only when the zones changed while the lamp was
            # off: the lamp keeps its own mode. With no zone lit the top, Home's
            # main light, comes back.
            with self.lock:
                zones = self.intent[light]["zones"]
                if not sections.lit(zones):
                    sections.turn_on(zones, "top")
                    try:
                        self._save()
                    except OSError:
                        pass
                if not self.allowed(light):
                    return confirmed
            frames, shown = self._power_on_frames(light, zones)
            # The lamp is on: without its section frames it would show other zones
            # than Home, so a failed send is tried again and then reported.
            restored = (self._deliver(light, frames, shown)
                        or self._deliver(light, frames, shown))
            if not restored:
                with self.lock:
                    self.unrestored.add(light)
            return restored
        return confirmed

    def _switch(self, light, on):
        device = self.devices[light]
        with self._slot(light), self.lock:
            # Holding the gate lock here waits out any in-flight color send.
            self.zone_off.discard(light)
            self.unrestored.discard(light)
            self.intent[light]["on"] = on
            self.confirmed[light] = False
            self.unconfirmed[light] = True
            self._changed(light, "intent")
            self.disagree_since[light] = None
            self._save()
            started = self.last_command[light] = self.clock()
            self.sender(device, "turn", {"value": 1 if on else 0})
        resent = False
        while self.clock() - started < CONFIRM_SECONDS:
            observed = self.observe().get(light, {})
            sample = observed.get("sample")
            if observed.get("on") is on and type(sample) in (int, float) and sample > started:
                with self.lock:
                    self.unconfirmed[light] = False
                    if on and self.intent[light]["on"] is True:
                        self.confirmed[light] = True
                        self._changed(light, "confirmed")
                return True
            if not resent and self.clock() - started >= RESEND_SECONDS:
                resent = True
                with self._slot(light), self.lock:
                    self.last_command[light] = self.clock()
                    self.sender(device, "turn", {"value": 1 if on else 0})
            self.sleep(0.05)
        return False

    # Sync hold ------------------------------------------------------------

    def _send_turn(self, light, on):
        with self._slot(light), self.lock:
            sent = self.last_command[light] = self.clock()
            self.sender(self.devices[light], "turn", {"value": 1 if on else 0})
            return sent

    def sync_hold(self, light, send=True):
        """Switch a lamp off for Sync without changing intent; True when it is held.

        A lamp that is already off is not held. Without ``send`` (crash recovery)
        the hold is placed without a command, so tick() cannot adopt the Off.
        """
        if light not in self.devices:
            raise ValueError("Unknown Sync hold light")
        with self.transitions[light]:
            native = self.observe().get(light, {}).get("on") if send else None
            with self.lock:
                if light in self.holds:
                    return True
                if send and (native if native is not None
                             else self.intent[light]["on"]) is not True:
                    return False
                self.holds.add(light)
                self._changed(light, "sync_hold")
                self.disagree_since[light] = None
            if send:
                switch_power(lambda on: self._send_turn(light, on), self.observe, light, False,
                             self.clock, self.sleep)
            return True

    def sync_held(self, light):
        with self.lock:
            return light in self.holds

    def sync_release(self, light):
        """Restore On after Sync unless the owner changed the lamp.

        Returns "restored", "superseded" (no hold left, or the owner wants Off) or
        "failed"; a failed restore keeps the hold, so the session can retry it.
        """
        with self.transitions[light]:
            with self.lock:
                if light not in self.holds:
                    return "superseded"
                self.holds.discard(light)
                self._changed(light, "sync_release")
                if self.intent[light]["on"] is False:
                    return "superseded"
            restored = False
            try:
                restored = self._power(light, True)
            finally:
                if not restored:
                    with self.lock:
                        self.holds.add(light)
                        self._changed(light, "sync_restore_failed")
            return "restored" if restored else "failed"

    def owner_power(self, light):
        """An explicit owner power request for this lamp ends its Sync hold."""
        with self.lock:
            if light in self.holds:
                self.holds.discard(light)
                self._changed(light, "owner_power")

    # Native observation ---------------------------------------------------

    def tick(self):
        """Adopt verified native changes made outside HomeKit, such as the Govee app."""
        observed = self.observe()
        now = self.clock()
        for light in self.lights:
            if not self.transitions[light].acquire(blocking=False):
                continue
            try:
                native = observed.get(light, {}).get("on")
                with self.lock:
                    intent = self.intent[light]["on"]
                    if light in self.holds:
                        # A Sync hold's Off is never adopted as owner intent.
                        self.disagree_since[light] = None
                    elif native is None:
                        self.disagree_since[light] = None
                    elif intent is None:
                        self._adopt(light, native)
                    elif native is intent and self.unconfirmed[light]:
                        # A late native reading confirms the earlier command.
                        self.unconfirmed[light] = False
                        if intent and not self.confirmed[light]:
                            self.confirmed[light] = True
                            self._changed(light, "confirmed")
                    elif intent and native and not self.confirmed[light]:
                        self.confirmed[light] = True
                        self._changed(light, "confirmed")
                    elif native is not intent and now - self.last_command[light] >= SETTLE_SECONDS:
                        if self.disagree_since[light] is None:
                            self.disagree_since[light] = now
                        elif now - self.disagree_since[light] >= ADOPT_SECONDS:
                            self._adopt(light, native)
                    else:
                        self.disagree_since[light] = None
            finally:
                self.transitions[light].release()

    def _adopt(self, light, native):
        if native:
            # Lit natively: the zones kept lit by a last-zone Off are shown again.
            self.zone_off.discard(light)
        self.intent[light]["on"] = native
        self.confirmed[light] = native
        self.unconfirmed[light] = False
        self._changed(light, "adopted")
        self.disagree_since[light] = None
        try:
            self._save()
        except OSError:
            pass


_ID = re.compile(r"[0-9a-f]{32}")
SIGNATURE_WINDOW = 2.0
NONCE_SECONDS = 10.0


def signature(token, method, path, timestamp, nonce, body):
    """HMAC-SHA256 request signature; the credential itself never travels."""
    message = "\n".join((method, path, timestamp, nonce, hashlib.sha256(body).hexdigest()))
    return hmac.new(token.encode(), message.encode(), hashlib.sha256).hexdigest()


def response_signature(token, nonce, status, body):
    """Binds a response to the signed request's nonce; distinct from requests."""
    message = "\n".join(("response", nonce, str(status), hashlib.sha256(body).hexdigest()))
    return hmac.new(token.encode(), message.encode(), hashlib.sha256).hexdigest()


_KEY = re.compile(r"[0-9a-f]{32,128}")


class PowerKey:
    """The power owner credential, read again when its file changes.

    Light Studio revokes the Homebridge pairing by writing a new key, so the
    adapter follows the file without a restart. A file that is not a valid
    key (or equals the adapter token) keeps the last valid key; at start it
    refuses to start.
    """

    def __init__(self, path, forbidden=None):
        self.path, self.forbidden = Path(path), forbidden
        self.lock = threading.Lock()
        self.stamp = None
        self.key = None
        self.value()
        if self.key is None:
            raise ValueError("Invalid power owner credential")

    def _valid(self, value):
        return bool(_KEY.fullmatch(value)) and not (
            self.forbidden is not None
            and hmac.compare_digest(value.encode(), self.forbidden.encode()))

    def value(self):
        with self.lock:
            try:
                info = self.path.stat()
                stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
                if stamp != self.stamp:
                    try:
                        value = self.path.read_text(encoding="ascii").strip()
                    except UnicodeDecodeError:
                        value = ""
                    self.stamp = stamp
                    if self._valid(value):
                        self.key = value
            except OSError:
                pass
            return self.key


def current_key(key):
    """The key string of a ``PowerKey`` or of a plain string."""
    return key.value() if isinstance(key, PowerKey) else key


class SignatureVerifier:
    """Accept each signed request once, within a short clock window."""

    def __init__(self, token, wall_clock=time.time):
        self.token, self.wall_clock = token, wall_clock
        self.lock = threading.Lock()
        self.seen = {}
        # Wall time of the last accepted request from the network: Light Studio shows the
        # external plugin as seen. Requests of the built-in plugin (loopback) do not count.
        self.last = None

    def verify(self, method, path, headers, body, local=False):
        """Return the key that signed the request, or None."""
        timestamp = headers.get("X-LCC-Timestamp", "")
        nonce = headers.get("X-LCC-Nonce", "")
        provided = headers.get("X-LCC-Signature", "")
        try:
            issued = float(timestamp)
        except ValueError:
            return None
        if (not re.fullmatch(r"\d{1,12}(\.\d{1,6})?", timestamp) or not _ID.fullmatch(nonce)
                or not re.fullmatch(r"[0-9a-f]{64}", provided)):
            return None
        now = self.wall_clock()
        key = current_key(self.token)
        expected = signature(key, method, path, timestamp, nonce, body)
        if not hmac.compare_digest(provided, expected) or abs(now - issued) > SIGNATURE_WINDOW:
            return None
        with self.lock:
            self.seen = {item: seen for item, seen in self.seen.items()
                         if now - seen <= NONCE_SECONDS}
            if nonce in self.seen or len(self.seen) >= 4096:
                return None
            self.seen[nonce] = now
            if not local:
                self.last = now
        return key


class HomeKitRequests:
    """Hue App power requests executed by the local authority."""

    def __init__(self, power, wall_clock=time.time):
        self.power, self.wall_clock = power, wall_clock

    def request(self, payload):
        if (type(payload) is not dict or set(payload) != {"id", "issued_at", "states"}
                or not isinstance(payload["id"], str) or not _ID.fullmatch(payload["id"])
                or not _number(payload["issued_at"], -math.inf, math.inf)
                or abs(self.wall_clock() - payload["issued_at"]) > MAX_MESSAGE_AGE
                or type(payload["states"]) is not dict or not payload["states"]
                or set(payload["states"]) - set(self.power.lights)
                or any(type(value) is not bool for value in payload["states"].values())):
            raise ValueError("Invalid explicit power request")
        for light, on in payload["states"].items():
            # The Hue app repeats On with every scene; a settled lamp needs no write.
            if self.power.settled(light, on):
                continue
            if not self.power.set({"light": light, "on": on}):
                raise PowerRequestUnavailable("Power request was not confirmed")
        return True

    def exchange(self, envelope, capability, observed, accepted):
        return {}

    def close(self):
        pass
