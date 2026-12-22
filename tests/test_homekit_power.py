import base64
import copy
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import govee_sections as sections  # noqa: E402
from homekit_power import (  # noqa: E402
    HomeKitPower,
    HomeKitRequests,
    PowerKey,
    response_signature,
    signature,
)
from lamp_names import GOVEE_LIMIT, LampNames  # noqa: E402
from live_adapter import GoveeController, by_destination, handler_for, loopback_server  # noqa: E402
from power_requests import PowerRequestUnavailable  # noqa: E402
from test_live_adapter import LEFT, RIGHT, targets  # noqa: E402

TOKEN, OWNER = "a" * 48, "b" * 64


class FakeLamps:
    """Native Govee state that follows power commands, with an optional delay."""

    def __init__(self, on=True):
        self.now = 100.0
        self.native = {"govee-left": on, "govee-right": on}
        self.reachable = {"govee-left": True, "govee-right": True}
        self.sent = []
        # The clock at each send, in step with ``sent``.
        self.times = []
        self.ignore = set()
        self.undelivered = set()
        self.lights = {item["device"]: item["light"] for item in targets()}

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def send(self, device, command, data):
        side = self.lights[device["device"]]
        self.sent.append((side, command, data))
        self.times.append(self.now)
        if command in self.undelivered:
            return False
        if command == "turn" and side not in self.ignore:
            self.native[side] = data["value"] == 1
        return True

    def observe(self):
        return {side: {"on": self.native[side] if self.reachable[side] else None,
                       "sample": self.now if self.reachable[side] else None}
                for side in self.native}


class HomeKitPowerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_homekit_power_")
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "homekit-power.json"
        self.lamps = FakeLamps()
        self.idle = True
        self.power = self.make()

    def make(self):
        return HomeKitPower(targets(), self.file, self.lamps.send, self.lamps.observe,
                            idle=lambda side: self.idle, clock=self.lamps.clock,
                            sleep=self.lamps.sleep)

    def color_sender(self):
        return self.power.wrap(lambda device, command, data: self.lamps.send(
            device, command, data))

    def test_unknown_intent_is_adopted_from_fresh_native_state(self):
        self.assertFalse(self.power.allowed("govee-left"))
        self.assertEqual(self.power.snapshot()["lights"]["govee-left"]["grant_remaining"], 0)
        self.lamps.native["govee-right"] = False
        self.power.tick()
        self.assertTrue(self.power.allowed("govee-left"))
        self.assertFalse(self.power.allowed("govee-right"))
        roles = self.power.snapshot()["lights"]
        self.assertEqual((roles["govee-left"]["requested_on"],
                          roles["govee-right"]["requested_on"]),
                         (True, False))
        self.assertEqual(roles["govee-left"]["grant_remaining"], 2.0)
        self.assertEqual(self.lamps.sent, [])

    def test_off_closes_color_before_the_power_command_and_on_waits_for_native(self):
        self.power.tick()
        send = self.color_sender()
        right = targets()[1]
        self.assertTrue(send(right, "ptReal", {}))
        revision = self.power.revision("govee-right")
        self.assertTrue(self.power.set({"light": "govee-right", "on": False}))
        self.assertFalse(send(right, "ptReal", {}))
        self.assertGreater(self.power.revision("govee-right"), revision)
        self.assertEqual(self.lamps.sent[-1], ("govee-right", "turn", {"value": 0}))
        self.lamps.sent.clear()
        self.lamps.ignore.add("govee-right")
        self.assertFalse(self.power.set({"light": "govee-right", "on": True}))
        # Native stayed Off: the command was resent once and color stays closed.
        self.assertEqual([item[1] for item in self.lamps.sent], ["turn", "turn"])
        self.assertFalse(send(right, "ptReal", {}))
        self.lamps.ignore.clear()
        self.assertTrue(self.power.set({"light": "govee-right", "on": True}))
        self.assertTrue(send(right, "ptReal", {}))

    def test_off_waits_for_an_in_flight_color_send(self):
        self.power.tick()
        started, release, order = threading.Event(), threading.Event(), []

        def slow(device, command, data):
            started.set()
            release.wait(2)
            order.append(command)
            return True

        send = self.power.wrap(slow)
        worker = threading.Thread(target=send, args=(targets()[1], "ptReal", {}))
        worker.start()
        started.wait(2)
        off = threading.Thread(target=self.power.set, args=({"light": "govee-right", "on": False},))
        off.start()
        release.set()
        worker.join(2)
        off.join(2)
        self.assertEqual(order, ["ptReal"])
        self.assertEqual(self.lamps.sent[0], ("govee-right", "turn", {"value": 0}))

    def test_intent_survives_restart_and_is_private(self):
        self.power.tick()
        self.power.set({"light": "govee-left", "on": False, "hue": 120, "saturation": 50})
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        restarted = self.make()
        self.lamps.native["govee-left"] = True
        self.assertFalse(restarted.allowed("govee-left"))
        self.assertFalse(restarted.snapshot()["lights"]["govee-left"]["requested_on"])
        state = restarted.state()["lights"]["govee-left"]
        self.assertEqual((state["on"], state["hue"], state["saturation"]), (False, 120, 50))

    def test_external_changes_are_adopted_only_after_settling(self):
        self.power.tick()
        self.power.set({"light": "govee-left", "on": False})
        self.lamps.native["govee-left"] = True  # Govee app turns it back On.
        self.power.tick()
        self.assertFalse(self.power.snapshot()["lights"]["govee-left"]["requested_on"])
        self.lamps.now += 3.1
        self.power.tick()
        self.lamps.now += 1.0
        self.power.tick()
        self.assertFalse(self.power.allowed("govee-left"))
        self.lamps.now += 1.1
        self.power.tick()
        self.assertTrue(self.power.allowed("govee-left"))
        self.lamps.reachable["govee-right"] = False
        self.lamps.native["govee-right"] = False
        self.lamps.now += 10
        self.power.tick()
        self.assertTrue(self.power.snapshot()["lights"]["govee-right"]["requested_on"])

    def test_home_color_and_brightness_apply_only_while_idle(self):
        self.power.tick()
        self.power.set({"light": "govee-left", "brightness": 40})
        self.power.set({"light": "govee-left", "hue": 0, "saturation": 100})
        self.assertEqual(self.lamps.sent[-2:], [
            ("govee-left", "brightness", {"value": 40}),
            ("govee-left", "colorwc",
             {"color": {"r": 255, "g": 0, "b": 0}, "colorTemInKelvin": 0})])
        self.lamps.sent.clear()
        self.idle = False
        self.power.set({"light": "govee-left", "color_temperature": 250})
        self.assertEqual(self.lamps.sent, [])
        self.assertEqual(self.power.state()["lights"]["govee-left"]["color_temperature"], 250)
        self.idle = True
        self.power.set({"light": "govee-left", "on": False})
        self.lamps.sent.clear()
        self.power.set({"light": "govee-left", "on": True})
        # A power-only On resumes the lamp's own mode: no stored colour is sent.
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}), ("govee-left", "brightness", {"value": 40})])

    def test_power_only_on_never_sends_the_stored_color(self):
        self.power.tick()
        self.power.set({"light": "govee-left", "hue": 0, "saturation": 100})
        self.power.set({"light": "govee-left", "on": False})
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertEqual(self.lamps.sent, [("govee-left", "turn", {"value": 1})])
        # The remembered colour stays what Home shows.
        self.assertEqual(self.power.state()["lights"]["govee-left"]["hue"], 0)
        self.power.set({"light": "govee-left", "brightness": 40})
        self.power.set({"light": "govee-left", "on": False})
        self.lamps.sent.clear()
        self.power.set({"light": "govee-left", "on": True})
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}), ("govee-left", "brightness", {"value": 40})])

    def test_on_with_hue_or_color_temperature_still_sends_the_color(self):
        self.power.tick()
        self.power.set({"light": "govee-left", "on": False})
        self.lamps.sent.clear()
        self.power.set({"light": "govee-left", "on": True, "hue": 0, "saturation": 100})
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}),
            ("govee-left", "colorwc",
             {"color": {"r": 255, "g": 0, "b": 0}, "colorTemInKelvin": 0})])
        self.power.set({"light": "govee-left", "on": False})
        self.lamps.sent.clear()
        self.power.set({"light": "govee-left", "on": True, "color_temperature": 250})
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}),
            ("govee-left", "colorwc", {"color": {"r": 255, "g": 255, "b": 255},
                                       "colorTemInKelvin": 4000})])

    def test_explicit_home_brightness_or_color_ends_a_hue_scene(self):
        released = []
        scene = {"govee-left": True}
        sync = {"active": False}

        def release(side):
            released.append(side)
            if not sync["active"]:
                scene[side] = False

        self.power = HomeKitPower(targets(), self.file, self.lamps.send, self.lamps.observe,
                                  idle=lambda side: not scene.get(side) and not sync["active"],
                                  clock=self.lamps.clock, sleep=self.lamps.sleep,
                                  release=release)
        self.power.tick()
        # Power alone keeps the scene, so Home On resumes it.
        self.power.set({"light": "govee-left", "on": False})
        self.power.set({"light": "govee-left", "on": True})
        self.assertEqual(released, [])
        self.assertNotIn(("govee-left", "brightness", {"value": 40}), self.lamps.sent)
        self.power.set({"light": "govee-left", "brightness": 40})
        self.assertEqual(released, ["govee-left"])
        self.assertEqual(self.lamps.sent[-1], ("govee-left", "brightness", {"value": 40}))
        # During Sync the release keeps the lamp with Sync: nothing is sent.
        sync["active"] = True
        self.lamps.sent.clear()
        self.power.set({"light": "govee-left", "hue": 0, "saturation": 100})
        self.assertEqual(released, ["govee-left", "govee-left"])
        self.assertEqual(self.lamps.sent, [])
        self.assertEqual(self.power.state()["lights"]["govee-left"]["hue"], 0)

    def test_unconfirmed_power_shows_the_verified_lamp_until_it_confirms(self):
        self.power.tick()
        self.lamps.ignore.add("govee-right")
        self.assertFalse(self.power.set({"light": "govee-right", "on": False}))
        state = self.power.state()["lights"]["govee-right"]
        self.assertEqual((state["on"], state["requested_on"]), (True, False))
        self.assertFalse(self.power.allowed("govee-right"))
        # A late native Off confirms the request without a new command.
        self.lamps.native["govee-right"] = False
        self.power.tick()
        self.assertFalse(self.power.state()["lights"]["govee-right"]["on"])
        self.assertFalse(self.power.unconfirmed["govee-right"])

    def test_undelivered_brightness_or_color_is_not_confirmed(self):
        self.power.tick()
        self.power.set({"light": "govee-left", "brightness": 40})
        self.lamps.undelivered.add("brightness")
        self.assertFalse(self.power.set({"light": "govee-left", "brightness": 30}))
        self.assertEqual(self.power.state()["lights"]["govee-left"]["brightness"], 40)
        self.assertEqual(self.make().state()["lights"]["govee-left"]["brightness"], 40)
        self.lamps.undelivered = {"colorwc"}
        self.assertFalse(self.power.set({"light": "govee-left", "hue": 10, "saturation": 20}))
        self.assertIsNone(self.power.state()["lights"]["govee-left"]["hue"])
        # Turning On applies brightness and color; only the failed color reverts.
        self.power.set({"light": "govee-left", "on": False})
        self.power.set({"light": "govee-left", "brightness": 30})
        self.assertFalse(self.power.set({"light": "govee-left", "on": True, "hue": 200,
                                         "saturation": 50}))
        state = self.power.state()["lights"]["govee-left"]
        self.assertEqual((state["brightness"], state["hue"]), (30, None))
        self.lamps.undelivered.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "hue": 10, "saturation": 20}))

    def test_zero_brightness_is_an_off(self):
        self.power.tick()
        self.assertTrue(self.power.set({"light": "govee-left", "brightness": 0}))
        self.assertFalse(self.power.allowed("govee-left"))
        self.assertEqual(self.lamps.sent, [("govee-left", "turn", {"value": 0})])

    def test_invalid_intents_are_rejected_without_commands(self):
        for payload in ({"light": "strip", "on": True}, {"light": "govee-left"},
                        {"light": "govee-left", "on": 1},
                        {"light": "govee-left", "brightness": 101},
                        {"light": "govee-left", "hue": 400},
                        # Outside the HomeKit limits of 50-500 mired.
                        {"light": "govee-left", "color_temperature": 49},
                        {"light": "govee-left", "color_temperature": 501},
                        {"light": "govee-left", "color_temperature": 250.0},
                        {"light": "govee-left", "unexpected": True}, ["govee-left"]):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.power.set(payload)
        self.assertEqual(self.lamps.sent, [])

    def test_hue_requests_execute_locally_and_report_unconfirmed_power(self):
        self.power.tick()
        requests = HomeKitRequests(self.power, wall_clock=lambda: 1000.0)
        self.assertTrue(requests.request({"id": "c" * 32, "issued_at": 1000.0,
                                          "states": {"govee-right": False}}))
        self.assertFalse(self.power.allowed("govee-right"))
        self.lamps.ignore.add("govee-right")
        with self.assertRaises(PowerRequestUnavailable):
            requests.request({"id": "d" * 32, "issued_at": 1000.0, "states": {"govee-right": True}})
        with self.assertRaises(ValueError):
            requests.request({"id": "e" * 32, "issued_at": 990.0, "states": {"govee-right": True}})


    def test_hue_requests_for_the_settled_state_send_nothing(self):
        self.power.tick()
        requests = HomeKitRequests(self.power, wall_clock=lambda: 1000.0)
        self.assertTrue(requests.request({"id": "c" * 32, "issued_at": 1000.0,
                                          "states": {"govee-right": True}}))
        sent = len(self.lamps.sent)
        self.assertTrue(self.power.settled("govee-right", True))
        self.assertTrue(requests.request({"id": "d" * 32, "issued_at": 1000.0,
                                          "states": {"govee-right": True}}))
        self.assertEqual(len(self.lamps.sent), sent)
        # A lamp switched off elsewhere is not settled, so the request switches it on.
        self.lamps.native["govee-right"] = False
        self.assertFalse(self.power.settled("govee-right", True))
        self.assertTrue(requests.request({"id": "e" * 32, "issued_at": 1000.0,
                                          "states": {"govee-right": True}}))
        self.assertGreater(len(self.lamps.sent), sent)
        self.lamps.reachable["govee-right"] = False
        self.assertFalse(self.power.settled("govee-right", True))
    def test_gate_changes_are_recorded_with_their_cause(self):
        self.power.tick()
        self.assertTrue(self.power.set({"light": "govee-right", "on": False}))
        self.lamps.ignore.add("govee-right")
        self.assertFalse(self.power.set({"light": "govee-right", "on": True}))
        self.lamps.ignore.clear()
        self.lamps.native["govee-right"] = True
        self.power.tick()
        self.assertTrue(self.power.sync_hold("govee-left", send=False))
        self.power.owner_power("govee-left")
        events = [(e["role"], e["cause"], e["requested_on"], e["color_allowed"], e["sync_hold"])
                  for e in self.power.snapshot()["events"]]
        self.assertEqual(events, [
            ("govee-left", "adopted", True, True, False),
            ("govee-right", "adopted", True, True, False),
            ("govee-right", "intent", False, False, False),
            ("govee-right", "intent", True, False, False),
            # A late native reading confirms the On that was not seen in time.
            ("govee-right", "confirmed", True, True, False),
            ("govee-left", "sync_hold", True, False, True),
            ("govee-left", "owner_power", True, True, False),
        ])
        self.assertTrue(all(e["timestamp"].endswith("Z")
                            for e in self.power.snapshot()["events"]))


class HomeKitWhiteRangeTests(unittest.TestCase):
    """Home's color temperature stays inside the lamp model's white range."""

    def power(self, model=None, light="govee-left", saved=None):
        temp = TemporaryDirectory(prefix="tmp_homekit_white_")
        self.addCleanup(temp.cleanup)
        state = Path(temp.name) / "homekit-power.json"
        if saved is not None:
            state.write_text(json.dumps({"version": 2, "lights": {light: saved}}))
        items = targets()
        items[0]["light"] = light
        if model is not None:
            items[0]["model"] = model
        self.lamps = FakeLamps()
        self.lamps.native[light] = self.lamps.native.pop("govee-left")
        self.lamps.reachable[light] = self.lamps.reachable.pop("govee-left")
        self.lamps.lights[LEFT] = light
        power = HomeKitPower(items, state, self.lamps.send, self.lamps.observe,
                             clock=self.lamps.clock, sleep=self.lamps.sleep)
        power.tick()
        return power

    def white(self, model, mired, light="govee-left"):
        """The kelvin sent and the mired Home reads back after a Home write."""
        power = self.power(model, light)
        self.lamps.sent.clear()
        self.assertTrue(power.set({"light": light, "color_temperature": mired}))
        sent = [data["colorTemInKelvin"] for _, command, data in self.lamps.sent
                if command == "colorwc"]
        return sent, power.state()["lights"][light]["color_temperature"]

    def test_home_white_is_clamped_and_read_back_clamped(self):
        # 500 mired is 2000 K: an unknown model gets the safe 2700 K (370 mired),
        # the white the H60B0 turns dark below. An H60B0 takes a white per zone
        # (HomeKitZoneTests), never for the whole lamp.
        self.assertEqual(self.white("H9999", 500), ([2700], 370))
        self.assertEqual(self.white("H6076", 500), ([2200], 455))
        # 111 mired is 9009 K: an unknown model gets the safe 6500 K (154 mired).
        self.assertEqual(self.white("H9999", 111), ([6500], 154))
        self.assertEqual(self.white(None, 111, light="lamp-new"), ([6500], 154))
        # The migrated lamps without a model are H6076 lamps.
        self.assertEqual(self.white(None, 500), ([2200], 455))
        self.assertEqual(self.white("H9999", 250), ([4000], 250))

    def test_a_saved_white_outside_the_range_is_moved_into_it(self):
        power = self.power("H60B0", saved={"on": True, "kelvin": 2000})
        self.assertEqual(power.intent["govee-left"]["kelvin"], 2700)
        self.assertEqual(power.state()["lights"]["govee-left"]["color_temperature"], 370)

    def test_the_wire_advertises_the_model_range_in_mired(self):
        for model, light, expected in (("H60B0", "govee-left", [154, 370]),
                                       ("H6076", "govee-left", [154, 455]),
                                       ("H9999", "govee-left", [154, 370]),
                                       (None, "govee-left", [154, 455]),
                                       (None, "lamp-new", [154, 370]),
                                       ("H1771", "govee-left", [111, 500])):
            with self.subTest(model=model, light=light):
                lamp = self.power(model, light).wire_state()["lights"][LEFT]
                self.assertEqual(lamp["color_temperature_range"], expected)


class HomeKitWireTests(unittest.TestCase):
    def test_wire_state_names_every_lamp_and_reports_model(self):
        temp = TemporaryDirectory(prefix="tmp_homekit_wire_")
        self.addCleanup(temp.cleanup)
        lamps = FakeLamps()
        items = targets()
        items[0]["model"] = "H6076"

        def wire(names):
            power = HomeKitPower(items, Path(temp.name) / "intent.json", lamps.send,
                                 lamps.observe, clock=lamps.clock, sleep=lamps.sleep,
                                 names=lambda: names, core_version="1.2.3")
            return power.wire_state()

        body = wire({"govee-right": "Desk R"})
        self.assertEqual((body["version"], body["core"]), (4, "1.2.3"))
        # Without an owner name, the label is the discovery naming: model and the last
        # four digits; name stays absent so the plugin renames nothing.
        left, right = body["lights"][LEFT], body["lights"][RIGHT]
        self.assertEqual((left["label"], left["model"], "name" in left),
                         ("H6076 AAAA", "H6076", False))
        self.assertEqual((right["label"], right["name"], right["model"]),
                         ("Desk R", "Desk R", None))
        self.assertEqual(wire({})["lights"][RIGHT]["label"], "Govee BBBB")

    def wire_power(self, names):
        temp = TemporaryDirectory(prefix="tmp_homekit_wire_")
        self.addCleanup(temp.cleanup)
        lamps = FakeLamps()
        items = targets()
        items[0]["model"] = "H6076"
        return HomeKitPower(items, Path(temp.name) / "intent.json", lamps.send, lamps.observe,
                            clock=lamps.clock, sleep=lamps.sleep, names=lambda: names)

    def test_every_govee_lamp_with_a_store_name_reports_it(self):
        # A lamp that is no role lamp (a plain device ID) is named by the store too.
        body = self.wire_power({"govee-left": "Table Lamp"}).wire_state()
        lamp = body["lights"][LEFT]
        self.assertEqual((lamp["name"], lamp["label"]), ("Table Lamp", "Table Lamp"))

    def test_a_lamp_without_a_store_name_sends_no_name(self):
        lamp = self.wire_power({}).wire_state()["lights"][LEFT]
        self.assertNotIn("name", lamp)
        self.assertEqual(lamp["label"], "H6076 AAAA")

    def test_wire_name_maps_the_device_and_checks_the_name(self):
        power = self.wire_power({})
        self.assertEqual(power.wire_name({"device": LEFT, "name": " Table Lamp Test "}),
                         ("govee-left", "Table Lamp Test"))
        for payload in ({"device": LEFT, "name": "x" * (GOVEE_LIMIT + 1)},
                        {"device": LEFT, "name": ""},
                        {"device": LEFT, "name": 5},
                        {"device": LEFT, "name": "Lamp", "on": True},
                        {"device": LEFT},
                        {"device": "00:00:00:00:00:00:00:00", "name": "Lamp"},
                        {"light": "govee-left", "name": "Lamp"},
                        {"device": 5, "name": "Lamp"}, []):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                power.wire_name(payload)
        self.assertEqual(power.wire_name({"device": RIGHT, "name": "x" * GOVEE_LIMIT})[0],
                         "govee-right")


class HomeKitZoneTests(unittest.TestCase):
    """The three sections of an H60B0 (govee-left here) in Apple Home."""

    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_homekit_zones_")
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "homekit-power.json"
        self.lamps = FakeLamps()
        self.idle = True
        self.power = self.make()
        self.power.tick()
        self.lamps.sent.clear()

    def make(self):
        items = targets()
        items[0]["model"] = "H60B0"
        return HomeKitPower(items, self.file, self.lamps.send, self.lamps.observe,
                            idle=lambda side: self.idle, clock=self.lamps.clock,
                            sleep=self.lamps.sleep)

    def frames(self):
        """The frames of every ``ptReal`` sent to the H60B0, one list per send."""
        return [data for side, command, data in self.lamps.sent
                if side == "govee-left" and command == "ptReal"]

    def zones(self, power=None):
        """A copy of the lamp's zones."""
        return copy.deepcopy((power or self.power).intent["govee-left"]["zones"])

    def zone(self, **payload):
        return self.power.set({"light": "govee-left", **payload})

    def test_state_without_zones_loads_defaults(self):
        self.file.write_text(json.dumps({"version": 2, "lights": {"govee-left": {"on": True}}}))
        zones = self.make().state()["lights"]["govee-left"]["zones"]
        self.assertEqual(list(zones), list(sections.ZONES))
        # Top and ring lit in a warm white (2700 K is 370 mired); the saved lamp
        # is on, so both show as on and the unlit lower as off.
        self.assertEqual(zones["top"], {"on": True, "brightness": 100,
                                        "color_temperature": 370, "hue": None,
                                        "saturation": None})
        self.assertEqual(zones["lower"], {"on": False, "brightness": 100,
                                          "color_temperature": 370})
        self.assertEqual(self.zones(self.make()), sections.default_zones())
        self.assertIsNone(self.power.lit_colour_zones("govee-right"))

    def test_wire_state_has_zones_only_for_sectioned(self):
        lights = self.power.wire_state()["lights"]
        self.assertEqual(set(lights[LEFT]["zones"]), set(sections.ZONES))
        self.assertTrue(lights[LEFT]["zones"]["ring"]["on"])
        self.assertNotIn("zones", lights[RIGHT])
        # A lamp that is off shows every zone off.
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        zones = self.power.wire_state()["lights"][LEFT]["zones"]
        self.assertEqual([zones[name]["on"] for name in sections.ZONES], [False] * 3)
        self.assertEqual(self.power.wire_intent({"device": LEFT, "zone": "ring", "on": True}),
                         {"zone": "ring", "on": True, "light": "govee-left"})

    def test_zone_colour_sends_section_frames_not_colorwc(self):
        self.assertTrue(self.zone(zone="ring", hue=120, saturation=100))
        self.assertTrue(self.zone(zone="ring", brightness=40))
        self.assertEqual(self.frames(), [
            sections.command([sections.switch("ring", True),
                              sections.colour("ring", (0, 255, 0)),
                              sections.brightness("ring", 100)]),
            sections.command([sections.switch("ring", True),
                              sections.colour("ring", (0, 255, 0)),
                              sections.brightness("ring", 40)])])
        self.assertNotIn("colorwc", [command for _, command, _ in self.lamps.sent])
        self.assertNotIn("brightness", [command for _, command, _ in self.lamps.sent])
        ring = self.power.state()["lights"]["govee-left"]["zones"]["ring"]
        self.assertEqual((ring["hue"], ring["saturation"], ring["color_temperature"],
                          ring["brightness"]), (120, 100, None, 40))
        # A white clears the colour; the lamp's white range holds it.
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="ring", color_temperature=500))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("ring", True), sections.white("ring", 2700),
            sections.brightness("ring", 40)])])
        ring = self.power.state()["lights"]["govee-left"]["zones"]["ring"]
        self.assertEqual((ring["hue"], ring["color_temperature"]), (None, 370))

    def test_third_zone_turns_off_the_oldest(self):
        self.assertTrue(self.zone(zone="lower", on=True))
        zones = self.power.state()["lights"]["govee-left"]["zones"]
        self.assertEqual([zones[name]["on"] for name in sections.ZONES], [False, True, True])
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("lower", True)])])
        self.assertEqual(self.zones()["order"], ["ring", "lower"])
        self.assertEqual([command for _, command, _ in self.lamps.sent], ["ptReal"])

    def test_last_zone_off_powers_lamp_off(self):
        self.assertTrue(self.zone(zone="top", on=False))
        self.assertEqual(self.frames(), [sections.command([sections.switch("top", False)])])
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="ring", brightness=0))
        self.assertEqual(self.lamps.sent, [("govee-left", "turn", {"value": 0})])
        self.assertFalse(self.power.allowed("govee-left"))
        # The lamp keeps the ring lit for its next power-on, so the state does
        # too; Home shows every zone off while the lamp is off.
        zones = self.zones()
        self.assertEqual(([zones[name]["on"] for name in sections.ZONES], zones["order"]),
                         ([False, True, False], ["ring"]))
        shown = self.power.state()["lights"]["govee-left"]["zones"]
        self.assertEqual([shown[name]["on"] for name in sections.ZONES], [False] * 3)
        # A whole-lamp On brings back what the lamp lights: the ring.
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        zones = self.zones()
        self.assertEqual(zones["order"], ["ring"])
        self.assertEqual(self.frames(), [])
        self.assertTrue(self.power.state()["lights"]["govee-left"]["zones"]["ring"]["on"])

    def test_with_no_zone_lit_a_whole_lamp_on_brings_the_top_back(self):
        self.file.write_text(json.dumps({"version": 2, "lights": {"govee-left": {
            "on": False, "zones": {"top": {"on": False}, "ring": {"on": False}}}}}))
        power = self.make()
        self.assertEqual(self.zones(power)["order"], [])
        self.assertTrue(power.set({"light": "govee-left", "on": True}))
        self.assertEqual(self.zones(power)["order"], ["top"])

    def test_a_native_on_after_the_last_zone_off_shows_the_lamp_lit(self):
        self.assertTrue(self.zone(zone="top", on=False))
        self.assertTrue(self.zone(zone="ring", on=False))
        # The Govee app or the lamp's button turns the lamp on: the lamp lights
        # the ring it kept, and Home adopts it after the settle time.
        self.lamps.native["govee-left"] = True
        for _ in range(3):
            self.lamps.now += 3.0
            self.power.tick()
        light = self.power.state()["lights"]["govee-left"]
        self.assertTrue(light["on"])
        self.assertEqual([light["zones"][name]["on"] for name in sections.ZONES],
                         [False, True, False])
        # Scenes and Sync paint the lit ring.
        self.assertTrue(self.power.allowed("govee-left"))
        self.assertTrue(self.zones()["ring"]["on"])

    def test_a_zone_on_after_the_last_zone_off_lights_only_that_zone(self):
        self.assertTrue(self.zone(zone="top", on=False))
        self.assertTrue(self.zone(zone="ring", on=False))
        self.lamps.sent.clear()
        # Home showed the ring off, so a top On lights the top alone.
        self.assertTrue(self.zone(zone="top", on=True))
        zones = self.zones()
        self.assertEqual(zones["order"], ["top"])
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}),
            ("govee-left", "ptReal", sections.command(sections.section_switches(zones)))])
        self.assertIn(sections.switch("ring", False), [
            base64.b64decode(item) for item in self.frames()[0]["command"]])
        # A whole-lamp Off keeps the stored zones: a later zone On adds to them.
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.assertTrue(self.zone(zone="ring", on=True))
        self.assertEqual(self.zones()["order"], ["top", "ring"])

    def test_zone_on_powers_lamp_and_resends_sections(self):
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="lower", on=True))
        zones = self.zones()
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}),
            ("govee-left", "ptReal", sections.command(sections.section_switches(zones)))])
        self.assertEqual(zones["order"], ["ring", "lower"])
        self.assertTrue(self.power.state()["lights"]["govee-left"]["zones"]["lower"]["on"])
        # A power-only whole-lamp On (Hue app, Light Studio) sends nothing else: the
        # lamp kept its sections, and a section switch would end its own mode.
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertEqual(self.lamps.sent, [("govee-left", "turn", {"value": 1})])

    def test_home_off_and_on_keeps_the_govee_app_scene(self):
        # An Apple Home automation switches the zones Off and later On again. Any
        # section switch or look would end the Govee app scene: only power is sent.
        off = {zone: False for zone in sections.ZONES}
        for zones in (off, {"top": False, "ring": False}):
            for lit in (("top", "ring"), sections.ZONES):
                with self.subTest(off=zones, on=lit):
                    self.lamps.sent.clear()
                    self.assertTrue(self.zone(zones=zones))
                    self.assertFalse(self.power.state()["lights"]["govee-left"]["on"])
                    self.assertTrue(self.zone(zones={zone: True for zone in lit}))
                    self.assertEqual(self.lamps.sent, [
                        ("govee-left", "turn", {"value": 0}),
                        ("govee-left", "turn", {"value": 1})])
                    self.assertEqual(self.zones()["order"],
                                     ["top", "ring"])

    def test_an_automation_that_repeats_the_known_look_keeps_the_scene(self):
        # Recorded from the owner's automation on 2026-12-21: with its On, Home
        # writes the ring's recorded look, which the state already has.
        self.assertTrue(self.zone(zone="ring", hue=0, saturation=0))
        for saturation, frames in ((0, 0), (50, 1), (50, 0)):
            with self.subTest(saturation=saturation, frames=frames):
                self.assertTrue(self.zone(zones={zone: False for zone in sections.ZONES}))
                self.lamps.sent.clear()
                self.assertTrue(self.zone(zone="ring", brightness=0))
                self.assertTrue(self.zone(zone="ring", hue=0, saturation=saturation))
                self.assertTrue(self.zone(zones={"top": True, "ring": True}))
                # Only a look that Home really changed reaches the lamp, once.
                self.assertEqual(len(self.frames()), frames)
                self.assertEqual(self.zones()["order"],
                                 ["top", "ring"])

    def test_zones_switched_together_on_a_lit_lamp(self):
        self.assertTrue(self.zone(zones={"top": False, "lower": True}))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("lower", True)])])
        self.assertEqual(self.zones()["order"], ["ring", "lower"])
        # The lamp cannot light all three: it keeps the two that are lit.
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zones={zone: True for zone in sections.ZONES}))
        self.assertEqual(self.lamps.sent, [])

    def test_fewer_zones_on_than_the_lamp_kept_switches_the_sections(self):
        self.assertTrue(self.zone(zones={"top": False, "ring": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zones={"ring": True}))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("lower", False),
            sections.switch("ring", True)])])

    def test_invalid_zone_switches_are_refused(self):
        for zones in ({}, [], {"side": True}, {"top": 1}):
            with self.subTest(zones=zones), self.assertRaises(ValueError):
                self.zone(zones=zones)
        with self.assertRaises(ValueError):
            self.zone(zones={"top": True}, brightness=10)
        with self.assertRaises(ValueError):
            self.power.set({"light": "govee-right", "zones": {"top": True}})
        self.assertEqual(self.lamps.sent, [])

    def test_the_snapshot_lists_the_latest_zone_intents(self):
        self.assertTrue(self.zone(zones={"top": False}))
        intent = self.power.snapshot()["zone_intents"][-1]
        self.assertEqual((intent["light"], intent["zones"]), ("govee-left", {"top": False}))

    def test_a_look_in_the_zone_on_that_powers_the_lamp_is_sent(self):
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="ring", on=True, hue=120, saturation=100))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("lower", False), sections.switch("top", True),
            sections.switch("ring", True), sections.colour("ring", (0, 255, 0)),
            sections.brightness("ring", 100)])])

    def test_a_look_set_on_an_unlit_zone_is_sent_with_its_on(self):
        self.assertTrue(self.zone(zone="lower", brightness=30))
        self.assertEqual(self.frames(), [])
        self.assertTrue(self.zone(zone="lower", on=True))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("lower", True),
            sections.white("lower", 2700), sections.brightness("lower", 30)])])

    def test_an_undelivered_look_is_not_sent_later(self):
        self.lamps.undelivered.add("ptReal")
        self.assertFalse(self.zone(zone="ring", brightness=20))
        self.lamps.undelivered.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertEqual(self.frames(), [])

    def test_zone_on_during_a_sync_hold_powers_the_lamp(self):
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="lower", on=True))
        zones = self.zones()
        # The owner wins over Sync: the lamp comes on, then every section is sent.
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}),
            ("govee-left", "ptReal", sections.command(sections.section_switches(zones)))])
        self.assertFalse(self.power.sync_held("govee-left"))
        self.assertTrue(self.power.allowed("govee-left"))

    def test_zone_off_during_a_sync_hold_keeps_the_hold(self):
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="top", on=False))
        # The lamp is off for Sync: only the state changes, and the release restores it.
        self.assertEqual(self.lamps.sent, [])
        self.assertTrue(self.power.sync_held("govee-left"))
        self.assertEqual(self.zones()["order"], ["ring"])
        self.assertEqual(self.power.sync_release("govee-left"), "restored")
        self.assertEqual(self.lamps.sent, [
            ("govee-left", "turn", {"value": 1}),
            ("govee-left", "ptReal", sections.command([
                sections.switch("top", False), sections.switch("lower", False),
                sections.switch("ring", True)]))])

    def test_datagrams_to_the_lamp_are_spaced(self):
        # Two quick Home changes: the second waits for its slot instead of
        # reaching the lamp too soon after the first, which it could drop.
        self.assertTrue(self.zone(zone="ring", brightness=40))
        self.assertTrue(self.zone(zone="top", brightness=30))
        self.assertTrue(self.zone(zone="top", on=False))
        self.assertTrue(self.zone(zone="ring", on=False))
        self.assertTrue(self.zone(zone="lower", on=True))
        times = [time for (side, _, _), time in zip(self.lamps.sent, self.lamps.times)
                 if side == "govee-left"]
        self.assertEqual(len(times), 6)
        for first, second in zip(times, times[1:]):
            self.assertGreaterEqual(second - first, sections.GAP - 1e-9)
        # A lamp without sections is not paced.
        self.lamps.sent.clear()
        self.lamps.times.clear()
        self.assertTrue(self.power.set({"light": "govee-right", "brightness": 40}))
        self.assertTrue(self.power.set({"light": "govee-right", "brightness": 50}))
        self.assertEqual(self.lamps.times[0], self.lamps.times[-1])

    def test_home_waits_for_a_slot_the_render_loop_took(self):
        controller = GoveeController(targets(), sender=self.lamps.send,
                                     clock=self.lamps.clock, pacer=self.power.pacer)
        self.assertIs(controller.pacer, self.power.pacer)
        with self.power.pacer.slot("govee-left", self.lamps.clock) as free:
            self.assertTrue(free)
        start = self.lamps.now
        self.assertTrue(self.zone(zone="ring", brightness=40))
        self.assertAlmostEqual(self.lamps.times[-1] - start, sections.GAP)
        # Home's booked slot is not free for the render loop until it passed.
        for expected in (False, True):
            with self.power.pacer.slot("govee-left", self.lamps.clock) as free:
                self.assertEqual(free, expected)
            self.lamps.now += sections.GAP

    def test_a_zone_on_for_a_lit_zone_sends_nothing(self):
        self.assertTrue(self.zone(zone="ring", on=True))
        self.assertEqual(self.lamps.sent, [])
        self.assertEqual(self.zones()["order"], ["top", "ring"])
        # With a look it sends the look of the lit zone.
        self.assertTrue(self.zone(zone="top", on=True, brightness=30))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", True), sections.white("top", 2700),
            sections.brightness("top", 30)])])

    def test_a_zone_on_while_a_scene_owns_the_lamp_sends_only_switches(self):
        self.idle = False
        self.assertTrue(self.zone(zone="lower", on=True))
        self.lamps.sent.clear()
        # The scene output paints the top once it is lit; the stored look would
        # flash in between.
        self.assertTrue(self.zone(zone="top", on=True))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("ring", False), sections.switch("top", True)])])
        self.assertEqual(self.zones()["order"], ["lower", "top"])

    def test_only_a_look_on_a_lit_top_or_ring_ends_the_hue_scene(self):
        released = []
        self.power.release = released.append
        self.assertTrue(self.zone(zone="lower", brightness=30))
        self.assertTrue(self.zone(zone="lower", on=True, color_temperature=200))
        self.assertEqual(released, [])
        # The top is now unlit (the lower light turned it off).
        self.assertTrue(self.zone(zone="top", hue=10, saturation=100))
        self.assertEqual(released, [])
        self.assertTrue(self.zone(zone="ring", hue=10, saturation=100))
        self.assertEqual(released, ["govee-left"])
        self.assertTrue(self.zone(zone="ring", on=False))
        self.assertTrue(self.zone(zone="lower", on=False))
        self.assertEqual(released, ["govee-left"])

    def test_a_look_set_while_the_lamp_is_off_is_sent_after_power_on(self):
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.assertTrue(self.zone(zone="ring", hue=120, saturation=100))
        self.assertTrue(self.zone(zone="lower", brightness=30))
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        # The switches, then the changed look of the lit ring; the unchanged top
        # keeps the lamp's own mode, and the unlit lower waits for its zone On.
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("lower", False), sections.switch("top", True),
            sections.switch("ring", True), sections.colour("ring", (0, 255, 0)),
            sections.brightness("ring", 100)])])
        # Sent once: the next power-only On sends no frames.
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertEqual(self.frames(), [])
        # The lower light takes its stored look with its zone On.
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="lower", on=True))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("lower", True),
            sections.white("lower", 2700), sections.brightness("lower", 30)])])

    def test_a_look_set_during_a_sync_hold_is_sent_by_the_release(self):
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.assertTrue(self.zone(zone="top", brightness=20))
        self.assertTrue(self.zone(zone="lower", on=True))
        self.lamps.sent.clear()
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.assertTrue(self.zone(zone="lower", color_temperature=200))
        self.lamps.sent.clear()
        self.assertEqual(self.power.sync_release("govee-left"), "restored")
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("ring", True),
            sections.switch("lower", True), sections.white("lower", 5000),
            sections.brightness("lower", 100)])])

    def test_a_held_top_look_waits_while_sync_owns_the_lamp(self):
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.assertTrue(self.zone(zone="top", brightness=20))
        self.idle = False
        self.lamps.sent.clear()
        self.assertEqual(self.power.sync_release("govee-left"), "restored")
        self.assertEqual(self.frames(), [])
        # Once nothing owns the lamp, the next power-on sends the top's look.
        self.idle = True
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("lower", False), sections.switch("top", True),
            sections.switch("ring", True), sections.white("top", 2700),
            sections.brightness("top", 20)])])

    def test_lower_refuses_colour(self):
        for payload in ({"zone": "lower", "hue": 10}, {"zone": "lower", "saturation": 10},
                        {"zone": "lower", "on": True, "hue": 0, "saturation": 100}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.zone(**payload)
        self.assertEqual(self.lamps.sent, [])
        self.assertTrue(self.zone(zone="lower", color_temperature=154))
        self.assertEqual(self.zones()["lower"]["kelvin"], 6494)

    def test_sectioned_lamp_refuses_colour_without_zone(self):
        for payload in ({"light": "govee-left", "hue": 10, "saturation": 10},
                        {"light": "govee-left", "brightness": 40},
                        {"light": "govee-left", "brightness": 0},
                        {"light": "govee-left", "on": True, "color_temperature": 250},
                        {"light": "govee-left", "zone": "ring"},
                        {"light": "govee-left", "zone": "side", "on": True},
                        {"light": "govee-left", "zone": ["ring"], "on": True},
                        {"light": "govee-left", "zone": "ring", "brightness": 101},
                        {"light": "govee-right", "zone": "top", "on": True}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.power.set(payload)
        self.assertEqual(self.lamps.sent, [])

    def test_zone_colour_waits_while_not_idle(self):
        self.idle = False
        self.assertTrue(self.zone(zone="top", hue=0, saturation=100))
        self.assertEqual(self.frames(), [])
        self.assertEqual(self.power.state()["lights"]["govee-left"]["zones"]["top"]["hue"], 0)
        # The lower light takes no Sync colour, so its white applies at once.
        self.assertTrue(self.zone(zone="lower", on=True))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="lower", brightness=30))
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("lower", True), sections.white("lower", 2700),
            sections.brightness("lower", 30)])])

    def test_undelivered_zone_frames_restore_the_zone(self):
        self.lamps.undelivered.add("ptReal")
        self.assertFalse(self.zone(zone="lower", on=True))
        self.assertFalse(self.zone(zone="ring", brightness=20))
        zones = self.zones()
        self.assertEqual(zones, sections.default_zones())
        self.assertEqual(self.zones(self.make()), zones)

    def test_a_repeated_white_keeps_the_scene(self):
        # Home shows the default 2700 K as 370 mired and writes that back.
        self.assertTrue(self.zone(zones={zone: False for zone in sections.ZONES}))
        self.lamps.sent.clear()
        self.assertTrue(self.zone(zone="top", color_temperature=370))
        self.assertTrue(self.zone(zones={"top": True, "ring": True}))
        self.assertEqual(self.frames(), [])
        self.assertEqual(self.zones()["top"]["kelvin"], 2700)

    def test_failed_section_frames_after_a_power_on_are_reported(self):
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.assertTrue(self.zone(zone="top", on=False))
        self.lamps.undelivered.add("ptReal")
        self.assertEqual(self.power.sync_release("govee-left"), "failed")
        self.assertTrue(self.power.sync_held("govee-left"))
        self.lamps.undelivered.clear()
        self.lamps.sent.clear()
        self.assertEqual(self.power.sync_release("govee-left"), "restored")
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("top", False), sections.switch("lower", False),
            sections.switch("ring", True)])])

    def test_a_zone_on_without_its_switches_is_not_settled(self):
        self.assertTrue(self.power.sync_hold("govee-left"))
        self.assertTrue(self.zone(zone="top", on=False))
        self.lamps.undelivered.add("ptReal")
        self.assertFalse(self.zone(zone="ring", on=True))
        # The lamp came on with the top and the ring; Home wants only the ring.
        self.assertEqual(self.zones()["order"], ["ring"])
        self.assertFalse(self.power.settled("govee-left", True))
        self.lamps.undelivered.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertTrue(self.power.settled("govee-left", True))

    def test_a_power_on_without_its_look_is_not_settled(self):
        self.assertTrue(self.power.set({"light": "govee-left", "on": False}))
        self.assertTrue(self.zone(zone="ring", brightness=20))
        self.lamps.undelivered.add("ptReal")
        self.assertFalse(self.power.set({"light": "govee-left", "on": True}))
        self.assertFalse(self.power.settled("govee-left", True))
        self.lamps.undelivered.clear()
        self.lamps.sent.clear()
        self.assertTrue(self.power.set({"light": "govee-left", "on": True}))
        self.assertTrue(self.power.settled("govee-left", True))
        self.assertIn(sections.command([sections.brightness("ring", 20)])["command"][0],
                      self.frames()[0]["command"])

    def test_a_restart_keeps_what_the_next_on_needs(self):
        self.assertTrue(self.zone(zones={"top": False, "ring": False}))
        self.assertTrue(self.zone(zone="top", brightness=20))
        restarted = self.make()
        self.lamps.sent.clear()
        self.assertTrue(restarted.set({"light": "govee-left", "zones": {"top": True}}))
        # Home showed the ring off, and the look changed while the lamp was off.
        self.assertEqual(self.zones(restarted)["order"], ["top"])
        self.assertEqual(self.frames(), [sections.command([
            sections.switch("ring", False), sections.switch("lower", False),
            sections.switch("top", True), sections.white("top", 2700),
            sections.brightness("top", 20)])])
        # The section state is kept too: the same zones need no switch.
        self.assertTrue(restarted.set({"light": "govee-left", "zones": {"top": False}}))
        again = self.make()
        self.lamps.sent.clear()
        self.assertTrue(again.set({"light": "govee-left", "zones": {"top": True}}))
        self.assertEqual(self.lamps.sent, [("govee-left", "turn", {"value": 1})])

    def test_zones_survive_restart(self):
        self.assertTrue(self.zone(zone="ring", hue=200, saturation=50))
        self.assertTrue(self.zone(zone="lower", on=True))
        restarted = self.make()
        zones = self.zones(restarted)
        self.assertEqual(zones["order"], ["ring", "lower"])
        self.assertEqual((zones["ring"]["hue"], zones["ring"]["kelvin"], zones["top"]["on"]),
                         (200, None, False))
        self.assertEqual(restarted.lit_colour_zones("govee-left"), ("ring",))


class PowerKeyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_power_key_")
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "power-owner-token"
        self.file.write_text(OWNER + "\n")

    def replace(self, value):
        # A new key with a new modification time, as Light Studio writes it.
        partial = self.file.with_name(".partial")
        partial.write_bytes(value if isinstance(value, bytes) else (value + "\n").encode())
        stat = self.file.stat()
        partial.replace(self.file)
        os.utime(self.file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    def test_a_new_key_file_takes_effect_and_an_invalid_one_keeps_the_last_key(self):
        key = PowerKey(self.file, forbidden=TOKEN)
        self.assertEqual(key.value(), OWNER)
        self.replace("c" * 64)
        self.assertEqual(key.value(), "c" * 64)
        for bad in ("not-hex", "d" * 16, TOKEN, b"\xff\xfe" + b"e" * 64):
            self.replace(bad)
            self.assertEqual(key.value(), "c" * 64)

    def test_an_invalid_key_file_refuses_to_start(self):
        self.file.write_text(TOKEN)
        with self.assertRaises(ValueError):
            PowerKey(self.file, forbidden=TOKEN)


class HomeKitRouteTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_homekit_route_")
        self.addCleanup(temp.cleanup)
        self.lamps = FakeLamps()
        self.owner_names = {}
        self.clock = [1000.0]
        self.store = LampNames(Path(temp.name) / "lamp-names.json",
                               clock=lambda: self.clock[0])
        self.power = HomeKitPower(targets(), Path(temp.name) / "intent.json", self.lamps.send,
                                  self.lamps.observe, clock=self.lamps.clock,
                                  sleep=self.lamps.sleep, names=lambda: dict(self.owner_names))
        self.power.tick()
        controller = GoveeController(targets(), sender=self.power.wrap(self.lamps.send),
                                     power_owner=self.power)
        self.key_file = Path(temp.name) / "power-owner-token"
        self.key_file.write_text(OWNER + "\n")
        handler = handler_for(controller, TOKEN, power_owner=self.power,
                              power_token=PowerKey(self.key_file, forbidden=TOKEN),
                              power_requests=HomeKitRequests(self.power), homekit=self.power,
                              lamp_names=self.store)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def signed(self, method, path, data, nonce=None, issued=None, key=OWNER):
        timestamp = f"{time.time() if issued is None else issued:.3f}"
        nonce = nonce or uuid.uuid4().hex
        return {"X-LCC-Timestamp": timestamp, "X-LCC-Nonce": nonce,
                "X-LCC-Signature": signature(key, method, path, timestamp, nonce, data or b"")}

    def call(self, path, body=None, token=OWNER, header="X-Power-Owner-Token", headers=None,
             data=None):
        if data is None and body is not None:
            data = json.dumps(body).encode()
        if headers is None:
            headers = (self.signed("POST" if data is not None else "GET", path, data)
                       if path == "/homekit" and token == OWNER else {header: token})
        request = urllib.request.Request(self.url + path, data=data, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def local_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.server.RequestHandlerClass)
        server.local = True
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    # The built-in plugin calls on loopback; only the external plugin counts as seen.
    def test_local_request_not_seen_as_external(self):
        url, self.url = self.url, self.local_server()
        self.assertEqual(self.call("/homekit")[0], 200)
        self.assertEqual(self.call("/homekit", {"device": RIGHT, "on": False})[0], 200)
        self.url = url
        _, status = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        self.assertIsNone(status["power_owner"]["last_seen"])
        self.assertEqual(self.call("/homekit")[0], 200)
        _, status = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        self.assertAlmostEqual(status["power_owner"]["last_seen"], time.time(), delta=5)

    def test_wildcard_and_loopback_listeners_treat_loopback_callers_as_local(self):
        for bind in ("0.0.0.0", "127.0.0.1"):
            with self.subTest(bind=bind):
                server = ThreadingHTTPServer((bind, 0), self.server.RequestHandlerClass)
                server.by_destination = by_destination(bind)
                self.addCleanup(server.server_close)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.addCleanup(server.shutdown)
                self.url = f"http://127.0.0.1:{server.server_address[1]}"
                self.assertEqual(self.call("/homekit")[0], 200)
                _, status = self.call("/status", token=TOKEN, header="X-Adapter-Token")
                self.assertIsNone(status["power_owner"]["last_seen"])  # still serves /status
        self.assertFalse(by_destination("172.30.250.3"))

    def test_status_names_the_adapter_process(self):
        _, first = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        _, second = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        self.assertRegex(first["instance"], r"^[0-9a-f]{16}$")
        self.assertEqual(first["instance"], second["instance"])

    def test_loopback_serves_only_homekit(self):
        self.url = self.local_server()
        self.assertEqual(self.call("/status", token=TOKEN, header="X-Adapter-Token")[0], 404)
        self.assertEqual(self.call("/command", {"x": 1}, token=TOKEN,
                                   header="X-Adapter-Token")[0], 404)
        self.assertEqual(self.call("/homekit")[0], 200)

    def test_loopback_server_wiring(self):
        handler = self.server.RequestHandlerClass
        self.assertIsNone(loopback_server("127.0.0.1", 0, handler, homekit=self.power))
        # A wildcard listener already holds the port on loopback.
        self.assertIsNone(loopback_server("0.0.0.0", 0, handler, homekit=self.power))
        self.assertIsNone(loopback_server("172.30.250.3", 0, handler, homekit=None))
        server = loopback_server("172.30.250.3", 0, handler, homekit=self.power)
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.assertTrue(server.local)

    def test_a_revoked_key_stops_working_without_a_restart(self):
        _, before = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        self.assertIsNone(before["power_owner"]["last_seen"])
        self.assertEqual(self.call("/homekit")[0], 200)
        _, after = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        self.assertAlmostEqual(after["power_owner"]["last_seen"], time.time(), delta=5)
        new = "c" * 64
        stat = self.key_file.stat()
        self.key_file.write_text(new + "\n")
        os.utime(self.key_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        self.assertEqual(self.call("/homekit")[0], 403)
        headers = self.signed("GET", "/homekit", None, key=new)
        request = urllib.request.Request(self.url + "/homekit", headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=5) as response:
            data = response.read()
            self.assertEqual(response.headers["X-LCC-Response"], response_signature(
                new, headers["X-LCC-Nonce"], 200, data))

    # /homekit names every lamp by its Govee device ID.
    def test_routes_require_the_owner_credential_and_fence_the_legacy_owner(self):
        self.assertEqual(self.call("/homekit", token=TOKEN)[0], 403)
        self.assertEqual(self.call("/homekit", token=TOKEN, header="X-Adapter-Token")[0], 403)
        status, body = self.call("/homekit")
        self.assertEqual(status, 200)
        self.assertEqual(body["version"], 4)
        self.assertEqual(body["lights"][LEFT]["on"], True)
        self.assertEqual(self.call("/power-owner", {"session": "x"})[0], 404)
        status, body = self.call("/homekit", {"device": RIGHT, "on": False})
        self.assertEqual((status, body["accepted"], body["lights"][RIGHT]["on"]),
                         (200, True, False))
        self.assertEqual(self.call("/homekit", {"device": RIGHT, "on": "no"})[0], 400)
        status, body = self.call("/status", token=TOKEN, header="X-Adapter-Token")
        self.assertEqual(body["power_owner"]["authority"], "homekit")
        self.assertFalse(body["power_owner"]["lights"]["govee-right"]["requested_on"])
        self.assertNotIn(OWNER, json.dumps(body))

    def test_signed_requests_cannot_be_replayed_altered_or_replaced_by_the_token(self):
        body = json.dumps({"device": LEFT, "on": False}).encode()
        headers = self.signed("POST", "/homekit", body)
        self.assertEqual(self.call("/homekit", data=body, headers=headers)[0], 200)
        # The same capture cannot be sent again.
        self.assertEqual(self.call("/homekit", data=body, headers=headers)[0], 403)
        altered = json.dumps({"device": LEFT, "on": True}).encode()
        self.assertEqual(self.call("/homekit", data=altered,
                                   headers=self.signed("POST", "/homekit", body))[0], 403)
        stale = self.signed("POST", "/homekit", altered, issued=time.time() - 3)
        self.assertEqual(self.call("/homekit", data=altered, headers=stale)[0], 403)
        wrong = self.signed("GET", "/homekit", b"", key="c" * 64)
        self.assertEqual(self.call("/homekit", headers=wrong)[0], 403)
        self.assertEqual(self.call("/homekit", headers={"X-Power-Owner-Token": OWNER})[0], 403)
        self.assertEqual(self.call("/homekit", data=altered,
                                   headers={"X-Power-Owner-Token": OWNER})[0], 403)
        self.assertFalse(self.power.intent["govee-left"]["on"])

    def test_responses_are_signed_for_the_request_nonce(self):
        body = json.dumps({"device": LEFT, "on": False}).encode()
        headers = self.signed("POST", "/homekit", body)
        request = urllib.request.Request(self.url + "/homekit", data=body, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=5) as response:
            data = response.read()
            self.assertEqual(response.headers["X-LCC-Response"], response_signature(
                OWNER, headers["X-LCC-Nonce"], 200, data))
        try:
            opener.open(urllib.request.Request(self.url + "/homekit", headers=headers),
                        timeout=5)
        except urllib.error.HTTPError as error:
            with error:
                self.assertEqual(error.code, 403)
                self.assertIsNone(error.headers["X-LCC-Response"])
        status = opener.open(urllib.request.Request(
            self.url + "/status", headers={"X-Adapter-Token": TOKEN}), timeout=5)
        with status:
            self.assertIsNone(status.headers["X-LCC-Response"])

    def test_owner_names_are_reported_per_lamp_and_the_response_stays_signed(self):
        status, body = self.call("/homekit")
        self.assertTrue(all("name" not in lamp for lamp in body["lights"].values()))
        # Owner names are keyed by light id (Hue lamps by role); /homekit shows Govee lamps only.
        self.owner_names.update({"govee-left": "Desk left", "strip": "Not a HomeKit lamp"})
        headers = self.signed("GET", "/homekit", b"")
        request = urllib.request.Request(self.url + "/homekit", headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=5) as response:
            data = response.read()
            self.assertEqual(response.headers["X-LCC-Response"], response_signature(
                OWNER, headers["X-LCC-Nonce"], 200, data))
        lights = json.loads(data)["lights"]
        self.assertEqual(lights[LEFT]["name"], "Desk left")
        self.assertNotIn("name", lights[RIGHT])
        self.assertEqual(set(lights), {LEFT, RIGHT})
        status, body = self.call("/homekit", {"device": RIGHT, "on": False})
        self.assertEqual(body["lights"][LEFT]["name"], "Desk left")

    def test_a_signed_name_intent_renames_the_lamp_in_the_store(self):
        self.store.set("govee-left", "Old", "studio", GOVEE_LIMIT)
        self.clock[0] = 2000.0
        status, body = self.call("/homekit", {"device": LEFT, "name": "Table Lamp"})
        self.assertEqual((status, body["accepted"], body["version"]), (200, True, 4))
        entry = self.store.entry("govee-left")
        self.assertEqual((entry["name"], entry["source"], entry["changed"]),
                         ("Table Lamp", "homekit", 2000.0))

    def test_an_echoed_name_is_no_change(self):
        self.assertEqual(self.call("/homekit", {"device": LEFT, "name": "Table Lamp"})[0], 200)
        changed = self.store.entry("govee-left")["changed"]
        self.clock[0] += 50
        status, body = self.call("/homekit", {"device": LEFT, "name": "Table Lamp"})
        self.assertEqual((status, body["accepted"]), (200, True))
        self.assertEqual(self.store.entry("govee-left")["changed"], changed)

    def test_a_name_mixed_with_light_fields_is_refused(self):
        for payload in ({"device": LEFT, "name": "Lamp", "on": False},
                        {"device": LEFT, "name": ""},
                        {"device": LEFT, "name": "x" * (GOVEE_LIMIT + 1)},
                        {"device": "00:00:00:00:00:00:00:00", "name": "Lamp"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.call("/homekit", payload)[0], 400)
        self.assertIsNone(self.store.entry("govee-left"))

    def test_an_unwritable_store_refuses_the_rename_and_keeps_reading(self):
        def refuse(*args):
            raise OSError("read-only")

        self.store.set = refuse
        status, body = self.call("/homekit", {"device": LEFT, "name": "Lamp"})
        self.assertEqual((status, body), (503, {"accepted": False}))
        self.assertEqual(self.call("/homekit")[0], 200)

    def test_signature_matches_the_plugin_vector(self):
        # Same vector as tests/homebridge_plugin.test.mjs.
        self.assertEqual(
            signature("b" * 64, "POST", "/homekit", "1000.000", "c" * 32,
                      b'{"role":"left","on":true}'),
            "7f700addbd1e66dda66bc369cb670882c6e92ce71c92c587658fbf9e2b21fa64")

    def test_unconfirmed_power_returns_service_unavailable(self):
        self.lamps.ignore.add("govee-left")
        status, body = self.call("/homekit", {"device": LEFT, "on": False})
        self.assertEqual((status, body["accepted"]), (503, False))


if __name__ == "__main__":
    unittest.main()
