# Pair the Homebridge plugin with the core (issue #62)

## Intent

A new owner (issue #7) installs the core container and the Homebridge plugin on
one Synology NAS. Today the plugin needs a private credential file written by
hand in the Homebridge storage folder and a hand-written list of Govee lamps in
its config. Without file system access an owner cannot do either. After this
change the owner pairs the plugin from its settings page in the Homebridge UI
with the core address and a one-time code from Light Studio, and the plugin
takes its lamps from the core.

## Goals

- The plugin settings page in the Homebridge UI has a core address field, a
  pairing code field, a Pair button and a live status.
- Light Studio issues a one-time pairing code, shows whether the plugin is
  paired, and can revoke the pairing.
- The plugin stores the credential itself; the owner never sees or copies a key.
- The plugin creates one accessory for each lamp the core reports through
  `/homekit`, and follows lamp changes without a Homebridge restart.
- Existing HomeKit accessories, their rooms, scenes and names survive the
  upgrade and every later pairing.
- When the core is unreachable or the pairing is revoked, the plugin retries
  and shows that state on its settings page.

## Non-goals

- Homebridge on another device than the core's NAS (owner decision,
  2026-11-28). The plugin reaches the core only at the container's internal
  address (`container.core_address`, default `172.30.250.3`).
- Hue lamps in the plugin. They reach HomeKit through the emulated Hue bridge.
- A Light Studio password (#53, postponed).
- Several paired plugins. One core has one paired plugin.

## Anti-goals

- A failed, empty or partial lamp list must never unregister accessories.
  Unregistering removes the accessory from its room and its scenes in HomeKit.
- A pairing or a revocation must not interrupt Sync or Govee output.
- The key must not appear in the Homebridge config, logs, Light Studio or API
  responses other than the one pairing response to the plugin.

## Constraints

- No backward compatibility for the config `lamps` list or the hand-written
  setup (owner decision, 2026-11-28). The credential file keeps its current
  format and path, so the owner's NAS stays paired after the upgrade.
- Python runtime: standard library only. The plugin may add
  `@homebridge/plugin-ui-utils` (the official Homebridge custom UI library);
  no other new runtime dependency.
- `/homekit` request signing (HMAC, timestamp window, single-use nonce,
  signed responses) stays as is.
- Light Studio has no authentication; the new routes must stand on their own
  (one-time code, attempt limit, Host/Origin checks of the existing server).
- The accessory UUID seed stays the Govee device key
  (`api.hap.uuid.generate(deviceId)`).

## Approaches

1. **Light Studio issues a code; the plugin exchanges it for the existing
   power key (chosen).** The plugin posts the code to Light Studio and gets
   the key that the adapter already uses to verify `/homekit` signatures. The
   key crosses the network once, on the NAS-internal bridge network between
   the host and the container. Revocation generates a new key. The `/homekit`
   protocol does not change.
2. The plugin generates its own key and sends it with the code; the core stores
   it. No security gain (same network, same one-time exposure) and more core
   changes.
3. A password-authenticated key exchange derived from the code. Excessive for
   a host-internal network; no ready implementation in Node core or the Python
   standard library.

The owner chose approach 1 and option A for the UI (a custom settings page
rather than plain schema fields, so the owner sees the result without logs).

## Design

### Core and Light Studio

- **Pairing code.** `POST /api/homebridge/code` (Light Studio) creates a code:
  8 characters from an unambiguous alphabet, shown as `XXXX-XXXX`, valid
  10 minutes, single use. A new code replaces the previous one. Five wrong
  attempts burn the current code. The code lives only in memory.
- **Pair.** `POST /api/homebridge/pair` with `{code}` from the plugin. A valid
  code returns `{version: 1, endpoint, token}`: the adapter origin that serves
  `/homekit` (internal core address and the configured adapter port) and the
  current power key. The plugin stores both in its credential file, so it never
  assumes ports. The pairing (time) is recorded in the state folder. A wrong or
  expired code returns 403 without saying which. Light Studio has no
  password, so anyone on the LAN who can open it can also take a code and the
  key, as they can already enroll lamps or switch Sync. The key is of no use
  from the LAN: the adapter that accepts it listens only on the internal
  network of the NAS host and is not published. A client-address check was
  considered and dropped: the LAN reaches Light Studio through the NAS's
  published port, so LAN and host clients cannot be told apart reliably.
  *(Builder-check answer.)*
- **Re-pair.** A code can be issued while paired; pairing with it returns the
  same key without rotation, so a wiped Homebridge storage folder recovers
  without breaking the running plugin. Revoke is the only rotation.
- **Status.** `GET /api/homebridge` returns `{paired, pairedAt, codeExpiresAt,
  lastSeen, authority}`. The adapter keeps the time of the last valid signed
  `/homekit` request and reports it as `homekit_last_seen` on its `/status`,
  which Light Studio already reads with the adapter token. The key is never
  returned here. A core that sees a valid signed request without a pairing
  record (an upgraded install whose plugin was set up by hand) creates the
  record then; before that, Light Studio shows "Not paired" with the code
  button.
- **Revoke.** `POST /api/homebridge/revoke` writes a new random power key to
  `state/power-owner-token` (atomically, mode 0600) and clears the pairing.
  The adapter reads the key file when it changes (by modification time) rather
  than only at start, so revocation needs no adapter restart and does not
  disturb Sync.
- **`/homekit` payload.** Each lamp also carries `model` and a `label` for a
  new accessory (`name` stays the owner name only, because the plugin renames
  an existing accessory to it): the owner's Light Studio name, else `<model> <last four hex digits
  of the device key>` (the discovery naming, e.g. `H6076 1A2B`), else
  `Govee <last four>` when the model is unknown. The payload carries the core version. This is a wire
  change: `CORE_API` and the release manifest's `core_api.homekit` go to 3, and
  the plugin requires 3 (no compatibility, owner decision). *(Builder-check
  answer.)*
- **Power authority.** `/homekit` is open only with
  `adapter.power_authority: "homekit"`. A new container install writes
  `homekit` as the default; an existing `core.json` keeps its value. When the
  authority is `owner`, Light Studio shows that the plugin cannot be paired and
  why, and issues no code.
- **Light Studio UI.** A Homebridge section in the lamp panel, below the Hue
  bridge section, using the same rows: not paired → "Get pairing code" →
  the code with its expiry and the address to enter (the internal core
  address); paired → "Paired since …", last seen, and Revoke with a
  confirmation.

### Homebridge plugin

- **Settings page** (`homebridge-ui/` with `@homebridge/plugin-ui-utils`,
  `customUi: true` in `config.schema.json`). Fields: core address (prefilled
  with `172.30.250.3`), pairing code, Pair button. The UI server posts the code
  to the core, writes the credential file (`{version: 1, endpoint, token}`,
  mode 0600, current path and validation), and never sends the key to the
  browser. Status line: Paired · N lamps · core version / Core not reachable,
  retrying / Pairing revoked / Not paired.
- **Status source.** The platform writes a small status file next to the
  credential (state, lamp count, last error, time); the settings page reads it.
- **Start without a credential.** The platform starts, registers nothing new,
  keeps cached accessories, and checks the credential file again on a timer, so
  a pairing takes effect without a Homebridge restart.
- **Lamp list from the core.** Every successful `GET /homekit` gives the lamp
  set. The platform adds an accessory for each new device key and updates
  names it has not set before (ConfiguredName only when missing, as now).
  It removes an accessory only when a successful, signed response no longer
  lists that device. A failed, unsigned or empty-because-error response
  changes nothing. Removal is immediate: a lamp removed in Light Studio leaves
  HomeKit with its rooms and scenes, and a later rejoin creates a new
  accessory. Light Studio's remove confirmation for a Govee lamp says so while
  a plugin is paired. Every enrolled Govee lamp becomes an accessory; there is
  no per-lamp opt-out. *(Decided 2026-11-28: the owner left it to the
  recommendation.)*
- **Unreachable core / revoked key.** Polling continues with a backoff; lamps
  show "No response" after the current 5 s rule. The adapter answers a failed
  signature with an unsigned 403, which is also what clock skew or a replayed
  nonce produce. Three consecutive 403s after the key worked set the status
  "Pairing revoked (or the NAS clock changed)"; polling slows, and the
  credential is kept until a new pairing replaces it. *(Builder-check answer.)*
- **Config.** The `lamps` array and its validation go away. Config holds only
  the platform name.

### Upgrade of the owner's NAS

The owner's NAS already runs `power_authority: "homekit"` (plugin 0.2.0 uses
signed `/homekit` today), so no authority switch is needed. The existing
credential file keeps working: its endpoint is the adapter origin and its token
the power key. The plugin is paired from its first start, and Light Studio
shows it as paired after the first signed request. Accessories keep their
UUIDs because the core reports the same Govee device keys that the old config
listed.

## Left to the builder

- File names for the pairing record and the plugin status file.
- Backoff values and the credential re-check interval.
- The exact Light Studio rows and copy, within the existing lamp panel style.
- Tests: core routes (code expiry, single use, attempt limit, revoke rotates
  the key, no key in status), adapter key reload, plugin lamp sync (add,
  rename rule, removal only on a valid list, no removal on errors), UI server
  pairing (credential file mode and format), schema without `lamps`.
