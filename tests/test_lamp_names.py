"""The core name store: one name per lamp, shared by the three processes."""

import errno
import json
import multiprocessing
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from lamp_names import GOVEE_LIMIT, HUE_LIMIT, LampNames, clean_name  # noqa: E402

DEVICE = "device-" + "a1" * 16


def _worker(path, light, count):
    names = LampNames(Path(path))
    for index in range(count):
        names.set(light, f"{light} {index}", "studio", GOVEE_LIMIT)


class Clock:
    def __init__(self):
        self.now = 1

    def __call__(self):
        return self.now


class LampNamesTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_lamp_names_")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "lamp-names.json"
        self.clock = Clock()

    def store(self, **options):
        return LampNames(self.path, clock=self.clock, **options)

    def test_set_stores_name_time_and_source(self):
        names = self.store()
        self.clock.now = 5
        self.assertIs(names.set("govee-left", "Desk", "studio", GOVEE_LIMIT), True)
        self.assertEqual(names.entry("govee-left"),
                         {"name": "Desk", "changed": 5, "source": "studio"})
        self.assertEqual(names.names(), {"govee-left": "Desk"})
        self.assertEqual(json.loads(self.path.read_text())["version"], 1)

    def test_entry_is_a_copy(self):
        names = self.store()
        names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        names.entry("govee-left")["name"] = "Other"
        names.names()["govee-left"] = "Other"
        self.assertEqual(names.names(), {"govee-left": "Desk"})

    def test_same_name_is_no_change_from_any_source(self):
        names = self.store()
        names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        self.clock.now = 9
        self.assertIs(names.set("govee-left", "Desk", "homekit", GOVEE_LIMIT), False)
        self.assertEqual(names.entry("govee-left")["source"], "studio")
        self.assertEqual(names.entry("govee-left")["changed"], 1)

    def test_last_arrival_wins(self):
        names = self.store()
        names.set("govee-left", "A", "studio", GOVEE_LIMIT)
        self.clock.now = 2
        names.set("govee-left", "B", "homekit", GOVEE_LIMIT)
        self.assertEqual(names.entry("govee-left"),
                         {"name": "B", "changed": 2, "source": "homekit"})

    def test_names_are_trimmed_and_checked(self):
        names = self.store()
        names.set("govee-left", "  Lamp  ", "studio", GOVEE_LIMIT)
        self.assertEqual(names.names()["govee-left"], "Lamp")
        for bad in ("", "   ", "a\x07b", "a\u200bb", None, 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                names.set("govee-left", bad, "studio", GOVEE_LIMIT)
        with self.assertRaises(ValueError):
            names.set("hue-monitor", "x" * 33, "studio", HUE_LIMIT)
        names.set("hue-monitor", "x" * 32, "studio", HUE_LIMIT)
        names.set("govee-left", "y" * 64, "studio", GOVEE_LIMIT)
        with self.assertRaises(ValueError):
            names.set("govee-left", "y" * 65, "studio", GOVEE_LIMIT)
        self.assertEqual(clean_name(" a b ", 32), "a b")
        self.assertIsNone(clean_name("", 32))

    def test_unknown_source_is_refused(self):
        with self.assertRaises(ValueError):
            self.store().set("govee-left", "Desk", "app", GOVEE_LIMIT)
        self.assertFalse(self.path.exists())

    def test_seed_runs_only_for_a_missing_file(self):
        calls = []

        def seed():
            calls.append(1)
            return {"govee-left": "Desk left"}

        names = self.store(seed=seed)
        self.assertEqual(names.names(), {"govee-left": "Desk left"})
        self.assertEqual(names.entry("govee-left")["source"], "studio")
        self.assertEqual(calls, [1])
        again = self.store(seed=seed)
        self.assertEqual(again.names(), {"govee-left": "Desk left"})
        again.set("govee-right", "Right", "studio", GOVEE_LIMIT)
        self.assertEqual(calls, [1])

    def test_ensure_seeded_raises_until_the_seed_is_written(self):
        names = self.store(seed=lambda: {"govee-left": "Desk left"})
        with mock.patch("lamp_names._write_json", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                names.ensure_seeded()
            # A reader is not refused; it only sees no names yet.
            self.assertEqual(names.names(), {})
        self.assertFalse(self.path.exists())
        names.ensure_seeded()
        self.assertEqual(self.store().names(), {"govee-left": "Desk left"})
        # With the file in place, nothing runs or writes again.
        before = self.path.stat().st_mtime_ns
        names.ensure_seeded()
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_a_path_that_holds_no_store_does_not_finish_the_seed(self):
        names = self.store(seed=lambda: {"govee-left": "Desk left"})
        self.path.mkdir()
        with self.assertRaises(OSError):
            names.ensure_seeded()
        self.path.rmdir()
        # A corrupt file is replaced by the seed.
        self.path.write_text("{not json")
        names.ensure_seeded()
        self.assertEqual(self.store().names(), {"govee-left": "Desk left"})

    def test_a_reader_reads_a_changed_file_once(self):
        names = self.store(seed=dict)
        names.names()
        self.store().set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        with mock.patch.object(names, "_stored", wraps=names._stored) as stored:
            self.assertEqual(names.names(), {"govee-left": "Desk"})
            names.entry("govee-left")
        self.assertEqual(stored.call_count, 1)

    def test_a_superseded_request_changes_nothing(self):
        names = self.store()
        names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        self.assertIs(names.set("govee-left", "Old", "studio", GOVEE_LIMIT, lambda: False), False)
        self.assertEqual(names.names(), {"govee-left": "Desk"})

    def test_a_reader_retries_a_failed_seed(self):
        names = self.store(seed=lambda: {"govee-left": "Desk left"})
        with mock.patch("lamp_names._write_json", side_effect=OSError(errno.ENOSPC, "full")):
            self.assertEqual(names.names(), {})
        self.assertEqual(names.names(), {"govee-left": "Desk left"})

    def test_an_unreadable_seed_is_retried(self):
        calls = []

        def seed():
            calls.append(1)
            if len(calls) == 1:
                raise OSError(errno.EIO, "io")
            return {"govee-left": "Desk left"}

        names = self.store(seed=seed)
        with self.assertRaises(OSError):
            names.ensure_seeded()
        names.ensure_seeded()
        self.assertEqual(names.names(), {"govee-left": "Desk left"})

    def test_an_empty_seed_finishes_with_an_empty_store(self):
        calls = []

        def seed():
            calls.append(1)
            if len(calls) > 1:
                raise OSError(errno.EIO, "a room file became unreadable")
            return {}

        names = self.store(seed=seed)
        names.ensure_seeded()
        self.assertEqual(json.loads(self.path.read_text()), {"version": 1, "lights": {}})
        # The seed is done for every process; a later read error blocks nothing.
        names.ensure_seeded()
        self.store(seed=seed).ensure_seeded()
        self.assertEqual(calls, [1])

    def test_an_empty_store_answers_like_a_missing_one(self):
        self.store(seed=dict).ensure_seeded()
        self.assertTrue(self.path.exists())
        names = self.store()
        self.assertEqual((names.names(), names.entry("hue-monitor")), ({}, None))
        self.assertEqual(names.prune({"hue-monitor"}), [])
        self.assertIs(names.seed("hue-monitor", "Strip", "hue", HUE_LIMIT), True)
        self.assertIs(names.adopt("play-left", "Shelf", "virtual", HUE_LIMIT), True)

    def test_a_store_that_cannot_be_checked_is_not_a_missing_one(self):
        names = self.store(seed=dict)
        names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        self.assertEqual(names.names(), {"govee-left": "Desk"})
        before = self.path.read_text()
        stat = Path.stat

        def failing(path, **options):
            if path == self.path:
                raise OSError(errno.EIO, "io")
            return stat(path, **options)

        with mock.patch.object(Path, "stat", failing), \
                mock.patch("os.path.exists", return_value=False):
            for write in (names.ensure_seeded,
                          lambda: names.set("govee-right", "R", "studio", GOVEE_LIMIT)):
                with self.assertRaises(OSError):
                    write()
            self.assertEqual(names.names(), {"govee-left": "Desk"})
        self.assertEqual(self.path.read_text(), before)

    def test_seed_runs_before_the_first_set(self):
        names = self.store(seed=lambda: {"govee-left": "Desk left"})
        names.set("govee-right", "Right", "homekit", GOVEE_LIMIT)
        self.assertEqual(names.names(), {"govee-left": "Desk left", "govee-right": "Right"})

    def test_another_process_change_is_read(self):
        first, second = self.store(), self.store()
        self.assertEqual(second.names(), {})
        first.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        self.assertEqual(second.names(), {"govee-left": "Desk"})
        first.set("govee-left", "Desk 2", "homekit", GOVEE_LIMIT)
        self.assertEqual(second.names(), {"govee-left": "Desk 2"})

    def test_concurrent_sets_from_two_processes_keep_both_lights(self):
        context = multiprocessing.get_context("spawn")
        workers = [context.Process(target=_worker, args=(str(self.path), light, 50))
                   for light in ("govee-left", "govee-right")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(60)
            self.assertEqual(worker.exitcode, 0)
        lights = json.loads(self.path.read_text())["lights"]
        self.assertEqual(lights["govee-left"]["name"], "govee-left 49")
        self.assertEqual(lights["govee-right"]["name"], "govee-right 49")

    def test_prune_drops_lights_outside_the_registry(self):
        names = self.store()
        names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        names.set(DEVICE, "Gone", "homekit", GOVEE_LIMIT)
        self.assertEqual(names.prune({"govee-left"}), [DEVICE])
        self.assertEqual(names.names(), {"govee-left": "Desk"})
        self.assertEqual(names.prune({"govee-left"}), [])

    def test_set_bridge_keeps_the_last_bridge_name(self):
        names = self.store()
        names.set_bridge("hue-monitor", "X")
        self.assertEqual(names.entry("hue-monitor"), {"bridge": "X"})
        self.assertEqual(names.names(), {})
        names.set("hue-monitor", "Monitor", "studio", HUE_LIMIT)
        self.clock.now = 4
        names.set_bridge("hue-monitor", "Monitor")
        self.assertEqual(names.entry("hue-monitor"),
                         {"name": "Monitor", "changed": 1, "source": "studio",
                          "bridge": "Monitor"})
        names.set("hue-monitor", "Other", "homekit", HUE_LIMIT)
        self.assertEqual(names.entry("hue-monitor")["bridge"], "Monitor")

    def test_a_pending_bridge_write_is_kept_until_the_bridge_is_recorded(self):
        names = self.store()
        names.set("hue-monitor", "Desk", "studio", HUE_LIMIT)
        names.set_bridge("hue-monitor", "Strip")
        names.set_pending("hue-monitor", " Desk ")
        self.assertEqual(self.store().entry("hue-monitor"),
                         {"name": "Desk", "changed": 1, "source": "studio",
                          "bridge": "Strip", "pending": "Desk"})
        names.set_bridge("hue-monitor", "Desk")
        self.assertEqual(self.store().entry("hue-monitor"),
                         {"name": "Desk", "changed": 1, "source": "studio", "bridge": "Desk"})
        # The bridge already shows the name: recording it still clears a pending write.
        names.set_pending("hue-monitor", "Desk")
        names.set_bridge("hue-monitor", "Desk")
        self.assertNotIn("pending", self.store().entry("hue-monitor"))
        with self.assertRaises(ValueError):
            names.set_pending("hue-monitor", "")

    def test_an_invalid_pending_name_is_dropped_on_read(self):
        self.path.write_text(json.dumps({"version": 1, "lights": {
            "a": {"name": "A", "changed": 1, "source": "hue", "pending": 5},
            "b": {"name": "B", "changed": 1, "source": "hue", "pending": "x\u0007"},
            "c": {"name": "C", "changed": 1, "source": "hue", "pending": "Desk"}}}))
        names = self.store()
        self.assertNotIn("pending", names.entry("a"))
        self.assertNotIn("pending", names.entry("b"))
        self.assertEqual(names.entry("c")["pending"], "Desk")

    def test_corrupt_or_foreign_version_reads_empty_and_is_replaced(self):
        for text in ("{not json", json.dumps({"version": 2, "lights": {"a": {}}}),
                     json.dumps({"version": 1, "lights": []})):
            self.path.write_text(text)
            names = self.store()
            self.assertEqual(names.names(), {})
            names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
            self.assertEqual(self.store().names(), {"govee-left": "Desk"})

    def test_invalid_entries_are_dropped_on_read(self):
        self.path.write_text(json.dumps({"version": 1, "lights": {
            "govee-left": {"name": "Desk", "changed": 1, "source": "studio"},
            "govee-right": {"name": "", "changed": 1, "source": "studio"},
            "hue-monitor": {"name": "M", "changed": 1, "source": "app"},
            "play-left": "Name"}}))
        self.assertEqual(self.store().names(), {"govee-left": "Desk"})

    def test_non_finite_time_drops_the_entry(self):
        self.path.write_text('{"version": 1, "lights": {"govee-left": '
                             '{"name": "Desk", "changed": NaN, "source": "studio"}, '
                             '"govee-right": {"name": "R", "changed": Infinity, '
                             '"source": "studio"}}}')
        self.assertEqual(self.store().names(), {})

    def test_a_huge_integer_time_is_a_number_not_an_error(self):
        huge = "9" * 400
        self.path.write_text(
            '{"version": 1, "lights": {"govee-left": '
            f'{{"name": "Desk", "changed": {huge}, "source": "studio"}}, '
            '"govee-right": {"name": "R", "changed": 1, "source": "studio"}}}')
        self.assertEqual(self.store().names(), {"govee-left": "Desk", "govee-right": "R"})

    def test_the_seed_marker_is_written_kept_on_the_same_name_and_cleared_on_a_change(self):
        names = self.store()
        self.assertIs(names.seed("hue-monitor", "Strip", "hue", HUE_LIMIT), True)
        self.assertEqual(names.entry("hue-monitor"),
                         {"name": "Strip", "changed": 1, "source": "hue", "seeded": True})
        self.assertIs(names.set("hue-monitor", "Strip", "studio", HUE_LIMIT), False)
        self.assertIs(self.store().entry("hue-monitor")["seeded"], True)
        names.set_bridge("hue-monitor", "Strip")
        self.assertIs(self.store().entry("hue-monitor")["seeded"], True)
        self.assertIs(names.set("hue-monitor", "Desk", "studio", HUE_LIMIT), True)
        self.assertNotIn("seeded", self.store().entry("hue-monitor"))

    def test_seed_writes_a_marked_entry_into_an_empty_store(self):
        names = self.store()
        self.clock.now = 7
        self.assertIs(names.seed("hue-monitor", "Strip", "hue", HUE_LIMIT), True)
        self.assertEqual(self.store().entry("hue-monitor"),
                         {"name": "Strip", "changed": 7, "source": "hue", "seeded": True})

    def test_seed_keeps_a_bridge_only_entry_and_adds_the_name(self):
        names = self.store()
        names.set_bridge("hue-monitor", "Strip")
        self.assertIs(names.seed("hue-monitor", "Strip", "hue", HUE_LIMIT), True)
        self.assertEqual(self.store().entry("hue-monitor"),
                         {"name": "Strip", "changed": 1, "source": "hue", "seeded": True,
                          "bridge": "Strip"})

    def test_seed_writes_nothing_when_the_light_has_a_name(self):
        names = self.store()
        names.set("hue-monitor", "Desk", "studio", HUE_LIMIT)
        before = self.path.read_text()
        self.assertIs(names.seed("hue-monitor", "Strip", "hue", HUE_LIMIT), False)
        self.assertEqual(self.path.read_text(), before)

    def test_seed_does_not_overwrite_a_name_another_process_stored_after_the_last_read(self):
        mine = self.store()
        self.assertIsNone(mine.entry("hue-monitor"))
        self.store().set("hue-monitor", "Hue Led Stripe 27", "virtual", HUE_LIMIT)
        self.assertIs(mine.seed("hue-monitor", "Lightstrip 27", "hue", HUE_LIMIT), False)
        self.assertEqual(self.store().entry("hue-monitor"),
                         {"name": "Hue Led Stripe 27", "changed": 1, "source": "virtual"})

    def test_seed_validates_like_set(self):
        names = self.store()
        with self.assertRaises(ValueError):
            names.seed("hue-monitor", "x" * 33, "hue", HUE_LIMIT)
        with self.assertRaises(ValueError):
            names.seed("hue-monitor", "Strip", "elsewhere", HUE_LIMIT)
        self.assertEqual(names.names(), {})

    def test_adopt_replaces_only_a_missing_or_seeded_name(self):
        names = self.store()
        names.set_bridge("hue-monitor", "Strip")
        self.assertIs(names.adopt("hue-monitor", " Shelf ", "virtual", HUE_LIMIT), True)
        self.assertEqual(names.entry("hue-monitor"),
                         {"name": "Shelf", "changed": 1, "source": "virtual",
                          "bridge": "Strip"})
        # A name that is not seeded stays, whoever stored it and whenever.
        self.assertIs(names.adopt("hue-monitor", "Other", "virtual", HUE_LIMIT), False)
        self.assertEqual(names.entry("hue-monitor")["name"], "Shelf")
        names.seed("govee-left", "Seeded", "hue", HUE_LIMIT)
        self.assertIs(names.adopt("govee-left", "Seeded", "virtual", HUE_LIMIT), False)
        self.assertIs(names.entry("govee-left")["seeded"], True)
        self.clock.now = 5
        self.assertIs(names.adopt("govee-left", "Desk", "virtual", HUE_LIMIT), True)
        self.assertEqual(names.entry("govee-left"),
                         {"name": "Desk", "changed": 5, "source": "virtual"})
        with self.assertRaises(ValueError):
            names.adopt("govee-left", "x" * 33, "virtual", HUE_LIMIT)

    def test_adopt_decides_on_the_file_not_on_an_older_read(self):
        mine = self.store()
        mine.seed("hue-monitor", "Lightstrip 27", "hue", HUE_LIMIT)
        self.assertIs(mine.entry("hue-monitor")["seeded"], True)
        self.store().set("hue-monitor", "Desk strip", "studio", HUE_LIMIT)
        self.assertIs(mine.adopt("hue-monitor", "Reading lamp", "virtual", HUE_LIMIT), False)
        self.assertEqual(self.store().entry("hue-monitor")["name"], "Desk strip")

    def test_an_invalid_seed_marker_is_ignored_on_read(self):
        self.path.write_text(json.dumps({"version": 1, "lights": {
            "a": {"name": "A", "changed": 1, "source": "hue", "seeded": "yes"},
            "b": {"name": "B", "changed": 1, "source": "hue", "seeded": False},
            "bridge-only": {"bridge": "X", "seeded": True}}}))
        names = self.store()
        self.assertEqual(names.names(), {"a": "A", "b": "B"})
        self.assertNotIn("seeded", names.entry("a"))
        self.assertNotIn("seeded", names.entry("b"))
        self.assertNotIn("seeded", names.entry("bridge-only"))

    def test_a_failed_read_never_wipes_the_other_lights(self):
        names = self.store()
        names.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        names.set("govee-right", "Right", "studio", GOVEE_LIMIT)
        before = self.path.read_text()
        failing = mock.patch.object(Path, "read_text", side_effect=OSError(errno.EIO, "io"))
        with failing:
            for write in (lambda: names.set("hue-monitor", "M", "studio", HUE_LIMIT),
                          lambda: names.set_bridge("hue-monitor", "M"),
                          lambda: names.prune(set())):
                with self.assertRaises(OSError):
                    write()
        self.assertEqual(self.path.read_text(), before)

    def test_a_failed_read_keeps_the_last_names_until_the_file_reads_again(self):
        reader, writer = self.store(), self.store()
        writer.set("govee-left", "Desk", "studio", GOVEE_LIMIT)
        self.assertEqual(reader.names(), {"govee-left": "Desk"})
        writer.set("govee-left", "Desk 2", "homekit", GOVEE_LIMIT)
        with mock.patch.object(Path, "read_text", side_effect=OSError(errno.EMFILE, "files")):
            self.assertEqual(reader.names(), {"govee-left": "Desk"})
        self.assertEqual(reader.names(), {"govee-left": "Desk 2"})


if __name__ == "__main__":
    unittest.main()
