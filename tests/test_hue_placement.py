"""The light placement the Hue app keeps for the desk Entertainment area."""

import ast
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

import hue_placement  # noqa: E402
from hue_placement import InvalidPlacement  # noqa: E402
from rooms import FIRST_ROOM, Rooms  # noqa: E402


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
        self.assertEqual(hue_placement.moved(PLAY, None, hue_placement.baseline(before),
                                           moved_by(before, dy=-0.1))[0],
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
        return hue_placement.moved(
            row, screen, hue_placement.baseline(shown), moved_by(shown, **move))[0]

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
        read = hue_placement.baseline(shown)
        self.assertIsNone(hue_placement.moved(top, SCREEN, read, shown)[0])
        down = moved_by(shown, dx=-0.1, dz=-0.2)
        self.assertEqual(hue_placement.moved(top, SCREEN, read, down)[0],
                         {"x": 370, "height": 270, "depth": 30})

    def test_the_monitor_strip_follows_the_screen_not_the_app(self):
        self.assertIsNone(self.check(MONITOR, True, 9, dx=0.3))

    def test_the_strip_of_a_room_without_a_screen_moves_like_any_light(self):
        self.assertEqual(self.check(MONITOR, True, 9, screen=None, dx=0.1),
                         {"x": 130, "height": 120, "depth": 45})

    def test_the_strip_ignores_a_depth_move(self):
        self.assertIsNone(self.check(MONITOR, True, 9, dy=-0.3))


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
            self.row, SCREEN, self.baseline, after, self.remainder)
        self.sent = after
        if position is not None:
            self.studio(**position)
        return position

    def studio(self, **place):
        """Light Studio moves the row."""
        self.row = {**self.row, "positionCm": {**self.row["positionCm"], **place}}


START = {"x": 100, "height": 100, "depth": 100}


def desk_light(**place):
    return {**PLAY, "positionCm": {**START, **place}}


# An axis: its move of ``cm`` centimeters in Hue units (depth is Hue y, which falls as
# the light moves away from the front wall).
MOVES = {"x": lambda cm: dict(dx=cm / 300), "height": lambda cm: dict(dz=cm / 150),
         "depth": lambda cm: dict(dy=-cm / 150)}


class RemainderTests(unittest.TestCase):
    """What the grid step leaves of a move carries to the next update of the app."""

    def test_the_same_coordinates_again_never_move_a_light(self):
        # 17.5 cm snaps from x=100 to 120: the remainder is -2.5. A Hue baseline at
        # 120.0001 cm (the old rounding) made the same update move back to 115.
        app = App(desk_light())
        self.assertEqual(app.send(dx=17.5 / 300), {**START, "x": 120})
        self.assertIsNone(app.send(app.sent))
        self.assertAlmostEqual(app.remainder["x"][1], -2.5)

    def test_the_same_height_and_depth_again_never_move_a_light(self):
        for name in ("height", "depth"):
            with self.subTest(axis=name):
                app = App(desk_light())
                self.assertEqual(app.send(**MOVES[name](17.6)), {**START, name: 120})
                self.assertIsNone(app.send(app.sent))

    def test_the_remainder_is_under_half_a_step_and_adds_up(self):
        # Two 2 cm moves, the second measured from the first, make one 5 cm step.
        for name in MOVES:
            with self.subTest(axis=name):
                app = App(desk_light())
                self.assertIsNone(app.send(**MOVES[name](2)))
                self.assertAlmostEqual(app.remainder[name][1], 2)
                self.assertEqual(app.send(**MOVES[name](2)), {**START, name: 105})
                self.assertAlmostEqual(app.remainder[name][1], -1)

    def test_a_move_the_wall_blocks_is_dropped(self):
        # From 10 cm before the wall a move of 30 cm stops at the wall; moving 5 cm
        # back then moves the light at once.
        for name, place, wall in (("x", 390, 400), ("height", 290, 300), ("depth", 290, 300)):
            with self.subTest(axis=name):
                app = App(desk_light(**{name: place}))
                self.assertEqual(app.send(**MOVES[name](30))[name], wall)
                self.assertAlmostEqual(app.remainder[name][1], 0)
                self.assertEqual(app.send(**MOVES[name](-5))[name], wall - 5)


class AxesAreIndependentTests(unittest.TestCase):
    """An axis the app did not move keeps Light Studio's place; its remainder waits."""

    def test_the_remainder_of_an_axis_the_app_did_not_move_waits_for_its_next_move(self):
        for name, other in (("x", "height"), ("height", "depth"), ("depth", "x")):
            with self.subTest(axis=name):
                app = App(desk_light())
                app.send(**MOVES[name](2))
                app.send(**MOVES[other](10))
                at, left = app.remainder[name]
                self.assertEqual(at, 100)
                self.assertAlmostEqual(left, 2)
                self.assertEqual(app.send(**MOVES[name](3))[name], 105)

    def test_an_update_of_one_axis_keeps_a_studio_edit_of_the_others(self):
        # The app moves ``first`` by 17.6 cm (the grid applies 20 and leaves -2.4);
        # Light Studio then puts the light 25 cm along on the other axes; the app moves
        # only ``second`` by 10 cm.
        for first, second in (("x", "height"), ("height", "x"), ("depth", "x"),
                              ("x", "depth"), ("height", "depth"), ("depth", "height")):
            with self.subTest(first=first, second=second):
                app = App(desk_light())
                self.assertEqual(app.send(**MOVES[first](17.6)), {**START, first: 120})
                studio = {axis: 125 for axis in START if axis != first}
                app.studio(**studio)
                remainder = app.remainder[first]
                self.assertEqual(app.send(**MOVES[second](10)),
                                 {**studio, first: 120, second: 135})
                # The remainder of the axis the app did not move waits.
                self.assertEqual(app.remainder[first], remainder)

    def test_a_depth_update_keeps_a_studio_edit_of_x_and_height(self):
        app = App(desk_light())
        app.send(dx=17.5 / 300)
        app.studio(x=125, height=110)
        self.assertEqual(app.send(dy=-10 / 150), {"x": 125, "height": 110, "depth": 110})
        self.assertNotIn("x", app.remainder)

    def test_an_update_of_one_axis_ends_the_remainder_of_an_axis_studio_moved(self):
        # The app moves ``first`` by 2 cm (the grid applies none and leaves 2); Light
        # Studio puts the light at 125 on it; the app moves another axis: the light stays
        # at 125 and the 2 cm are gone.
        for first, second in (("x", "height"), ("height", "depth"), ("depth", "x")):
            with self.subTest(first=first, second=second):
                app = App(desk_light())
                self.assertIsNone(app.send(**MOVES[first](2)))
                app.studio(**{first: 125})
                self.assertEqual(app.send(**MOVES[second](10))[first], 125)
                self.assertNotIn(first, app.remainder)

    def test_a_resent_number_that_differs_by_noise_moves_nothing(self):
        app = App(desk_light())
        app.remainder = {"x": (100, 2.5), "height": (100, -2.5), "depth": (100, 1)}
        before, left = dict(app.baseline), dict(app.remainder)
        self.assertIsNone(app.send(dx=1e-9, dy=1e-9, dz=-1e-9))
        self.assertEqual((app.remainder, app.baseline), (left, before))

    def test_many_moves_below_the_threshold_add_up_per_axis(self):
        # 100 updates, each 0.03 cm further than the one before and none after a read:
        # 3 cm together, one grid step.
        for name in MOVES:
            with self.subTest(axis=name):
                app = App(desk_light())
                read = app.sent
                for count in range(1, 101):
                    app.send(moved_by(read, **MOVES[name](0.03 * count)))
                self.assertEqual(app.row["positionCm"], {**START, name: 105})
                # Sending the last update again moves nothing.
                self.assertIsNone(app.send(app.sent))


class StudioMoveTests(unittest.TestCase):
    """A light Light Studio moved owes the app nothing of the grid step."""

    def test_a_remainder_ends_when_light_studio_moves_the_light_on_that_axis(self):
        # A 2 cm move leaves 2 cm; Light Studio moves the light to 200; the next 2 cm
        # leave the light there (a stale remainder would make 4 cm and snap it to 205).
        for name in MOVES:
            with self.subTest(axis=name):
                app = App(desk_light())
                self.assertIsNone(app.send(**MOVES[name](2)))
                app.studio(**{name: 200})
                self.assertIsNone(app.send(**MOVES[name](2)))
                self.assertEqual(app.row["positionCm"][name], 200)

    def test_an_update_that_sees_another_place_ends_the_remainder_of_an_axis_it_did_not_move(self):
        # The row leaves 100 on one axis and an update of another axis sees it at 150;
        # it is back at 100 for the next 2 cm, which are the only ones that count.
        for name, other in (("x", "height"), ("height", "x"), ("depth", "x"),
                            ("x", "depth"), ("height", "depth"), ("depth", "height")):
            with self.subTest(axis=name, other=other):
                app = App(desk_light())
                self.assertIsNone(app.send(**MOVES[name](2)))
                app.studio(**{name: 150})
                app.send(**MOVES[other](10))
                app.studio(**START)
                self.assertIsNone(app.send(**MOVES[name](2)))
                self.assertEqual(app.row["positionCm"][name], 100)

    def test_a_remainder_stays_while_the_light_is_where_the_grid_put_it(self):
        app = App(desk_light())
        app.send(dx=2 / 300)
        app.studio(x=100)
        self.assertEqual(app.send(dx=2 / 300), {**START, "x": 105})


class PointCountTests(unittest.TestCase):
    """The app measures a light by the middle of its positions, whatever their number."""

    def test_a_change_of_the_number_of_positions_moves_nothing_and_is_not_a_move_later(self):
        # Two ends around the middle, then one position at the middle: the app moves
        # nothing, and sending that again must not move the row either (it once did,
        # by 60 cm, against a baseline of one of the old ends).
        def spot(x, y, z):
            return {"x": x, "y": y, "z": z}

        for name, ends in (("x", [spot(-0.2, 0, 0), spot(0.2, 0, 0)]),
                           ("height", [spot(0, 0, -0.2), spot(0, 0, 0.2)]),
                           ("depth", [spot(0, -0.2, 0), spot(0, 0.2, 0)])):
            with self.subTest(axis=name):
                app = App(desk_light(), gradient=True, zones=2)
                app.baseline, app.sent = hue_placement.baseline(ends), ends
                self.assertIsNone(app.send([spot(0, 0, 0)]))
                self.assertIsNone(app.send([spot(0, 0, 0)]))
                self.assertEqual(app.row["positionCm"], START)

    def test_a_read_then_a_change_of_the_number_of_positions(self):
        app = App(desk_light(), gradient=True, zones=3)
        middle = hue_placement.baseline(app.sent)
        one = [{axis: sum(p[axis] for p in app.sent) / 2 for axis in "xyz"}]
        self.assertEqual(hue_placement.baseline(one), middle)
        self.assertIsNone(app.send(one))
        self.assertIsNone(app.send(one))
        # A move of that one position moves the row as it would have the two.
        self.assertEqual(app.send(moved_by(one, dx=0.1, dy=-0.1, dz=0.2)),
                         {"x": 130, "height": 130, "depth": 115})

    def test_a_gradient_light_at_the_wall_moves_back_from_it_at_once(self):
        # The floor lamp stands at the right wall: the app cannot push it beyond the
        # area, and the move back is a move of the light.
        app = App({**GOVEE, "positionCm": {"x": 400, "height": 100, "depth": 30}},
                  gradient=True, zones=3)
        pushed = [{**p, "x": min(1, p["x"] + 0.1)} for p in app.sent]
        self.assertIsNone(app.send(pushed))
        self.assertEqual(app.send(moved_by(pushed, dx=-0.1))["x"], 370)


class NamesGuardTests(unittest.TestCase):
    def test_a_placement_refused_by_the_names_guard_keeps_the_older_layout(self):
        # Putting the rooms back writes them in the current version, without the role
        # names; a guard that refused the save must not lead there.
        from desk_layout import validate_layout
        from test_desk_layout import layout

        tree = ast.parse((ROOT / "bridge/bootstrap.py").read_text())
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in ("apply_desk_placement", "move_desk_rows")]
        with tempfile.TemporaryDirectory(prefix="tmp_placement_") as folder:
            path = Path(folder) / "desk-layout.json"
            data = validate_layout(layout())
            data["version"] = 9
            data["devices"][0]["name"] = "Desk left"
            path.write_text(json.dumps(data))
            before = path.read_bytes()
            row = data["devices"][0]
            rooms = Rooms(folder)

            def guard():
                raise OSError("names store unwritable")

            rooms.before_write = guard
            scope = {"layout_store": rooms, "sys": sys, "state": Path(folder),
                     "desk_last": {}, "desk_seen": {}, "desk_placement": {},
                     "hue_placement": SimpleNamespace(save=lambda *_: None),
                     "desk_moves": lambda *_: ({FIRST_ROOM: {row["id"]: row["positionCm"]}}, {}),
                     "placement_answer": lambda text, code: code}
            exec(compile(ast.Module(body=functions, type_ignores=[]), "bootstrap.py", "exec"),
                 scope)
            self.assertEqual(scope["apply_desk_placement"]({}, "app", None), 503)
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse((Path(folder) / "rooms.json").exists())


if __name__ == "__main__":
    unittest.main()
