# Hue app light placement and Light Studio, both ways

Owner decision, 2026-12-01.

## Intent

On a real Hue bridge, the light placement of an Entertainment area in the Hue app
decides which part of the picture each light shows during Sync. In this project
Light Studio holds that placement (front-wall positions in centimeters, the
screen, calibration), and the Hue app placement was only kept for display. The
owner wants one placement: a light moved in the Hue app moves in Light Studio and
changes Sync; a light moved in Light Studio shows at its new place in the Hue app.

## Approaches

1. Both ways (chosen). The Hue app shows the Light Studio placement; a move in
   the Hue app moves the light's Light Studio row.
2. Light Studio to the Hue app only. A move in the Hue app snaps back.

The owner picked 1: it matches the original bridge, where the app placement
matters.

## Design

- Frame. The Hue area is a cube from -1 to 1. Its left-right axis `x` covers the
  Light Studio wall from -200 to 400 cm (`x = (cm - 100) / 300`); its height axis
  `z` covers 0 to 300 cm (`z = (cm - 150) / 150`). Every valid Light Studio
  position is inside the cube, so a round trip keeps the position. An end of a
  light can reach past the wall (the monitor strip along a screen at the edge);
  it shows at the cube's edge, because the app refuses a position outside it.
- Depth. Light Studio knows the front wall only. The Hue depth axis `y` is kept as
  the app last set it (`state/hue-placement.json`), 0.8 by default.
  Update: depth now travels both ways and the stored `y` is replaced by the
  layout depth (`y = 1 - depth / 150`); see `2026-12-01-light-studio-depth.md`.
- What the app sees. A gradient light gets two positions, its first and last Sync
  zone (`light_geometry.zone_points`); the monitor strip its left and right screen
  edge at the screen's middle height; any other light one position at its zone.
  A light without a Light Studio row keeps the earlier behavior (its capture
  channels, or what the app last set).
- What a move changes. The app sends every light. The gateway compares the
  positions with those that app last read or sent (per application key; without
  one, with those it shows now). For a light whose positions moved, it moves the
  light's current row by the shift of the positions' middle, on the
  five-centimeter grid. An echo changes nothing, also of a light Light Studio
  moved after the app read the area. The monitor strip follows the screen, so a move
  of it in the app does not change the layout. A rotation in the app is not
  carried over.
- Failure. A move is all or nothing: when the placement file cannot be saved,
  the rooms it already changed go back and the app gets 503.
- Writes. Light Studio and the gateway are separate processes on the same state
  folder. A layout edit by either holds the rooms edit lock (a thread lock and an
  advisory file lock), so a Light Studio save checks its revision and writes
  without a gateway edit in between, and the other way round. A page loaded before
  a Hue app move gets the existing "layout changed" answer on its next save.
- Stream. The stream channels and their positions stay fixed; Sync follows the
  layout through the existing projection, as for an edit in Light Studio.

## Left to the builder

Names, module boundaries and tests. Placement errors keep the answers of
`hue_placement`: 400 for a placement the app would not send, 503 when it cannot
be saved.
