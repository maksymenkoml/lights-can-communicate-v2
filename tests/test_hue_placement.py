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
        return hue_placement.moved(
            row, hue_placement.baseline(shown), moved_by(shown, dx, dz))[0]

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
        read = hue_placement.baseline(shown)
        self.assertIsNone(hue_placement.moved(top, read, shown)[0])
        self.assertEqual(hue_placement.moved(top, read, moved_by(shown, dx=-0.1, dz=-0.2))[0],
                         {"x": 370, "height": 270})

    def test_the_monitor_strip_follows_the_screen_not_the_app(self):
        self.assertIsNone(self.check(MONITOR, True, 9, dx=0.3))


class App:
    """A Hue app that read a light's placement and sends updates without a new read."""

    def __init__(self, row, gradient=False, zones=1):
        self.row = row
        self.sent = hue_placement.shown(row, SCREEN, gradient, zones)
        self.baseline = hue_placement.baseline(self.sent)
        self.remainder = {}

    def send(self, positions=None, **move):
        """Send ``positions``, or the last sent ones moved by ``move``; the answer is
        the row's new place, or None."""
        after = positions or moved_by(self.sent, **move)
        position, self.remainder, self.baseline = hue_placement.moved(
            self.row, self.baseline, after, self.remainder)
        self.sent = after
        if position is not None:
            self.studio(**position)
        return position

    def studio(self, **place):
        """Light Studio moves the row."""
        self.row = {**self.row, "positionCm": {**self.row["positionCm"], **place}}


def desk_light(**place):
    return {**PLAY, "positionCm": {"x": 100, "height": 100, **place}}


class RemainderTests(unittest.TestCase):
    """What the grid step leaves of a move carries to the next update of the app."""

    def test_the_same_coordinates_again_never_move_a_light(self):
        # 17.5 cm snaps from x=100 to 120: the remainder is -2.5. A Hue baseline at
        # 120.0001 cm (the old rounding) made the same update move back to 115.
        app = App(desk_light())
        self.assertEqual(app.send(dx=17.5 / 300), {"x": 120, "height": 100})
        self.assertIsNone(app.send(app.sent))
        self.assertAlmostEqual(app.remainder["x"][1], -2.5)

    def test_the_same_height_again_never_moves_a_light(self):
        app = App(desk_light())
        self.assertEqual(app.send(dz=17.6 / 150), {"x": 100, "height": 120})
        self.assertIsNone(app.send(app.sent))

    def test_the_remainder_is_under_half_a_step_and_adds_up(self):
        # Two 2 cm moves, the second measured from the first, make one 5 cm step.
        app = App(desk_light())
        self.assertIsNone(app.send(dx=2 / 300))
        self.assertAlmostEqual(app.remainder["x"][1], 2)
        self.assertEqual(app.send(dx=2 / 300), {"x": 105, "height": 100})
        self.assertAlmostEqual(app.remainder["x"][1], -1)

    def test_a_move_the_wall_blocks_is_dropped(self):
        # From x=390 a move of 30 cm stops at the wall (400); moving 5 cm back left
        # then moves the light at once.
        app = App(desk_light(x=390))
        self.assertEqual(app.send(dx=30 / 300), {"x": 400, "height": 100})
        self.assertAlmostEqual(app.remainder["x"][1], 0)
        self.assertEqual(app.send(dx=-5 / 300), {"x": 395, "height": 100})

    def test_a_height_the_wall_blocks_is_dropped(self):
        app = App(desk_light(height=290))
        self.assertEqual(app.send(dz=30 / 150), {"x": 100, "height": 300})
        self.assertEqual(app.send(dz=-5 / 150), {"x": 100, "height": 295})


class AxesAreIndependentTests(unittest.TestCase):
    """An axis the app did not move keeps Light Studio's place; its remainder waits."""

    def test_the_remainder_of_an_axis_the_app_did_not_move_waits_for_its_next_move(self):
        app = App(desk_light())
        app.send(dx=2 / 300)
        app.send(dz=10 / 150)
        self.assertEqual(app.remainder["x"], (100, 2))
        self.assertEqual(app.send(dx=3 / 300), {"x": 105, "height": 110})

    def test_a_height_update_keeps_a_studio_edit_of_x(self):
        # x moves 17.5 cm (to 120, remainder -2.5); Light Studio puts the light at
        # 125; the app moves only the height. Applying the -2.5 cm would snap x back.
        app = App(desk_light())
        app.send(dx=17.5 / 300)
        app.studio(x=125)
        self.assertEqual(app.send(dz=10 / 150), {"x": 125, "height": 110})
        self.assertNotIn("x", app.remainder)

    def test_an_x_update_keeps_a_studio_edit_of_the_height(self):
        app = App(desk_light())
        app.send(dz=17.6 / 150)
        app.studio(height=125)
        self.assertEqual(app.send(dx=10 / 300), {"x": 110, "height": 125})
        self.assertNotIn("height", app.remainder)

    def test_a_resent_number_that_differs_by_noise_moves_nothing(self):
        app = App(desk_light())
        app.remainder = {"x": (100, 2.5), "height": (100, -2.5)}
        before, left = dict(app.baseline), dict(app.remainder)
        self.assertIsNone(app.send(dx=1e-9, dz=-1e-9))
        self.assertEqual((app.remainder, app.baseline), (left, before))

    def test_many_moves_below_the_threshold_add_up_per_axis(self):
        # 100 updates, each 0.03 cm further than the one before and none after a read:
        # 3 cm together, one grid step.
        for name, move in (("x", lambda cm: dict(dx=cm / 300)),
                           ("height", lambda cm: dict(dz=cm / 150))):
            with self.subTest(axis=name):
                app = App(desk_light())
                read = app.sent
                for count in range(1, 101):
                    app.send(moved_by(read, **move(0.03 * count)))
                self.assertEqual(app.row["positionCm"], {"x": 100, "height": 100, name: 105})
                # Sending the last update again moves nothing.
                self.assertIsNone(app.send(app.sent))


class StudioMoveTests(unittest.TestCase):
    """A light Light Studio moved owes the app nothing of the grid step."""

    def test_a_remainder_ends_when_light_studio_moves_the_light_on_that_axis(self):
        # A 2 cm move leaves 2 cm; Light Studio moves the light to 200; the next 2 cm
        # leave the light there (a stale remainder would make 4 cm and snap it to 205).
        for name, move in (("x", lambda cm: dict(dx=cm / 300)),
                           ("height", lambda cm: dict(dz=cm / 150))):
            with self.subTest(axis=name):
                app = App(desk_light())
                self.assertIsNone(app.send(**move(2)))
                app.studio(**{name: 200})
                self.assertIsNone(app.send(**move(2)))
                self.assertEqual(app.row["positionCm"][name], 200)

    def test_an_update_that_sees_another_place_ends_the_remainder_of_an_axis_it_did_not_move(self):
        # The row leaves x=100 and a height-only update sees it at 150; it is back at
        # 100 for the next 2 cm of x, which are the only ones that count.
        for name, other, move, still in (
                ("x", "height", lambda cm: dict(dx=cm / 300), lambda cm: dict(dz=cm / 150)),
                ("height", "x", lambda cm: dict(dz=cm / 150), lambda cm: dict(dx=cm / 300))):
            with self.subTest(axis=name):
                app = App(desk_light())
                self.assertIsNone(app.send(**move(2)))
                app.studio(**{name: 150})
                app.send(**still(10))
                app.studio(**{name: 100, other: 100})
                self.assertIsNone(app.send(**move(2)))
                self.assertEqual(app.row["positionCm"][name], 100)

    def test_a_remainder_stays_while_the_light_is_where_the_grid_put_it(self):
        app = App(desk_light())
        app.send(dx=2 / 300)
        app.studio(x=100)
        self.assertEqual(app.send(dx=2 / 300), {"x": 105, "height": 100})


class PointCountTests(unittest.TestCase):
    """The app measures a light by the middle of its positions, whatever their number."""

    def test_a_change_of_the_number_of_positions_moves_nothing_and_is_not_a_move_later(self):
        # Two ends around the middle, then one position at the middle: the app moves
        # nothing, and sending that again must not move the row either (it once did,
        # by 60 cm, against a baseline of one of the old ends).
        def spot(x, z):
            return {"x": x, "y": 0.8, "z": z}

        for name, ends in (("x", [spot(-0.2, 0), spot(0.2, 0)]),
                           ("height", [spot(0, -0.2), spot(0, 0.2)])):
            with self.subTest(axis=name):
                app = App(desk_light(), gradient=True, zones=2)
                app.baseline, app.sent = hue_placement.baseline(ends), ends
                self.assertIsNone(app.send([spot(0, 0)]))
                self.assertIsNone(app.send([spot(0, 0)]))
                self.assertEqual(app.row["positionCm"], {"x": 100, "height": 100})

    def test_a_read_then_a_change_of_the_number_of_positions(self):
        app = App(desk_light(), gradient=True, zones=3)
        middle = hue_placement.baseline(app.sent)
        one = [{"x": sum(p["x"] for p in app.sent) / 2, "y": 0.8,
                "z": sum(p["z"] for p in app.sent) / 2}]
        self.assertAlmostEqual(hue_placement.baseline(one)["x"], middle["x"])
        self.assertIsNone(app.send(one))
        self.assertIsNone(app.send(one))
        # A move of that one position moves the row as it would have the two.
        self.assertEqual(app.send(moved_by(one, 0.1, 0.2)), {"x": 130, "height": 130})

    def test_a_gradient_light_at_the_wall_moves_back_from_it_at_once(self):
        # The floor lamp stands at the right wall: the app cannot push it beyond the
        # area, and the move back is a move of the light.
        app = App({**GOVEE, "positionCm": {"x": 400, "height": 100}}, gradient=True, zones=3)
        pushed = [{**p, "x": min(1, p["x"] + 0.1)} for p in app.sent]
        self.assertIsNone(app.send(pushed))
        self.assertEqual(app.send(moved_by(pushed, dx=-0.1))["x"], 370)


if __name__ == "__main__":
    unittest.main()
