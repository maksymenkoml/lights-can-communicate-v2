"""The core name store: one name per lamp, shared by every process (lamp names).

``lamp-names.json`` holds ``{"version": 1, "lights": {<light id>: entry}}``. An entry
has the lamp's ``name``, ``changed`` (the core's clock when the name last changed) and
``source`` (where that change came from); ``seeded: true`` marks a name that only came
from the physical bridge because the lamp had none. A Hue lamp's entry may also keep ``bridge``,
the last name seen on, or written to, the physical Hue bridge; an entry can hold only
``bridge`` until the lamp is named. ``pending`` is a name the core is writing to the
physical bridge and has not recorded as ``bridge`` yet, so the core knows its own write
when that record was cut short.

Light Studio, the gateway and the adapter each open their own ``LampNames`` on the same
file. Every read-modify-write holds an advisory file lock, so two processes never lose
each other's change; a reader sees a change when the file's stat signature moves.

While the file is missing, the seed (the role names of a layout from before version 10)
is stored first, also when it is empty: the file says that the seed is done. It is
retried until it is written: ``ensure_seeded`` raises when it cannot be, and every change
of the rooms calls it first, because a written layout no longer carries those names.
"""

import contextlib
import fcntl
import json
import math
import os
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

VERSION = 1
HUE_LIMIT = 32
GOVEE_LIMIT = 64
SOURCES = ("studio", "homekit", "hue", "virtual")
LOCK_FILE = ".lamp-names.lock"


def clean_name(value, limit):
    """The trimmed name, or None when it is empty, too long or has control characters."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not 1 <= len(name) <= limit:
        return None
    if any(unicodedata.category(char).startswith("C") for char in name):
        return None
    return name


def _number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True  # math.isfinite would overflow on a huge int
    return isinstance(value, float) and math.isfinite(value)


def _entry(value):
    """A canonical entry, or None when ``value`` holds neither a valid name nor bridge."""
    if not isinstance(value, dict):
        return None
    entry = {}
    name = value.get("name")
    if (isinstance(name, str) and clean_name(name, GOVEE_LIMIT) == name
            and _number(value.get("changed"))
            and value.get("source") in SOURCES):
        entry.update(name=name, changed=value["changed"], source=value["source"])
        if value.get("seeded") is True:
            entry["seeded"] = True
    for key in ("bridge", "pending"):
        text = value.get(key)
        if isinstance(text, str) and clean_name(text, GOVEE_LIMIT) == text:
            entry[key] = text
    return entry or None


def _signature(stat):
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", prefix="tmp_lamp_names_", dir=path.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class LampNames:
    """The store at ``path``; ``seed`` gives the first names when the file is missing.

    The ``seed`` argument is a callable returning those first names; the method ``seed``
    below is a different thing: it names one lamp from the physical bridge.
    """

    def __init__(self, path, clock=time.time, seed=None):
        self.path = Path(path)
        self.clock = clock
        self.first_names = seed
        self.lock = threading.RLock()
        self.signature = None
        self.lights = {}
        self.checked = None  # The signature of a file that was found to be a valid store.

    # -- reading ----------------------------------------------------------------
    def names(self):
        """``{light: name}`` for every lamp that has a name."""
        self._seed_for_reader()
        with self.lock:
            return {light: entry["name"] for light, entry in self._current().items()
                    if "name" in entry}

    def entry(self, light):
        """A copy of the light's stored entry, or None."""
        self._seed_for_reader()
        with self.lock:
            entry = self._current().get(light)
            # An entry holds only strings, numbers and booleans.
            return entry.copy() if entry is not None else None

    def _current(self):
        """The stored entries, reloaded when the file changed; shared, read-only."""
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            self.signature, self.lights = None, {}
            return self.lights
        except OSError:
            return self.lights
        signature = _signature(stat)
        if signature != self.signature:
            try:
                self.lights = self._read()
            except OSError:
                # A transient read error keeps the last names and is tried again.
                return self.lights
            self.signature = signature
        return self.lights

    def _read(self):
        """The entries in the file; a corrupt or foreign-version file reads as empty.

        A read error (``OSError``) is not an empty file: it propagates.
        """
        return self._stored() or {}

    def _stored(self):
        """The entries in the file, or None when it is missing or not a name store."""
        try:
            data = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return None
        if (not isinstance(data, dict) or data.get("version") != VERSION
                or type(data.get("version")) is not int
                or not isinstance(data.get("lights"), dict)):
            return None
        lights = {}
        for light, value in data["lights"].items():
            entry = _entry(value)
            if isinstance(light, str) and entry is not None:
                lights[light] = entry
        return lights

    # -- writing ----------------------------------------------------------------
    def ensure_seeded(self):
        """Store the seed without a valid store file; OSError when a file cannot be read or
        written.

        A change of the rooms calls it first, so the role names of an older layout are in
        the store before the layout that drops them replaces it.
        """
        if self.first_names is not None and self._missing():
            with self._update():
                pass

    def _seed_for_reader(self):
        """A reader stores the seed while the file is missing; a failure is tried again."""
        try:
            self.ensure_seeded()
        except OSError:
            # The reader sees no names yet; the next read, any write and every change of
            # the rooms try again, and such a change is refused until the seed is stored.
            pass

    def _missing(self):
        """True without a valid store file, so the seed is still due.

        A path that cannot be checked or read (a directory, a disk error) raises
        ``OSError``: it may hold names, and nothing says the seed was stored.
        """
        with self.lock:
            try:
                signature = _signature(self.path.stat())
            except FileNotFoundError:
                return True
            if signature != self.checked:
                lights = self._stored()
                if lights is None:
                    return True
                # A reader asks this first, so it takes these entries instead of a second read.
                self.checked = self.signature = signature
                self.lights = lights
            return False

    def set(self, light, name, source, limit, current=None):
        """Store ``name`` for ``light``; False when it is already the stored name.

        Any change of the name removes the ``seeded`` marker. ``current`` is asked under
        the lock whether the request still counts; a superseded one changes nothing.
        """
        cleaned = self._valid(name, source, limit)
        with self._update() as lights:
            entry = lights.get(light, {})
            if (current is not None and not current()) or entry.get("name") == cleaned:
                return False
            entry.update(name=cleaned, changed=self.clock(), source=source)
            entry.pop("seeded", None)
            lights[light] = entry
            self._save(lights)
            return True

    def seed(self, light, name, source, limit):
        """Store ``name`` marked ``seeded`` only when ``light`` has no name; else False.

        The physical bridge's name for a lamp that has none. The decision is made on the
        file under the lock, so a name another process stored since this one last read
        is never replaced.
        """
        cleaned = self._valid(name, source, limit)
        with self._update() as lights:
            entry = lights.get(light, {})
            if "name" in entry:
                return False
            entry.update(name=cleaned, changed=self.clock(), source=source, seeded=True)
            lights[light] = entry
            self._save(lights)
            return True

    def adopt(self, light, name, source, limit):
        """Store ``name`` only when ``light`` has no name or a seeded one; else False.

        An owner's name found where the lamp shows it (the virtual bridge at start)
        replaces only a name nobody chose. The decision is made on the file under the
        lock, so a name another process stored since this one last read is kept.
        """
        cleaned = self._valid(name, source, limit)
        with self._update() as lights:
            entry = lights.get(light, {})
            if "name" in entry and (not entry.get("seeded") or entry["name"] == cleaned):
                return False
            entry.update(name=cleaned, changed=self.clock(), source=source)
            entry.pop("seeded", None)
            lights[light] = entry
            self._save(lights)
            return True

    @staticmethod
    def _valid(name, source, limit):
        if source not in SOURCES:
            raise ValueError("Unknown name source")
        cleaned = clean_name(name, limit)
        if cleaned is None:
            raise ValueError("Invalid lamp name")
        return cleaned

    def set_bridge(self, light, name):
        """Record the last name the physical bridge had (a Hue lamp); clears ``pending``."""
        cleaned = clean_name(name, GOVEE_LIMIT)
        if cleaned is None:
            raise ValueError("Invalid bridge name")
        with self._update() as lights:
            entry = lights.get(light, {})
            if entry.get("bridge") == cleaned and "pending" not in entry:
                return
            entry["bridge"] = cleaned
            entry.pop("pending", None)
            lights[light] = entry
            self._save(lights)

    def set_pending(self, light, name):
        """Record ``name`` as being written to the physical bridge, before the write."""
        cleaned = clean_name(name, GOVEE_LIMIT)
        if cleaned is None:
            raise ValueError("Invalid bridge name")
        with self._update() as lights:
            entry = lights.get(light, {})
            if entry.get("pending") == cleaned:
                return
            entry["pending"] = cleaned
            lights[light] = entry
            self._save(lights)

    def clear_pending(self, light, name):
        """Forget the ``pending`` write of ``name``: the bridge did not take it."""
        with self._update() as lights:
            entry = lights.get(light, {})
            if entry.get("pending") == name:
                del entry["pending"]
                self._save(lights)

    def prune(self, valid_lights):
        """Remove the entries of lights outside ``valid_lights``; return their ids."""
        valid = set(valid_lights)
        with self._update() as lights:
            removed = [light for light in lights if light not in valid]
            if removed:
                for light in removed:
                    del lights[light]
                self._save(lights)
            return removed

    @contextlib.contextmanager
    def _exclusive(self):
        """The thread lock plus an advisory file lock beside the store."""
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            handle = os.open(self.path.parent / LOCK_FILE,
                             os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(handle, fcntl.LOCK_EX)
                yield
            finally:
                # Closing the descriptor releases the file lock.
                os.close(handle)

    @contextlib.contextmanager
    def _update(self):
        """The entries to change, under both locks; a missing file takes the seed first.

        The seed is read before the locks are taken: a writer of the layouts it reads
        holds their locks while it calls ``ensure_seeded``.
        """
        first = self._first()
        with self._exclusive():
            yield self._load_for_update(first)

    def _first(self):
        """The seed's entries while the file is missing, else None."""
        if self.first_names is None or not self._missing():
            return None
        lights = {}
        for light, name in (self.first_names() or {}).items():
            cleaned = clean_name(name, GOVEE_LIMIT)
            if isinstance(light, str) and cleaned is not None:
                lights[light] = {"name": cleaned, "changed": self.clock(), "source": "studio"}
        return lights

    def _load_for_update(self, first):
        """The stored entries; a missing file stores ``first`` (the seed) and starts with it."""
        if not self._missing():
            return self._read()
        if first is None:
            return {}
        self._save(first)
        return first

    def _save(self, lights):
        _write_json(self.path, {"version": VERSION, "lights": lights})
        self.signature = None
