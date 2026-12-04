# Light Studio: first-run setup

Issue #59. The owner chose the card in the room on 2026-12-04.

## Intent

A new owner opens Light Studio and sees an empty room. Everything needed to set it up
exists, but in different panels and with no order. A **Get started** card leads through
it. The owner password (#53) is postponed and is not a step.

## A fresh install cannot save its room

Found while preparing this design, with a server on an empty state folder:

- `GET /api/rooms` gives the first room the name `null`. The page refuses that answer,
  treats the server as offline and never saves.
- The first room holds the Sync Box from the start, so the server refuses (`no_screen`)
  every layout without a display.

Without a saved layout and a room index, the first room is therefore named "Office" and
the Sync Box is in no room. The Sync Box step puts it in one. An install with a saved
layout does not change.

## Approaches

1. **A card in the room (chosen).** Each step opens the panel that already does the job,
   and lamps go to their places at once. No second place for the same settings.
2. A full-screen guide with its own page per step. It repeats the existing panels, and
   the owner places the lamps only after all steps.

## The card

- It first asks **What do you have?**: Philips Hue lamps, Hue Sync Box, Govee lamps
  and, with Govee lamps, Apple Home (owner, 2026-12-04): our HomeKit bridge has only those. Only the steps for the chosen ones follow. Lamps is always a
  step; the Hue app is one for an owner of Hue lamps or a Sync Box. A back arrow changes
  the answers.
- It is under the room switcher, 300 px wide: the title, the number of finished steps and
  the steps in order. The current step shows one line of help, its action and **Skip**.
- A click on a skipped or later step makes it current. A step marks itself finished from
  the real state, also when the owner did it in another panel.
- It replaces "No lamps in the room". It hides while a lamp is being placed and while an
  object's card is open. On a phone it shows the title and the current step only, and
  hides while a panel is open.
- When no step is left it says **Ready** with a **Done** button, and does not come back.

| Step | Action | Finished when |
| --- | --- | --- |
| Hue bridge | Bridge card, search for the bridge | the bridge is paired or configured |
| Lamps | Objects, found lamps | a lamp is connected |
| Hue app | Bridge card, Link button | a Hue app is paired with our bridge |
| Sync Box | see below | the box is connected to Light Studio and paired with our bridge |
| Apple Home | Bridge card with the code | Apple Home has the lamps |

Apple Home is not a step when HomeKit power is off.

The Sync Box step has two parts under one step. **Connect** adds a display when the room
has none, puts the Sync Box in this room and opens the existing connect card. Then
**Link** opens the Bridge card for the moment when the Hue app asks for the bridge button.

The physical Hue bridge moved from Objects to the Bridge card (owner, 2026-12-04): that
is where one looks for it.

## State

- `state/setup.json` keeps `closed`, the answers and the skipped steps, so every browser shows the
  same card. Light Studio creates it at start when it is missing: open on a fresh install
  (no saved layout and no connected lamp), closed on any other. An existing owner never
  sees the card.
- `GET /api/setup` returns `open`, `have`, `skipped` and two booleans: a Hue app and a Sync Box
  are paired with our bridge. They come from the client names in the gateway's
  `/probe/status` (`Hue#…`, `HueSyncBox#…`). The names stay on the server.
- `POST /api/setup` saves the answers or the skipped steps, or closes the card, with the checks of the
  other writes.
- The steps call only existing routes. Nothing recreates an identity, a pairing or a
  credential.

## Documentation

The README install steps lead to the card. The outdated Apple Home step and the rollback
step, which does not cover a newer layout version, are corrected. The rest of #18 stays
in #18.

## Verification

Server tests for the fresh room, the Sync Box in no room, `setup.json` on fresh and
existing installs, and `/api/setup`. Page tests for the order, skipping and finished
states. A browser run from an empty state folder to **Ready**. The owner tries a NAS
build before anything is pushed. On the owner's NAS the card must not appear.
