# Virtual Hue bridge

The virtual Hue bridge that the official Hue app and the Hue Sync Box pair with.
The default mode uses a pinned diyHue runtime with two simulated color lamps.
An explicit live mode can forward these two slots to our host adapter.
This is not the final Homebridge plugin. Upstream physical `set_light`
drivers remain blocked. Our separate adapter uses the pinned Govee allowlist.

**Owner resume, 2026-11-13:** the owner explicitly resumed hardware testing.
The sleep hold was released and the selected two-lamp live output was restarted.
The hold mechanism remains available for later pauses. Do not remove a future
`state/live-output-hold` without explicit owner permission.

See [LIVE_ADAPTER.md](LIVE_ADAPTER.md) for scope, implementation, and evidence limits.

**Desk expansion:** an opt-in six-light mode now adds the genuine monitor
strip and the owner's three confirmed Hue Play lamps through a host-side,
color-only proxy. The separate `Vapor wave DESK` scene aligns palette edges
and center; Govee retain 0.65 brightness calibration. Static native readback
is recorded in `evidence/live-desk-static.json`. The owner confirmed smooth
six-light Play, intended colors, Stop, and Center calibration. A live Sync
priority check observed paused writes during streaming and resumed commands
after Sync stopped. The owner also confirmed visual return and continued
animation. Sync Box reliability remains a separate investigation.

See [ENTERTAINMENT.md](ENTERTAINMENT.md) for actual Sync Box video relay, PS5 menu/game/Stop acceptance, right-lamp pacing, and remaining hardware coverage limits. [FEATURES.md](FEATURES.md) separates verified features from Homebridge work.

**Live desk layout:** the [setup studio](../studio/README.md) now saves
the owner's six-role layout into the private shared state. Positions relative
to the monitor update the eighteen-channel source area; each Govee retains
three Signe anchors over seven physical zones. A controlled live Sync Box
co-location/restore check confirmed changed zonal sampling without restarting
Sync. Brightness corrections are consumed by both scene and video paths.
Extra schematic drawings remain unbound; native area membership and physical
device allowlists stay pinned. See `evidence/live-layout-hot-update.json`.

See [RECOVERY.md](RECOVERY.md) for local fault coverage and the remaining cold
Box connection limit. Established source connections survive idle input while
the host video lease independently restores scenes. Start/Stop intent is fenced
at the selected area's synchronous API state update, including delayed workers.

The [power coordination overlay](../homebridge-power/README.md) is now installed
on the NAS's existing Govee plugin. Its original Apple Home setter owns power
intent; the scene/video renderer and virtual Hue bridge still run on the Mac.

## Phase 1: simulated compatibility result

Tested on 2026-11-13 with the owner's installed official Philips Hue app on
iPhone. The exact application version was not recorded. The bridge recorded
the client label `Hue#iPhone` and user agent `Dart/3.13 (dart:io)`.

| Check | Result | Evidence boundary |
| --- | --- | --- |
| HTTP identity and HTTPS | PASS | Host API requests; separate test bridge ID |
| Hue API v2 lights and room | PASS | Two `dummy` lights and one room |
| iPhone pairing | PASS | Registered client and owner confirmation |
| Room shown in official Hue app | PASS | Owner saw the TEST room |
| Gallery Vapor wave creation | PASS | iPhone POSTed scene actions, metadata, palette, speed |
| Static scene recall | PASS | Successful iPhone recall requests |
| Play | PASS | Scene and both simulated lamps report `dynamic_palette` |
| Physical Govee output/calibration | NOT CONNECTED | Existing Python controller remains separate |
| Hue Sync / HDMI Sync Box | NOT TESTED | Not implied by room or scene compatibility |
| NAS deployment / Homebridge plugin | PASS | The bridge runs in the NAS container profile; the own Homebridge plugin controls power (#9, #6) |

The shipped metadata `1.67.0` / `1967054020` caused a mandatory firmware
update screen without a skip button. The probe's public BSB002 metadata was
changed to `1.78.0` / `1978545030`, matching the public values read from the
working genuine bridge. After restarting the iPhone app, the owner reached
the room and created/played Vapor wave. No actual firmware was installed and
the genuine bridge was not modified. Bridge identity remains separate.

This demonstrates the tested request paths, not complete Hue API parity.
Declared version metadata must remain consistent with implemented features.
Online version scraping is disabled to keep the bridge reproducible.

## Supported clients and API

`hue_contract.py` declares what the virtual bridge supports: the pinned runtime
(image digest, Python version, image date), the declared Hue metadata, the tested
clients, every served route and every diyHue name that the bridge modules replace,
wrap or call through. Tests compare the routes with the Flask URL map and the
Python version with the pinned image, and the start-up guard checks the patched
names before the gateway installs anything.

Tested clients: the official Philips Hue app on iPhone (version not recorded) and
the Hue Sync Box 8K (firmware not recorded).

Routes that a tested client uses:

| Method | Route | Owner | Evidence |
| --- | --- | --- | --- |
| GET | `/` | diyhue | `tests/golden/hue/sync-box-session.json` |
| GET | `/auth/v1` | diyhue | `tests/golden/hue/sync-box-session.json` |
| POST | `/api/` | diyhue | `bridge/evidence/observations.json` |
| GET | `/api/config` | diyhue | `bridge/evidence/observations.json` |
| GET | `/clip/v2/resource` | diyhue | `bridge/evidence/observations.json` |
| GET | `/clip/v2/resource/<string:resource>` | diyhue | `tests/golden/hue/hue-app-session.json` |
| GET | `/api/<string:username>/<string:resource>` | diyhue | `tests/golden/hue/hue-app-session.json` |
| POST | `/clip/v2/resource/<string:resource>` | diyhue | `bridge/evidence/iphone-requests.json` |
| PUT | `/clip/v2/resource/<string:resource>/<string:resourceid>` | diyhue | `bridge/evidence/iphone-requests.json` |
| GET | `/eventstream/clip/v2` | project | `bridge/evidence/iphone-power-feedback.json` |
| POST | `/probe/link` | project | `tests/test_restart_recovery_bootstrap.py` |
| GET | `/probe/status` | project | `tests/test_restart_recovery_bootstrap.py` |

Requests supported on a route that is otherwise not:

| Method | Request | Owner | Evidence |
| --- | --- | --- | --- |
| DELETE | `/api/<key>/config/whitelist/<user>` | diyhue, recorded by the project | `tests/test_hue_identity_bootstrap.py` |

Other served routes pass to diyHue unchanged and are not part of the support
claim. A served route that is missing from the contract, or a contract route that
is no longer served, fails the isolated diyHue tests. Rows are the methods a view
registers; the HEAD and OPTIONS that Flask adds to every rule are not listed.

When the gateway starts on a runtime that lacks a patched name, or whose function
takes other parameters, it does not install anything: it writes
`state/hue-runtime.json` with the problems, exits with status 78, and the
supervisor keeps it stopped until the container starts again. Light Studio shows
"Hue bridge can't start". A later start that passes the guard removes the file.

### Identity snapshot

The Hue app and the Sync Box keep their pairing and scenes when diyHue's files are
lost. `state/hue-identity.json` (mode 0600, it holds the client keys) mirrors the
API users, the saved scenes and each group's id. The gateway rewrites it just before
every diyHue save of users or scenes, so a deleted user or scene leaves it too, and
the first start on an existing install creates it. When a rewrite fails, the gateway
removes the old snapshot rather than keep a revoked key in it; the next save writes
a current one. If the old snapshot cannot be removed either, diyHue's save stops
too and its scheduler retries, so diyHue's files never drop a key the snapshot keeps.

At start, when diyHue's `config.yaml` (settings and users) is missing, has no
`whitelist`, or cannot be loaded (blank, unparsable, or without the `swversion` and
`apiversion` diyHue reads at start), the gateway rebuilds the users from the
snapshot through diyHue's own classes, and the groups get their owner back. diyHue
itself cannot start with a file it cannot load, so the gateway first sets that one
aside as `config.yaml.lost` and diyHue starts with its defaults; a loadable file
without a whitelist keeps its other settings. A lost `scenes.yaml` comes back
from the snapshot. A scene that diyHue's loader dropped because its owner, room
group or lights file was lost comes back from its own record in `scenes.yaml`; an
empty `scenes.yaml` (`{}`) means no scenes. The gateway
never merges into a file diyHue still has, and it ignores a snapshot of another
bridge id. The first room keeps its recorded id; the bridge id, the other room
groups, the Entertainment area and the light ids already come from project state.
Before a start with lost files rewrites the snapshot, a copy of the earlier one is
kept as `state/hue-identity.prev.json`. The TLS certificate is not part of the snapshot.

To remove a pairing, delete the API user through the bridge (v1
`DELETE /api/<key>/config/whitelist/<user>`); deleting diyHue's files alone brings
the pairings back from the snapshot. diyHue answers that delete before its
debounced save, so the gateway first records the removed user in
`state/hue-revoked.json` (mode 0600, SHA-256 digests of the user names, never the
keys). A removal is acknowledged only once the record and its folder entry are on
disk; otherwise the delete is refused (901, 503) and the earlier record is put back
durably. When that fails too, the disk may hold either record: the delete is refused
and the gateway restarts once the answer is sent, so the start applies the record
the disk holds. Pairings and removals run one at a time, from the record check to
diyHue's answer; a pairing body (at most 64 KiB, else Hue error 2 with status 413)
is read before that, a removal's body is not read, and the request is logged after.
When diyHue does not carry out a removal, its record is withdrawn. diyHue builds user names from a time-based uuid (Hue
Essentials names from part of one), so the gateway gives diyHue's pairing handler a
`uuid` that never yields a recorded or existing name, before the user is added.
While the record cannot be read, pairing is refused with 901 and status 503.
At every start the gateway removes a recorded user that `config.yaml` or the
snapshot still holds, and that user's rooms and scenes pass to the bridge's own
user, as diyHue's delete passes them on. The removal of the bridge's own user is not
recorded: that user comes back at every start. The request log masks the removed
user, which is a key as well. When the record cannot be written, diyHue does not run
the delete and the key stays valid. When
the record exists but cannot be read, the gateway does not start, the same way as a
changed runtime (`hue-runtime.json`, exit status 78), and Light Studio shows "Hue
bridge can't start" with the file named; repair or remove the file, then restart the
container.

### Refusals

Every request that the contract does not support (no supported route and no
supported request above) is logged in `state/requests.jsonl` with
`"unsupported": true` and, by default, passes to diyHue as before. With
`gateway.hue_enforce` on in `core.json`, an unsupported write (`PUT`, `POST`,
`DELETE`, `PATCH`) from a Hue client on a Hue path (`/api`, `/clip/v2/`), also one
that no route serves, gets a Hue error instead and never reaches diyHue: on
v1 an error list with type 4 and the address without the key, on v2 status 405
with `errors`. The log marks it `"refused": true`. Reads always pass. Requests with
the bridge's own key are project traffic and are never refused.

Keep enforcement off until an owner capture session and a period of observe logs
show which writes the Hue app and the Sync Box send; those become supported (with
evidence) first.

### Parity suite

`tests/golden/hue/` holds one fixture per client flow: pairing, the resource
listing, a gallery scene, scene Play and Stop, the event stream with a resumed
`Last-Event-ID`, and the Entertainment area the Sync Box reads. A fixture lists the
requests, the answers (status, MIME type, body, and the `Location` header of a
redirect) and the bridge state after the last one. Its `keys` bind each key the flow presents before an answer gives it one:
`probe` (the bridge's probe user) or `invalid` (a key the bridge rejects). The isolated CI job
replays each flow in a fresh bootstrap on the pinned image and compares the
normalized answers; a difference fails with the flow and the first differing field.
Most fixtures are synthetic, built from the recorded request shapes in `evidence/`.
`hue-app-session` and `sync-box-session` (source `capture`) come from the owner
capture session of 2026-12-01 with the iOS Hue app and the Hue Sync Box 8K. They
keep the requests the clients sent, each repeated poll once. A step the capture did
not record but the replay needs is marked `"setup": true`: the scene the app
recalled is created first, the app's light is read after each write, and the Sync Box pairs first with a client key, because
only a user with a client key may stream. A contract test checks that every other
request of a capture fixture is `supported`, so enforcement never refuses them.

The session showed: the Hue app polls `GET /clip/v2/resource/bridge` every few
seconds, reads `wifi_connectivity` and `/api/<key>/config` when it opens the bridge
settings, and stops a playing scene with `recall: active`, not `deactivate`; the Sync Box polls
`GET /auth/v1` and starts and stops Sync through the Entertainment area. Every
write either client sent was already supported.

Where the Hue app shows an error, a real Hue Bridge v2 (BSB002, API 1.78.0) is the
reference. Its answers, read on 2026-12-01, set what the gateway returns:

- `wifi_connectivity` answers `503` with `{"errors": [{"description": "Service
  Unavailable"}]}`: a wired bridge has no Wi-Fi. The v1 config also carries
  `analyticsconsent`, `httpblocked` and `starterkitid`. Without them the app shows
  "Error fetching Bridge network settings".
- A gradient light reports `gradient.mode`, `mode_values`, `pixel_count` and a
  `content_configuration` with a set `order` and `orientation`.
- An Entertainment area places a gradient light by its start and end (two
  positions) and any other light at one position. With one position the app says
  "One or more of your gradient lights aren't set up yet" on Done.
- The layout (version 10) stores depth in centimeters from the front wall
  (0-300, 5 cm grid, `bridge/desk_layout.py`): `positionCm.depth` on every light
  and the screen, `depth` (the back edge) and `deep` (front-to-back size) on every
  furniture piece, and `seat` `{x, depth, height}`, the owner's eye (height 80-200,
  default depth 130, height 115, present only with a screen). Files of version 3-8
  load with defaults: a bar or table lamp standing on a piece 20 cm in front of
  its back edge, the screen on a piece 15 cm, the monitor strip the screen's
  depth, any other light 30 cm; a migrated piece keeps depth 0 and `deep` 70 for
  a desk or 40 for a cabinet. Writes must use version 10.
- The Hue app and Light Studio share one placement
  (`docs/design/2026-12-01-hue-placement-sync.md`). The app shows a light where its
  Light Studio row places it; a light moved in the app moves its row, and Sync
  follows. The area's `x` spans the Light Studio wall from -200 to 400 cm, `z`
  0 to 300 cm and `y` the depth from 300 cm (-1) to the front wall (1), so depth
  travels both ways: the app no longer keeps a depth of its own, and a move in `y`
  moves the row's depth (5 cm grid). `state/hue-placement.json` keeps every
  position the app sent (diyHue does not keep the positions of an area update);
  the app shows a stored position only for a light without a row. The monitor
  strip follows the screen. Light Studio
  and the gateway edit the room files under the rooms edit lock
  (`state/.rooms.lock`). The stream channels and their positions stay fixed.
- Every listed resource answers a `GET` by its id.

`hue_parity.py` normalizes both sides: a resource id becomes its role
(`<light:/lights/3>`, `<entertainment_configuration:/groups/90>`), an id created
during the flow `<new:n>`, an API key, client key or token `<key:n>`, a key the
bridge does not know `<key:unknown>`, a client name in a pairing request or of a
paired client `<client>`, the home's coordinates `<location>`, and times, IP, MAC
and Zigbee addresses and the bridge id fixed placeholders. diyHue's built-in
behavior scripts are named after their configuration schema. A request placeholder
resolves to this bridge's id or a bound key; any placeholder without a value in the
replay (an unbound key, a role the six-light desk lacks, a time) stops the flow
with an error.
The Entertainment flow covers the control path the Sync Box reads; the DTLS
stream has its own tests. Scene Play compares only the scene and its room, because the Play
threads keep changing the lights; so does `hue-app-session`, which plays a scene.

After a deliberate change of the answers, or for a new flow, rewrite the expected
side from the current runtime with a writable checkout:

```sh
docker run --rm --network none -e HUE_PARITY_UPDATE=1 -e PYTHONPATH=/workspace \
  --mount "type=bind,source=$PWD,target=/workspace" -w /tmp --entrypoint python3 \
  <pinned diyHue image> -B -m unittest discover -s /workspace/tests -p test_hue_parity.py
```

To record real clients, set `"hue_capture": true` in the `gateway` section of
`core.json` and restart the core. The gateway then appends to
`state/hue-capture.jsonl` (mode 0600, at most 8 MiB): first a seed with this
bridge's lights, rooms, scenes and Entertainment areas, then each client request
with its answer, normalized as above. It keeps only the `hue-application-key`,
`Last-Event-ID` and `User-Agent` headers, never stores a key, client key or token,
and records the event stream without its body. The capture opens only a regular
file, keeps room for its closing limit record, and leaves the file at its last
complete record when a write fails. Once it stops writing it does no more work on
requests; the bridge goes on answering. Turn the setting off after the session; a
capture slice becomes a fixture after review, and its requests may refer only to
resources the replay desk has.

### Trying a new diyHue digest

1. Change `runtime.image` in `hue_contract.py` and the same digest in
   `Dockerfile` (`ARG BASE`), `lights_can_communicate_v2_core/config.py`
   (`GATEWAY_IMAGE`) and `bridge/compose.yaml`; record the new Python version and
   image date. A test fails while any of them differ.
2. Run `sh .githooks/pre-push </dev/null`, then the isolated diyHue tests in the
   new image (as CI does). They check the Python version, the served routes and
   every patch point; update the contract only where the new runtime still does
   what the bridge relies on.
3. Check it live on the NAS with the owner: the Hue app still sees the bridge
   without pairing again, a gallery scene, gradient Play and Stop, and Sync with
   the Sync Box.
4. Release only after that check.

## Runtime

Reference image:

`diyhue/core@sha256:392c1c39a5b46168d1d6d8582abd266586bdd45d61fb3459fa95821c710ffcba`

The wrapper seeds `Govee Left TEST`, `Govee Right TEST`, and
`Probe Office TEST`. All seeded lights use the upstream `dummy` protocol.
It does not mount the existing `.lighting.json` or real bridge credentials.
Remote discovery and configured physical integrations are disabled.

Copy `.env.example` to `.env` and set the test host's actual LAN IP and MAC and
the URL at which the container reaches the adapter (`PROBE_ADAPTER_URL`).
This compose file is the isolated test harness; production runs the NAS
container profile described in `core/README.md`.
Use a distinct host identity, not the genuine Hue Bridge's MAC. The host
must have ports 80/443 TCP and 1900 UDP available. From this directory:

```sh
docker compose -p lights-can-communicate-v2-hue-probe up -d
```

Credentials, pairing keys, certificate, state, and sanitized request logs
are generated under ignored `state/`. The directory uses mode 0700 and the
probe's secret files use mode 0600. Do not commit or share the raw state.
Request records redact v1 API key path components and omit request values,
response bodies, and authentication headers.

The token-protected `POST /probe/link` is the virtual pairing button and
opens the normal 30-second pairing window. `GET /probe/status` exposes only
the simulated state and non-secret client labels.

Multicast inside a container on a bridge network is not proof of LAN discovery.
During this run, a separate host `dns-sd -R` advertisement was registered for
`_hue._tcp` on port 80 with `bridgeid` and `modelid` TXT records. The app can
also use the host IP manually. Whether discovery was automatic or manual in
the successful iPhone attempt was not independently recorded.

To stop only this probe, preserve its state, and free its published ports:

```sh
docker compose -p lights-can-communicate-v2-hue-probe down
```

Stop the task's separate `dns-sd` registration too. Do not stop unrelated
containers. The existing Python/Govee controller is independent.

Reference protocols and license belong to [diyHue](https://github.com/diyhue/diyHue).
