"""Lamp type vocabulary and Govee model dictionary contracts."""

import unittest

try:
    from lights_can_communicate_v2_core import govee_catalog, lamp_types
except ModuleNotFoundError:
    govee_catalog = lamp_types = None

# Every aiohue DeviceArchetypes value (Apache-2.0), as the Hue bridge sends it.
HUE_ARCHETYPES = """
bridge_v2 unknown_archetype classic_bulb sultan_bulb flood_bulb spot_bulb candle_bulb
luster_bulb pendant_round pendant_long ceiling_round ceiling_square floor_shade
floor_lantern table_shade recessed_ceiling recessed_floor single_spot double_spot
table_wash wall_lantern wall_shade flexible_lamp ground_spot wall_spot plug hue_go
hue_lightstrip hue_iris hue_bloom bollard wall_washer hue_play vintage_bulb christmas_tree
string_light hue_centris hue_lightstrip_tv hue_lightstrip_pc hue_tube hue_signe
pendant_spot ceiling_horizontal ceiling_tube bridge_v3 hue_chime vintage_candle_bulb
ellipse_bulb triangle_bulb small_globe_bulb large_globe_bulb edison_bulb up_and_down
up_and_down_up up_and_down_down hue_floodlight_camera twilight twilight_front
twilight_back hue_play_wallwasher hue_omniglow hue_omniglow_arc hue_neon hue_flux_arc
hue_go_xxl hue_switch_module string_globe string_permanent string_icicle string_grid
string_net rigid_tube flexible_tube pendant_tube vertical_tube recessed_ceiling_tube
panels wall_rectangle
""".split()

SPEC_TYPES = {
    "floor", "uplighter", "floor-shade", "table", "strip", "bar", "bulb", "spot", "pendant",
    "ceiling", "wall", "panels", "string", "other",
}


class TypeTableTests(unittest.TestCase):
    def test_vocabulary_matches_the_design(self):
        self.assertEqual(set(lamp_types.TYPES), SPEC_TYPES)

    def test_every_entry_is_complete(self):
        for name, entry in lamp_types.TYPES.items():
            with self.subTest(name):
                self.assertEqual(set(entry), {"mount", "height_cm", "width_cm", "lens_cm"})
                self.assertIn(entry["mount"], lamp_types.MOUNTS)
                self.assertGreater(entry["height_cm"], 0)
                self.assertLessEqual(entry["height_cm"], 400)
                if entry["width_cm"] is not None:
                    self.assertGreater(entry["width_cm"], 0)
                    self.assertLessEqual(entry["width_cm"], 400)
                self.assertGreaterEqual(entry["lens_cm"], 0)

    def test_table_lens_and_mounts(self):
        self.assertEqual(lamp_types.TYPES["table"]["lens_cm"], 17)
        self.assertEqual(lamp_types.TYPES["table"]["mount"], "surface")
        for name in ("floor", "uplighter", "floor-shade"):
            self.assertEqual(lamp_types.TYPES[name]["mount"], "floor")
        for name in ("pendant", "ceiling"):
            self.assertEqual(lamp_types.TYPES[name]["mount"], "ceiling")


class HueTypeTests(unittest.TestCase):
    def test_every_archetype_is_mapped_to_a_known_type_or_plug(self):
        self.assertEqual(len(HUE_ARCHETYPES), 78)
        for archetype in HUE_ARCHETYPES:
            with self.subTest(archetype):
                expected = {None} if archetype == "unknown_archetype" else SPEC_TYPES | {"plug"}
                self.assertIn(lamp_types.hue_type(archetype), expected)

    def test_one_sample_per_row_of_the_table(self):
        samples = {
            "hue_signe": "floor", "vertical_tube": "floor",
            "floor_shade": "floor-shade", "floor_lantern": "floor-shade",
            "flexible_lamp": "floor-shade",
            "table_shade": "table", "hue_go": "table", "hue_bloom": "table",
            "hue_lightstrip_tv": "strip", "flexible_tube": "strip", "hue_neon": "strip",
            "hue_play": "bar", "hue_tube": "bar", "hue_omniglow_arc": "bar",
            "classic_bulb": "bulb", "candle_bulb": "bulb", "vintage_candle_bulb": "bulb",
            "spot_bulb": "spot", "flood_bulb": "spot", "single_spot": "spot",
            "ground_spot": "spot", "recessed_floor": "spot",
            "hue_floodlight_camera": "spot",
            "pendant_round": "pendant", "pendant_tube": "pendant",
            "ceiling_round": "ceiling", "recessed_ceiling": "ceiling",
            "hue_centris": "ceiling", "panels": "ceiling",
            "wall_lantern": "wall", "up_and_down": "wall", "hue_play_wallwasher": "wall",
            "string_light": "string", "christmas_tree": "string",
            "unknown_archetype": None, "bridge_v2": "other", "hue_chime": "other",
            "hue_switch_module": "other", "bollard": "other", "twilight": "other",
            "twilight_front": "other", "twilight_back": "other",
        }
        for archetype, expected in samples.items():
            with self.subTest(archetype):
                self.assertEqual(lamp_types.hue_type(archetype), expected)

    def test_plug_unknown_and_missing(self):
        self.assertEqual(lamp_types.hue_type("plug"), "plug")
        self.assertEqual(lamp_types.hue_type("brand_new_archetype"), "other")
        self.assertEqual(lamp_types.hue_type(" Hue_Play "), "bar")
        for missing in (None, "", "  ", 7, {}, "unknown_archetype", " Unknown_Archetype "):
            with self.subTest(missing):
                self.assertIsNone(lamp_types.hue_type(missing))


class GoveeProfileTests(unittest.TestCase):
    def test_hand_entries(self):
        self.assertEqual(govee_catalog.profile("H6076"),
                         {"type": "floor", "kelvin": (2200, 6500), "rgb": True})
        self.assertEqual(govee_catalog.profile("H60B0"),
                         {"type": "uplighter", "kelvin": (2700, 6500), "rgb": True})
        self.assertEqual(govee_catalog.profile("H60B3")["type"], "uplighter")
        self.assertEqual(govee_catalog.profile("H6022")["type"], "table")

    def test_icon_mapping_and_explicit_range(self):
        self.assertEqual(govee_catalog.profile("H619A")["type"], "strip")
        self.assertEqual(govee_catalog.profile("H7065")["type"], "spot")
        self.assertEqual(govee_catalog.profile("H7050")["type"], "bulb")
        self.assertEqual(govee_catalog.profile("H7012")["type"], "string")
        self.assertEqual(govee_catalog.profile("H6061")["type"], "panels")
        self.assertEqual(govee_catalog.profile("H6087")["type"], "wall")
        self.assertEqual(govee_catalog.profile("H705A")["type"], "other")
        self.assertEqual(govee_catalog.profile("H60A1"),
                         {"type": "ceiling", "kelvin": (2200, 6500), "rgb": True})
        self.assertEqual(govee_catalog.profile("H1771")["kelvin"], (1000, 10000))
        self.assertFalse(govee_catalog.profile("H7012")["rgb"])

    def test_a_sku_without_a_row_has_the_default_profile(self):
        self.assertEqual(govee_catalog.profile("H1232"),
                         {"type": None, "kelvin": (2700, 6500), "rgb": True})
        self.assertNotIn("H1232", govee_catalog._MODELS)

    def test_no_row_repeats_the_default(self):
        default = (None, govee_catalog.SAFE_KELVIN, True)
        self.assertEqual([sku for sku, row in govee_catalog._MODELS.items() if row == default],
                         [])

    def test_plug_models_are_not_lights(self):
        for sku in ("H5080", " h5080 "):
            with self.subTest(sku):
                self.assertTrue(govee_catalog.is_plug(sku))
        for sku in ("H6076", "H5000", "", None, 5):
            with self.subTest(sku):
                self.assertFalse(govee_catalog.is_plug(sku))

    def test_unknown_sku(self):
        for sku in ("H9999", "", None, 5):
            with self.subTest(sku):
                self.assertEqual(govee_catalog.profile(sku),
                                 {"type": None, "kelvin": (2700, 6500), "rgb": True})
        self.assertEqual(govee_catalog.profile(" h60b0 ")["type"], "uplighter")

    def test_every_entry_is_well_formed(self):
        self.assertGreater(len(govee_catalog._MODELS), 50)
        self.assertEqual(list(govee_catalog._MODELS), sorted(govee_catalog._MODELS))
        for sku, (lamp_type, kelvin, rgb) in govee_catalog._MODELS.items():
            with self.subTest(sku):
                self.assertTrue(lamp_type is None or lamp_type in lamp_types.TYPES)
                self.assertLess(0, kelvin[0])
                self.assertLess(kelvin[0], kelvin[1])
                self.assertIsInstance(rgb, bool)

    def test_result_is_a_copy(self):
        first = govee_catalog.profile("H6076")
        first["type"] = "other"
        self.assertEqual(govee_catalog.profile("H6076")["type"], "floor")


if __name__ == "__main__":
    unittest.main()
