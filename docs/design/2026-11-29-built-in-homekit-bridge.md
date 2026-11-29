# Built-in HomeKit bridge

## Intent

Treat the project as a product for owners who start with nothing but lamps and
an iPhone. Today, putting the Govee lamps in Apple Home takes three separate
installs: the core container, Homebridge, and the plugin. Then the owner pairs
the plugin with a code and adds the plugin bridge to Apple Home. Each step is a
place where the owner gets stuck. Light Studio also cannot say whether the lamps
actually are in Apple Home.

The core image gets its own HomeKit bridge. Installation becomes: start one
container, open Light Studio, add the lamps, and scan one code in the Home app.

## Goals

- One container. Homebridge, the plugin and the pairing code are not needed to
  put Govee lamps in Apple Home.
- Light Studio shows the Apple Home setup code (QR code and digits) until the
  bridge is added, then shows that the lamps are in Apple Home. These states
  come from the bridge itself, not from a guess.
- The bridge updates with the core image. Nothing is updated separately.
- The owner's NAS moves from the external Homebridge plugin to the built-in
  bridge. Apple Home keeps the same bridge, accessories, rooms, scenes and
  automations: the core imports the identity of the plugin's bridge.
- The install instructions get shorter and lose the Homebridge part.

## Non-goals

- Fewer values in the compose file (address, network interface). That is the
  next step of the same product work, with its own design.
- Hue lamps. They reach Apple Home through the Hue bridge, as today.
- Support of an external Homebridge plugin after the move (owner's decision:
  everyone moves to the built-in bridge).

## Anti-goals

- Apple Home loses the owner's rooms, scenes or automations for the Govee lamps.
- Two bridges with the same identity are on the network at the same time.
- New Python runtime dependencies (the Python side stays standard library).

## Approaches

1. **Built-in bridge in the core image (chosen).** The image carries Node and
   the bridge runtime. The container supervisor runs the bridge next to the
   core. Costs a larger image. An owner who already has Homebridge gets a
   separate bridge for the lamps.
2. **Keep Homebridge separate, simplify the plugin.** The plugin finds the core
   by itself, and pairing is one button in Light Studio. Rejected: still two
   installs, and an owner without Homebridge is stuck.
3. **Core inside a Homebridge plugin.** Rejected: a plugin cannot give the core
   its own network address, which the Sync Box needs to find the virtual Hue
   bridge.

## Design

### Image and processes

- The image adds a pinned Node runtime and the bridge: Homebridge running only
  this plugin, without the Homebridge UI. My call: Homebridge, because the
  plugin is a Homebridge plugin and keeps working unchanged; using HAP-NodeJS
  directly is left open if Homebridge does not fit.
- The container supervisor starts the bridge as one more child and restarts it
  like the others.
- The bridge advertises itself only on the core's LAN address (`CORE_ADDRESS`)
  with mDNS, on a fixed HAP port; nothing is advertised on the internal
  network. Its data lives in `/data/homekit/` and
  survives a version change.
- The plugin talks to the adapter over loopback. The core creates the key at
  first start in the data folder, so there is no pairing code. The signed
  `/homekit` API and `CORE_API` 3 stay as they are.
- When the bridge starts (my call): at once on an install that never had an
  external plugin; on an install whose external plugin is paired, only after
  the move (below) or after the owner chooses to add the lamps to Apple Home as
  new. So Apple Home never gets a second set of Govee lamps.
- The power authority rules stay: with HomeKit power off in `core.json` the
  bridge does not run.

### Light Studio

The Homebridge section becomes **Apple Home**. One line says what the owner has,
one action says what to do next:

| State (from the bridge) | Line | Action |
|---|---|---|
| Not added to Apple Home | `Add the Govee lamps to Apple Home` | QR code and setup code; "Scan it in the Home app" |
| Added | `Govee lamps are in Apple Home` | none |
| Bridge does not run | `Apple Home can't reach the lamps` + reason | none |
| HomeKit power off in `core.json` | `Apple Home is off for these lamps` | none |
| External plugin paired, no move yet | `Govee lamps are in Apple Home through Homebridge` | Move from Homebridge |
| Import waits for the old plugin | `Remove the plugin from Homebridge to finish the move` | none |

"Added" means that the bridge has at least one paired Apple Home controller.
Disconnecting a Govee lamp keeps its warning that the lamp leaves Apple Home.

The pairing code flow (Get code, Code, Revoke) is removed from Light Studio.
The external plugin keeps working with its existing pairing until the owner
moves; the core keeps its internal-network listener for it. Removing the
external pairing code paths (code routes, the plugin's pairing screen) is a
follow-up after the owner's NAS has moved (my call: nothing breaks mid-move).

### Move from the external plugin

The owner downloads a Homebridge backup (Homebridge UI, Settings, Backup) and
gives it to Light Studio ("Move from Homebridge"). The core takes from the
backup only the files of the child bridge that runs this plugin: its identity
and pairings, its accessory and service identifiers, and its cached
accessories. The built-in bridge starts with the same bridge identity, so Apple
Home sees the same bridge with the same accessories.

Import is allowed only while the built-in bridge has no Apple Home pairing
(my call: Light Studio has no sign-in, so a paired working bridge cannot be
replaced from the LAN).

Invariant: the old bridge stops before the new one starts. The core starts the
imported bridge only when the external plugin no longer polls the core. Light
Studio asks the owner to remove the plugin from Homebridge until then.

If the import cannot keep the identity, Light Studio says so before anything
changes, and the owner can add the bridge to Apple Home as new.
If the rehearsal shows that the identity cannot be kept at all, the work stops
and the owner decides again (my call: this is the anti-goal).

### Updates and the external plugin

The plugin code ships inside the image, so the bridge updates with the core.
The unmerged work on plugin updates from the core (branch
`feat/plugin-follows-core`, issue #52) is closed. Issue #52 gets a new text
that points to this design.

### Instructions

The Synology instructions lose the Homebridge steps. A short section says what
a host needs: always on, Linux with Docker, amd64 or arm64.

## Verification

- First step, before the rest is built: a rehearsal on the NAS with the owner
  present (iPhone check) confirms that a bridge started from the imported files
  is the same bridge for Apple Home (same accessories, rooms and scenes, no
  "add" step). It stops the plugin's child bridge for the test and restores it
  afterwards. Done on 2026-11-29: a separate Homebridge process with the copied
  child bridge files (identity, identifier cache, cached accessories) ran the
  plugin; Apple Home showed the Govee lamps in their rooms, with their scenes,
  and they responded. No "add" step was needed.
- Tests: the supervisor starts and restarts the bridge; the import takes the
  right child bridge from a backup and refuses an unknown one; Light Studio
  shows each state from the table.
- NAS: the owner's Govee lamps respond in Apple Home after the move, and Sync
  still works.

## Left to the builder

- Homebridge or HAP-NodeJS for the bridge runtime, and how Node gets into the
  image (pinned, checked).
- How the QR code is drawn in Light Studio without a CDN.
- The HAP port number and how a port conflict is reported.
- The backup format details. They must be checked against a real backup before
  the import is written.
