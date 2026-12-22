"""Rooms of connected lights: the room index and one layout per room (#78 stage 1)."""

import errno
import json
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from desk_layout import LayoutStore, validate_layout  # noqa: E402
from lamp_names import LampNames  # noqa: E402
from rooms import (  # noqa: E402
    EDIT_LOCK_FILE,
    FIRST_ROOM,
    NamesUnavailable,
    RoomRefused,
    Rooms,
    validate_index,
)
from test_desk_layout import layout  # noqa: E402

SECOND = "room-0a1b2c3d"
ROLES = ("govee-left", "govee-right", "hue-monitor", "play-left", "play-center", "play-right")


def current(name="Office", rows=None, version=None, **changes):
    """A current layout with the six migrated rows (or only ``rows``). A ``version`` of 9
    stands for a stored file from before the name store: its role rows may carry names."""
    data = validate_layout(layout())
    if version is not None:
        data["version"] = version
    data["room"] = name
    if rows is not None:
        data["devices"] = [row for row in data["devices"] if row["id"] in rows]
    for row in data["devices"]:
        row.update(changes.get(row["id"], {}))
    return data


class RoomsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_rooms_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)

    def two_rooms(self, sync=FIRST_ROOM):
        """Office holds every light except play-right, which is in the bedroom."""
        (self.state / "rooms").mkdir(exist_ok=True)
        office = current("Office", rows=[role for role in ROLES if role != "play-right"])
        bedroom = current("Bedroom", rows=["play-right"], version=9,
                          **{"play-right": {"scale": 40, "sceneScale": 30, "name": "Bed"}})
        (self.state / "rooms" / (FIRST_ROOM + ".json")).write_text(json.dumps(office))
        (self.state / "rooms" / (SECOND + ".json")).write_text(json.dumps(bedroom))
        (self.state / "rooms.json").write_text(json.dumps({
            "version": 1, "rooms": [FIRST_ROOM, SECOND],
            "lights": {"play-right": SECOND}, "sync": sync}))
        return Rooms(self.state)

    def test_the_single_layout_is_the_first_room_with_every_light_and_sync(self):
        data = current(version=9, **{"govee-left": {"sceneScale": 40, "name": "Left"}})
        (self.state / "desk-layout.json").write_text(json.dumps(data))
        rooms, single = Rooms(self.state), LayoutStore(self.state / "desk-layout.json")
        self.assertEqual(rooms.index(), {"version": 1, "rooms": [FIRST_ROOM], "lights": {},
                                         "sync": FIRST_ROOM, "default": FIRST_ROOM})
        for role in ROLES:
            self.assertEqual(rooms.scale(role, 1), single.scale(role, 1))
            self.assertEqual(rooms.scene_scale(role, 1), single.scene_scale(role, 1))
            self.assertEqual(rooms.enabled(role), single.enabled(role))
            self.assertEqual(rooms.present(role), single.present(role))
            self.assertEqual(rooms.calibration(role), single.calibration(role))
        self.assertEqual(rooms.legacy_role_names(), single.legacy_role_names())
        self.assertEqual(rooms.legacy_role_names(), {"govee-left": "Left"})
        self.assertEqual(rooms.scene_fade(), single.scene_fade())
        self.assertEqual(rooms.sync_off_roles(), single.sync_off_roles())
        self.assertEqual(rooms.sync_profile(), single.sync_profile())
        # Nothing is written by reading.
        self.assertFalse((self.state / "rooms.json").exists())

    def test_a_fresh_install_has_the_sync_box_in_no_room(self):
        rooms = Rooms(self.state)
        self.assertIsNone(rooms.sync_room())
        self.assertFalse(rooms.enabled("govee-left"))
        self.assertTrue(rooms.present("govee-left"))
        self.assertEqual(rooms.scale("govee-left", 0.7), 0.7)
        self.assertIsNone(rooms.sync_profile())
        self.assertIsNone(rooms.scene_fade())
        self.assertIsNone(rooms.layout_for("govee-left"))
        # Connecting a lamp first records its room, and the box stays in none.
        rooms.place("govee-left", FIRST_ROOM)
        self.assertIsNone(Rooms(self.state).sync_room())

    def test_the_first_write_creates_the_room_files_and_removes_the_single_layout(self):
        (self.state / "desk-layout.json").write_text(json.dumps(current()))
        rooms = Rooms(self.state)
        before = rooms.sync_profile()
        result = rooms.save(FIRST_ROOM, current("Office", **{"play-left": {"scale": 55}}))
        self.assertFalse((self.state / "desk-layout.json").exists())
        self.assertEqual(json.loads((self.state / "rooms" / (FIRST_ROOM + ".json")).read_text()),
                         result["layout"])
        self.assertEqual(json.loads((self.state / "rooms.json").read_text()),
                         {"version": 1, "rooms": [FIRST_ROOM], "lights": {},
                          "sync": FIRST_ROOM, "default": FIRST_ROOM})
        self.assertEqual(rooms.scale("play-left", 1), 0.55)
        self.assertEqual(before["enabled_roles"], rooms.sync_profile()["enabled_roles"])
        with self.assertRaises(ValueError):
            rooms.save(SECOND, current())

    def test_a_light_takes_its_values_from_its_own_room(self):
        rooms = self.two_rooms()
        self.assertEqual(rooms.room_of("play-right"), SECOND)
        self.assertEqual(rooms.room_of("govee-left"), FIRST_ROOM)  # not recorded: first room
        self.assertEqual(rooms.scene_scale("play-right", 1), 0.3)
        self.assertEqual(rooms.legacy_role_names()["play-right"], "Bed")
        self.assertTrue(rooms.present("play-right"))
        self.assertEqual(rooms.layout_for("play-right")["room"], "Bedroom")

    def test_rooms_legacy_role_names_keep_each_lights_room(self):
        rooms = self.two_rooms()
        office = current("Office", version=9, rows=[r for r in ROLES if r != "play-right"],
                         **{"govee-left": {"name": "Desk left"},
                            "play-left": {"name": "Left Play"}})
        # The office file also names play-right, a light of the bedroom: it does not count.
        office["devices"].append({**current(rows=["play-right"])["devices"][0],
                                  "name": "Stray"})
        (self.state / "rooms" / (FIRST_ROOM + ".json")).write_text(json.dumps(office))
        self.assertEqual(rooms.legacy_role_names(),
                         {"govee-left": "Desk left", "play-left": "Left Play",
                          "play-right": "Bed"})
        # Names are read from the raw files; a saved room (version 10) has none.
        rooms.save(SECOND, current("Bedroom", rows=["play-right"]))
        self.assertEqual(rooms.legacy_role_names(),
                         {"govee-left": "Desk left", "play-left": "Left Play"})

    def test_a_failing_names_guard_blocks_every_layout_write(self):
        data = current(version=9, **{"govee-left": {"name": "Left"}})
        (self.state / "desk-layout.json").write_text(json.dumps(data))
        before = (self.state / "desk-layout.json").read_text()
        calls = []

        def guard():
            calls.append(1)
            raise OSError("names store unwritable")

        rooms = Rooms(self.state)
        rooms.before_write = guard
        for change in (lambda: rooms.save(FIRST_ROOM, current()),
                       lambda: rooms.create("Bedroom"),
                       lambda: rooms.rename(FIRST_ROOM, "Den")):
            with self.assertRaises(NamesUnavailable):
                change()
        self.assertEqual(len(calls), 3)
        # Nothing was written: the old layout and its role name are still there.
        self.assertEqual((self.state / "desk-layout.json").read_text(), before)
        self.assertFalse((self.state / "rooms.json").exists())
        self.assertEqual(rooms.legacy_role_names(), {"govee-left": "Left"})
        rooms.before_write = lambda: calls.append(1)
        rooms.save(FIRST_ROOM, current())
        self.assertEqual(len(calls), 4)

    def files(self):
        """Every saved room file with its bytes."""
        return {str(path.relative_to(self.state)): path.read_bytes()
                for path in self.state.rglob("*.json")}

    def test_a_failing_names_guard_changes_no_file_in_any_mutator(self):
        changes = {
            "save": lambda rooms: rooms.save(SECOND, current("Bedroom", rows=["play-right"])),
            "create": lambda rooms: rooms.create("Kitchen"),
            "rename": lambda rooms: rooms.rename(SECOND, "Den"),
            "reorder": lambda rooms: rooms.reorder([SECOND, FIRST_ROOM]),
            "delete": lambda rooms: rooms.delete(SECOND, []),
            "move": lambda rooms: rooms.move("play-right", FIRST_ROOM),
            "place": lambda rooms: rooms.place("play-left", SECOND),
            "place_sync_box": lambda rooms: rooms.place_sync_box(None)}
        for name, change in changes.items():
            with self.subTest(change=name):
                rooms = self.two_rooms()
                before = self.files()
                rooms.before_write = mock.Mock(side_effect=OSError("names store unwritable"))
                with self.assertRaises(NamesUnavailable):
                    change(rooms)
                self.assertEqual(self.files(), before)
                rooms.before_write.assert_called_once_with()

    def test_the_names_guard_runs_once_and_never_in_a_restore(self):
        for materialized in (False, True):
            with self.subTest(materialized=materialized):
                if materialized:
                    rooms = self.two_rooms()
                else:
                    (self.state / "desk-layout.json").write_text(json.dumps(current()))
                    rooms = Rooms(self.state)
                calls = []

                def guard(calls=calls):
                    # A second call would fail halfway through the change.
                    calls.append(1)
                    if len(calls) > 1:
                        raise OSError("names store unwritable")

                rooms.before_write = guard
                before = rooms.state()
                rooms.create("Kitchen")
                rooms.restore(before)
                self.assertEqual(calls, [1])
                self.assertEqual(rooms.state(), before)

    def test_an_unreadable_room_index_gives_no_partial_seed(self):
        rooms = self.two_rooms()
        office = current("Office", version=9, rows=[r for r in ROLES if r != "play-right"],
                         **{"govee-left": {"name": "Desk left"}})
        (self.state / "rooms" / (FIRST_ROOM + ".json")).write_text(json.dumps(office))
        names = LampNames(self.state / "lamp-names.json", seed=rooms.legacy_role_names)
        read_text, failures = Path.read_text, [1]

        def flaky(path, *args, **kwargs):
            if path.name == "rooms.json" and failures:
                failures.pop()
                raise OSError(errno.EIO, "io")
            return read_text(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", flaky):
            with self.assertRaises(OSError):
                names.ensure_seeded()
            self.assertFalse((self.state / "lamp-names.json").exists())
            names.ensure_seeded()
        self.assertEqual(names.names(), {"govee-left": "Desk left", "play-right": "Bed"})

    def test_a_corrupt_room_index_gives_no_seed_and_refuses_the_write(self):
        rooms = self.two_rooms()
        (self.state / "rooms.json").write_text("{not json")
        names = LampNames(self.state / "lamp-names.json", seed=rooms.legacy_role_names)
        rooms.before_write = names.ensure_seeded
        before = self.files()
        with self.assertRaises(OSError):
            rooms.legacy_role_names()
        with self.assertRaises(NamesUnavailable):
            rooms.create("Kitchen")
        self.assertEqual(self.files(), before)

    def test_sync_drives_only_the_lights_of_the_sync_room(self):
        rooms = self.two_rooms()
        self.assertTrue(rooms.enabled("play-left"))
        self.assertFalse(rooms.enabled("play-right"))
        self.assertNotIn("play-right", rooms.sync_profile()["enabled_roles"])
        moved = self.two_rooms(sync=SECOND)
        self.assertFalse(moved.enabled("play-left"))
        self.assertTrue(moved.enabled("play-right"))
        self.assertEqual(set(moved.sync_profile()["enabled_roles"]), {"play-right"})

    def test_without_a_sync_box_no_light_takes_part_in_sync(self):
        rooms = self.two_rooms(sync=None)
        self.assertFalse(any(rooms.enabled(role) for role in ROLES))
        self.assertIsNone(rooms.sync_profile())
        self.assertEqual(rooms.sync_off_roles(), [])
        self.assertTrue(rooms.present("play-left"))

    def test_a_row_outside_the_lights_room_is_ignored(self):
        rooms = self.two_rooms()
        stray = current("Office", version=9,
                        **{"play-right": {"sceneScale": 90, "name": "Stray"}})
        (self.state / "rooms" / (FIRST_ROOM + ".json")).write_text(json.dumps(stray))
        self.assertEqual(rooms.scene_scale("play-right", 1), 0.3)
        self.assertEqual(rooms.legacy_role_names()["play-right"], "Bed")
        self.assertFalse(rooms.enabled("play-right"))
        self.assertNotIn("play-right", rooms.sync_profile()["enabled_roles"])
        self.assertNotIn("play-right", rooms.sync_profile()["lights"])

    def test_a_room_cannot_save_a_row_of_a_light_of_another_room(self):
        rooms = self.two_rooms()
        with self.assertRaises(ValueError):
            rooms.save(FIRST_ROOM, current("Office"))
        rooms.save(FIRST_ROOM, current("Office", rows=["govee-left"]))
        # A light that the index does not list is in the first room.
        with self.assertRaises(ValueError):
            rooms.save(SECOND, current("Bedroom", rows=["play-right", "govee-left"]))
        rooms.save(SECOND, current("Bedroom", rows=["play-right"]))

    def test_a_corrupt_index_keeps_the_last_good_one_and_never_starts_with_sync(self):
        rooms = self.two_rooms()
        self.assertEqual(rooms.sync_room(), FIRST_ROOM)
        (self.state / "rooms.json").write_text("{not json")
        self.assertEqual(rooms.sync_room(), FIRST_ROOM)
        fresh = Rooms(self.state)
        self.assertIsNone(fresh.sync_room())
        self.assertFalse(fresh.enabled("play-left"))

    def test_the_index_rejects_unlisted_or_duplicate_rooms(self):
        good = {"version": 1, "rooms": [FIRST_ROOM, SECOND], "lights": {"play-right": SECOND},
                "sync": FIRST_ROOM, "default": SECOND}
        self.assertEqual(validate_index(good), good)
        # An index from before the default room: its lights without a room were first.
        older = {key: value for key, value in good.items() if key != "default"}
        self.assertEqual(validate_index(older), {**older, "default": FIRST_ROOM})
        self.assertEqual(validate_index({**older, "rooms": [SECOND, FIRST_ROOM]})["default"],
                         FIRST_ROOM)
        for change in ({"rooms": [FIRST_ROOM, FIRST_ROOM]}, {"rooms": []},
                       {"rooms": ["room-%08x" % n for n in range(11)]},
                       {"rooms": ["office"]}, {"lights": {"play-right": "room-ffffffff"}},
                       {"lights": {"lamp": SECOND}}, {"sync": "room-ffffffff"},
                       {"version": 2}, {"extra": 1}, {"default": "room-ffffffff"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_index({**good, **change})



class EditLockTests(unittest.TestCase):
    """Light Studio and the gateway edit the same room files from two processes."""

    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_rooms_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)

    def other_process_can_lock(self):
        probe = ("import fcntl, os, sys\n"
                 "handle = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                 "try:\n    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                 "except OSError:\n    sys.exit(1)\n")
        return subprocess.run([sys.executable, "-c", probe,
                               str(self.state / EDIT_LOCK_FILE)]).returncode == 0

    def test_an_edit_holds_other_processes_off(self):
        rooms = Rooms(self.state)
        with rooms.editing:
            with rooms.editing, rooms.lock:
                self.assertFalse(self.other_process_can_lock())
            self.assertFalse(self.other_process_can_lock())
        self.assertTrue(self.other_process_can_lock())

    def test_a_reader_does_not_hold_other_processes_off(self):
        # The adapter reads the rooms per frame; only writers take the file lock.
        rooms = Rooms(self.state)
        with rooms.lock:
            self.assertTrue(self.other_process_can_lock())

    def test_the_lock_file_is_owner_only(self):
        with Rooms(self.state).editing:
            pass
        self.assertEqual(stat.S_IMODE((self.state / EDIT_LOCK_FILE).stat().st_mode), 0o600)

    def test_a_missing_state_folder_needs_no_file_lock(self):
        rooms = Rooms(self.state / "missing")
        with rooms.editing:
            self.assertEqual(rooms.index()["rooms"], [FIRST_ROOM])
        self.assertFalse((self.state / "missing").exists())


class RoomManagementTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_rooms_manage_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / "desk-layout.json").write_text(json.dumps(current()))
        self.rooms = Rooms(self.state)

    def with_display(self, room):
        """Hang a display in ``room``, which the Sync Box needs."""
        layout = self.rooms.store(room).snapshot()
        self.rooms.save(room, {**layout, "screen": {"positionCm": {"x": 100, "height": 110,
                                                                  "depth": 0},
                                                    "inches": 32, "on": None},
                             "seat": {"x": 100, "depth": 130, "height": 115}})
        return room

    def refused(self, reason, call, *args):
        with self.assertRaises(RoomRefused) as refused:
            call(*args)
        self.assertEqual(refused.exception.reason, reason)

    def test_a_new_room_gets_an_id_the_default_layout_and_its_name(self):
        room = self.rooms.create("  Bedroom ")
        self.assertRegex(room, r"room-[0-9a-f]{8}\Z")
        self.assertNotEqual(room, FIRST_ROOM)
        # The single layout became the first room on the way.
        self.assertFalse((self.state / "desk-layout.json").exists())
        self.assertEqual(self.rooms.index()["rooms"], [FIRST_ROOM, room])
        # A new room is empty: no furniture, no display, no rows.
        layout = self.rooms.store(room).snapshot()
        self.assertEqual((layout["room"], layout["version"], layout["furniture"],
                          layout["devices"]), ("Bedroom", 10, [], []))
        self.assertNotIn("screen", layout)
        self.assertEqual(self.rooms.index()["sync"], FIRST_ROOM)
        for name in ("", "   ", "x" * 41, 5):
            self.refused("invalid_name", self.rooms.create, name)
        for _ in range(8):
            self.rooms.create("Room")
        self.refused("room_limit", self.rooms.create, "Eleventh")

    def test_unplace_back_to_a_deleted_room_removes_the_record(self):
        first, second = self.rooms.create("Bedroom"), self.rooms.create("Kitchen")
        light = "device-" + "e" * 32
        self.rooms.place(light, second)
        self.rooms.delete(first, set())
        # The light was in the deleted room before: it is in no recorded room now.
        self.rooms.unplace(light, second, first)
        self.assertNotIn(light, self.rooms.index()["lights"])

    def test_rename_and_reorder(self):
        room = self.rooms.create("Bedroom")
        self.rooms.rename(FIRST_ROOM, "Study")
        self.assertEqual(self.rooms.store(FIRST_ROOM).snapshot()["room"], "Study")
        self.assertEqual(len(self.rooms.store(FIRST_ROOM).snapshot()["devices"]), 6)
        self.rooms.reorder([room, FIRST_ROOM])
        self.assertEqual(self.rooms.index()["rooms"], [room, FIRST_ROOM])
        self.refused("unknown_room", self.rooms.reorder, [room])
        self.refused("unknown_room", self.rooms.rename, "room-ffffffff", "X")

    def test_a_new_order_keeps_every_light_in_its_room(self):
        room = self.rooms.create("Bedroom")
        self.rooms.move("play-right", room)
        later = "device-" + "0" * 32
        self.rooms.reorder([room, FIRST_ROOM])
        # The default room does not follow the order, so nothing is recorded.
        self.assertEqual(self.rooms.index()["lights"], {"play-right": room})
        self.assertEqual({light: self.rooms.room_of(light) for light in ROLES + (later,)},
                         {light: room if light == "play-right" else FIRST_ROOM
                          for light in ROLES + (later,)})
        self.assertIn("left", self.rooms.sync_profile()["enabled_roles"])

    def test_an_older_index_with_another_room_first_keeps_lights_in_the_original_room(self):
        room = self.rooms.create("Bedroom")
        (self.state / "rooms.json").write_text(json.dumps({
            "version": 1, "rooms": [room, FIRST_ROOM], "lights": {}, "sync": FIRST_ROOM}))
        self.assertEqual(self.rooms.room_of("govee-left"), FIRST_ROOM)
        self.assertIn("left", self.rooms.sync_profile()["enabled_roles"])
        # Without the original room, the first room holds them.
        self.assertEqual(validate_index({"version": 1, "rooms": [room], "lights": {},
                                         "sync": None})["default"], room)

    def test_deleting_the_default_room_makes_the_first_room_the_default(self):
        bedroom, hall = self.rooms.create("Bedroom"), self.with_display(self.rooms.create("Hall"))
        for role in ROLES:
            self.rooms.move(role, hall)
        self.rooms.place_sync_box(hall)
        self.rooms.delete(FIRST_ROOM, ROLES)
        self.assertEqual(self.rooms.index()["default"], bedroom)
        self.rooms.reorder([hall, bedroom])
        self.assertEqual(self.rooms.room_of("device-" + "0" * 32), bedroom)

    def test_a_light_moves_with_its_row_and_corrections(self):
        room = self.rooms.create("Bedroom")
        before = next(row for row in self.rooms.store(FIRST_ROOM).snapshot()["devices"]
                      if row["id"] == "govee-right")
        self.rooms.move("govee-right", room)
        self.assertEqual(self.rooms.room_of("govee-right"), room)
        self.assertEqual(self.rooms.store(room).snapshot()["devices"], [before])
        self.assertNotIn("govee-right", [row["id"] for row in
                                         self.rooms.store(FIRST_ROOM).snapshot()["devices"]])
        self.assertFalse(self.rooms.enabled("govee-right"))
        # Back again, and a light without a row only changes its room.
        self.rooms.move("govee-right", FIRST_ROOM)
        self.assertIn(before, self.rooms.store(FIRST_ROOM).snapshot()["devices"])
        self.rooms.move("device-" + "a" * 32, room)
        self.assertEqual(self.rooms.room_of("device-" + "a" * 32), room)
        self.refused("unknown_light", self.rooms.move, "lamp", room)
        self.refused("unknown_room", self.rooms.move, "govee-right", "room-ffffffff")

    def test_only_an_empty_room_without_the_sync_box_can_go(self):
        room = self.rooms.create("Bedroom")
        self.rooms.move("govee-right", room)
        self.refused("has_lights", self.rooms.delete, room, ["govee-left", "govee-right"])
        self.refused("has_sync_box", self.rooms.delete, FIRST_ROOM, [])
        # A disconnected light's row goes with the room.
        self.rooms.delete(room, ["govee-left"])
        self.assertEqual(self.rooms.index(), {"version": 1, "rooms": [FIRST_ROOM],
                                              "lights": {}, "sync": FIRST_ROOM,
                                              "default": FIRST_ROOM})
        self.assertFalse((self.state / "rooms" / (room + ".json")).exists())
        self.refused("last_room", self.rooms.delete, FIRST_ROOM, [])

    def test_the_sync_box_moves_between_rooms(self):
        room = self.with_display(self.rooms.create("Bedroom"))
        self.rooms.move("govee-right", room)
        self.rooms.place_sync_box(room)
        self.assertTrue(self.rooms.enabled("govee-right"))
        self.assertFalse(self.rooms.enabled("govee-left"))
        self.rooms.place_sync_box(None)
        self.assertIsNone(self.rooms.sync_profile())
        self.refused("unknown_room", self.rooms.place_sync_box, "room-ffffffff")

    def test_the_sync_box_needs_a_room_with_a_screen(self):
        room = self.rooms.create("Hall")
        before = self.rooms.index()
        self.refused("no_screen", self.rooms.place_sync_box, room)
        self.assertEqual(self.rooms.index(), before)
        # The Sync room cannot lose its screen either; another room can.
        screenless = {key: value for key, value in self.rooms.store(FIRST_ROOM).snapshot()
                      .items() if key not in ("screen", "seat")}
        self.refused("no_screen", self.rooms.save, FIRST_ROOM, screenless)
        self.assertIn("screen", self.rooms.store(FIRST_ROOM).snapshot())
        self.rooms.place_sync_box(None)
        self.rooms.save(FIRST_ROOM, screenless)
        self.assertNotIn("screen", self.rooms.store(FIRST_ROOM).snapshot())
        # A room without a saved layout has no screen either.
        (self.state / "rooms" / (room + ".json")).unlink()
        self.refused("no_screen", self.rooms.place_sync_box, room)

    def test_restore_puts_back_the_rooms_and_their_layouts(self):
        room = self.rooms.create("Bedroom")
        state = self.rooms.state()
        self.rooms.move("govee-right", room)
        extra = self.rooms.create("Hall")
        self.rooms.restore(state)
        self.assertEqual(self.rooms.index(), state["index"])
        self.assertEqual(self.rooms.store(FIRST_ROOM).snapshot(), state["layouts"][FIRST_ROOM])
        self.assertEqual(self.rooms.store(room).snapshot()["devices"], [])
        self.assertFalse((self.state / "rooms" / (extra + ".json")).exists())

    def test_restore_removes_a_layout_that_the_change_created(self):
        room = self.rooms.create("Bedroom")
        (self.state / "rooms" / (room + ".json")).unlink()
        state = self.rooms.state()
        self.assertIsNone(state["layouts"][room])
        self.rooms.move("govee-right", room)
        self.assertTrue((self.state / "rooms" / (room + ".json")).exists())
        self.rooms.restore(state)
        self.assertFalse((self.state / "rooms" / (room + ".json")).exists())
        self.assertIsNone(self.rooms.store(room).snapshot())
        self.assertEqual(self.rooms.room_of("govee-right"), FIRST_ROOM)

    def test_restore_returns_to_the_single_layout(self):
        before = (self.state / "desk-layout.json").read_text()
        state = self.rooms.state()
        self.rooms.place_sync_box(None)
        self.rooms.create("Bedroom")
        self.rooms.restore(state)
        self.assertFalse((self.state / "rooms.json").exists())
        self.assertEqual(list((self.state / "rooms").glob("*.json")), [])
        self.assertEqual(json.loads((self.state / "desk-layout.json").read_text()),
                         json.loads(before))
        self.assertEqual(self.rooms.index()["sync"], FIRST_ROOM)
        self.assertEqual(len(self.rooms.store(FIRST_ROOM).snapshot()["devices"]), 6)


if __name__ == "__main__":
    unittest.main()
