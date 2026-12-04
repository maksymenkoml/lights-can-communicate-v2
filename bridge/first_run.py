"""The first-run setup card of Light Studio (#59): what the owner has and skips.

``setup.json`` is created once, when Light Studio first starts. Only a fresh install
gets an open card; an owner who upgrades never sees it.
"""

import json
import threading
from pathlib import Path

from rooms import _write_json

STEPS = ("hue", "lamps", "home", "app", "box")
DEVICES = ("govee", "hue", "box", "home")


def _known(value, names):
    return isinstance(value, list) and all(name in names for name in value)


class FirstRun:
    def __init__(self, path, fresh):
        """``fresh()`` tells whether this is a fresh install; asked only without a file."""
        self.path = Path(path)
        self.lock = threading.Lock()
        if not self.path.exists():
            _write_json(self.path, {"closed": not fresh(), "have": None, "skipped": []})

    def read(self):
        """``{"open", "have", "skipped"}``; without a readable file the card stays closed.

        ``have`` is None until the owner says what they have."""
        try:
            data = json.loads(self.path.read_text())
            have = data.get("have")
            return {"open": data["closed"] is False,
                    "have": have if _known(have, DEVICES) else None,
                    "skipped": [step for step in STEPS if step in data["skipped"]]}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {"open": False, "have": None, "skipped": []}

    def change(self, data):
        """Save ``{"have": [...]}``, ``{"skipped": [...]}`` or ``{"closed": true}``, else
        raise ValueError."""
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        with self.lock:
            card = self.read()
            if data == {"closed": True}:
                card["open"] = False
            elif set(data) == {"have"} and _known(data["have"], DEVICES) \
                    or set(data) == {"skipped"} and _known(data["skipped"], STEPS):
                card.update(data)
            else:
                raise ValueError("Expected the devices, the skipped steps or closed")
            _write_json(self.path, {"closed": not card.pop("open"), **card})
