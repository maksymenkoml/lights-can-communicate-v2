"""Lamp type vocabulary: how a light looks and where it is mounted.

A type is separate from a light's zones (how many colors it shows at once). Light
Studio stores the type id of each light in its layout (``shape``).

``TYPES`` maps a type id to its mount, default size and ``lens_cm``: the height of
the glowing part above the light's anchor, where Sync samples the screen. A
negative lens would hang below the anchor; every type here uses zero or more.

* ``floor``-mount lens values are measured from the base of the lamp on the floor.
  The legacy ``floor`` column places its anchor 60 cm above that base
  (``desk_layout.minimum_anchor_height``), so a caller that anchors at 60 cm
  subtracts 60 from the lens.
* A ``table`` lamp stands on its foot, so its anchor is the surface and the lens
  is the middle of the shade (17 cm).
* Every other mount places the anchor at the light itself (lens 0).

The Hue archetype list is the ``DeviceArchetypes`` enum of aiohue
(https://github.com/home-assistant-libs/aiohue by Paulus Schoutsen and Marcel van
der Veldt, Apache-2.0 License), commit 24cf4ce2eec6dddb9fa6936be4693041bdf9db20,
retrieved 2026-12-09; see ``THIRD_PARTY_NOTICES.md``.
"""

MOUNTS = ("floor", "surface", "wall", "ceiling", "free")

TYPES = {
    # A floor column; the seven-segment floor lamp H6076 is one (136 cm).
    "floor": {"mount": "floor", "height_cm": 136, "width_cm": 20, "lens_cm": 70},
    # A floor lamp that shines upward from a slim column.
    "uplighter": {"mount": "floor", "height_cm": 173, "width_cm": 30, "lens_cm": 166},
    "floor-shade": {"mount": "floor", "height_cm": 150, "width_cm": 40, "lens_cm": 120},
    "table": {"mount": "surface", "height_cm": 30, "width_cm": 18, "lens_cm": 17},
    "strip": {"mount": "wall", "height_cm": 3, "width_cm": None, "lens_cm": 0},
    "bar": {"mount": "free", "height_cm": 4, "width_cm": 25, "lens_cm": 0},
    "bulb": {"mount": "free", "height_cm": 12, "width_cm": 7, "lens_cm": 0},
    "spot": {"mount": "free", "height_cm": 10, "width_cm": 8, "lens_cm": 0},
    "pendant": {"mount": "ceiling", "height_cm": 30, "width_cm": 30, "lens_cm": 0},
    "ceiling": {"mount": "ceiling", "height_cm": 8, "width_cm": 35, "lens_cm": 0},
    "wall": {"mount": "wall", "height_cm": 20, "width_cm": 15, "lens_cm": 0},
    "panels": {"mount": "wall", "height_cm": 25, "width_cm": 25, "lens_cm": 0},
    "string": {"mount": "wall", "height_cm": 5, "width_cm": 300, "lens_cm": 0},
    "other": {"mount": "free", "height_cm": 15, "width_cm": 15, "lens_cm": 0},
}

# Every archetype of aiohue DeviceArchetypes, one line per Light Studio type.
# ``plug`` is not a light and ``unknown_archetype`` is no type; both are listed on
# their own.
_ARCHETYPES = {
    "floor": ("hue_signe", "vertical_tube"),
    "floor-shade": ("floor_shade", "floor_lantern", "flexible_lamp"),
    "table": ("table_shade", "table_wash", "hue_go", "hue_go_xxl", "hue_iris", "hue_bloom"),
    "strip": ("hue_lightstrip", "hue_lightstrip_tv", "hue_lightstrip_pc", "flexible_tube",
              "hue_neon"),
    "bar": ("hue_play", "hue_tube", "rigid_tube", "hue_omniglow", "hue_omniglow_arc",
            "hue_flux_arc"),
    "bulb": ("classic_bulb", "sultan_bulb", "candle_bulb", "luster_bulb", "vintage_bulb",
             "vintage_candle_bulb", "ellipse_bulb", "triangle_bulb", "small_globe_bulb",
             "large_globe_bulb", "edison_bulb"),
    "spot": ("spot_bulb", "flood_bulb", "single_spot", "double_spot", "ground_spot",
             "wall_spot", "recessed_floor", "hue_floodlight_camera"),
    "pendant": ("pendant_round", "pendant_long", "pendant_spot", "pendant_tube"),
    "ceiling": ("ceiling_round", "ceiling_square", "ceiling_horizontal", "ceiling_tube",
                "recessed_ceiling", "recessed_ceiling_tube", "hue_centris", "panels"),
    "wall": ("wall_lantern", "wall_shade", "wall_washer", "wall_rectangle", "up_and_down",
             "up_and_down_up", "up_and_down_down", "hue_play_wallwasher"),
    "string": ("string_light", "string_globe", "string_permanent", "string_icicle",
               "string_grid", "string_net", "christmas_tree"),
    "other": ("bridge_v2", "bridge_v3", "hue_chime", "hue_switch_module",
              "bollard", "twilight", "twilight_front", "twilight_back"),
}
PLUG = "plug"
# What Hue reports when no icon is set: the owner chooses the type in Light Studio.
UNKNOWN_ARCHETYPE = "unknown_archetype"

_BY_ARCHETYPE = {name: lamp_type for lamp_type, names in _ARCHETYPES.items() for name in names}
_BY_ARCHETYPE[PLUG] = PLUG


def hue_type(archetype):
    """Return the Light Studio type of a Hue archetype.

    ``"plug"`` for a plug (not a light), ``"other"`` for a non-empty archetype this
    table does not know (Hue adds new ones), ``None`` when there is no archetype or
    it is ``unknown_archetype`` (Light Studio asks for the type).
    """
    if not isinstance(archetype, str) or not archetype.strip():
        return None
    name = archetype.strip().lower()
    if name == UNKNOWN_ARCHETYPE:
        return None
    return _BY_ARCHETYPE.get(name, "other")
