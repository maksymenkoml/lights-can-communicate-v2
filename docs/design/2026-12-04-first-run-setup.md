# Light Studio: first-run setup

Issue #59. The owner chose a card in the room on 2026-12-04, tried it, and then asked for
one window: the card sent the eye to other panels.

## Intent

A new owner opens Light Studio and sees an empty room. Everything needed to set it up
exists, but in different panels and with no order. One window leads through it. The owner
password (#53) is postponed and is not a step.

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

1. **One window, one step at a time (chosen after trying 2).** Everything happens in the
   window. It repeats a part of the Bridge card and of Objects, but shows only once.
2. A card in the room that opens the panel for each step. No second place for the same
   settings, but the owner has to find the panel that opened.

## The window

- It first asks **What do you have?**: Philips Hue lamps, Hue Sync Box, Govee lamps and,
  with Govee lamps, Apple Home (our HomeKit bridge has only those). Only the steps for the
  chosen ones follow. Lamps is a step for an owner of Hue or Govee lamps; the Hue app is one
  for an owner of Hue lamps or a Sync Box.
- It shows one step: its title, its number, what to do and **Skip**. The back arrow returns
  to the last unfinished step, or to the question. The rest of the page waits.
- A step moves on by itself from the real state. Lamps moves on with **Continue**.
- The last page lists what is connected, with a **Done** button. The window does not come
  back.

| Step | In the window | Finished when |
| --- | --- | --- |
| Hue bridge | the bridges on the network, then its button | the bridge is paired or configured |
| Lamps | the found lamps with **Add** | the owner continues |
| Hue app | what to do in the app, and the Link button | a Hue app is paired with our bridge |
| Sync Box | the boxes on the network, its button, then the Link button | the box is connected to Light Studio and paired with our bridge |
| Apple Home | the code to scan | Apple Home has the lamps |

Before a button press on a device, the window says what to do there, and the owner confirms
that they are going. Only then does the minute for it start.

An added lamp gets a free place along the wall, and the owner drags it later. The core
restarts for each new lamp, so they connect one after another.

Apple Home is not a step when HomeKit power is off.

Choosing a Sync Box adds a display when the room has none and puts the box in this room.

The physical Hue bridge moved from Objects to the Bridge card (owner, 2026-12-04): that
is where one looks for it.

## State

- `state/setup.json` keeps `closed`, the answers and the skipped steps, so every browser shows the
  same window. Light Studio creates it at start when it is missing: open on a fresh install
  (no saved layout and no connected lamp), closed on any other. An existing owner never
  sees the window.
- `GET /api/setup` returns `open`, `have`, `skipped` and two booleans: a Hue app and a Sync Box
  are paired with our bridge, or `null` while the bridge does not answer. They come from the
  client names in the gateway's
  `/probe/status` (`Hue#…`, `HueSyncBox#…`). The names stay on the server.
- `POST /api/setup` saves the answers or the skipped steps, or closes the window, with the
  checks of the other writes.
- The steps call only existing routes. Nothing recreates an identity, a pairing or a
  credential.

## Documentation

The README install steps lead to the window. The outdated Apple Home step and the rollback
step, which does not cover a newer layout version, are corrected. The rest of #18 stays
in #18.

## Verification

Server tests for the fresh room, the Sync Box in no room, `setup.json` on fresh and
existing installs, and `/api/setup`. Page tests for the order, skipping and finished
states. A browser run from an empty state folder to **Ready**. The owner tries a NAS
build before anything is pushed. On the owner's NAS the window must not appear.
