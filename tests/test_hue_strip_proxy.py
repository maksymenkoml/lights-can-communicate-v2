import copy
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path

from lights_can_communicate_v2_core.native_profile import NativeHueProfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from hue_strip_proxy import (  # noqa: E402
    HueStripProxy,
    NotApplied,
    PinnedHueClient,
    RefusedStatus,
    hue_payload,
)
from lamp_names import HUE_LIMIT, LampNames  # noqa: E402
from test_native_profile import PLAY_IDS, STRIP_ID, profile_data  # noqa: E402

DEVICE_ID = "a8c4e0f2-3b1d-4c6a-9e57-2d8f1b0c7a36"
DEVICE_PATH = "/clip/v2/resource/device/" + DEVICE_ID


def state():
    colors = (
        {"x": 0.1783, "y": 0.1212},
        {"x": 0.2299, "y": 0.0862},
        {"x": 0.4039, "y": 0.1914},
        {"x": 0.5402, "y": 0.4218},
        {"x": 0.474, "y": 0.4378},
    )
    return {
        "on": True,
        "bri": 198,
        "colormode": "xy",
        "gradient": {
            "points": [{"color": {"xy": xy}, "dimming": {"brightness": 78}} for xy in colors]
        },
        "_changed": ["on", "bri", "gradient"],
    }


def command(sequence=1, **values):
    return {
        "light": "hue-monitor",
        "state": state(),
        "transitiontime": 47,
        "session": "scene-session",
        "sequence": sequence,
        "issued_at": 1000.0,
        **values,
    }


class FakeHue:
    def __init__(self):
        self.profile = NativeHueProfile.from_dict(profile_data())
        self.resource_id = STRIP_ID
        self.native = {
            "id": STRIP_ID,
            "mode": "normal",
            "on": {"on": True},
            "gradient": {"points_capable": 5, "points": []},
            "dimming": {"brightness": 40},
        }
        self.writes = []

    def read(self):
        return copy.deepcopy(self.native)

    def write(self, body):
        self.writes.append(copy.deepcopy(body))


class HueStripTests(unittest.TestCase):
    def test_scene_gate_keeps_pending_target_until_video_releases_output(self):
        self.proxy.write_gate = lambda: False
        self.proxy.submit(command())
        self.assertFalse(self.proxy.process_once())
        self.assertEqual(self.client.writes, [])
        self.proxy.write_gate = lambda: True
        self.assertTrue(self.proxy.process_once())
        self.assertEqual(len(self.client.writes), 1)

    def test_center_play_halves_each_scene_brightness_and_restores_without_double_scaling(self):
        client = FakeHue()
        client.resource_id = PLAY_IDS["play-center"]
        client.native["id"] = client.resource_id
        proxy = HueStripProxy(client, "play-center", clock=lambda: 10,
                              wall_clock=lambda: 1000)
        value = {
            "on": True,
            "bri": 254,
            "colormode": "xy",
            "xy": [0.2, 0.3],
            "_changed": ["on", "bri", "xy"],
        }
        proxy.submit(command(light="play-center", state=value))
        self.assertTrue(proxy.process_once())
        self.assertEqual(client.writes[-1]["dimming"]["brightness"], 50)
        self.assertEqual(client.writes[-1]["color"]["xy"], {"x": 0.2, "y": 0.3})
        self.assertEqual(client.writes[-1]["dynamics"]["duration"], 4700)
        value.update({"bri": 127, "_changed": ["bri"]})
        proxy.submit(command(sequence=2, light="play-center", state=value))
        self.assertTrue(proxy.process_once())
        self.assertEqual(client.writes[-1]["dimming"]["brightness"], 25)
        self.assertNotIn("color", client.writes[-1])
        client.native["on"]["on"] = False
        self.assertFalse(proxy.process_once())
        client.native["on"]["on"] = True
        self.assertTrue(proxy.process_once())
        self.assertEqual(client.writes[-1]["dimming"]["brightness"], 25)
        self.assertNotIn("on", client.writes[-1])

    def test_strip_keeps_full_scene_brightness(self):
        self.proxy.submit(command(state={"on": True, "bri": 254, "_changed": ["bri"]}))
        self.assertTrue(self.proxy.process_once())
        self.assertEqual(self.client.writes[-1]["dimming"]["brightness"], 100)

    def test_confirmed_play_lights_pin_their_own_ids_without_allowing_other_hue_devices(self):
        requests = []
        selected = PLAY_IDS["play-left"]

        def request(method, path, body):
            requests.append((method, path, body))
            return {"data": [{"id": selected, "rid": selected}], "errors": []}

        config = {"bridge": "192.168.10.21", "hue_key": "test", "light": STRIP_ID}
        client = PinnedHueClient(config, requester=request, resource_id=selected,
                                 profile=NativeHueProfile.from_dict(profile_data()))
        client.read()
        client.write({"color": {"xy": {"x": 0.2, "y": 0.3}}})
        self.assertEqual({item[1] for item in requests}, {"/clip/v2/resource/light/" + selected})
        with self.assertRaises(ValueError):
            PinnedHueClient(config, resource_id="unselected-light",
                            profile=NativeHueProfile.from_dict(profile_data()))

    def test_native_power_is_a_separate_confirmed_write_for_the_pinned_light(self):
        requests, state = [], {"on": False}
        selected = PLAY_IDS["play-left"]

        def request(method, path, body):
            requests.append((method, path, body))
            if method == "PUT" and "on" in body:
                state["on"] = body["on"]["on"]
            return {"data": [{"id": selected, "rid": selected, "on": dict(state)}],
                    "errors": []}

        client = PinnedHueClient({"bridge": "192.168.10.21", "hue_key": "test"},
                                 requester=request, resource_id=selected,
                                 profile=NativeHueProfile.from_dict(profile_data()))
        proxy = HueStripProxy(client, "play-left", clock=lambda: 10, wall_clock=lambda: 1000)
        self.assertTrue(proxy.set_power(True, sleep=lambda _: None))
        self.assertEqual(requests[0], ("PUT", "/clip/v2/resource/light/" + selected,
                                       {"on": {"on": True}}))
        self.assertTrue(proxy.snapshot()["native_on"])
        self.assertTrue(proxy.restore)
        # The color path still refuses power, and only booleans switch power.
        with self.assertRaises(ValueError):
            client.write({"on": {"on": False}})
        with self.assertRaises(ValueError):
            client.power("off")

    def test_native_power_that_does_not_read_back_is_not_confirmed(self):
        client = FakeHue()
        client.power = lambda on: None
        proxy = HueStripProxy(client, "hue-monitor", clock=lambda: 10, wall_clock=lambda: 1000)
        self.assertFalse(proxy.set_power(False, attempts=3, sleep=lambda _: None))
        # Status still reports the light's actual power from the read-back.
        self.assertTrue(proxy.snapshot()["native_on"])

    def test_play_proxy_accepts_only_its_configured_light(self):
        client = FakeHue()
        client.resource_id = PLAY_IDS["play-left"]
        client.native["id"] = client.resource_id
        client.native.pop("gradient")
        proxy = HueStripProxy(client, "play-left", clock=lambda: 10,
                              wall_clock=lambda: 1000)
        value = {
            "on": True,
            "bri": 198,
            "colormode": "xy",
            "xy": [0.2, 0.3],
            "_changed": ["on", "bri", "xy"],
        }
        proxy.submit(command(light="play-left", state=value))
        self.assertTrue(proxy.process_once())
        self.assertNotIn("on", client.writes[-1])
        with self.assertRaises(ValueError):
            proxy.submit(command(sequence=2, light="play-right", state=value))

    def setUp(self):
        self.client = FakeHue()
        self.now = 10.0
        self.wall = 1000.0
        self.proxy = HueStripProxy(
            self.client, "hue-monitor", clock=lambda: self.now, wall_clock=lambda: self.wall
        )

    def test_gradient_points_and_duration_preserved_without_power_fields(self):
        body = hue_payload(state(), 47)
        self.assertEqual(len(body["gradient"]["points"]), 5)
        self.assertEqual(set(body), {"gradient", "dimming", "dynamics"})
        self.assertEqual(body["dynamics"]["duration"], 4700)
        self.assertAlmostEqual(body["dimming"]["brightness"], 198 / 254 * 100)
        self.assertTrue(all(set(point) == {"color"} for point in body["gradient"]["points"]))

    def test_brightness_only_does_not_reapply_stale_gradient(self):
        value = state()
        value["_changed"] = ["bri"]
        self.assertEqual(set(hue_payload(value, 4)), {"dimming", "dynamics"})

    def test_dynamic_gradient_uses_its_palette_brightness_without_a_static_recall(self):
        value = state()
        value["_changed"] = ["gradient"]
        value["bri"] = 254
        self.assertEqual(hue_payload(value, 47)["dimming"]["brightness"], 78)

    def test_white_temperature_does_not_reapply_stale_gradient(self):
        value = state()
        value.update({"colormode": "ct", "ct": 250, "_changed": ["ct"]})
        body = hue_payload(value, 4)
        self.assertNotIn("gradient", body)
        self.assertEqual(body["color_temperature"], {"mirek": 250})

    def test_native_off_is_not_turned_on_and_restore_uses_accepted_target(self):
        self.client.native["on"]["on"] = False
        self.proxy.submit(command())
        self.assertFalse(self.proxy.process_once())
        self.assertEqual(self.client.writes, [])
        self.wall += 20
        self.now += 20
        self.client.native["on"]["on"] = True
        self.assertTrue(self.proxy.process_once())
        self.assertNotIn("on", self.client.writes[-1])

    def test_streaming_blocks_strip_and_shared_govee_output(self):
        self.client.native["mode"] = "streaming"
        self.proxy.submit(command())
        self.assertFalse(self.proxy.process_once())
        self.assertFalse(self.proxy.govee_allowed())
        self.assertEqual(self.client.writes, [])

    def test_stale_native_snapshot_blocks_shared_output(self):
        self.proxy.process_once()
        self.assertTrue(self.proxy.govee_allowed())
        self.now += 3
        self.assertFalse(self.proxy.govee_allowed())

    def test_normal_command_is_sent_once_and_cannot_change_resource(self):
        self.proxy.submit(command())
        self.assertTrue(self.proxy.process_once())
        self.assertFalse(self.proxy.process_once())
        self.assertEqual(len(self.client.writes), 1)
        self.assertNotIn("on", self.client.writes[0])
        with self.assertRaises(ValueError):
            self.proxy.submit(command(sequence=2, light="third"))

    def test_wrong_native_resource_fails_closed(self):
        self.client.native["id"] = "another-light"
        self.proxy.submit(command())
        self.assertFalse(self.proxy.process_once())
        self.assertEqual(self.client.writes, [])
        self.assertFalse(self.proxy.govee_allowed())

    def test_replay_old_command_and_virtual_stop(self):
        self.assertTrue(self.proxy.submit(command()))
        self.assertFalse(self.proxy.submit(command()))
        self.assertTrue(self.proxy.submit(command(sequence=2, state={"on": False})))
        self.assertFalse(self.proxy.process_once())
        self.assertEqual(self.client.writes, [])

    def test_pending_gradient_survives_brightness_delta_while_native_off(self):
        self.client.native["on"]["on"] = False
        self.proxy.submit(command())
        update = state()
        update.update({"bri": 101, "_changed": ["bri"]})
        self.proxy.submit(command(sequence=2, state=update, transitiontime=4))
        self.proxy.process_once()
        self.client.native["on"]["on"] = True
        self.proxy.process_once()
        self.assertEqual(len(self.client.writes[-1]["gradient"]["points"]), 5)
        self.assertAlmostEqual(self.client.writes[-1]["dimming"]["brightness"], 101 / 254 * 100)

    def test_virtual_on_only_restores_full_color_without_a_power_write(self):
        self.proxy.submit(command())
        self.proxy.submit(command(sequence=2, state={"on": False}))
        value = state()
        value.update({"_changed": ["on"], "_color_kind": "gradient"})
        self.proxy.submit(command(sequence=3, state=value))
        self.assertTrue(self.proxy.process_once())
        self.assertIn("gradient", self.client.writes[-1])
        self.assertNotIn("on", self.client.writes[-1])

    def test_virtual_on_with_brightness_or_transition_metadata_restores_color(self):
        for changed in (["on", "transitiontime"], ["on", "bri"], ["on", "bri", "transitiontime"]):
            with self.subTest(changed=changed):
                client = FakeHue()
                proxy = HueStripProxy(client, "hue-monitor", clock=lambda: 10,
                                      wall_clock=lambda: 1000)
                proxy.submit(command(state={"on": False}))
                value = state()
                value.update({"_changed": changed, "_color_kind": "gradient"})
                proxy.submit(command(sequence=2, state=value))
                self.assertTrue(proxy.process_once())
                self.assertIn("gradient", client.writes[-1])
                self.assertNotIn("on", client.writes[-1])

    def test_new_white_mode_replaces_stored_gradient(self):
        self.proxy.submit(command())
        value = state()
        value.update({"colormode": "ct", "ct": 250, "_changed": ["ct"]})
        self.proxy.submit(command(sequence=2, state=value))
        self.proxy.process_once()
        self.assertNotIn("gradient", self.client.writes[-1])
        self.assertEqual(self.client.writes[-1]["color_temperature"], {"mirek": 250})

    def test_brightness_delta_after_applied_gradient_writes_only_dimming(self):
        self.proxy.submit(command())
        self.proxy.process_once()
        value = state()
        value.update({"bri": 101, "_changed": ["bri"]})
        self.proxy.submit(command(sequence=2, state=value))
        self.proxy.process_once()
        self.assertEqual(set(self.client.writes[-1]), {"dimming", "dynamics"})

    def test_pinned_client_rejects_other_resource_and_power_write(self):
        with self.assertRaises(ValueError):
            PinnedHueClient({"bridge": "192.168.10.21", "hue_key": "test", "light": "other"})
        # The resource is always explicit: neither the config nor a default chooses it.
        with self.assertRaises(ValueError):
            PinnedHueClient({"bridge": "192.168.10.21", "hue_key": "test", "light": STRIP_ID},
                            profile=NativeHueProfile.from_dict(profile_data()))
        requests = []

        def request(method, path, body):
            requests.append((method, path, body))
            return {"data": [{"id": STRIP_ID, "rid": STRIP_ID}], "errors": []}

        client = PinnedHueClient(
            {"bridge": "192.168.10.21", "hue_key": "test", "light": STRIP_ID}, requester=request,
            resource_id=STRIP_ID, profile=NativeHueProfile.from_dict(profile_data()),
        )
        client.read()
        client.write(hue_payload(state(), 47))
        self.assertEqual({item[1] for item in requests}, {"/clip/v2/resource/light/" + STRIP_ID})
        with self.assertRaises(ValueError):
            client.write({"on": {"on": True}})


class FakeNames:
    def __init__(self, names):
        self.value = names

    def names(self):
        return dict(self.value)

    def scale(self, light, fallback):
        return fallback


class OwnerNameTests(unittest.TestCase):
    def pinned(self, name="Hue Monitor", light_name=None, owner=True):
        """A pinned client on a fake bridge with a light and its owner device.

        ``name`` is the bridge name (the device's, which the Hue app shows); the light
        copies it unless ``light_name`` says otherwise. A write to the device name
        reaches the light too, as the bridge does; a write to the light does not reach
        the device. ``owner`` is True, False (no owner) or the owner object itself.
        """
        requests = []
        light = {"id": STRIP_ID, "metadata": {"name": light_name or name},
                 "on": {"on": True}}
        if owner is True:
            owner = {"rid": DEVICE_ID, "rtype": "device"}
        if owner:
            light["owner"] = owner
        device = {"id": DEVICE_ID, "metadata": {"name": name},
                  "services": [{"rid": STRIP_ID, "rtype": "light"}]}
        paths = {"/clip/v2/resource/light/" + STRIP_ID: light,
                 "/clip/v2/resource/device/" + DEVICE_ID: device}

        def request(method, path, body):
            requests.append((method, path, body))
            resource = paths[path]
            if method == "PUT" and "metadata" in body:
                resource["metadata"] = dict(body["metadata"])
                if resource is device:
                    light["metadata"] = dict(body["metadata"])
            return {"data": [dict(resource, rid=resource["id"])], "errors": []}

        client = PinnedHueClient(
            {"bridge": "192.168.10.21", "hue_key": "test"}, requester=request,
            resource_id=STRIP_ID, profile=NativeHueProfile.from_dict(profile_data()))
        client.fake = {"light": light, "device": device}
        return client, requests

    def test_rename_sends_only_the_name_and_refuses_unusable_names(self):
        client, requests = self.pinned()
        # The owner device is learned from a read of the light.
        with self.assertRaises(ValueError):
            client.rename("Desk strip")
        self.assertEqual(requests, [])
        client.read_owner_name()
        client.rename("Desk strip")
        self.assertEqual(requests[-1], ("PUT", DEVICE_PATH,
                                        {"metadata": {"name": "Desk strip"}}))
        for name in ("", "x" * 33, 5, None):
            with self.assertRaises(ValueError):
                client.rename(name)
        client.rename("x" * 32)
        # The color path still has no metadata or name access.
        with self.assertRaises(ValueError):
            client.write({"metadata": {"name": "Other"}})
        self.assertEqual([r[0] for r in requests], ["GET", "GET", "PUT", "PUT"])
        # The light itself is never renamed.
        self.assertNotIn("PUT", [r[0] for r in requests if r[1].endswith(STRIP_ID)])

    def test_a_store_name_is_written_to_the_owner_device(self):
        client, requests = self.pinned(name="Lightstrip 32")
        store = self.names(**{"hue-monitor": ("Hue Led Stripe 32", None)})
        self.assertTrue(self.proxy(client, store).sync_owner_name())
        self.assertEqual([r for r in requests if r[0] == "PUT"],
                         [("PUT", DEVICE_PATH, {"metadata": {"name": "Hue Led Stripe 32"}})])
        self.assertEqual(client.fake["device"]["metadata"]["name"], "Hue Led Stripe 32")
        self.assertEqual(store.entry("hue-monitor")["bridge"], "Hue Led Stripe 32")

    def test_the_bridge_name_is_read_from_the_owner_device(self):
        # The light's own name is stale; the device name is what the Hue app shows.
        client, requests = self.pinned(name="Lightstrip 27 2", light_name="Stale")
        store = self.names()
        self.assertFalse(self.proxy(client, store).sync_owner_name())
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]),
                         ("Lightstrip 27 2", "hue", "Lightstrip 27 2"))
        self.assertEqual(requests, [
            ("GET", "/clip/v2/resource/light/" + STRIP_ID, None),
            ("GET", DEVICE_PATH, None)])

    def test_a_light_without_a_device_owner_fails_the_pass_without_writing(self):
        for owner in (False, {"rid": DEVICE_ID, "rtype": "room"},
                      {"rid": DEVICE_ID}, {"rtype": "device"}, {"rid": 5, "rtype": "device"},
                      {"rid": "../light/x", "rtype": "device"}, "device"):
            clock = [10.0]
            client, requests = self.pinned(name="A", owner=owner)
            store = self.names(**{"hue-monitor": ("Desk", "A")})
            proxy = self.proxy(client, store, clock=lambda: clock[0])
            self.assertFalse(proxy.sync_owner_name(), owner)
            self.assertEqual([r[0] for r in requests], ["GET"], owner)
            self.assertEqual(store.entry("hue-monitor")["name"], "Desk")
            # The pass went to the back-off: no new read before the pause ends.
            self.assertFalse(proxy.sync_owner_name())
            self.assertEqual(len(requests), 1)
            with self.assertRaises(ValueError):
                client.rename("Desk")
            self.assertNotIn("PUT", [r[0] for r in requests])

    def names(self, **entries):
        """A real name store in a temporary directory; ``entries`` maps light to a dict."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = LampNames(Path(directory.name) / "lamp-names.json")
        for light, (name, bridge) in entries.items():
            if name is not None:
                store.set(light, name, "studio", HUE_LIMIT)
            if bridge is not None:
                store.set_bridge(light, bridge)
        return store

    def proxy(self, client, store, clock=lambda: 10):
        return HueStripProxy(client, "hue-monitor", names_store=store, clock=clock)

    def test_a_proxy_without_a_name_store_does_nothing(self):
        client, requests = self.pinned()
        self.assertFalse(HueStripProxy(
            client, "hue-monitor", layout_store=FakeNames({"hue-monitor": "Desk strip"}),
            clock=lambda: 10).sync_owner_name())
        self.assertEqual(requests, [])

    def shared_device(self, services, names):
        """Pinned clients for lights on one fake device; ``names`` maps light id to name.

        Writes to a light change only that light; a write to the device name would
        reach every light on it, as the bridge copies it. ``services`` are the device's.
        """
        requests = []
        lights = {rid: {"id": rid, "metadata": {"name": name}, "on": {"on": True},
                        "owner": {"rid": DEVICE_ID, "rtype": "device"}}
                  for rid, name in names.items()}
        device = {"id": DEVICE_ID, "metadata": {"name": "Fixture"}, "services": services}
        paths = {"/clip/v2/resource/light/" + rid: light for rid, light in lights.items()}
        paths[DEVICE_PATH] = device

        def request(method, path, body):
            requests.append((method, path, body))
            resource = paths[path]
            if method == "PUT" and "metadata" in body:
                resource["metadata"] = dict(body["metadata"])
                if resource is device:
                    for light in lights.values():
                        light["metadata"] = dict(body["metadata"])
            return {"data": [dict(resource, rid=resource["id"])], "errors": []}

        clients = {rid: PinnedHueClient(
            {"bridge": "192.168.10.21", "hue_key": "test"}, requester=request,
            resource_id=rid, profile=NativeHueProfile.from_dict(profile_data()))
            for rid in names}
        return clients, lights, device, requests

    def test_a_device_with_two_lights_keeps_names_on_the_lights(self):
        left = PLAY_IDS["play-left"]
        clients, lights, device, requests = self.shared_device(
            [{"rid": STRIP_ID, "rtype": "light"}, {"rid": left, "rtype": "light"},
             {"rid": "c3333333-3333-4333-8333-333333333333", "rtype": "zigbee_connectivity"}],
            {STRIP_ID: "Strip one", left: "Strip two"})
        store = self.names()
        clock = [10.0]
        proxies = {
            STRIP_ID: HueStripProxy(clients[STRIP_ID], "hue-monitor", names_store=store,
                                    clock=lambda: clock[0]),
            left: HueStripProxy(clients[left], "play-left", names_store=store,
                                clock=lambda: clock[0])}

        def passes(count=4):
            for _ in range(count):
                clock[0] += 11
                for proxy in proxies.values():
                    proxy.sync_owner_name()

        def names():
            return (store.entry("hue-monitor")["name"], store.entry("play-left")["name"])

        passes()
        # Each lamp took its own light's name, not the shared device's.
        self.assertEqual(names(), ("Strip one", "Strip two"))
        # A store rename is written to that light only.
        store.set("hue-monitor", "Desk one", "studio", HUE_LIMIT)
        passes()
        self.assertEqual(names(), ("Desk one", "Strip two"))
        self.assertEqual((lights[STRIP_ID]["metadata"]["name"],
                          lights[left]["metadata"]["name"]), ("Desk one", "Strip two"))
        # A Hue app rename of one light changes only that lamp's store name.
        lights[left]["metadata"] = {"name": "Shelf two"}
        passes()
        self.assertEqual(names(), ("Desk one", "Shelf two"))
        self.assertEqual(lights[STRIP_ID]["metadata"]["name"], "Desk one")
        # The device is only read, its name is never written, and no light is PUT but
        # with its own name path.
        self.assertEqual(device["metadata"]["name"], "Fixture")
        self.assertEqual([r for r in requests if r[0] == "PUT" and r[1] == DEVICE_PATH], [])
        self.assertEqual(
            [(r[1], r[2]) for r in requests if r[0] == "PUT"],
            [("/clip/v2/resource/light/" + STRIP_ID, {"metadata": {"name": "Desk one"}})])
        self.assertEqual(clients[STRIP_ID].name_target, "light")

    def test_a_device_whose_only_light_is_another_is_not_renamed(self):
        left = PLAY_IDS["play-left"]
        for services in ([{"rid": left, "rtype": "light"}], [], None,
                         [{"rid": STRIP_ID, "rtype": "motion"}],
                         [{"rid": STRIP_ID, "rtype": "light"},
                          {"rid": STRIP_ID, "rtype": "light"}]):
            clients, lights, device, requests = self.shared_device(
                services, {STRIP_ID: "Strip one"})
            if services is None:
                del device["services"]
            client = clients[STRIP_ID]
            self.assertEqual(client.read_owner_name(), "Strip one", services)
            client.rename("Desk")
            self.assertEqual(requests[-1], (
                "PUT", "/clip/v2/resource/light/" + STRIP_ID, {"metadata": {"name": "Desk"}}))
            self.assertEqual(device["metadata"]["name"], "Fixture", services)
            self.assertNotIn(("PUT", DEVICE_PATH), [r[:2] for r in requests], services)

    def test_a_device_with_only_this_light_is_read_and_renamed_as_the_device(self):
        clients, lights, device, requests = self.shared_device(
            [{"rid": STRIP_ID, "rtype": "light"},
             {"rid": "c3333333-3333-4333-8333-333333333333", "rtype": "zigbee_connectivity"}],
            {STRIP_ID: "Stale"})
        client = clients[STRIP_ID]
        self.assertEqual(client.read_owner_name(), "Fixture")
        client.rename("Desk")
        self.assertEqual(requests[-1], ("PUT", DEVICE_PATH, {"metadata": {"name": "Desk"}}))
        self.assertEqual(device["metadata"]["name"], "Desk")

    def test_the_name_target_follows_the_last_read(self):
        left = PLAY_IDS["play-left"]
        clients, lights, device, requests = self.shared_device(
            [{"rid": STRIP_ID, "rtype": "light"}], {STRIP_ID: "Strip one"})
        client = clients[STRIP_ID]
        client.read_owner_name()
        self.assertEqual(client.name_target, "device")
        device["services"].append({"rid": left, "rtype": "light"})
        client.read_owner_name()
        client.rename("Desk")
        self.assertEqual(requests[-1][1], "/clip/v2/resource/light/" + STRIP_ID)
        # A failed read leaves no target behind.
        device["id"] = "other"
        with self.assertRaises(ValueError):
            client.read_owner_name()
        with self.assertRaises(ValueError):
            client.rename("Desk")

    def test_a_hue_lamp_without_an_entry_is_seeded_from_the_bridge(self):
        client, requests = self.pinned(name="Lightstrip 27")
        store = self.names()
        self.assertFalse(self.proxy(client, store).sync_owner_name())
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]),
                         ("Lightstrip 27", "hue", "Lightstrip 27"))
        self.assertIs(entry["seeded"], True)
        self.assertEqual([r[0] for r in requests], ["GET", "GET"])

    def test_a_name_stored_while_the_bridge_was_read_is_not_overwritten(self):
        client, requests = self.pinned(name="Lightstrip 27")
        store = self.names()
        self.assertIsNone(store.entry("hue-monitor"))
        read = client.read

        def read_then_store_a_virtual_name():
            result = read()
            # The gateway stores the owner's virtual name while the bridge is read.
            LampNames(store.path).set("hue-monitor", "Hue Led Stripe 27", "virtual",
                                      HUE_LIMIT)
            return result

        client.read = read_then_store_a_virtual_name
        proxy = self.proxy(client, store)
        self.assertFalse(proxy.sync_owner_name())
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]),
                         ("Hue Led Stripe 27", "virtual", "Lightstrip 27"))
        self.assertNotIn("seeded", entry)
        self.assertEqual([r[0] for r in requests], ["GET", "GET"])
        client.read = read
        self.assertTrue(proxy.sync_owner_name())
        self.assertEqual(requests[-1][2], {"metadata": {"name": "Hue Led Stripe 27"}})
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]),
                         ("Hue Led Stripe 27", "virtual", "Hue Led Stripe 27"))

    def test_a_hue_app_rename_becomes_a_store_change(self):
        client, requests = self.pinned(name="B")
        store = self.names(**{"hue-monitor": ("A", "A")})
        self.assertFalse(self.proxy(client, store).sync_owner_name())
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]), ("B", "hue", "B"))
        self.assertNotIn("seeded", entry)
        self.assertEqual([r[0] for r in requests], ["GET", "GET"])

    def test_a_store_change_is_written_to_the_bridge_once(self):
        clock = [10.0]
        client, requests = self.pinned(name="A")
        store = self.names(**{"hue-monitor": ("Desk", "A")})
        proxy = self.proxy(client, store, clock=lambda: clock[0])
        writes = lambda: [r for r in requests if r[0] == "PUT"]  # noqa: E731
        self.assertTrue(proxy.sync_owner_name())
        self.assertEqual([r[2] for r in writes()], [{"metadata": {"name": "Desk"}}])
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]),
                         ("Desk", "studio", "Desk"))
        self.assertNotIn("pending", entry)
        # The echo of our own write and the polls after it change and write nothing.
        for _ in range(3):
            clock[0] += 11
            self.assertFalse(proxy.sync_owner_name())
        self.assertEqual(len(writes()), 1)
        self.assertEqual(store.entry("hue-monitor")["source"], "studio")

    def test_a_refused_write_does_not_hide_a_later_hue_app_rename(self):
        for answer in (RefusedStatus("HTTP 403"), {"errors": [{"description": "no"}], "data": []}):
            with self.subTest(answer=answer):
                clock = [10.0]
                client, _ = self.pinned(name="A")
                store = self.names(**{"hue-monitor": ("B", "A")})
                proxy = self.proxy(client, store, clock=lambda: clock[0])
                requester = client.requester

                def refuse(method, path, body, answer=answer, requester=requester):
                    if method != "PUT":
                        return requester(method, path, body)
                    if isinstance(answer, Exception):
                        raise answer
                    return answer

                client.requester = refuse
                self.assertFalse(proxy.sync_owner_name())
                self.assertNotIn("pending", store.entry("hue-monitor"))
                client.requester = requester
                # Light Studio moves on to C, then the owner types B in the Hue app.
                store.set("hue-monitor", "C", "studio", HUE_LIMIT)
                client.fake["device"]["metadata"]["name"] = "B"
                clock[0] += 31
                proxy.sync_owner_name()
                entry = store.entry("hue-monitor")
                self.assertEqual((entry["name"], entry["source"]), ("B", "hue"))

    def test_a_write_without_an_answer_stays_pending(self):
        client, _ = self.pinned(name="A")
        store = self.names(**{"hue-monitor": ("B", "A")})
        requester = client.requester

        def lost(method, path, body):
            if method == "PUT":
                raise OSError("no answer")
            return requester(method, path, body)

        client.requester = lost
        self.assertFalse(self.proxy(client, store).sync_owner_name())
        self.assertEqual(store.entry("hue-monitor")["pending"], "B")

    def test_an_interrupted_write_is_not_taken_for_a_hue_app_rename(self):
        clock = [10.0]
        client, requests = self.pinned(name="A")
        store = self.names(**{"hue-monitor": ("B", "A")})
        proxy = self.proxy(client, store, clock=lambda: clock[0])

        def stopped(*args):
            raise OSError("stopped before the record")

        # B reaches the bridge, but the record of it does not reach the store.
        store.set_bridge = stopped
        self.assertFalse(proxy.sync_owner_name())
        del store.set_bridge
        self.assertEqual(client.fake["device"]["metadata"]["name"], "B")
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["bridge"], entry["pending"]), ("A", "B"))
        # A Light Studio rename arrives before the next pass.
        LampNames(store.path).set("hue-monitor", "C", "studio", HUE_LIMIT)
        for _ in range(3):
            clock[0] += 31
            proxy.sync_owner_name()
        entry = store.entry("hue-monitor")
        self.assertEqual((entry["name"], entry["source"], entry["bridge"]),
                         ("C", "studio", "C"))
        self.assertNotIn("pending", entry)
        self.assertEqual(client.fake["device"]["metadata"]["name"], "C")
        self.assertEqual([r[2] for r in requests if r[0] == "PUT"],
                         [{"metadata": {"name": "B"}}, {"metadata": {"name": "C"}}])

    def test_a_store_change_is_written_without_waiting_for_the_poll(self):
        client, requests = self.pinned(name="A")
        store = self.names(**{"hue-monitor": ("A", "A")})
        proxy = self.proxy(client, store)
        self.assertFalse(proxy.sync_owner_name())
        self.assertFalse(proxy.sync_owner_name())
        self.assertEqual([r[0] for r in requests], ["GET", "GET"])
        store.set("hue-monitor", "Monitor bar", "homekit", HUE_LIMIT)
        self.assertTrue(proxy.sync_owner_name())
        self.assertEqual(requests[-1][2], {"metadata": {"name": "Monitor bar"}})
        self.assertEqual(store.entry("hue-monitor")["bridge"], "Monitor bar")

    def test_a_rename_made_while_stopped_wins_on_start(self):
        client, requests = self.pinned(name="New")
        store = self.names(**{"hue-monitor": ("Old", "Old")})
        self.assertFalse(self.proxy(client, store).sync_owner_name())
        self.assertEqual(store.entry("hue-monitor")["name"], "New")
        self.assertEqual([r[0] for r in requests], ["GET", "GET"])

    def test_a_store_name_without_a_bridge_record_is_written_on_start(self):
        client, requests = self.pinned(name="Hue Monitor")
        store = self.names(**{"hue-monitor": ("Desk strip", None)})
        self.assertTrue(self.proxy(client, store).sync_owner_name())
        self.assertEqual(requests[-1][2], {"metadata": {"name": "Desk strip"}})
        self.assertEqual(store.entry("hue-monitor")["bridge"], "Desk strip")

    def test_a_light_that_already_has_the_name_is_not_written(self):
        client, requests = self.pinned(name="Desk strip")
        store = self.names(**{"hue-monitor": ("Desk strip", None)})
        proxy = self.proxy(client, store)
        self.assertFalse(proxy.sync_owner_name())
        self.assertEqual([r[0] for r in requests], ["GET", "GET"])
        self.assertEqual(store.entry("hue-monitor")["bridge"], "Desk strip")
        self.assertFalse(proxy.sync_owner_name())
        self.assertEqual(len(requests), 2)

    def test_an_invalid_bridge_name_changes_nothing(self):
        for bad in ("", "   ", "x" * 33, "bad\x07name"):
            client, requests = self.pinned(name=bad)
            store = self.names(**{"hue-monitor": ("Desk", "Desk")})
            self.assertFalse(self.proxy(client, store).sync_owner_name())
            self.assertEqual([r[0] for r in requests], ["GET", "GET"])
            entry = store.entry("hue-monitor")
            self.assertEqual((entry["name"], entry["bridge"]), ("Desk", "Desk"))
            empty = self.names()
            client, requests = self.pinned(name=bad)
            self.assertFalse(self.proxy(client, empty).sync_owner_name())
            self.assertIsNone(empty.entry("hue-monitor"))

    def test_the_bridge_is_read_at_most_every_poll_interval(self):
        clock = [10.0]
        client, requests = self.pinned(name="Desk")
        store = self.names(**{"hue-monitor": ("Desk", "Desk")})
        proxy = self.proxy(client, store, clock=lambda: clock[0])
        for _ in range(4):
            proxy.sync_owner_name()
        self.assertEqual(len(requests), 2)
        clock[0] += 10
        proxy.sync_owner_name()
        self.assertEqual(len(requests), 4)

    def test_a_failed_name_write_is_retried_only_after_the_pause(self):
        clock = [10.0]
        calls = []

        class Broken(FakeHue):
            def read_owner_name(self):
                calls.append("read")
                raise OSError("bridge unreachable")

        proxy = self.proxy(Broken(), self.names(**{"hue-monitor": ("Desk strip", None)}),
                           clock=lambda: clock[0])
        self.assertFalse(proxy.sync_owner_name())
        self.assertFalse(proxy.sync_owner_name())
        self.assertEqual(calls, ["read"])
        clock[0] += 31
        proxy.sync_owner_name()
        self.assertEqual(calls, ["read", "read"])

    def test_a_failed_rename_is_retried_and_a_store_error_never_raises(self):
        clock = [10.0]
        client, requests = self.pinned(name="A")
        store = self.names(**{"hue-monitor": ("Desk", "A")})
        proxy = self.proxy(client, store, clock=lambda: clock[0])
        original = client.rename
        client.rename = lambda name: (_ for _ in ()).throw(OSError("down"))
        self.assertFalse(proxy.sync_owner_name())
        client.rename = original
        self.assertFalse(proxy.sync_owner_name())
        clock[0] += 31
        self.assertTrue(proxy.sync_owner_name())
        self.assertEqual(requests[-1][2], {"metadata": {"name": "Desk"}})

        def broken(*args):
            raise OSError("unreadable")

        seeded = self.names()
        seeded.set_bridge = broken
        client2, _ = self.pinned(name="Seeded")
        self.assertFalse(self.proxy(client2, seeded).sync_owner_name())


class FakeResponse:
    def __init__(self, status, body, will_close=False):
        self.status, self.body, self.will_close = status, body, will_close

    def read(self):
        return json.dumps(self.body).encode()


class FakeConnection:
    """One bridge connection; ``failures`` raise on the next requests in turn."""

    def __init__(self, log, failures=(), responses=()):
        self.log, self.failures, self.responses = log, list(failures), list(responses)
        self.closed = False
        self.pending = None

    def request(self, method, path, body=None, headers=None):
        if self.failures:
            raise self.failures.pop(0)
        self.log.append((self, method, path, None if body is None else json.loads(body),
                         headers["hue-application-key"]))
        self.pending = self.responses.pop(0) if self.responses else FakeResponse(
            200, {"data": [{"id": STRIP_ID, "rid": STRIP_ID}], "errors": []})

    def getresponse(self):
        return self.pending

    def close(self):
        self.closed = True


class KeptAliveClientTests(unittest.TestCase):
    def client(self, *connections):
        made = []

        def factory():
            made.append(connections[len(made)])
            return made[-1]

        client = PinnedHueClient(
            {"bridge": "192.168.10.21", "hue_key": "test", "light": STRIP_ID},
            resource_id=STRIP_ID, profile=NativeHueProfile.from_dict(profile_data()),
            connection_factory=factory)
        return client, made

    def test_requests_reuse_one_connection(self):
        log = []
        client, made = self.client(FakeConnection(log))
        client.read()
        client.power(True)
        client.read()
        self.assertEqual(len(made), 1)
        self.assertEqual([entry[1:4] for entry in log], [
            ("GET", "/clip/v2/resource/light/" + STRIP_ID, None),
            ("PUT", "/clip/v2/resource/light/" + STRIP_ID, {"on": {"on": True}}),
            ("GET", "/clip/v2/resource/light/" + STRIP_ID, None),
        ])
        self.assertEqual({entry[4] for entry in log}, {"test"})

    def test_only_a_refusal_of_the_first_attempt_means_nothing_was_applied(self):
        refusals = (FakeResponse(403, {}), FakeResponse(200, {"errors": [{}], "data": []}))
        for refusal in refusals:
            for lost in (False, True):
                with self.subTest(status=refusal.status, lost=lost):
                    log = []
                    client, _ = self.client(FakeConnection(log, responses=[refusal]))
                    if lost:
                        # The bridge may have taken the write before it closed this one.
                        client.connection = FakeConnection(
                            log, failures=[http.client.RemoteDisconnected("no answer")])
                    with self.assertRaises((OSError, ValueError)) as caught:
                        client.request("PUT", client.path, {"metadata": {"name": "B"}})
                    self.assertIs(isinstance(caught.exception, NotApplied), not lost)

    def test_a_connection_the_bridge_closed_while_idle_is_replaced_once(self):
        log = []
        stale = FakeConnection(log, failures=[http.client.RemoteDisconnected("idle")])
        fresh = FakeConnection(log)
        client, made = self.client(fresh)
        client.connection = stale
        client.power(False)
        self.assertTrue(stale.closed)
        self.assertEqual(made, [fresh])
        self.assertEqual([entry[0] for entry in log], [fresh])

    def test_a_new_connection_that_fails_is_not_retried(self):
        failing = FakeConnection([], failures=[ConnectionResetError("reset")])
        client, made = self.client(failing)
        with self.assertRaises(ConnectionResetError):
            client.read()
        self.assertTrue(failing.closed)
        self.assertIsNone(client.connection)
        self.assertEqual(len(made), 1)

    def test_a_timeout_drops_the_connection_without_sending_again(self):
        log = []
        slow = FakeConnection(log, failures=[TimeoutError("timed out")])
        client, made = self.client(FakeConnection(log))
        client.connection = slow
        with self.assertRaises(TimeoutError):
            client.power(True)
        self.assertTrue(slow.closed)
        self.assertIsNone(client.connection)
        self.assertEqual((log, made), ([], []))

    def test_http_errors_and_bridge_close_requests_are_honoured(self):
        log = []
        connection = FakeConnection(log, responses=[
            FakeResponse(403, {"errors": [{"description": "unauthorized"}]}),
            FakeResponse(200, {"data": [{"id": STRIP_ID}], "errors": []}, will_close=True),
        ])
        client, made = self.client(connection)
        with self.assertRaises(OSError):
            client.read()
        self.assertIs(client.connection, connection)
        client.read()
        self.assertTrue(connection.closed)
        self.assertIsNone(client.connection)

    def test_the_client_refuses_any_other_device_path_or_body(self):
        light_answer = FakeResponse(200, {"data": [{
            "id": STRIP_ID, "owner": {"rid": DEVICE_ID, "rtype": "device"}}], "errors": []})
        device_answer = FakeResponse(200, {"data": [{
            "id": DEVICE_ID, "rid": DEVICE_ID, "metadata": {"name": "Desk"}}], "errors": []})
        log = []
        client, made = self.client(FakeConnection(log, responses=[light_answer]))
        # Before a light GET no device path is known.
        with self.assertRaises(ValueError):
            client.request("GET", DEVICE_PATH, None)
        self.assertEqual(made, [])
        client.read()
        self.assertEqual(len(log), 1)
        other = "/clip/v2/resource/device/" + STRIP_ID
        name = {"metadata": {"name": "Desk"}}
        for method, path, body in (
            ("GET", other, None),
            ("PUT", other, name),
            ("GET", DEVICE_PATH + "/x", None),
            ("GET", DEVICE_PATH + "?a=1", None),
            ("GET", "/clip/v2/resource/device", None),
            ("GET", "/clip/v2/resource/room/" + DEVICE_ID, None),
            ("DELETE", DEVICE_PATH, None),
            ("POST", DEVICE_PATH, name),
            ("PUT", DEVICE_PATH, None),
            ("PUT", DEVICE_PATH, {}),
            ("PUT", DEVICE_PATH, {"metadata": {}}),
            ("PUT", DEVICE_PATH, {"metadata": {"name": 5}}),
            ("PUT", DEVICE_PATH, {"metadata": {"name": "Desk", "archetype": "x"}}),
            ("PUT", DEVICE_PATH, {"metadata": {"name": "Desk"}, "identify": {}}),
            ("PUT", DEVICE_PATH, {"identify": {"action": "identify"}}),
            ("PUT", DEVICE_PATH, {"metadata": "Desk"}),
            ("PUT", DEVICE_PATH, [name]),
        ):
            with self.assertRaises(ValueError, msg=(method, path, body)):
                client.request(method, path, body)
        self.assertEqual(len(log), 1)
        # The pinned device itself is reachable by exactly these two requests.
        connection = client.connection
        connection.responses = [device_answer, device_answer]
        client.request("GET", DEVICE_PATH, None)
        client.request("PUT", DEVICE_PATH, name)
        self.assertEqual([entry[1:4] for entry in log][1:], [
            ("GET", DEVICE_PATH, None), ("PUT", DEVICE_PATH, name)])

    def test_the_owner_comes_only_from_a_device_owner_of_the_light(self):
        for owner in (None, {"rid": DEVICE_ID, "rtype": "room"}, {"rid": DEVICE_ID},
                      {"rid": "../light/x", "rtype": "device"}):
            light = {"id": STRIP_ID}
            if owner is not None:
                light["owner"] = owner
            client, made = self.client(FakeConnection([], responses=[FakeResponse(
                200, {"data": [light], "errors": []})]))
            client.read()
            with self.assertRaises(ValueError):
                client.request("GET", DEVICE_PATH, None)

    def test_the_pinned_path_is_still_enforced(self):
        client, made = self.client(FakeConnection([]))
        with self.assertRaises(ValueError):
            client.request("GET", "/clip/v2/resource/light/other", None)
        self.assertEqual(made, [])


if __name__ == "__main__":
    unittest.main()


class SceneScale:
    """A layout store that only corrects the scene brightness."""

    def __init__(self, value):
        self.value = value

    def scale(self, light, fallback):
        return self.value

    scene_scale = scale

    def layout_for(self, light):
        return {}


class CalibrationRestoreTests(unittest.TestCase):
    def proxy(self, light="hue-monitor", store=None):
        client = FakeHue()
        if light != "hue-monitor":
            client.resource_id = PLAY_IDS[light]
            client.native["id"] = client.resource_id
        proxy = HueStripProxy(client, light, layout_store=store, clock=lambda: 10,
                              wall_clock=lambda: 1000)
        return client, proxy

    def calibrate(self, client, proxy):
        """Read the light, remember it, then write test colours past the proxy."""
        self.assertFalse(proxy.process_once())
        proxy.remember_light()
        client.native["dimming"]["brightness"] = 2
        client.native["color"] = {"xy": {"x": 0.31, "y": 0.33}}
        self.assertFalse(proxy.process_once(), "a session writes past the proxy")
        proxy.restore_scene()
        self.assertTrue(proxy.process_once())
        return client.writes[-1]

    def test_a_light_without_a_scene_of_its_own_gets_back_its_colour_and_brightness(self):
        client, proxy = self.proxy("play-center", SceneScale(0.3))
        client.native.update(dimming={"brightness": 60},
                             color={"xy": {"x": 0.5, "y": 0.4}},
                             color_temperature={"mirek": None, "mirek_valid": False},
                             gradient={"points_capable": 0, "points": []})
        body = self.calibrate(client, proxy)
        self.assertEqual(body["color"], {"xy": {"x": 0.5, "y": 0.4}})
        self.assertAlmostEqual(body["dimming"]["brightness"], 60)
        self.assertNotIn("on", body, "a restore never switches the light")

    def test_a_white_light_gets_back_its_temperature(self):
        client, proxy = self.proxy()
        client.native.update(dimming={"brightness": 80},
                             color_temperature={"mirek": 250, "mirek_valid": True})
        body = self.calibrate(client, proxy)
        self.assertEqual(body["color_temperature"], {"mirek": 250})
        self.assertNotIn("color", body)
        self.assertEqual(body["dimming"], {"brightness": 80})

    def test_a_gradient_light_gets_back_its_points(self):
        client, proxy = self.proxy()
        points = [{"color": {"xy": {"x": 0.2, "y": 0.3}}}, {"color": {"xy": {"x": 0.6, "y": 0.3}}}]
        client.native.update(gradient={"points_capable": 5, "points": copy.deepcopy(points)})
        body = self.calibrate(client, proxy)
        self.assertEqual(body["gradient"]["points"], points)

    def test_a_scene_that_came_through_the_proxy_wins_over_the_remembered_light(self):
        client, proxy = self.proxy()
        proxy.submit(command(state={"on": True, "bri": 127, "xy": [0.4, 0.4], "colormode": "xy",
                                    "_changed": ["bri", "xy"]}))
        self.assertTrue(proxy.process_once())
        body = self.calibrate(client, proxy)
        self.assertEqual(body["color"], {"xy": {"x": 0.4, "y": 0.4}})

    def test_the_remembered_light_is_used_once(self):
        client, proxy = self.proxy()
        self.calibrate(client, proxy)
        self.assertIsNone(proxy.remembered)
