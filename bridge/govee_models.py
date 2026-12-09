"""Capability table of the Govee models and the tier of a light.

Tiers: ``segmented`` models are in the table and carry tested values (segment
count, frame and packet rates, DreamView timing, geometry). Every other model, or a
light forced to ``basic`` in the registry, is a basic light: one color for the whole
lamp through ``colorwc`` plus brightness and power. A model joins the table only after
a live test.
"""

import copy
import math
import sys
from pathlib import Path

# Tested values per model. H6076 is the seven-segment floor lamp: its anchor is
# 60 cm above the base, and the segments span 128 cm starting 6 cm above the base.
MODELS = {
    "H6076": {
        "tier": "segmented",
        "segments": 7,
        # DreamView frames per second while Sync streams. With a new color in every
        # frame both lamps answered most status polls up to 30 frames/s; at 35 the
        # left one lost a quarter of them (bridge/evidence/dreamview-status-gaps.json).
        "stream_frames_per_second": 30,
        "max_gradient_packets_per_second": 2,
        # The lamp leaves DreamView after about a minute without frames. Switching the
        # mode on while it is already on blanks the lamp for a moment, so the mode is
        # sent only when the lamp may have left it: at every stream start, after a
        # frame gap close to that timeout, after a verified Off and after a status
        # loss long enough for a power cycle. Short status misses keep it.
        "razer_idle_seconds": 45,
        "razer_lost_seconds": 5,
        "geometry": {"kind": "segmented-floor", "zones": 7, "anchor_offset_cm": 60,
                     "first_cm": 6, "span_cm": 128},
    },
}
TIERS = (None, "basic")
BASIC = {"tier": "basic", "segments": 0}
# The two lamps migrated from the live targets file carry no model; the adapter
# always drove them with these values (and enabled their segments only in the
# gradient mode). Any other light without a model is basic.
LEGACY_MODEL = "H6076"
LEGACY_LIGHTS = ("govee-left", "govee-right")


def capabilities(model, tier=None):
    """Return a copy of the model entry, or the basic entry for other models or ``basic``."""
    if tier not in TIERS:
        raise ValueError("Unknown Govee tier")
    entry = MODELS.get(model) if tier is None and type(model) is str else None
    return copy.deepcopy(entry if entry is not None else BASIC)


def target_capabilities(target):
    """Return the capabilities of an adapter target from its model and tier.

    A migrated lamp without a model and without a tier predates the table and
    keeps the values the adapter always used for it.
    """
    model = target.get("sku") or target.get("model")
    tier = target.get("tier")
    if model is None and tier is None and target.get("light") in LEGACY_LIGHTS:
        return capabilities(LEGACY_MODEL)
    return capabilities(model, tier)


# HomeKit limits of the ColorTemperature characteristic, in mired.
HOMEKIT_MIRED = (50, 500)
# Kelvin the adapter sends at all: the limits of its color math and of the
# preview. A model's own white range is narrowed to these limits.
WHITE_LIMITS = (2000, 9000)


def _catalog():
    """Import the core's Govee model dictionary wherever this module runs.

    The adapter has the core on its path. The gateway imports this module before
    the core is on its path, so the import waits until a white range is needed.
    """
    try:
        from lights_can_communicate_v2_core import govee_catalog
    except ModuleNotFoundError:
        here = Path(__file__).resolve().parent
        archive, package = "lights-can-communicate-v2.pyz", "lights_can_communicate_v2_core"
        for path, present in ((here / archive, (here / archive).is_file()),
                              (here, (here / package).is_dir()),
                              (here.parent, (here.parent / package).is_dir())):
            if present and str(path) not in sys.path:
                sys.path.append(str(path))
        from lights_can_communicate_v2_core import govee_catalog
    return govee_catalog


def white_range(target):
    """Return the ``(min, max)`` kelvin of an adapter target's white.

    The range comes from the model in the core's Govee dictionary, inside
    ``WHITE_LIMITS``; an unknown or missing model gets the safe range there, and so
    does a model whose range lies outside those limits. The two migrated lamps
    without a model are H6076 lamps.
    """
    model = target.get("sku") or target.get("model")
    if model is None and target.get("light") in LEGACY_LIGHTS:
        model = LEGACY_MODEL
    catalog = _catalog()
    low, high = catalog.profile(model)["kelvin"]
    low, high = max(low, WHITE_LIMITS[0]), min(high, WHITE_LIMITS[1])
    return (low, high) if low < high else catalog.SAFE_KELVIN


def clamp_kelvin(kelvin, bounds):
    """``kelvin`` moved into ``bounds``: the white the lamp can show."""
    low, high = bounds
    return max(low, min(high, round(kelvin)))


def mired_range(bounds):
    """The ``(min, max)`` mired of a kelvin range, inside the HomeKit limits."""
    low, high = bounds
    return (max(HOMEKIT_MIRED[0], round(1e6 / high)),
            min(HOMEKIT_MIRED[1], round(1e6 / low)))


def white_guard(send):
    """Wrap a Govee sender so that no white command leaves the lamp's range.

    Every writer clamps its own white already; this is the last step before the
    transport, so a new writer cannot send a white the lamp turns dark on.
    """
    def guarded(device, command, data):
        if command == "colorwc" and isinstance(data, dict):
            kelvin = data.get("colorTemInKelvin")
            if type(kelvin) in (int, float) and math.isfinite(kelvin) and kelvin != 0:
                clamped = clamp_kelvin(kelvin, white_range(device))
                if clamped != kelvin:
                    data = {**data, "colorTemInKelvin": clamped}
        return send(device, command, data)

    return guarded
