"""Keep the Hue clients' identity outside diyHue's files.

diyHue keeps the API users (the Hue app and Sync Box keys) in ``config.yaml`` and the
saved scenes in ``scenes.yaml``. ``state/hue-identity.json`` mirrors both: it is
rewritten after every primary diyHue save of those resources, so a deleted user or
scene leaves it too. At start, a resource whose diyHue file is missing or blank is
rebuilt from the snapshot through diyHue's own classes; a file diyHue still has is
never merged into. It also records each group's ``id_v2``: the bootstrap gives a
group it creates again the id the Hue clients know. The bridge id, the other room
groups, the Entertainment area and the light ids already come from project state.
"""

import json
import os
import stat
import sys
import tempfile
import threading
import weakref
from pathlib import Path

SNAPSHOT_FILE = "hue-identity.json"
# The snapshot as it was before a start that found lost diyHue files.
PREVIOUS_FILE = "hue-identity.prev.json"
VERSION = 1
LIMIT = 4 * 1024 * 1024
# The saves that can change users ("config") or scenes.
SAVED = {"all", "config", "scenes"}
USER_FIELDS = ("name", "client_key", "create_date", "last_use_date")

_lock = threading.Lock()


def _note(message):
    print(f"Hue identity: {message}", file=sys.stderr, flush=True)


def capture(config):
    """The snapshot of diyHue's in-memory ``config`` (``yaml_config``)."""
    scenes = {}
    for scene_id, scene in list(config["scenes"].items()):
        record = scene.save()
        if record:
            scenes[scene_id] = record
    return {
        "version": VERSION,
        "bridgeid": config["config"]["bridgeid"],
        "users": {username: {field: record[field] for field in USER_FIELDS}
                  for username, record in ((name, user.save())
                                           for name, user in list(config["apiUsers"].items()))},
        "scenes": scenes,
        # Group "0" is diyHue's built-in all-lights group.
        "groups": {key: group.id_v2 for key, group in list(config["groups"].items())
                   if key != "0"},
    }


def write(state, snapshot):
    """Replace the snapshot atomically, owner-only; a failure is reported, not raised."""
    path = Path(state) / SNAPSHOT_FILE
    try:
        # A new, exclusive file: a link planted in the state folder is never followed.
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix="." + SNAPSHOT_FILE + ".")
        try:
            with os.fdopen(handle, "w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(snapshot, stream, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    except OSError as error:
        _note(f"snapshot not written: {type(error).__name__}")


def _valid_user(user):
    return (isinstance(user, dict) and set(user) == set(USER_FIELDS)
            and isinstance(user["name"], str)
            and (user["client_key"] is None or isinstance(user["client_key"], str))
            and isinstance(user["create_date"], str)
            and isinstance(user["last_use_date"], str))


def _valid(data):
    return (isinstance(data, dict) and data.get("version") == VERSION
            and isinstance(data.get("bridgeid"), str)
            and isinstance(data.get("users"), dict) and isinstance(data.get("scenes"), dict)
            and isinstance(data.get("groups"), dict)
            and all(isinstance(key, str) and isinstance(value, str)
                    for key, value in data["groups"].items())
            and all(isinstance(name, str) and _valid_user(user)
                    for name, user in data["users"].items())
            and all(isinstance(name, str) and isinstance(record, dict)
                    for name, record in data["scenes"].items()))


def read(state):
    """The snapshot, or None when it is missing, not a regular file, too large or invalid."""
    try:
        handle = os.open(Path(state) / SNAPSHOT_FILE,
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            return None
        stream, handle = os.fdopen(handle, "rb"), None
        with stream:
            content = stream.read(LIMIT + 1)
    except OSError:
        return None
    finally:
        if handle is not None:
            os.close(handle)
    if len(content) > LIMIT:
        return None
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        return None
    return data if _valid(data) else None


def keep_previous(state):
    """Move the snapshot aside before a start with lost files rewrites it.

    The restore may skip a record (a scene of a gone group, a snapshot of another
    bridge); the previous snapshot keeps it for a manual recovery.
    """
    path = Path(state) / SNAPSHOT_FILE
    try:
        if stat.S_ISREG(os.lstat(path).st_mode):
            os.replace(path, Path(state) / PREVIOUS_FILE)
    except OSError:
        pass


def saved_scene_ids(path):
    """The scene ids in diyHue's scenes file, or None when it is lost or unreadable."""
    if lost(path):
        return None
    data = _load_yaml(path)
    return {str(key) for key in data} if data else None


def _load_yaml(path):
    """A diyHue resource file as a mapping, or {} when it is lost or unreadable."""
    if lost(path):
        return {}
    try:
        import yaml  # diyHue's own dependency, present in its image.

        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def restore_group_owners(config, groups_path):
    """Give the groups diyHue loaded without users their owner again.

    Without users, diyHue's loader sets each group's owner to None, and saving such a
    group fails. With users it takes the recorded owner, else the first user; this
    does the same once the users are back, and without users drops the owner.
    """
    recorded = _load_yaml(groups_path)
    users = config["apiUsers"]
    for key, group in list(config["groups"].items()):
        if getattr(group, "owner", False) is not None:
            continue
        entry = recorded.get(key)
        owner = entry.get("owner") if isinstance(entry, dict) else None
        if isinstance(owner, str) and owner in users:
            group.owner = users[owner]
        elif users:
            group.owner = users[next(iter(users))]
        else:
            del group.owner


def group_id(snapshot, id_v1):
    """The ``id_v2`` the snapshot records for a group, or None."""
    return None if snapshot is None else snapshot["groups"].get(id_v1)


def lost(path):
    """True when a diyHue resource file is missing or holds nothing.

    diyHue renames a file it cannot parse to ``.corrupt``, so that one counts as missing.
    """
    try:
        content = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return content in ("", "{}")


def restore_users(config, snapshot, api_user):
    """Add the snapshot's users that diyHue lacks; return how many were added."""
    added = 0
    for username, user in snapshot["users"].items():
        if username in config["apiUsers"]:
            continue
        restored = api_user(username, user["name"], user["client_key"],
                            user["create_date"], user["last_use_date"])
        config["apiUsers"][username] = restored
        # diyHue's loader fills this for the v1 API readers.
        config["config"].setdefault("whitelist", {})[username] = restored.save()
        added += 1
    return added


def restore_scenes(config, snapshot, scene, only=None):
    """Add the snapshot's scenes the way diyHue's loader does; return how many were added.

    ``only`` limits the restore to these scene ids. A scene whose group or owner is
    gone is skipped, as diyHue skips it.
    """
    added = 0
    for scene_id, record in snapshot["scenes"].items():
        if scene_id in config["scenes"] or (only is not None and scene_id not in only):
            continue
        try:
            data = json.loads(json.dumps(record))
            data["id_v1"] = scene_id
            if data["type"] == "GroupScene":
                if data["group"] not in config["groups"]:
                    continue
                group = config["groups"][data["group"]]
                data["lights"] = group.lights
                data["group"] = weakref.ref(group)
            else:
                data["lights"] = [weakref.ref(config["lights"][light])
                                  for light in data["lights"] if light in config["lights"]]
            if data["owner"] not in config["apiUsers"]:
                continue
            data["owner"] = config["apiUsers"][data["owner"]]
            restored = scene(data)
            for light, light_state in data["lightstates"].items():
                if light in config["lights"]:
                    restored.lightstates[config["lights"][light]] = light_state
        except Exception as error:  # One bad record must not stop the bridge.
            _note(f"scene {scene_id} not restored: {type(error).__name__}")
            continue
        config["scenes"][scene_id] = restored
        added += 1
    return added


def install(bridge_config, state):
    """Rewrite the snapshot after each primary save of users or scenes.

    Install it only after the restore: a start with lost files must not overwrite the
    snapshot before the restore has read it.
    """
    original = bridge_config.save_config

    def save_config(backup=False, resource="all", blocking=False):
        result = original(backup=backup, resource=resource, blocking=blocking)
        if not backup and resource in SAVED:
            try:
                with _lock:
                    write(state, capture(bridge_config.yaml_config))
            except Exception as error:  # The save itself already succeeded.
                _note(f"snapshot not captured: {type(error).__name__}")
        return result

    bridge_config.save_config = save_config
