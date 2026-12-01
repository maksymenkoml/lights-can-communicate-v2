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

import copy
import hashlib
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
# Revoked API users, as SHA-256 digests of their user names (the keys clients present):
# the record of a whitelist delete that holds even when diyHue's config.yaml or the
# snapshot still has the user. The pairing flow never issues a recorded name again.
REVOKED_FILE = "hue-revoked.json"
REVOKED_LIMIT = 10000
# diyHue's own list of resources whose objects a deleted user's ownership passes from.
OWNED = ("lights", "groups", "scenes", "rules", "resourcelinks", "schedules", "sensors")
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


class NotDurable(OSError):
    """The new content is in place, but its folder entry may not survive a power loss."""


def _replace(path, content, durable=False):
    """Write ``content`` to ``path`` atomically and owner-only.

    With ``durable`` a failed folder sync raises NotDurable after the rename;
    otherwise it is noted. Any other OSError means the file was not changed.
    """
    # A new, exclusive file: a link planted in the state folder is never followed.
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    try:
        with os.fdopen(handle, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    # The rename itself survives a power loss only once the folder is on disk. The
    # new file is already in place, so a failure here is only noted: the write
    # stands for every later read.
    try:
        _sync_folder(path.parent)
    except OSError as error:
        if durable:
            raise NotDurable(*error.args) from error
        _note(f"{path.name}: folder not synced: {type(error).__name__}")


def write(state, snapshot):
    """Replace the snapshot; return False after a reported failure.

    A snapshot that ``read`` would reject (over ``LIMIT``) is not written.
    """
    path = Path(state) / SNAPSHOT_FILE
    content = (json.dumps(snapshot, sort_keys=True) + "\n").encode()
    if len(content) > LIMIT:
        _note("snapshot not written: over the size limit")
        return False
    try:
        _replace(path, content)
    except OSError as error:
        _note(f"snapshot not written: {type(error).__name__}")
        return False
    return True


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


def _read_bytes(path):
    """The bytes of a regular file up to ``LIMIT`` + 1, or None."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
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
    return content


def _decode(content):
    """The snapshot in ``content``, or None when it is too large or invalid."""
    if content is None or len(content) > LIMIT:
        return None
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        return None
    return data if _valid(data) else None


def read(state):
    """The snapshot, or None when it is missing, not a regular file, too large or invalid."""
    return _decode(_read_bytes(Path(state) / SNAPSHOT_FILE))


def keep_previous(state):
    """Copy the snapshot aside before a start with lost files rewrites it.

    The restore may skip a record (a scene of a gone group, a snapshot of another
    bridge); the copy keeps it for a manual recovery. The snapshot itself stays, so
    an interrupted start still finds it.
    """
    content = _read_bytes(Path(state) / SNAPSHOT_FILE)
    if content is None:
        return
    try:
        _replace(Path(state) / PREVIOUS_FILE, content)
    except OSError as error:
        _note(f"previous snapshot not kept: {type(error).__name__}")


def _parse_yaml(path):
    """A diyHue resource file parsed once; None when it is missing, blank or unreadable."""
    try:
        import yaml  # diyHue's own dependency, present in its image.

        return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def saved_scenes(path):
    """The scene records in diyHue's scenes file, or None when it is lost or unreadable.

    An empty mapping is diyHue's record of no scenes, not a lost file. The records have
    the form diyHue saves and the snapshot keeps.
    """
    data = _parse_yaml(path)
    if not isinstance(data, dict):
        return None
    return {str(key): record for key, record in data.items() if isinstance(record, dict)}


def restore_group_owners(config, groups_path):
    """Give the groups diyHue loaded without users their owner again.

    Without users, diyHue's loader sets each group's owner to None, and saving such a
    group fails. With users it takes the recorded owner, else the first user; this
    does the same once the users are back, and without users drops the owner.
    """
    recorded = _parse_yaml(groups_path)
    if not isinstance(recorded, dict):
        recorded = {}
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
    """True when a diyHue resource file is missing or blank.

    diyHue renames a file it cannot parse to ``.corrupt``, so that one counts as missing.
    An empty mapping (``{}``) is what diyHue writes for no records, so it is not lost.
    """
    try:
        content = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not content


def _loadable(data):
    """Whether diyHue's loader can start with these settings.

    It converts ``swversion`` with ``int``, cuts ``apiversion`` as a string, and walks
    ``whitelist`` as a mapping when the file has one.
    """
    if not isinstance(data, dict) or not isinstance(data.get("whitelist", {}), dict):
        return False
    try:
        int(data["swversion"])
        float(data["apiversion"][:3])
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return True


def lost_users(path):
    """True when the users in diyHue's settings file are lost: the file is missing,
    unloadable, or has no whitelist (diyHue always writes one, even empty)."""
    data = _parse_yaml(path)
    return not (_loadable(data) and "whitelist" in data)


def set_aside_unloadable_settings(path):
    """Rename a settings file (``config.yaml``) that diyHue cannot load to ``<name>.lost``.

    diyHue cannot start with a blank, unparsable or ``{}`` file, or one without the
    settings its loader reads; without the file it starts with its defaults, and
    the users come back from the snapshot. A loadable file stays, even without its
    whitelist, so its other settings are kept. Call it before diyHue loads its config.
    """
    path = Path(path)
    if not os.path.lexists(path) or _loadable(_parse_yaml(path)):
        return
    try:
        os.replace(path, path.with_name(path.name + ".lost"))
    except OSError as error:
        _note(f"unloadable settings file not set aside: {type(error).__name__}")
        return
    _note(f"{path.name} cannot start diyHue; set aside as {path.name}.lost")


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


def restore_scenes(config, records, scene, dropped=(), heir=None):
    """Add the scenes of ``records`` (``{id: record}``) that diyHue lacks, the way its
    loader does; return how many were added.

    A scene whose group or owner is gone is skipped, as diyHue skips it; one whose
    owner was revoked at this start (its name is in ``dropped``) passes to ``heir``.
    """
    added = 0
    for scene_id, record in records.items():
        if scene_id in config["scenes"]:
            continue
        try:
            data = copy.deepcopy(record)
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
            if data["owner"] in config["apiUsers"]:
                data["owner"] = config["apiUsers"][data["owner"]]
            elif heir is not None and data["owner"] in dropped:
                data["owner"] = heir
            else:
                continue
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


def _remove_stale(path):
    """Remove a snapshot that no longer matches diyHue's memory.

    When a stale snapshot that ``read`` would use stays, raise: diyHue then does not
    persist the change either (its scheduler retries the save), so the snapshot never
    holds a key or scene that diyHue's files have dropped. A file ``read`` rejects, or
    anything else at the path, can bring nothing back.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        _note(f"stale snapshot not removed: {type(error).__name__}")
        if _may_restore(path):
            raise


def _may_restore(path):
    """Whether ``read`` could use the file at ``path``; True when that is unknown."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True
    content = _read_bytes(path)
    # A regular file that cannot be read now may be read later.
    return content is None or _decode(content) is not None


def install(bridge_config, state):
    """Rewrite the snapshot after each primary save of users or scenes.

    Install it only after the restore: a start with lost files must not overwrite the
    snapshot before the restore has read it.
    """
    original = bridge_config.save_config

    def save_config(backup=False, resource="all", blocking=False):
        # The snapshot goes first: a stop between the two writes then leaves it ahead
        # of diyHue's files, never behind with a revoked key or a deleted scene.
        if not backup and resource in SAVED:
            with _lock:
                try:
                    written = write(state, capture(bridge_config.yaml_config))
                except Exception as error:  # Never fail diyHue's own save.
                    _note(f"snapshot not captured: {type(error).__name__}")
                    written = False
                if not written:
                    # A stale snapshot could bring a revoked key back; the next save
                    # writes a current one.
                    _remove_stale(Path(state) / SNAPSHOT_FILE)
        return original(backup=backup, resource=resource, blocking=blocking)

    bridge_config.save_config = save_config


_revocations = threading.Lock()


def _digest(username):
    return hashlib.sha256(username.encode()).hexdigest()


def is_revoked(digests, username):
    """Whether ``username`` is in the record's ``digests``."""
    return _digest(username) in digests


def revoked(state):
    """The digests of revoked API users; an empty set without a record, None when the
    record exists but cannot be read (it is kept for the owner to inspect)."""
    return _read_record(Path(state) / REVOKED_FILE)[0]


def _read_record(path):
    """``(digests, content)``: the content is None when there is no record, and the
    digests are None when the record cannot be read."""
    if not os.path.lexists(path):
        return set(), None
    content = _read_bytes(path)
    try:
        data = json.loads(content) if content is not None else None
    except (ValueError, RecursionError):
        data = None
    if (not isinstance(data, dict) or data.get("version") != VERSION
            or not isinstance(data.get("revoked"), list)
            or not all(isinstance(item, str) and len(item) == 64 for item in data["revoked"])):
        _note("revocation record unreadable")
        return None, content
    return set(data["revoked"]), content


def _change(state, user, add):
    """True when the change is on disk; False when the record is unchanged; None when
    neither the change nor the earlier record could be made durable."""
    with _revocations:
        path = Path(state) / REVOKED_FILE
        digests, earlier = _read_record(path)
        if digests is None:
            return False
        if add:
            digests.add(_digest(user.username))
        else:
            digests.discard(_digest(user.username))
        if len(digests) > REVOKED_LIMIT:
            _note("revocation not recorded: over the record limit")
            return False
        content = (json.dumps({"version": VERSION, "revoked": sorted(digests)}) + "\n").encode()
        try:
            _replace(path, content, durable=True)
        except NotDurable:
            _note("revocation record not on disk; putting the earlier one back")
            return False if _restore(path, earlier) else None
        except OSError as error:
            _note(f"revocation record not written: {type(error).__name__}")
            return False
        return True


def _sync_folder(folder):
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _restore(path, earlier):
    """Put the earlier record back durably; False when that fails too."""
    try:
        if earlier is None:
            path.unlink(missing_ok=True)
            _sync_folder(path.parent)
        else:
            _replace(path, earlier, durable=True)
    except OSError as error:
        _note(f"revocation record not restored: {type(error).__name__}")
        return False
    return True


def revoke(state, user):
    """Record the API ``user`` as revoked before diyHue deletes it; False when the
    record is unchanged (not written, or an existing record cannot be read), None when
    the disk may hold either record."""
    return _change(state, user, True)


def unrevoke(state, user):
    """Withdraw the record of ``user`` after diyHue did not delete it; the result is
    as for ``revoke``."""
    return _change(state, user, False)


def drop_revoked(config, digests, heir):
    """Remove the API users whose digest is in ``digests``; like diyHue's whitelist
    delete, their objects pass to ``heir``, which itself always stays. Return the
    removed user names."""
    dropped = [name for name, user in config["apiUsers"].items()
               if user is not heir and is_revoked(digests, name)]
    users = {id(config["apiUsers"][name]) for name in dropped}
    for resource in OWNED:
        for item in config.get(resource, {}).values():
            if id(getattr(item, "owner", None)) in users:
                item.owner = heir
    for name in dropped:
        del config["apiUsers"][name]
    return dropped


class PairingNames:
    """diyHue's ``uuid`` module for its pairing handler: ``uuid1`` never returns a
    value whose user name (plain, or the Hue Essentials form) is ``taken``.

    diyHue derives the new user name from ``uuid1`` and adds the user to the live
    whitelist at once, so the name has to be free before that, not after.
    """

    def __init__(self, module, taken):
        self._module = module
        self._taken = taken

    def __getattr__(self, name):
        return getattr(self._module, name)

    def uuid1(self, *args, **kwargs):
        value = self._module.uuid1(*args, **kwargs)
        while self._taken(value.hex) or self._taken("hueess" + value.hex[-26:]):
            value = self._module.uuid4()
        return value
