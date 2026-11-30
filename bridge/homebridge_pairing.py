"""Pairing of the Homebridge plugin with the core.

Light Studio issues a one-time code; the plugin's settings page exchanges it for
the power owner key and the adapter origin that serves ``/homekit``. Revoking
writes a new key, which the adapter reads again (``homekit_power.PowerKey``).
See ``docs/design/2026-11-28-homebridge-pairing.md``.

The code lives only in memory. Light Studio has no password, so the code is
single use, short lived and burnt after a few wrong attempts. The key is of no
use from the LAN: the adapter listens only on the NAS-internal network.
"""

import ipaddress
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
CODE_SECONDS = 600
ATTEMPTS = 5
STUDIO_PORT = 19881
# The core's Docker network on the NAS (deploy/synology/compose.yaml); .1 is the
# host. The plugin pairs only with an address in it, so the exchange stays on
# the host that runs both.
CORE_NETWORK = ipaddress.IPv4Network("172.30.250.0/29")
RECORD = "homebridge-pairing.json"
SEEN = "homebridge-seen.json"
_KEY = re.compile(r"[0-9a-f]{32,128}")


class PairingRefused(Exception):
    """A wrong, expired, used or burnt code (never says which)."""


def _write_private(path, text):
    """Replace ``path`` atomically with a 0600 file holding ``text``."""
    path = Path(path)
    descriptor, partial = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(partial, 0o600)
        os.replace(partial, path)
    except BaseException:
        try:
            os.unlink(partial)
        except FileNotFoundError:
            pass
        raise


def _read(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def external_paired(state_dir):
    """Whether a Homebridge plugin outside the core was paired with this core.

    Light Studio pairs the plugin (``RECORD``); the container saw a plugin that
    was set up by hand sign a request (``SEEN``). A later revocation wins.
    """
    record = _read(Path(state_dir) / RECORD) or {}
    if record.get("pairedAt") is not None:
        return True
    seen = (_read(Path(state_dir) / SEEN) or {}).get("seen")
    revoked = record.get("revokedAt")
    if not isinstance(seen, (int, float)):
        return False
    return not isinstance(revoked, (int, float)) or seen > revoked


def external_active(state_dir, seen, now):
    """Whether the external plugin runs: a signed request within the quiet time,
    after the last revocation."""
    from homekit_bridge import QUIET

    if not isinstance(seen, (int, float)) or now - seen >= QUIET:
        return False
    revoked = (_read(Path(state_dir) / RECORD) or {}).get("revokedAt")
    return not isinstance(revoked, (int, float)) or seen > revoked


def record_external(state_dir, seen):
    """Remember the last signed request of an external plugin, also one set up by hand.

    Only the container writes this file; Light Studio's pairing record stays its own.
    """
    path = Path(state_dir) / SEEN
    last = (_read(path) or {}).get("seen")
    if isinstance(last, (int, float)) and last >= seen:
        return
    _write_private(path, json.dumps({"version": 1, "seen": seen}) + "\n")


def pairable(host):
    """Whether the plugin accepts ``host``: a core address in the core network."""
    try:
        address = ipaddress.IPv4Address(host or "")
    except ValueError:
        return False
    return CORE_NETWORK.network_address + 2 <= address < CORE_NETWORK.broadcast_address


def normalise(code):
    """The code as issued, from what the owner typed (case, dash and spaces ignored)."""
    if not isinstance(code, str) or len(code) > 32:
        return None
    value = re.sub(r"[\s-]", "", code).upper()
    if len(value) != CODE_LENGTH or any(char not in ALPHABET for char in value):
        return None
    return value


class HomebridgePairing:
    def __init__(self, state_dir, key_file, adapter_origin, forbidden_file=None,
                 studio_port=STUDIO_PORT, clock=time.monotonic, wall_clock=time.time,
                 choice=secrets.choice, new_key=lambda: secrets.token_hex(32)):
        self.record_file = Path(state_dir) / RECORD
        self.key_file = Path(key_file)
        self.adapter_origin = adapter_origin
        # What the owner enters in the plugin settings: the core address, with
        # Light Studio's port when it is not the default.
        host = urlsplit(adapter_origin).hostname
        self.address = (host if studio_port == STUDIO_PORT else f"{host}:{studio_port}"
                        ) if pairable(host) else None
        self.forbidden_file = Path(forbidden_file) if forbidden_file is not None else None
        self.clock, self.wall_clock = clock, wall_clock
        self.choice, self.new_key = choice, new_key
        self.lock = threading.Lock()
        self.code = None

    def _record(self):
        """``{"pairedAt", "revokedAt"}``, each a wall time or None."""
        empty = {"pairedAt": None, "revokedAt": None}
        try:
            data = json.loads(self.record_file.read_text())
        except (OSError, ValueError):
            return empty
        if not isinstance(data, dict) or data.get("version") != 1:
            return empty
        return {key: data.get(key) if isinstance(data.get(key), (int, float))
                and not isinstance(data.get(key), bool) else None for key in empty}

    def _save_record(self, paired_at, revoked_at):
        _write_private(self.record_file, json.dumps(
            {"version": 1, "pairedAt": paired_at, "revokedAt": revoked_at}) + "\n")

    def _live_code(self):
        if self.code is not None and self.clock() >= self.code["expires"]:
            self.code = None
        return self.code

    def issue(self):
        """A new code; it replaces any earlier one."""
        with self.lock:
            value = "".join(self.choice(ALPHABET) for _ in range(CODE_LENGTH))
            self.code = {"value": value, "expires": self.clock() + CODE_SECONDS,
                         "expires_at": self.wall_clock() + CODE_SECONDS, "attempts": 0}
            return {"code": value[:4] + "-" + value[4:], "expiresAt": self.code["expires_at"]}

    def pair(self, code):
        """Exchange a code for the key and the adapter origin; record the pairing."""
        with self.lock:
            current = self._live_code()
            value = normalise(code)
            if current is None:
                raise PairingRefused()
            if value is None or not secrets.compare_digest(value, current["value"]):
                current["attempts"] += 1
                if current["attempts"] >= ATTEMPTS:
                    self.code = None
                raise PairingRefused()
            self.code = None
            key = self.key_file.read_text().strip()
            if not _KEY.fullmatch(key):
                raise OSError("The power key is not readable")
            self._save_record(self.wall_clock(), self._record()["revokedAt"])
            return {"version": 1, "endpoint": self.adapter_origin, "token": key}

    def revoke(self):
        """Write a new key (the adapter follows it) and forget the pairing."""
        with self.lock:
            forbidden = None
            if self.forbidden_file is not None:
                try:
                    forbidden = self.forbidden_file.read_text().strip()
                except OSError:
                    forbidden = None
            key = self.new_key()
            while key == forbidden:
                key = self.new_key()
            _write_private(self.key_file, key + "\n")
            self.code = None
            # The adapter's last signed request was made with the old key; only a
            # later one shows a new pairing.
            self._save_record(None, self.wall_clock())

    def status(self, last_seen=None, authority=None):
        """What Light Studio shows; never the key.

        An install whose plugin was set up by hand is paired once the adapter
        sees a signed request after the last revocation.
        """
        with self.lock:
            record = self._record()
            if (isinstance(last_seen, (int, float)) and record["pairedAt"] is None
                    and (record["revokedAt"] is None or last_seen > record["revokedAt"])):
                record["pairedAt"] = last_seen
                self._save_record(last_seen, record["revokedAt"])
            code = self._live_code()
            return {"paired": record["pairedAt"] is not None,
                    "pairedAt": record["pairedAt"],
                    "codeExpiresAt": code["expires_at"] if code else None,
                    "lastSeen": last_seen, "authority": authority,
                    "address": self.address}
