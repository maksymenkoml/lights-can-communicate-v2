"""Make Hue client exchanges comparable: ids by role, no keys, no LAN details.

The parity suite replays recorded Hue app and Sync Box exchanges against the pinned
diyHue runtime. Both sides of a comparison, and every record the gateway's capture
mode writes, pass through ``Normalizer``: a resource id becomes its role (``<light:
/lights/3>``), an id created during the exchange a numbered ``<new:n>``, an API key
or client key a numbered ``<key:n>``, and times, IP and MAC addresses and the bridge
id fixed placeholders. The roles come from the bridge's own resource listing, so a
capture on the owner's bridge and a replay in CI name the same resources the same way.
"""

import json
import os
import re
import sys
import threading
from collections import Counter

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_KEY = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?")
_IP = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
# A LAN MAC (6 octets) or a Zigbee address (8 octets, random per diyHue light).
_MAC = re.compile(r"(?<![0-9a-fA-F:])(?:[0-9a-fA-F]{2}:){5}(?:[0-9a-fA-F]{2}:){0,2}"
                  r"[0-9a-fA-F]{2}(?![0-9a-fA-F:])")
# The resource types whose state a parity flow compares, and a capture seeds.
STATE_TYPES = ("light", "room", "zone", "grouped_light", "scene",
               "entertainment_configuration")
# The request headers a capture keeps; every other header stays out of it.
CAPTURE_HEADERS = ("hue-application-key", "Last-Event-ID", "User-Agent")
_PLACEHOLDER = re.compile(r"<(?:new|key):\d+>|<[a-z_]+(?::[^<>]+|@<[^<>]+>)?>")
# The home's coordinates (v1 daylight sensor, v2 geolocation) become one placeholder.
_LOCATION = frozenset(("lat", "long", "latitude", "longitude"))


def request_secrets(path, headers):
    """The keys a request presents, known to the bridge or not (a v1 path, a header)."""
    values = [headers.get("hue-application-key", "")]
    parts = path.split("/")
    if len(parts) > 2 and parts[1] == "api" and parts[2] not in ("", "config"):
        values.append(parts[2])
    return [value for value in values if value]


def roles(listing):
    """``{id: role}`` for the resources of a v2 listing that have a unique role.

    A resource with a v1 path is ``<type:path>``; the only resource of its type is
    ``<type>``; a service with an owner is ``<type@owner role>``; the one device
    without a v1 path is the bridge's (``<device:bridge>``). Any other id keeps its
    literal value (diyHue's constant resources).
    """
    candidates = {}
    for item in listing:
        if item.get("id_v1"):
            candidates[item["id"]] = f"<{item['type']}:{item['id_v1']}>"
    types = Counter(item["type"] for item in listing)
    for item in listing:
        if item["id"] in candidates:
            continue
        if types[item["type"]] == 1:
            candidates[item["id"]] = f"<{item['type']}>"
        elif item["type"] == "device":
            candidates[item["id"]] = "<device:bridge>"
    for item in listing:
        owner = (item.get("owner") or {}).get("rid")
        if item["id"] not in candidates and owner in candidates:
            candidates[item["id"]] = f"<{item['type']}@{candidates[owner]}>"
    counts = Counter(candidates.values())
    return {key: role for key, role in candidates.items() if counts[role] == 1}


def renumbered(value):
    """``value`` with its ``<new:n>`` and ``<key:n>`` numbered from 1 again.

    The numbers follow first appearance, so a slice of a capture and the same flow
    replayed alone compare equal.
    """
    numbers = {"new": {}, "key": {}}

    def number(match):
        table = numbers[match.group(1)]
        table.setdefault(match.group(0), f"<{match.group(1)}:{len(table) + 1}>")
        return table[match.group(0)]

    return json.loads(re.sub(r"<(new|key):\d+>", number, json.dumps(value)))


class Normalizer:
    """Replace ids, keys and LAN details in JSON values, and resolve them back.

    ``secrets`` are values to treat as keys although they are not 32 hex digits
    (diyHue's ``hueess`` user names). The numbering of ``<new:n>`` and ``<key:n>``
    follows first appearance, so equal exchanges normalize equally.
    """

    def __init__(self, role_map, bridge_id=None, secrets=()):
        self.roles = dict(role_map)
        self.bridge_id = bridge_id
        # diyHue derives the bridge id from the MAC; description.xml shows the MAC bare.
        self.bare_mac = bridge_id[:6] + bridge_id[10:] if bridge_id else None
        self.secrets = {value for value in secrets if value}
        self.private = set()
        self.reverse = {role: value for value, role in self.roles.items()}
        self.new = {}
        self.keys = {}
        self.lock = threading.Lock()

    def add_secrets(self, values):
        with self.lock:
            self.secrets.update(value for value in values if value)

    def add_private(self, values):
        """Names that identify the owner (the paired clients) and become ``<client>``."""
        with self.lock:
            self.private.update(value for value in values if value)

    def _numbered(self, table, prefix, value):
        if value not in table:
            # After a bound default key, numbers continue past the highest one taken.
            number = 1 + max((int(name[len(prefix) + 2:-1]) for name in table.values()),
                             default=0)
            table[value] = f"<{prefix}:{number}>"
            self.reverse[table[value]] = value
        return table[value]

    def _id(self, match):
        value = match.group(0)
        return self.roles.get(value) or self._numbered(self.new, "new", value.lower())

    def _text(self, text):
        for secret in sorted(self.secrets, key=len, reverse=True):
            if secret in text:
                text = text.replace(secret, self._numbered(self.keys, "key", secret))
        if self.bridge_id:
            text = re.sub(re.escape(self.bridge_id), "<bridgeid>", text, flags=re.IGNORECASE)
            text = re.sub(re.escape(self.bare_mac), "<mac>", text, flags=re.IGNORECASE)
        text = _UUID.sub(self._id, text)
        text = _KEY.sub(lambda match: self._numbered(self.keys, "key", match.group(0)), text)
        text = _TIME.sub("<time>", text)
        text = _MAC.sub("<mac>", text)
        return _IP.sub("<ip>", text)

    def normalize(self, value):
        with self.lock:
            return self._normalize(value)

    def _normalize(self, value):
        if isinstance(value, str):
            return "<client>" if value in self.private else self._text(value)
        if isinstance(value, dict):
            return {self._text(key) if isinstance(key, str) else key:
                    "<location>" if key in _LOCATION and not isinstance(item, (dict, list))
                    else self._normalize(item)
                    for key, item in value.items()}
        if isinstance(value, list):
            return [self._normalize(item) for item in value]
        return value

    def resolve(self, value, default_key=None):
        """Put the actual values back for the placeholders in ``value``.

        A ``<key:n>`` not seen yet becomes ``default_key`` (a key the bridge knows); the
        first such placeholder stands for it from then on. Any other placeholder without
        a value here (a role this bridge lacks, an id not created yet, a time, an
        address) raises ValueError: sent literally, it would pin an error as the answer.
        """
        def actual(match):
            placeholder = match.group(0)
            if placeholder in self.reverse:
                return self.reverse[placeholder]
            if placeholder.startswith("<key:") and default_key is not None:
                if default_key not in self.keys:
                    self.keys[default_key] = placeholder
                    self.reverse[placeholder] = default_key
                return default_key
            raise ValueError(f"No value for {placeholder}")

        with self.lock:
            if isinstance(value, str):
                return _PLACEHOLDER.sub(actual, value)
            return json.loads(_PLACEHOLDER.sub(actual, json.dumps(value)))


class Capture:
    """Append records as JSON lines to an owner-only file, up to ``limit`` bytes."""

    def __init__(self, path, limit=8 * 1024 * 1024):
        self.path = path
        self.limit = limit
        self.lock = threading.Lock()
        self.full = False

    def record(self, entry):
        line = (json.dumps(entry, sort_keys=True) + "\n").encode()
        with self.lock:
            if self.full:
                return
            try:
                handle = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT
                                 | os.O_NOFOLLOW, 0o600)
            except OSError as error:
                self.full = True
                print(f"Hue capture: not written: {type(error).__name__}", file=sys.stderr)
                return
            try:
                os.fchmod(handle, 0o600)
                if os.fstat(handle).st_size + len(line) > self.limit:
                    self.full = True
                    line = (json.dumps({"kind": "limit", "limit": self.limit}) + "\n").encode()
                os.write(handle, line)
            except OSError as error:
                # A full disk ends the capture; the bridge goes on answering.
                self.full = True
                print(f"Hue capture: stopped: {type(error).__name__}", file=sys.stderr)
            finally:
                os.close(handle)
