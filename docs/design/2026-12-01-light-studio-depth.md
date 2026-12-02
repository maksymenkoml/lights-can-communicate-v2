# Light Studio in depth: a 3D room, depth in Sync and the Hue app

Owner decisions, 2026-12-01. Experiment that may become the production view.

## Intent

Light Studio draws each room as one flat front wall: a light has a left-right place
and a height, nothing else. The Hue app places lights in a 3D room, and since the
two-way placement sync (`2026-12-01-hue-placement-sync.md`) the two must agree, but
depth only lives in the Hue app. The owner wants the room drawn in 3D, with real
depth: a light can stand anywhere on the floor, the depth changes what Sync shows,
and the Hue app and Light Studio show the same place in all three axes.

## Goals

- Light Studio's room is a 3D scene; every light and piece of furniture has a depth.
- Depth is stored in the layout, edited by drag, and exchanged with the Hue app both
  ways.
- Depth changes Sync: the colour a light takes comes from where the light is seen
  from the owner's seat, and farther lights take a calmer, wider average.
- Fewer options: one scene, no modes or theme toggles.

## Non-goals

- Turning the camera around the room (variant "Orbit" was not chosen).
- Walls other than the front wall carrying anything (side walls are drawn faint).
- Collision between objects; a light may stand under or behind the desk.
- Changing Sync capture (the screen perimeter channels stay as they are).

## Anti-goals

- A light at the front wall (depth 0) must sync exactly as today (same samples,
  same gains).
- No Night/Day mode, no view switch, no settings for the projection.
- Labels that need explaining ("x 205 cm"): every number is a tape measure from the
  screen centre, the front wall or the floor.

## Approaches considered

View (prototypes compared by the owner):
1. Hue corner: true isometric corner like the Hue app.
2. Front three-quarter (chosen): the monitor wall faces the viewer as today and
   stays the canvas for light pools; the floor runs toward the viewer below it.
3. Orbit: isometric with the camera turning in 90-degree steps.

Hidden lights (behind the desk or monitor):
1. X-ray (chosen): the hidden part of a light is drawn again over the furniture as a
   see-through outline in its colour; it can be grabbed and dragged.
2. See-through furniture over the light. 3. Name pins above hidden lights.

Labels: 1. Dimension lines (chosen), numbers only. 2. Plain words. 3. Rulers.

How depth affects Sync:
- A. Angle from the seat (chosen): a light takes the screen colour in the direction
  it is seen from the owner's eye.
- B. Brightness only: closer lights dim. Not chosen.
- C. Smoothing (chosen together with A): the farther a light is from the wall, the
  wider the stretch of screen edge it averages.

## Design

### Room and coordinates

- Axes in centimeters: `x` along the front wall (as today, -200..400), `height`
  above the floor (as today, 0..300), new `depth` from the front wall into the room,
  0..300. 5 cm grid on every axis.
- Every light row's `positionCm` gains `depth`. Every furniture piece gains `depth`
  (distance of its back edge from the wall) and `deep` (its front-to-back size,
  desk default 70, cabinet default 40). The screen gains `depth` (default 15 on a
  desk). The Sync Box stays fixed on its desk as today, drawn at the desk's middle
  depth; it stores no depth (builder's call, kept simple).
- New object: the seat (the owner's eye). `seat: {x, depth, height}`, default
  `x` = screen centre, `depth` 130, `height` 115 (seated eye height). One seat per
  room. Owner decision 2026-12-01: Light Studio does not draw the seat (no chair, no
  floor ring, no eye) and has no way to select or move it. It stays in the layout and
  Sync projects from it, and it follows the screen: when the display, or the desk
  carrying it, moves in `x` or depth, the seat moves by the same amount. A room
  without a screen has no seat.
- Layout version 9. Older files load with defaults: a light standing on a piece
  stands 20 cm in front of the piece's back edge, clamped to the piece (Play on a
  desk: 20); a floor or table light 30; the monitor strip follows the screen.
  Writes use version 9. Owner decision: these realistic defaults, accepting a
  slight Sync change of a migrated room (corners shift outward a little, colours a
  little smoother); the owner then adjusts lights live.
- Things standing on a piece (table lights, the screen, Plays on a desk) move with
  the piece in depth as they do in `x` today; "on a piece" includes the piece's
  depth footprint. A dragged light keeps its height and re-seats on a surface by
  the same rule as today (builder's call).

### The view

- Front three-quarter perspective, as in the chosen prototype: one-point view from a
  raised eye; the front wall a near-flat rectangle; the floor a trapezoid toward the
  viewer with a 50 cm grid; faint side walls.
- One dimmed "dusk" scene (walls about #a9b7c4–#b4c0cb, darker floor, ink #0e2235,
  accent #064a52, muted #2c3f53, labels at 4.5:1 or better). Light from lights sits
  in a back layer on the wall and floor; a light farther from the wall makes a
  larger, softer pool.
- Selecting a light dims other objects to about 22% (as today). Hover shows the
  name where the chip appears (as today).
- Hidden lights: X-ray, computed from the drawn geometry (painter's order and
  screen-space polygons), not hard-coded.
- Navigation: drag on empty space pans; wheel or pinch zooms around the pointer;
  buttons bottom-right Zoom in / Zoom out / Show the whole room; keys + / − / 0;
  double-click on empty space toggles whole room and desk. Zoom 1x (whole room) to
  4x; the page opens zoomed on the desk. Labels keep their screen size.
- Everything else of Light Studio stays and works in the new view: chips, the lamp
  card, the Objects panel, rooms, Sync status and the Sync view (rays from the
  screen to each zone), calibration, Blink, power marks, the Sync fade zone.

### Editing

- Drag a light: it moves on the floor plane (`x`, `depth`) and keeps its height.
- Height: a vertical handle on the selected light (5 cm steps).
- Dimension lines, numbers only:
  - left-right: from the dashed axis through the screen centre to the light, along
    the floor at the light's depth;
  - depth: from the wall base to the light's place on the floor, as an offset dimension
    beside the light with extension lines, never over the light, its base, the
    handle or the selection box;
  - height: only when the light's base is above the floor.
- The display moves like a light: drag moves it in `x` and depth on the floor plane
  through its middle and keeps its height (5 cm grid). On a desk its depth stays within
  the desk's footprint (the desk's depth to its depth plus `deep`) and it keeps riding
  the desk; without a desk it ranges over the room depth (0..300). Its depth shows as
  a numbers-only tape measure like a light's (typed edits work) beside its own height
  and left-right numbers. A height handle at its bottom-left corner (mirroring the
  diagonal handle at the bottom-right) and Up/Down raise or lower it on 5 cm steps; the
  height is the gap above the desk, never below the tabletop, at most 300 cm, and the
  seat keeps its height. Owner decision 2026-12-01.
- The monitor strip follows the screen; selecting it shows "Follows the monitor".
- Furniture: drag moves `x`/`depth`; width, height and `deep` have handles. The tapes
  of a piece are anchored at its front: the height tape stands left of the front-left
  corner, from the floor point at the front edge to the top there (dotted connectors
  to both); the width tape runs just in front of the front edge; their handles sit on
  the tape ends. A piece away from the wall also shows its depth from the wall to its
  back edge (typed edits work), and a nightstand its left-right tape on the floor at
  its front edge, like a light's.
- Floor marks: only the selected light shows its dashed ring on the floor and, when
  raised, its line down to it (both stay while it is dragged). Unselected lights draw
  neither. Owner decision 2026-12-01.
- Every tape measure of a light is anchored at its floor point, the foot of its drop
  line: left-right runs on the floor at the light's depth from the screen axis there
  (a short dashed axis segment carries the axis from the wall base to that depth) to
  the floor point; depth from the wall base to it; height up from it.
- The seat is not an object of the editor (see Model): nothing to select, drag or
  measure; it follows the screen.

### Sync

For every zone point of a light (as today, `light_geometry` gives one point per zone,
now with the light's depth). The monitor strip is exempt: its anchors are on the
screen and keep today's samples (builder's call). A segmented floor light keeps
today's per-segment fade integration at its own `x`; only each segment's lit
centroid is projected and smoothed (builder's call; the studio's JavaScript copy
follows the same rule).

1. Seen from the seat (A). Let E be the seat eye and P the zone point. Project P
   from E onto the front wall plane (depth 0). A point at depth 0 projects onto
   itself. When P is at or past the seat's depth (beside or behind the owner), use
   only the left-right and up-down direction from E to P: the point goes to that
   side's screen edge or corner, so a light behind-left of the seat takes the left
   edge (builder's call).
2. Wall to screen as today: the projected point goes through today's
   `screen_point` mapping (clamp to the screen, nearest edge). The vertical fade of
   the Sync fade zone stays at the light's own place (`x`, `height`): projecting it
   would dim Plays on the desk, because a desk light below eye height projects
   below the desk top.
3. Smoothing (C). The sample is the average of the screen perimeter over a window
   centred on that point. The window is zero at depth 0 and grows linearly with the
   zone point's depth, to one quarter of the perimeter at 300 cm. Rays in Light
   Studio's Sync view show the window as a band on the screen edge.

Wall equivalence: a light at depth 0 gets exactly today's samples and gains. This is
a test, not a hope.

Capture, stream channels and the Hue Entertainment output stay as they are; only
the per-zone samples and the averaging change.

### Hue app placement

The frame of `hue_placement.py` gains depth: Hue `y = 1 - depth / 150` (depth 0
is the front wall, y 1; 300 cm is y -1). The app's `y` is no longer kept from the
last app write: what the app shows comes from the layout depth, and a move in the
app that changes `y` moves the light's depth (5 cm grid), like `x` and `z` today.
The `y` default 0.8 becomes depth 30.

## Constraints

- Python standard library only; Light Studio stays plain JavaScript without
  libraries (inline SVG, as today).
- Offline tests for the projection, the version 9 migration and the Hue frame.
- Live test on the NAS before any commit or PR (owner rule for UI and runtime work).
- UI strings in English; the owner talks in Ukrainian.

## Delivery

Builds on the two-way placement sync branch (`feat/hue-placement-sync`), after its
live test: a new branch stacked on it, since depth changes the same Hue frame.
Furniture `depth` is the back edge and `deep` the front-to-back size; the
prototype's absolute front edge is not the stored model.

## Left to the builder

Module boundaries, names, the exact perspective numbers, drawing order and
occlusion code, how the Sync view band is drawn, the projection's numeric edge cases
(a zone exactly at the seat's depth), and the test layout. Tuning of the smoothing
growth after the owner's live test is expected.
