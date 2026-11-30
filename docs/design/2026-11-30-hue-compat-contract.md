# Virtual Hue component: contract and guards (#4)

Status: design, approach chosen by the owner on 2026-11-30.

## Intent

The Hue app and the Hue Sync Box talk to the core through a virtual Hue bridge.
That bridge is the pinned diyHue runtime from the base image plus about twenty
replacements and wrappers that `bridge/bootstrap.py` installs at start (scenes,
events, Entertainment, power, v2 resources, scene edits). The behavior is
verified live on the owner's NAS, but nothing records what is supported, and
nothing detects when diyHue changes under the wrappers. Any diyHue update is a
guess today, and a lost diyHue config would mean re-pairing the Hue app and the
Sync Box.

The goal of #4 is to make this component safe to depend on for other owners:
a declared contract, checks that fail loudly when the contract breaks, and an
identity that survives a component change. Replacing diyHue is not part of
this work; the checks built here are what a later replacement must pass.

## Goals

1. A declared contract: the runtime (diyHue image digest, Python version,
   image date), the declared Hue metadata, the tested clients and the served
   v1/v2 routes with an owner (diyHue or project) for each.
2. A start-up guard: the gateway checks every diyHue attribute that the
   bootstrap replaces or wraps before it installs anything. On a mismatch it
   does not start half-patched; it exits with a named reason that Light Studio
   shows.
3. A parity suite: recorded Hue app and Sync Box exchanges, replayed in CI
   against the pinned image, for pairing, gallery scenes, gradient Play/Stop,
   the event stream and Entertainment setup.
4. A project-owned identity snapshot: bridge id, API users, saved scenes, room
   groups and the Entertainment area survive the loss of the diyHue config
   files and a diyHue version change.
5. Predictable refusals: a write outside the contract gets a Hue-format error,
   is logged, and changes no light.
6. A documented procedure to try a new diyHue digest.

## Non-goals

- Replacing diyHue with project code (approach B), or a fork (approach C).
- Complete Hue API parity, or Hue features that are not used today.
- Changes to the Entertainment/DTLS receiver and stream output; they are
  project code with their own tests.
- Support claims for Hue app or Sync Box versions that were not tested.

## Anti-goals (a failure even if it works)

- The Hue app or the Sync Box must pair again after an update.
- A saved scene, a room or a light id changes after a restart or an update.
- A live NAS on the pinned image behaves differently, except that writes
  outside the contract are refused.
- Client keys, tokens or LAN details land in the repository, fixtures or logs.

## Current state (facts from the code)

- Base image `diyhue/core@sha256:392c1c39…ffcba`, built 2026-10-23, Python
  3.13.5. The diyHue commit is not recorded in the image or the repo. The digest
  string appears in `Dockerfile`, `lights_can_communicate_v2_core/config.py`,
  `bridge/compose.yaml` and `bridge/evidence/observations.json`.
- diyHue runs as the gateway child (`/probe/bootstrap.py --docker`, cwd
  `/opt/hue-emulator`) and keeps its state as YAML in `CONFIG_PATH`
  (`config.yaml`, `lights.yaml`, `groups.yaml`, `scenes.yaml`, …). It derives
  `bridgeid` from the MAC (`MAC[:6] + FFFE + MAC[-6:]`); the MAC is stored in
  `core.json`, so the bridge id already survives a diyHue config loss.
- API users (`config["apiUsers"]`, which hold the Hue app and Sync Box keys) and
  user-saved scenes (`scenes.yaml`) exist only in the diyHue files.
- Rooms, room groups, scene light states, the light registry and the play
  intent are project files in the state folder.
- `record_request` in `bootstrap.py` logs method, path (key masked), status,
  field names and user agent to `state/requests.jsonl`; no bodies.
- CI job "Isolated diyHue contracts" runs `unittest` inside the pinned image
  with `--network none`. Upstream-gated tests cover power, restart recovery,
  room groups, scene play intent and virtual lights.

## Approaches

- **A. Keep diyHue and fence it (chosen).** Contract, start-up guard, parity
  suite, identity snapshot, refusals. Lowest risk for the live lamps; its
  checks are the precondition for any later replacement.
- B. Own Hue API implementation. Removes the dependency, but is a large rewrite
  of pairing and Sync Box paths and has no parity evidence to rely on yet.
- C. Fork diyHue and turn the wrappers into code. Removes runtime patching, but
  makes the project the maintainer of a foreign codebase and every upstream fix
  a manual port.

## Design

### 1. Contract

`bridge/hue_contract.py`, a plain JSON-compatible dict shipped with the gateway
modules (machine-readable; the release copies only Python gateway modules), and a "Supported clients and
API" section in `bridge/README.md` (human-readable), kept in step by a test.

- `runtime`: image digest (single source; a test checks that `Dockerfile`,
  `config.py` and `bridge/compose.yaml` name the same digest; evidence files keep
  the image they were taken with),
  Python version, image creation date, diyHue commit if it can be
  established, else `"unknown"`.
- `declared`: `apiversion`, `swversion`, `modelid` as set by the bootstrap.
- `clients`: tested Hue app version and platform, Sync Box model and firmware,
  each with the date and the evidence file of the live check.
- `routes`: one row per served Flask rule and method, `owner`
  (`diyhue` or `project`), `write` (true for state-changing methods) and
  `supported` (true only for routes that a tested client uses, with the
  evidence: a fixture or a recorded request log). Served and supported are
  separate on purpose: the URL map test checks served routes, the refusal rule
  (section 5) uses supported routes.
- `clients` entries that no evidence file confirms are recorded as
  `"unrecorded"` and fail nothing. Builder's call: the Hue app version is taken
  from the owner check session, the Sync Box model and firmware from the box
  API through Light Studio.
- `patch_points`: every diyHue attribute that the bootstrap replaces or wraps
  (`module.attribute`, kind: replace/wrap, and the call signature it expects).

A CI test in the pinned image compares `routes` with the Flask URL map that the
bootstrap actually serves, and `patch_points` with the imported diyHue modules.
A new, missing or changed entry fails the test with the entry named.

### 2. Start-up guard

The bootstrap imports the diyHue modules, then checks every `patch_points`
entry (attribute present, callable, signature as expected), and only then
installs any wrapper. Wrappers that today install before the diyHue imports
(the event journal) move after the guard or are checked first. On a mismatch
the gateway exits with a distinct exit status and a one-line reason in its log.

The supervisor (`Supervisor` in `container.py`) gets a permanent-failure state
for that exit status: it does not restart the gateway until the container
starts again, and the status reaches Light Studio, which shows "Hue bridge
can't start: the Hue runtime changed (<attribute>)". This supervisor change is
part of the first pull request. The pinned image passes the guard by
construction, because CI runs the same check.

### 3. Parity suite

- **Capture mode**, off by default: a validated `core.json` setting (no Light
  Studio toggle; it is set for one session through the NAS ops task) makes the
  gateway write request and response bodies to `state/hue-capture.jsonl`, with
  API keys, client keys, tokens and IP addresses replaced by placeholders, and a
  size limit. At the start of a capture it also writes a sanitized seed (light
  registry, rooms, room groups, scenes, Entertainment area) so the session can
  be reproduced. The owner runs one session with the Hue app and the Sync Box;
  the capture becomes fixtures, then capture mode is turned off.
- **Ids in fixtures** are normalized to role placeholders (`<light:play-left>`,
  `<scene:vapor-wave>`, …) and resolved against the seed at replay, so fixtures
  do not depend on the owner's uuid5 values.
- **Before the capture session**, the suite starts with synthetic fixtures
  built from the existing request logs (`bridge/evidence/iphone-requests.json`
  and others) and a synthetic seed; the owner capture then replaces or extends
  them. The capture session does not block the first parity pull request.
- **Fixtures** in `tests/golden/hue/`, one file per flow: pairing (link button
  and new user), resource listing, gallery scene recall, gradient Play and Stop,
  event stream after a light change, Entertainment configuration start and stop
  (control path only; DTLS frames are out of scope).
- **Replay** in the isolated CI job: start the bootstrap in the pinned image
  with seeded state, send each request in order, compare normalized responses
  (ids resolved through the seed, times and generated keys masked) and the
  resulting `lights`, `groups` and `scenes` state. A difference fails with the
  flow and the first differing field.

### 4. Identity snapshot

`state/hue-identity.json` (mode 0600; it holds client keys) keeps the bridge id,
the API users, the user-saved scenes, the room group ids and the Entertainment
area, in a project-defined schema (not raw diyHue YAML) that the bootstrap maps
back through the diyHue classes.

- It is a full mirror: after any successful write to those resources,
  including a `DELETE`, the gateway rewrites the whole snapshot, so a deleted
  user or scene leaves the snapshot too. It is also written at a clean shutdown.
- Restore is per resource file, not per entry: the bootstrap restores a
  resource only when its diyHue file is missing or empty. It never merges into
  a file that diyHue still has, so a deleted user key or scene cannot come back.
- First start on an existing install: no snapshot exists yet, so the bootstrap
  creates it from the current diyHue files before it serves requests.

A test removes the diyHue YAML files, restarts the bootstrap and checks that
the bridge id, users, scenes, room group ids and light `id_v2` values are
unchanged. A second test deletes a user and a scene, removes the YAML files,
restarts, and checks that neither comes back.

### 5. Refusals

Two stages, so that a client write we never recorded does not break the
owner's Hue app:

1. **Observe** (first release): every request to a route that is not
   `supported` passes to diyHue as today and is logged in `requests.jsonl` with
   `"unsupported": true`. Light Studio shows nothing new.
2. **Enforce**, switched on only after the owner capture session and a period
   of observe logs show which writes real clients send: those writes become
   `supported` (with evidence), and the remaining unsupported writes (`PUT`,
   `POST`, `DELETE`) get a Hue error (v1: an error list with type 3 or 4; v2:
   `errors` with HTTP 404 or 405) and do not reach diyHue. Reads outside the
   contract always pass through and are logged.

A test sends unsupported writes with enforcement on and checks that no light or
scene state changed, and that with enforcement off they are only logged.

### 6. Trying a new diyHue digest

A section in `bridge/README.md`: change the single digest, run the pre-push
hook and CI (guard, route and patch-point diff, parity replay), then a live
owner check on the NAS (pairing still valid, a gallery scene, Play/Stop, Sync),
and only then a release.

## Owner checks

At the end the owner checks on the NAS: the Hue app still sees the bridge
without pairing again, a gallery scene, gradient Play/Stop, and Sync with the
Sync Box. The capture session for the fixtures is a separate, earlier owner
session with capture mode on.

## Left to the builder

- How to establish the diyHue commit of the pinned image (for example from
  files in the image compared with upstream tags); `"unknown"` is acceptable.
- Exact normalization rules for the replay, and the fixture file format.
- How the supervisor reports the guard exit to Light Studio, within the
  existing status flow.
- The split into pull requests. My call: contract and guard first, then the
  identity snapshot, then capture mode with the parity suite, then refusals.
