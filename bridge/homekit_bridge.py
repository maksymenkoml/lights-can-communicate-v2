"""Files of the built-in HomeKit bridge (Homebridge running only this plugin).

The bridge folder is ``/data/homekit``: Homebridge keeps its identity and
pairings there, and the core writes its config and the plugin credentials.
"""

import json
import os
import re
import secrets
import shutil
import tarfile
import tempfile
import time
import zlib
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
BACKUP_ROOT = "storage/"
MEMBER_LIMIT = 16 * 1024 * 1024
USERNAME = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")
PIN = re.compile(r"\d{3}-\d{2}-\d{3}")
ARCHIVE_LIMIT = 2 * 1024 * 1024 * 1024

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


class ImportRefused(Exception):
    """A backup cannot move the bridge; ``code`` tells Light Studio why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _read_backup(archive, wanted):
    """Contents of the wanted regular members of a Homebridge backup, nothing extracted."""
    found, total = {}, 0
    try:
        with tarfile.open(archive, mode="r|gz") as backup:
            for member in backup:
                total += max(member.size, 0)
                if total > ARCHIVE_LIMIT:
                    raise ImportRefused("too-large")
                name = member.name[2:] if member.name.startswith("./") else member.name
                if name not in wanted or not member.isreg():
                    continue
                if member.size > MEMBER_LIMIT:
                    raise ImportRefused("too-large")
                found[name] = backup.extractfile(member).read(MEMBER_LIMIT + 1)
    except (tarfile.TarError, EOFError, OSError, zlib.error) as error:
        raise ImportRefused("not-a-backup") from error
    return found


def _bridge_files(name):
    compact = name.replace(":", "").upper()
    return {
        "persist/AccessoryInfo." + compact + ".json": "persist/AccessoryInfo." + compact + ".json",
        "persist/IdentifierCache." + compact + ".json":
            "persist/IdentifierCache." + compact + ".json",
        "accessories/cachedAccessories." + compact: "accessories/cachedAccessories",
    }


def _child_bridge(config):
    for platform in config.get("platforms") or []:
        if isinstance(platform, dict) and platform.get("platform") == PLATFORM:
            child = platform.get("_bridge")
            if isinstance(child, dict) and "username" in child:
                # Names of files and the Homebridge config come from these values.
                if (not isinstance(child["username"], str)
                        or not USERNAME.fullmatch(child["username"])
                        or not isinstance(child.get("name", ""), str)):
                    raise ImportRefused("not-a-backup")
                return child
    return None


def _stage(directory, files):
    """Write the new bridge files next to the live ones and mark the move as pending.

    The files appear under ``staged`` in one rename, before the pending mark: the
    container swaps only a complete set.
    """
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = Path(tempfile.mkdtemp(dir=directory, prefix=".staging-"))
    try:
        for name, text in files.items():
            _write_private(partial / name, text)
        shutil.rmtree(directory / STAGED, ignore_errors=True)
        os.replace(partial, directory / STAGED)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    _write_private(directory / PENDING, json.dumps({"since": time.time()}) + "\n")


def _refuse_paired(directory):
    if (Path(directory) / PENDING).exists():
        # The container may be swapping the staged files in.
        raise ImportRefused("pending")
    if bridge_state(directory)["paired"]:
        raise ImportRefused("paired")


def stage_import(directory, archive, core_address):
    """Stage the plugin's child bridge from a Homebridge backup (identity kept)."""
    _refuse_paired(directory)
    config_name = BACKUP_ROOT + CONFIG
    try:
        config = json.loads(_read_backup(archive, {config_name})[config_name])
    except (KeyError, ValueError, UnicodeDecodeError) as error:
        raise ImportRefused("not-a-backup") from error
    if not isinstance(config, dict):
        raise ImportRefused("not-a-backup")
    child = _child_bridge(config)
    if child is None:
        raise ImportRefused("no-plugin")
    sources = _bridge_files(child["username"])
    contents = _read_backup(archive, {BACKUP_ROOT + name for name in sources})
    files = {}
    try:
        for source, target in sources.items():
            data = contents.get(BACKUP_ROOT + source)
            if data is not None:
                files[target] = data.decode()
        compact = child["username"].replace(":", "").upper()
        info = json.loads(files["persist/AccessoryInfo." + compact + ".json"])
        json.loads(files["persist/IdentifierCache." + compact + ".json"])
    except (KeyError, ValueError, UnicodeDecodeError) as error:
        raise ImportRefused("no-identity") from error
    pin = info.get("pincode") if isinstance(info, dict) else None
    if not isinstance(pin, str) or not PIN.fullmatch(pin) or not info.get("signSk"):
        raise ImportRefused("no-identity")
    bridge = {"name": child.get("name") or BRIDGE_NAME, "username": child["username"],
              "pin": pin, "port": HAP_PORT, "bind": [core_address], "advertiser": "ciao"}
    files[CONFIG] = _config_text(bridge)
    _stage(directory, files)


def stage_new(directory, core_address):
    """Stage a fresh bridge identity: Apple Home adds the lamps as new."""
    _refuse_paired(directory)
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(dir=directory, prefix=".staging-"))
    try:
        create_identity(directory, core_address, target=fresh)
        files = {CONFIG: (fresh / CONFIG).read_text()}
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
    _stage(directory, files)



NOT_RUNNING = "See the container log."


def apple_home(directory, *, authority, external, reachable):
    """The Apple Home state Light Studio shows, from the bridge's own files.

    ``external`` tells whether a Homebridge plugin outside the core was paired;
    ``reachable`` checks that the bridge answers on its HAP port.
    """
    if authority != "homekit":
        return {"state": "off"}
    if (Path(directory) / PENDING).exists():
        return {"state": "waiting"}
    state = bridge_state(directory)
    if not state["configured"]:
        return {"state": "external"} if external else {"state": "not-running",
                                                       "reason": NOT_RUNNING}
    if not reachable():
        return {"state": "not-running", "reason": NOT_RUNNING}
    if state["paired"]:
        return {"state": "added"}
    if state["setupUri"] is None:
        # Homebridge writes its identity file when it first publishes the bridge.
        return {"state": "not-running", "reason": "Starting."}
    return {"state": "not-added", "setupCode": state["setupCode"],
            "setupUri": state["setupUri"], "qr": qr_rows(state["setupUri"])}
