import copy
import errno
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from desk_layout import (  # noqa: E402
    LAYOUT_VERSION,
    MIGRATED_DESK,
    ROLES,
    SEAT_DEFAULT,
    LayoutStore,
    layout_event,
    positions,
    screen_size,
    screen_support,
    validate_layout,
)


def layout():
    rows = [
        ("govee-left", 20, 60, 65),
        ("govee-right", 180, 60, 65),
        ("hue-monitor", 100, 110, 100),
        ("play-left", 70, 40, 100),
        ("play-center", 100, 40, 50),
        ("play-right", 130, 40, 100),
    ]
    return {
        "version": 3,
        "gridStepCm": 5,
        "room": "Office",
        "desk": {"width": 160, "height": 85},
        "monitorInches": 32,
        "devices": [
            {
                "id": key,
                "scale": scale,
                "positionCm": {"x": x, "height": h},
                "orientation": "horizontal",
            }
            for key, x, h, scale in rows
        ],
    }


def version_seven():
    data = layout()
    data["version"] = 7
    del data["monitorInches"]
    data["screen"] = {"positionCm": {"x": 100, "height": 110}, "inches": 32}
    return data


def version_eight(data=None):
    """The version 8 file that a validated layout was migrated from: no depth, no seat."""
    old = copy.deepcopy(data if data is not None else validate_layout(version_seven()))
    old["version"] = 8
    old.pop("seat", None)
    for piece in old["furniture"]:
        del piece["depth"], piece["deep"]
    for row in old["devices"]:
        del row["positionCm"]["depth"]
    if old.get("screen"):
        del old["screen"]["positionCm"]["depth"]
    return old


def named(**names):
    data = layout()
    data["version"] = 5
    for row in data["devices"]:
        if row["id"] in names:
            row["name"] = names[row["id"]]
    return data


def version_nine(**names):
    """The stored version 9 file of a layout: depths, a seat and role names."""
    data = validate_layout(version_seven())
    data["version"] = 9
    for row in data["devices"]:
        if row["id"] in names:
            row["name"] = names[row["id"]]
    return data


class LayoutTests(unittest.TestCase):
    def test_version_10_is_written_without_role_names(self):
        with TemporaryDirectory(prefix="tmp_layout_v10_") as folder:
            path = Path(folder) / "layout.json"
            store = LayoutStore(path)
            store.save(validate_layout(version_seven()))
            self.assertEqual(json.loads(path.read_text())["version"], 10)
            self.assertEqual(LAYOUT_VERSION, 10)
            stored = json.loads(path.read_text())
            self.assertTrue(all("name" not in row for row in stored["devices"]))

    def test_a_version_10_role_name_is_refused(self):
        for name in ("Desk left", None, ""):
            data = validate_layout(version_seven())
            data["devices"][0]["name"] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_layout(data)

    def test_an_older_role_name_is_ignored_by_normalization(self):
        result = validate_layout(named(**{"govee-left": "  Desk left  ", "play-center": "C" * 32,
                                          "govee-right": 5, "hue-monitor": None}))
        self.assertTrue(all("name" not in row for row in result["devices"]))
        self.assertEqual(result["version"], LAYOUT_VERSION)

    def test_a_version_9_file_still_loads_and_yields_its_role_names(self):
        with TemporaryDirectory(prefix="tmp_layout_v9_") as folder:
            path = Path(folder) / "layout.json"
            old = version_nine(**{"govee-left": "Desk left"})
            path.write_text(json.dumps(old))
            store = LayoutStore(path)
            self.assertEqual(store.snapshot()["version"], LAYOUT_VERSION)
            self.assertTrue(all("name" not in row for row in store.snapshot()["devices"]))
            self.assertEqual(store.legacy_role_names(), {"govee-left": "Desk left"})
            # The file is read as it is on disk, not from the normalized snapshot.
            store.save(store.snapshot())
            self.assertEqual(store.legacy_role_names(), {})

    def test_an_unreadable_file_is_no_empty_seed(self):
        # A read error is not "no names": the name store retries its seed, and a layout
        # save waits, instead of losing the role names.
        with TemporaryDirectory(prefix="tmp_layout_v9_") as folder:
            path = Path(folder) / "layout.json"
            path.write_text(json.dumps(version_nine(**{"govee-left": "Desk left"})))
            store = LayoutStore(path)
            with mock.patch.object(Path, "read_text", side_effect=OSError(errno.EIO, "io")):
                with self.assertRaises(OSError):
                    store.legacy_role_names()
            self.assertEqual(store.legacy_role_names(), {"govee-left": "Desk left"})
            self.assertEqual(LayoutStore(Path(folder) / "missing.json").legacy_role_names(), {})

    def test_legacy_role_names_follow_the_old_name_rules(self):
        valid = {"govee-left": "  Desk left  ", "play-center": "C" * 32,
                 "govee-right": "R" * 35, "hue-monitor": " " + "x" * 32 + " "}
        invalid = {"play-left": "x" * 33, "play-right": "tab\there"}
        with TemporaryDirectory(prefix="tmp_layout_legacy_") as folder:
            path = Path(folder) / "layout.json"
            store = LayoutStore(path)
            self.assertEqual(store.legacy_role_names(), {})
            path.write_text(json.dumps(version_nine(**valid, **invalid)))
            self.assertEqual(store.legacy_role_names(),
                             {"govee-left": "Desk left", "play-center": "C" * 32,
                              "govee-right": "R" * 35, "hue-monitor": "x" * 32})
            for role, name in (("govee-left", ""), ("govee-left", "   "), ("govee-left", "x" * 36),
                               ("govee-left", "line\nbreak"), ("govee-left", "bell\x07"),
                               ("govee-left", "nul\x00"), ("govee-left", "zero\u200bwidth"),
                               ("govee-left", 5), ("govee-left", ["x"]), ("govee-left", None)):
                path.write_text(json.dumps(version_nine(**{role: name})))
                with self.subTest(name=name):
                    self.assertEqual(store.legacy_role_names(), {})
            path.write_text("{broken")
            self.assertEqual(store.legacy_role_names(), {})
            # Only role rows count, and a version 10 file carries none.
            data = version_nine(**{"govee-left": "Desk left"})
            data["devices"].append({"id": "virtual-abc", "scale": 50, "shape": "bar",
                                    "positionCm": {"x": 50, "height": 40, "depth": 30},
                                    "name": "Virtual"})
            path.write_text(json.dumps(data))
            self.assertEqual(store.legacy_role_names(), {"govee-left": "Desk left"})
            data["version"] = 10
            path.write_text(json.dumps(data))
            self.assertEqual(store.legacy_role_names(), {})

    def test_names_of_unbound_rows_keep_their_rules(self):
        data = layout()
        data["devices"].append({"id": "virtual-abc", "scale": 50, "shape": "bar",
                                "positionCm": {"x": 50, "height": 40}, "name": "x" * 35})
        self.assertEqual(validate_layout(data)["devices"][-1]["name"], "x" * 35)
        data["devices"][-1]["name"] = "x" * 36
        with self.assertRaises(ValueError):
            validate_layout(data)

    def test_layout_event_retains_complete_entertainment_resource(self):
        resource = {
            "id": "desk-area", "type": "entertainment_configuration",
            "status": "active", "configuration_type": "monitor",
            "metadata": {"name": "Desk"},
            "stream_proxy": {"mode": "auto", "node": {"rid": "proxy"}},
            "channels": [{"channel_id": 0}],
            "locations": {"service_locations": []},
            "light_services": [{"rid": "lamp", "rtype": "light"}],
        }
        event = layout_event(resource)
        self.assertEqual(event["type"], "update")
        self.assertEqual(event["data"], [resource])
        resource["metadata"]["name"] = "Later edit"
        self.assertEqual(event["data"][0]["metadata"]["name"], "Desk")

    def test_response_revision_is_computed_from_the_returned_snapshot(self):
        with TemporaryDirectory(prefix="tmp_layout_revision_") as folder:
            store = LayoutStore(Path(folder) / "layout.json")
            expected = store.save(layout())
            store.revision = lambda: (_ for _ in ()).throw(
                AssertionError("second independent read")
            )
            self.assertEqual(store.response(), expected)

    def test_v6_migrates_screen_from_monitor_row(self):
        data = layout()
        data["version"] = 6
        data["monitorInches"] = 43
        data["devices"][2]["positionCm"] = {"x": 60, "height": 130}
        result = validate_layout(data)
        self.assertEqual(result["screen"], {"positionCm": {"x": 60, "height": 130, "depth": 15},
                                            "inches": 43, "on": MIGRATED_DESK})
        self.assertNotIn("monitorInches", result)
        monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
        self.assertEqual(monitor["positionCm"], {"x": 60, "height": 130, "depth": 15})

    def test_v6_screen_keeps_the_height_raised_by_the_minimum(self):
        data = layout()
        data["version"] = 6
        data["monitorInches"] = 55
        data["devices"][2]["positionCm"]["height"] = 20
        result = validate_layout(data)
        self.assertEqual(result["screen"]["positionCm"], {"x": 100, "height": 40, "depth": 15})
        monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
        self.assertEqual(monitor["positionCm"]["height"], 40)

    def test_v7_requires_screen_and_rejects_monitor_inches(self):
        data = version_seven()
        broken = copy.deepcopy(data)
        del broken["screen"]
        with self.assertRaises(ValueError):
            validate_layout(broken)
        broken = copy.deepcopy(data)
        broken["monitorInches"] = 32
        with self.assertRaises(ValueError):
            validate_layout(broken)
        legacy = layout()
        legacy["screen"] = copy.deepcopy(data["screen"])
        with self.assertRaises(ValueError):
            validate_layout(legacy)
        for key, extra in (("desk", {"width": 160, "height": 85}), ("monitorInches", 32)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_layout({**validate_layout(data), key: extra})

    def test_older_versions_migrate_to_furniture_and_a_monitor(self):
        for data in (layout(), version_seven()):
            with self.subTest(version=data["version"]):
                data["desk"] = {"width": 140, "height": 75}
                result = validate_layout(data)
                self.assertEqual(result["furniture"], [{"id": MIGRATED_DESK, "kind": "desk",
                                                        "x": 100, "width": 140, "height": 75,
                                                        "depth": 0, "deep": 70}])
                self.assertEqual(set(result["screen"]), {"positionCm", "inches", "on"})
                self.assertEqual(result["screen"]["on"], MIGRATED_DESK)
                self.assertNotIn("desk", result)
                self.assertNotIn("monitorInches", result)
                self.assertEqual(screen_support(result)["id"], MIGRATED_DESK)
                self.assertEqual(validate_layout(result), result, "version eight round-trips")

    def test_furniture_ranges_and_ids(self):
        base = validate_layout(layout())

        def with_pieces(*pieces):
            return {**base, "furniture": list(pieces)}

        def piece(identifier="piece-0000000a", kind="cabinet", width=45, height=55, x=230):
            return {"id": identifier, "kind": kind, "x": x, "width": width, "height": height,
                    "depth": 0, "deep": 40}

        accepted = validate_layout(with_pieces(base["furniture"][0], piece(width=20, height=150),
                                               piece("piece-0000000b", width=300, height=20)))
        self.assertEqual(len(accepted["furniture"]), 3)
        for bad in (piece(width=19), piece(height=151), piece(kind="desk", width=79),
                    piece(kind="bed"), piece(identifier="desk-1"), piece(x=231),
                    {**piece(), "colour": "red"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_layout(with_pieces(base["furniture"][0], bad))
        with self.assertRaises(ValueError):
            validate_layout(with_pieces(base["furniture"][0], piece(MIGRATED_DESK)))
        too_many = [piece("piece-%08x" % index) for index in range(13)]
        with self.assertRaises(ValueError):
            validate_layout({**base, "furniture": too_many, "screen": None})

    def test_the_screen_is_optional_and_stands_on_a_piece_of_the_room(self):
        base = validate_layout(layout())
        bare = {key: value for key, value in base.items() if key not in ("screen", "seat")}
        result = validate_layout({**bare, "furniture": []})
        self.assertNotIn("screen", result)
        self.assertNotIn("seat", result)
        self.assertIsNone(screen_support(result))
        monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
        self.assertEqual(monitor["positionCm"], {"x": 100, "height": 110, "depth": 15},
                         "without a screen the strip keeps its own place")
        hanging = validate_layout({**base, "screen": {**base["screen"], "on": None}})
        self.assertIsNone(screen_support(hanging))
        # One display kind: a monitor and a TV are both 19-100 inches.
        tv = {**base["screen"], "inches": 100}
        self.assertEqual(validate_layout({**base, "screen": tv})["screen"]["inches"], 100)
        for bad in ({**base["screen"], "on": "piece-0000000f"}, {**base["screen"], "inches": 101},
                    {**base["screen"], "inches": 18}, {**base["screen"], "kind": "tv"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_layout({**base, "screen": bad})

    def test_a_version_seven_screen_keeps_its_monitor_range(self):
        old = version_seven()
        old["screen"]["inches"] = 56
        with self.assertRaises(ValueError):
            validate_layout(old)
        current = validate_layout(version_seven())
        current["screen"]["inches"] = 56
        self.assertEqual(validate_layout(current)["screen"]["inches"], 56)

    def test_screen_fields_are_validated(self):
        for mutate in [
            lambda s: s.update(extra=1),
            lambda s: s.pop("inches"),
            lambda s: s.pop("positionCm"),
            lambda s: s.update(inches=18),
            lambda s: s.update(inches=101),
            lambda s: s.update(inches=True),
            lambda s: s.update(inches=float("nan")),
            lambda s: s["positionCm"].update(x=102),
            lambda s: s["positionCm"].update(height=301),
            lambda s: s["positionCm"].update(x=-205),
            lambda s: s["positionCm"].pop("height"),
            lambda s: s.update(positionCm=[100, 110]),
        ]:
            data = validate_layout(layout())
            mutate(data["screen"])
            with self.assertRaises(ValueError, msg=repr(data["screen"])):
                validate_layout(data)

    def test_sync_box_place_is_kept_and_checked(self):
        data = validate_layout(layout())
        self.assertNotIn("syncBox", data, "without a drag the box sits beside the stand")
        data["syncBox"] = {"x": 135}
        self.assertEqual(validate_layout(data)["syncBox"], {"x": 135})
        for bad in ({"x": 133}, {"x": "135"}, {"x": 135, "height": 85}, {"x": 900}, [135]):
            data["syncBox"] = bad
            with self.assertRaises(ValueError):
                validate_layout(data)

    def test_monitor_row_follows_screen(self):
        data = validate_layout(layout())
        data["screen"]["positionCm"] = {"x": 60, "height": 135, "depth": 20}
        result = validate_layout(data)
        monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
        self.assertEqual(monitor["positionCm"], {"x": 60, "height": 135, "depth": 20})
        self.assertEqual(result["screen"]["positionCm"], {"x": 60, "height": 135, "depth": 20})
        # A low screen is raised, and the row follows the raised height.
        data["screen"]["inches"] = 55
        data["screen"]["positionCm"]["height"] = 20
        result = validate_layout(data)
        monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
        self.assertEqual(result["screen"]["positionCm"]["height"], 40)
        self.assertEqual(monitor["positionCm"], result["screen"]["positionCm"])
        # The screen positions the other lights, not the row.
        moved = validate_layout(data)
        moved["devices"][2]["positionCm"] = {"x": 0, "height": 100, "depth": 55}
        self.assertEqual(validate_layout(moved), result)

    def test_v7_round_trip(self):
        data = validate_layout(layout())
        self.assertEqual(validate_layout(copy.deepcopy(data)), data)
        with TemporaryDirectory(prefix="tmp_desk_layout_v7_") as folder:
            path = Path(folder) / "layout.json"
            store = LayoutStore(path)
            store.save(data)
            self.assertEqual(json.loads(path.read_text()), data)
            self.assertEqual(store.snapshot(), data)

    def test_screen_size_follows_the_sixteen_by_nine_diagonal(self):
        width, height = screen_size({"screen": {"inches": 32}})
        self.assertAlmostEqual(width * width + height * height, (32 * 2.54) ** 2)
        self.assertEqual(height, width * 9 / 16)

    def test_monitor_strip_and_signe_anchors_keep_channel_identity(self):
        points = positions(validate_layout(layout()))
        self.assertEqual(len(points), 18)
        self.assertEqual(points[2], (-0.4, 0.8, -0.4))
        self.assertEqual(points[6], (0, 0.8, 0.4))
        self.assertEqual(points[10], (0.4, 0.8, -0.4))
        self.assertLess(points[0][0], 0)
        self.assertGreater(points[1][0], 0)
        self.assertLessEqual(points[0][2], points[14][2])
        self.assertLess(points[14][2], points[15][2])

    def test_moving_monitor_repositions_other_lights_in_screen_space(self):
        data = layout()
        before = positions(validate_layout(data))
        data["devices"][2]["positionCm"] = {"x": 110, "height": 120}
        after = positions(validate_layout(data))
        self.assertEqual(after[2:11], before[2:11])
        self.assertLess(after[1][0], before[1][0])
        self.assertLess(after[15][2], before[15][2])

    def test_play_rotation_does_not_create_more_channels_or_move_its_center(self):
        data = layout()
        before = positions(validate_layout(data))
        data["devices"][3]["orientation"] = "vertical"
        self.assertEqual(positions(validate_layout(data)), before)

    def test_clipped_gradient_keeps_three_distinct_linear_anchors(self):
        data = layout()
        data["devices"][2]["positionCm"]["height"] = 120
        points = positions(validate_layout(data))
        z = [points[i][2] for i in (0, 14, 15)]
        self.assertLess(z[0], z[1])
        self.assertLess(z[1], z[2])
        self.assertAlmostEqual(z[1], (z[0] + z[2]) / 2, places=5)
        data["devices"][2]["positionCm"]["height"] = 250
        points = positions(validate_layout(data))
        z = [points[i][2] for i in (0, 14, 15)]
        self.assertLess(z[0], z[1])
        self.assertLess(z[1], z[2])

    def test_virtual_drawings_do_not_authorize_any_physical_output(self):
        data = layout()
        data["devices"].append(
            {
                "id": "virtual-extra",
                "shape": "floor",
                "name": "Extra",
                "scale": 80,
                "positionCm": {"x": 200, "height": 60},
            }
        )
        self.assertEqual(positions(validate_layout(data)), positions(validate_layout(layout())))
        data["devices"][-1]["id"] = "third-govee"
        with self.assertRaises(ValueError):
            validate_layout(data)

    def test_a_calibration_is_kept_on_govee_and_enrolled_device_rows_only(self):
        data = layout()
        calibration = {"warmth": 10, "tint": -5, "lowLight": 20}
        data["devices"][0]["calibration"] = dict(calibration)
        data["devices"].append({"id": "device-" + "c" * 32, "name": "Govee H6008",
                                "model": "H6008", "shape": "bar", "zones": 1, "scale": 80,
                                "positionCm": {"x": 40, "height": 30},
                                "calibration": dict(calibration)})
        rows = {row["id"]: row for row in validate_layout(data)["devices"]}
        self.assertEqual(rows["govee-left"]["calibration"], calibration)
        self.assertEqual(rows["device-" + "c" * 32]["calibration"], calibration)
        data["devices"][3]["calibration"] = dict(calibration)  # play-left
        with self.assertRaises(ValueError):
            validate_layout(data)

    def test_a_table_lamp_row_keeps_its_shape_and_may_stand_on_the_floor(self):
        data = layout()
        data["devices"].append({"id": "device-" + "d" * 32, "name": "Bedroom Lamp",
                                "model": "H6022", "shape": "table", "zones": 1, "scale": 80,
                                "positionCm": {"x": 40, "height": 0}})
        rows = {row["id"]: row for row in validate_layout(data)["devices"]}
        table = rows["device-" + "d" * 32]
        self.assertEqual((table["shape"], table["positionCm"]["height"]), ("table", 0))
        data["devices"][-1]["shape"] = "lamp"
        with self.assertRaises(ValueError):
            validate_layout(data)

    def test_every_lamp_type_is_a_valid_shape_and_a_new_one_is_a_point_light(self):
        from desk_layout import SHAPES

        from lights_can_communicate_v2_core.lamp_types import TYPES

        self.assertEqual(SHAPES, tuple(TYPES))
        self.assertLessEqual({"floor", "strip", "bar", "table"}, set(SHAPES))
        for shape in SHAPES:
            with self.subTest(shape=shape):
                data = layout()
                data["devices"].append({"id": "device-" + "d" * 32, "name": "New lamp",
                                        "model": "H60B0", "shape": shape, "zones": 1,
                                        "scale": 80, "positionCm": {"x": 40, "height": 0}})
                data["devices"].append({"id": "virtual-00000001", "name": "Sketch",
                                        "shape": shape, "scale": 80,
                                        "positionCm": {"x": 60, "height": 0}})
                rows = {row["id"]: row for row in validate_layout(data)["devices"]}
                row = rows["device-" + "d" * 32]
                self.assertEqual(row["shape"], shape)
                self.assertEqual(rows["virtual-00000001"]["shape"], shape)
                # A floor-mount type keeps the floor lamp's anchor 60 cm above its base,
                # a surface type stands on its top; the rest are points.
                expected = {"floor": 60, "surface": 0}.get(TYPES[shape]["mount"], 5)
                self.assertEqual(row["positionCm"]["height"], expected)

    def test_any_set_of_rows_is_valid_without_the_six_migrated_lamps(self):
        data = layout()
        data["version"] = 7
        del data["monitorInches"]
        data["screen"] = {"positionCm": {"x": 100, "height": 110}, "inches": 32}
        for keep in ([], ["play-left"], ["govee-right", "hue-monitor"]):
            with self.subTest(keep=keep):
                value = copy.deepcopy(data)
                value["devices"] = [row for row in value["devices"] if row["id"] in keep]
                result = validate_layout(value)
                self.assertEqual([row["id"] for row in result["devices"]], keep)
                self.assertEqual(result["screen"]["positionCm"],
                                 {"x": 100, "height": 110, "depth": 15})
        # Before version seven the monitor row carries the screen, so it stays required.
        old = layout()
        old["devices"] = [row for row in old["devices"] if row["id"] != "hue-monitor"]
        with self.assertRaises(ValueError):
            validate_layout(old)

    def test_rejects_duplicates_nonfinite_values_and_control_fields(self):
        for mutate in [
            lambda d: d["devices"].append(copy.deepcopy(d["devices"][0])),
            lambda d: d["devices"][0].update(ip="192.168.10.123"),
            lambda d: d["devices"][0].update(scale=True),
            lambda d: d["devices"][0]["positionCm"].update(height=float("nan")),
        ]:
            data = layout()
            mutate(data)
            with self.assertRaises(ValueError):
                validate_layout(data)

    def test_older_versions_load_and_always_return_the_current_version(self):
        for version in (3, 4, 5, 6):
            data = layout()
            data["version"] = version
            with self.subTest(version=version):
                self.assertEqual(validate_layout(data)["version"], LAYOUT_VERSION)
        for version in (2, 11, "4", 4.0, True, None):
            data = layout()
            data["version"] = version
            with self.subTest(version=version), self.assertRaises(ValueError):
                validate_layout(data)

    def test_version_three_file_is_upgraded_on_the_next_save(self):
        with TemporaryDirectory(prefix="tmp_desk_layout_v3_") as folder:
            path = Path(folder) / "layout.json"
            path.write_text(json.dumps(layout()))
            store = LayoutStore(path)
            self.assertEqual(store.snapshot()["version"], LAYOUT_VERSION)
            store.save(store.snapshot())
            self.assertEqual(json.loads(path.read_text())["version"], LAYOUT_VERSION)

    def test_atomic_persistence_and_invalid_file_keep_last_good_configuration(self):
        with TemporaryDirectory(prefix="tmp_desk_layout_") as folder:
            path = Path(folder) / "layout.json"
            writer = LayoutStore(path)
            reader = LayoutStore(path)
            self.assertIsNone(reader.snapshot())
            writer.save(layout())
            self.assertEqual(reader.scale("govee-left", 1), 0.65)
            self.assertEqual(reader.scale("play-center", 1), 0.5)
            previous = reader.snapshot()
            path.write_text("{broken")
            self.assertEqual(reader.snapshot(), previous)

    def test_current_version_round_trips_depth(self):
        data = validate_layout(version_seven())
        data["devices"][3]["positionCm"] = {"x": 35, "height": 85, "depth": 25}
        data["furniture"][0].update(depth=0, deep=70)
        data["screen"]["positionCm"]["depth"] = 15
        data["devices"][2]["positionCm"]["depth"] = 15
        data["seat"] = {"x": 100, "depth": 140, "height": 120}
        result = validate_layout(copy.deepcopy(data))
        self.assertEqual(result["version"], 10)
        self.assertEqual(result["devices"][3]["positionCm"], {"x": 35, "height": 85, "depth": 25})
        self.assertEqual(result["furniture"][0]["depth"], 0)
        self.assertEqual(result["seat"], {"x": 100, "depth": 140, "height": 120})
        self.assertEqual(result, data)
        # Light Studio compares layouts as JSON text: the key orders are fixed.
        self.assertEqual(list(result["devices"][3]["positionCm"]), ["x", "height", "depth"])
        self.assertEqual(list(result["furniture"][0]),
                         ["id", "kind", "x", "width", "height", "depth", "deep"])
        self.assertEqual(list(result["screen"]["positionCm"]), ["x", "height", "depth"])
        self.assertEqual(list(result["seat"]), ["x", "depth", "height"])
        keys = list(result)
        self.assertEqual(keys[keys.index("screen") + 1], "seat")

    def test_an_older_layout_gets_realistic_depths(self):
        result = validate_layout(version_seven())
        self.assertEqual(result["version"], 10)
        rows = {row["id"]: row["positionCm"] for row in result["devices"]}
        for key in ("play-left", "play-center", "play-right"):
            self.assertEqual(rows[key]["depth"], 20, key)
        for key in ("govee-left", "govee-right"):
            self.assertEqual(rows[key]["depth"], 30, key)
        self.assertEqual(result["screen"]["positionCm"]["depth"], 15)
        self.assertEqual(rows["hue-monitor"], result["screen"]["positionCm"])
        self.assertEqual(result["furniture"][0]["depth"], 0)
        self.assertEqual(result["furniture"][0]["deep"], 70)
        self.assertEqual(result["seat"], {"x": result["screen"]["positionCm"]["x"],
                                          "depth": 130, "height": 115})
        self.assertEqual(SEAT_DEFAULT, {"depth": 130, "height": 115})

    def test_depth_must_be_on_the_grid_and_in_the_room(self):
        for bad in (7, -5, 305, True, None, "30", float("nan")):
            data = validate_layout(version_seven())
            data["devices"][0]["positionCm"]["depth"] = bad
            with self.subTest(light=bad), self.assertRaises(ValueError):
                validate_layout(data)
        data = validate_layout(version_seven())
        data["devices"][0]["positionCm"].pop("depth")
        with self.assertRaises(ValueError):
            validate_layout(data)
        for key, bad in (("deep", 30), ("deep", 125), ("depth", 7),
                         ("depth", -5), ("depth", 305), ("depth", 250)):
            data = validate_layout(version_seven())
            data["furniture"][0][key] = bad
            with self.subTest(piece=(key, bad)), self.assertRaises(ValueError):
                validate_layout(data)
        # A piece may reach the back of the room but not leave it.
        data = validate_layout(version_seven())
        data["furniture"][0].update(depth=230, deep=70)
        self.assertEqual(validate_layout(data)["furniture"][0]["depth"], 230)
        data["furniture"][0].update(depth=235)
        with self.assertRaises(ValueError):
            validate_layout(data)
        data = validate_layout(version_seven())
        for bad in (-5, 305, 7):
            data["screen"]["positionCm"]["depth"] = bad
            with self.subTest(screen=bad), self.assertRaises(ValueError):
                validate_layout(data)

    def test_a_cabinet_has_its_own_depth_range(self):
        data = validate_layout(version_seven())
        data["furniture"].append({"id": "piece-0000000a", "kind": "cabinet", "x": 300,
                                  "width": 40, "height": 60, "depth": 100, "deep": 80})
        self.assertEqual(validate_layout(data)["furniture"][1]["deep"], 80)
        for deep in (15, 85):
            data["furniture"][1]["deep"] = deep
            with self.subTest(deep=deep), self.assertRaises(ValueError):
                validate_layout(data)

    def test_the_seat_is_checked(self):
        data = validate_layout(version_seven())
        for seat in ({"x": 100, "depth": 140, "height": 75},
                     {"x": 100, "depth": 140, "height": 205},
                     {"x": 100, "depth": 140, "height": 117},
                     {"x": 100, "depth": 305, "height": 120},
                     {"x": 405, "depth": 140, "height": 120}, {"x": 100, "depth": 140},
                     {"x": 100, "depth": 140, "height": 120, "extra": 1}, [100, 140, 120]):
            data["seat"] = seat
            with self.subTest(seat=seat), self.assertRaises(ValueError):
                validate_layout(data)
        data["seat"] = {"x": -200, "depth": 0, "height": 80}
        self.assertEqual(validate_layout(data)["seat"], {"x": -200, "depth": 0, "height": 80})
        # A version nine file without a seat gets the default one.
        del data["seat"]
        self.assertEqual(validate_layout(data)["seat"], {"x": 100, "depth": 130, "height": 115})

    def test_a_light_on_a_cabinet_stands_in_front_of_its_back_edge(self):
        old = version_eight()
        old["furniture"].append({"id": "piece-0000000a", "kind": "cabinet", "x": 300,
                                 "width": 40, "height": 60})
        old["devices"] += [
            {"id": "device-" + "e" * 32, "name": "Night lamp", "model": "H6022", "shape": "table",
             "zones": 1, "scale": 80, "positionCm": {"x": 300, "height": 60}},
            {"id": "device-" + "f" * 32, "name": "Floor table", "model": "H6022", "shape": "table",
             "zones": 1, "scale": 80, "positionCm": {"x": 0, "height": 0}},
        ]
        rows = {row["id"]: row["positionCm"] for row in validate_layout(old)["devices"]}
        self.assertEqual(rows["device-" + "e" * 32]["depth"], 20)
        self.assertEqual(rows["device-" + "f" * 32]["depth"], 30)

    def test_the_default_depth_stays_inside_the_piece(self):
        old = version_eight()
        # A shallow cabinet that stands deeper than 20 cm is not reached by the default.
        old["furniture"] = [{"id": "piece-0000000a", "kind": "cabinet", "x": 300,
                             "width": 40, "height": 60}]
        old["screen"]["on"] = "piece-0000000a"
        old["screen"]["positionCm"]["x"] = 300
        old["devices"] = [{"id": "device-" + "e" * 32, "name": "Night lamp", "model": "H6022",
                           "shape": "table", "zones": 1, "scale": 80,
                           "positionCm": {"x": 300, "height": 60}}]
        result = validate_layout(old)
        self.assertEqual(result["furniture"][0], {"id": "piece-0000000a", "kind": "cabinet",
                                                  "x": 300, "width": 40, "height": 60,
                                                  "depth": 0, "deep": 40})
        self.assertEqual(result["screen"]["positionCm"]["depth"], 15)
        self.assertEqual(result["devices"][0]["positionCm"]["depth"], 20)

    def test_a_hanging_screen_sits_on_the_wall(self):
        old = version_eight()
        old["screen"]["on"] = None
        result = validate_layout(old)
        self.assertEqual(result["screen"]["positionCm"]["depth"], 0)
        monitor = next(row for row in result["devices"] if row["id"] == "hue-monitor")
        self.assertEqual(monitor["positionCm"], result["screen"]["positionCm"])

    def test_a_room_without_a_screen_has_no_seat(self):
        old = version_eight()
        del old["screen"]
        result = validate_layout(old)
        self.assertNotIn("screen", result)
        self.assertNotIn("seat", result)
        self.assertEqual(validate_layout(result), result)

    def test_a_seat_without_a_screen_is_refused(self):
        data = validate_layout(version_seven())
        del data["screen"]
        with self.assertRaises(ValueError):
            validate_layout(data)
        old = version_eight()
        del old["screen"]
        old["seat"] = {"x": 100, "depth": 130, "height": 115}
        with self.assertRaises(ValueError):
            validate_layout(old)

    def test_a_version_eight_file_refuses_depth_and_seat_keys(self):
        old = version_eight()
        old["seat"] = {"x": 100, "depth": 130, "height": 115}
        with self.assertRaises(ValueError):
            validate_layout(old)
        old = version_eight()
        old["devices"][0]["positionCm"]["depth"] = 30
        with self.assertRaises(ValueError):
            validate_layout(old)
        old = version_eight()
        old["furniture"][0]["depth"] = 0
        with self.assertRaises(ValueError):
            validate_layout(old)

    def test_a_realistic_multi_room_v8_file_round_trips_into_the_current_version(self):
        def room(name):
            return {"version": 8, "gridStepCm": 5, "room": name, "furniture": [],
                    "devices": []}

        office = version_eight()
        office["devices"][0]["calibration"] = {"warmth": 10, "tint": -5, "lowLight": 20}
        office["devices"][1]["name"] = "Right floor"
        office["devices"][3]["syncRole"] = "own"
        office["devices"][4]["name"] = "Centre Play"
        office["devices"][4]["syncRole"] = "off"
        office["syncBox"] = {"x": 135}
        office["syncFalloff"] = False
        office["sceneFalloff"] = True
        bedroom = room("Bedroom")
        bedroom["furniture"] = [{"id": "piece-0000000a", "kind": "cabinet", "x": 150,
                                 "width": 50, "height": 55},
                                {"id": "piece-0000000b", "kind": "desk", "x": 40,
                                 "width": 120, "height": 75}]
        bedroom["screen"] = {"positionCm": {"x": 40, "height": 110}, "inches": 43,
                             "on": "piece-0000000b"}
        bedroom["devices"] = [
            {"id": "hue-monitor", "scale": 100, "sceneScale": 90,
             "positionCm": {"x": 40, "height": 110}, "orientation": "horizontal"},
            {"id": "device-" + "a" * 32, "name": "Nightstand lamp", "model": "H6022",
             "shape": "table", "zones": 1, "scale": 70, "positionCm": {"x": 150, "height": 55}},
            {"id": "virtual-corner", "shape": "floor", "name": "Corner", "scale": 60,
             "positionCm": {"x": 260, "height": 60}},
        ]
        lounge = room("Lounge")
        lounge["furniture"] = [{"id": "piece-0000000c", "kind": "desk", "x": 100,
                                "width": 100, "height": 70}]
        lounge["screen"] = {"positionCm": {"x": 100, "height": 150}, "inches": 65, "on": None}
        lounge["devices"] = [
            {"id": "hue-monitor", "scale": 100, "positionCm": {"x": 100, "height": 150},
             "orientation": "horizontal"},
            {"id": "play-left", "scale": 80, "positionCm": {"x": 100, "height": 70},
             "orientation": "horizontal"},
        ]
        for old in (office, bedroom, lounge):
            migrated = validate_layout(copy.deepcopy(old))
            self.assertEqual(migrated["version"], 10, old["room"])
            self.assertEqual(validate_layout(copy.deepcopy(migrated)), migrated, "idempotent")
            # Everything but depth and the seat is what the version 8 file said.
            self.assertEqual(validate_layout(version_eight(migrated)), migrated)
            for key in set(old) - {"furniture", "devices", "screen", "version"}:
                self.assertEqual(migrated[key], old[key], key)
            self.assertEqual(migrated["room"], old["room"])
            for piece, kept in zip(migrated["furniture"], old["furniture"]):
                self.assertEqual({k: piece[k] for k in kept}, kept)
            self.assertEqual({k: migrated["screen"][k] for k in ("inches", "on")},
                             {k: old["screen"][k] for k in ("inches", "on")})
            self.assertEqual([row["id"] for row in migrated["devices"]],
                             [row["id"] for row in old["devices"]])
            for row, kept in zip(migrated["devices"], old["devices"]):
                # A role row's name is left to the name store.
                dropped = {"positionCm", "name"} if row["id"] in ROLES else {"positionCm"}
                for key in set(kept) - dropped:
                    self.assertEqual(row[key], kept[key], (row["id"], key))
                if row["id"] in ROLES:
                    self.assertNotIn("name", row)
                self.assertEqual({k: row["positionCm"][k] for k in ("x", "height")},
                                 kept["positionCm"])
        self.assertEqual(validate_layout(office)["devices"][0]["calibration"],
                         {"warmth": 10, "tint": -5, "lowLight": 20})
        bedroom_rows = {row["id"]: row["positionCm"]
                        for row in validate_layout(bedroom)["devices"]}
        self.assertEqual(bedroom_rows["device-" + "a" * 32]["depth"], 20)
        self.assertEqual(bedroom_rows["virtual-corner"]["depth"], 30)
        self.assertEqual(bedroom_rows["hue-monitor"]["depth"], 15)
        hanging = validate_layout(lounge)
        self.assertEqual(hanging["screen"]["positionCm"]["depth"], 0)
        self.assertEqual(hanging["seat"], {"x": 100, "depth": 130, "height": 115})
        self.assertEqual({row["id"]: row["positionCm"]["depth"] for row in hanging["devices"]},
                         {"hue-monitor": 0, "play-left": 20})
