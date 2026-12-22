# homebridge-lights-can-communicate-v2

The core image runs this plugin in its built-in HomeKit bridge (see
`../docs/design/2026-11-29-built-in-homekit-bridge.md`). A new install needs no
Homebridge and no pairing. An install that already runs this plugin in its own
Homebridge keeps working until it moves to the built-in bridge (see the
[main README](../README.md#move-from-the-homebridge-plugin)).

Homebridge platform `LightsCanCommunicateV2` for the Govee lamps that the core
drives.
It replaces the version-specific overlay of `@homebridge-plugins/homebridge-govee`
(see `../homebridge-power`). Design:
`../docs/design/2026-11-17-homebridge-lights-can-communicate-v2.md`.

## Pairing of a separate Homebridge

Light Studio no longer has a button for the code, so a separate Homebridge cannot be
paired from its page. The core still answers the requests below.

The plugin runs on the same NAS as the core and reaches it at the core's
internal address (`container.core_address`, `172.30.250.3` by default).

1. `POST /api/homebridge/code` on Light Studio gives a code. It is valid for 10 minutes
   and works once.
2. In the Homebridge UI, open the plugin settings, keep or enter the core
   address as Light Studio shows it (with `:port` when Light Studio does not
   use 19881), enter the code and choose **Pair**.

The settings page posts the code to Light Studio
(`POST http://<address>/api/homebridge/pair`, no redirects followed) and writes the answer
(`{version, endpoint, token}`) to `lights-can-communicate-v2.json` in the
Homebridge storage folder, mode 0600; the key never reaches the browser. The
exchange is plain HTTP inside the NAS (Homebridge to the core's internal
address), so the plugin sends the code only to the core's Docker network on
the same NAS (172.30.250.2 to .6, `deploy/synology/compose.yaml`). Until a
signed list confirms a lamp, its restored accessory answers "No Response" and
refuses writes; an answer that arrives after a new pairing is dropped. The
platform reads that file again every five seconds, so a pairing takes effect
without a restart (a first install adds the platform entry to `config.json`
and asks for one Homebridge restart). Revoking in Light Studio writes a new
key; after three refused requests in a row the plugin shows "Pairing revoked"
and keeps polling slowly until it pairs again. The page shows the platform
status from `lights-can-communicate-v2-status.json`: paired with the lamp
count and core version, core not reachable, pairing revoked, or not paired.

Design: `../docs/design/2026-11-28-homebridge-pairing.md`.

Every Govee lamp connected in Light Studio becomes an accessory of this
plugin. If `@homebridge-plugins/homebridge-govee` publishes the same lamp, set
`"ignoreDevice": true` for it in that plugin's `lightDevices` and restart
Homebridge (a child bridge gets its configuration from the main process);
otherwise Apple Home shows the lamp twice. The Govee plugin leaves the ignored
lamp in its accessory cache: remove it there (Homebridge UI, Settings, Remove
Single Cached Accessory). The new accessory needs its room and scenes once.

## How it works

- The lamps come from the core: every Govee lamp that `GET /homekit` lists
  becomes an accessory, named by the core's `label` when it is created. An
  accessory is removed only when a signed, successful list no longer names its
  lamp (the owner disconnected it in Light Studio); a failed, unsigned or
  refused poll changes nothing.
- Each lamp is published with the UUID the Govee plugin used
  (`hap.uuid.generate(deviceId)`), an AccessoryInformation service and one
  Lightbulb without subtype: On, Brightness, Hue, Saturation,
  ColorTemperature and adaptive lighting. ColorTemperature advertises the
  lamp model's white range from the core (`color_temperature_range`, in mired),
  so Home and adaptive lighting stay inside it; without one it keeps the HAP
  default 140-500. On the same bridge identity,
  HAP-NodeJS therefore resolves the same AID and IIDs, and Apple Home keeps
  rooms, scenes and automations.
- A sectioned lamp (the H60B0 floor lamp: the core lists `zones` for it) has
  three lights. The Lightbulb above, which keeps the lamp's name, name sync,
  adaptive lighting and white range, drives the zone `top`: its writes carry
  `"zone": "top"` and it shows `zones.top`. Two more Lightbulb services follow
  it, subtype `ring` (On, Brightness, Hue, Saturation, ColorTemperature) and
  subtype `lower` (On, Brightness, ColorTemperature), named "Ring" and "Lower"
  and advertising 154-370 mired (6500-2700 K). Their writes carry
  `"zone": "ring"` or `"zone": "lower"`; hue and saturation are batched per
  light. On and Off writes of the three lights within 100 ms go out as one
  intent, `"zones": {"top": false, "ring": false}`; brightness 0 joins it as an
  Off. Home may rename the lights; those names stay in Home and are not sent to
  the core. Every other lamp keeps the single Lightbulb. A restored accessory gets
  the two services when the core lists zones for it; services that an
  accessory without zones already has are left alone. The IIDs of the existing
  services never change; the new services take new ones.
- The plugin never talks to a lamp. Every HomeKit write is sent to the core
  (`POST /homekit` with the lamp's Govee device ID); the core resolves the
  device ID through its light registry, executes power itself, keeps the
  color writer closed until native On is confirmed, and applies Home
  brightness and color only while no scene or Sync owns the lamp. A power-only
  On sends the stored brightness but never the stored color, so the lamp resumes
  its own last mode, such as a Govee app scene; on a sectioned lamp it sends the
  section switches only when other zones must light than the lamp kept, because
  any section switch ends an app scene, plus a look that Home changed meanwhile;
  a look that repeats what Home already has is not sent while the light is off. A write that the core cannot
  confirm is reported to HomeKit as a communication failure.
- Requests to `/homekit` are signed with HMAC-SHA256 over method, path, time,
  a one-time nonce and the body hash; the credential itself never travels, a
  capture cannot be replayed, and clocks must agree within two seconds.
- The plugin polls `GET /homekit` every second and shows the core's intent.
  Changes made outside HomeKit (for example in the Govee app) are adopted by
  the core after a short settling time. After five seconds without the core,
  the lamps (every light of a sectioned lamp) show "No Response".

## Lamp names

Names flow both ways through the core (HomeKit API 4).

- Core to Home: when Light Studio or another bridge gives a lamp a name,
  `GET /homekit` reports it as `name` in that lamp's entry (absent without a
  stored name). When it differs from the accessory's current one, the plugin
  sets the accessory display name, the `Name` of AccessoryInformation and the
  `ConfiguredName` of both AccessoryInformation and the Lightbulb. The
  Lightbulb `Name` follows only if the accessory already has it.
- Home to core: the Lightbulb carries a writable `ConfiguredName`, the
  characteristic Apple Home writes when the owner renames the lamp (the same
  one in AccessoryInformation is handled too). The plugin trims the value
  (1 to 64 characters; anything else fails the write as an invalid value) and
  sends `POST /homekit` with `{"device": <Govee device ID>, "name": <name>}`,
  signed like every other intent. The core stores the name for Light Studio
  and the other bridges. If the core does not confirm it, the write fails in
  Home as a communication failure and the old name stays. A name that the
  core itself pushed is never sent back.

The Lightbulb `ConfiguredName` is the one identifier this plugin adds beyond
the Govee plugin's accessory; every existing AID and IID is reused, and the
rehearsal tool (`tools/rehearse-identity.mjs`) expects exactly this one new
identifier per lamp. UUID and AID never change, so rooms, scenes and
automations survive. Apple Home may keep a name the owner set earlier in the
Home app (it stores its own name per accessory); rename the accessory in Home
once to bring both in line.

## Configuration

`config.json` platform entry (no secrets, no lamps):

```json
{"platform": "LightsCanCommunicateV2", "name": "Lights Can Communicate v2"}
```

The plugin speaks `/homekit` API version 4 and refuses a core with another
version (and the reverse), so update the plugin together with the core. The
core runs with `adapter.power_authority: "homekit"`, the default of a new
container install; in that mode the legacy `/power-owner` route is closed.

## Migration from the Govee plugin overlay (historical)

The owner's install made this move in November 2026, before the built-in bridge.

1. Rehearse on copies, read-only:
   `node homebridge/tools/rehearse-identity.mjs <IdentifierCache copy> <lamps.json>`
   must report `known: true` and an empty `unused` for both lamps; `added`
   must be empty or hold only the Lightbulb `ConfiguredName`.
2. Back up `config.json`, `accessories/` and `persist/`.
3. Stop Homebridge. In `config.json`, give the Govee platform a new
   `_bridge` username and port and add both lamps to `lightDevices` with
   `"ignoreDevice": true` (Govee plugin 11.40.0 option); add
   the `LightsCanCommunicateV2` platform with the old Govee `_bridge` values.
   Never start the old bridge identity without the two lamps: HAP-NodeJS
   expires unused identifiers when it saves the cache.
4. Switch the core to the HomeKit authority and restart it.
5. Start Homebridge. Check Home Off/On, brightness, color and a Home scene for
   both lamps, and Hue App On/Off. Add Table Lamp from the new bridge once.
6. Reinstall the original Govee release to remove the overlay, then delete
   `lights-can-communicate-v2-power.json` and `lights-can-communicate-v2-power-state.json`.

Rollback: stop Homebridge, restore the backed-up `config.json`, switch the
core back to `power_authority: "owner"`, start both. The Govee plugin regains
the lamps with the same UUIDs on the old bridge.

## Tests

`sh scripts/setup-dev.sh` installs `@homebridge/hap-nodejs` 2.3.0 (the release
in Homebridge 2.5.0); `node --test tests/homebridge_plugin.test.mjs` runs the
identity, setter, polling and credential contracts.
