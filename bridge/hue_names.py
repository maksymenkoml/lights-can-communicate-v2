"""Display names of the virtual Hue bridge and its resources.

Names are display-only: the Hue app and the Sync Box refer to resources by ID,
so renaming never affects pairing. Early builds created resources with test
markers; those exact names are replaced on start, while any name the owner
chose in the Hue app is left alone.
"""

from lamp_names import HUE_LIMIT, clean_name
from virtual_lights import default_name

BRIDGE_NAME = "Lights Can Communicate v2"
ROOM_NAME = "Office"
AREA_NAME = "Desk Sync"
MONITOR_NAME = "Hue Monitor"


def govee_name(side):
    return f"Govee {side}"


def hue_play_name(side):
    return f"Hue Play {side}"


# The diyHue default for a new bridge and the names earlier builds forced.
LEGACY_BRIDGE_NAMES = frozenset({
    "DiyHue Bridge", "Smart Lighting Probe", "Lights Can Communicate v2 Probe",
})

LEGACY_NAMES = {
    "lights": {
        "Govee Left TEST": govee_name("Left"),
        "Govee Right TEST": govee_name("Right"),
        "Hue Monitor PROXY": MONITOR_NAME,
        **{f"Hue Play {side} PROXY": hue_play_name(side)
           for side in ("Left", "Center", "Right")},
    },
    "groups": {"Probe Office TEST": ROOM_NAME, "Desk Sync PILOT": AREA_NAME},
    "scenes": {"Probe Violet Amber TEST": "Violet Amber"},
}


def rename_legacy(config):
    """Replace default and exact legacy test names in place."""
    settings = config.get("config", {})
    if settings.get("name") in LEGACY_BRIDGE_NAMES:
        settings["name"] = BRIDGE_NAME
    for section, names in LEGACY_NAMES.items():
        for resource in config.get(section, {}).values():
            replacement = names.get(getattr(resource, "name", None))
            if replacement is not None:
                resource.name = replacement


# Registry light id behind each migrated virtual light slot (see ``BridgeOutput.slots``).
SLOT_ROLES = {"1": "govee-left", "2": "govee-right", "3": "hue-monitor",
              "4": "play-left", "5": "play-center", "6": "play-right"}


def project_default_names(items=()):
    """Every name this project ever gave a virtual light before an owner named it.

    ``items`` are the registry lights of the current slots (``virtual_lights.plan``
    and ``hue_plan``); their generated names are included.
    """
    names = {MONITOR_NAME, *(govee_name(side) for side in ("Left", "Right")),
             *(hue_play_name(side) for side in ("Left", "Center", "Right"))}
    names.update(LEGACY_NAMES["lights"])
    names.update(LEGACY_NAMES["lights"].values())
    names.update(default_name(item) for item in items)
    return frozenset(names)


class OwnerNames:
    """Keep the virtual lights' names and the core name store the same, both ways.

    ``store`` is a ``LampNames``; ``slots`` maps slot ids to the store's light keys and
    ``limits`` maps slot ids to the longest name the lamp takes. ``lights`` maps slot
    ids to diyHue lights; a diyHue light keeps one name that serves the v1 ``name``
    and the v2 ``metadata.name``, and the Hue app takes at most ``HUE_LIMIT``
    characters, so a longer store name shows cut. Resource IDs never change.

    For each slot, N is the light's name, A the name this object last applied or saw
    and S the store's name:

    1. At the first call (A unknown), a Hue light whose N is not one of
       ``default_names`` gives the store N when the store has no name for it or only
       a seeded one (a name the physical bridge handed over because the lamp had none),
       so the owner's earlier Hue app name is not lost. The store decides that under
       its lock (``LampNames.adopt``): a name stored since the read wins and goes on
       with rule 3. A Govee light never does: with no store name it only records N as A.
    2. Later, N different from A and from the cut S is a rename in the Hue app: the
       store takes it.
    3. A store name that is not N renames the light, which is also how a name
       from Light Studio or Apple Home arrives.

    ``save`` persists the bridge configuration and ``publish`` announces the renamed
    lights to the Hue app (skipped with ``announce=False`` at start); both run once
    per apply. A store that cannot be read or written leaves the slot as it was, so
    the next call tries again, and never stops the other slots.
    """

    def __init__(self, lights, slots, store, limits, default_names, save=lambda: None,
                 publish=lambda lights: None):
        self.lights, self.slots, self.store = lights, slots, store
        self.limits, self.default_names = limits, frozenset(default_names)
        self.save, self.publish = save, publish
        self.applied = {}

    def apply(self, announce=True):
        """Sync the lights with the store; return the slot ids that were renamed."""
        renamed = []
        for slot, role in self.slots.items():
            lamp = self.lights.get(slot)
            if lamp is None:
                continue
            try:
                if self._sync(slot, role, lamp):
                    renamed.append(slot)
            except (OSError, ValueError):
                continue
        if renamed:
            self.save()
            if announce:
                self.publish([self.lights[slot] for slot in renamed])
        return renamed

    def _sync(self, slot, role, lamp):
        limit = self.limits.get(slot, HUE_LIMIT)
        shown = lamp.name
        entry = self.store.entry(role) or {}
        stored = entry.get("name")
        known = slot in self.applied
        # Only a Hue lamp takes its virtual name into the store at the first call: a
        # Govee name on the virtual bridge may be older than the Apple Home name.
        first = (not known and limit == HUE_LIMIT and shown not in self.default_names
                 and (stored is None or (entry.get("seeded") and stored[:HUE_LIMIT] != shown)))
        renamed = (known and shown != self.applied[slot]
                   and (stored is None or shown != stored[:HUE_LIMIT]))
        name = clean_name(shown, limit) if first or renamed else None
        if name is not None:
            if renamed:
                self.store.set(role, name, "virtual", limit)
                stored = name
            elif self.store.adopt(role, name, "virtual", limit):
                stored = name
            else:
                # A name stored since the read above (Light Studio, Apple Home) is kept
                # and renames the light (rule 3).
                stored = (self.store.entry(role) or {}).get("name")
        if stored is not None and stored[:HUE_LIMIT] != shown:
            lamp.name = self.applied[slot] = stored[:HUE_LIMIT]
            return True
        self.applied[slot] = shown
        return False
