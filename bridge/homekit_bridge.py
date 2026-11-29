"""Files of the built-in HomeKit bridge (Homebridge running only this plugin).

The bridge folder is ``/data/homekit``: Homebridge keeps its identity and
pairings there, and the core writes its config and the plugin credentials.
"""

import json
import os
import secrets
from pathlib import Path

from qrcodegen import QrCode

HAP_PORT = 51826
PLATFORM = "LightsCanCommunicateV2"
PLUGIN = "homebridge-lights-can-communicate-v2"
CREDENTIALS = "lights-can-communicate-v2.json"
CONFIG = "config.json"
PENDING = "move.json"
STAGED = "staged"
BRIDGE_NAME = "Lights Can Communicate"
PLATFORM_NAME = "Lights Can Communicate v2"
TRIVIAL_PINS = ("12345678", "87654321")

BRIDGE_CATEGORY = 2  # HAP accessory category of a bridge
SETUP_PREFIX = "X-HM://"
IP_TRANSPORT = 1 << 28


def setup_uri(pin, setup_id, category=BRIDGE_CATEGORY):
    """Apple Home setup payload of the bridge, as HAP-NodeJS computes it."""
    value = (category >> 1) << 32 | (category & 1) << 31 | IP_TRANSPORT
    value |= int(pin.replace("-", ""))
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    payload = ""
    while value:
        value, rest = divmod(value, 36)
        payload = digits[rest] + payload
    return SETUP_PREFIX + payload.rjust(9, "0") + setup_id


def qr_rows(text):
    """QR code modules as rows of "0"/"1", without the quiet zone."""
    code = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    size = code.get_size()
    return ["".join("1" if code.get_module(x, y) else "0" for x in range(size))
            for y in range(size)]


def _write_private(path, text):
    """Replace a file atomically; the file and its folder stay owner-only."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def _read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _new_username():
    octets = bytearray(secrets.token_bytes(6))
    octets[0] = (octets[0] & 0b11111100) | 0b10  # locally administered, unicast
    return ":".join(f"{octet:02X}" for octet in octets)


def _new_pin():
    while True:
        digits = f"{secrets.randbelow(10 ** 8):08d}"
        if len(set(digits)) > 1 and digits not in TRIVIAL_PINS:
            return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}"


def _config_text(bridge):
    return json.dumps({
        "bridge": bridge,
        "platforms": [{"platform": PLATFORM, "name": PLATFORM_NAME}],
        "plugins": [PLUGIN],
    }, indent=2) + "\n"


def create_identity(directory, core_address, *, target=None):
    """Write a new bridge config with a fresh identity into ``target`` or ``directory``."""
    bridge = {"name": BRIDGE_NAME, "username": _new_username(), "pin": _new_pin(),
              "port": HAP_PORT, "bind": [core_address], "advertiser": "ciao"}
    _write_private(Path(target or directory) / CONFIG, _config_text(bridge))


def apply_address(directory, core_address):
    """Advertise the bridge on the current core address; the identity stays."""
    config = _read_json(Path(directory) / CONFIG)
    if not config or config["bridge"].get("bind") == [core_address]:
        return
    config["bridge"]["bind"] = [core_address]
    _write_private(Path(directory) / CONFIG, json.dumps(config, indent=2) + "\n")


def write_credentials(directory, power_key_file, adapter_port):
    """Give the plugin the adapter's loopback endpoint and the current power key."""
    token = Path(power_key_file).read_text().strip()
    text = json.dumps({"version": 1, "endpoint": f"http://127.0.0.1:{adapter_port}",
                       "token": token}) + "\n"
    path = Path(directory) / CREDENTIALS
    try:
        if path.read_text() == text:
            return
    except OSError:
        pass
    _write_private(path, text)


def username(directory):
    config = _read_json(Path(directory) / CONFIG)
    try:
        return config["bridge"]["username"]
    except (TypeError, KeyError):
        return None


def accessory_info(directory, name):
    """Homebridge's own record of the bridge identity and its Apple Home pairings."""
    return _read_json(Path(directory) / "persist" /
                      f"AccessoryInfo.{name.replace(':', '').upper()}.json")


def bridge_state(directory):
    """What Light Studio shows; read from the bridge's own files, never the keys."""
    name = username(directory)
    state = {"configured": name is not None, "paired": False,
             "setupCode": None, "setupUri": None}
    info = accessory_info(directory, name) if name else None
    if not isinstance(info, dict):
        return state
    state["paired"] = bool(info.get("pairedClients"))
    pin, setup_id = info.get("pincode"), info.get("setupID")
    if not state["paired"] and isinstance(pin, str) and isinstance(setup_id, str) and setup_id:
        state["setupCode"] = pin
        state["setupUri"] = setup_uri(pin, setup_id)
    return state
