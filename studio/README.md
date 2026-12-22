# Light Studio

Light Studio is the page where the owner places, names and sets up the lamps. It draws the
room with its furniture, display and lamps at their real sizes. Edits save automatically to
the layout that Sync and scenes use.

Light Studio runs inside the core container (see `core/README.md`). It is published on
`setup.port` (default 19881) of the NAS: open `http://<NAS address>:19881`.
For development only, `python3 -B studio/server.py` from the repository root
serves the same pages on loopback.

The server accepts only `Host`/`Origin` values that are loopback or listed in
`container.studio_hosts` of `core.json`, and serves an
explicit asset list (`/`, `/app.js`, `/style.css` and the self-hosted
Commissioner font, SIL OFL 1.1, see `static/fonts/OFL.txt`). Project and state
files and credentials are never served. The page makes no external requests.
A request the browser marks `Sec-Fetch-Site: cross-site` gets 403, the page itself
included. Browsers send that header only to HTTPS and loopback addresses, so over
plain HTTP on the LAN another site can still open the page. Opening it therefore
changes nothing: a room's unconnected lamps are connected only after the owner first
uses a control or an object in the page; Escape or a press on empty space does not
count. No other site can show the page in a frame
(`frame-ancestors 'none'`).

## The room

- "Light Studio ✓" in the top-left corner; the check mark means the layout is
  saved. Under the name, "by Mykola Maksymenko" links to the author's GitHub
  profile. The room button ("Office ⌄") is in the top-right corner and opens the
  room cards (see Rooms). Bottom panels: Objects (left), the Sync bar (centre;
  see Sync Box), undo/redo (right). The room is one dimmed dusk scene.
- Select an object to edit it in place: name chip above, height beside it (on
  the side toward the screen axis for a light or the seat, on the left for a
  piece of furniture), offset from the screen centre at the floor and resize
  knobs on its edges.
  Click a dimension to type an exact value. Positions snap to 5 cm. Every edit, including undo, saves after
  300 ms; there is no Save button.
- The page shows and edits the settings of the current Sync state: the Sync view
  while the Sync Box syncs, the view without Sync otherwise. Start Sync and Stop
  Sync switch the view at once (a refused Start switches back). In the Sync view a selected lamp shows a ray from each lit zone to its
  sample point on the screen, a selected monitor shows the rays of every lit
  lamp, and the falloff zone below the desk has six corner knobs, Auto and reset.
- A lamp's chip is one button ("Govee Left ⌄"); it, or a double click on the
  lamp, opens the lamp card beside the lamp, on the side of the nearer screen
  edge. The card shows the lamp, its Sync blocker with a hint, the Power switch, "During Sync:
  Sync / Own light / Off", Blink, "Calibrate ›" with the brightness correction
  of the current view, Rotate 90° for a Play bar, "Type ›" (see Lamp types), and Remove. Removal always asks inline; removed lamps
  return through "Found".
- The view is not stored: neither in the layout nor in the browser.

## First setup

A fresh install (no saved layout and no connected lamp) opens one window over the room.
It asks **What do you have?** (Philips Hue lamps, Hue Sync Box, Govee lamps and, with
Govee lamps, Apple Home) and then connects that, one step at a time: Hue bridge, Lamps,
Hue app (for an owner of Hue lamps or a Sync Box), Sync Box, Apple Home. Every step
happens in the window; the rest of the page waits. The lamps are listed by maker, so a
missing one shows why (no Hue bridge, or no LAN Control). An added lamp gets a free place
along the wall and is connected at once, like a lamp placed in the room (see Connected
lamps). A step moves on by itself from the real state; **Skip** leaves it and
the back arrow returns to it. Apple Home is not a step without HomeKit power.
`setup.json` in the state folder keeps the answers, the skipped steps and whether the
owner closed the window (`bridge/first_run.py`).

- `GET /api/setup`: `{"open": false}`, or `open`, `have` (`govee`, `hue`, `box`,
  `home`; `null` before the owner answers), `skipped` (`hue`, `lamps`, `home`, `app`,
  `box`) and whether a Hue app (`app`) and a Sync Box (`box`) are paired with the virtual
  bridge. Both are `null` while the bridge does not answer.
  The client names stay on the server.
- `POST /api/setup`: `{"have": [...]}`, `{"skipped": [...]}` or `{"closed": true}`.

## Depth

- The room is a 3D view from the front: the monitor wall faces you, the floor
  runs toward you with a grid, and the side walls are faint. Every light and
  piece of furniture has a depth, 0 to 300 cm from the front wall.
- Drag a light or a piece on the floor to move it left-right and in depth; a
  light keeps its height. A handle on a selected light sets its height. Shift +
  Up or Down moves the selected object in depth (Down away from the wall); the
  arrows alone move it left-right and up or down. Dimension lines show the
  distances as numbers: left-right from the screen centre, depth from the wall,
  and height when the light is above the floor. The monitor strip follows the
  screen ("Follows the monitor").
- The seat is the chair at the owner's eye. Drag it on the floor; its handle sets
  the eye height. A room has a seat only with a screen. Sync reads each light as
  seen from the seat, and a light farther from the wall takes a smoother average
  of the screen edge (see `core/README.md`, "Screen object and per-light
  projection").
- A light hidden by the desk, cabinet or monitor shows again as a see-through
  outline in its colour (X-ray); it can be selected and dragged.
- Drag on empty space to pan. The wheel or a pinch zooms around the pointer, from
  the whole room to 4x; the page opens on the desk. The buttons at the bottom
  right are Zoom in, Zoom out and Show the whole room, with the keys +, - and 0.
  A double click on empty space switches between the whole room and the desk.
- In the Sync view a ray from each lit zone ends at its sample point on the
  screen; for a light away from the wall a band on the screen edge shows the
  stretch that is averaged.

## Rooms

- The room button opens the room cards. Each card draws its room
  small (desk, screen and a dot per lamp) with its name and lamp count; the room
  with the Sync Box shows the box, and so does the room button while there is more
  than one room. Click a card to edit that room. Hover a card for Rename and
  Delete (Delete asks inline); drag a card to change the order; the last card
  adds a room. A refusal, such as "Move its lamps to another room first", is said
  on its card.
- The page edits one room at a time. Each room has its own layout, browser
  draft and undo history, and this browser remembers the room it edits
  (`light-studio-room-v1`).
- The Sync view and the Sync bar appear only in the room with the Sync Box. In
  another room the page shows the view without Sync and the lamp card has no
  "During Sync" choice.
- Found lists the discovered lamps that no other room holds. Placing a lamp that
  belongs to the first room in another room moves it there first, then
  connects it in the room it is in.
- "Move to room ›" on a lamp card moves a lamp to another room with its
  corrections. The page saves its edits first and reads the room again
  afterwards, so undo does not bring the lamp back.

## Layout API

`GET /api/layout?room=<id>` returns `{layout, revision}` of a room (the first
room without `room`). `POST /api/layout` takes the
whole layout with `If-Match: "<revision>"` (`""` when nothing is saved yet). A
missing header returns 428 and a stale revision returns 409; the client then
refetches and merges its changes field by field. Writes must use the current
layout version (10); older versions are refused. The browser keeps a
draft per room (`light-studio-grid-v3` for the first room and
`light-studio-grid-v3:<room>` for the others, each with `-base` and `-pending`): offline edits are retried
every 3 s, and the first load imports a browser draft when the server has none.

Layout version 5 stores centimetres. World x has the desk centre at 100 cm. A
floor-mount lamp's `height` is its bottom + 60 cm, a table lamp's the top it
stands on; other lamps and the monitor strip store their centre. `scale` is the brightness correction (0-100) and
`syncZone` the optional custom falloff zone (missing or null is Auto).
Every row is optional: a room holds any set of up to twelve lamps, or none. The
six migrated lamps are drawn from a fixed table (they store no shape or model),
and one without a row appears in Found under its registry id, ready to place. The
screen position is its own object; the monitor strip row follows it, and without
that row the monitor alone moves the screen. A layout before version 7 needs its
monitor row, which carried the screen. A new room starts empty.
`enabled: false` removes one of the six role lamps from the layout and from
Sync; removing a found or drawn lamp deletes its row. The optional
`syncRole: "own"` keeps a lamp in the room but outside the Sync composition, so
it keeps its own light; `"off"` (role lamps only) also leaves the composition and
switches the lamp off while Sync runs, restoring it afterwards (see
`core/README.md`, "Lamp controls"); `"sync"` is the default and is not stored.
Outside Sync, own-light and off lamps still get scenes. A row of an enrolled lamp
carries no lamp name for the six role lamps: since version 10 their names live in
the core name store (see "Lamp names"). A discovered lamp's row keeps its canonical
`name` (the fallback while the store has none) and a drawn lamp's row its own name
(1-35 characters). Version 5 adds
the second, without-Sync (scene) configuration: row `sceneScale` (0-100; a row
without it gets a copy of `scale` once, after which the two change
independently), top-level `sceneZone` (same format as `syncZone`, missing or null is
Auto) and the booleans `syncFalloff` (default true) and `sceneFalloff` (default
false). The defaults are not stored. A fade that is off gives every gain 1 and
samples Govee segments at their centres. Scene output includes every present
lamp, own-light ones too. A write that omits `sceneZone` keeps the saved one,
like `syncZone`; omitted fade switches mean their defaults. Version 6 adds an
optional `calibration` on the two Govee rows: `{"warmth": -100..100, "tint":
-100..100, "lowLight": 0..100}` (integers; missing controls are 0, an all-zero
calibration is not stored). Versions 3-5 load as version 6, so their revision
changes and pages opened before the upgrade must refetch. Version 8
stores the desk as a piece in `furniture` and the display standing on it or
hanging (see `core/README.md`, "Room furniture"). Version 9 adds depth:
`positionCm.depth` on lights and the screen, `depth` and `deep` on pieces and the
`seat`. Version 10 (current) removes the name of the six role rows: the first read
of an older file hands those names to the name store once, and a layout save writes
version 10 without them. Older files load as version 10 with default depths, and
writes must use it. Writes accept geometry and corrections only: no power,
physical identifiers or commands (power has its own route, see "Power").

## Lamp names

Every lamp has one name, kept in the core name store (`lamp-names.json` in the state
folder, `bridge/lamp_names.py`) and shared with Apple Home, the virtual Hue bridge
and the physical Hue bridge: a name set in any of them shows in the others, and in
Light Studio. A lamp shows its store name when it has one, else its own name (the
built-in name of a role lamp, or the row's canonical name of a discovered lamp). The
name field of the lamp card is editable for every lamp the core drives (up to 32
characters for a Hue lamp, up to 64 for a Govee lamp) and for a drawn lamp (up to 35,
saved in the layout with undo). Renaming an enrolled lamp is not an undo step and does
not change the layout; a refusal puts the previous name back in the field and says
"Name not accepted", "Name is too long" or "Name not saved". The page reads the names
when it loads and with each layout poll (every 3 s while idle: no open card, drag or
typing), so a rename made in Apple Home appears on the stage and in the list. At
start the server reads the store once before it serves: that first read takes the
role names of an older layout, which the first layout save would erase.

| Route | Body | Answer |
| --- | --- | --- |
| `GET /api/names` | | `{"names": {"<light id>": "<name>"}}` for every named lamp; 503 `{"error": "names unavailable"}` when the store cannot be read |
| `POST /api/names` | `{"light": "<enrolled light id>", "name": "<name>"}`, with `client` and `seq` to number a page's renames | `{"names": ...}`; an older `seq` of the same `client` changes nothing; 400 for an invalid body or a name that is empty, has control characters or is past the lamp's limit (32 Hue, 64 Govee, counted after stripping); 404 for a light the registry does not list (a drawn `virtual-*` lamp is a layout edit); 503 `{"error": "names unavailable"}` when the registry or the store cannot be read or written |

`POST` has the local-origin protections of layout writes (403 for a foreign origin,
415 without `application/json`, 413 past 1 KiB). The change is stored with source
`studio`; the gateway and the adapter read the file and carry the name to the Hue
bridge, the virtual bridge and HomeKit.

## Calibrate

"Calibrate ›" slides the lamp card to its Calibrate page. Brightness is the
correction (0-100 %) of the configuration the page shows ("with Sync" while Sync
runs, else "without Sync"); a Govee lamp also has Warmth, Tint and Low light. Reset sets
colour to zero and brightness to 100 % (unsaved); Save stores the values in the
layout; back, Cancel and Esc discard them.

- **With the test** (a connected lamp while Sync is not running): the page adds
  "Compare with" (other connected lamps, default the nearest lit Hue Play, off lamps
  disabled) and Test light Bright/Dim. `POST /api/calibration` with `{"lamp",
  "reference", "level", "view", "correction"}` plus `"calibration"` for a Govee
  lamp asks the adapter to show the test white on the lamp (candidate values)
  and on the reference (its saved correction) and to darken the others; a
  change is sent at once and the request is renewed every 2 s. Leaving the page
  or closing Light Studio sends `POST /api/calibration/end`; the adapter also
  ends a session that is not renewed within 5 s. The scene dims everything but
  the two lamps and labels the reference "Compared with". When Sync starts,
  the page closes with "Calibration stopped: Sync started". Power never
  changes.
- **During Sync**: no test; the brightness slider changes the running Sync at
  once (each change is saved) and leaving without Save restores it. Colour
  shows "Turn Sync off to calibrate color".
- **A lamp the adapter does not drive** (found or not connected): brightness
  only, saved on Save.

See `docs/design/2026-11-19-light-studio-lamp-card.md`.

## Blink

`POST /api/identify` with `{"lamp": "<registry light id>"}` (for example
`"govee-left"` or `"device-<32 hex>"`) asks the adapter to blink that lamp so the
owner can find it. It has the same local-origin protections as layout writes
(Host, Origin, `Sec-Fetch-Site`, `application/json`). An id that is not a registry
light id returns 404, a malformed body 400; the adapter refuses a light it does
not drive. The answer is 200 `{"accepted": true}`,
409 `{"accepted": false, "reason"}` when the adapter refuses (`lamp off`,
`writer closed`, `sync active`, `busy`, `unavailable`, `brightness unknown`, or
`paused` during the owner's live-output hold) and 503 when the adapter is not
reachable or the blink was not delivered. Only an owner click triggers it.

## Power

The owner switches a lamp on or off in Light Studio as from Apple Home or the Hue
app. The lamp card has a Power switch. A lamp that is off always shows the grey
power mark at its corner, with or without Sync; clicking the mark switches the
lamp on. While a switch runs the mark is dimmed; the requested state shows until
the lamp reports it (at most 8 s), and a refusal shows a toast and keeps the
state. Power is not part of the layout: no draft, no undo.

`POST /api/power` with `{"lamp": "<registry light id>", "on": true|false}` has the
local-origin protections of layout writes. The Studio server reads the adapter's
status and uses the lamp's owner power path:

- A Govee lamp listed by the power authority goes to `/power-request`, the Hue app
  path: under the HomeKit authority it sets the same intent as a HomeKit write
  (Apple Home follows within a second); under the remote owner it needs a live
  grant.
- A native Hue lamp with a bridge proxy goes to `/native-power`, the confirmed
  write to the owner's bridge, which Apple Home and the Hue app read.

Both mark an owner power change, so Sync keeps an owner Off and lets an owner On
back in (see `core/README.md`, "Off during Sync"). A native Hue lamp in a running
Sync is held on by the Entertainment stream, and the adapter stops Sync when such a
lamp reports Off; while Sync runs Light Studio therefore does not switch it off
(`power: false`, `power_reason: "sync"`, a write answers 409 `"sync active"`), and
its card points to "During Sync: Off". `GET /api/live` gives each lamp
`power: true` when it is online and has such a path. The answer is 200
`{"accepted": true}`; 409 `{"accepted": false, "reason": "unavailable"}` for a lamp
without a path (offline, a Govee lamp without a power authority) or `"paused"`
during the live-output hold; 404 for a light the adapter does not list; 400 for a
malformed body; 503 when the adapter is unreachable or does not confirm.

## Connected lamps

A lamp in a room is a connected lamp: the core drives it, and Light Studio shows its
live light and Sync problems. A connected lamp can blink and be calibrated; a
connected Govee lamp also takes Warmth, Tint and Low light, stored in its layout row.
`/api/live` lists the connected lights in `lights` (`id`, `provider`, `model`,
`zones`, `migrated`) and reports `lamps` for each of them. A drawn row whose id is
not in that list shows "Not connected".

- **Place** a found lamp: it is connected at once. There is no prompt. A lamp the
  core does not drive and no other room draws joins this room with its
  enrollment, without a room move, so placing works while Sync is on.
- **Remove** a lamp: it is disconnected first. It stays drawn, "Disconnecting…",
  and stays saved in its room while the change runs, so a reload before a refusal
  keeps it. When the adapter takes the removal, the server takes the row out of the
  saved layout (see Light change API); the page treats that layout write as its own
  change, so no later save brings the row back placed. Undo of the removal brings
  the lamp back; Undo of an edit made while it disconnected does not. A migrated
  lamp keeps its row, excluded (the server saves it so), and Apple Home shows it as
  not responding. While the lamps are in Apple Home, a Govee lamp leaves it with its
  rooms and scenes. The confirmation says so.
- **Return** a removed lamp: it is connected again. **Move** a lamp to another
  room: it stays connected.
- **Undo** a placement: the lamp is disconnected. Undo a removal: it is connected
  again. Redo works the same way. A lamp that undo or redo disconnects stays drawn
  and saved in its room until the answer, as with Remove.
- **Open** Light Studio or enter a room: a row that is in the room but not
  connected (left by an earlier version) is connected at the first use of a
  control or an object in the page, when the core lists its lights and discovery
  offers the lamp (a lamp not found yet is looked for again for about a minute). Every other connect is the owner's edit
  in the room (a placement, a return, an undo or redo) and is sent with
  `"placed": true`. If the adapter does not answer, the row
  stays "Not connected" and is tried again the next time.

While a lamp changes, it shows "Pausing Sync…" (while the server stops Sync),
then "Connecting…" or "Disconnecting…" until `/api/live` lists it (or no longer
lists it), then "Added <name>" or "Removed <name>".

When a change fails, the toast says why: "<name> could not be added · <reason>"
or "<name> could not be removed · <reason>".

- A lamp that cannot be connected leaves the room again, with no undo step. It also
  leaves the undo steps of edits made while it was connecting, so Undo does not
  bring it back and connect it again.
- A lamp that cannot be disconnected stays in the room.
- After undo or redo, a failed change is taken back the same way, with no new
  history step. A lamp that could not be connected also leaves the undo steps of
  edits made while it was connecting and the redo steps that follow on from it, up
  to the first one without it (a later placement of the lamp stays redoable). The
  steps keep their other edits.
- At open, only a definite refusal takes the row out of the room (and out of the
  room's undo and redo steps). A `restarting`
  or `sync_active` answer, a full queue (503 "light change queue full"), or no
  answer keeps the row for the next try. Elsewhere a full queue is a refusal:
  "too many light changes at once; try again in a moment".
- A change that the adapter took but that the core does not list within 90 s says
  "Connecting <name> did not finish" (the lamp stays in the room) or
  "Disconnecting <name> did not finish" (the row goes: the server already took it
  out of the saved layout). A request that times out while its change runs (the
  server's 503 "light change timed out", or no answer within 160 s) is not treated
  as a refusal: the core may still finish it. A placement then keeps its row. A
  removal keeps its row too, without an undo step, unless the core lets the lamp go:
  the server may still refuse it, and takes the row out of the saved layout itself
  when it accepts it. A change the server never sent (503 "light change not
  sent") is a refusal: a placed lamp leaves the room, a removed one stays.

The page sends one change at a time, the next one as soon as the last is answered.
While a change runs, room switches, undo and redo wait: "Finishing <name>… switch
rooms after it" (or "undo after it", "redo after it"); removing the changing lamp
itself says "Finishing <name>… remove after it". A room switch checks again after
the last save, since a change may start meanwhile. A change answered after its room
was left does nothing to the room on the page. A change that finishes during a
drag also holds when the drag is cancelled. Before the core's lights are
known, removing a device row still disconnects it, and `not_enrolled` then counts as
done.

While a change holds Sync stopped, the Sync bar's Start is disabled and reads
"Sync starts after the change". When Sync stopped for a change does not start
again, the page says once:
"Sync did not start again · start it in Sync Box". The note clears once Sync runs
again (started in Light Studio, or seen syncing on the box). A Stop that meets the
worker's own Sync command (503 "sync command busy") says "Sync Box is busy · try
again"; Stop stays available.

### Light change API

`POST /api/lights/enroll` takes `{"id": "device-<32 hex>", "room"}`. A disconnected
migrated lamp connects through the found device that discovery names after its row
(`layout_id`), and the core gives it its migrated id back. `POST /api/lights/remove`
takes the row id. Both have the local-origin protections of layout writes.

One worker thread runs every change, one at a time. A request answers only after
its change ran, and waits meanwhile for the core to be ready. When the Sync Box says
it is syncing, the worker stops it first and starts it again after the core lists
every change. Changes made close together share one pause, so the owner need not
stop Sync by hand. A change is never sent while Sync still runs: when Sync does not
stop in time, the change is refused with `sync_active`. Sync is started again only
when the box took the stop and the owner did not stop Sync during the pause. Sync
output that still holds the lamps without the box (the adapter releasing them) is
waited out; the worker never starts Sync for it.

At most 16 changes wait behind the running one; one more answers 503
`{"error": "light change queue full"}` at once and changes nothing. Each change has
a deadline from the moment its request arrived (the time one change may take,
about 150 s).

While the worker holds Sync stopped, `POST /api/sync-box/sync` with
`{"active": true}` answers 409 `{"accepted": false, "reason": "light_change"}`;
`{"active": false}` is taken, and Sync then stays stopped after the change. The
server cancels the planned restart both before and after it passes the owner's Stop
to the box, so a Stop that races the worker's own stop also keeps Sync stopped. The
worker's decision to restart Sync and its Start go to the box as one step with the
owner's Stop: a Stop either cancels a restart not yet sent, or is sent after a Start
already on its way, so the box ends stopped; the planned restart is cancelled
before a worker waiting to restart can decide. Owner Stops that arrive while one waits
to be sent share it, and get its answer. Up to 4 requests wait, each for at most
30 s; any other Stop answers 503 `{"error": "sync command busy"}` at once, and so
does one whose wait ran out (its Stop was not sent; it may be sent again). The
planned restart is cancelled even then.

- 200 `{"accepted": true, "restarting": true}`; an enrollment adds the registry `"id"`.
- 409 `{"accepted": false, "reason"}`: `sync_active` (Sync could not be stopped),
  `restarting`, `enrolled`, `not_enrolled`, `unavailable`, `area_full` (the Hue
  entertainment area is full) or `channels_shared` (Hue gives the lamp the same
  channels as another lamp). The server already waits for a restarting core, so
  the page treats `restarting` as a refusal; `enrolled` for a connect and
  `not_enrolled` for a disconnect count as done.
- 400 for a malformed body; 503 when the adapter is not reachable, and 503
  `{"error": "light change queue full"}` when the queue is full. When a change's
  deadline passes, 503 `{"error": "light change not sent"}` for a change still
  queued (it is dropped and never runs), or `{"error": "light change timed out"}`
  for a change that is running (it may still finish).

An enrollment records its room only when the worker takes it, after the change
before it ended, so a removal of the same light that ends first cannot clear the
new room. An enrollment refused for its room answers 409 with the room reason
(`unknown_room`, for example) and is not sent. The room records follow each change
when it ends, with its real final answer, also when its request already timed out.
A refused enrollment takes back the room it recorded; one refused at once or never
sent recorded none. An accepted removal (200, or `not_enrolled`) takes the light's
row out of its room's saved layout under the layout edit lock, as a layout save
does: an open page sees a newer revision. A plain device row is deleted, and the
light's room record goes with it, so every room offers it again under Found lamps.
A migrated lamp's role row stays with `"enabled": false` and keeps its room record,
so its place and the option to return it survive a reload and the room still
saves. A refused removal leaves the saved layout as it was.

`POST /api/lights/enroll` may carry `"placed": true` (a boolean; anything else is
400): the owner just put the lamp in this room (a placement, a return to its place,
an Undo of a removal or a Redo of a placement). The page saves the new row while the
change runs and may close before the answer, so a refused placed enrollment takes
its rows out of the saved layout the same way, whether its request answered in time
or timed out: the lamp's own row is deleted, and the role row of a migrated lamp
that discovery names stays with `"enabled": false`. A lamp that the core lists as
connected at that moment (another page connected it), or whose state the adapter
cannot tell, keeps its rows. Without `placed` the enrollment retries a lamp already
placed (when its room opens), and its row stays after a refusal. A change that never
started (queue full, not sent) only answers: it changes no room record or row.

A 409 `enrolled` is not a refusal: the lamp is connected and its rows stay. When
the owner placed it (`placed`) in another room than its own, that is a room move:
the server moves it as `POST /api/rooms/move` does (its row and corrections go
along, and a Hue light's area follows). A move those rules refuse answers the
enrollment with their refusal instead (409 `{"accepted": false, "reason"}`, for
example `layout_full`, or 503), and the lamp stays in its room. A row of the lamp
that the page saved in the new room while the change ran (the room had none when
it started) is taken out again, so the new room still saves. Without `placed`, the
room recorded for the change goes back when it is new to the lamp and no saved row
needs it.

`/api/live` carries `light_changes`: `{"sync_paused", "sync_resume_failed"}` in
every answer, the unavailable one included. `sync_paused` is true while the worker
holds Sync stopped; `sync_resume_failed` stays true after a failed resume until
Sync runs again.

## Objects panel

The Objects button opens one panel for everything in the room: Lamps, Furniture,
Found lamps and the Sync Box. Apple Home and the physical Hue bridge are not here: they
are connections of our bridge and live in the Bridge card (see Bridge pairing). Pointing at a row marks its object in
the room (a lamp's outline; a frame round the desk, a nightstand, the display or
the Sync Box), and clicking the row selects it. Furniture lists the desk, the
nightstands (cabinets) and the display with their sizes. The trash on a row, or
Delete on a selected piece, asks in place and removes it; ⌘Z brings it back. Without the desk the
display hangs where it was and the Sync Box lies on the floor under it. Without the
display every strip, the Monitor Strip too, is drawn as a bar at its own place, the
room has no samples and no automatic fade zone, and the Sync Box is not offered.
The Sync Box is listed only in its own room, where the trash on its row (or Delete
on the selected box) removes it from the room after a confirmation; a box in no
room is offered to every room with a display ("Add here"). Another room never
lists it: moving it means removing it there and adding it here.

The display of the Sync Box room cannot be removed ("The Sync Box needs a display
in its room"). "+ Desk" and "+ Display" add a missing one: the desk at the room
axis, the display on the desk or hanging at 110 cm. A new room is empty.

Three tiles under Furniture add a desk, a nightstand or a display; the desk and
display tiles are dimmed while the room has one. Like a lamp, a selected desk,
display or nightstand has a chip whose card shows its name and size and offers
Remove from layout.

"+ Nightstand" adds a 45 × 55 cm cabinet on the first free stretch of floor, right
of the desk or at the room axis. A selected
nightstand has the desk's handles: width knobs on both sides (20–300 cm, kept
centred), a height knob (20–150 cm) and typed dimension labels, and it is dragged
or moved with the arrow keys along the floor. A table lamp placed or moved snaps
to the top under its foot nearest to its height (a nightstand, the desk or the
floor); a saved lamp keeps its height. A lamp standing on a nightstand or the desk
follows that top's height, moves with the nightstand, and drops to the nearest top
under it when the piece is narrowed away or removed. A new nightstand needs free
floor ("No free floor for a nightstand"); a room holds up to 12 desks and cabinets. A display standing
on a cabinet is not drawn yet: such a room opens read-only.

## Found lamps

The Objects panel polls `/api/discovery` every 3 s only while it is open. Found
lamps that are online and not blocked can be placed with "+" and a click in the
room. A lamp whose type is unknown first asks "What kind of lamp is this?" with
one row per type. They become `device-*` rows with their canonical name, model
and zones, which the server verifies before saving, and the chosen type as
`shape`. Placing a lamp connects it (see Connected lamps); discovery alone never
connects a lamp. Unavailable lamps are greyed with their reason
(Offline, White only, Address is ambiguous); plugs are not listed, and Found shows only
when it lists a lamp or the search fails.

## Lamp types

The type vocabulary (`lights_can_communicate_v2_core/lamp_types.py`) comes with
`/api/discovery` as `types`; the page keeps a copy for the time before it
answers, and a saved type it does not know reads as Other. The lamp card's
"Type ›" row opens the same list as adding a lamp (in Objects and in the first
setup, which asks before it places and connects the lamp). If the asked lamp goes
offline, becomes blocked or the search fails, the list closes and says why. A new
type keeps the light at its height where the new mount allows (floor: on the floor;
surface: on the top under it; ceiling: under the ceiling; wall and free: the new
lens at the old light's height) and is one undo step. The H6076's seven segments
belong to a floor column: given another type it samples like that type. The six
migrated lamps keep their type. The floor column, table lamp, light strip and
light bar have their own drawing. The uplighter floor lamp and the floor lamp
with shade stand on a thin pole with a round base: the uplighter's shallow head
lights up at its rim and side ring and washes the wall above it; the shade
glows. Every other type is a neutral placeholder of its default size. A floor column draws one segment per zone: the H6076 seven,
a one-zone column one colour. Sync samples a lamp at its type's `lens_cm` above
its anchor (above its base for a floor-mount lamp), as `bridge/light_geometry.py`
does. Section headings carry no counts, and
lamp rows show no brightness correction.

## Live colours and Sync status

The page polls `/api/live` 50 ms after each answer (about 20 updates a second,
close to the Sync frame rate), with a 1000 ms request
deadline and an independent 1500 ms freshness guard; hidden pages stop polling.
Each enrolled lamp is painted from its emitted zone colours (Govee seven zones
bottom to top, the monitor strip nine, Play one). A lamp is drawn unlit when it
is off, stale, offline, excluded or blocked. In the Sync view the monitor shows a
soft gradient of the strip's colours while Sync is active. The view without Sync
never shows Sync colours: while Sync runs, each lamp that runs it shows a demo
scene instead (a warm white at its correction without Sync) and the screen reads
Demo, as the Sync view does with its demo picture while Sync is off. Telemetry only
repaints existing SVG attributes: it never rebuilds the layout and never saves.

The Sync status in the Sync bar shows Syncing, Waiting for frames, Hue
busy, Not syncing, Sync status unknown, "<lamp> <reason>" or "N lamps not lit"
(with a connected box it follows the table in Sync Box). Unknown reasons fall
back to these labels. Clicking it selects the lamp with the problem. A local sleep
hold (`live-output-hold`) reports Not syncing without contacting the adapter.
When the gateway's start-up guard found that the diyHue runtime no longer has a
name the bridge patches (`hue-runtime.json` in the state folder), the status reads
"Hue bridge can't start" in red, with or without a box, and its tooltip names the
changed name ("The Hue runtime changed (Light._setV1State)"). The gateway stops the
same way when its record of removed pairings (`state/hue-revoked.json`) cannot be
read; the tooltip then names that file. It clears once a start passes the guard.

## Sync Box

The Sync bar at the bottom centre is one block for everything about Sync: one Sync
status (a dot and its words), one action, short messages ("Connected", "The Sync
Box did not respond") and, when opened, the connect steps or the box details.
The bar keeps its size; messages and the opened card pop up above it. On a phone
the bar shows only the status dot and the action icon.

| Situation | Status | Action |
| --- | --- | --- |
| No box | none, or the adapter's status once Sync runs from the Hue app (see Live colours and Sync status) | Connect Sync Box |
| Sync off | Sync off | Start Sync |
| Start sent, box not answered yet | Starting… | Start Sync (disabled) |
| Box runs Sync, first frames not in yet (up to 20 s) | Starting… | Stop Sync |
| Frames arrive | Syncing (green) | Stop Sync |
| No frames after 20 s, or a lamp problem | Waiting for frames, "<lamp> <reason>", … | Stop Sync |
| Stop sent | Stopping…, then Sync off at once | Stop Sync (disabled) |
| A lamp change holds Sync stopped | Sync off | Sync starts after the change (disabled) |
| Box silent for 15 s | Sync Box offline | none |
| Token revoked | Sync Box disconnected | Reconnect |

With a box, the box decides whether Sync is on: the adapter's health is not
shown while Sync is off, starts or stops (the stream winding down is not news).
Clicking the status selects the lamp with a problem, otherwise it shows the box
name, its address and Forget Sync Box. Sync that ends without a Stop from Light
Studio (the box gave up, or the Hue app stopped it) says "Sync stopped on the
Sync Box".

Without a box the block offers Connect Sync Box and opens two steps inside it:
1 Choose your Sync Box (the boxes that answer an mDNS query for `_huesync._tcp`,
or an IP address; a container without host networking cannot receive multicast)
and 2 Hold the button on the box (a 60-second countdown while the server asks the
box for a registration once a second; the owner holds the button until the box's
light blinks green). Errors appear at their step. Forget Sync Box asks first and
removes the registration on the box when it answers.

A restart of the bridge container (an update, a crash, Docker) while the box
streams makes the box stop Sync (`explicit_stop`), or leaves it reporting Sync on
with no frames arriving; while the bridge warms up the box also drops a new
Start. Only a new Start from the box recovers it. The Light Studio server runs a
guard (`bridge/sync_guard.py`) every 5 s. It sees a bridge restart when the
bridge probe stops answering or its `frames_received` counter goes back. It
stops and starts Sync on the box, up to six times over about ten minutes (Stops
at about 25, 85, 155, 285, 415 and 575 s), with 3, 15 and then 45 s of quiet between
Stop and Start (a box whose stream was lost ignored Starts for 4-6 minutes in
live checks), when:

- Sync stopped up to 60 s before or 30 s after a bridge restart was seen;
- the box runs Sync and the adapter reports `waiting` or `off` for 20 s;
- the box drops Sync within 30 s of a Start from Light Studio.

It never acts while the adapter is down, another app streams, the output is
paused or the box is switching, and it never undoes a Stop made while the bridge
runs undisturbed, here or in the Hue app. The Sync bar shows Restarting Sync… meanwhile and says
"Sync did not come back. Stop and start it again" when the six tries fail
(`recovery: "restarting" | "failed"` in `GET /api/sync-box`).

The box can take several seconds to answer (up to 10 s for a read, 15 s for
Start or Stop). Polls answer at once from the last read while a new read runs,
and a box that answered recently stays as it was until it is silent for 15 s, so
a slow answer never shows Offline.

Only the Light Studio server talks to the box (`bridge/sync_box.py`). It keeps
`ip`, `uniqueId`, `name`, `registrationId`, `accessToken` and the SHA-256 of the
box's self-signed certificate in `sync-box.json` (mode 0600) in the private state
directory. The certificate is pinned when the box is connected; a device with
another certificate never receives the token. A box that moves to another
address is followed when a rediscovered box has the same `uniqueId` and
certificate (one search at most every 30 s).

Routes (local origin only; answers never contain the token or the certificate):

| Route | Body | Answer |
| --- | --- | --- |
| `GET /api/sync-box` | | `{"state"}`: `none`, `connecting` (`remaining` s), `timeout`, `failed` (the token could not be saved), `ready` (`syncing`, `changing` while Start or Stop runs), `offline`, `unauthorized`; plus `name`, `ip` |
| `POST /api/sync-box/find` | `{}` | `{"boxes": [{"ip", "name"}]}` |
| `POST /api/sync-box/pair` | `{"ip"}` | state; 400 for an address outside the local network, 503 when no Sync Box answers |
| `POST /api/sync-box/cancel` | `{}` | state |
| `POST /api/sync-box/sync` | `{"active": bool}` | state; 409 without a box, with a revoked token or while another change runs, 503 offline |
| `POST /api/sync-box/forget` | `{}` | `{"state": "none"}` |

The page polls the state every 3 s (every second while connecting) and stops
while hidden.

## Bridge pairing

The Hue app and the Hue Sync app ask the owner to press the link button on the
virtual Hue bridge. The Bridge button at the bottom right, left of undo and redo,
presses it. The card is a compact list: the bridge's name with its LAN address below,
then one row per connection (icon, name, and a status or action on the right). The
row **Hue app, Sync Box** has a small **Link button**, which opens the gateway's
30-second window (`POST /probe/link`); what it is for ("Press it when the Hue app or
Sync Box asks you to press the button on the bridge.") is its tooltip and
description, not text in the card. While the window is open the Bridge button shows
the countdown (for example `0:27`) and the Link button reads `Pressed · 0:27` and is
highlighted; pressing again gives a fresh 30 s. Closing the card (Esc,
an outside click, the button again) leaves the window open. The server keeps the
window, so a reloaded page still counts down.

The probe token (`probe-token` in the gateway's state directory) is read by the
server only, never returned or logged. Routes (local origin only):

| Route | Body | Answer |
| --- | --- | --- |
| `GET /api/bridge` | | `{"name", "ip", "pairing_until", "now"}`: `name` is the gateway's (`null` if unreadable), `ip` its LAN address, `pairing_until` the end of the open window in epoch seconds or `null`, `now` the server's clock; 503 `{"reason": "unavailable", "ip", "pairing_until", "now"}` when the gateway does not answer: the window Light Studio opened still counts down |
| `POST /api/bridge/pairing` | `{}` | `{"pairing_until", "now"}` with the new window; the card keeps the name and address it read; 503 with `reason` `token` (no token, or the gateway refuses it) or `unavailable` |

The second row is **Hue bridge**, the owner's physical bridge, which Light Studio pairs
with to control the Hue lamps. **Connect** takes the whole card: it lists the bridges on
the network, and **Another address** takes an IP address; then the owner presses the
button on the bridge within 60 s, which start after the owner confirms. **Change** pairs another bridge or a new address. One
from the service configuration is only shown.

The last row is **Apple Home**, with its state on the right (Added, Through Homebridge,
Moving, Off, Not running), or **Show code** while the lamps are not added: the
setup code (QR and digits) then takes the whole card. Added is only that status. In the other
states what the owner needs shows under the row: the move hint with Add as new and Move from Homebridge, a refusal, or the reason. While Apple Home
needs the owner (any state but Added and Off), the Bridge button shows a small
attention dot and its tooltip and screen-reader text say "Apple Home needs setup";
the card never opens by itself. The state is read when the page loads and when the
card opens, every 5 s while the card is open and the owner has something to do, and
every 30 s while the card is closed and the dot shows, so the dot goes once Apple Home
needs nothing. A failed read keeps the last state; only a server without Apple Home
(404) removes the row. When the gateway does not give its name, the card keeps the
last name it read and the configured address from the 503 answer.

The Apple Home row shows what the built-in HomeKit bridge reports. Before the lamps
are in Apple Home, it offers the setup code as a QR code and digits to scan in the Home
app; then its status is Added. When the bridge does not run, the status is Not
running with the reason; with HomeKit power off in `core.json`, it is Off. An
install whose Homebridge plugin was paired offers **Move from Homebridge**: the
owner chooses a Homebridge backup, the core takes the plugin's bridge identity
from it, and the card asks to remove the plugin from Homebridge. The
built-in bridge starts once the plugin has stopped for a minute, so the old and
the new bridge never run together. A refused backup says why; **Add as new**
gives Apple Home the lamps again without their rooms and scenes. While the
lamps are in Apple Home, removing a connected Govee lamp warns that it also leaves
Apple Home with its rooms and scenes.

## Hardware notes

The H6076 floor lamps have seven physically verified zones behind three Signe
sampling anchors; native monitor streaming has nine verified segments; each Play
has one colour channel. Positions are relative to the monitor and published
through the virtual Entertainment API. The 32-inch monitor uses an assumed 16:9
aspect ratio; Govee is drawn 136 cm tall and Play 25 cm long.
