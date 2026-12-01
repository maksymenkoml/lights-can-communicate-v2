"""The identity snapshot keeps Hue API users and saved scenes outside diyHue's files."""

import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import unittest.mock
import weakref
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

import hue_identity  # noqa: E402
from hue_identity import (  # noqa: E402
    REVOKED_FILE,
    SNAPSHOT_FILE,
    capture,
    drop_revoked,
    group_id,
    install,
    is_revoked,
    keep_previous,
    lost,
    lost_users,
    read,
    restore_group_owners,
    restore_scenes,
    restore_users,
    revoke,
    revoked,
    saved_scenes,
    set_aside_unloadable_settings,
    unrevoke,
    write,
)

try:
    import yaml  # noqa: F401  (diyHue's dependency; the pinned image has it)
except ImportError:
    yaml = None

BRIDGE = "001788FFFE00FA01"


class User:
    def __init__(self, username, name, client_key, create_date="2026-01-01T00:00:00",
                 last_use_date="2026-01-02T00:00:00"):
        self.username = username
        self.name = name
        self.client_key = client_key
        self.create_date = create_date
        self.last_use_date = last_use_date

    def save(self):
        return {"name": self.name, "client_key": self.client_key,
                "create_date": self.create_date, "last_use_date": self.last_use_date}


class Lamp:
    def __init__(self, id_v1):
        self.id_v1 = id_v1


class Room:
    def __init__(self, id_v1, lights, id_v2="room-1-v2"):
        self.id_v1 = id_v1
        self.id_v2 = id_v2
        self.lights = [weakref.ref(lamp) for lamp in lights]


class Scene:
    def __init__(self, data):
        self.data = data
        self.id_v1 = data["id_v1"]
        self.lightstates = {}

    def save(self):
        return self.data.get("record")


def diyhue(users=(), scenes=None):
    lamps = {"1": Lamp("1"), "2": Lamp("2")}
    return {
        "config": {"bridgeid": BRIDGE, "whitelist": {}},
        "apiUsers": {user.username: user for user in users},
        "lights": lamps,
        "groups": {"0": Room("0", lamps.values(), "all"), "1": Room("1", lamps.values())},
        "scenes": scenes or {},
    }


def snapshot(users=None, scenes=None, bridgeid=BRIDGE, groups=None):
    return {"version": 1, "bridgeid": bridgeid,
            "users": users if users is not None else {},
            "scenes": scenes if scenes is not None else {},
            "groups": groups if groups is not None else {}}


USER = {"name": "Hue#iPhone", "client_key": "AB" * 16,
        "create_date": "2026-11-13T10:00:00", "last_use_date": "2026-11-30T10:00:00"}
GROUP_SCENE = {"id_v2": "8c0d2f9e-0000-4000-8000-000000000001", "name": "Vapor wave",
               "appdata": {}, "owner": "app-user", "type": "GroupScene", "picture": "",
               "image": None, "recycle": False, "lastupdated": "2026-11-13T10:00:00",
               "lights": ["1", "2"], "lightstates": {"1": {"on": True}, "2": {"on": False}},
               "group": "1", "palette": {"color": []}, "speed": 0.5}


class CaptureTests(unittest.TestCase):
    def test_capture_records_bridge_users_and_scene_records(self):
        record = dict(GROUP_SCENE)
        config = diyhue(users=[User("app-user", **USER)],
                        scenes={"5": Scene({"id_v1": "5", "record": record}),
                                "6": Scene({"id_v1": "6", "record": False})})
        self.assertEqual(capture(config), {
            "version": 1, "bridgeid": BRIDGE,
            "users": {"app-user": USER},
            "scenes": {"5": record},
            "groups": {"1": "room-1-v2"},
        })


    def test_capture_keeps_only_the_user_fields_the_snapshot_reads(self):
        user = User("app-user", **USER)
        user.save = lambda: {**USER, "added_later": 1}
        self.assertEqual(capture(diyhue(users=[user]))["users"], {"app-user": USER})


class FileTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="tmp_identity-")
        self.state = Path(self.folder.name)
        self.path = self.state / SNAPSHOT_FILE

    def tearDown(self):
        self.folder.cleanup()

    def test_write_then_read_round_trip_with_owner_only_mode(self):
        data = snapshot(users={"app-user": USER}, scenes={"5": GROUP_SCENE})
        write(self.state, data)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(read(self.state), data)
        self.assertEqual(sorted(item.name for item in self.state.iterdir()), [SNAPSHOT_FILE])

    def test_write_replaces_a_planted_link_without_following_it(self):
        target = self.state / "elsewhere"
        target.write_text("keep")
        self.path.symlink_to(target)
        write(self.state, snapshot())
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse(self.path.is_symlink())

    def test_an_oversized_snapshot_is_not_written(self):
        write(self.state, snapshot())
        before = self.path.read_text()
        record = {**GROUP_SCENE, "appdata": {"data": "x" * hue_identity.LIMIT}}
        write(self.state, snapshot(scenes={"5": record}))
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(sorted(item.name for item in self.state.iterdir()), [SNAPSHOT_FILE])

    def test_write_to_an_unwritable_folder_reports_and_returns(self):
        missing = self.state / "gone"
        write(missing, snapshot())  # must not raise
        self.assertFalse(missing.exists())

    def test_read_ignores_a_link(self):
        target = self.state / "elsewhere"
        target.write_text(json.dumps(snapshot()))
        self.path.symlink_to(target)
        self.assertIsNone(read(self.state))

    def test_read_ignores_a_folder(self):
        self.path.mkdir()
        self.assertIsNone(read(self.state))

    def test_read_ignores_an_oversized_file(self):
        self.path.write_text(" " * (hue_identity.LIMIT + 1))
        self.assertIsNone(read(self.state))

    def test_read_ignores_missing_and_malformed_records(self):
        bad = [
            "not json", "[]", json.dumps({**snapshot(), "version": 2}),
            json.dumps({**snapshot(), "bridgeid": 5}),
            json.dumps({**snapshot(), "users": []}),
            json.dumps({**snapshot(), "scenes": []}),
            json.dumps(snapshot(users={"app-user": {**USER, "name": 5}})),
            json.dumps(snapshot(users={"app-user": {"name": "x"}})),
            json.dumps(snapshot(scenes={"5": "record"})),
            json.dumps({key: value for key, value in snapshot().items() if key != "groups"}),
            json.dumps(snapshot(groups={"1": 5})),
            "[" * 100000,
        ]
        self.assertIsNone(read(self.state))
        for content in bad:
            with self.subTest(content=content[:40]):
                self.path.write_text(content)
                self.assertIsNone(read(self.state))

    def test_read_accepts_a_user_without_a_client_key(self):
        data = snapshot(users={"probe": {**USER, "client_key": None}})
        self.path.write_text(json.dumps(data))
        self.assertEqual(read(self.state), data)

    def test_keep_previous_copies_the_snapshot_and_keeps_it(self):
        # An interrupted start must still find the snapshot for the next attempt.
        write(self.state, snapshot())
        before = self.path.read_text()
        keep_previous(self.state)
        previous = self.state / "hue-identity.prev.json"
        self.assertEqual(previous.read_text(), before)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(stat.S_IMODE(previous.stat().st_mode), 0o600)
        self.path.unlink()
        keep_previous(self.state)  # Nothing to keep: the earlier one stays.
        self.assertEqual(previous.read_text(), before)
        self.assertEqual(sorted(item.name for item in self.state.iterdir()),
                         ["hue-identity.prev.json"])

    def test_keep_previous_leaves_a_link_alone(self):
        target = self.state / "elsewhere"
        target.write_text("keep")
        self.path.symlink_to(target)
        keep_previous(self.state)
        self.assertTrue(self.path.is_symlink())
        self.assertFalse((self.state / "hue-identity.prev.json").exists())

    @unittest.skipIf(yaml is None, "Requires PyYAML (diyHue's dependency)")
    def test_saved_scenes_reads_the_scenes_file(self):
        resource = self.state / "scenes.yaml"
        self.assertIsNone(saved_scenes(resource))
        resource.write_text("  \n")
        self.assertIsNone(saved_scenes(resource))
        # diyHue writes {} after the last scene is deleted: that is the truth.
        resource.write_text("{}\n")
        self.assertEqual(saved_scenes(resource), {})
        resource.write_text("'5':\n  name: x\n12:\n  name: y\n'7': bad\n")
        self.assertEqual(saved_scenes(resource), {"5": {"name": "x"}, "12": {"name": "y"}})
        resource.write_text("- not a mapping\n")
        self.assertIsNone(saved_scenes(resource))
        resource.write_text("'5': [\n")
        self.assertIsNone(saved_scenes(resource))

    @unittest.skipIf(yaml is None, "Requires PyYAML (diyHue's dependency)")
    def test_only_settings_diyhue_cannot_start_with_are_set_aside(self):
        resource = self.state / "config.yaml"
        moved = self.state / "config.yaml.lost"
        # diyHue reads swversion and apiversion at start and walks a whitelist it finds.
        good = "swversion: '1978545030'\napiversion: 1.78.0\nwhitelist: {}\n"
        for content, expected in (("{}\n", True), ("  \n", True), ("- a\n", True),
                                  ("'x': [\n", True), ("name: Office\n", True),
                                  ("swversion: x\napiversion: 1.78.0\n", True),
                                  ("swversion: '1'\napiversion: 7\n", True),
                                  (good + "whitelist: []\n", True),
                                  ("swversion: .inf\napiversion: 1.78.0\nwhitelist: {}\n", True),
                                  ("swversion: 1978545030\napiversion: 1.78.0\n", False),
                                  (good, False)):
            with self.subTest(content=content):
                moved.unlink(missing_ok=True)
                resource.write_text(content)
                set_aside_unloadable_settings(resource)
                self.assertEqual(moved.exists(), expected)
                self.assertEqual(resource.exists(), not expected)

    @unittest.skipIf(yaml is None, "Requires PyYAML (diyHue's dependency)")
    def test_users_are_lost_without_a_loadable_whitelist(self):
        resource = self.state / "config.yaml"
        self.assertTrue(lost_users(resource))
        for content, expected in (("{}\n", True),
                                  # diyHue always writes the whitelist, even empty.
                                  ("swversion: 1978545030\napiversion: 1.78.0\n", True),
                                  ("swversion: 1\napiversion: 1.78.0\nwhitelist: {}\n", False)):
            with self.subTest(content=content):
                resource.write_text(content)
                self.assertEqual(lost_users(resource), expected)

    def test_set_aside_ignores_a_missing_settings_file(self):
        set_aside_unloadable_settings(self.state / "config.yaml")
        self.assertEqual(list(self.state.iterdir()), [])

    def test_lost_means_missing_or_blank(self):
        resource = self.state / "scenes.yaml"
        self.assertTrue(lost(resource))
        # An empty mapping is what diyHue writes for no records: not lost.
        for content, expected in (("", True), ("  \n", True), ("{}\n", False),
                                  ("'5':\n  name: x\n", False)):
            with self.subTest(content=content):
                resource.write_text(content)
                self.assertEqual(lost(resource), expected)


class RestoreTests(unittest.TestCase):
    def test_group_id_gives_the_recorded_id_of_a_group(self):
        data = snapshot(groups={"1": "room-1-v2"})
        self.assertEqual(group_id(data, "1"), "room-1-v2")
        self.assertIsNone(group_id(data, "2"))
        self.assertIsNone(group_id(None, "1"))

    def test_restore_users_adds_users_and_the_whitelist(self):
        config = diyhue(users=[User("probe", "selftest", None)])
        added = restore_users(config, snapshot(users={"app-user": USER,
                                                      "probe": {**USER, "name": "old"}}), User)
        self.assertEqual(added, 1)
        self.assertEqual(config["apiUsers"]["app-user"].save(), USER)
        self.assertEqual(config["apiUsers"]["probe"].name, "selftest")
        self.assertEqual(config["config"]["whitelist"]["app-user"], USER)

    def test_restore_group_scene_links_group_lights_owner_and_states(self):
        config = diyhue(users=[User("app-user", **USER)])
        added = restore_scenes(config, {"5": GROUP_SCENE}, Scene)
        self.assertEqual(added, 1)
        scene = config["scenes"]["5"]
        self.assertEqual(scene.data["id_v1"], "5")
        self.assertIs(scene.data["group"](), config["groups"]["1"])
        self.assertIs(scene.data["lights"], config["groups"]["1"].lights)
        self.assertIs(scene.data["owner"], config["apiUsers"]["app-user"])
        self.assertEqual(scene.lightstates, {config["lights"]["1"]: {"on": True},
                                             config["lights"]["2"]: {"on": False}})
        self.assertEqual(GROUP_SCENE["group"], "1")  # The snapshot is not changed.

    def test_restore_light_scene_keeps_known_lights(self):
        config = diyhue(users=[User("app-user", **USER)])
        record = {**GROUP_SCENE, "type": "LightScene", "lights": ["2", "9"]}
        del record["group"]
        restore_scenes(config, {"7": record}, Scene)
        lights = config["scenes"]["7"].data["lights"]
        self.assertEqual([light() for light in lights], [config["lights"]["2"]])

    def test_restore_skips_scenes_with_a_gone_group_or_owner_and_existing_ids(self):
        config = diyhue(users=[User("app-user", **USER)],
                        scenes={"5": Scene({"id_v1": "5", "record": None})})
        kept = config["scenes"]["5"]
        added = restore_scenes(config, {
            "5": GROUP_SCENE,
            "6": {**GROUP_SCENE, "group": "42"},
            "7": {**GROUP_SCENE, "owner": "gone"},
            "8": {**GROUP_SCENE, "type": "GroupScene", "lights": "bad"},
            "9": GROUP_SCENE,
        }, Scene)
        self.assertEqual(added, 2)
        self.assertIs(config["scenes"]["5"], kept)
        self.assertEqual(sorted(config["scenes"]), ["5", "8", "9"])

    def test_a_scene_of_a_revoked_user_comes_back_owned_by_the_heir(self):
        heir = User("probe", "selftest", None)
        config = diyhue(users=[heir])
        added = restore_scenes(config, {"5": GROUP_SCENE}, Scene,
                               dropped={"app-user"}, heir=heir)
        self.assertEqual(added, 1)
        self.assertIs(config["scenes"]["5"].data["owner"], heir)

    def test_group_owners_lost_with_the_users_file_get_a_user_again(self):
        # diyHue loads groups with owner None when it has no users; saving them fails.
        config = diyhue(users=[User("probe", "selftest", None), User("app-user", **USER)])
        orphan, kept = config["groups"]["1"], Room("2", [])
        orphan.owner, kept.owner = None, config["apiUsers"]["app-user"]
        config["groups"]["2"] = kept
        restore_group_owners(config, Path("missing-groups.yaml"))
        self.assertIs(orphan.owner, config["apiUsers"]["probe"])
        self.assertIs(kept.owner, config["apiUsers"]["app-user"])
        self.assertFalse(hasattr(config["groups"]["0"], "owner"))

    @unittest.skipIf(yaml is None, "Requires PyYAML (diyHue's dependency)")
    def test_group_owners_follow_the_groups_file(self):
        config = diyhue(users=[User("probe", "selftest", None), User("app-user", **USER)])
        config["groups"]["1"].owner = None
        with tempfile.TemporaryDirectory(prefix="tmp_identity-") as folder:
            groups = Path(folder) / "groups.yaml"
            groups.write_text("'1':\n  owner: app-user\n")
            restore_group_owners(config, groups)
        self.assertIs(config["groups"]["1"].owner, config["apiUsers"]["app-user"])

    def test_without_users_an_orphan_group_has_no_owner(self):
        config = diyhue()
        config["groups"]["1"].owner = None
        restore_group_owners(config, Path("missing-groups.yaml"))
        self.assertFalse(hasattr(config["groups"]["1"], "owner"))

    def test_a_broken_record_skips_only_that_scene(self):
        config = diyhue(users=[User("app-user", **USER)])

        class Picky(Scene):
            def __init__(self, data):
                if data["name"] == "broken":
                    raise KeyError("name")
                if data["name"] == "odd":
                    raise IndexError("palette")
                super().__init__(data)

        added = restore_scenes(config, {
            "5": {**GROUP_SCENE, "name": "broken"}, "6": GROUP_SCENE,
            "7": {**GROUP_SCENE, "name": "odd"}}, Picky)
        self.assertEqual(added, 1)
        self.assertEqual(sorted(config["scenes"]), ["6"])


class Owned:
    def __init__(self, owner):
        self.owner = owner


class RevocationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="tmp_revoked-")
        self.state = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_a_revocation_is_recorded_as_a_digest_only(self):
        self.assertEqual(revoked(self.state), set())
        self.assertTrue(revoke(self.state, User("a" * 32, "Hue#iPhone", "AB" * 16)))
        self.assertTrue(revoke(self.state, User("hueess-key", "Hue Essentials", None)))
        path = self.state / REVOKED_FILE
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertNotIn("a" * 32, path.read_text())
        self.assertNotIn("hueess-key", path.read_text())
        self.assertEqual(len(revoked(self.state)), 2)
        self.assertTrue(revoke(self.state, User("a" * 32, "Hue#iPhone", "AB" * 16)))
        self.assertEqual(len(revoked(self.state)), 2)

    def test_a_failed_write_reports_the_revocation_as_not_recorded(self):
        with unittest.mock.patch("hue_identity._replace", side_effect=OSError(28, "No space")):
            self.assertFalse(revoke(self.state, User("a" * 32, "Hue#iPhone", None)))
        self.assertEqual(revoked(self.state), set())

    def test_an_unreadable_record_is_kept_and_refuses_new_revocations(self):
        path = self.state / REVOKED_FILE
        path.write_text("not json")
        self.assertIsNone(revoked(self.state))
        self.assertFalse(revoke(self.state, User("a" * 32, "Hue#iPhone", None)))
        self.assertEqual(path.read_text(), "not json")

    def test_a_revoked_name_stays_revoked_whatever_its_record_says(self):
        # The name is the key a client presents; the pairing flow never issues a
        # revoked name again (see is_revoked).
        old = User("hueess" + "c" * 26, "Hue Essentials", None, create_date="2026-11-30T10:00:00")
        self.assertTrue(revoke(self.state, old))
        self.assertTrue(is_revoked(revoked(self.state), old.username))
        self.assertFalse(is_revoked(revoked(self.state), "d" * 32))
        same = User(old.username, "Hue Essentials", None, create_date="2026-11-30T10:05:00")
        heir = User("p" * 32, "probe", None)
        config = diyhue(users=[same, heir])
        self.assertEqual(drop_revoked(config, revoked(self.state), heir), [old.username])

    def test_a_revocation_can_be_withdrawn_when_diyhue_did_not_delete(self):
        app, other = User("a" * 32, "Hue#iPhone", None), User("b" * 32, "Sync", None)
        self.assertTrue(revoke(self.state, app))
        self.assertTrue(revoke(self.state, other))
        self.assertTrue(unrevoke(self.state, app))
        self.assertFalse(is_revoked(revoked(self.state), app.username))
        self.assertTrue(is_revoked(revoked(self.state), other.username))

    def folder_sync_failing(self, times):
        real, failures = os.fsync, []

        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode) and len(failures) < times:
                failures.append(fd)
                raise OSError(5, "I/O error")
            return real(fd)

        return unittest.mock.patch("hue_identity.os.fsync", side_effect=fsync)

    def test_a_revocation_that_does_not_reach_the_disk_is_refused_and_rolled_back(self):
        # Without the folder sync the rename may not survive a power loss, so the
        # removal is not acknowledged; the earlier record is put back durably.
        earlier = User("b" * 32, "Sync", None)
        self.assertTrue(revoke(self.state, earlier))
        with self.folder_sync_failing(1):
            self.assertIs(revoke(self.state, User("a" * 32, "Hue#iPhone", None)), False)
        self.assertFalse(is_revoked(revoked(self.state), "a" * 32))
        self.assertTrue(is_revoked(revoked(self.state), earlier.username))

    def test_a_rollback_that_does_not_reach_the_disk_is_indeterminate(self):
        with self.folder_sync_failing(2):
            self.assertIsNone(revoke(self.state, User("a" * 32, "Hue#iPhone", None)))

    def test_a_failure_before_the_rename_leaves_the_record_untouched(self):
        earlier = User("b" * 32, "Sync", None)
        self.assertTrue(revoke(self.state, earlier))
        kept = (self.state / REVOKED_FILE).read_bytes()
        real = hue_identity._read_bytes
        calls = []

        def read_once(path):
            calls.append(path)
            return real(path) if len(calls) == 1 else None

        with unittest.mock.patch("hue_identity._read_bytes", side_effect=read_once), \
                unittest.mock.patch("hue_identity.tempfile.mkstemp",
                                    side_effect=OSError(28, "No space")):
            self.assertIs(revoke(self.state, User("a" * 32, "Hue#iPhone", None)), False)
        self.assertEqual(len(calls), 1)
        self.assertEqual((self.state / REVOKED_FILE).read_bytes(), kept)

    def test_the_heir_is_never_dropped(self):
        heir = User("p" * 32, "probe", None)
        self.assertTrue(revoke(self.state, heir))
        config = diyhue(users=[heir])
        self.assertEqual(drop_revoked(config, revoked(self.state), heir), [])
        self.assertIs(config["apiUsers"][heir.username], heir)

    def test_the_record_and_its_folder_entry_reach_the_disk(self):
        synced = []
        real = os.fsync
        with unittest.mock.patch("hue_identity.os.fsync",
                                 side_effect=lambda fd: synced.append(
                                     stat.S_ISDIR(os.fstat(fd).st_mode)) or real(fd)):
            self.assertTrue(revoke(self.state, User("a" * 32, "Hue#iPhone", None)))
        self.assertEqual(synced, [False, True])

    def test_revoked_users_leave_and_their_objects_pass_to_the_heir(self):
        app, kept, heir = User("a" * 32, "Hue#iPhone", "AB" * 16), User("b" * 32, "Sync", None), \
            User("c" * 32, "probe", None)
        config = diyhue(users=[app, kept, heir])
        scene, other = Owned(app), Owned(kept)
        config["scenes"] = {"s1": scene, "s2": other}
        config["groups"]["1"].owner = app
        config["groups"]["0"].owner = kept
        self.assertTrue(revoke(self.state, app))
        dropped = drop_revoked(config, revoked(self.state), heir)
        self.assertEqual(dropped, [app.username])
        self.assertEqual(sorted(config["apiUsers"]), [kept.username, heir.username])
        self.assertIs(scene.owner, heir)
        self.assertIs(config["groups"]["1"].owner, heir)
        self.assertIs(other.owner, kept)
        self.assertIs(config["groups"]["0"].owner, kept)


class Bridge:
    def __init__(self, config):
        self.yaml_config = config
        self.saves = []

    def save_config(self, backup=False, resource="all", blocking=False):
        self.saves.append((backup, resource, blocking))
        return "saved"


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="tmp_identity-")
        self.state = Path(self.folder.name)
        self.path = self.state / SNAPSHOT_FILE

    def tearDown(self):
        self.folder.cleanup()

    def test_primary_saves_of_users_or_scenes_rewrite_the_snapshot(self):
        config = diyhue(users=[User("app-user", **USER)])
        bridge = Bridge(config)
        install(bridge, self.state)
        for resource in ("all", "config", "scenes"):
            with self.subTest(resource=resource):
                self.path.unlink(missing_ok=True)
                self.assertEqual(bridge.save_config(backup=False, resource=resource), "saved")
                self.assertEqual(read(self.state)["users"], {"app-user": USER})
        self.assertEqual(bridge.saves[-1], (False, "scenes", False))

    def test_a_deleted_user_leaves_the_snapshot(self):
        config = diyhue(users=[User("app-user", **USER), User("probe", "selftest", None)])
        bridge = Bridge(config)
        install(bridge, self.state)
        bridge.save_config()
        del config["apiUsers"]["app-user"]
        bridge.save_config(resource="config")
        self.assertEqual(sorted(read(self.state)["users"]), ["probe"])

    def test_backup_and_other_resources_do_not_write(self):
        bridge = Bridge(diyhue())
        install(bridge, self.state)
        bridge.save_config(backup=True)
        bridge.save_config(resource="lights")
        bridge.save_config(False, "groups", True)
        self.assertFalse(self.path.exists())
        self.assertEqual(len(bridge.saves), 3)

    def test_a_failing_capture_never_breaks_the_save(self):
        config = diyhue()
        del config["apiUsers"]
        bridge = Bridge(config)
        install(bridge, self.state)
        self.assertEqual(bridge.save_config(), "saved")
        self.assertFalse(self.path.exists())

    def test_the_snapshot_is_written_before_diyhue_saves(self):
        # A stop between the two writes then never leaves a revoked key or a deleted
        # scene in the snapshot while diyHue's file has dropped it.
        config = diyhue(users=[User("app-user", **USER)])
        bridge = Bridge(config)
        seen = []

        def save(**kwargs):
            seen.append(read(self.state))
            raise OSError("disk")
        bridge.save_config = save
        install(bridge, self.state)
        with self.assertRaises(OSError):
            bridge.save_config(resource="config")
        self.assertEqual(seen[0]["users"], {"app-user": USER})

    def test_a_failed_snapshot_write_removes_the_stale_snapshot(self):
        config = diyhue(users=[User("app-user", **USER), User("probe", "selftest", None)])
        bridge = Bridge(config)
        install(bridge, self.state)
        bridge.save_config()
        self.assertIn("app-user", read(self.state)["users"])
        del config["apiUsers"]["app-user"]  # Revoked.
        original = hue_identity.tempfile.mkstemp

        def full(*args, **kwargs):
            raise OSError(28, "No space left on device")
        hue_identity.tempfile.mkstemp = full
        try:
            self.assertEqual(bridge.save_config(resource="config"), "saved")
        finally:
            hue_identity.tempfile.mkstemp = original
        self.assertFalse(self.path.exists())

    def test_a_stale_snapshot_that_cannot_be_removed_stops_the_save(self):
        # Neither a current snapshot nor none: diyHue must not persist the revocation
        # while the old snapshot could bring the key back; its scheduler retries.
        config = diyhue(users=[User("app-user", **USER), User("probe", "selftest", None)])
        bridge = Bridge(config)
        install(bridge, self.state)
        bridge.save_config()
        del config["apiUsers"]["app-user"]
        saves = len(bridge.saves)
        original_mkstemp, original_unlink = hue_identity.tempfile.mkstemp, Path.unlink

        def full(*args, **kwargs):
            raise OSError(28, "No space left on device")

        def stuck(path, missing_ok=False):
            if path.name == SNAPSHOT_FILE:
                raise PermissionError(1, "Operation not permitted")
            return original_unlink(path, missing_ok=missing_ok)
        hue_identity.tempfile.mkstemp, Path.unlink = full, stuck
        try:
            with self.assertRaises(OSError):
                bridge.save_config(resource="config")
        finally:
            hue_identity.tempfile.mkstemp, Path.unlink = original_mkstemp, original_unlink
        self.assertEqual(len(bridge.saves), saves)

    def test_an_unusable_stale_file_does_not_stop_the_save(self):
        # read() rejects it, so it cannot bring anything back.
        config = diyhue(users=[User("app-user", **USER)])
        bridge = Bridge(config)
        install(bridge, self.state)
        self.path.write_text("{}\n")
        original_mkstemp, original_unlink = hue_identity.tempfile.mkstemp, Path.unlink

        def full(*args, **kwargs):
            raise OSError(28, "No space left on device")

        def stuck(path, missing_ok=False):
            if path.name == SNAPSHOT_FILE:
                raise PermissionError(1, "Operation not permitted")
            return original_unlink(path, missing_ok=missing_ok)
        hue_identity.tempfile.mkstemp, Path.unlink = full, stuck
        try:
            self.assertEqual(bridge.save_config(resource="config"), "saved")
        finally:
            hue_identity.tempfile.mkstemp, Path.unlink = original_mkstemp, original_unlink

    def test_a_snapshot_path_that_is_no_file_does_not_stop_the_save(self):
        # read() never trusts a folder or a link there, so nothing stale can come back.
        bridge = Bridge(diyhue())
        install(bridge, self.state)
        self.path.mkdir()
        self.assertEqual(bridge.save_config(), "saved")

    def test_concurrent_saves_leave_one_complete_file(self):
        users = [User(f"user-{index}", **USER) for index in range(50)]
        bridge = Bridge(diyhue(users=users))
        install(bridge, self.state)
        threads = [threading.Thread(target=bridge.save_config) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(read(self.state)["users"]), 50)
        self.assertEqual(sorted(item.name for item in self.state.iterdir()), [SNAPSHOT_FILE])
        self.assertEqual(os.listdir(self.state), [SNAPSHOT_FILE])


if __name__ == "__main__":
    unittest.main()
