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
  shows the bridge name and its LAN address, one line of copy ("Press it when the Hue
  app or Sync Box asks you to press the button on the bridge.") and the primary button
  **Press link button**.
- The copy follows what the Hue and Hue Sync apps ask for: they show a waiting screen,
  "Press the button on the bridge", keep polling and close it on their own once the
  link button is pressed, so the owner has no other step.
- Press link button opens the 30-second window. While it is open, the Bridge button
  shows the countdown (`0:27`) and is highlighted, and the card button reads
  `Link button pressed · 0:27`. Pressing it again extends the window to a fresh 30 s.
  When the countdown ends the card button returns to "Press link button" and the Bridge
  button to its word.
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

Apple Home is a connection of our bridge, not an object in the room, so its section
moved from the Objects panel into the Bridge card. The card has the bridge name and
address, then **Hue app and Sync Box** (the link-button line, button and countdown),
then **Apple Home** with its state on the right (Added, Not added, Through Homebridge,
Moving, Off, Not running). The body of every state, the QR code and setup code, the
Add as new and Move from Homebridge actions, the hidden `#ah-file` input, the errors,
the polling and the copy are the same as they were in Objects; only the place changed.
Objects keeps lamps, furniture, found lamps, the Hue bridge and the Sync Box.

- When Apple Home needs the owner (any state but Added and Off) the Bridge button shows
  a small attention dot and the tooltip and screen-reader text say "Apple Home needs
  setup". The card does not open by itself.
- The card is 320 px wide and scrolls inside when the screen is short (a phone), so the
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
  gateway does not answer.
- `POST /api/bridge/pairing` presses the link button through the gateway's
  `POST /probe/link` with the probe token and returns the same answer with the new
  `pairing_until`. 503 with `reason` `token` or `unavailable`; no window is recorded
  on a failure.

## Token and state

- The probe token is read from `probe-token` in the state directory the gateway also
  uses (`CONFIG_PATH`); Light Studio already has that directory. It is sent only to the
  gateway on the loopback and never returned, logged or put in an error text.
- The gateway does not report its link button, so Light Studio keeps the end of the
  window it opened in memory. A restart of Light Studio inside the 30 seconds loses the
  countdown; the window itself still closes on time in the gateway.
