import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import govee_sections as sections  # noqa: E402
from govee_models import sectioned  # noqa: E402


class FrameTests(unittest.TestCase):
    def test_frames_match_the_vectors_verified_on_the_lamp(self):
        self.assertEqual(
            sections.switch("ring", False).hex(" "), "33 30 02 00" + " 00" * 15 + " 01")
        self.assertEqual(
            sections.switch("top", True).hex(" "), "33 30 01 01" + " 00" * 15 + " 03")
        self.assertEqual(
            sections.colour("top", (255, 0, 0)).hex(" "),
            "33 05 2c 01 01 ff 00 00" + " 00" * 11 + " e5")
        self.assertEqual(
            sections.colour("ring", (0, 0, 255)).hex(" "),
            "33 05 2c 02 01 00 00 ff 00 00 ff" + " 00" * 8 + " 19")
        self.assertEqual(
            sections.brightness("top", 100).hex(" "), "33 05 2c 01 02 64" + " 00" * 13 + " 7d")
        self.assertEqual(
            sections.brightness("ring", 20).hex(" "), "33 05 2c 02 02 14 ff" + " 00" * 12 + " f1")
        self.assertEqual(
            sections.white("lower", 3000).hex(" "), "33 05 2c 03 01 0b b8" + " 00" * 12 + " ab")
        self.assertEqual(sections.white("lower", 2000)[5:7], (2700).to_bytes(2, "big"))
        with self.assertRaises(ValueError):
            sections.colour("lower", (1, 2, 3))

    def test_every_frame_is_twenty_bytes_with_a_zero_xor(self):
        frames = [
            sections.switch("lower", True),
            sections.colour("ring", (9, 8, 7)),
            sections.white("top", 4500),
            sections.white("ring", 9999),
            sections.brightness("lower", 0),
        ]
        for frame in frames:
            self.assertEqual(len(frame), 20)
            checksum = 0
            for byte in frame:
                checksum ^= byte
            self.assertEqual(checksum, 0)

    def test_white_carries_the_kelvin_clamped_and_an_approximate_rgb(self):
        top = sections.white("top", 3000)
        self.assertEqual(top[5:8], bytes(sections.kelvin_rgb(3000)))
        self.assertEqual(top[8:10], (3000).to_bytes(2, "big"))
        ring = sections.white("ring", 9000)
        self.assertEqual(ring[8:10], (6500).to_bytes(2, "big"))
        self.assertEqual(ring[10], 0xFF)
        self.assertEqual(sections.white("top", 100)[8:10], (2700).to_bytes(2, "big"))

    def test_brightness_is_clamped_to_one_to_hundred(self):
        self.assertEqual(sections.brightness("top", 0)[5], 1)
        self.assertEqual(sections.brightness("top", 500)[5], 100)

    def test_unknown_zone_is_refused(self):
        with self.assertRaises(ValueError):
            sections.switch("middle", True)

    def test_kelvin_rgb_is_the_tanner_helland_approximation(self):
        self.assertEqual(sections.kelvin_rgb(6600), (255, 255, 255))
        self.assertEqual(sections.kelvin_rgb(2700), (255, 167, 87))
        red, green, blue = sections.kelvin_rgb(6500)
        self.assertGreater(blue, 240)
        self.assertEqual(sections.kelvin_rgb(1000)[2], 0)
        for kelvin in (1000, 2700, 6500, 12000, 40000):
            self.assertTrue(all(0 <= value <= 255 for value in sections.kelvin_rgb(kelvin)))

    def test_command_wraps_frames_as_base64_ptreal_data(self):
        frames = [sections.switch("top", True), sections.brightness("top", 50)]
        data = sections.command(frames)
        self.assertEqual(set(data), {"command"})
        self.assertEqual([base64.b64decode(item) for item in data["command"]], frames)


class RuleTests(unittest.TestCase):
    def test_default_zones_light_top_and_ring(self):
        zones = sections.default_zones()
        self.assertEqual(sections.lit(zones), ["top", "ring"])
        self.assertEqual(zones["order"], ["top", "ring"])
        self.assertFalse(zones["lower"]["on"])
        self.assertEqual(zones["top"]["kelvin"], 2700)
        self.assertIsNone(zones["ring"]["hue"])

    def test_third_zone_turns_off_the_oldest(self):
        zones = sections.default_zones()
        self.assertEqual(sections.turn_on(zones, "lower"), ["top"])
        self.assertEqual(sections.lit(zones), ["ring", "lower"])
        self.assertFalse(zones["top"]["on"])
        self.assertTrue(zones["lower"]["on"])

    def test_turning_on_a_lit_zone_keeps_the_others(self):
        zones = sections.default_zones()
        self.assertEqual(sections.turn_on(zones, "top"), [])
        self.assertEqual(sections.lit(zones), ["ring", "top"])
        self.assertTrue(zones["ring"]["on"])
        self.assertEqual(sections.turn_on(zones, "lower"), ["ring"])
        self.assertEqual(sections.lit(zones), ["top", "lower"])

    def test_turn_off_leaves_the_others_and_frees_a_slot(self):
        zones = sections.default_zones()
        sections.turn_off(zones, "top")
        self.assertEqual(sections.lit(zones), ["ring"])
        self.assertEqual(sections.turn_on(zones, "lower"), [])
        self.assertEqual(sections.lit(zones), ["ring", "lower"])
        sections.turn_off(zones, "top")
        self.assertEqual(sections.lit(zones), ["ring", "lower"])

    def test_section_set_sends_offs_first(self):
        zones = sections.default_zones()
        zones["ring"].update(hue=0, saturation=100, kelvin=None, brightness=40)
        zones["top"]["brightness"] = 70
        frames = sections.section_set(zones)
        self.assertEqual(frames, [
            sections.switch("lower", False),
            sections.switch("top", True),
            sections.white("top", 2700),
            sections.brightness("top", 70),
            sections.switch("ring", True),
            sections.colour("ring", (255, 0, 0)),
            sections.brightness("ring", 40),
        ])

    def test_section_switches_send_no_look(self):
        zones = sections.default_zones()
        zones["ring"].update(hue=0, saturation=100, kelvin=None, brightness=40)
        sections.turn_on(zones, "lower")
        self.assertEqual(sections.section_switches(zones), [
            sections.switch("top", False),
            sections.switch("ring", True),
            sections.switch("lower", True),
        ])

    def test_section_set_sends_no_colour_when_a_zone_has_neither(self):
        zones = sections.default_zones()
        zones["top"]["kelvin"] = None
        frames = sections.section_set(zones)
        self.assertEqual(
            frames[1:3], [sections.switch("top", True), sections.brightness("top", 100)])

    def test_zone_frames_show_one_zone(self):
        zones = sections.default_zones()
        sections.turn_on(zones, "lower")
        zones["lower"].update(brightness=30, kelvin=4000)
        self.assertEqual(sections.zone_frames(zones, "lower"), [
            sections.switch("lower", True),
            sections.white("lower", 4000),
            sections.brightness("lower", 30),
        ])
        self.assertEqual(sections.zone_frames(zones, "top"), [sections.switch("top", False)])

    def test_paint_skips_lower_and_unlit(self):
        zones = sections.default_zones()
        sections.turn_off(zones, "top")
        sections.turn_off(zones, "ring")
        sections.turn_on(zones, "lower")
        self.assertEqual(sections.paint(zones, (1, 2, 3), None, 50), [])
        sections.turn_on(zones, "top")
        self.assertEqual(sections.paint(zones, (1, 2, 3), None, 50), [
            sections.colour("top", (1, 2, 3)),
            sections.brightness("top", 50),
        ])

    def test_paint_white_uses_kelvin(self):
        zones = sections.default_zones()
        self.assertEqual(sections.paint(zones, (1, 2, 3), 3500, 80), [
            sections.white("top", 3500),
            sections.brightness("top", 80),
            sections.white("ring", 3500),
            sections.brightness("ring", 80),
        ])

    def test_load_zones_repairs_bad_values(self):
        self.assertEqual(sections.load_zones("nope"), sections.default_zones())
        self.assertEqual(sections.load_zones(None), sections.default_zones())
        saved = sections.default_zones()
        saved["top"]["brightness"] = 500
        saved["ring"]["hue"] = "red"
        saved["lower"] = "broken"
        loaded = sections.load_zones(saved)
        self.assertEqual(loaded["top"]["brightness"], 100)
        self.assertIsNone(loaded["ring"]["hue"])
        self.assertEqual(loaded["lower"], sections.default_zones()["lower"])
        crowded = sections.default_zones()
        for name in sections.ZONES:
            crowded[name]["on"] = True
        crowded["order"] = ["lower", "top", "ring", "top", "bogus"]
        loaded = sections.load_zones(crowded)
        self.assertEqual(len(sections.lit(loaded)), 2)
        self.assertEqual(loaded["order"], ["top", "ring"])
        self.assertFalse(loaded["lower"]["on"])

    def test_load_zones_ignores_unhashable_order_entries(self):
        saved = sections.default_zones()
        saved["order"] = [["x"], {}, 3, "ring"]
        loaded = sections.load_zones(saved)
        self.assertEqual(loaded["order"], ["top", "ring"])
        self.assertEqual(sections.lit(loaded), ["top", "ring"])

    def test_load_zones_keeps_a_valid_state_and_drops_unlit_order_entries(self):
        saved = sections.default_zones()
        sections.turn_on(saved, "lower")
        saved["ring"]["hue"] = 120.5
        saved["ring"]["saturation"] = 80
        saved["ring"]["kelvin"] = None
        saved["order"] = ["top", "ring", "lower"]
        loaded = sections.load_zones(saved)
        self.assertEqual(loaded["order"], ["ring", "lower"])
        self.assertEqual(loaded["ring"]["hue"], 120.5)
        self.assertIsNone(loaded["ring"]["kelvin"])
        self.assertIsNot(loaded["ring"], saved["ring"])


class ModelTests(unittest.TestCase):
    def test_sectioned_models(self):
        self.assertTrue(sectioned({"model": "h60b0"}))
        self.assertTrue(sectioned({"sku": "H60B0"}))
        self.assertFalse(sectioned({"sku": "H6076"}))
        self.assertFalse(sectioned({}))


class PacerTests(unittest.TestCase):
    def test_slots_are_spaced_per_lamp(self):
        pacer = sections.Pacer()
        self.assertEqual(sections.GAP, 0.15)
        self.assertTrue(pacer.try_claim("a", 10.0))
        self.assertFalse(pacer.try_claim("a", 10.1))
        self.assertTrue(pacer.try_claim("b", 10.1))
        self.assertTrue(pacer.try_claim("a", 10.15))
        # A booked slot waits for the free one and holds the next one back.
        self.assertAlmostEqual(pacer.reserve("a", 10.2), 0.1)
        self.assertFalse(pacer.try_claim("a", 10.4))
        self.assertTrue(pacer.try_claim("a", 10.45))
        self.assertEqual(pacer.reserve("c", 0.0), 0)

    def test_a_long_queue_waits_at_most_the_limit(self):
        pacer = sections.Pacer(gap=0.15, wait_limit=0.2)
        waits = [pacer.reserve("a", 0.0) for _ in range(4)]
        self.assertEqual([round(wait, 2) for wait in waits], [0, 0.15, 0.2, 0.2])


if __name__ == "__main__":
    unittest.main()
