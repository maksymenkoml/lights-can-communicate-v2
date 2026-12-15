"""Govee model dictionary: lamp type, white range and RGB support per SKU.

The table below was generated once from two public sources, retrieved
2026-12-09, and is committed as plain data (nothing is downloaded at run time):

* govee2mqtt (https://github.com/wez/govee2mqtt, MIT License, Copyright (c)
  2024-Present Wez Furlong), commit 6f5a8449ca63da8bdc7cc696288a993681ff2a69,
  ``src/undoc_api`` quirks table ``quirks.rs``: the icon of each light SKU, mapped to a type
  (FLOOR_LAMP -> floor; DESK, NIGHTLIGHT -> table; STRIP, STRIP_ALT, TV_BACK ->
  strip; BULB -> bulb; FLOOD, SPOTLIGHT -> spot; CEILING -> ceiling;
  WALL_SCONCE -> wall; HEX, TRIANGLE -> panels; STRING -> string;
  OUTDOOR_LAMP -> other).
* govee-local-api (https://github.com/Galorhallen/govee-local-api by Galorhallen,
  Apache-2.0 License), commit 18aa5338fe3ae0071d227885816265edd2072b5d (branch
  ``develop``), ``light_capabilities.py``: the explicit white range and whether the
  model has RGB. The library's own 2000-9000 K fallback is not copied: a model
  without an explicit range gets the safe 2700-6500 K.

A SKU the table does not list, or lists without a difference from the default, has
type ``None`` (the owner picks its type in Light Studio), the safe white range and
RGB: the table keeps only the SKUs that differ from that default. Hand entries win
over both sources: H6022 ``table``, H6076 ``floor`` 2200-6500 K, H60B0 and H60B3
``uplighter`` 2700-6500 K.
Attribution and license names are in ``THIRD_PARTY_NOTICES.md``.
"""

SAFE_KELVIN = (2700, 6500)
# Govee smart plugs: not lights, so discovery never offers them and enrollment
# refuses them. Only models the repository has met are named.
PLUG_MODELS = frozenset({"H5080"})

# SKU -> (type or None, (min kelvin, max kelvin), has RGB), sorted by SKU. A SKU
# whose row would be (None, SAFE_KELVIN, True) is absent: ``profile`` gives that.
_MODELS = {
    "H1771": (None, (1000, 10000), True),
    "H3A53": (None, (1000, 10000), True),
    "H6003": ('bulb', (2700, 6500), True),
    "H6022": ('table', (2700, 6500), True),
    "H6046": ('strip', (2700, 6500), True),
    "H6047": ('strip', (2700, 6500), True),
    "H6051": ('table', (2700, 6500), True),
    "H6053": ('strip', (2700, 6500), True),
    "H6056": ('strip', (2700, 6500), True),
    "H6059": ('table', (2700, 6500), True),
    "H6061": ('panels', (2700, 6500), True),
    "H6062": ('strip', (2700, 6500), True),
    "H6065": ('strip', (2700, 6500), True),
    "H6066": ('panels', (2700, 6500), True),
    "H6067": ('panels', (2700, 6500), True),
    "H6072": ('floor', (2700, 6500), True),
    "H6073": ('floor', (2700, 6500), True),
    "H6076": ('floor', (2200, 6500), True),
    "H6078": ('floor', (2700, 6500), True),
    "H607C": (None, (2200, 6500), True),
    "H6087": ('wall', (2700, 6500), True),
    "H6093": (None, (2700, 6500), False),
    "H60A1": ('ceiling', (2200, 6500), True),
    "H60B0": ('uplighter', (2700, 6500), True),
    "H60B3": ('uplighter', (2700, 6500), True),
    "H6102": ('strip', (2700, 6500), True),
    "H610A": ('strip', (2700, 6500), True),
    "H610B": ('strip', (2700, 6500), True),
    "H6117": ('strip', (2700, 6500), True),
    "H6119": ('strip', (2700, 6500), True),
    "H6121": ('strip', (2700, 6500), True),
    "H612F": (None, (2800, 9000), True),
    "H6141": ('strip', (2700, 6500), True),
    "H6154": ('strip', (2700, 6500), True),
    "H6159": ('strip', (2700, 6500), True),
    "H615E": ('strip', (2700, 6500), True),
    "H6163": ('strip', (2700, 6500), True),
    "H6168": ('strip', (2700, 6500), True),
    "H6172": ('strip', (2700, 6500), True),
    "H6173": ('strip', (2700, 6500), True),
    "H6176": ('strip', (2700, 6500), True),
    "H617C": ('strip', (2700, 6500), True),
    "H617E": ('strip', (2700, 6500), True),
    "H617F": ('strip', (2700, 6500), True),
    "H618A": ('strip', (2700, 6500), True),
    "H618C": ('strip', (2700, 6500), True),
    "H618E": ('strip', (2700, 6500), True),
    "H618F": ('strip', (2700, 6500), True),
    "H619A": ('strip', (2700, 6500), True),
    "H619B": ('strip', (2700, 6500), True),
    "H619C": ('strip', (2700, 6500), True),
    "H619D": ('strip', (2700, 6500), True),
    "H619E": ('strip', (2700, 6500), True),
    "H619Z": ('strip', (2700, 6500), True),
    "H61A0": ('strip', (2700, 6500), True),
    "H61A1": ('strip', (2700, 6500), True),
    "H61A2": ('strip', (2700, 6500), True),
    "H61A3": ('strip', (2700, 6500), True),
    "H61A5": ('strip', (2700, 6500), True),
    "H61A8": ('strip', (2700, 6500), True),
    "H61B2": ('strip', (2700, 6500), True),
    "H61B3": (None, (2000, 7200), True),
    "H61E1": ('strip', (2700, 6500), True),
    "H7012": ('string', (2700, 6500), False),
    "H7013": ('string', (2700, 6500), False),
    "H7021": ('string', (2700, 6500), True),
    "H7028": ('string', (2700, 6500), True),
    "H7041": ('string', (2700, 6500), True),
    "H7042": ('string', (2700, 6500), True),
    "H7050": ('bulb', (2700, 6500), True),
    "H7051": ('bulb', (2700, 6500), True),
    "H7052": ('string', (2700, 6500), True),
    "H7055": ('bulb', (2700, 6500), True),
    "H705A": ('other', (2700, 6500), True),
    "H705B": ('other', (2700, 6500), True),
    "H7060": ('spot', (2700, 6500), True),
    "H7061": ('spot', (2700, 6500), True),
    "H7062": ('spot', (2700, 6500), True),
    "H7065": ('spot', (2700, 6500), True),
}


def is_plug(sku):
    """Whether ``sku`` is a Govee smart plug (a non-light)."""
    return isinstance(sku, str) and sku.strip().upper() in PLUG_MODELS


def profile(sku):
    """Return ``{"type", "kelvin", "rgb"}`` for a Govee SKU.

    An unknown or malformed SKU has no type, the safe white range 2700-6500 K and
    RGB. The result is a fresh dictionary the caller may change.
    """
    entry = _MODELS.get(sku.strip().upper()) if isinstance(sku, str) else None
    if entry is None:
        return {"type": None, "kelvin": SAFE_KELVIN, "rgb": True}
    lamp_type, kelvin, rgb = entry
    return {"type": lamp_type, "kelvin": kelvin, "rgb": rgb}
