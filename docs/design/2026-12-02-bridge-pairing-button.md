# Light Studio: pair with our bridge from a Bridge button

Owner decisions, 2026-12-02.

## Intent

The Hue app and the Hue Sync app (pairing a Sync Box) ask the user to press the link
button on our virtual Hue bridge. The only way to press it was the token-protected
gateway route `POST /probe/link`, so an owner could not pair without a developer.
Light Studio now has a control for it.

## Placement

- A small **Bridge** button (bridge icon and the word "Bridge") at the bottom right of
  the stage, directly left of the undo and redo group. It uses the look of the other
  bottom controls (the Objects chip, the Sync bar): same height, border, radius and
  shadow. On a phone the word is hidden and the icon stays.
- Nothing is added to the Objects panel.

## Behaviour

- Click the button to open a small card above it, anchored to its right edge. The card
  is a compact list: the bridge name with its LAN address in muted small text below
  (no icon), then one row per connection in one row style, an icon, a name, and a
  status or action on the right. No section labels and no sentences. The first row,
  **Hue app, Sync Box**, has a small secondary button **Link button**; the second is
  Apple Home (below).
- The copy follows what the Hue and Hue Sync apps ask for: they show a waiting screen,
  "Press the button on the bridge", keep polling and close it on their own once the
  link button is pressed, so the owner has no other step.
- The explanation ("Press it when the Hue app or Sync Box asks you to press the button
  on the bridge.") is the Link button's tooltip and `aria-description`, not visible text.
- The Link button opens the 30-second window. While it is open, the Bridge button shows
  the countdown (`0:27`) and is highlighted, and the Link button reads `Pressed · 0:27`
  and is highlighted. Pressing it again extends the window to a fresh 30 s. When the
  countdown ends the Link button returns to "Link button" and the Bridge button to its
  word.
- The card closes on Esc (focus returns to the button), on an outside click and on a
  second click of the Bridge button. Closing the card does not close the window.
- Errors show in the card, in its own words: the gateway does not answer ("The bridge
  did not answer. Try again in a moment."), the token is missing or refused ("Light
  Studio has no access to the bridge's link button. Restart the core and try again.").
- A reload inside the window shows the countdown at once: the page reads the state
  when it loads and again when the card opens.
- The countdown runs on the page's own clock from the seconds left in the answer, so a
  server clock that differs from the browser's does not matter.

## Apple Home in the card

Apple Home is a connection of our bridge, not an object in the room, so it moved from
the Objects panel into the Bridge card, as the second row with its state on the right
(Added, Not added, Through Homebridge, Moving, Off, Not running). Added is only the
status. In the other states what the owner needs shows compactly under the row: the
QR code and setup code with "Scan it in the Home app"; the move hint with Add as new
and Move from Homebridge (the hidden `#ah-file` input is unchanged); the move hint
while Moving; the reason for Off and Not running; and refusals (`AH_ERRORS`). The API
calls and the polling are unchanged. Objects keeps lamps, furniture, found lamps, the
Hue bridge and the Sync Box.

- When Apple Home needs the owner (any state but Added and Off) the Bridge button shows
  a small attention dot and the tooltip and screen-reader text say "Apple Home needs
  setup". The card does not open by itself.
- The card is 280 px wide and scrolls inside when the screen is short (a phone), so the
  QR code stays readable.
- The Disconnect warning (`disconnectSub`, `inAppleHome`) reads the same state and is
  unchanged.

## API

Both routes follow the Sync Box and Hue bridge routes: local origin only, JSON, empty
object body for the write.

- `GET /api/bridge` returns `{name, ip, pairing_until, now}`. The name comes from the
  gateway's `GET /probe/status`; the LAN address is `gateway.lan_ip` of the service
  configuration, passed by the core to Light Studio. `pairing_until` is epoch seconds
  or `null`; `now` is the server clock. 503 `{"reason": "unavailable"}` when the
  gateway does not answer, still with `ip`, `pairing_until` and `now`, so an open
  window keeps counting down.
- `POST /api/bridge/pairing` presses the link button through the gateway's
  `POST /probe/link` with the probe token and returns `{pairing_until, now}`; the card
  keeps the name and address from its read. A read sent before a press does not change
  the window the press opened. 503 with `reason` `token` or `unavailable`; no window is recorded
  on a failure.

## Token and state

- The probe token is read from `probe-token` in the state directory the gateway also
  uses (`CONFIG_PATH`); Light Studio already has that directory. It is sent only to the
  gateway on the loopback and never returned, logged or put in an error text.
- The gateway does not report its link button, so Light Studio keeps the end of the
  window it opened in memory. A restart of Light Studio inside the 30 seconds loses the
  countdown; the window itself still closes on time in the gateway.
