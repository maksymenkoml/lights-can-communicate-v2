# A lamp in a room is a connected lamp

Status: approved by the owner 2026-12-09.

## Why

Placing a found lamp asked "Connect <name>?". The owner tested it with a new
Govee H60B0 and could not tell what connecting is for, what happens without it,
or why Sync and the Sync Box were mentioned when they only wanted Apple Home.
The owner has no use for a lamp that is drawn in a room but not connected.

## Behaviour

- Placing a found lamp in a room connects it. There is no prompt.
- Removing a lamp from a room disconnects it. There is no separate Connected
  switch in the lamp card. This includes the six migrated lamps; Apple Home then
  shows a removed migrated lamp as not responding.
- Moving a lamp to another room keeps it connected.
- Undo of a placement disconnects the lamp; undo of a removal connects it again.
- A layout row that is in a room but not connected (left by the earlier
  behaviour) is connected when Light Studio opens.
- While a lamp connects or disconnects, its label shows "Connecting…" or
  "Disconnecting…". When a connection fails, the lamp leaves the room and a
  toast gives the reason in words. When a disconnection fails, the lamp stays
  and the toast gives the reason.
- During Sync, Light Studio pauses Sync itself: it stops Sync, makes the change,
  waits until the core is ready and starts Sync again. The label says
  "Pausing Sync…" while this runs. Several changes made close together share
  one pause.

## Non-goals

- No drawing-only lamps and no "Not now".
- No new text about what connecting gives: the owner does not see the word
  "connect" in the normal flow.

## Approaches

1. **The Light Studio server runs the change, Sync pause included (chosen).**
   One queue in the server stops Sync when it is active, sends each enroll or
   remove to the adapter, waits for the core, and starts Sync again. The change
   finishes even if the page closes, so Sync is never left off by a closed tab.
2. **The page runs the sequence.** The page would call stop Sync, enroll, poll
   and start Sync. A closed or reloaded page in the middle leaves Sync off.
3. **Refuse changes during Sync.** Simplest, but the owner chose that Light
   Studio does the pause itself.

## Constraints

- Stop Sync before the core restarts and start it only after the core is ready;
  a Sync Box that loses its stream ignores Starts for several minutes.
- Restore Sync only if it was active before the pause.
- Discovery still never enrolls a light by itself: only a lamp the owner put in
  a room is connected.

## Left to the builder

- The queue's status fields in `/api/live` or a new read, and the exact
  refusal reasons shown in toasts.
- How the page batches undo steps with the server queue.
