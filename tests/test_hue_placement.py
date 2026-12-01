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


class DefaultTests(unittest.TestCase):
    def test_a_gradient_light_is_placed_by_its_first_and_last_channel(self):
        self.assertEqual(hue_placement.default([2, 3, 4], gradient=True), [2, 4])

    def test_a_gradient_light_with_one_channel_keeps_two_positions(self):
        self.assertEqual(hue_placement.default([0], gradient=True), [0, 0])

    def test_another_light_is_placed_at_its_channel(self):
        self.assertEqual(hue_placement.default([12], gradient=False), [12])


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
            "outside the area": {"positions": [point(0, 1.5, 0)]},
            "not a number": {"positions": [{"x": "0", "y": 0, "z": 0}]},
            "a missing axis": {"positions": [{"x": 0, "y": 0}]},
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


if __name__ == "__main__":
    unittest.main()
