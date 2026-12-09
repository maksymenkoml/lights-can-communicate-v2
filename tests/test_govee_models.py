"""Govee model capability table and tiers."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import govee_models  # noqa: E402
from govee_models import (  # noqa: E402
    MODELS,
    WHITE_LIMITS,
    capabilities,
    clamp_kelvin,
    mired_range,
    white_guard,
    white_range,
)

H6076 = {
    "tier": "segmented", "segments": 7, "stream_frames_per_second": 30,
    "max_gradient_packets_per_second": 2, "razer_idle_seconds": 45, "razer_lost_seconds": 5,
    "geometry": {"kind": "segmented-floor", "zones": 7, "anchor_offset_cm": 60,
                 "first_cm": 6, "span_cm": 128},
}


class GoveeModelTests(unittest.TestCase):
    def test_table_holds_the_tested_h6076_values(self):
        self.assertEqual(MODELS, {"H6076": H6076})

    def test_known_model_is_segmented(self):
        self.assertEqual(capabilities("H6076"), H6076)

    def test_unknown_or_missing_model_is_basic(self):
        for model in ("H6008", "", None, "h6076"):
            with self.subTest(model=model):
                self.assertEqual(capabilities(model), {"tier": "basic", "segments": 0})

    def test_basic_override_wins_over_the_table(self):
        self.assertEqual(capabilities("H6076", "basic"), {"tier": "basic", "segments": 0})
        self.assertEqual(capabilities("H6076", None), H6076)

    def test_unknown_tier_is_rejected(self):
        for tier in ("segmented", "Basic", "", 1):
            with self.subTest(tier=tier), self.assertRaises(ValueError):
                capabilities("H6076", tier)

    def test_result_is_a_detached_copy(self):
        capabilities("H6076")["segments"] = 1
        capabilities("H6076")["geometry"]["zones"] = 1
        self.assertEqual(capabilities("H6076"), H6076)
        self.assertEqual(MODELS["H6076"], H6076)


class WhiteRangeTests(unittest.TestCase):
    """The lamp turns dark outside its model's white range (H60B0 below 2700 K)."""

    def test_white_range_comes_from_the_model(self):
        for target, expected in (
            ({"light": "a", "model": "H60B0"}, (2700, 6500)),
            ({"light": "a", "sku": "H6076"}, (2200, 6500)),
            ({"light": "a", "model": "H9999"}, (2700, 6500)),
            ({"light": "a"}, (2700, 6500)),
            # The migrated lamps carry no model: they are H6076 lamps.
            ({"light": "govee-left"}, (2200, 6500)),
            ({"light": "govee-right", "tier": "basic"}, (2200, 6500)),
            # A wider model range is narrowed to the limits the adapter sends at all.
            ({"light": "a", "model": "H1771"}, (2000, 9000)),
        ):
            with self.subTest(target=target):
                self.assertEqual(white_range(target), expected)

    def test_every_dictionary_model_gets_a_usable_range_inside_the_limits(self):
        catalog = govee_models._catalog()
        self.assertGreater(len(catalog._MODELS), 100)
        for model in catalog._MODELS:
            with self.subTest(model=model):
                low, high = white_range({"light": "a", "model": model})
                self.assertLessEqual(WHITE_LIMITS[0], low)
                self.assertLess(low, high)
                self.assertLessEqual(high, WHITE_LIMITS[1])
                mired = mired_range((low, high))
                self.assertLess(mired[0], mired[1])

    def test_a_range_outside_the_limits_falls_back_to_the_safe_range(self):
        catalog = govee_models._catalog()
        for kelvin in ((9500, 12000), (1000, 1800), (9000, 9500), (5000, 5000)):
            with self.subTest(kelvin=kelvin), patch.object(
                    catalog, "profile",
                    return_value={"type": None, "kelvin": kelvin, "rgb": True}):
                self.assertEqual(white_range({"light": "a", "model": "HX"}),
                                 catalog.SAFE_KELVIN)

    def test_mired_range_is_inside_the_homekit_limits(self):
        self.assertEqual(mired_range((2700, 6500)), (154, 370))
        self.assertEqual(mired_range((2200, 6500)), (154, 455))
        self.assertEqual(mired_range((1000, 30000)), (50, 500))

    def test_clamp_rounds_into_the_range(self):
        self.assertEqual(clamp_kelvin(2000, (2700, 6500)), 2700)
        self.assertEqual(clamp_kelvin(4000.4, (2700, 6500)), 4000)
        self.assertEqual(clamp_kelvin(9000, (2700, 6500)), 6500)

    def test_the_white_guard_clamps_every_white_command_before_the_transport(self):
        sent = []
        send = white_guard(lambda device, command, data: sent.append((command, data)) or True)
        for device, kelvin, expected in (
            ({"light": "a", "model": "H60B0"}, 2000, 2700),
            ({"light": "a", "model": "H6076"}, 2000, 2200),
            ({"light": "a", "model": "H9999"}, 9000, 6500),
            ({"light": "govee-left"}, 2000, 2200),
            ({"light": "govee-right"}, 9000, 6500),
            ({"light": "a", "model": "H60B0"}, 4000, 4000),
        ):
            with self.subTest(device=device, kelvin=kelvin):
                data = {"color": {"r": 255, "g": 255, "b": 255}, "colorTemInKelvin": kelvin}
                self.assertTrue(send(device, "colorwc", data))
                self.assertEqual(sent[-1], ("colorwc", {**data, "colorTemInKelvin": expected}))
                # The caller's command is not changed.
                self.assertEqual(data["colorTemInKelvin"], kelvin)

    def test_the_white_guard_leaves_colors_and_other_commands_alone(self):
        sent = []
        send = white_guard(lambda device, command, data: sent.append((command, data)) or True)
        device = {"light": "a", "model": "H60B0"}
        rgb = {"color": {"r": 255, "g": 0, "b": 0}, "colorTemInKelvin": 0}
        send(device, "colorwc", rgb)
        send(device, "brightness", {"value": 40})
        send(device, "turn", {"value": 1})
        self.assertEqual(sent, [("colorwc", rgb), ("brightness", {"value": 40}),
                                ("turn", {"value": 1})])
        self.assertIs(sent[0][1], rgb)
