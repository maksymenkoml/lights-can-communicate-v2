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


SCREEN = {"positionCm": {"x": 100, "height": 120, "depth": 45}, "inches": 27, "on": None}
PLAY = {"id": "play-left", "scale": 100, "positionCm": {"x": 60, "height": 100, "depth": 20},
        "orientation": "horizontal"}
GOVEE = {"id": "govee-left", "scale": 100, "positionCm": {"x": -40, "height": 90, "depth": 30},
         "orientation": "vertical"}
MONITOR = {"id": "hue-monitor", "scale": 100,
           "positionCm": {"x": 100, "height": 120, "depth": 45}, "orientation": "horizontal"}


def moved_by(positions, dx=0, dy=0, dz=0):
    return [{**p, "x": p["x"] + dx, "y": p["y"] + dy, "z": p["z"] + dz} for p in positions]


class FrameTests(unittest.TestCase):
    def test_the_light_studio_wall_spans_the_hue_area(self):
        self.assertEqual(hue_placement.to_hue(-200, 0, 30), point(-1, 0.8, -1))
        self.assertEqual(hue_placement.to_hue(400, 300, 30), point(1, 0.8, 1))
        self.assertEqual(hue_placement.to_hue(100, 150, 30), point(0, 0.8, 0))

    def test_depth_maps_to_hue_y(self):
        # Depth 0 is the front wall (y 1), 300 cm the back wall (y -1).
        for depth, y in ((0, 1.0), (150, 0.0), (300, -1.0), (30, 0.8)):
            with self.subTest(depth=depth):
                self.assertEqual(hue_placement.to_hue(100, 150, depth)["y"], y)

    def test_a_hue_position_maps_back_to_centimeters(self):
        self.assertEqual(hue_placement.from_hue(point(0.5, 0, -0.5)), (250, 75, 150))
        for got, want in zip(hue_placement.from_hue(point(0, 0.8, 0)), (100, 150, 30)):
            self.assertAlmostEqual(got, want)


class ShownTests(unittest.TestCase):
    def test_a_single_light_shows_at_its_zone(self):
        self.assertEqual(hue_placement.shown(PLAY, SCREEN, gradient=False, zones=1),
                         [hue_placement.to_hue(60, 100, 20)])

    def test_a_floor_lamp_shows_from_its_lowest_to_its_highest_zone(self):
        start, end = hue_placement.shown(GOVEE, SCREEN, gradient=True, zones=3)
        self.assertEqual(start["x"], end["x"])
        self.assertLess(start["z"], end["z"])

    def test_the_monitor_strip_shows_along_the_screen(self):
        left, right = hue_placement.shown(MONITOR, SCREEN, gradient=True, zones=9)
        self.assertEqual(left["z"], right["z"])
        self.assertAlmostEqual(left["x"] + right["x"], 2 * hue_placement.to_hue(100, 0, 0)["x"])
        self.assertLess(left["x"], right["x"])

    def test_a_light_shows_at_the_depth_of_its_row(self):
        for gradient, row, zones in ((False, PLAY, 1), (True, GOVEE, 3)):
            with self.subTest(row=row["id"]):
                shown = hue_placement.shown(row, SCREEN, gradient, zones)
                self.assertEqual({p["y"] for p in shown},
                                 {round(1 - row["positionCm"]["depth"] / 150, 6)})

    def test_the_monitor_strip_shows_at_the_depth_of_the_screen(self):
        shown = hue_placement.shown(MONITOR, SCREEN, gradient=True, zones=9)
        self.assertEqual({p["y"] for p in shown}, {0.7})

    def test_a_row_without_a_screen_shows_and_moves_at_its_own_depth(self):
        shown = hue_placement.shown(MONITOR, None, gradient=True, zones=9)
        self.assertEqual({p["y"] for p in shown}, {0.7})
        self.assertEqual(hue_placement.shown(PLAY, None, False, 1),
                         [hue_placement.to_hue(60, 100, 20)])
        before = hue_placement.shown(PLAY, None, False, 1)
        self.assertEqual(hue_placement.moved(PLAY, before, moved_by(before, dy=-0.1))[0],
                         {"x": 60, "height": 100, "depth": 35})

    def test_a_light_at_the_room_edge_shows_inside_the_hue_area(self):
        # The Hue app refuses a position outside the area, so an edge light that
        # it echoes back must be inside it.
        edge_screen = {**SCREEN, "positionCm": {"x": 390, "height": 290, "depth": 300}}
        top = {**GOVEE, "positionCm": {"x": 400, "height": 300, "depth": 0}}
        for name, positions in (
                ("monitor strip", hue_placement.shown(MONITOR, edge_screen, True, 9)),
                ("floor lamp", hue_placement.shown(top, SCREEN, True, 3)),
                ("gradient light", hue_placement.shown(
                    {**PLAY, "positionCm": {"x": -200, "height": 0, "depth": 300}},
                    SCREEN, True, 7))):
            with self.subTest(name):
                self.assertEqual(hue_placement.validate(
                    {"service_locations": [{"service": {"rid": "left"},
                                            "positions": positions}]}, SERVICES),
                    {"1": positions})

    def test_a_place_past_the_room_shows_at_the_hue_area_edge(self):
        self.assertEqual(hue_placement.to_hue(-260, -20, 330), point(-1, -1, -1))
        self.assertEqual(hue_placement.to_hue(460, 320, -10), point(1, 1, 1))


class MovedTests(unittest.TestCase):
    def check(self, row, gradient, zones, screen=SCREEN, **move):
        shown = hue_placement.shown(row, screen, gradient=gradient, zones=zones)
        return hue_placement.moved(row, shown, moved_by(shown, **move))[0]

    def test_an_echo_of_the_shown_placement_moves_nothing(self):
        self.assertIsNone(self.check(PLAY, False, 1))
        self.assertIsNone(self.check(GOVEE, True, 3))
        self.assertIsNone(self.check(PLAY, False, 1, screen=None))

    def test_a_moved_light_moves_its_row_on_the_grid(self):
        # 0.1 of the Hue area is 30 cm across and 15 cm up.
        self.assertEqual(self.check(PLAY, False, 1, dx=0.1, dz=0.1),
                         {"x": 90, "height": 115, "depth": 20})
        self.assertEqual(self.check(GOVEE, True, 3, dz=0.2),
                         {"x": -40, "height": 120, "depth": 30})

    def test_a_depth_only_move_changes_depth(self):
        # 0.1 of the Hue y is 15 cm of depth; a lower y is further from the front.
        self.assertEqual(self.check(PLAY, False, 1, dy=-0.1),
                         {"x": 60, "height": 100, "depth": 35})
        self.assertEqual(self.check(PLAY, False, 1, dy=0.1),
                         {"x": 60, "height": 100, "depth": 5})
        self.assertEqual(self.check(GOVEE, True, 3, dy=-0.2),
                         {"x": -40, "height": 90, "depth": 60})

    def test_a_depth_stays_inside_the_room(self):
        self.assertEqual(self.check(PLAY, False, 1, dy=-5)["depth"], 300)
        self.assertEqual(self.check(PLAY, False, 1, dy=5)["depth"], 0)

    def test_a_move_below_the_grid_step_moves_nothing(self):
        self.assertIsNone(self.check(PLAY, False, 1, dx=0.005, dy=0.01))

    def test_a_move_stays_on_the_light_studio_wall(self):
        self.assertEqual(self.check(PLAY, False, 1, dx=2, dz=-2),
                         {"x": 400, "height": 0, "depth": 20})

    def test_a_light_at_the_wall_edge_moves_from_where_the_app_shows_it(self):
        # The top zone shows at the area's top; an echo stays, a move down moves.
        top = {**GOVEE, "positionCm": {"x": 400, "height": 300, "depth": 30}}
        shown = hue_placement.shown(top, SCREEN, gradient=True, zones=3)
        self.assertIsNone(hue_placement.moved(top, shown, shown)[0])
        self.assertEqual(hue_placement.moved(top, shown, moved_by(shown, dx=-0.1, dz=-0.2))[0],
                         {"x": 370, "height": 270, "depth": 30})

    def test_the_monitor_strip_follows_the_screen_not_the_app(self):
        self.assertIsNone(self.check(MONITOR, True, 9, dx=0.3))

    def test_the_strip_ignores_a_depth_move(self):
        self.assertIsNone(self.check(MONITOR, True, 9, dy=-0.3))


class RemainderTests(unittest.TestCase):
    """What the grid step leaves of a move carries to the next update of the app."""

    def row(self, **place):
        return {**PLAY, "positionCm": {"x": 100, "height": 100, "depth": 100, **place}}

    def send(self, row, shown, remainder, **move):
        after = moved_by(shown, **move)
        position, remainder, baseline = hue_placement.moved(row, shown, after, remainder)
        return position, remainder, baseline

    def test_the_same_coordinates_again_never_move_a_light(self):
        # 17.5 cm snaps from x=100 to 120: the remainder is -2.5. A Hue baseline of
        # 120.0001 cm (the old rounding) made the same update move back to 115.
        row = self.row()
        shown = hue_placement.shown(row, SCREEN, False, 1)
        position, remainder, sent = self.send(row, shown, {}, dx=17.5 / 300)
        self.assertEqual(position, {"x": 120, "height": 100, "depth": 100})
        again, kept, _ = hue_placement.moved({**row, "positionCm": position},
                                             sent, sent, remainder)
        self.assertIsNone(again)
        self.assertAlmostEqual(kept["x"], -2.5)

    def test_the_same_height_and_depth_again_never_move_a_light(self):
        for move, expected in ((dict(dz=17.6 / 150), {"height": 120}),
                               (dict(dy=-17.6 / 150), {"depth": 120})):
            with self.subTest(move=move):
                row = self.row()
                shown = hue_placement.shown(row, SCREEN, False, 1)
                position, remainder, sent = self.send(row, shown, {}, **move)
                self.assertEqual(position, {**row["positionCm"], **expected})
                self.assertIsNone(hue_placement.moved(
                    {**row, "positionCm": position}, sent, sent, remainder)[0])

    def test_the_remainder_is_under_half_a_step_and_adds_up(self):
        row = self.row()
        shown = hue_placement.shown(row, SCREEN, False, 1)
        # Two 2 cm moves, the second measured from the first, make one 5 cm step.
        position, remainder, first = self.send(row, shown, {}, dx=2 / 300)
        self.assertIsNone(position)
        self.assertAlmostEqual(remainder["x"], 2)
        position, remainder, _ = self.send(row, first, remainder, dx=2 / 300)
        self.assertEqual(position, {"x": 105, "height": 100, "depth": 100})
        self.assertAlmostEqual(remainder["x"], -1)

    def test_a_move_the_wall_blocks_is_dropped(self):
        # A move of 30 cm stops at the wall; moving 5 cm back then moves the light at
        # once. The same holds for the height and the depth.
        for name, place, move, back, limit in (
                ("x", 390, dict(dx=30 / 300), dict(dx=-5 / 300), 400),
                ("height", 290, dict(dz=30 / 150), dict(dz=-5 / 150), 300),
                ("depth", 290, dict(dy=-30 / 150), dict(dy=5 / 150), 300)):
            with self.subTest(axis=name):
                row = self.row(**{name: place})
                shown = hue_placement.shown(row, SCREEN, False, 1)
                position, remainder, sent = self.send(row, shown, {}, **move)
                self.assertEqual(position, {**row["positionCm"], name: limit})
                self.assertAlmostEqual(remainder[name], 0)
                position, _, _ = self.send({**row, "positionCm": position},
                                           sent, remainder, **back)
                self.assertEqual(position, {**row["positionCm"], name: limit - 5})


class AxesAreIndependentTests(unittest.TestCase):
    """An axis the app did not move keeps Light Studio's place and its remainder."""

    START = {"x": 100, "height": 100, "depth": 100}
    # One axis: its move in Hue units for 17.6 cm and for 10 cm (depth is Hue y, which
    # falls as the light moves away from the front wall).
    MOVES = {"x": lambda cm: dict(dx=cm / 300), "height": lambda cm: dict(dz=cm / 150),
             "depth": lambda cm: dict(dy=-cm / 150)}

    def check(self, first, second):
        """The app moves the axis ``first`` by 17.6 cm (the grid applies 20 and leaves
        -2.4); Light Studio then puts the light 25 cm along on the other axes; the app
        moves only the axis ``second`` by 10 cm."""
        row = {**PLAY, "positionCm": dict(self.START)}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        sent = moved_by(shown, **self.MOVES[first](17.6))
        position, remainder, baseline = hue_placement.moved(row, shown, sent, {})
        self.assertEqual(position, {**self.START, first: 120})
        studio = {axis: 125 for axis in self.START if axis != first} | {first: 120}
        again = moved_by(baseline, **self.MOVES[second](10))
        result, kept, _ = hue_placement.moved({**row, "positionCm": studio}, baseline,
                                              again, remainder)
        self.assertEqual(result, {**studio, second: studio[second] + 10})
        # The remainder of the axis the app did not move waits for its next move.
        self.assertAlmostEqual(kept[first], remainder[first])

    def test_an_update_of_one_axis_keeps_a_studio_edit_of_the_others(self):
        for first, second in (("x", "height"), ("height", "x"), ("depth", "x"),
                              ("x", "depth"), ("height", "depth"), ("depth", "height")):
            with self.subTest(first=first, second=second):
                self.check(first, second)

    def test_a_depth_update_keeps_a_studio_edit_of_x_and_height(self):
        row = {**PLAY, "positionCm": dict(self.START)}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        first = moved_by(shown, dx=17.5 / 300)
        position, remainder, baseline = hue_placement.moved(row, shown, first, {})
        self.assertEqual(position["x"], 120)
        studio = {"x": 125, "height": 110, "depth": 100}
        result, _, _ = hue_placement.moved({**row, "positionCm": studio}, baseline,
                                           moved_by(baseline, dy=-10 / 150), remainder)
        self.assertEqual(result, {"x": 125, "height": 110, "depth": 110})

    def test_a_resent_number_that_differs_by_noise_moves_nothing(self):
        row = {**PLAY, "positionCm": dict(self.START)}
        shown = hue_placement.shown(row, SCREEN, False, 1)
        noisy = moved_by(shown, dx=1e-9, dy=1e-9, dz=-1e-9)
        left = {"x": 2.5, "height": -2.5, "depth": 1}
        self.assertEqual(hue_placement.moved(row, shown, noisy, left), (None, left, shown))

    def test_many_moves_below_the_threshold_add_up_per_axis(self):
        # 100 updates, each 0.03 cm further than the one before and none after a read:
        # 3 cm together, one grid step.
        for name, move in (("x", lambda cm: dict(dx=cm / 300)),
                           ("height", lambda cm: dict(dz=cm / 150)),
                           ("depth", lambda cm: dict(dy=-cm / 150))):
            with self.subTest(axis=name):
                row = {**PLAY, "positionCm": dict(self.START)}
                read = hue_placement.shown(row, SCREEN, False, 1)
                baseline, remainder = read, {}
                for count in range(1, 101):
                    sent = moved_by(read, **move(0.03 * count))
                    position, remainder, baseline = hue_placement.moved(
                        row, baseline, sent, remainder)
                    if position is not None:
                        row = {**row, "positionCm": position}
                self.assertEqual(row["positionCm"], {**self.START, name: 105})
                # Sending the last update again moves nothing.
                self.assertIsNone(hue_placement.moved(row, baseline, sent, remainder)[0])


if __name__ == "__main__":
    unittest.main()
