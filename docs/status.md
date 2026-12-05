# Feature status

What works in version 1.5.0 and how it was checked.

- **Automated tests** run before every push and in CI, without real lamps.
- **Real devices** is what the owner of this project checked at home, with H6076 floor
  lamps, Hue lamps and a Hue Sync Box 8K. Other models can behave differently.

| Feature | Automated tests | Real devices | Limits |
| --- | --- | --- | --- |
| Install and update as a container | Yes | Synology NAS, updated from earlier versions | A new install with real devices is not checked |
| First setup in Light Studio | Yes | No | Checked in a browser with simulated devices |
| Scenes from the Hue app, with Play and Stop | Yes | Yes | Of the gallery scenes, only Vapor wave was checked on its own |
| Colour zones of a Govee lamp | Yes | H6076 | Any other Govee model has one colour for the whole lamp |
| Sync with the Hue Sync Box | Yes | PS5 menu and game | Xbox, HDR and other refresh rates are not checked, and the delay is not measured (#14) |
| Sync starts again after a restart of the core | Yes | Yes | It can take ten minutes. An owner's Off and another app's stream during it are not checked (#10) |
| Adding or removing a Hue lamp during Sync | Yes | No | #13 |
| Govee lamps in Apple Home | Yes | Yes | Hue lamps reach Apple Home through your Hue Bridge (#118) |
| Power during scenes and Sync | Yes | Partly | #12 |
| "Off during Sync" for a lamp | Yes | Before the move to the built-in HomeKit bridge | #42 |
| One lamp name everywhere | Yes | Yes | The name of a Hue lamp does not reach Apple Home (#118) |
| Light placement shared with the Hue app | Yes | Yes | |
| Rooms, furniture and depth in Light Studio | Yes | Yes | |
| Colour calibration of a Govee lamp | Yes | Yes | |
| Password for Light Studio | | | Not implemented (#53): anyone on the home network can open it |
