"""The light placement the Hue app keeps for the desk Entertainment area."""

import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

import hue_placement  # noqa: E402
from hue_placement import InvalidPlacement  # noqa: E402


def point(x, y, z):
    return {"x": x, "y": y, "z": z}


# The placement the Hue app sent on Done (2026-12-01): a gradient light by its start
# and end, any other light at one position.
APP_PLACEMENT = {"service_locations": [
    {"equalization_factor": 1.0, "service": {"rid": "left", "rtype": "entertainment"},
     "positions": [point(-0.64, 0.55, -0.77), point(-0.64, 0.55, 0.77)]},
    {"equalization_factor": 1.0, "service": {"rid": "play", "rtype": "entertainment"},
     "positions": [point(-0.32, -0.13, -0.4)]},
]}
SERVICES = {"left": ("1", True), "play": ("4", False)}


class ValidateTests(unittest.TestCase):
    def test_the_app_placement_is_accepted_per_light(self):
        self.assertEqual(hue_placement.validate(APP_PLACEMENT, SERVICES), {
            "1": [point(-0.64, 0.55, -0.77), point(-0.64, 0.55, 0.77)],
            "4": [point(-0.32, -0.13, -0.4)],
        })

    def test_a_placement_the_app_would_not_send_is_refused(self):
        cases = {
            "unknown light": {"rid": "other"},
            "three positions": {"positions": [point(0, 0, 0)] * 3},
            "one position for a gradient light": {"positions": [point(0, 0, 0)]},
            "a light id that is not a string": {"rid": ["left"]},
            "an integer too large for a float": {"positions": [point(10 ** 400, 0, 0)] * 2},
            "not a number at all": {"positions": [point(float("nan"), 0, 0)] * 2},
            "two positions for a single light": {"rid": "play",
                                                 "positions": [point(0, 0, 0)] * 2},
            # A single light, so the count passes and the position is checked.
            "outside the area": {"rid": "play", "positions": [point(0, 1.5, 0)]},
            "not a number": {"rid": "play", "positions": [{"x": "0", "y": 0, "z": 0}]},
            "a missing axis": {"rid": "play", "positions": [{"x": 0, "y": 0}]},
            "no positions": {"positions": []},
        }
        for name, change in cases.items():
            with self.subTest(name):
                location = {"service": {"rid": change.get("rid", "left"),
                                        "rtype": "entertainment"},
                            "positions": change.get("positions", [point(0, 0, 0)] * 2)}
                with self.assertRaises(InvalidPlacement):
                    hue_placement.validate({"service_locations": [location]}, SERVICES)

    def test_an_update_without_locations_changes_nothing(self):
        self.assertEqual(hue_placement.validate({"service_locations": []}, SERVICES), {})

    def test_a_body_without_service_locations_is_refused(self):
        for body in ({}, {"service_locations": "x"}, [], None):
            with self.subTest(body=body), self.assertRaises(InvalidPlacement):
                hue_placement.validate(body, SERVICES)


class StoreTests(unittest.TestCase):
    def test_a_saved_placement_is_read_back_owner_only(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            placement = {"1": [point(-0.64, 0.55, -0.77), point(-0.64, 0.55, 0.77)]}
            hue_placement.save(state, placement)
            path = state / hue_placement.FILE
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(hue_placement.load(state, SERVICES), placement)

    def test_nothing_saved_reads_as_no_placement(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(hue_placement.load(Path(directory), SERVICES), {})

    def test_an_unreadable_or_invalid_record_reads_as_no_placement(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / hue_placement.FILE
            for text in ("{", json.dumps({"1": [point(0, 0, 0)] * 3}),
                         json.dumps({"1": [point(0, 0, 0)]}),
                         json.dumps({"9": [point(0, 0, 0)]}), json.dumps([1])):
                with self.subTest(text=text):
                    path.write_text(text)
                    self.assertEqual(hue_placement.load(state, SERVICES), {})


SCREEN = {"positionCm": {"x": 100, "height": 120}, "inches": 27, "on": None}
PLAY = {"id": "play-left", "scale": 100, "positionCm": {"x": 60, "height": 100},
        "orientation": "horizontal"}
GOVEE = {"id": "govee-left", "scale": 100, "positionCm": {"x": -40, "height": 90},
         "orientation": "vertical"}
MONITOR = {"id": "hue-monitor", "scale": 100, "positionCm": {"x": 100, "height": 120},
           "orientation": "horizontal"}


def moved_by(positions, dx=0, dz=0):
    return [{**p, "x": p["x"] + dx, "z": p["z"] + dz} for p in positions]


class FrameTests(unittest.TestCase):
    def test_the_light_studio_wall_spans_the_hue_area(self):
        self.assertEqual(hue_placement.to_hue((-200, 0), 0.8), point(-1, 0.8, -1))
        self.assertEqual(hue_placement.to_hue((400, 300), 0.8), point(1, 0.8, 1))
        self.assertEqual(hue_placement.to_hue((100, 150), -0.2), point(0, -0.2, 0))

    def test_a_hue_position_maps_back_to_centimeters(self):
        self.assertEqual(hue_placement.from_hue(point(0.5, 0, -0.5)), (250, 75))


class ShownTests(unittest.TestCase):
    def test_a_single_light_shows_at_its_zone(self):
        self.assertEqual(hue_placement.shown(PLAY, SCREEN, gradient=False, zones=1),
                         [hue_placement.to_hue((60, 100), 0.8)])

    def test_a_floor_lamp_shows_from_its_lowest_to_its_highest_zone(self):
        start, end = hue_placement.shown(GOVEE, SCREEN, gradient=True, zones=3)
        self.assertEqual(start["x"], end["x"])
        self.assertLess(start["z"], end["z"])

    def test_the_monitor_strip_shows_along_the_screen(self):
        left, right = hue_placement.shown(MONITOR, SCREEN, gradient=True, zones=9)
        self.assertEqual(left["z"], right["z"])
        self.assertAlmostEqual(left["x"] + right["x"], 2 * hue_placement.to_hue((100, 0), 0)["x"])
        self.assertLess(left["x"], right["x"])

    def test_a_light_at_the_wall_edge_shows_inside_the_hue_area(self):
        # The Hue app refuses a position outside the area, so an edge light that
        # it echoes back must be inside it.
        edge_screen = {**SCREEN, "positionCm": {"x": 390, "height": 290}}
        top = {**GOVEE, "positionCm": {"x": 400, "height": 300}}
        for name, positions in (
                ("monitor strip", hue_placement.shown(MONITOR, edge_screen, True, 9)),
                ("floor lamp", hue_placement.shown(top, SCREEN, True, 3)),
                ("gradient light", hue_placement.shown(
                    {**PLAY, "positionCm": {"x": -200, "height": 0}}, SCREEN, True, 7))):
            with self.subTest(name):
                self.assertEqual(hue_placement.validate(
                    {"service_locations": [{"service": {"rid": "left"},
                                            "positions": positions}]}, SERVICES),
                    {"1": positions})

    def test_the_depth_is_the_one_the_app_set(self):
        shown = hue_placement.shown(GOVEE, SCREEN, gradient=True, zones=3, depths=[0.1, 0.3])
        self.assertEqual([p["y"] for p in shown], [0.1, 0.3])


class MovedTests(unittest.TestCase):
    def check(self, row, gradient, zones, dx=0, dz=0):
        shown = hue_placement.shown(row, SCREEN, gradient=gradient, zones=zones)
        return hue_placement.moved(row, shown, moved_by(shown, dx, dz))[0]

    def test_an_echo_of_the_shown_placement_moves_nothing(self):
        self.assertIsNone(self.check(PLAY, False, 1))
        self.assertIsNone(self.check(GOVEE, True, 3))

    def test_a_moved_light_moves_its_row_on_the_grid(self):
        # 0.1 of the Hue area is 30 cm across and 15 cm up.
        self.assertEqual(self.check(PLAY, False, 1, dx=0.1, dz=0.1), {"x": 90, "height": 115})
        self.assertEqual(self.check(GOVEE, True, 3, dz=0.2), {"x": -40, "height": 120})

    def test_a_move_below_the_grid_step_moves_nothing(self):
        self.assertIsNone(self.check(PLAY, False, 1, dx=0.005))

    def test_a_move_stays_on_the_light_studio_wall(self):
        self.assertEqual(self.check(PLAY, False, 1, dx=2, dz=-2), {"x": 400, "height": 0})

    def test_a_light_at_the_wall_edge_moves_from_where_the_app_shows_it(self):
        # The top zone shows at the area's top; an echo stays, a move down moves.
        top = {**GOVEE, "positionCm": {"x": 400, "height": 300}}
        shown = hue_placement.shown(top, SCREEN, gradient=True, zones=3)
        self.assertIsNone(hue_placement.moved(top, shown, shown)[0])
        self.assertEqual(hue_placement.moved(top, shown, moved_by(shown, dx=-0.1, dz=-0.2))[0],
                         {"x": 370, "height": 270})

    def test_the_monitor_strip_follows_the_screen_not_the_app(self):
        self.assertIsNone(self.check(MONITOR, True, 9, dx=0.3))


class RemainderTests(unittest.TestCase):
    """What the grid step leaves of a move carries to the next update of the app."""

    def send(self, row, shown, remainder, dx=0, dz=0):
        after = moved_by(shown, dx, dz)
        position, remainder, baseline = hue_placement.moved(row, shown, after, remainder)
        return position, remainder, baseline

    def test_the_same_coordinates_again_never_move_a_light(self):
        # 17.5 cm snaps from x=100 to 120: the remainder is -2.5. The Hue baseline at
        # 120.0001 cm of the old rounding made the same update move back to 115.
        row = {**PLAY, "positionCm": {"x": 100, "height": 100}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        position, remainder, sent = self.send(row, shown, {}, dx=17.5 / 300)
        self.assertEqual(position, {"x": 120, "height": 100})
        row = {**row, "positionCm": position}
        again, kept, _ = hue_placement.moved(row, sent, sent, remainder)
        self.assertIsNone(again)
        self.assertAlmostEqual(kept["x"], -2.5)

    def test_the_same_height_again_never_moves_a_light(self):
        row = {**PLAY, "positionCm": {"x": 100, "height": 100}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        position, remainder, sent = self.send(row, shown, {}, dz=17.6 / 150)
        self.assertEqual(position, {"x": 100, "height": 120})
        row = {**row, "positionCm": position}
        self.assertIsNone(hue_placement.moved(row, sent, sent, remainder)[0])

    def test_the_remainder_is_under_half_a_step_and_adds_up(self):
        row = {**PLAY, "positionCm": {"x": 100, "height": 100}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        # Two 2 cm moves, the second measured from the first, make one 5 cm step.
        position, remainder, first = self.send(row, shown, {}, dx=2 / 300)
        self.assertIsNone(position)
        self.assertAlmostEqual(remainder["x"], 2)
        position, remainder, _ = self.send(row, first, remainder, dx=2 / 300)
        self.assertEqual(position, {"x": 105, "height": 100})
        self.assertAlmostEqual(remainder["x"], -1)

    def test_a_move_the_wall_blocks_is_dropped(self):
        # From x=390 a move of 30 cm stops at the wall (400); moving 5 cm back left
        # then moves the light at once.
        row = {**PLAY, "positionCm": {"x": 390, "height": 100}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        position, remainder, sent = self.send(row, shown, {}, dx=30 / 300)
        self.assertEqual(position, {"x": 400, "height": 100})
        self.assertAlmostEqual(remainder["x"], 0)
        row = {**row, "positionCm": position}
        position, _, _ = self.send(row, sent, remainder, dx=-5 / 300)
        self.assertEqual(position, {"x": 395, "height": 100})

    def test_a_height_the_wall_blocks_is_dropped(self):
        row = {**PLAY, "positionCm": {"x": 100, "height": 290}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        position, remainder, sent = self.send(row, shown, {}, dz=30 / 150)
        self.assertEqual(position, {"x": 100, "height": 300})
        row = {**row, "positionCm": position}
        position, _, _ = self.send(row, sent, remainder, dz=-5 / 150)
        self.assertEqual(position, {"x": 100, "height": 295})


class AxesAreIndependentTests(unittest.TestCase):
    """An axis the app did not move keeps Light Studio's place and its remainder."""

    def after_a_move_and_a_studio_edit(self, first, studio, second):
        row = {**PLAY, "positionCm": {"x": 100, "height": 100}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        sent = moved_by(shown, **first)
        position, remainder, baseline = hue_placement.moved(row, shown, sent, {})
        self.assertEqual(position["x"], 120 if "dx" in first else 100)
        edited = {**row, "positionCm": studio}
        again = moved_by(baseline, **second)
        result = hue_placement.moved(edited, baseline, again, remainder)
        return result[:2], remainder

    def test_a_height_update_keeps_a_studio_edit_of_x(self):
        # x moves 17.5 cm (to 120, remainder -2.5); Light Studio puts the light at
        # 125; the app moves only the height. Applying the -2.5 cm would snap x back.
        (position, remainder), before = self.after_a_move_and_a_studio_edit(
            dict(dx=17.5 / 300), {"x": 125, "height": 100}, dict(dz=10 / 150))
        self.assertEqual(position, {"x": 125, "height": 110})
        self.assertAlmostEqual(remainder["x"], before["x"])

    def test_an_x_update_keeps_a_studio_edit_of_the_height(self):
        (position, remainder), before = self.after_a_move_and_a_studio_edit(
            dict(dz=17.6 / 150), {"x": 100, "height": 125}, dict(dx=10 / 300))
        self.assertEqual(position, {"x": 110, "height": 125})
        self.assertAlmostEqual(remainder["height"], before["height"])

    def test_a_resent_number_that_differs_by_noise_moves_nothing(self):
        row = {**PLAY, "positionCm": {"x": 100, "height": 100}}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        noisy = moved_by(shown, dx=1e-9, dz=-1e-9)
        left = {"x": 2.5, "height": -2.5}
        self.assertEqual(hue_placement.moved(row, shown, noisy, left), (None, left, shown))

    def test_many_moves_below_the_threshold_add_up_per_axis(self):
        # 100 updates, each 0.03 cm further than the one before and none after a read:
        # 3 cm together, one grid step.
        for name, move, expected in (
                ("x", lambda cm: dict(dx=cm / 300), {"x": 105, "height": 100}),
                ("height", lambda cm: dict(dz=cm / 150), {"x": 100, "height": 105})):
            with self.subTest(axis=name):
                row = {**PLAY, "positionCm": {"x": 100, "height": 100}}
                read = hue_placement.shown(row, SCREEN, False, 1)
                baseline, remainder = read, {}
                for count in range(1, 101):
                    sent = moved_by(read, **move(0.03 * count))
                    position, remainder, baseline = hue_placement.moved(
                        row, baseline, sent, remainder)
                    if position is not None:
                        row = {**row, "positionCm": position}
                self.assertEqual(row["positionCm"], expected)
                # Sending the last update again moves nothing.
                self.assertIsNone(hue_placement.moved(row, baseline, sent, remainder)[0])


if __name__ == "__main__":
    unittest.main()
