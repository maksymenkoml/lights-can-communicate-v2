# Features and Homebridge migration scope

> **Historical record.** What was checked during the pilot in November 2026. The current list
> is the [feature status](../docs/status.md).

Status separates owner/physical acceptance, API observations, offline checks,
and work that has not been implemented. Current physical video acceptance covers the PS5 menu and an owner-launched
game. The owner reported that everything works great. The game title and
optical timing were not recorded.

| Capability | Status | Evidence or limit |
| --- | --- | --- |
| Official Hue iPhone pairing and test room | Owner accepted | Separate virtual Bridge identity and saved pairing |
| Static shared palette on six lights | Owner accepted | Two Govee, one monitor strip, three under-desk Play |
| Gallery Vapor wave, Play and Stop | Owner accepted | Smooth shared animation; other gallery scenes not individually accepted |
| Govee brightness calibration | Owner accepted | Both at 0.65 of scene brightness |
| Govee LAN zoned color | Owner accepted on both lamps | Correct bottom/middle/top pattern; batched reverse also accepted on left |
| Virtual Signe Gradient profiles | Owner accepted on left; API verified on both | Existing IDs retained; three scene points and three Entertainment anchors per Govee |
| Zoned Vapor wave Play | Owner accepted separately on both lamps | Multicolor gradient and smooth animation; current runtime uses explicit gradient mode |
| Eighteen-channel Sync with zoned Govee | Owner accepted on current PS5 content | Original native channel IDs retained; six logical lights; right uses a measured zoned packet limit |
| Zoned Sync Stop and scene return | Owner accepted | Both Govee return to smooth gradient Vapor wave with native strip/Play |
| Right zoned packet pacing | Measured and owner accepted | Separate 2-datagram/s gradient budget; legacy whole-color budget remains 10/s; no vendor-wide rate claim |
| Native Hue calibration | Owner accepted | Center Play 0.50; strip/other Play 1.00 |
| Native-only Sync priority and scene return | Owner accepted | Original path pauses our writes during foreign streaming |
| Actual Sync Box 8K video relay | Owner accepted in PS5 menu and game | Real v2 RGB input; two Govee LAN outputs plus native Hue DTLS relay |
| Video Stop returns to Vapor wave | Owner accepted | Native normal-mode/scene command readback also recorded |
| Right controller pacing | Implemented and menu accepted | Measured packet pressure; separate 10-command/s cap counts dimming and color together |
| Fresh-frame recovery after transport gap | Implemented and live observed | Fresh higher sequence resumes; explicit Stop retires session |
| Established DTLS pause and local fault recovery | Real Box transport/output verified | Four-second receiver pause expired video lease; fresh frames resumed output on the same handshake. Sixteen isolated lifecycle cases also passed in both channel modes; see RECOVERY.md |
| Host adapter restart during real Sync | Live observed | Existing source kept receiving; restarted host automatically reacquired ready native output |
| Virtual Bridge cold restart / Docker UDP publication | Idle guard activated; repeated real Start/Stop verified | Persistent Linux UDP bind retains delivery while inactive; localhost/LAN-self probes passed after both real Stops. Arbitrary external-proxy repair is not implemented; see evidence/restart-recovery.json |
| Play intent after cold restart | Activated and live telemetry verified | Six dynamic lights restored, IDs and already-On power preserved. Off replay, partial override, hold, cancellation and rejected requests covered in isolated tests; no new visual acceptance |
| Source starts while fixtures are Off | Offline verified; renewed live output incomplete | Same source waits for all four fresh native On/normal states, then starts without power writes or a source restart. Initial PS5 input was received while Off; the operator stopped that source before powering fixtures. See RECOVERY.md and evidence/renewed-sync-attempt.json |
| Native warmup and transient state recovery | Implemented and live exercised | No frame while native cache is stale; fresh owner off stays blocked |
| Discovery and changed IP recovery | Implemented, offline verified | Candidate identity receives read-only status probe before any route can authorize writes |
| Power ownership through existing Apple Home/Homebridge | NAS overlay installed; owner confirmed automatic Right Off; On API verified | Existing setter pauses zoned color before Off and grants after On; no local harness needed. The owner accepted current Left behavior; latest physical Right On and whole-Home scene execution are separate remaining acceptance gates. See ../homebridge-power/README.md |
| Native power confirmation and SDK color writer coordination | Installed on existing NAS plugin | Fresh identity-bound observations, bounded retries, serialized heartbeats, debounced writer drain and stale SDK callback fencing; 63 Node and 259 Python tests pass |
| Coordinator unavailable during existing Home Off/On | Live Home/NAS/native readback checked | Bounded pause preserved original Home power; resume retained both Off after Off and restored seven-zone animation after On. First recovery proof ordering was not captured live; it has offline coverage |
| Apple Home power state reflected in Hue | Agent verified actual iPhone UI | Home On/Off, Right On during Play, both Off during Play, scene recall with Right Off and Stop checked through Mirroring. Rechecked after native confirmation: both Home On/Off paths, Stop/Play and static scene recall with Right Off. Short background resume was interrupted by iPhone use and remains inconclusive. Hue-to-Home power commands are separate work |
| Left Home Off/readback reliability | Partial; bounded 4/s profile measured | FIFO removes concurrent replay failures. Uncapped Play still exceeded the confirmation window. Three later 4/s Off cases converged in 4.78–5.41 s; owner subsequently reported Left works as expected. See evidence/confirmed-power-live.json and evidence/iphone-confirmed-power-live.json |
| Hard adapter crash during real Sync | Live observed | SIGKILL left our native stream; new adapter reclaimed it and resumed the same Box session; old OpenSSL child disappeared |
| Coordinated right Govee Home Off/On | Local harness physically accepted; NAS automatic path API verified | Local harness: eight Off readbacks and owner-confirmed On. NAS: six fresh Off samples, then six On samples with seven zones and advancing video; visual confirmation pending |
| Older right LAN/Wi-Fi recovery | Physically exercised | Saved Wi-Fi reapplied; full power/controller restart restored scan/status; no factory reset |
| Third Govee and unrelated native Hue | Excluded | Fixed allowlist; discovery alone never enables output |
| PS5 gameplay | Owner accepted | Both Govee with Hue; game title not recorded |
| Xbox, HDR and refresh-rate combinations | Not separately tested | Do not infer complete coverage from one game |
| Optical latency and fully black frames | Not measured/accepted separately | Packet timing and black-without-power behavior have offline coverage |
| Owner off/on during our native video relay | Offline verified only | Fresh native off releases relay and requires source restart |
| Local setup UI and shared autosave | Implemented; owner confirmed layout migration | Simple schematic, 5 cm placement, atomic private server storage, offline retry and field-level concurrent edit merge |
| Live layout positions in zoned Sync | Measured with actual Sync Box | Temporarily co-located Govee produced equal seven-zone targets in 25/25 samples; restored positions produced different targets again; native channel mapping unchanged |
| Per-role brightness corrections from setup UI | Implemented, offline verified | Scene and video paths consume the same six-role layout; existing owner-accepted 0.65/0.50 defaults preserved; arbitrary slider values not separately visually accepted |
| Automatic discovery and real grid placements | Activated; API and automated DOM verified | Existing sole Govee listener plus paired-Hue GET catalog; explicit canonical selection/autosave/offline edits. A lamp placed in a room is connected; discovery alone connects nothing. Owner tab was not opened; see ../core/evidence/discovery-layout.json |
| Live zone colors and Sync status in setup grid | Implemented; offline verified, activation held | Shared emitted-output observer, calibrated zones, freshness/Off masking and source-aware status; synthetic DOM/API/source/archive checks passed. Owner sleep hold retained; no optical acceptance. See ../core/evidence/live-preview-offline.json |
| Applying arbitrary topology from setup UI | Not implemented | Current physical driver and native IDs remain pinned; zoned output is a separate explicit mode |
| Packaged Python adapter | Activated locally; transport/API verified | Reproducible artifact, strict version-one configuration, no-IO preflight and SIGTERM cleanup. Real scene/Sync/Stop coverage; pinned desk profile remains. See ../core/evidence/local-cutover.json |
| NAS service and own Homebridge package | Live | The core runs as the NAS compose project; the own Homebridge plugin holds HomeKit power (#9, #6) |

## What the Homebridge version must retain

- One source of scene/video priority, calibrated per-lamp output and measured
  per-device packet budgets.
- Stable virtual resource identity, room/scene persistence and pairing state.
- Exact device selection after discovery; no automatic control of newly found
  devices. Native Bridge discovery must not import unrelated lights or areas.
- Existing Apple Home power scenes and accessory identity. Adding duplicate
  HomeKit lights is not the migration strategy.
- Separate host-side native credentials, bounded queue/replay checks, cleanup
  of only our stream, and recovery after unavailable networks or restart.
- Operator configuration for roles/positions, scale, packet budget, native
  Bridge/area mapping and diagnostics, replacing hard-coded constants.
- NAS networking and service lifecycle validation, including Hue discovery,
  HTTPS identity and UDP Entertainment reachability.

Package publication, full NAS runtime migration and a replacement setup UI are separate
work. This document does not authorize a release or establish complete Hue API
compatibility.

## Pilot notes

These notes were in `bridge/README.md` during the pilot.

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

### Phase 1: simulated compatibility result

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
