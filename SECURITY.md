# Security

## Supported versions

Security fixes go into the latest release. Update to it before you report a problem.

## Report a vulnerability

Report it privately: open the **Security** tab of this repository and select
**Report a vulnerability**. Do not open a public issue for a vulnerability.

Include:

- the version and how the core is installed (Synology NAS or another Linux host);
- the steps to reproduce;
- what an attacker can do with it.

Before you attach a log, remove the Apple Home setup code, keys and tokens from it.

## Security model

The core is made for a home network that you trust.

- Light Studio and its API on port 19881 have no password. Anyone who can reach that
  port can change the lamps and the connections. Do not make it reachable from the
  internet.
- The virtual Hue bridge accepts a new app or Sync Box only after **Link button** is
  pressed in Light Studio, as a Hue Bridge does after its button is pressed.
- The `data` folder holds the keys of your Hue Bridge, the Sync Box, the Hue app and
  Apple Home. Keep it private, also in backups.
- The core needs no internet access while it runs. [What leaves your LAN](README.md#what-leaves-your-lan)
  lists every connection it makes.

## Scope

In scope: the code in this repository and the published container image.

The image also carries diyHue, Homebridge and Node.js (see [NOTICE](NOTICE)). Report
a problem in them to their projects. Tell us too when the image needs a newer version.
