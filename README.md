# Lights Can Communicate v2

Govee and Philips Hue lamps in one room, with shared scenes and Sync. The core runs in
one container on a computer at home, for example a Synology NAS. To the Hue app and the
Hue Sync Box it looks like one Hue bridge with all the lamps.

![Light Studio in the Sync view: a colour-wheel demo picture on the monitor and the colours that Sync would send to the two Govee floor lamps and the monitor strip](docs/images/light-studio.png)

*Light Studio, the page where you place and set up the lamps. The picture shows demo
colours without connected lamps.*

## Where to do what

| To do this | Use |
| --- | --- |
| Choose a scene, play or stop it | The Hue app |
| Start or stop Sync | The Sync bar at the bottom of Light Studio, or the Hue app |
| Switch a lamp on or off | Apple Home, the Hue app, or the lamp's card in Light Studio |
| Add, place, rename or calibrate a lamp | Light Studio |
| Connect a Hue app, a Sync Box, your Hue Bridge or Apple Home | **Bridge** in Light Studio |

A scene never switches a lamp on or off.

Three bridges have similar names:

- **The virtual Hue bridge** is part of the core. The Hue app and the Sync Box connect to
  it to control all the lamps.
- **Your Hue Bridge** is the device from Philips. The core controls your Hue lamps through
  it. Apple Home gets the Hue lamps from it too.
- **The HomeKit bridge** is part of the core. It puts the Govee lamps in Apple Home.

## What you need

- A computer that is always on: Linux with Docker, amd64 or arm64. A Synology
  NAS with Container Manager works.
- A free address on your home network, outside the router's DHCP range.
- For Govee lamps: **LAN Control** switched on for each lamp in the Govee Home app.
- For Hue lamps: a Hue Bridge.
- For Apple Home: an iPhone with the Home app.

## Install on a Synology NAS

You need DSM 7.2 with Container Manager, a free address on your home network
outside the router's DHCP range, and the address of your router.

1. In File Station, create a folder, for example `docker/lights-can-communicate-v2`.
2. In Container Manager, open **Project > Create**. Name it
   `lights-can-communicate-v2`, choose that folder, select
   **Create docker-compose.yml** and paste
   [deploy/synology/compose.yaml](deploy/synology/compose.yaml).
3. Change the values marked `CHANGE`: the release version, `CORE_ADDRESS` (twice),
   the network interface, your network and router, the time zone and, in
   `STUDIO_HOSTS`, the NAS address you open Light Studio with.
4. Select **Next** and **Done**. Container Manager downloads the image and starts
   the core.
5. Open Light Studio at `http://<NAS address>:19881`.
6. Light Studio asks what you have and connects it step by step.

The first start creates the configuration, the internal credentials and the
identities of the virtual Hue bridge and the HomeKit bridge in the `data` folder
next to the project file. Keep that folder: it holds the pairings and all
settings.

## Install on another Linux host

Any always-on Linux computer with Docker Compose works, amd64 or arm64, connected
to the home network by cable: the core gets its own address on the network
(macvlan), which most Wi-Fi connections do not pass.

1. Create a folder and save [deploy/synology/compose.yaml](deploy/synology/compose.yaml)
   in it as `compose.yaml`.
2. Change the values marked `CHANGE`. `parent` is the host's network interface, for
   example `eth0` (`ip route show default` shows it after `dev`). `STUDIO_HOSTS` is the address you
   open Light Studio with.
3. Run `docker compose up -d` in that folder.
4. Open Light Studio at `http://<host address>:19881` and follow the setup.

To update or roll back, change the version in the `image:` line and run
`docker compose up -d` again.

## Update, roll back and back up

**Update:** open the project and select **Stop** (the YAML is read-only while
the project runs). In **YAML Configurations**, change the version at the end of
the `image:` line, select **Save**, then **Build and start the project**. Before it
starts a different version, the core copies its configuration and state to
`data/backups/`. It keeps the newest five copies.

**Roll back:** set the previous version the same way. A version before 1.4.0 cannot
read newer layouts: while the project is stopped, also copy `rooms.json` and the
`rooms` folder to `data/state` from the backup made before the update.

**Back up:** stop the project, copy the whole `data` folder in File Station with an
administrator account, and start the project again. To restore, stop the project, put the
copy back and start the version that made it. Never run two copies at the same time: both
would be the same bridge.

**Keep `data` private.** It holds the keys of your Hue Bridge, the Sync Box, the Hue app
and Apple Home. Light Studio has no password, so anyone on your home network can open it.
Do not make it reachable from the internet.

### Move from the Homebridge plugin

An install that put the Govee lamps in
Apple Home through the Homebridge plugin keeps them, with their rooms, scenes and
automations. In the Homebridge UI, open **Settings > Backup** and download a
backup. In Light Studio, open **Bridge** and, under **Apple Home**, choose **Move from
Homebridge** and the backup file. Then remove the plugin from Homebridge. The
built-in bridge starts a minute after the plugin stops, with the same identity, so
Apple Home needs no new setup.

## What leaves your LAN

Nothing while the core runs. It needs no account and no cloud service, and it sends
no telemetry. The only internet traffic is the image download when you install or
update: Container Manager or Docker pulls it from `ghcr.io`.

The core is built on diyHue. diyHue has an online discovery service, remote access
and update checks; the core switches all of them off, so the Hue app's **Check for
updates** never reaches the internet either.

On the home network the core talks only to private addresses:

| With | How |
| --- | --- |
| Govee lamps | The Govee LAN API: UDP 4001 to search, 4002 for answers, 4003 for commands |
| Your Hue Bridge | HTTPS, and Entertainment streaming on UDP 2100 |
| The Sync Box | HTTPS, to start and stop Sync |
| The Hue app and the Sync Box | They connect to the virtual Hue bridge: HTTP 80, HTTPS 443 and Entertainment on UDP 2100. They find it through SSDP and mDNS |
| Apple Home | HomeKit on TCP 51826. Apple Home finds it through mDNS |
| Light Studio | HTTP 19881, from a browser on your network |

The Hue app and the Home app keep their own cloud features. That traffic goes between
your phone and Philips or Apple, not through the core.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Light Studio does not open | Check that the project runs and that `STUDIO_HOSTS` has the address you open |
| A Govee lamp is not found | Switch on LAN Control for it in the Govee Home app. The lamp and the core must be on the same network |
| The Hue app or the Sync Box asks for the button on the bridge | In Light Studio, open **Bridge** and press **Link button** |
| Sync stops after an update | Wait: Light Studio starts Sync again by itself, which can take ten minutes. If it says "Sync did not come back", stop Sync and start it again |
| "Hue bridge can't start" in the Sync bar | Point at the message to see the reason. [bridge/README.md](bridge/README.md) explains it |
| The Govee lamps do not answer in Apple Home | Open **Bridge**: the **Apple Home** row says what is wrong |

The log of the container is in Container Manager. It can show the Apple Home setup code:
remove the code before you share the log.

## Documentation

- [Feature status](docs/status.md): what works, how it was checked and what is missing.
- [Light Studio](studio/README.md), [the core](core/README.md),
  [the virtual Hue bridge](bridge/README.md) and [the HomeKit plugin](homebridge/README.md):
  how each part works, for developers.
- `docs/design/`: the design of each change on the day it was made. Later changes can
  replace it.
- Historical, not needed for an installation: the [palette command line](archive/palette-cli/README.md),
  the [animation measurements](archive/smoothing/README.md), the
  [Homebridge power overlay](homebridge-power/README.md) and the pilot records
  [LIVE_ADAPTER](bridge/LIVE_ADAPTER.md), [ENTERTAINMENT](bridge/ENTERTAINMENT.md) and
  [FEATURES](bridge/FEATURES.md).

## License

Lights Can Communicate v2 is licensed under the [Apache License 2.0](LICENSE).
A few vendored files and the third-party software in the container image keep
their own licenses, listed in [NOTICE](NOTICE).

Philips Hue, Hue Sync, Govee, Apple Home and HomeKit are trademarks of their
respective owners. This project is not affiliated with, endorsed by or sponsored
by Signify, Philips, Govee or Apple.

## Development

Use a feature branch; `main`/`master` are read-only for development. Only the owner
merges PRs. Shared coding-agent instructions are in [AGENTS.md](AGENTS.md), with
entry points for Claude Code, Gemini CLI and GitHub Copilot. Cursor/Codex can read
the root instructions directly.

Install Python 3.10+, Node.js 24+ and [uv](https://docs.astral.sh/uv/), then run:

```sh
sh scripts/setup-dev.sh
```

This prepares the pinned development-only Ruff tool and installs tracked Git
hooks. Pre-commit checks the staged snapshot, leaving unstaged edits untouched.
Pre-push runs the full lint/test/archive suite and rejects protected destination
refs, including `git push origin HEAD:main`. To run it manually on a feature branch:

```sh
sh .githooks/pre-push </dev/null
```

GitHub Actions runs offline contracts for PRs and main updates, plus the pinned
diyHue integration image with networking disabled. No runtime credentials or
physical devices are required. Dependabot checks Actions, development requirements,
the Homebridge runtime and the Node image. The diyHue image is updated by hand, see
`bridge/README.md`. Local hooks require setup in each clone and can be changed
by a repository administrator; they do not replace hosted branch protection.

Protocol references: [Govee LAN API](https://app-h5.govee.com/user-manual/wlan-guide),
[Hue API V2](https://developers.meethue.com/new-hue-api/).
