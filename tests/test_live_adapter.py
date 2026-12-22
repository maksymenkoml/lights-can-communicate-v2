import copy
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import govee_sections as sections  # noqa: E402
import live_adapter as adapter  # noqa: E402
from registry_files import write_registry  # noqa: E402

LEFT = "AA:AA:AA:AA:AA:AA:AA:AA"
RIGHT = "BB:BB:BB:BB:BB:BB:BB:BB"


def targets():
    return [
        {"light": "govee-left", "device": LEFT, "ip": "192.168.10.50", "brightness_scale": 0.65},
        {"light": "govee-right", "device": RIGHT, "ip": "192.168.10.51", "brightness_scale": 0.65},
    ]


def command(sequence=1, xy=(0.7, 0.299), **values):
    return {
        "light": "govee-left",
        "session": "probe-session",
        "sequence": sequence,
        "issued_at": 1000.0,
        "transitiontime": 20,
        "state": {"on": True, "bri": 254, "colormode": "xy", "xy": list(xy)},
        **values,
    }


def lit_colours(zones):
    return tuple(name for name in sections.COLOUR_ZONES if zones[name]["on"])


class LiveAdapterTests(unittest.TestCase):
    def test_http_routes_each_confirmed_hue_play_light_and_rejects_unknown_light(self):
        from hue_strip_proxy import HueStripProxy
        from test_hue_strip_proxy import FakeHue
        from test_native_profile import PLAY_IDS

        proxies = {}
        for light, resource in PLAY_IDS.items():
            client = FakeHue()
            client.resource_id = resource
            client.native["id"] = resource
            proxies[light] = HueStripProxy(client, light, wall_clock=lambda: 1000)
        from entertainment_stream import VideoLease
        from test_entertainment_stream import envelope

        lease = VideoLease(wall_clock=lambda: 1000)
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            adapter.handler_for(
                self.controller, "test", hue_proxies=proxies, video_output=lease
            ),
        )
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            url = "http://127.0.0.1:" + str(server.server_port)
            request = urllib.request.Request(
                url + "/stream",
                data=json.dumps(envelope()).encode(),
                headers={"X-Adapter-Token": "test"},
                method="POST",
            )
            with opener.open(request) as response:
                self.assertTrue(json.load(response)["accepted"])
            self.assertTrue(lease.active())
            for light in PLAY_IDS:
                request = urllib.request.Request(
                    url + "/command",
                    data=json.dumps(command(light=light)).encode(),
                    headers={"X-Adapter-Token": "test"},
                    method="POST",
                )
                with opener.open(request) as response:
                    self.assertTrue(json.load(response)["accepted"])
                self.assertIsNotNone(proxies[light].desired)
            # An unknown light and an old role name are both refused.
            for light in ("other_hue", "hue_left"):
                request = urllib.request.Request(
                    url + "/command",
                    data=json.dumps(command(light=light)).encode(),
                    headers={"X-Adapter-Token": "test"},
                    method="POST",
                )
                with self.subTest(light=light), \
                        self.assertRaises(urllib.error.HTTPError) as rejected:
                    opener.open(request)
                rejected.exception.close()
                self.assertEqual(rejected.exception.code, 400)
            request = urllib.request.Request(url + "/status", headers={"X-Adapter-Token": "test"})
            with opener.open(request) as response:
                status = json.load(response)
            self.assertEqual(set(status["hue"]), set(PLAY_IDS))
            self.assertNotIn("hue_play", status)
            self.assertNotIn("hue_strip", status)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_adapter_main_loads_registry(self):
        # The registry yields the targets the old targets file did, in order.
        class BeforeServer(Exception):
            pass

        captured = []
        constructor = adapter.GoveeController

        def capture(*args, **kwargs):
            result = constructor(*args, **kwargs)
            captured.extend(copy.deepcopy(result.targets))
            return result

        with TemporaryDirectory(prefix="tmp_adapter_registry_") as directory:
            folder = Path(directory)
            write_registry(folder, targets())
            (folder / "token").write_text("a" * 48)
            with (
                patch.object(adapter, "GoveeController", side_effect=capture),
                patch.object(adapter, "ThreadingHTTPServer", side_effect=BeforeServer),
                self.assertRaises(BeforeServer),
            ):
                adapter.main(["--registry", str(folder / "lights.json"),
                              "--token-file", str(folder / "token")])
        self.assertEqual(
            captured, [{**target, "segment_count": 0} for target in targets()])

    def test_owner_hold_prevents_adapter_start_before_any_network_setup(self):
        with TemporaryDirectory(prefix="tmp_adapter_hold_") as directory:
            folder = Path(directory)
            (folder / "live-output-hold").write_text("Owner is sleeping")
            with (
                patch(
                    "sys.argv",
                    [
                        "live_adapter.py",
                        "--registry",
                        str(folder / "missing-lights.json"),
                        "--token-file",
                        str(folder / "token"),
                    ],
                ),
                self.assertRaisesRegex(SystemExit, "hold"),
            ):
                adapter.main()

    def setUp(self):
        self.now = 0.0
        self.sent = []
        self.controller = adapter.GoveeController(
            targets(), sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000.0
        )
        self.controller.update_statuses(
            {
                LEFT: (
                    {
                        "onOff": 1,
                        "brightness": 65,
                        "color": {"r": 255, "g": 0, "b": 0},
                        "colorTemInKelvin": 0,
                    },
                    0.0,
                ),
                RIGHT: (
                    {
                        "onOff": 1,
                        "brightness": 65,
                        "color": {"r": 0, "g": 0, "b": 255},
                        "colorTemInKelvin": 0,
                    },
                    0.0,
                ),
            }
        )

    def send(self, device, name, data):
        self.sent.append((device["device"], name, copy.deepcopy(data)))
        return True

    def sectioned(self, zones):
        controller = adapter.GoveeController(
            targets(), sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000.0,
            sections=lambda light: lit_colours(zones) if light == "govee-left" else None)
        controller.update_statuses(self.controller.statuses)
        return controller

    def test_sectioned_lamp_gets_section_frames(self):
        zones = sections.default_zones()
        controller = self.sectioned(zones)
        controller.submit(command(state={"on": True, "bri": 254, "colormode": "rgb",
                                         "rgb": [10, 20, 30]}, transitiontime=0))
        controller.render()
        target = controller.target("govee-left")
        self.assertEqual(target["rgb"], (10, 20, 30))
        left = [(name, data) for device, name, data in self.sent if device == LEFT]
        self.assertEqual(left, [("ptReal", sections.command(sections.paint(
            lit_colours(zones), target["rgb"], None, target["brightness"])))])
        self.assertEqual(len(left[0][1]["command"]), 4)
        right = [name for device, name, _ in self.sent if device == RIGHT]
        self.assertNotIn("ptReal", right)

    def test_sectioned_lamp_with_only_lower_lit_gets_nothing(self):
        zones = sections.default_zones()
        sections.turn_off(zones, "top")
        sections.turn_off(zones, "ring")
        sections.turn_on(zones, "lower")
        controller = self.sectioned(zones)
        controller.submit(command(state={"on": True, "bri": 254, "colormode": "rgb",
                                         "rgb": [10, 20, 30]}, transitiontime=0))
        controller.render()
        self.assertEqual([item for item in self.sent if item[0] == LEFT], [])

    def test_sectioned_white_target_paints_kelvin(self):
        zones = sections.default_zones()
        controller = self.sectioned(zones)
        controller.submit(command(state={"on": True, "bri": 254, "colormode": "ct", "ct": 250},
                                  transitiontime=0))
        controller.render()
        target = controller.target("govee-left")
        self.assertTrue(target["kelvin"])
        left = [(name, data) for device, name, data in self.sent if device == LEFT]
        self.assertEqual(left, [("ptReal", sections.command(sections.paint(
            lit_colours(zones), target.get("rgb"), target["kelvin"], target["brightness"])))])

    def sectioned_sent(self):
        return [data for device, name, data in self.sent if device == LEFT and name == "ptReal"]

    def test_sectioned_lamp_resends_only_when_the_painted_frames_change(self):
        zones = sections.default_zones()
        controller = self.sectioned(zones)
        state = {"on": True, "bri": 254, "colormode": "rgb", "rgb": [10, 20, 30]}
        controller.submit(command(state=state, transitiontime=0))
        controller.render()
        self.assertEqual(len(self.sectioned_sent()), 1)
        # Unchanged: nothing more, however long it rests.
        for self.now in (1.0, 2.0, 40.0):
            controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
            controller.render()
        self.assertEqual(len(self.sectioned_sent()), 1)
        # Only the brightness changes.
        controller.submit(command(sequence=2, state={**state, "bri": 100}, transitiontime=0))
        self.now = 41.0
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.render()
        self.assertEqual(len(self.sectioned_sent()), 2)
        self.assertNotEqual(self.sectioned_sent()[0], self.sectioned_sent()[1])
        # Only the lit zones change: the ring goes dark, the lower light comes on.
        sections.turn_off(zones, "ring")
        sections.turn_on(zones, "lower")
        self.now = 42.0
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.render()
        self.assertEqual(len(self.sectioned_sent()), 3)
        target = controller.target("govee-left")
        self.assertEqual(self.sectioned_sent()[2], sections.command(sections.paint(
            lit_colours(zones), target["rgb"], None, target["brightness"])))

    def test_sectioned_target_is_not_judged_by_the_lamp_status(self):
        zones = sections.default_zones()
        controller = self.sectioned(zones)
        controller.submit(command(state={"on": True, "bri": 254, "colormode": "rgb",
                                         "rgb": [10, 20, 30]}, transitiontime=0))
        controller.render()
        self.assertEqual(len(self.sectioned_sent()), 1)
        # The status keeps the lamp's master brightness and the last painted colour.
        for self.now in (1.0, 2.0, 5.0, 20.0, 60.0):
            controller.update_statuses({LEFT: (
                {"onOff": 1, "brightness": 13, "color": {"r": 0, "g": 0, "b": 0},
                 "colorTemInKelvin": 0}, self.now)})
            controller.render()
        self.assertEqual(len(self.sectioned_sent()), 1)
        self.assertNotIn(LEFT, controller.unconfirmed)

    def test_sectioned_sends_wait_for_a_free_slot_without_blocking(self):
        zones = sections.default_zones()
        pacer = sections.Pacer()
        controller = adapter.GoveeController(
            targets(), sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000.0,
            sections=lambda light: lit_colours(zones) if light == "govee-left" else None,
            pacer=pacer)
        controller.update_statuses(self.controller.statuses)
        # HomeKit has just sent the lamp a datagram.
        with pacer.slot("govee-left", lambda: self.now) as free:
            self.assertTrue(free)
        state = {"on": True, "bri": 254, "colormode": "rgb", "rgb": [10, 20, 30]}
        controller.submit(command(state=state, transitiontime=0))
        controller.submit(command(light="govee-right", transitiontime=0))
        controller.render()
        # The H60B0 waits for a later tick; the other lamp is not held up.
        self.assertEqual(self.sectioned_sent(), [])
        self.assertEqual([name for device, name, _ in self.sent if device == RIGHT],
                         ["colorwc", "brightness"])
        # Sync at the 20 Hz tick: each changing frame waits for the lamp's slot,
        # and the newest frames go out once it is free.
        times = []
        for step in range(1, 13):
            self.now = round(step * 0.05, 2)
            controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
            controller.submit(command(sequence=step + 1, state={**state, "bri": 100 + step},
                                      transitiontime=0))
            before = len(self.sectioned_sent())
            controller.render()
            if len(self.sectioned_sent()) > before:
                times.append(self.now)
        self.assertEqual(times, [0.15, 0.3, 0.45, 0.6])
        target = controller.target("govee-left")
        self.assertEqual(self.sectioned_sent()[-1], sections.command(sections.paint(
            lit_colours(zones), target["rgb"], None, target["brightness"])))

    def test_lamp_without_sections_still_gets_colorwc(self):
        controller = self.sectioned(sections.default_zones())
        controller.submit(command(light="govee-right", transitiontime=0))
        controller.render()
        right = [name for device, name, _ in self.sent if device == RIGHT]
        self.assertEqual(right, ["colorwc", "brightness"])

    def test_brightness_mapping_keeps_calibration_and_color(self):
        target = adapter.normalize_state(command()["state"], 0.65)
        self.assertEqual(target["brightness"], 65)
        self.assertEqual(target["rgb"], (255, 0, 0))

    def test_gradient_requires_explicit_segment_capability_and_keeps_calibration(self):
        state = {
            "on": True,
            "bri": 254,
            "colormode": "rgb",
            "segments": [[120, 0, 0], [0, 120, 0], [0, 0, 120]],
        }
        with self.assertRaises(ValueError):
            adapter.normalize_state(state, 0.65)
        target = adapter.normalize_state(state, 0.65, segment_count=7)
        self.assertEqual(target["brightness"], 65)
        self.assertEqual(len(target["segments"]), 7)
        self.assertEqual(target["segments"][0], (120, 0, 0))
        self.assertEqual(target["segments"][3], (0, 120, 0))
        self.assertEqual(target["segments"][6], (0, 0, 120))

    def test_gradient_transitions_interpolate_every_zone(self):
        first = {"on": True, "brightness": 65, "rgb": (120, 0, 0)}
        last = {"on": True, "brightness": 65, "segments": [(0, 0, 120)] * 7}
        middle = adapter.blend(first, last, 0.5)
        self.assertEqual(middle["segments"], [(60, 0, 60)] * 7)
        self.assertEqual(adapter.blend(first, last, 1), last)

    def test_scene_gradient_validates_points_and_respects_explicit_single_color(self):
        state = {
            "on": True,
            "bri": 127,
            "colormode": "xy",
            "_color_kind": "gradient",
            "gradient": {
                "points": [
                    {"color": {"xy": {"x": 0.7, "y": 0.299}}},
                    {"color": {"xy": {"x": 0.15, "y": 0.06}}},
                ]
            },
        }
        target = adapter.normalize_state(state, 0.65, segment_count=7)
        self.assertEqual(target["brightness"], 32)
        self.assertEqual(target["segments"][0], (255, 0, 0))
        self.assertEqual(target["segments"][-1], (0, 0, 255))
        for points in (None, [], [None], [True], [{"color": {"xy": {"x": 1, "y": 1}}}]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                adapter.normalize_state({**state, "gradient": {"points": points}}, 0.65, 7)
        single = adapter.normalize_state(
            {**state, "_color_kind": "xy", "xy": [0.7, 0.299]}, 0.65, segment_count=7
        )
        self.assertEqual(single["rgb"], (255, 0, 0))
        self.assertNotIn("segments", single)

    def test_gradient_batches_zones_and_deduplicates_without_power_commands(self):
        selected = targets()
        selected[0]["segment_count"] = 7
        selected[0]["max_commands_per_second"] = 10
        controller = adapter.GoveeController(
            selected,
            sender=self.send,
            clock=lambda: self.now,
            wall_clock=lambda: 1000,
        )
        controller.update_statuses(self.controller.statuses)
        state = {
            "on": True,
            "bri": 254,
            "colormode": "rgb",
            "segments": [[120, 0, 0], [0, 120, 0], [0, 0, 120]],
        }
        controller.submit(command(state=state, transitiontime=0))
        controller.render()
        self.assertEqual([name for _, name, _ in self.sent], ["ptReal", "brightness"])
        self.assertEqual(len(self.sent[0][2]["command"]), 7)
        self.sent.clear()
        controller.render()
        self.assertEqual(self.sent, [])

        controller.submit(
            command(sequence=2, state={**state, "segments": [[0, 0, 120]]}, transitiontime=0)
        )
        self.now = 0.1
        controller.render()
        self.assertEqual(self.sent, [])
        self.now = 0.2
        controller.render()
        self.assertEqual([name for _, name, _ in self.sent], ["ptReal"])
        self.sent.clear()
        controller.update_statuses({LEFT: ({"onOff": 0}, self.now)})
        controller.render()
        self.assertEqual(self.sent, [])

    def test_gradient_packet_budget_is_separate_from_legacy_color_budget(self):
        selected = targets()
        selected[0].update(
            segment_count=7, max_commands_per_second=10, max_gradient_packets_per_second=2
        )
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        controller.update_statuses(self.controller.statuses)
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        controller.submit(command(state=state, transitiontime=0))
        controller.render()
        self.sent.clear()
        controller.submit(
            command(sequence=2, state={**state, "segments": [[0, 0, 120]]}, transitiontime=0)
        )
        self.now = 0.2
        controller.render()
        self.assertEqual(self.sent, [])
        self.now = 1.0
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.render()
        self.assertEqual([name for _, name, _ in self.sent], ["ptReal"])

        self.sent.clear()
        self.now = 0
        legacy = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        legacy.update_statuses(self.controller.statuses)
        legacy.submit(command(transitiontime=0))
        legacy.render()
        self.sent.clear()
        legacy.submit(command(sequence=2, xy=(0.15, 0.06), transitiontime=0))
        self.now = 0.2
        legacy.render()
        self.assertEqual([name for _, name, _ in self.sent], ["colorwc"])

    def test_an_owner_power_change_during_sync_switches_dreamview_on_again(self):
        # An owner Off held by Sync skips the lamp before its status is read, so the
        # Off never marked DreamView as ended. A quick owner On (within the idle
        # time) must still start DreamView again: a power cycle ends it on the lamp.
        from govee_segments import razer_mode

        selected = targets()
        selected[0].update(segment_count=7)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )

        class Owner:
            revisions, off = {}, set()

            def revision(self, light):
                return self.revisions.get(light, 0)

            def allowed(self, light):
                return light not in self.off

        owner = controller.power_owner = Owner()
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.set_streaming(True)
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        controller.submit(command(state=state, transitiontime=0))
        controller.render()
        light = selected[0]["light"]
        self.assertIn(("razer", razer_mode(True)), [(n, d) for _, n, d in self.sent])
        # The owner switches the lamp off, then on again a few seconds later.
        owner.off.add(light)
        owner.revisions[light] = 1
        for sequence, now in enumerate((1, 2, 3), start=2):
            self.now = now
            controller.update_statuses({LEFT: ({"onOff": 0}, self.now)})
            controller.submit(command(sequence=sequence, state=state, transitiontime=0))
            controller.render()
        owner.off.discard(light)
        owner.revisions[light] = 2
        self.sent.clear()
        self.now = 4
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.submit(command(sequence=5, state=state, transitiontime=0))
        controller.render()
        names = [(n, d) for _, n, d in self.sent]
        self.assertEqual(names[0], ("razer", razer_mode(True)),
                         "the lamp left DreamView with the power cycle")

    def test_streaming_uses_dreamview_at_the_stream_rate(self):
        from govee_segments import razer_colors

        selected = targets()
        selected[0].update(segment_count=7, max_gradient_packets_per_second=2)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        controller.update_statuses(self.controller.statuses)
        controller.set_streaming(True)
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        controller.submit(command(state=state, transitiontime=0))
        controller.render()
        frames = [razer_colors(data) for _, name, data in self.sent if name == "razer"]
        self.assertEqual(frames[0], None)
        self.assertEqual(frames[1], [[120, 0, 0]] * 7)
        self.assertNotIn("ptReal", [name for _, name, _ in self.sent])
        # 30 frames/s, not the 2/s ptReal budget: after the first burst (mode,
        # frame and brightness) the next frame goes 0.1 s later.
        self.assertEqual(adapter.STREAM_FRAMES_PER_SECOND, 30)
        for sequence, (now, red) in enumerate(((0.12, 60), (0.24, 30)), start=2):
            self.sent.clear()
            self.now = now
            controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
            controller.submit(command(sequence=sequence, transitiontime=0,
                                      state={**state, "segments": [[red, 0, 0]]}))
            controller.render()
            self.assertEqual([razer_colors(data) for _, name, data in self.sent
                              if name == "razer"], [[[red, 0, 0]] * 7])
        # Video output clears last_sent every tick; an unchanged brightness is not
        # re-sent, so every slot carries a color frame.
        self.sent.clear()
        self.now = 0.36
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.last_sent.clear()
        controller.render()
        self.assertEqual([name for _, name, _ in self.sent], ["razer"])
        # Render ticks every 30 ms are late for most 33 ms slots; the cadence still
        # holds 30 frames/s instead of falling to one frame per 60 ms.
        sent = 0
        for tick in range(1, 51):
            self.now = 0.36 + tick * 0.03
            controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
            controller.last_sent.clear()
            before = len(self.sent)
            controller.render()
            sent += len(self.sent) > before
        self.assertGreaterEqual(sent, 44)
        self.assertLessEqual(sent, 46)
        # While frames flow the mode is not sent again: re-sending it blinks the lamp.
        self.sent.clear()
        self.now = 11
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.submit(command(sequence=9, transitiontime=0, state=state))
        controller.render()
        self.assertNotIn(None, [razer_colors(data) for _, name, data in self.sent
                                if name == "razer"])
        # Back to scene output: DreamView off first, then ptReal at the scene budget.
        self.sent.clear()
        self.now = 12
        controller.set_streaming(False)
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.render()
        self.assertEqual([name for _, name, _ in self.sent][:2], ["razer", "ptReal"])
        self.assertEqual(controller.snapshot()["dreamview_lights"], [])

    def test_dreamview_is_switched_on_only_when_the_lamp_may_have_left_it(self):
        from govee_segments import razer_colors

        selected = targets()
        selected[0].update(segment_count=7)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        controller.set_streaming(True)
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        sequence = iter(range(1, 10000))

        def tick(at, status=None, red=None):
            self.now = at
            controller.update_statuses({LEFT: (status or {"onOff": 1}, self.now)})
            if red is not None:
                controller.submit(command(sequence=next(sequence), transitiontime=0,
                                          state={**state, "segments": [[red, 0, 0]]}))
            before = len(self.sent)
            controller.render()
            return [razer_colors(data) for device, name, data in self.sent[before:]
                    if device == LEFT and name == "razer"]

        def modes(frames):
            return frames.count(None)

        # Stream start: the mode, then the current frame in the same burst.
        frames = tick(0, red=120)
        self.assertEqual(frames[:2], [None, [[120, 0, 0]] * 7])
        # A minute of changing frames, with a status miss every 10 s like the
        # slower H6076, never switches the mode on again.
        sent = 0
        for step in range(1, 1500):
            at = step * 0.04
            missing = step % 250 in range(1, 9)
            status = ({"onOff": 0, "identity_verified": False} if missing else None)
            frames = tick(at, status=status, red=step % 200 + 20)
            sent += modes(frames)
        self.assertEqual(sent, 0)
        # A still picture: the 30 s refresh frame keeps the lamp in DreamView.
        quiet = [modes(tick(60 + step * 0.5)) for step in range(1, 120)]
        self.assertEqual(sum(quiet), 0)
        # A verified Off ends DreamView on the lamp: the mode returns with a frame.
        tick(121, status={"onOff": 0, "identity_verified": True})
        frames = tick(122, red=90)
        self.assertEqual(frames[:2], [None, [[90, 0, 0]] * 7])
        # A status loss long enough for a power cycle does the same.
        for step in range(0, 7):
            tick(123 + step, status={"onOff": 0, "identity_verified": False})
        frames = tick(130.5, red=60)
        self.assertEqual(frames[:2], [None, [[60, 0, 0]] * 7])
        # A frame gap close to the lamp's one-minute timeout: the mode again.
        controller.update_statuses({LEFT: ({"onOff": 1}, 131)})
        with patch.object(controller, "effective_target", return_value=None):
            for step in range(1, 47):
                tick(130.5 + step)
        frames = tick(177, red=30)
        self.assertEqual(frames[:2], [None, [[30, 0, 0]] * 7])

    def test_every_stream_start_switches_dreamview_on_again(self):
        from govee_segments import razer_colors

        selected = targets()
        selected[0].update(segment_count=7)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}

        def start(at, sequence, red):
            self.now = at
            controller.update_statuses({LEFT: ({"onOff": 1}, at)})
            controller.set_streaming(True)
            controller.submit(command(sequence=sequence, transitiontime=0,
                                      state={**state, "segments": [[red, 0, 0]]}))
            self.sent.clear()
            controller.render()
            return [razer_colors(data) for device, name, data in self.sent
                    if device == LEFT and name == "razer"]

        self.assertEqual(start(0, 1, 120)[:2], [None, [[120, 0, 0]] * 7])
        # Sync stops: the video output only clears the stream (no render, so no
        # DreamView Off), and the scene output may take the lamp out of DreamView.
        self.now = 1
        controller.set_streaming(False)
        # Sync starts again well inside the one-minute DreamView timeout.
        self.assertEqual(start(4, 2, 60)[:2], [None, [[60, 0, 0]] * 7])

    def test_stream_brightness_is_sent_again_when_the_lamp_reports_another(self):
        selected = targets()
        selected[0].update(segment_count=7)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        sequence = iter(range(1, 100))

        def tick(at, brightness):
            self.now = at
            status = {"onOff": 1} if brightness is None else {"onOff": 1, "brightness": brightness}
            controller.update_statuses({LEFT: (status, at)})
            controller.submit(command(sequence=next(sequence), transitiontime=0,
                                      state={**state, "segments": [[int(at * 10) % 200, 0, 0]]}))
            self.sent.clear()
            controller.render()
            return [data["value"] for device, name, data in self.sent
                    if device == LEFT and name == "brightness"]

        controller.set_streaming(True)
        sent = tick(0, 54)
        self.assertEqual(len(sent), 1)
        # Another writer (the scene output at a Sync start) leaves the lamp at 54.
        self.assertEqual(tick(0.5, 54), [])
        self.assertEqual(tick(1.1, 54), sent)
        # Once the lamp reports the sent brightness, it is not repeated.
        self.assertEqual(tick(2.5, sent[0]), [])
        self.assertEqual(tick(4, sent[0]), [])
        # A status without a brightness reading is no reason to repeat it.
        self.assertEqual(tick(6, None), [])

    def test_a_calibrated_lamp_streams_device_values_without_repeating_them(self):
        from govee_calibration import GoveeCalibration
        from govee_segments import razer_colors
        from test_govee_calibration import LEFT_MATCH, FakeStore

        selected = targets()
        selected[0].update(segment_count=7)
        calibration = GoveeCalibration(selected, FakeStore(**{"govee-left": LEFT_MATCH}))
        controller = adapter.GoveeController(
            selected, sender=calibration.wrap(self.send), clock=lambda: self.now,
            wall_clock=lambda: 1000)
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[255, 235, 207]]}
        lamp = {"onOff": 1}

        def tick(at, sequence):
            self.now = at
            controller.update_statuses(calibration.decode({LEFT: (dict(lamp), at)}))
            controller.submit(command(sequence=sequence, transitiontime=0, state=state))
            self.sent.clear()
            controller.render()
            return [(name, razer_colors(data) if name == "razer" else data["value"])
                    for device, name, data in self.sent if device == LEFT]

        controller.set_streaming(True)
        first = tick(0, 1)
        logical = controller.snapshot()["targets"][0]["target"]["brightness"]
        brightness = [value for name, value in first if name == "brightness"]
        self.assertEqual(brightness, [round(100 * (logical / 100) ** 0.482)])
        self.assertEqual(first[-1], ("razer", [[249, 255, 202]] * 7))
        # The lamp reports the device level; it reads back as the logical one.
        lamp["brightness"] = brightness[0]
        self.assertEqual(tick(2, 2), [])
        self.assertEqual(tick(4, 3), [])

    def test_a_stream_brightness_change_repeats_the_current_frame(self):
        from govee_segments import razer_colors

        selected = targets()
        selected[0].update(segment_count=7)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}

        def tick(at, sequence, bri):
            self.now = at
            controller.update_statuses({LEFT: ({"onOff": 1}, at)})
            controller.submit(command(sequence=sequence, transitiontime=0,
                                      state={**state, "bri": bri}))
            self.sent.clear()
            controller.render()
            return [(name, razer_colors(data) if name == "razer" else data["value"])
                    for device, name, data in self.sent if device == LEFT]

        controller.set_streaming(True)
        first = tick(0, 1, 254)
        # Stream start: the mode, the brightness, then the frame that shows both.
        self.assertEqual(first, [("razer", None), ("brightness", 65),
                                 ("razer", [[120, 0, 0]] * 7)])
        # A still picture: the frame is unchanged, so nothing is sent.
        self.assertEqual(tick(1, 2, 254), [])
        # In DreamView the lamp shows a new brightness only with the next frame,
        # so the current frame follows the brightness.
        changed = tick(2, 3, 127)
        self.assertEqual([name for name, _ in changed], ["brightness", "razer"])
        self.assertEqual(changed[1][1], [[120, 0, 0]] * 7)

    def test_stream_start_ignores_a_scene_slot_and_scene_waits_for_dreamview_off(self):
        from govee_segments import razer_colors

        selected = targets()
        selected[0].update(segment_count=7, max_gradient_packets_per_second=2)
        results = []

        def send(device, name, data):
            self.sent.append((device["light"], name, data))
            return results.pop(0) if results else True

        controller = adapter.GoveeController(
            selected, sender=send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        controller.update_statuses(self.controller.statuses)
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        controller.submit(command(state=state, transitiontime=0))
        controller.render()
        self.assertEqual(self.sent[0][1], "ptReal")
        # The scene slot lies 1 s ahead at 2 datagrams/s; the stream starts at once.
        self.sent.clear()
        self.now = 0.1
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.set_streaming(True)
        controller.submit(command(sequence=2, transitiontime=0,
                                  state={**state, "segments": [[0, 0, 90]]}))
        controller.render()
        self.assertIn([[0, 0, 90]] * 7, [razer_colors(data) for side, name, data in self.sent
                                         if side == "govee-left" and name == "razer"])
        # Leaving DreamView fails: no scene color is sent or recorded as sent.
        self.sent.clear()
        self.now = 1.5
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.set_streaming(False)
        controller.submit(command(sequence=3, transitiontime=0, state=state))
        results.append(False)
        controller.render()
        self.assertEqual([name for side, name, _ in self.sent if side == "govee-left"], ["razer"])
        self.assertNotIn("govee-left", controller.last_sent)
        self.assertEqual(controller.snapshot()["dreamview_lights"], ["govee-left"])
        # The next render leaves DreamView and then sends the pending scene.
        self.sent.clear()
        self.now = 1.6
        controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
        controller.render()
        self.assertEqual([name for side, name, _ in self.sent if side == "govee-left"][:2],
                         ["razer", "ptReal"])
        self.assertEqual(controller.snapshot()["dreamview_lights"], [])

    def test_dreamview_frames_continue_through_a_short_status_miss(self):
        from govee_segments import razer_colors

        selected = targets()
        selected[0].update(segment_count=7)
        controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000
        )
        state = {"on": True, "bri": 254, "colormode": "rgb", "segments": [[120, 0, 0]]}
        sequence = iter(range(1, 100))

        def tick(at, status, red, bri=254):
            self.now = at
            if status is not None:
                controller.update_statuses({LEFT: (status, at)})
            controller.submit(command(sequence=next(sequence), transitiontime=0,
                                      state={**state, "bri": bri, "segments": [[red, 0, 0]]}))
            self.sent.clear()
            controller.render()
            return [(name, razer_colors(data) if name == "razer" else data)
                    for device, name, data in self.sent if device == LEFT]

        controller.set_streaming(True)
        self.assertEqual([name for name, _ in tick(0, {"onOff": 1}, 120)],
                         ["razer", "brightness", "razer"])
        # Status replies go missing for 0.9 s: frames keep flowing, brightness waits.
        missing = {"onOff": 0, "identity_verified": False,
                   "lan_diagnostic": {"reason": "native_status_missing"}}
        self.assertEqual(tick(0.5, missing, 90, bri=128), [("razer", [[90, 0, 0]] * 7)])
        self.assertEqual(tick(1.4, missing, 60, bri=128), [("razer", [[60, 0, 0]] * 7)])
        self.assertEqual(controller.skipped_state["govee-left"], 0)
        # The status returns: the held brightness change goes out.
        self.assertIn("brightness", [name for name, _ in tick(1.5, {"onOff": 1}, 50, bri=128)])
        # A miss longer than the hold stops output.
        tick(2.0, missing, 40)
        self.assertEqual(tick(3.01, missing, 30), [])
        self.assertGreater(controller.skipped_state["govee-left"], 0)
        # A verified Off stops frames at once.
        tick(3.5, {"onOff": 1}, 20)
        self.assertEqual(tick(3.7, {"onOff": 0, "identity_verified": True}, 10), [])
        # So does a lost identity.
        tick(3.8, {"onOff": 1}, 20)
        self.assertEqual(tick(3.9, {"onOff": 0, "identity_verified": False, "lan_diagnostic": {
            "reason": "identity_missing_or_ambiguous"}}, 15), [])
        # Scene output never rides out a miss.
        controller.set_streaming(False)
        tick(4.0, {"onOff": 1}, 10)
        self.assertEqual(tick(4.5, missing, 5), [])

    def test_snapshot_keeps_the_last_verified_reading_through_a_status_miss(self):
        def row():
            return next(item for item in self.controller.snapshot()["targets"]
                        if item["light"] == "govee-left")

        self.now = 0.1
        self.assertEqual(row()["verified_native"]["onOff"], 1)
        self.assertAlmostEqual(row()["verified_age"], 0.1)
        unseen = adapter.GoveeController(targets(), sender=self.send, clock=lambda: self.now)
        unseen.update_statuses({RIGHT: ({"onOff": 0, "identity_verified": False}, self.now)})
        for item in unseen.snapshot()["targets"]:
            self.assertIsNone(item["verified_native"])
            self.assertIsNone(item["verified_age"])
        # A missed reply publishes an unverified placeholder; the verified reading stays.
        self.now = 0.9
        self.controller.update_statuses(
            {LEFT: ({"onOff": 0, "identity_verified": False,
                     "lan_diagnostic": {"reason": "native_status_missing"}}, self.now)})
        self.assertIs(row()["native"]["identity_verified"], False)
        self.assertEqual(row()["verified_native"]["onOff"], 1)
        self.assertAlmostEqual(row()["verified_age"], 0.9)
        # A verified Off replaces it at once.
        self.now = 1.0
        self.controller.update_statuses(
            {LEFT: ({"onOff": 0, "identity_verified": True}, self.now)})
        self.assertEqual(row()["verified_native"]["onOff"], 0)
        self.assertAlmostEqual(row()["verified_age"], 0)
        # The held reading is a copy: changing it does not change the controller.
        row()["verified_native"]["onOff"] = 1
        self.assertEqual(row()["verified_native"]["onOff"], 0)
        # A lost identity or a transport failure is not a missed reply: nothing is held.
        for lost in ({"reason": "identity_missing_or_ambiguous"}, {"reason": "identity_blocked"},
                     None):
            self.controller.update_statuses({LEFT: ({"onOff": 1}, self.now)})
            placeholder = {"onOff": 0, "identity_verified": False}
            if lost is not None:
                placeholder["lan_diagnostic"] = lost
            self.controller.update_statuses({LEFT: (placeholder, self.now)})
            self.assertIsNone(row()["verified_native"])
            self.assertIsNone(row()["verified_age"])

    def test_command_duration_drives_a_smooth_transition(self):
        self.controller.submit(command(xy=(0.15, 0.06)))
        self.now = 1.0
        target = self.controller.target("govee-left")
        self.assertEqual(target["rgb"], (128, 0, 128))
        self.now = 2.0
        self.assertEqual(self.controller.target("govee-left")["rgb"], (0, 0, 255))

    def test_new_command_starts_at_current_transition_value(self):
        self.controller.submit(command(xy=(0.15, 0.06)))
        self.now = 1.0
        self.controller.submit(command(sequence=2, xy=(0.17, 0.7)))
        self.assertEqual(self.controller.target("govee-left")["rgb"], (128, 0, 128))

    def refresh_tick(self, at, status=None, **values):
        """Render at `at`; return the rows sent to the left lamp."""
        self.now = at
        if values:
            state = {"on": True, "bri": 254, **values}
            self.controller.submit(
                command(sequence=int(at * 1000) + 2, transitiontime=0, state=state)
            )
        self.controller.update_statuses({LEFT: ({"onOff": 1, **(status or self.status_left)}, at)})
        before = len(self.sent)
        self.controller.render()
        return [(name, data) for device, name, data in self.sent[before:] if device == LEFT]

    def test_a_power_only_resume_with_no_job_sends_no_colour_or_brightness(self):
        self.status_left = {"brightness": 40, "color": {"r": 9, "g": 9, "b": 9},
                            "colorTemInKelvin": 0}
        sent = self.refresh_tick(0, colormode="rgb", rgb=[255, 0, 0], _changed=["on"])
        self.assertEqual(sent, [])
        self.assertNotIn("govee-left", self.controller.jobs)
        for at in (1, 30, 60):
            self.assertEqual(self.refresh_tick(at), [])

    def test_a_power_only_resume_keeps_an_existing_job_target(self):
        self.status_left = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0},
                            "colorTemInKelvin": 0}
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        job = self.controller.jobs["govee-left"]
        self.assertEqual(self.refresh_tick(5, colormode="rgb", rgb=[255, 0, 0],
                                           _changed=["on"]), [])
        self.assertIs(self.controller.jobs["govee-left"], job)
        self.assertEqual(job["to"]["rgb"], (0, 200, 0))
        # The ordering fence still advances: an older envelope is refused.
        self.assertFalse(self.controller.submit(command(sequence=1000, transitiontime=0)))

    def test_a_resume_naming_colour_or_brightness_still_sets_the_job(self):
        for index, changed in enumerate((["on", "bri", "xy"], ["on", "bri"], ["bri"],
                                         ["on", "xy"])):
            controller = adapter.GoveeController(
                targets(), sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000.0)
            state = {"on": True, "bri": 254, "colormode": "rgb", "rgb": [255, 0, 0],
                     "_changed": changed}
            self.assertTrue(controller.submit(command(transitiontime=0, state=state)),
                            changed)
            self.assertEqual(controller.jobs["govee-left"]["to"]["rgb"], (255, 0, 0), changed)

    def test_a_full_state_after_a_power_only_resume_is_applied(self):
        self.status_left = {"brightness": 40, "color": {"r": 9, "g": 9, "b": 9},
                            "colorTemInKelvin": 0}
        self.refresh_tick(0, colormode="rgb", rgb=[255, 0, 0], _changed=["on"])
        sent = self.refresh_tick(1, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual([name for name, _ in sent], ["colorwc", "brightness"])

    def test_a_power_only_resume_still_validates_the_state(self):
        with self.assertRaises(ValueError):
            self.controller.submit(command(transitiontime=0, state={
                "on": True, "bri": 999, "colormode": "rgb", "rgb": [1, 2, 3],
                "_changed": ["on"]}))

    def test_a_status_older_than_the_send_does_not_confirm_the_target(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(5, colormode="rgb", rgb=[0, 200, 0])
        # No new status arrives: the cached sample (seen at 5) is not newer than the send.
        self.now = 5.4
        self.controller.render()
        self.assertIn("govee-left", self.controller.unconfirmed)
        # A status received after the send confirms it.
        self.refresh_tick(6)
        self.assertNotIn("govee-left", self.controller.unconfirmed)

    def test_a_colour_target_is_not_confirmed_in_white_temperature_mode(self):
        self.status_left = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0},
                            "colorTemInKelvin": 4000}
        self.assertEqual(len(self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])), 2)
        self.assertEqual(len(self.refresh_tick(30)), 2)
        self.assertEqual(len(self.refresh_tick(60)), 2)
        self.assertEqual(self.refresh_tick(90), [])
        self.assertFalse(adapter.shows_target(self.status_left, {"brightness": 65,
                                                                 "rgb": (0, 200, 0)}))
        self.assertTrue(adapter.shows_target({**self.status_left, "colorTemInKelvin": 0},
                                             {"brightness": 65, "rgb": (0, 200, 0)}))

    def test_the_same_colour_requested_again_after_an_app_scene_is_sent(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        scene = {"brightness": 65, "color": {"r": 9, "g": 9, "b": 200}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual(self.refresh_tick(1), [])
        self.assertNotIn("govee-left", self.controller.unconfirmed)
        # A repeated identical command while the lamp shows the target sends nothing.
        self.assertEqual(self.refresh_tick(2, colormode="rgb", rgb=[0, 200, 0]), [])
        self.assertEqual(self.refresh_tick(3, colormode="rgb", rgb=[0, 200, 0]), [])
        # The owner picks an app scene; the same colour requested again is sent and re-armed.
        self.status_left = scene
        self.assertEqual(self.refresh_tick(10), [])
        sent = self.refresh_tick(20, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual([name for name, _ in sent], ["colorwc"])
        self.assertEqual(len(self.refresh_tick(50)), 2)
        self.assertEqual(len(self.refresh_tick(80)), 2)
        self.assertEqual(self.refresh_tick(110), [])

    def test_a_power_only_resume_does_not_retake_the_lamp_after_an_app_scene(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.refresh_tick(1)
        self.status_left = {"brightness": 65, "color": {"r": 9, "g": 9, "b": 200},
                            "colorTemInKelvin": 0}
        self.assertEqual(self.refresh_tick(10, colormode="rgb", rgb=[0, 200, 0],
                                           _changed=["on"]), [])

    def test_a_failed_refresh_batch_still_uses_its_retry_and_delay(self):
        self.status_left = {"brightness": 65, "color": {"r": 255, "g": 0, "b": 0},
                            "colorTemInKelvin": 0}
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        failing = {"on": True}

        def flaky(device, name, data):
            self.sent.append((device["device"], name, copy.deepcopy(data)))
            return not (failing["on"] and name == "brightness")

        self.controller.sender = flaky
        self.assertEqual(len(self.refresh_tick(30)), 2)
        # The failed batch counted: no resend before another 30 s.
        self.assertEqual(self.refresh_tick(31), [])
        self.assertEqual(self.refresh_tick(59), [])
        self.assertEqual(len(self.refresh_tick(60)), 2)
        # Two refreshes are used up, whatever their outcome.
        self.assertEqual(self.refresh_tick(90), [])
        self.assertEqual(self.refresh_tick(120), [])

    def test_a_partly_failed_retake_is_retried_only_by_the_bounded_refresh(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual(self.refresh_tick(1), [])
        # A dimmer app scene; green is requested again and its brightness is not delivered.
        self.status_left = {"brightness": 30, "color": {"r": 9, "g": 9, "b": 200},
                            "colorTemInKelvin": 0}
        failing = {"brightness": 1}

        def flaky(device, name, data):
            self.sent.append((device["device"], name, copy.deepcopy(data)))
            if name == "brightness" and failing["brightness"]:
                failing["brightness"] -= 1
                return False
            return True

        self.controller.sender = flaky
        sent = self.refresh_tick(10, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual([name for name, _ in sent], ["colorwc", "brightness"])
        # No immediate second retake: only the 30 s rule resends, twice at most.
        for at in (11, 12, 39):
            self.assertEqual(self.refresh_tick(at), [])
        self.assertEqual(len(self.refresh_tick(40)), 2)
        self.assertEqual(self.refresh_tick(41), [])
        self.assertEqual(len(self.refresh_tick(70)), 2)
        for at in (71, 100, 200):
            self.assertEqual(self.refresh_tick(at), [])

    def test_a_command_the_lamp_already_shows_leaves_no_flag_for_a_later_app_scene(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.refresh_tick(1)
        self.assertEqual(self.refresh_tick(2, colormode="rgb", rgb=[0, 200, 0]), [])
        self.assertNotIn("govee-left", self.controller.new_commands)
        self.status_left = {"brightness": 30, "color": {"r": 9, "g": 9, "b": 200},
                            "colorTemInKelvin": 0}
        for at in (3, 10, 40, 100):
            self.assertEqual(self.refresh_tick(at), [])

    def test_a_cached_match_older_than_the_command_does_not_clear_the_retake(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        scene = {"brightness": 65, "color": {"r": 9, "g": 9, "b": 200}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.refresh_tick(1)
        self.now = 9.8
        self.controller.update_statuses({LEFT: ({"onOff": 1, **green}, 9.8)})
        # The owner picks a scene; green is requested before the next poll.
        self.now = 10.0
        self.controller.submit(command(sequence=20000, transitiontime=0, state={
            "on": True, "bri": 254, "colormode": "rgb", "rgb": [0, 200, 0]}))
        self.now = 10.1
        before = len(self.sent)
        self.controller.render()
        self.assertEqual(self.sent[before:], [])
        self.assertIn("govee-left", self.controller.new_commands)
        # The fresh poll shows the scene: now the command re-takes the lamp.
        self.now = 10.5
        self.controller.update_statuses({LEFT: ({"onOff": 1, **scene}, 10.5)})
        self.controller.render()
        self.assertEqual([name for _, name, _ in self.sent[before:]], ["colorwc"])
        self.assertNotIn("govee-left", self.controller.new_commands)

    def test_a_partly_failed_changed_target_is_retried_only_by_the_bounded_refresh(self):
        self.status_left = {"brightness": 65, "color": {"r": 255, "g": 0, "b": 0},
                            "colorTemInKelvin": 0}
        failing = {"brightness": 1}

        def flaky(device, name, data):
            self.sent.append((device["device"], name, copy.deepcopy(data)))
            if name == "brightness" and failing["brightness"]:
                failing["brightness"] -= 1
                return False
            return True

        self.controller.sender = flaky
        sent = self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0], bri=100)
        self.assertEqual([name for name, _ in sent], ["colorwc", "brightness"])
        for at in (1, 2, 29):
            self.assertEqual(self.refresh_tick(at), [])
        self.assertEqual(len(self.refresh_tick(30)), 2)
        self.assertEqual(self.refresh_tick(31), [])
        self.assertEqual(len(self.refresh_tick(60)), 2)
        for at in (61, 90, 200):
            self.assertEqual(self.refresh_tick(at), [])

    def test_a_new_command_before_its_poll_sends_every_field(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        scene = {"brightness": 30, "color": {"r": 9, "g": 9, "b": 200}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.refresh_tick(1)
        self.now = 9.8
        self.controller.update_statuses({LEFT: ({"onOff": 1, **scene}, 9.8)})
        # Blue at the same brightness as the last send; the poll predates the command.
        self.now = 10.0
        self.controller.submit(command(sequence=20000, transitiontime=0, state={
            "on": True, "bri": 254, "colormode": "rgb", "rgb": [0, 0, 200]}))
        self.now = 10.1
        before = len(self.sent)
        self.controller.render()
        self.assertEqual([name for _, name, _ in self.sent[before:]],
                         ["colorwc", "brightness"])
        self.assertNotIn("govee-left", self.controller.new_commands)

    def test_a_confirmed_plain_colour_is_not_sent_again(self):
        self.status_left = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0},
                            "colorTemInKelvin": 0}
        sent = self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual([name for name, _ in sent], ["colorwc", "brightness"])
        for at in (0.5, 30, 60, 120, 600):
            self.assertEqual(self.refresh_tick(at), [])

    def test_an_unconfirmed_colour_is_refreshed_twice_and_then_left_alone(self):
        self.status_left = {"brightness": 65, "color": {"r": 255, "g": 0, "b": 0},
                            "colorTemInKelvin": 0}
        self.assertEqual(len(self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])), 2)
        self.assertEqual(self.refresh_tick(29), [])
        self.assertEqual(len(self.refresh_tick(30)), 2)
        self.assertEqual(self.refresh_tick(59), [])
        self.assertEqual(len(self.refresh_tick(60)), 2)
        for at in (90, 120, 600):
            self.assertEqual(self.refresh_tick(at), [])
        self.assertEqual(adapter.MAX_TARGET_REFRESHES, 2)
        self.assertEqual(adapter.TARGET_REFRESH_SECONDS, 30)

    def test_a_refresh_stops_when_the_lamp_reports_the_colour_in_between(self):
        stale = {"brightness": 65, "color": {"r": 255, "g": 0, "b": 0}, "colorTemInKelvin": 0}
        self.status_left = stale
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual(len(self.refresh_tick(30)), 2)
        self.status_left = {**stale, "color": {"r": 0, "g": 200, "b": 0}}
        self.assertEqual(self.refresh_tick(31), [])
        self.assertEqual(self.refresh_tick(61), [])

    def test_a_new_target_after_confirmation_is_sent_at_once_and_refreshes_again(self):
        green = {"brightness": 65, "color": {"r": 0, "g": 200, "b": 0}, "colorTemInKelvin": 0}
        self.status_left = green
        self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])
        self.assertEqual(self.refresh_tick(100), [])
        # Another writer changes the lamp: the confirmed target is not sent again.
        self.status_left = {**green, "color": {"r": 9, "g": 9, "b": 200}}
        self.assertEqual(self.refresh_tick(130), [])
        # A new target is sent at once; the lamp ignores it, so it refreshes twice.
        sent = self.refresh_tick(140, colormode="rgb", rgb=[200, 0, 0])
        self.assertEqual([name for name, _ in sent], ["colorwc"])
        self.assertEqual(len(self.refresh_tick(170)), 2)
        self.assertEqual(len(self.refresh_tick(200)), 2)
        self.assertEqual(self.refresh_tick(230), [])
        self.assertEqual(self.refresh_tick(500), [])

    def test_a_kelvin_target_is_confirmed_within_fifty_kelvin(self):
        # ct 200 mirek is 5000 K; ct 500 mirek is 2000 K, which the H6076 range
        # (the migrated lamp) moves to 2200 K.
        self.status_left = {"brightness": 65, "color": {"r": 1, "g": 2, "b": 3},
                            "colorTemInKelvin": 5049}
        self.assertEqual(len(self.refresh_tick(0, colormode="ct", ct=200)), 2)
        self.assertEqual(self.refresh_tick(30), [])
        self.assertEqual(self.refresh_tick(60), [])
        self.status_left = {**self.status_left, "colorTemInKelvin": 2251}
        self.assertEqual(len(self.refresh_tick(100, colormode="ct", ct=500)), 1)
        self.assertEqual(len(self.refresh_tick(130)), 2)
        self.status_left = {**self.status_left, "colorTemInKelvin": 2250}
        self.assertEqual(self.refresh_tick(160), [])

    def white_sent(self, model, ct, light="govee-left"):
        """The kelvin of the white command a lamp of ``model`` gets for Hue ``ct``."""
        items = targets()
        items[0]["light"] = light
        if model is not None:
            items[0]["model"] = model
        sent = []
        controller = adapter.GoveeController(
            items, sender=lambda device, name, data: sent.append((name, data)) or True,
            clock=lambda: 0.0, wall_clock=lambda: 1000.0)
        controller.update_statuses({LEFT: ({"onOff": 1, "brightness": 65,
                                            "color": {"r": 9, "g": 9, "b": 9},
                                            "colorTemInKelvin": 0}, 0.0)})
        state = {"on": True, "bri": 254, "colormode": "ct", "ct": ct}
        controller.submit({**command(transitiontime=0, state=state), "light": light})
        controller.render()
        kelvin = [data["colorTemInKelvin"] for name, data in sent if name == "colorwc"]
        self.assertEqual(len(kelvin), 1)
        return kelvin[0]

    def test_hue_white_stays_inside_the_model_range(self):
        # The H60B0 turns dark below 2700 K; ct 500 mirek is 2000 K.
        self.assertEqual(self.white_sent("H60B0", 500), 2700)
        self.assertEqual(self.white_sent("H6076", 500), 2200)
        # An unknown model gets the safe range; ct 111 mirek is 9009 K.
        self.assertEqual(self.white_sent("H9999", 111), 6500)
        self.assertEqual(self.white_sent(None, 111, light="lamp-new"), 6500)
        # The migrated lamps without a model are H6076 lamps.
        self.assertEqual(self.white_sent(None, 500), 2200)
        self.assertEqual(self.white_sent("H60B0", 250), 4000)

    def test_a_blend_from_a_native_white_outside_the_range_stays_inside_it(self):
        items = targets()
        items[0]["model"] = "H60B0"
        controller = adapter.GoveeController(items, clock=lambda: self.now,
                                             wall_clock=lambda: 1000.0)
        # The lamp reports a white the Govee app set below the model's range.
        controller.update_statuses({LEFT: ({"onOff": 1, "brightness": 65,
                                            "color": {"r": 0, "g": 0, "b": 0},
                                            "colorTemInKelvin": 2000}, 0.0)})
        state = {"on": True, "bri": 254, "colormode": "ct", "ct": 154}
        controller.submit(command(transitiontime=20, state=state))
        for at in (0.0, 0.5, 1.0, 2.0):
            self.now = at
            self.assertTrue(2700 <= controller.target("govee-left")["kelvin"] <= 6500)
        self.assertEqual(controller.target("govee-left")["kelvin"], 6494)

    def test_an_rgb_target_is_confirmed_within_two_per_channel_and_one_brightness(self):
        near = {"brightness": 64, "color": {"r": 2, "g": 198, "b": 2}, "colorTemInKelvin": 0}
        self.status_left = near
        self.assertEqual(len(self.refresh_tick(0, colormode="rgb", rgb=[0, 200, 0])), 2)
        self.assertEqual(self.refresh_tick(30), [])
        # One channel three away is no match.
        self.status_left = {**near, "color": {"r": 0, "g": 193, "b": 0}}
        self.assertEqual(len(self.refresh_tick(100, colormode="rgb", rgb=[0, 190, 0])), 1)
        self.assertEqual(len(self.refresh_tick(130)), 2)
        self.assertEqual(len(self.refresh_tick(160)), 2)
        self.assertEqual(self.refresh_tick(190), [])
        # Brightness two away is no match either.
        self.status_left = {"brightness": 63, "color": {"r": 0, "g": 180, "b": 0},
                            "colorTemInKelvin": 0}
        # A new command also sends the brightness the lamp does not show.
        self.assertEqual(len(self.refresh_tick(300, colormode="rgb", rgb=[0, 180, 0])), 2)
        self.assertEqual(len(self.refresh_tick(330)), 2)

    def test_a_segment_target_uses_only_the_refresh_bound(self):
        selected = targets()
        selected[0].update(segment_count=7)
        self.controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000.0
        )
        self.status_left = {"brightness": 65, "color": {"r": 120, "g": 0, "b": 0},
                            "colorTemInKelvin": 0}
        stops = {"colormode": "rgb", "segments": [[120, 0, 0]]}
        self.assertTrue(self.refresh_tick(0, **stops))
        self.assertTrue(self.refresh_tick(30))
        self.assertTrue(self.refresh_tick(60))
        self.assertEqual(self.refresh_tick(90), [])
        self.assertEqual(self.refresh_tick(120), [])

    def test_streaming_still_refreshes_every_thirty_seconds(self):
        selected = targets()
        selected[0].update(segment_count=7)
        self.controller = adapter.GoveeController(
            selected, sender=self.send, clock=lambda: self.now, wall_clock=lambda: 1000.0
        )
        self.controller.set_streaming(True)
        self.status_left = {"brightness": 65, "color": {"r": 120, "g": 0, "b": 0},
                            "colorTemInKelvin": 0}
        self.refresh_tick(0, colormode="rgb", segments=[[120, 0, 0]])
        counts = [len(self.refresh_tick(at)) for at in (10, 29.5, 30, 45, 59.5, 60, 200)]
        self.assertEqual([bool(count) for count in counts],
                         [False, False, True, False, False, True, True])

    def test_native_off_or_expired_status_blocks_every_command(self):
        self.controller.submit(command(xy=(0.15, 0.06)))
        self.controller.update_statuses({LEFT: ({"onOff": 0}, 0.0)})
        self.controller.render()
        self.assertEqual(self.sent, [])
        self.controller.update_statuses({LEFT: ({"onOff": 1}, 0.0)})
        self.now = 0.8
        self.controller.render()
        self.assertEqual(self.sent, [])

    def test_shared_hue_sync_pause_blocks_output_and_reapplies_after_resume(self):
        self.controller.submit(command(transitiontime=0))
        self.controller.render()
        self.sent.clear()
        self.controller.pause_gate = lambda: False
        self.controller.render()
        self.assertEqual(self.sent, [])
        self.controller.pause_gate = lambda: True
        self.controller.render()
        self.assertTrue(self.sent)

    def test_sync_pauses_only_the_scenes_of_the_sync_rooms_lights(self):
        self.controller.submit(command(transitiontime=0))
        self.controller.render()
        self.sent.clear()
        self.controller.pause_gate = lambda: False
        # The lamp is in a room without the Sync Box: its scene goes on (#78).
        self.controller.sync_member = lambda light: False
        self.controller.submit(command(transitiontime=0, sequence=2, xy=(0.15, 0.06)))
        self.controller.render()
        self.assertTrue(self.sent)
        self.sent.clear()
        self.controller.sync_member = lambda light: True
        self.controller.submit(command(transitiontime=0, sequence=3, xy=(0.3, 0.3)))
        self.controller.render()
        self.assertEqual(self.sent, [])

    def test_positive_render_uses_only_color_and_brightness_for_pinned_id(self):
        self.controller.submit(command(xy=(0.15, 0.06)))
        self.now = 0.5
        self.controller.render()
        self.assertTrue(self.sent)
        self.assertEqual({row[0] for row in self.sent}, {LEFT})
        self.assertTrue(all(row[1] in {"colorwc", "brightness"} for row in self.sent))

    def test_udp_send_error_keeps_renderer_alive_and_retries_next_frame(self):
        self.controller.submit(command(transitiontime=0))
        self.controller.sender = lambda *args: (_ for _ in ()).throw(OSError("temporary UDP error"))
        self.controller.render()
        self.assertGreater(self.controller.rejected_sends["govee-left"], 0)
        self.controller.sender = self.send
        self.controller.render()
        self.assertTrue(self.sent)

    def test_per_device_packet_budget_counts_brightness_and_color_together(self):
        calibrated = targets()
        calibrated[0]["max_commands_per_second"] = 10
        sent = []
        controller = adapter.GoveeController(
            calibrated,
            sender=lambda device, cmd, data: sent.append((self.now, cmd)) or True,
            clock=lambda: self.now,
            wall_clock=lambda: 1000,
        )
        controller.update_statuses(self.controller.statuses)
        state = command(xy=(0.15, 0.06))["state"]
        state["bri"] = 127
        controller.submit(command(state=state))
        for tick in range(13):
            self.now = tick * 0.05
            controller.render()
        self.assertEqual(sorted({round(t, 2) for t, _ in sent}), [0, 0.2, 0.4, 0.6])
        self.assertTrue(
            all(sum(t == stamp for t, _ in sent) == 2 for stamp in {t for t, _ in sent})
        )

    def test_invalid_per_device_packet_budget_is_rejected(self):
        for limit in (0, -1, True, float("nan")):
            values = targets()
            values[0]["max_commands_per_second"] = limit
            with self.assertRaises(ValueError):
                adapter.GoveeController(values)

    def test_packet_budget_survives_flapping_power_and_shared_pause(self):
        for mode in ("power", "pause"):
            with self.subTest(mode=mode):
                configured = targets()
                configured[0]["max_commands_per_second"] = 10
                sent = []
                controller = adapter.GoveeController(
                    configured,
                    sender=lambda device, cmd, data: sent.append((self.now, cmd)) or True,
                    clock=lambda: self.now,
                    wall_clock=lambda: 1000,
                )
                controller.submit(command(transitiontime=0))
                for tick in range(20):
                    self.now = tick * 0.05
                    controller.update_statuses(
                        {
                            LEFT: (
                                {
                                    "onOff": int(mode != "power" or tick % 2 == 0),
                                    "brightness": 65,
                                    "color": {"r": 255, "g": 0, "b": 0},
                                },
                                self.now,
                            )
                        }
                    )
                    controller.pause_gate = lambda: mode != "pause" or tick % 2 == 0
                    controller.render()
                self.assertLessEqual(len(sent), 10)

    def test_unknown_side_and_stale_or_replayed_commands_are_rejected(self):
        with self.assertRaises(ValueError):
            self.controller.submit(command(light="third"))
        with self.assertRaises(ValueError):
            self.controller.submit(command(issued_at=990.0))
        self.assertTrue(self.controller.submit(command()))
        self.assertFalse(self.controller.submit(command()))

    def test_virtual_off_stops_output_without_switching_real_power(self):
        self.controller.submit(command(xy=(0.15, 0.06)))
        self.controller.submit(command(sequence=2, state={"on": False}))
        self.controller.render()
        self.assertEqual(self.sent, [])

    def test_static_recall_replaces_dynamic_transition_and_does_not_cycle(self):
        self.controller.submit(command(xy=(0.15, 0.06)))
        self.now = 1.0
        self.controller.submit(command(sequence=2, transitiontime=0))
        self.now = 100
        self.assertEqual(self.controller.target("govee-left")["rgb"], (255, 0, 0))

    def test_static_target_is_reapplied_after_native_off_on(self):
        self.controller.submit(command(transitiontime=0))
        self.controller.render()
        self.sent.clear()
        self.controller.update_statuses({LEFT: ({"onOff": 0}, 0.1)})
        self.now = 0.1
        self.controller.render()
        self.controller.update_statuses(
            {LEFT: ({"onOff": 1, "brightness": 100, "color": {"r": 0, "g": 0, "b": 255}}, 0.2)}
        )
        self.now = 0.2
        self.controller.render()
        self.assertTrue(
            any(
                name == "colorwc" and data["color"] == {"r": 255, "g": 0, "b": 0}
                for _, name, data in self.sent
            )
        )

    def test_invalid_inputs_and_duplicate_targets_fail_closed(self):
        for value in (float("nan"), -1, 2000):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.controller.submit(command(transitiontime=value))
        third = {"light": "device-" + "c" * 32, "device": "CC:CC:CC:CC:CC:CC:CC:CC",
                 "ip": "192.168.10.99"}
        # Any number of distinct lights is accepted ...
        self.assertEqual(set(adapter.GoveeController(targets() + [third]).by_light),
                         {"govee-left", "govee-right", third["light"]})
        # ... but a repeated light id, a repeated device and a missing id are not.
        for bad in ([third, {**third, "device": "DD:DD:DD:DD:DD:DD:DD:DD"}],
                    [third, {**third, "light": "device-" + "d" * 32}],
                    [{key: value for key, value in third.items() if key != "light"}]):
            with self.subTest(bad=len(bad)), self.assertRaises(ValueError):
                adapter.GoveeController(targets() + bad)

    def test_the_adapter_prunes_names_of_removed_lights(self):
        from lamp_names import GOVEE_LIMIT, LampNames

        with TemporaryDirectory(prefix="tmp_adapter_names_") as folder:
            registry = write_registry(folder, targets())
            names = LampNames(Path(folder) / "lamp-names.json")
            for light in ("govee-left", "govee-right", "device-" + "c" * 32):
                names.set(light, "Name " + light[-4:], "studio", GOVEE_LIMIT)
            self.assertEqual(adapter.prune_lamp_names(names, registry), ["device-" + "c" * 32])
            self.assertEqual(sorted(names.names()), ["govee-left", "govee-right"])
            # Nothing left to remove.
            self.assertEqual(adapter.prune_lamp_names(names, registry), [])

    def test_the_adapter_keeps_all_names_when_the_registry_lists_no_light(self):
        from lamp_names import GOVEE_LIMIT, LampNames

        from lights_can_communicate_v2_core.light_registry import LightRegistry

        with TemporaryDirectory(prefix="tmp_adapter_names_") as folder:
            names = LampNames(Path(folder) / "lamp-names.json")
            names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
            empty = LightRegistry.from_dict(write_registry(folder, targets()).to_dict()
                                            | {"lights": []})
            self.assertEqual(empty.ids, ())
            self.assertEqual(adapter.prune_lamp_names(names, empty), [])
            self.assertEqual(names.names(), {"govee-left": "Desk"})

    def test_the_adapter_reads_the_name_store_at_start_without_failing_on_an_error(self):
        # The seed is inside main(), so this checks its source: the call that seeds the
        # store sits in a try block that catches OSError and logs it.
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(adapter.main))
        guarded = [node for node in ast.walk(tree) if isinstance(node, ast.Try)
                   and any(isinstance(inner, ast.Call)
                           and ast.unparse(inner.func) == "lamp_names.ensure_seeded"
                           for statement in node.body for inner in ast.walk(statement))
                   and any(ast.unparse(handler.type) == "OSError" for handler in node.handlers)]
        self.assertEqual(len(guarded), 1)


if __name__ == "__main__":
    unittest.main()
