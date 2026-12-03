# Lamp names in Light Studio, Apple Home and the Hue app

Status: approved approach (2026-12-03). Design for review.

## Why

The owner renames lamps where he happens to be: in Apple Home on the phone, in the
Hue app, or in Light Studio. Today the names drift apart. A rename in Apple Home never
reaches Light Studio, a rename in the Hue app reaches Light Studio only in the Lamps
panel, and Light Studio can rename only the six office lamps. The owner wants one name
per lamp, changed anywhere, shown everywhere the project can reach.

## Goals

- One name per enrolled lamp. A rename in any connected place changes it everywhere
  else. When two places change the same lamp, the change that reaches the core last
  wins.
- Govee lamps: Light Studio and Apple Home, both ways. Apple Home sees Govee lamps
  through the built-in HomeKit bridge.
- Hue lamps: Light Studio and the physical Hue bridge (what the Hue app shows), both
  ways.
- Light Studio can rename every enrolled lamp, not only the six office roles.
- The virtual Hue bridge (what the Hue app and the Sync Box see for the lamps the core
  drives) shows the same names, and a rename there is a change like any other.

## Non-goals

- Hue lamps in Apple Home. Apple Home gets them from the physical Hue bridge's own
  HomeKit integration, and that integration never exchanges names after pairing (the
  owner confirmed this). Publishing Hue lamps through our bridge instead is issue #118.
- Names of drawn (virtual) lamps, furniture, rooms, the Sync Box and the bridges.
- Lamps that are found but not enrolled: they keep the discovery name.

## Anti-goals

- A rename must never move a lamp in Apple Home or the Hue app to a new accessory or
  resource, or lose its rooms, scenes or automations.
- Starting the core must not overwrite a name the owner set in Apple Home with a name
  he never chose in Light Studio.
- No rename loops: a name that comes back from the place it was just sent to is not a
  new change.

## What was checked live (spike, 2026-12-03, NAS image 1.3.0-spike.1)

- With a writable `ConfiguredName` characteristic on the Govee accessory's Lightbulb
  service, a rename in Apple Home arrives at the bridge as a write of that
  characteristic (`"Table Lamp Test"` for the bedroom H6022). Apple Home did not write
  `ConfiguredName` of the AccessoryInformation service, which the accessory already had.
- A name the bridge sets on the accessory (a Light Studio rename of the left office
  lamp) appeared in Apple Home within seconds.
- Apple Home does not report the names it already had. It writes only on a rename.

## Approaches

1. **One name store in the core (chosen).** Every lamp has one name and the time it
   last changed. Light Studio, the HomeKit bridge and the Hue name watcher only send
   changes to it and apply what it holds. A rename is not a layout edit, so it is not in
   Light Studio's undo history and does not race an open layout editor.
2. Names stay in the room layouts, extended from the six roles to every lamp; renames
   from Apple Home and the Hue app become layout edits. Less code, but undo in Light
   Studio could revert a rename made in Apple Home, and a rename arriving while a layout
   is being edited conflicts with that edit.

The owner chose approach 1.

## Design

### The name store

- A core state file, `state/lamp-names.json`, written atomically like the other state
  files: `{"version": 1, "lights": {<registry light id>: {"name", "changed", "source"}}}`.
  `changed` is the core's clock when the change arrived; `source` is `studio`,
  `homekit`, `hue` (the physical Hue bridge) or `virtual` (the virtual Hue bridge).
- Keys are registry light ids (`govee-left`, `device-<32 hex>`, `hue-monitor`, ...).
  A lamp that leaves the registry loses its entry.
- A name is trimmed, 1 to the lamp's limit, without Unicode category C characters
  (control, format, unassigned). Limits: Hue lamps 32 (the Hue API limit), Govee lamps 64 (the HomeKit
  limit). A longer name is refused, not cut. The one exception: the virtual Hue bridge
  shows at most the first 32 characters of a longer Govee name (the Hue app's limit);
  that cut is display only, is never stored and is never a change to the store
  (decided by the designer).
- For each Hue lamp the store also keeps the last name the core saw on, or wrote to,
  the physical bridge. A Hue app rename made while the core was stopped or the bridge
  was unreachable is therefore still seen as a change on the next read, and wins over
  the stored name (decided by the designer). Before the core writes a name to the
  physical bridge it records it as `pending`; recording the bridge name removes it, and
  so does a write the bridge refused. A
  bridge name equal to `pending` is the core's own write whose record was cut short,
  not a Hue app rename, so it never replaces a newer store name.
- A change with the same name as the stored one changes nothing, whatever its source.
  Otherwise the store takes it, records time and source, and every other place gets the
  new name. The source does not get it back.
- The store is the only place the six office roles' owner names live. On the first
  start, the existing role names from the room layouts move into it (source `studio`),
  and the layout stops carrying them (layout version 10). A seed that cannot be stored
  (a disk error) is retried until it is written: every change of the rooms in Light Studio
  and the gateway stores it first, before it touches a file, and is refused while it cannot
  (Light Studio answers 503 `{"error": "names unavailable"}`), so no change drops those
  names. The seed is all or nothing: a room index or layout that cannot be read stores
  nothing. Without older names an empty store is written, which ends the seed; a file
  that is not a valid store does not. A layout
  file that is not valid JSON has no names to take, so it does not block the seed; a
  version 9 layout restored from a backup later is not read for names. The owner chose no
  backward compatibility: an older image cannot read a version 10 layout, so a
  rollback needs the layouts restored by hand.

### Light Studio

- The lamp card name field is editable for every enrolled lamp. A rename is sent to a
  new route (`POST /api/names` with `{light, name}`, local-origin rules like the other
  writes) and is not part of the layout or of undo/redo.
- Light Studio shows the store's name when there is one, else the name it shows today
  (discovery or the layout row). An enrolled `device-*` layout row's `name` is the
  registry's discovery name (the server requires it to equal the canonical metadata),
  not an owner name: it is not migrated and not changed by a rename. It reads names together with the layout, so a rename
  made in Apple Home or the Hue app appears while Light Studio is open, within the
  layout's normal refresh.
- Drawn lamps keep their names in the layout, as today.

### Apple Home (Govee lamps)

- The plugin adds `ConfiguredName` to each Govee accessory's Lightbulb service (the
  spike shows Apple Home writes renames there). This is the only new HomeKit
  identifier; every existing AID and IID stays. The owner's bridge already has this
  characteristic from the spike, so its IID must be the one HAP-NodeJS assigns from the
  identifier cache again.
- A write to that characteristic (or to the AccessoryInformation `ConfiguredName`, in
  case Apple Home uses it) is sent to the core as a signed `POST /homekit` with
  `{device, name}`. If the core refuses or does not answer, the plugin fails the
  HomeKit write, so Apple Home shows the rename did not work and the owner can try
  again; nothing is queued (decided by the designer). `wire_intent` accepts `name` alone; it is not mixed with light
  fields. The HomeKit API version goes up by one.
- The core reports the store's name in `GET /homekit` as `name` for every Govee lamp
  that has one, not only for the office roles. The plugin's existing `rename()` applies
  it, now also to the Lightbulb `ConfiguredName`.
- A Govee lamp without a store entry gets no `name`, so Apple Home keeps its own name
  until the owner renames the lamp somewhere. This is how starting the core never
  overwrites an Apple Home name.

### Physical Hue bridge (Hue lamps)

- Writing: the core already gives migrated Hue role lamps their Light Studio name
  (`HueStripProxy.sync_owner_name`, a `PUT` of `metadata.name` to the light's owner
  device, whose name the Hue app shows; the light's own name is not changed). This reads
  the store instead of the layout and covers every enrolled Hue lamp the core drives.
- Reading: the core reads the owner device's name (`metadata.name` of the light's
  `owner` device) every 10 s, when the device has only that light; otherwise the
  light's own name (a multi-light fixture keeps one name per light). Discovery
  lists the light's own `metadata.name`; a Hue app rename changes it, a core rename
  of the device does not (checked live). When a lamp's bridge name differs from the
  last name the core saw or wrote for it, that is a `hue` change to the store.
- A Hue lamp without a store entry is seeded from its bridge name on the first read,
  with no write anywhere, so Light Studio shows the Hue app's name from the start. The
  entry carries `"seeded": true` (see the virtual bridge section).
- A Hue lamp with a store entry (an office role renamed in Light Studio) gets that
  name on start, as today.

### Virtual Hue bridge

- `OwnerNames` reads the store instead of the layout and covers every virtual light
  with a store name. The virtual bridge's lights keep their resource ids; only display
  names change, as today.
- A rename on the virtual bridge (the Hue app's v1 `name` or v2 `metadata.name` write
  of a light, accepted by diyHue in the gateway process) is a `virtual` change to the
  store for that light's registry id. It then reaches Light Studio, Apple Home (Govee
  lamps) and the physical bridge (Hue lamps). A name `OwnerNames` itself wrote is not
  a change.
- On the first start, a virtual Hue light whose current name the owner set (any name
  that differs from the default and legacy names in `hue_names`) seeds the store when
  the lamp has no entry yet, so no name the owner chose on the virtual bridge is lost.
  The store decides this under its file lock (`LampNames.adopt`): a name stored since
  the entry was read (Light Studio, Apple Home) is kept and renames the virtual light.
  A Govee light never seeds: with no store entry its virtual name is only recorded and
  nothing is renamed, so the core cannot overwrite an Apple Home name.
- The gateway and the adapter start in the same tick, so the physical bridge's seed
  may come first. A name the physical proxy takes only because the lamp has none is
  stored with `"seeded": true` (any later change of the name removes the marker); the
  store makes that decision under its file lock, so a name stored meanwhile is never
  overwritten and the proxy writes it to the physical bridge on its next pass. At
  the first start a non-default virtual Hue name replaces such a seeded name (source
  `virtual`, marker removed) and the proxy writes it to the physical bridge on its
  next pass. A `hue` entry without the marker (a real change in the Hue app) is kept.

## Left to the builder

- How the Hue name watcher shares the discovery reads (same poll, or its own).
- Where the virtual-bridge rename is caught (a diyHue hook in the gateway, or reading
  the diyHue config after a write), and which process owns writes to the store file
  while the gateway, the adapter and Light Studio all send changes.
- How Light Studio fetches names (inside the layout answer or a separate route), as
  long as it follows the existing refresh and local-origin rules.
- How the plugin keeps a name it just received from the core from being sent back
  (comparing with the last applied name is enough).
- Tests: unit tests for the store, the routes and the plugin; a migration test from a
  version 9 layout; the HomeKit identity test updated for the one new characteristic.

## Live check before the PR

On the NAS branch image: rename a Govee lamp in Apple Home and see it in Light Studio;
rename it in Light Studio and see it in Apple Home; the same with a Hue lamp and the Hue
app; restart the core and see that no name changes.
