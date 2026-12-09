# Lamp types

Owner approved 2026-12-09. Backward compatibility is not required.

## Why

A new Govee Uplighter Floor Lamp (H60B0) was online but missing from Light
Studio. The core lists a light only when its model is in a six-model profile
table; every other model is marked unsupported and Light Studio hides it
silently. The same filter hides every Hue light except the Play bars and two
gradient strips. The product targets any Hue or Govee light, so the model
whitelist must go.

## Goals

- Every Hue and Govee light the core discovers can be added. Plugs are not
  lights and stay hidden.
- Each light has a **type** (how it looks and where it is mounted) that is
  separate from its **zones** (how many colors it can show at once).
- The type comes from the Hue bridge for Hue lights and from a Govee model
  dictionary for Govee lights. When it is unknown, Light Studio asks for it when
  the light is added. The owner can change the type of any light.
- White never leaves the range a Govee model accepts. H60B0 turns dark outside
  2700-6500 K.

## Non-goals

- No new segment control. Only H6076 stays segmented; every other Govee model
  is a basic light (one color, brightness, power). H60B0's side ring needs its
  own frames and a live test first.
- No write-back of the chosen type to the Hue app (78 Hue archetypes map to
  fewer Light Studio types).
- No runtime download of model data.

## Approaches

1. **Chosen: own dictionary plus a manual choice.** Hue types come from the
   bridge, Govee types from a dictionary in the repository, and the owner picks
   the type of an unknown light.
2. Manual choice only: every new Govee light asks for its type. Simpler, worse
   for the owner.
3. Download a dictionary at runtime: the core would depend on a third-party
   server.

## Design

### Types

One vocabulary in the core, served to Light Studio with the catalog. The
existing ids stay.

| Type | Mount | Hue archetypes | Govee icon (govee2mqtt) |
|---|---|---|---|
| `floor` (column) | floor | hue_signe, vertical_tube | FLOOR_LAMP |
| `uplighter` | floor | - | (H60B0, H60B3 by hand) |
| `floor-shade` | floor | floor_shade, floor_lantern, flexible_lamp | - |
| `table` | surface | table_shade, table_wash, hue_go, hue_go_xxl, hue_iris, hue_bloom | DESK, NIGHTLIGHT |
| `strip` | wall / screen | hue_lightstrip*, flexible_tube, hue_neon | STRIP, STRIP_ALT, TV_BACK |
| `bar` | free | hue_play, hue_tube, rigid_tube, hue_omniglow*, hue_flux_arc | - |
| `bulb` | free | *_bulb | BULB |
| `spot` | free | spot_bulb, flood_bulb, *_spot (incl. wall_spot), recessed_floor, hue_floodlight_camera | FLOOD, SPOTLIGHT |
| `pendant` | ceiling | pendant_* | - |
| `ceiling` | ceiling | ceiling_*, recessed_ceiling*, hue_centris, panels | CEILING |
| `wall` | wall | wall_* (not wall_spot), up_and_down*, hue_play_wallwasher | WALL_SCONCE |
| `panels` | wall | - | HEX, TRIANGLE |
| `string` | wall | string_*, christmas_tree | STRING |
| `other` | free | outdoor archetypes, any archetype not listed here | OUTDOOR_LAMP |
| None (Light Studio asks) | - | unknown_archetype, no archetype | unknown SKU, SKU without an icon |

Each type carries its mount, default size and the height of its light above
its anchor. Sync samples the screen at that height (today only `table` has it:
17 cm).

### Hue

The core reads `light.metadata.archetype` (the owner's choice in the Hue app),
else the device's `product_archetype`. `unknown_archetype` counts as no
archetype; with neither, the type is None and Light Studio asks. Zones come from
`light.gradient.points_capable`, else 1, and the light registry keeps them at
enrollment, so a light for scenes only is still a gradient light. `plug` is
hidden. A light without color is shown as not addable ("white only") until
white-only lights are supported. A device without a model id lists its light
with an empty model.

### Govee

A Python module in the core holds the dictionary per SKU: type, white range
and whether the model has RGB. Seed sources, with attribution in
`THIRD_PARTY_NOTICES.md`:

- govee2mqtt `quirks.rs` (MIT): icon per SKU, mapped to a type by the table
  above.
- govee-local-api `light_capabilities.py` (Apache-2.0): explicit white range
  and RGB support.
- Hand entries override both: H6022 `table`, H6076 `floor` 2200-6500 K,
  H60B0/H60B3 `uplighter` 2700-6500 K.

An unknown SKU has no type and the safe white range 2700-6500 K.

### White range

The adapter clamps every Govee white command to the model's range instead of
2000-9000 K. The HomeKit accessory advertises the same range in mired, so Home
and Adaptive Lighting do not offer values the lamp rejects.

### Light Studio

- The type is stored per light in the room layout (`shape`). The catalog type
  is the default when the light is added.
- Adding a light without a type opens a type list ("What kind of lamp is
  this?"). The lamp card has a Type row to change it.
- Drawing and Sync use type, zones and mount, not the model. A floor lamp with
  one zone is one color; the seven-segment drawing belongs to a light with
  seven zones.
- Types without their own drawing yet use a neutral placeholder. The visual
  library is a separate step with sketches shown to the owner first.
- Not addable lights (white only, ambiguous address) are shown greyed with the
  reason. Plugs are not shown.

## Steps

1. Core and adapter: type vocabulary, Hue types and zones, Govee dictionary,
   white range, catalog without the model whitelist.
2. Light Studio: type choice, type-driven drawing and Sync heights, greyed
   lights. Owner test on the NAS, then one PR.
3. Visual library: sketches first, then a separate PR.

## Left to the builder

Default sizes and light heights per type, the placeholder drawing, and the
exact Hue archetype list per type (from aiohue `DeviceArchetypes`).
