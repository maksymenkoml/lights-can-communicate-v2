"""The first-run setup card of Light Studio (#59): open or closed, and the skipped steps.

``setup.json`` is created once, when Light Studio first starts. Only a fresh install
gets an open card; an owner who upgrades never sees it.
"""

import json
import threading
from pathlib import Path

from rooms import _write_json

STEPS = ("hue", "lamps", "home", "app", "box")


class FirstRun:
    def __init__(self, path, fresh):
        """``fresh()`` tells whether this is a fresh install; asked only without a file."""
        self.path = Path(path)
        self.lock = threading.Lock()
        if not self.path.exists():
            _write_json(self.path, {"closed": not fresh(), "skipped": []})

    def read(self):
        """``(open, skipped steps)``; without a readable file the card stays closed."""
        try:
            data = json.loads(self.path.read_text())
            return data["closed"] is False, [step for step in STEPS if step in data["skipped"]]
        except (OSError, ValueError, TypeError, KeyError):
            return False, []

    def change(self, data):
        """Save ``{"skipped": [steps]}`` or ``{"closed": true}``; else raise ValueError."""
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        with self.lock:
            is_open, skipped = self.read()
            if data == {"closed": True}:
                is_open = False
            elif set(data) == {"skipped"} and isinstance(data["skipped"], list) \
                    and all(step in STEPS for step in data["skipped"]):
                skipped = data["skipped"]
            else:
                raise ValueError("Expected the skipped steps or closed")
            _write_json(self.path, {"closed": not is_open, "skipped": skipped})
