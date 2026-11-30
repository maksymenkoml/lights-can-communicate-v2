"""Make Hue client exchanges comparable: ids by role, no keys, no LAN details.

The parity suite replays recorded Hue app and Sync Box exchanges against the pinned
diyHue runtime. Both sides of a comparison, and every record the gateway's capture
mode writes, pass through ``Normalizer``: a resource id becomes its role (``<light:
/lights/3>``), an id created during the exchange a numbered ``<new:n>``, an API key
or client key a numbered ``<key:n>``, and times, IP and MAC addresses and the bridge
id fixed placeholders. The roles come from the bridge's own resource listing, so a
capture on the owner's bridge and a replay in CI name the same resources the same way.
"""

import errno
import json
import os
import re
import stat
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
# A pairing request names its client; the bridge may never add it (no link button).
_CLIENT = frozenset(("devicetype",))
# The name a replayed pairing gives its client in place of a recorded ``<client>``.
REPLAY_CLIENT = "Hue#Parity replay"
# The id a replay sends for an id in a client's User-Agent (``<uuid>``).
REPLAY_UUID = "00000000-0000-4000-8000-000000000000"
UNKNOWN_KEY = "<key:unknown>"
# A rejected key this long is also masked where the answer echoes it.
ECHO_LENGTH = 16
# A rejected "key" longer than this is no key: its exchange is not recorded.
KEY_LIMIT = 256
# An exchange whose request and answer bodies exceed this together is not recorded.
EXCHANGE_LIMIT = 1024 * 1024


def mask_credentials(request, known):
    """``(request, echoes)``: the keys ``request`` presents but the bridge does not know
    (a stale, foreign or mistyped key) masked as ``<key:unknown>``.

    Only the v1 path segment and the ``hue-application-key`` header change; the route
    stays as it was. An id in the User-Agent becomes ``<uuid>``: client metadata
    takes no session numbers. ``echoes`` are the masked keys long enough to be real
    ones, for ``Normalizer.normalize(answer, local=echoes)``. Nothing is kept, so
    rejected requests cannot grow the capture's state. A request presenting a rejected
    value over ``KEY_LIMIT`` characters gives None: it is not recorded.
    """
    masked, unknown = dict(request), set()
    parts = request.get("path", "").split("/")
    if (len(parts) > 2 and parts[1] == "api" and parts[2] not in ("", "config")
            and parts[2] not in known):
        unknown.add(parts[2])
        parts[2] = UNKNOWN_KEY
        masked["path"] = "/".join(parts)
    headers = dict(request.get("headers") or {})
    key = headers.get("hue-application-key")
    if key and key not in known:
        unknown.add(key)
        headers["hue-application-key"] = UNKNOWN_KEY
    if "User-Agent" in headers:
        headers["User-Agent"] = _UUID.sub("<uuid>", headers["User-Agent"])
    if headers:
        masked["headers"] = headers
    if any(len(value) > KEY_LIMIT for value in unknown):
        return None
    return masked, {value for value in unknown if len(value) >= ECHO_LENGTH}


def body_size(content_length, transfer_encoding):
    """A request body's size from its headers, without reading it; None when only
    reading it would tell (a chunked body)."""
    if content_length is not None:
        return content_length
    return None if "chunked" in transfer_encoding.lower() else 0


def _mask_echoes(text, echoes):
    """``text`` with each echo as ``UNKNOWN_KEY``: the earliest match first, the
    longest of those at one place, by literal search (no compiled patterns).

    Each echo's next match (or its absence) is kept and searched again only once the
    scan passes it, so the work stays linear in the text.
    """
    upcoming = {echo: text.find(echo) for echo in echoes}
    parts, start = [], 0
    while True:
        found = [(position, -len(echo)) for echo, position in upcoming.items()
                 if position >= 0]
        if not found:
            break
        position, length = min(found)
        parts += [text[start:position], UNKNOWN_KEY]
        start = position - length
        for echo, next_position in upcoming.items():
            if 0 <= next_position < start:
                upcoming[echo] = text.find(echo, start)
    return "".join(parts) + text[start:]


def roles(listing):
    """``{id: role}`` for the resources of a v2 listing that have a unique role.

    A resource with a v1 path is ``<type:path>``; the only resource of its type is
    ``<type>``; a built-in behavior script is ``<behavior_script:schema>`` after its
    configuration schema; the one device without a v1 path is the bridge's
    (``<device:bridge>``); a service with an owner is ``<type@owner role>``. Any
    other id has no role.
    """
    types = Counter(item["type"] for item in listing)
    candidates = {}
    for item in listing:
        schema = (item.get("configuration_schema") or {}).get("$ref", "")
        if item.get("id_v1"):
            candidates[item["id"]] = f"<{item['type']}:{item['id_v1']}>"
        elif types[item["type"]] == 1:
            candidates[item["id"]] = f"<{item['type']}>"
        elif schema:
            candidates[item["id"]] = f"<{item['type']}:{schema.split('/')[-1].split('.')[0]}>"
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

    def __init__(self, role_map, bridge_id=None, secrets=(), table_limit=100_000):
        self.roles = dict(role_map)
        self.bridge_id = bridge_id
        # diyHue derives the bridge id from the MAC; description.xml shows the MAC bare.
        self.bare_mac = bridge_id[:6] + bridge_id[10:] if bridge_id else None
        self.secrets = {value for value in secrets if value}
        self.ordered = sorted(self.secrets, key=len, reverse=True)
        self.private = set()
        self.reverse = {role: value for value, role in self.roles.items()}
        self.new = {}
        self.keys = {}
        # The next number to try per kind; ``reverse`` holds the ones taken.
        self.next = {"new": 1, "key": 1}
        # Ids and keys one session may name; past it ``normalize`` raises OverflowError.
        self.table_limit = table_limit
        self.lock = threading.Lock()

    def add_secrets(self, values):
        with self.lock:
            added = {value for value in values if value} - self.secrets
            if added:
                self.secrets |= added
                self.ordered = sorted(self.secrets, key=len, reverse=True)

    def bind(self, placeholder, value):
        """Let ``placeholder`` stand for ``value`` (a fixture's key binding)."""
        with self.lock:
            table = self.keys if placeholder.startswith("<key:") else self.new
            table[value] = placeholder
            self.reverse[placeholder] = value
            # An answer that echoes the bound value shows its placeholder again.
            self.secrets.add(value)
            self.ordered = sorted(self.secrets, key=len, reverse=True)

    def add_private(self, values):
        """Names that identify the owner (the paired clients) and become ``<client>``."""
        with self.lock:
            self.private.update(value for value in values if value)

    def _numbered(self, table, prefix, value):
        if value not in table:
            if len(self.new) + len(self.keys) >= self.table_limit:
                raise OverflowError("Hue parity normalizer table is full")
            # The lowest number no allocation or binding took.
            while f"<{prefix}:{self.next[prefix]}>" in self.reverse:
                self.next[prefix] += 1
            table[value] = f"<{prefix}:{self.next[prefix]}>"
            self.reverse[table[value]] = value
        return table[value]

    def _id(self, match):
        value = match.group(0)
        return self.roles.get(value) or self._numbered(self.new, "new", value.lower())

    def _text(self, text, local=None):
        if local:
            text = _mask_echoes(text, local)
        for secret in self.ordered:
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

    def normalize(self, value, local=()):
        """``value`` normalized; ``local`` are this exchange's rejected keys (echoes)."""
        with self.lock:
            return self._normalize(value, tuple(local))

    def _normalize(self, value, local):
        if isinstance(value, str):
            return "<client>" if value in self.private else self._text(value, local)
        if isinstance(value, dict):
            return {self._text(key, local) if isinstance(key, str) else key:
                    "<location>" if key in _LOCATION and not isinstance(item, (dict, list))
                    else "<client>" if key in _CLIENT and isinstance(item, str)
                    else self._normalize(item, local)
                    for key, item in value.items()}
        if isinstance(value, list):
            return [self._normalize(item, local) for item in value]
        return value

    def resolve(self, value):
        """Put the actual values back for the placeholders in ``value``.

        A key resolves only once seen in an answer or bound (``bind``); ``<client>``
        resolves to ``REPLAY_CLIENT``. Any other placeholder without a value here (an
        unbound key, a role this bridge lacks, an id not created yet, a time, an
        address) raises ValueError: sent literally, or with a valid key in place of a
        rejected one, it would pin a different answer.
        """
        def actual(match):
            placeholder = match.group(0)
            if placeholder in self.reverse:
                return self.reverse[placeholder]
            if placeholder == "<client>":
                return REPLAY_CLIENT
            if placeholder == "<uuid>":
                return REPLAY_UUID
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
        """Append ``entry``; on the first failure or at the limit, stop for good.

        The last record that fits leaves room for the limit marker, a capture that
        already ends with it stays closed after a restart, and a failed write leaves
        the file at its last complete record.
        """
        self._append(entry, stopping=False)

    def stop(self, reason):
        """End the capture early, with a record of why when it fits."""
        self._append({"kind": "stopped", "reason": reason}, stopping=True)

    def _append(self, entry, stopping):
        line = (json.dumps(entry, sort_keys=True) + "\n").encode()
        marker = (json.dumps({"kind": "limit", "limit": self.limit}) + "\n").encode()
        with self.lock:
            if self.full:
                return
            self.full = stopping
            # Non-blocking: a planted FIFO would block a write-only open forever. A
            # stop never creates the file.
            flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                handle = os.open(self.path, flags if stopping else flags | os.O_CREAT, 0o600)
            except OSError as error:
                self.full = True
                print(f"Hue capture: not written: {type(error).__name__}", file=sys.stderr)
                return
            try:
                info = os.fstat(handle)
                if not stat.S_ISREG(info.st_mode):
                    raise OSError(errno.EINVAL, "not a regular file")
                os.fchmod(handle, 0o600)
                size = info.st_size
                if stopping:
                    if size + len(line) <= self.limit:
                        self._write(handle, line, size)
                    return
                if size >= len(marker) and os.pread(handle, len(marker),
                                                    size - len(marker)) == marker:
                    self.full = True
                    return
                if size + len(line) + len(marker) > self.limit:
                    self.full = True
                    if size + len(marker) > self.limit:
                        return
                    line = marker
                self._write(handle, line, size)
            except OSError as error:
                # A full disk ends the capture; the bridge goes on answering.
                self.full = True
                print(f"Hue capture: stopped: {type(error).__name__}", file=sys.stderr)
            finally:
                try:
                    os.close(handle)
                except OSError as error:
                    self.full = True
                    print(f"Hue capture: stopped: {type(error).__name__}", file=sys.stderr)

    @staticmethod
    def _write(handle, line, size):
        written = 0
        try:
            while written < len(line):
                count = os.write(handle, line[written:])
                if count <= 0:
                    raise OSError(errno.ENOSPC, "short write")
                written += count
        except OSError:
            if written:
                os.ftruncate(handle, size)
            raise
