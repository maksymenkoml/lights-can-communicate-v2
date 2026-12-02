"""Pure layout projection contracts with hand-derived screen samples."""

import copy
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import sync_projection  # noqa: E402
from desk_layout import MIGRATED_DESK, validate_layout  # noqa: E402
from sync_projection import (  # noqa: E402
    _sample,
    _window_sample,
    light_entry,
    project_govee_frame,
    project_light_frame,
    project_native_frame,
    seat_projection,
)
from test_desk_layout import version_seven  # noqa: E402


def current(data):
    """Return a hand-written layout in the shape the projection reads (version 8).

    The desk becomes the piece at the room axis and the screen, a monitor on it, comes
    from the ``hue-monitor`` row and ``monitorInches``, as when a stored file loads.
    Nothing is rounded to the grid, so tests may use any height.
    """
    result = copy.deepcopy(data)
    monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
    result["furniture"] = [{"id": MIGRATED_DESK, "kind": "desk", "x": 100,
                            **result.pop("desk")}]
    result["screen"] = {"positionCm": copy.deepcopy(monitor["positionCm"]),
                        "inches": result.pop("monitorInches"), "on": MIGRATED_DESK}
    result["version"] = 8
    return result


def sync_profile(data):
    return sync_projection.sync_profile(current(data))


def scene_fade(data):
    return sync_projection.scene_fade(current(data))


def layout():
    # An 80 by 45 cm screen makes the physical-coordinate expectations simple.
    return {
        "version": 3,
        "room": "Office",
        "desk": {"width": 160, "height": 85},
        "monitorInches": math.hypot(80, 45) / 2.54,
        "devices": [
            {"id": key, "positionCm": {"x": x, "height": height}, "scale": 100}
            for key, x, height in (
                ("govee-left", 20, 60),
                ("govee-right", 180, 60),
                ("hue-monitor", 100, 110),
                ("play-left", 70, 40),
                ("play-center", 100, 40),
                ("play-right", 130, 40),
            )
        ],
    }


def frame(size=18):
    return {channel: (channel * 1000, channel * 2000, channel * 3000)
            for channel in range(size)}


class SyncProjectionTests(unittest.TestCase):
    def test_an_enrolled_hue_light_gets_one_zone_per_channel_along_its_orientation(self):
        new = "device-" + "a" * 32
        data = layout()
        data["devices"].append({"id": new, "positionCm": {"x": 100, "height": 20}, "scale": 100})
        plain = sync_profile(data)
        self.assertNotIn(new, plain["native_roles"])
        self.assertEqual(len(plain["lights"][new]["samples"]), 1)
        profile = sync_projection.sync_profile(current(data), {new: 3})
        self.assertEqual(profile["native_roles"],
                         ["hue-monitor", "play-left", "play-center", "play-right", new])
        entry = profile["lights"][new]
        self.assertEqual(len(entry["samples"]), 3)
        # Horizontal: left to right below the screen, 10 cm apart around x = 100.
        projector = sync_projection._Projector(current(data))
        self.assertEqual(entry["samples"], [projector.screen_point(x, 20) for x in (90, 100, 110)])
        data["devices"][-1]["orientation"] = "vertical"
        vertical = sync_projection.sync_profile(current(data), {new: 3})["lights"][new]
        self.assertEqual(vertical["samples"],
                         [projector.screen_point(100, h) for h in (10, 20, 30)])
        # A light outside the composition is not driven.
        data["devices"][-1]["syncRole"] = "own"
        self.assertNotIn(new, sync_projection.sync_profile(current(data), {new: 3})["native_roles"])
        # The migrated profile is unchanged by an enrolled light that has no row.
        self.assertEqual(sync_projection.sync_profile(current(layout()), {new: 3}),
                         sync_profile(layout()))

    def test_lights_map_covers_composed_roles_only(self):
        data = layout()
        profile = sync_profile(data)
        self.assertEqual(list(profile["lights"]), [
            "govee-left", "govee-right", "hue-monitor", "play-left", "play-center", "play-right"])
        self.assertEqual({key: (len(entry["samples"]), len(entry["gains"]))
                          for key, entry in profile["lights"].items()},
                         {"govee-left": (7, 7), "govee-right": (7, 7), "hue-monitor": (9, 9),
                          "play-left": (1, 1), "play-center": (1, 1), "play-right": (1, 1)})
        data["devices"][1]["enabled"] = False
        data["devices"][4]["syncRole"] = "own"
        data["devices"][5]["syncRole"] = "off"
        profile = sync_profile(data)
        self.assertEqual(list(profile["lights"]),
                         ["govee-left", "hue-monitor", "play-left"])
        self.assertEqual(profile["enabled_roles"], ["left", "hue-monitor", "play-left"])
        # The legacy keys stay derived from the same geometry for every role row.
        self.assertEqual(profile["govee"]["left"]["samples"],
                         profile["lights"]["govee-left"]["samples"])
        self.assertEqual(profile["govee"]["left"]["gains"],
                         profile["lights"]["govee-left"]["gains"])
        self.assertEqual(profile["strip_gains"], profile["lights"]["hue-monitor"]["gains"])
        self.assertEqual([profile["plays"]["play-left"]], profile["lights"]["play-left"]["samples"])
        self.assertEqual([profile["play_gains"]["play-left"]],
                         profile["lights"]["play-left"]["gains"])
        self.assertIn("right", profile["govee"])

    def test_lights_map_includes_composed_devices_not_drawings(self):
        data = layout()
        device = {"id": "device-" + "a" * 32, "scale": 80,
                  "positionCm": {"x": 230, "height": 120}, "orientation": "horizontal",
                  "name": "Extra", "model": "X", "shape": "bar", "zones": 1}
        drawing = {"id": "virtual-sketch", "scale": 80,
                   "positionCm": {"x": -30, "height": 120}, "orientation": "horizontal",
                   "name": "Sketch", "shape": "bar"}
        excluded = dict(device, id="device-" + "b" * 32, syncRole="own")
        data["devices"] += [device, drawing, excluded]
        profile = sync_profile(data)
        self.assertIn(device["id"], profile["lights"])
        self.assertNotIn(drawing["id"], profile["lights"])
        self.assertNotIn(excluded["id"], profile["lights"])
        self.assertNotIn("fade_cm", profile["lights"][device["id"]])
        self.assertIn("fade_cm", profile["lights"]["govee-left"])
        frame = {channel: (channel * 1000, 0, 0) for channel in range(2, 14)}
        self.assertEqual(len(project_light_frame(frame, device["id"], profile)), 1)
        self.assertIn("play-center", profile["plays"])

    def test_screen_anchors_hit_capture_channels(self):
        raw = frame()
        for inches, x, height in ((32, 100, 110), (43, 60, 135), (55, 105, 40), (19.5, -35, 120),
                                  (math.hypot(80, 45) / 2.54, 100, 110)):
            data = layout()
            data["monitorInches"] = inches
            data["devices"][2]["positionCm"] = {"x": x, "height": height}
            profile = sync_profile(data)
            entry = profile["lights"]["hue-monitor"]
            with self.subTest(inches=inches, x=x, height=height):
                self.assertEqual([_sample(raw, point) for point in entry["samples"]],
                                 [raw[channel] for channel in range(2, 11)])
                self.assertEqual(entry["gains"], profile["strip_gains"])

    def test_project_light_frame_hidden_zones_black(self):
        data = layout()
        profile = sync_profile(data)
        raw = frame()
        left = project_light_frame(raw, "govee-left", profile)
        self.assertEqual(left, project_govee_frame(raw, "left", profile))
        self.assertEqual(left[:3], [(0, 0, 0)] * 3)
        self.assertNotEqual(left[3], (0, 0, 0))
        # A fully hidden light is black without an error.
        data["desk"]["height"] = 300
        data["syncZone"] = {"version": 1, "points": [
            {"u": -2, "h": 0}, {"u": 2, "h": 0}, {"u": 2, "h": -5}, {"u": 1, "h": -5},
            {"u": -1, "h": -5}, {"u": -2, "h": -5.5}]}
        hidden = sync_profile(data)
        self.assertEqual(hidden["lights"]["govee-left"]["samples"], [None] * 7)
        self.assertEqual(project_light_frame(raw, "govee-left", hidden), [(0, 0, 0)] * 7)
        self.assertEqual(project_govee_frame(raw, "left", hidden), [(0, 0, 0)] * 7)
        with self.assertRaises(ValueError):
            project_light_frame(raw, "govee-unknown", profile)
        with self.assertRaises(ValueError):
            project_light_frame({}, "govee-left", profile)

    def test_native_projection_matches_light_projection_of_the_same_light(self):
        profile = sync_profile(layout())
        raw = frame()
        native = project_native_frame(raw, profile)
        for key, channel in (("play-left", 11), ("play-center", 12), ("play-right", 13)):
            self.assertEqual([native[channel]], project_light_frame(raw, key, profile))
        self.assertEqual([native[channel] for channel in range(2, 11)],
                         project_light_frame(raw, "hue-monitor", profile))

    def test_generic_point_light(self):
        data = layout()
        extra = {"id": "device-" + "c" * 32, "model": "X1",
                 "positionCm": {"x": 70, "height": 120}, "scale": 100}
        entry = light_entry(extra, current(data))
        self.assertEqual(len(entry["samples"]), 1)
        self.assertEqual(len(entry["gains"]), 1)
        self.assertEqual(entry["gains"], [1])
        raw = frame()
        profile = {"lights": {extra["id"]: entry}}
        self.assertEqual(project_light_frame(raw, extra["id"], profile),
                         [_sample(raw, entry["samples"][0])])
        # The same placement as a Play light gives the same sample and gain.
        play = {"id": "play-left", "positionCm": extra["positionCm"]}
        self.assertEqual(light_entry(play, current(data)), entry)
        # A deep light is dark and a Govee model with segments gets its seven zones.
        deep = dict(extra, positionCm={"x": 70, "height": 20})
        self.assertEqual(light_entry(deep, current(data))["gains"], [0])
        floor = dict(extra, model="H6076", positionCm={"x": 50, "height": 60})
        self.assertEqual(len(light_entry(floor, current(data))["gains"]), 7)

    def test_default_floor_lamps_fade_below_desk_and_keep_upper_samples(self):
        profile = sync_profile(layout())
        for side, u in (("left", 0), ("right", 1)):
            self.assertEqual(profile["govee"][side]["visible"], [False] * 3 + [True] * 4)
            samples = profile["govee"][side]["samples"]
            self.assertEqual(samples[:3], [None] * 3)
            self.assertEqual(samples[3], (u, 0))
            self.assertGreater(samples[4][1], 11 / 630)
            self.assertLess(samples[4][1], 26 / 315)
            for point, v in zip(samples[5:], (89 / 210, 523 / 630)):
                self.assertAlmostEqual(point[0], u)
                self.assertAlmostEqual(point[1], v)

    def test_raising_base_above_desk_exposes_all_seven_segments(self):
        data = layout()
        data["devices"][0]["positionCm"]["height"] = 150
        profile = sync_profile(data)
        self.assertEqual(profile["govee"]["left"]["visible"], [True] * 7)
        self.assertTrue(all(point is not None for point in profile["govee"]["left"]["samples"]))
        self.assertEqual(profile["govee"]["left"]["samples"][-1], (0, 1))

    def test_segment_that_ends_at_lower_fade_boundary_is_hidden(self):
        data = layout()
        data["desk"]["height"] = 6 + 4 * 128 / 7 + 15
        samples = sync_profile(data)["govee"]["left"]["samples"]
        self.assertEqual(samples[:4], [None] * 4)
        self.assertIsNotNone(samples[4])

    def test_monitor_size_and_position_change_samples_without_moving_capture_palette(self):
        data = layout()
        before = sync_profile(data)
        data["monitorInches"] *= 1.1
        larger = sync_profile(data)
        self.assertNotEqual(larger["govee"], before["govee"])
        data["devices"][2]["positionCm"]["height"] += 5
        moved = sync_profile(data)
        self.assertLess(moved["govee"]["left"]["samples"][4][1],
                        larger["govee"]["left"]["samples"][4][1])
        raw = frame()
        projected = project_native_frame(raw, moved)
        self.assertEqual({key: projected[key] for key in range(2, 11)},
                         {key: raw[key] for key in range(2, 11)})

    def test_deep_play_is_dark_and_near_play_orientation_has_no_effect(self):
        data = layout()
        before = sync_profile(data)
        self.assertEqual(before["plays"], {
            "play-left": (0.125, 0), "play-center": (0.5, 0), "play-right": (0.875, 0),
        })
        self.assertEqual(set(before['play_gains'].values()), {0})
        data["devices"][3]["positionCm"]["height"] = 80
        data["devices"][3]["orientation"] = "vertical"
        self.assertEqual(sync_profile(data)["plays"], before["plays"])
        vertical = sync_profile(data)
        self.assertGreater(vertical['play_gains']['play-left'], 0)
        data['devices'][3]['orientation'] = 'horizontal'
        self.assertEqual(sync_profile(data)['play_gains'], vertical['play_gains'])

    def test_interior_sample_uses_nearest_edge_and_outside_sample_clamps_to_corner(self):
        data = layout()
        data["devices"][3]["positionCm"] = {"x": 65, "height": 110}
        data["devices"][4]["positionCm"] = {"x": 200, "height": 200}
        plays = sync_profile(data)["plays"]
        self.assertEqual(plays["play-left"], (0, 0.5))
        self.assertEqual(plays["play-center"], (1, 1))

    def test_native_projection_interpolates_bottom_palette_from_original_frame(self):
        data = layout()
        for row in data['devices'][3:]:
            row['positionCm']['height'] = 85
        profile = sync_profile(data)
        raw = frame()
        original = copy.deepcopy(raw)
        projected = project_native_frame(raw, profile)
        self.assertEqual(projected[11], (6500, 13000, 19500))
        self.assertEqual(projected[12], (12000, 24000, 36000))
        self.assertEqual(projected[13], (11500, 23000, 34500))
        self.assertEqual(raw, original)
        self.assertIsNot(projected, raw)
        self.assertEqual(set(projected), set(raw))
        self.assertEqual(projected[14], raw[14])

    def test_govee_projection_interpolates_rgb16_without_brightness(self):
        profile = sync_profile(layout())
        profile["govee"]["left"]["samples"] = [
            None, (0, 0.25), (0, 0.75), (0.125, 1), (0.875, 1), (1, 0.25), (1, 0),
        ]
        profile['govee']['left']['gains'] = [1]*7
        raw = frame(14)
        self.assertEqual(project_govee_frame(raw, "left", profile), [
            (0, 0, 0), (2500, 5000, 7500), (3500, 7000, 10500),
            (4500, 9000, 13500), (7500, 15000, 22500),
            (9500, 19000, 28500), (10000, 20000, 30000),
        ])
        self.assertEqual(raw, frame(14))

    def test_disabled_roles_are_excluded_native_raw_colors_retained_and_govee_black(self):
        data = layout()
        for index in (0, 2, 3):
            data["devices"][index]["enabled"] = False
        profile = sync_profile(data)
        self.assertEqual(profile["enabled_roles"], ["right", "play-center", "play-right"])
        self.assertEqual(profile["native_roles"], ["play-center", "play-right"])
        raw = frame()
        self.assertEqual(project_native_frame(raw, profile)[11], raw[11])
        self.assertEqual(project_govee_frame(raw, "left", profile), [(0, 0, 0)] * 7)
        self.assertNotEqual(project_govee_frame(raw, "right", profile), [(0, 0, 0)] * 7)

    def test_missing_migrated_rows_leave_the_profile_and_scene_fade_without_them(self):
        data = current(layout())
        data["devices"] = [row for row in data["devices"]
                           if row["id"] in ("govee-right", "play-center")]
        profile = sync_projection.sync_profile(data)
        self.assertEqual(profile["enabled_roles"], ["right", "play-center"])
        self.assertEqual(profile["native_roles"], ["play-center"])
        self.assertEqual(sorted(profile["lights"]), ["govee-right", "play-center"])
        self.assertEqual((list(profile["govee"]), list(profile["plays"])),
                         (["right"], ["play-center"]))
        self.assertNotIn("strip_gains", profile)
        raw = frame()
        native = project_native_frame(raw, profile)
        self.assertEqual(native[2], raw[2], "no strip row leaves its channels untouched")
        self.assertEqual(sorted(sync_projection.scene_fade(data)),
                         ["govee-right", "play-center"])
        # An empty layout has no lights at all.
        data["devices"] = []
        empty = sync_projection.sync_profile(data)
        self.assertEqual((empty["enabled_roles"], empty["lights"]), ([], {}))
        self.assertEqual(sync_projection.scene_fade(data), {})

    def test_signature_ignores_metadata_scale_orientation_and_row_order(self):
        data = layout()
        before = sync_profile(data)
        self.assertEqual(before["basis"], "screen-perimeter-v1")
        self.assertEqual(len(before["signature"]), 64)
        int(before["signature"], 16)
        data["room"] = "Renamed"
        for row in data["devices"]:
            row.update(scale=20, name="Renamed", orientation="vertical", enabled=True)
        data["devices"].reverse()
        self.assertEqual(sync_profile(data)["signature"], before["signature"])
        data["devices"][0]["positionCm"]["x"] -= 5
        self.assertNotEqual(sync_profile(data)["signature"], before["signature"])
        data = layout()
        data["devices"][0]["enabled"] = False
        self.assertNotEqual(sync_profile(data)["signature"], before["signature"])

    def test_malformed_frames_fail_closed_even_for_disabled_roles(self):
        profile = sync_profile(layout())
        profile["enabled_roles"] = []
        profile["native_roles"] = []
        bad_frames = [None, [], {key: rgb for key, rgb in frame().items() if key != 12}]
        for color in ((-1, 0, 0), (65536, 0, 0), (1.5, 0, 0), (True, 0, 0),
                      (0, 0), "RGB"):
            raw = frame()
            raw[17] = color
            bad_frames.append(raw)
        for raw in bad_frames:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    project_native_frame(raw, profile)
                with self.assertRaises(ValueError):
                    project_govee_frame(raw, "left", profile)

    def test_unknown_govee_side_is_rejected(self):
        with self.assertRaises(ValueError):
            project_govee_frame(frame(), "extra", sync_profile(layout()))


    def test_a_room_without_furniture_or_a_screen_has_full_scene_gains(self):
        data = current(layout())
        del data["screen"]
        data["furniture"] = []
        data["sceneFalloff"] = True
        gains = sync_projection.scene_fade(data)
        self.assertTrue(gains)
        flat = [gain for value in gains.values()
                for gain in (value if isinstance(value, list) else [value])]
        self.assertTrue(all(gain == 1 for gain in flat), gains)
        # The Monitor Strip is an ordinary light there: its zones have no samples.
        entry = light_entry(next(row for row in data["devices"] if row["id"] == "hue-monitor"),
                            data)
        self.assertEqual(entry["gains"], [1])
        self.assertEqual(entry["samples"], [None])


def room(depths=None, seat=None):
    """The validated version 7 desk room with the given depth per row (default: the wall)."""
    data = validate_layout(version_seven())
    for row in data["devices"]:
        row["positionCm"]["depth"] = (depths or {}).get(row["id"], 0)
    if seat is not None:
        data["seat"] = seat
    return data


def row_of(data, key):
    return next(row for row in data["devices"] if row["id"] == key)


def centre_distance(point):
    return math.hypot(point[0] - 0.5, point[1] - 0.5)


class SyncDepthTests(unittest.TestCase):
    def test_a_light_at_the_wall_samples_as_before(self):
        # Pinned from the code before depth existed, on the version 7 desk room.
        pinned = {
            "govee-left": ([None, None, None, (0, 0), (0, 0), (0, 0.4139596937069468),
                            (0, 0.8728413272698972)],
                           [0, 0, 0, 0.12914717633084963, 0.9606965736691502, 1, 1]),
            "govee-right": ([None, None, None, (1, 0), (1, 0), (1, 0.4139596937069468),
                             (1, 0.8728413272698972)],
                            [0, 0, 0, 0.12914717633084963, 0.9606965736691502, 1, 1]),
            "hue-monitor": ([(0, 0.0), (0, 0.5), (0, 1.0), (0.25, 1), (0.5, 1), (0.75, 1),
                             (1, 1.0), (1, 0.5), (1, 0.0)], [1] * 9),
            "play-left": ([(0.07652036746387902, 0)], [0]),
            "play-center": ([(0.5, 0)], [0]),
            "play-right": ([(0.923479632536121, 0)], [0]),
        }
        data = room()
        for key, (samples, gains) in pinned.items():
            entry = light_entry(row_of(data, key), data)
            with self.subTest(light=key):
                self.assertEqual(entry["samples"], samples)
                self.assertEqual(entry["gains"], gains)
                self.assertEqual(entry["spreads"], [0.0] * len(samples))
        self.assertEqual(light_entry(row_of(data, "govee-left"), data)["fade_cm"], 15.0)

    def test_a_light_closer_to_the_seat_samples_farther_out(self):
        samples = {}
        for depth in (0, 60):
            data = room({"play-left": depth})
            row_of(data, "play-left")["positionCm"].update(x=35, height=105)
            samples[depth] = light_entry(row_of(data, "play-left"), data)["samples"][0]
        self.assertGreater(centre_distance(samples[60]), centre_distance(samples[0]))

    def test_a_light_behind_the_seat_takes_its_side_edge(self):
        data = room({"govee-left": 200})
        row_of(data, "govee-left")["positionCm"]["x"] = -100
        self.assertEqual(data["seat"]["depth"], 130)
        entry = light_entry(row_of(data, "govee-left"), data)
        points = [point for point in entry["samples"] if point is not None]
        self.assertTrue(points)
        self.assertTrue(all(point[0] == 0 for point in points), points)

    def test_a_light_at_the_eye_has_finite_samples(self):
        data = room({"play-center": 130})
        row_of(data, "play-center")["positionCm"].update(x=100, height=115)
        profile = sync_projection.sync_profile(data)
        self.assertEqual(profile["lights"]["play-center"]["samples"], [(0.5, 1)])
        self.assertEqual(profile["plays"]["play-center"], (0.5, 1))
        self.assertIsNone(seat_projection((100, 115), 130, data["seat"]))

    def test_the_projection_is_the_seat_ray_to_the_wall(self):
        seat = {"x": 100, "depth": 130, "height": 115}
        self.assertEqual(seat_projection((70, 40), 0, seat), (70, 40))
        x, height = seat_projection((70, 85), 65, seat)
        self.assertAlmostEqual(x, 40)
        self.assertAlmostEqual(height, 55)
        # At or past the seat's depth only the direction counts, far along the ray.
        x, height = seat_projection((50, 100), 130, seat)
        self.assertLess(x, -1e5)
        self.assertLess(height, 115)
        self.assertTrue(math.isfinite(x) and math.isfinite(height))
        self.assertEqual(seat_projection((100, 140), 200, seat), (100, 115 + 25 * 1e4))

    def test_spread_grows_with_depth(self):
        for depth, spread in ((0, 0.0), (150, 0.25), (300, 0.5)):
            data = room({"play-left": depth, "govee-left": depth})
            with self.subTest(depth=depth):
                self.assertEqual(light_entry(row_of(data, "play-left"), data)["spreads"],
                                 [spread])
                self.assertEqual(light_entry(row_of(data, "govee-left"), data)["spreads"],
                                 [spread] * 7)

    def test_a_spread_sample_averages_the_window(self):
        raw = frame()
        point = (0.5, 1)
        self.assertEqual(_window_sample(raw, point, 0), _sample(raw, point))
        # Top edge distance 1.5: the window runs from 1.0 to 2.0 in nine steps.
        samples = [_sample(raw, (step / 8, 1)) for step in range(9)]
        mean = tuple(round(sum(color[channel] for color in samples) / 9) for channel in range(3))
        self.assertEqual(_window_sample(raw, point, 0.5), mean)
        # Across the kink of the palette at distance 3.25 the window differs from the point.
        kink = (0.75, 0)
        self.assertNotEqual(_window_sample(raw, kink, 0.25), _sample(raw, kink))
        # The window wraps round the bottom-left corner: distances -0.1 to 0.2.
        points = [(-distance, 0) if distance < 0 else (0, distance)
                  for distance in (0.05 - 0.15 + step * 0.0375 for step in range(9))]
        colors = [_sample(raw, point) for point in points]
        mean = tuple(round(sum(color[channel] for color in colors) / 9) for channel in range(3))
        self.assertEqual(_window_sample(raw, (0, 0.05), 0.15), mean)

    def test_the_monitor_strip_ignores_depth_and_seat(self):
        base = room()
        reference = light_entry(row_of(base, "hue-monitor"), base)
        moved = room(seat={"x": 40, "depth": 200, "height": 160})
        moved["screen"]["positionCm"]["depth"] = 60
        row_of(moved, "hue-monitor")["positionCm"]["depth"] = 80
        self.assertEqual(light_entry(row_of(moved, "hue-monitor"), moved), reference)
        self.assertEqual(reference["spreads"], [0.0] * 9)

    def test_the_fade_uses_the_lights_own_place(self):
        near, far = room(), room({"play-left": 20})
        for data in (near, far):
            row_of(data, "play-left")["positionCm"].update(x=70, height=85)
        self.assertEqual(light_entry(row_of(far, "play-left"), far)["gains"],
                         light_entry(row_of(near, "play-left"), near)["gains"])
        floor, deep = room(), room({"govee-left": 40})
        self.assertEqual(light_entry(row_of(deep, "govee-left"), deep)["gains"],
                         light_entry(row_of(floor, "govee-left"), floor)["gains"])
        self.assertEqual(light_entry(row_of(deep, "govee-left"), deep)["fade_cm"],
                         light_entry(row_of(floor, "govee-left"), floor)["fade_cm"])

    def test_a_room_without_a_screen_has_no_projection_change(self):
        flat, deep = room(), room({"play-left": 100, "govee-left": 100})
        for data in (flat, deep):
            del data["screen"], data["seat"]
        for key in ("play-left", "govee-left"):
            self.assertEqual(light_entry(row_of(deep, key), deep),
                             light_entry(row_of(flat, key), flat))
        self.assertEqual(light_entry(row_of(deep, "play-left"), deep)["spreads"], [0.0])

    def test_the_profile_carries_the_spreads_and_the_frames_use_them(self):
        data = room({"play-left": 150, "govee-right": 300})
        row_of(data, "play-left")["positionCm"].update(x=70, height=85)
        profile = sync_projection.sync_profile(data)
        self.assertEqual(profile["play_spreads"]["play-left"], 0.25)
        self.assertEqual(profile["play_spreads"]["play-center"], 0.0)
        self.assertEqual(profile["govee"]["right"]["spreads"], [0.5] * 7)
        self.assertEqual(profile["govee"]["left"]["spreads"], [0.0] * 7)
        raw = frame()
        entry = profile["lights"]["play-left"]
        self.assertEqual(
            project_light_frame(raw, "play-left", profile),
            [sync_projection._attenuate(_window_sample(raw, entry["samples"][0], 0.25),
                                        entry["gains"][0])])
        # Without gains of zero the native frame and the light frame agree.
        profile["play_gains"]["play-left"] = 1
        profile["lights"]["play-left"]["gains"] = [1]
        self.assertEqual(project_native_frame(raw, profile)[11],
                         project_light_frame(raw, "play-left", profile)[0])
        # Profiles without spreads (older callers) project as before.
        for key in ("play_spreads",):
            del profile[key]
        del profile["govee"]["right"]["spreads"]
        del entry["spreads"]
        self.assertEqual(project_native_frame(raw, profile)[11],
                         sync_projection._attenuate(_sample(raw, entry["samples"][0]), 1))
        self.assertEqual(len(project_govee_frame(raw, "right", profile)), 7)

if __name__ == "__main__":
    unittest.main()
