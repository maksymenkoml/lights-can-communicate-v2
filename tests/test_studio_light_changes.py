"""Light Studio changes lights through the Sync-pausing worker (connect by placement)."""

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from desk_layout import SHAPES, validate_layout  # noqa: E402
from rooms import EditLock, Rooms  # noqa: E402
from test_desk_layout import layout  # noqa: E402
from test_light_registry import sample  # noqa: E402
from test_setup_live_status import status  # noqa: E402
from test_setup_studio import studio  # noqa: E402

from lights_can_communicate_v2_core.light_registry import LightRegistry  # noqa: E402

NEW = "device-" + "c" * 32
SHAPE = SHAPES[0]
# A connected lamp's row as the page saves it.
DEVICE_ROW = {"id": NEW, "scale": 100, "positionCm": {"x": 40, "height": 60, "depth": 30},
              "orientation": "horizontal", "name": "Desk lamp", "model": "H6046",
              "shape": SHAPE, "zones": 1}
FAST = {"quiet": 0.05, "poll": 0.01, "stop_wait": 2.0, "ready_wait": 5.0}
# One change may take about 0.6 s before its request gives up.
SHORT = {**FAST, "stop_wait": 0.1, "ready_wait": 0.3, "post_wait": 0.1, "margin": 0.1}


class FakeSyncBox:
    """The Sync Box client as Light Studio uses it: a cached syncing flag."""

    def __init__(self, syncing):
        self.syncing = syncing
        self.calls = []
        self.start_answers = []
        self.on_stop = None

    def status(self):
        return {"state": "ready", "syncing": self.syncing}

    def set_sync(self, active):
        self.calls.append(active)
        if not active and self.on_stop is not None:
            # Runs once, while this stop is still on its way to the box.
            hook, self.on_stop = self.on_stop, None
            hook()
        if active and self.start_answers:
            return self.start_answers.pop(0), self.status()
        self.syncing = active
        return 200, self.status()


class StudioLightChangeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_studio_light_changes_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        data = validate_layout(layout())
        data["room"] = "Office"
        (self.state / "desk-layout.json").write_text(json.dumps(data))
        LightRegistry.from_dict(sample()).save(self.state / "lights.json")
        self.box = FakeSyncBox(False)
        self.enrolled, self.calls = [], []
        self.sync_frames = False
        self.cleanup = 0
        self.reached, self.gate = threading.Event(), None
        self.rooms_at_post = []
        self.catalog = None
        self.discoveries = 0
        self.answers = {"/lights/rooms": (200, {"accepted": True, "restarting": False,
                                                "changes": {}}),
                        "/lights/enroll": (200, {"accepted": True, "restarting": True}),
                        "/lights/remove": (200, {"accepted": True, "restarting": True})}

        def post(route, body):
            self.calls.append((route, body, self.box.syncing))
            # The room each enrollment reached the adapter with.
            if route == "/lights/enroll" and (self.state / "rooms.json").exists():
                self.rooms_at_post.append(self.rooms_index().get(body["id"]))
            if self.gate is not None:
                self.reached.set()
                self.gate.wait(10)
            if route == "/lights/enroll" and self.answers[route][0] == 200:
                self.enrolled.append(body["id"])
            if route == "/lights/remove" and self.answers[route][0] == 200:
                self.enrolled = [light for light in self.enrolled if light != body["id"]]
            return self.answers[route]

        def live():
            data = status()
            data["lights"] = [{"id": light, "provider": "govee", "model": None, "zones": 1,
                               "migrated": False} for light in self.enrolled]
            # Sync frames drive the lamps while the box is syncing.
            if self.box.syncing:
                data["video"].update(active=True, ready=True, frame_age=0.1)
                data["preview"]["mode"] = "sync"
            elif self.cleanup:
                # The adapter still releases the lamps after a Sync that ended.
                self.cleanup -= 1
                data["video"].update(cleanup_pending=True)
            return data

        self.post_fn, self.live_fn = post, live
        self.serve(FAST)

    def serve(self, timing):
        """Start Light Studio with these light change timings; a test may start a second
        one with a shorter limit."""
        handler = studio.handler_for(
            self.state / "missing-token", self.state, lights_post=self.post_fn,
            live_fetch=self.live_fn, source_fetch=lambda: True, sync_box=self.box,
            light_change_timing=timing,
            catalog_fetch=self.discover)
        self.handler = handler
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        self.base = "http://127.0.0.1:" + str(server.server_port)

        def close():
            handler.light_changes.stop()
            server.shutdown()
            server.server_close()
            worker.join(2)

        self.addCleanup(close)

    def discover(self):
        self.discoveries += 1
        if self.catalog is None:
            raise OSError("no discovery")
        return self.catalog

    def request(self, path, body=None, headers=None):
        request = urllib.request.Request(
            self.base + path, data=None if body is None else json.dumps(body).encode(),
            method="GET" if body is None else "POST",
            headers={"Content-Type": "application/json", "Origin": self.base,
                     **(headers or {})})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as response:
            with response:
                return response.code, json.load(response)

    def test_live_reports_light_changes(self):
        answer = self.request("/api/live")[1]
        self.assertEqual(answer["light_changes"],
                         {"sync_paused": False, "sync_resume_failed": False})

    def test_an_enroll_during_sync_stops_and_restarts_sync(self):
        self.box.syncing = True
        status_, body = self.request("/api/lights/enroll", {"id": NEW})
        self.assertEqual((status_, body), (200, {"accepted": True, "restarting": True}))
        # The enroll reached the adapter only after Sync stopped.
        self.assertEqual(self.calls, [("/lights/enroll", {"id": NEW}, False)])
        deadline = threading.Event()
        for _ in range(200):
            if self.box.calls == [False, True]:
                break
            deadline.wait(0.02)
        self.assertEqual(self.box.calls, [False, True])
        for _ in range(200):
            if not self.request("/api/live")[1]["light_changes"]["sync_paused"]:
                break
            deadline.wait(0.02)
        self.assertEqual(self.request("/api/live")[1]["light_changes"],
                         {"sync_paused": False, "sync_resume_failed": False})

    def test_a_pending_box_start_counts_as_sync(self):
        # The box says syncing before any frame arrives: the change still stops it.
        self.box.syncing = True
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW})[0], 200)
        self.assertEqual(self.box.calls[0], False)

    def test_a_refused_room_enroll_restores_the_room(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "unavailable"})
        index = (self.state / "rooms.json").read_bytes()
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room}),
                         (409, {"accepted": False, "reason": "unavailable"}))
        self.assertEqual((self.state / "rooms.json").read_bytes(), index)

    def test_an_enrolled_light_keeps_its_room(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 200)
        self.assertEqual(json.loads((self.state / "rooms.json").read_text())["lights"][NEW],
                         room)

    def held_enroll(self, body, answer):
        """Send an enroll that waits in the adapter; return the thread, its result list
        and the event that releases it with ``answer``."""
        self.answers["/lights/enroll"] = answer
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        result = []
        thread = threading.Thread(target=lambda: result.append(
            self.request("/api/lights/enroll", body)))
        thread.start()
        self.assertTrue(self.reached.wait(5))
        return thread, result, self.gate

    def test_edits_made_during_a_refused_enroll_survive(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        other = "device-" + "d" * 32
        thread, result, gate = self.held_enroll(
            {"id": NEW, "room": room}, (409, {"accepted": False, "reason": "unavailable"}))
        # While the enroll waits: another room, another light's room, a layout save.
        kitchen = self.request("/api/rooms/create", {"name": "Kitchen"})[1]["rooms"][2]["id"]
        self.state.joinpath("rooms.json").write_text(json.dumps({
            **json.loads((self.state / "rooms.json").read_text()),
            "lights": {**json.loads((self.state / "rooms.json").read_text())["lights"],
                       other: kitchen}}))
        gate.set()
        thread.join(5)
        self.assertEqual(result, [(409, {"accepted": False, "reason": "unavailable"})])
        index = json.loads((self.state / "rooms.json").read_text())
        self.assertIn(kitchen, [item["id"] if isinstance(item, dict) else item
                                for item in index["rooms"]])
        self.assertEqual(index["lights"][other], kitchen)
        self.assertNotIn(NEW, index["lights"])

    def test_a_refused_enroll_puts_its_light_back_where_it_was(self):
        first = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        second = self.request("/api/rooms/create", {"name": "Kitchen"})[1]["rooms"][2]["id"]
        self.assertEqual(self.request("/api/rooms/move",
                                      {"light": "govee-left", "room": first})[0], 200)
        thread, result, gate = self.held_enroll(
            {"id": NEW, "room": second}, (409, {"accepted": False, "reason": "unavailable"}))
        self.request("/api/rooms/create", {"name": "Garage"})
        gate.set()
        thread.join(5)
        index = json.loads((self.state / "rooms.json").read_text())
        self.assertNotIn(NEW, index["lights"])
        self.assertEqual(index["lights"]["govee-left"], first)
        self.assertEqual(len(index["rooms"]), 4)

    def test_a_room_deleted_during_a_migrated_enroll_does_not_fail_the_answer(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        thread, result, gate = self.held_enroll(
            {"id": NEW, "room": room},
            (200, {"accepted": True, "restarting": True, "id": "play-left"}))
        self.assertEqual(self.request("/api/rooms/delete", {"room": room})[0], 200)
        gate.set()
        thread.join(5)
        self.assertEqual(result, [(200, {"accepted": True, "restarting": True,
                                         "id": "play-left"})])

    def light_changes(self):
        return self.request("/api/live")[1]["light_changes"]

    def wait_until(self, condition):
        for _ in range(250):
            if condition():
                return
            threading.Event().wait(0.02)
        self.fail("The condition never held")

    def test_an_adapter_releasing_the_lamps_never_starts_sync(self):
        self.cleanup = 3
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW})[0], 200)
        threading.Event().wait(0.2)
        self.assertEqual(self.box.calls, [])
        self.assertEqual(self.light_changes(),
                         {"sync_paused": False, "sync_resume_failed": False})

    def test_start_sync_waits_for_a_change_and_an_owner_stop_keeps_it_stopped(self):
        self.box.syncing = True
        thread, result, gate = self.held_enroll(
            {"id": NEW}, (200, {"accepted": True, "restarting": True}))
        self.enrolled.append(NEW)
        self.assertTrue(self.light_changes()["sync_paused"])
        self.assertEqual(self.request("/api/sync-box/sync", {"active": True}),
                         (409, {"accepted": False, "reason": "light_change"}))
        self.assertEqual(self.box.calls, [False])
        self.assertEqual(self.request("/api/sync-box/sync", {"active": False})[0], 200)
        gate.set()
        thread.join(5)
        self.assertEqual(result[0][0], 200)
        self.wait_until(lambda: not self.light_changes()["sync_paused"])
        self.assertEqual(self.box.calls, [False, False])
        self.assertFalse(self.box.syncing)
        self.assertEqual(self.light_changes(),
                         {"sync_paused": False, "sync_resume_failed": False})

    def test_an_owner_stop_that_reaches_the_box_after_the_worker_looked_keeps_sync_stopped(self):
        self.box.syncing = True
        result = []

        def worker_stops_first():
            # The owner's Stop is on its way to the box; a change arrives, and the worker
            # sees the box still syncing, stops it and sends the change.
            thread = threading.Thread(target=lambda: result.append(
                self.request("/api/lights/enroll", {"id": NEW})))
            thread.start()
            self.assertTrue(self.reached.wait(5))

        # The change waits in the adapter until the owner's Stop has answered, so the
        # worker cannot reach its resume before the owner's handler is done.
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.box.on_stop = worker_stops_first
        self.assertEqual(self.request("/api/sync-box/sync", {"active": False})[0], 200)
        self.gate.set()
        self.wait_until(lambda: result)
        self.assertEqual(result[0][0], 200)
        self.wait_until(lambda: not self.light_changes()["sync_paused"])
        threading.Event().wait(0.1)
        self.assertEqual(self.box.calls, [False, False])
        self.assertFalse(self.box.syncing)

    def test_starting_sync_clears_a_failed_resume(self):
        self.box.syncing = True
        self.box.start_answers = [503]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW})[0], 200)
        self.wait_until(lambda: self.light_changes()["sync_resume_failed"])
        self.assertEqual(self.request("/api/sync-box/sync", {"active": True})[0], 200)
        self.assertEqual(self.light_changes(),
                         {"sync_paused": False, "sync_resume_failed": False})

    def test_a_removed_light_leaves_its_room(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 200)
        self.assertEqual(self.request("/api/rooms")[1]["assigned"].get(NEW), room)
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW})[0], 200)
        self.assertNotIn(NEW, json.loads((self.state / "rooms.json").read_text())["lights"])
        self.assertNotIn(NEW, self.request("/api/rooms")[1]["assigned"])

    def test_a_light_already_removed_leaves_its_room_too(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 200)
        self.answers["/lights/remove"] = (409, {"accepted": False, "reason": "not_enrolled"})
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW})[0], 409)
        self.assertNotIn(NEW, json.loads((self.state / "rooms.json").read_text())["lights"])

    def test_a_refused_removal_keeps_the_room(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 200)
        self.answers["/lights/remove"] = (409, {"accepted": False, "reason": "unavailable"})
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW})[0], 409)
        self.assertEqual(json.loads((self.state / "rooms.json").read_text())["lights"][NEW],
                         room)


    def rooms_index(self):
        return json.loads((self.state / "rooms.json").read_text())["lights"]

    def test_an_enroll_that_finishes_after_its_request_timed_out_keeps_its_room(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        thread, result, gate = self.held_enroll(
            {"id": NEW, "room": room}, (200, {"accepted": True, "restarting": True}))
        thread.join(5)
        self.assertEqual(result, [(503, {"error": "light change timed out"})])
        # The adapter may still enroll it: it must read the room it was placed in.
        self.assertEqual(self.rooms_index().get(NEW), room)
        gate.set()
        self.wait_until(lambda: self.enrolled == [NEW])
        threading.Event().wait(0.1)
        self.assertEqual(self.rooms_index().get(NEW), room)

    def test_an_enroll_refused_after_its_request_timed_out_leaves_the_room(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        thread, result, gate = self.held_enroll(
            {"id": NEW, "room": room}, (409, {"accepted": False, "reason": "unavailable"}))
        thread.join(5)
        self.assertEqual(result, [(503, {"error": "light change timed out"})])
        gate.set()
        self.wait_until(lambda: NEW not in self.rooms_index())

    def test_a_removal_that_finishes_after_its_request_timed_out_leaves_the_room(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 200)
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW}),
                         (503, {"error": "light change timed out"}))
        self.assertEqual(self.rooms_index().get(NEW), room, "not removed yet")
        self.gate.set()
        self.wait_until(lambda: NEW not in self.rooms_index())

    def test_an_enroll_dropped_unsent_says_so_and_leaves_the_room(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        other = "device-" + "d" * 32
        thread, result, gate = self.held_enroll(
            {"id": other}, (200, {"accepted": True, "restarting": True}))
        # Queued behind a change stuck past the limit: it is never sent.
        index = (self.state / "rooms.json").read_bytes()
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room}),
                         (503, {"error": "light change not sent"}))
        self.assertEqual((self.state / "rooms.json").read_bytes(), index,
                         "a change never sent never touched the rooms")
        gate.set()
        thread.join(5)
        threading.Event().wait(0.1)
        self.assertEqual([body["id"] for route, body, _ in self.calls], [other])

    def queued(self, count):
        self.wait_until(lambda: len(self.handler.light_changes._queue) == count)

    def test_a_queued_enroll_takes_its_room_after_the_removal_before_it_ended(self):
        first = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        second = self.request("/api/rooms/create", {"name": "Kitchen"})[1]["rooms"][2]["id"]
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": first})[0], 200)
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.reached.clear()
        results = {}
        removal = threading.Thread(target=lambda: results.update(remove=self.request(
            "/api/lights/remove", {"id": NEW})))
        removal.start()
        self.assertTrue(self.reached.wait(5))
        enroll = threading.Thread(target=lambda: results.update(enroll=self.request(
            "/api/lights/enroll", {"id": NEW, "room": second})))
        enroll.start()
        self.queued(1)
        self.assertEqual(self.rooms_index().get(NEW), first, "not staged while queued")
        self.gate.set()
        removal.join(5)
        enroll.join(5)
        self.assertEqual(results["remove"][0], 200)
        self.assertEqual(results["enroll"][0], 200)
        self.assertEqual(self.rooms_at_post[-1], second)
        self.assertEqual(self.rooms_index().get(NEW), second)

    def test_a_full_queue_answers_at_once_and_leaves_the_rooms(self):
        self.serve({**FAST, "queue_limit": 1})
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        other = "device-" + "d" * 32
        thread, result, gate = self.held_enroll(
            {"id": other}, (200, {"accepted": True, "restarting": True}))
        waiting = threading.Thread(target=lambda: self.request(
            "/api/lights/enroll", {"id": "device-" + "e" * 32}))
        waiting.start()
        self.queued(1)
        index = (self.state / "rooms.json").read_bytes()
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room}),
                         (503, {"error": "light change queue full"}))
        self.assertEqual((self.state / "rooms.json").read_bytes(), index)
        gate.set()
        thread.join(5)
        waiting.join(5)

    def test_a_box_that_keeps_syncing_refuses_the_change_and_leaves_the_room(self):
        self.serve({**FAST, "stop_wait": 0.1})
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.box.syncing = True
        box_stop = self.box.set_sync

        def refuse_stop(active):
            if not active:
                self.box.calls.append(active)
                return 503, self.box.status()
            return box_stop(active)

        self.box.set_sync = refuse_stop
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room}),
                         (409, {"accepted": False, "reason": "sync_active"}))
        self.assertEqual(self.calls, [])
        self.assertNotIn(NEW, self.rooms_index())

    def layout_rows(self):
        return {row["id"]: row for row in self.request("/api/layout")[1]["layout"]["devices"]}

    def with_device_row(self):
        """Save a plain device row for NEW next to the role rows of the layout."""
        data = layout()
        data["devices"].append({"id": NEW, "scale": 100, "positionCm": {"x": 40, "height": 60},
                                "orientation": "horizontal", "name": "Desk lamp", "model": "H6046",
                                "shape": SHAPE, "zones": 1})
        data = validate_layout(data)
        data["room"] = "Office"
        (self.state / "desk-layout.json").write_text(json.dumps(data))
        self.assertIn(NEW, self.layout_rows())

    def test_an_accepted_removal_drops_a_device_row_from_the_saved_layout(self):
        self.with_device_row()
        revision = self.request("/api/layout")[1]["revision"]
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW})[0], 200)
        rows = self.layout_rows()
        self.assertNotIn(NEW, rows)
        self.assertIn("govee-left", rows)
        self.assertNotEqual(self.request("/api/layout")[1]["revision"], revision,
                            "an open page sees a foreign layout write")

    def test_an_accepted_removal_keeps_a_role_row_as_removed(self):
        revision = self.request("/api/layout")[1]["revision"]
        before = self.layout_rows()["govee-left"]
        self.assertEqual(self.request("/api/lights/remove", {"id": "govee-left"})[0], 200)
        # Its place stays, and the page offers to return it after a reload.
        self.assertEqual(self.layout_rows()["govee-left"], {**before, "enabled": False})
        self.assertNotEqual(self.request("/api/layout")[1]["revision"], revision)

    def test_a_removal_of_a_light_already_gone_drops_the_row_too(self):
        self.with_device_row()
        self.answers["/lights/remove"] = (409, {"accepted": False, "reason": "not_enrolled"})
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW})[0], 409)
        self.assertNotIn(NEW, self.layout_rows())
        self.assertEqual(self.request("/api/lights/remove", {"id": "govee-left"})[0], 409)
        self.assertIs(self.layout_rows()["govee-left"]["enabled"], False)

    def test_a_refused_removal_keeps_the_saved_layout(self):
        before = self.request("/api/layout")[1]
        self.answers["/lights/remove"] = (409, {"accepted": False, "reason": "unavailable"})
        self.assertEqual(self.request("/api/lights/remove", {"id": "govee-left"})[0], 409)
        self.assertEqual(self.request("/api/layout")[1], before)

    def room_rows(self, room):
        answer = self.request("/api/layout?room=" + room)[1]
        return {row["id"]: row for row in answer["layout"]["devices"]}

    def save_room_layout(self, room):
        """Save ``room``'s current layout through the layout API, as an open page does."""
        current = self.request("/api/layout?room=" + room)[1]
        return self.request("/api/layout?room=" + room, current["layout"],
                            {"If-Match": '"' + current["revision"] + '"'})[0]

    def test_a_removed_role_lamp_keeps_its_room_and_the_room_still_saves(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/rooms/move",
                                      {"light": "govee-left", "room": room})[0], 200)
        self.assertEqual(self.request("/api/lights/remove", {"id": "govee-left"})[0], 200)
        self.assertEqual(self.rooms_index().get("govee-left"), room)
        self.assertIs(self.room_rows(room)["govee-left"]["enabled"], False)
        self.assertEqual(self.save_room_layout(room), 200)

    def save_rows(self, room, change):
        """Save ``room``'s layout after ``change(devices)``, as an open page does."""
        data = self.request("/api/layout?room=" + room)[1]["layout"]
        change(data["devices"])
        Rooms(self.state).save(room, data)

    def page_saves_row(self, room):
        self.save_rows(room, lambda devices: devices.append(dict(DEVICE_ROW)))

    def enroll_while_page_saves(self, room, answer, change=None, late=False, placed=True):
        """An enroll into ``room`` (the owner just ``placed`` the lamp there) that the
        adapter holds while the page saves its row (``change`` edits the saved rows; by
        default the page adds NEW's row), past its request's deadline when ``late``;
        return the request's answer and the room's revision before the change ended."""
        body = {"id": NEW, "room": room, **({"placed": True} if placed else {})}
        thread, result, gate = self.held_enroll(body, answer)
        if late:
            thread.join(5)
        if change is None:
            self.page_saves_row(room)
        else:
            self.save_rows(room, change)
        revision = self.request("/api/layout?room=" + room)[1]["revision"]
        gate.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        # The change ends (its room records follow) before the worker takes another.
        self.assertEqual(self.request("/api/lights/remove", {"id": "device-" + "f" * 32})[0],
                         200)
        return result[0], revision

    def connected_in(self, room):
        """NEW connected in ``room`` with its saved row."""
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 200)
        self.page_saves_row(room)

    def test_a_new_placement_refused_after_the_page_closed_takes_out_its_row(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        answer, revision = self.enroll_while_page_saves(
            room, (409, {"accepted": False, "reason": "unavailable"}))
        self.assertEqual(answer, (409, {"accepted": False, "reason": "unavailable"}))
        self.assertNotIn(NEW, self.room_rows(room))
        self.assertNotIn(NEW, self.rooms_index())
        self.assertNotEqual(self.request("/api/layout?room=" + room)[1]["revision"], revision,
                            "the page sees a foreign layout write")
        self.assertEqual(self.save_room_layout(room), 200)

    def test_a_new_placement_refused_after_its_request_timed_out_takes_out_its_row(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        answer, _ = self.enroll_while_page_saves(
            room, (409, {"accepted": False, "reason": "unavailable"}), late=True)
        self.assertEqual(answer, (503, {"error": "light change timed out"}))
        self.wait_until(lambda: NEW not in self.room_rows(room))
        self.assertNotIn(NEW, self.rooms_index())
        self.assertEqual(self.save_room_layout(room), 200)

    def test_a_refused_retry_of_a_saved_placement_keeps_its_row(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.connected_in(room)
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "unavailable"})
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 409)
        self.assertIn(NEW, self.room_rows(room))
        self.assertEqual(self.rooms_index().get(NEW), room)
        self.assertEqual(self.save_room_layout(room), 200)

    def migrated(self):
        self.catalog = {"connected": True, "providers": {"hue": "ready"}, "devices": [{
            "id": NEW, "provider": "hue", "name": "Hue Play", "model": "LCT024",
            "shape": SHAPE, "zones": 1, "supported": True, "online": True,
            "selectable": True, "ambiguous": False, "blocked": None,
            "layout_id": "play-left"}]}
        self.serve(FAST)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.assertEqual(self.request("/api/rooms/move",
                                      {"light": "play-left", "room": room})[0], 200)
        return room

    def set_enabled(self, light, enabled):
        def change(devices):
            for row in devices:
                if row["id"] == light:
                    row.pop("enabled", None)
                    if not enabled:
                        row["enabled"] = False
        return change

    def test_a_migrated_lamp_returned_and_refused_is_removed_again(self):
        room = self.migrated()
        self.save_rows(room, self.set_enabled("play-left", False))
        # The page returns it to its place while the enroll waits.
        answer, _ = self.enroll_while_page_saves(
            room, (409, {"accepted": False, "reason": "unavailable"}),
            self.set_enabled("play-left", True))
        self.assertEqual(answer[0], 409)
        self.assertIs(self.room_rows(room)["play-left"].get("enabled"), False)
        self.assertEqual(self.rooms_index().get("play-left"), room)
        self.assertEqual(self.save_room_layout(room), 200)

    def test_a_refused_retry_of_a_placed_migrated_lamp_keeps_its_row(self):
        room = self.migrated()
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "unavailable"})
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 409)
        self.assertNotIn("enabled", self.room_rows(room)["play-left"])

    def test_a_late_already_enrolled_answer_keeps_a_saved_placement(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.connected_in(room)
        answer, _ = self.enroll_while_page_saves(
            room, (409, {"accepted": False, "reason": "enrolled"}), lambda devices: None,
            late=True, placed=False)
        self.assertEqual(answer, (503, {"error": "light change timed out"}))
        self.assertIn(NEW, self.room_rows(room))
        self.assertEqual(self.rooms_index().get(NEW), room)
        self.assertEqual(self.save_room_layout(room), 200)

    def test_an_already_enrolled_answer_keeps_a_new_placement(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        answer, _ = self.enroll_while_page_saves(
            room, (409, {"accepted": False, "reason": "enrolled"}), late=True)
        self.assertEqual(answer, (503, {"error": "light change timed out"}))
        self.assertIn(NEW, self.room_rows(room))
        self.assertEqual(self.rooms_index().get(NEW), room)
        self.assertEqual(self.save_room_layout(room), 200)

    def test_an_already_enrolled_answer_takes_back_a_room_no_row_needs(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "enrolled"})
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 409)
        self.assertNotIn(NEW, self.rooms_index())

    def test_a_late_not_enrolled_answer_is_a_removal(self):
        self.serve(SHORT)
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        self.connected_in(room)
        self.answers["/lights/remove"] = (409, {"accepted": False, "reason": "not_enrolled"})
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW}),
                         (503, {"error": "light change timed out"}))
        self.gate.set()
        self.wait_until(lambda: NEW not in self.rooms_index())
        self.assertNotIn(NEW, self.room_rows(room))

    def test_a_refused_placement_without_a_saved_row_leaves_the_layout(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        before = self.request("/api/layout?room=" + room)[1]
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "unavailable"})
        self.assertEqual(self.request("/api/lights/enroll",
                                      {"id": NEW, "room": room, "placed": True})[0], 409)
        self.assertEqual(self.request("/api/layout?room=" + room)[1], before)

    def first_room_with_row(self):
        """The first room, whose layout the page saved with NEW's row before the
        enroll reached the worker."""
        room = self.request("/api/rooms")[1]["rooms"][0]["id"]
        self.page_saves_row(room)
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "unavailable"})
        return room

    def test_a_placement_whose_row_was_saved_first_loses_it_on_a_refusal(self):
        room = self.first_room_with_row()
        self.assertEqual(self.request("/api/lights/enroll",
                                      {"id": NEW, "room": room, "placed": True})[0], 409)
        self.assertNotIn(NEW, self.room_rows(room))
        self.assertEqual(self.save_room_layout(room), 200)

    def test_a_refused_retry_without_placed_keeps_a_row_saved_first(self):
        room = self.first_room_with_row()
        self.assertEqual(self.request("/api/lights/enroll", {"id": NEW, "room": room})[0], 409)
        self.assertIn(NEW, self.room_rows(room))
        self.assertEqual(self.save_room_layout(room), 200)

    def test_placed_must_be_a_boolean(self):
        room = self.request("/api/rooms")[1]["rooms"][0]["id"]
        for placed in ("yes", 1, None):
            self.assertEqual(self.request("/api/lights/enroll",
                                          {"id": NEW, "room": room, "placed": placed}),
                             (400, {"error": "invalid light request"}))
        self.assertEqual(self.request("/api/lights/remove", {"id": NEW, "placed": True}),
                         (400, {"error": "invalid light request"}))
        self.assertEqual(self.calls, [])

    def test_a_staged_room_that_cannot_be_read_back_is_taken_back(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        original, armed = Rooms.state, [True]

        def state(rooms):
            if armed and NEW in rooms.index()["lights"]:
                armed.clear()
                raise OSError("disk")
            return original(rooms)

        with mock.patch.object(Rooms, "state", state):
            answer = self.request("/api/lights/enroll", {"id": NEW, "room": room})
        self.assertEqual(answer, (503, {"error": "room storage unavailable"}))
        self.assertNotIn(NEW, self.rooms_index())
        self.assertEqual(self.calls, [])

    def test_a_refused_placement_keeps_the_row_of_a_lamp_another_page_connected(self):
        room = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        # Two pages place the same lamp; the first connects it and saves its row.
        self.assertEqual(self.request("/api/lights/enroll",
                                      {"id": NEW, "room": room, "placed": True})[0], 200)
        self.page_saves_row(room)
        # The second is refused: Sync cannot be paused for it.
        self.serve({**FAST, "stop_wait": 0.1})
        self.box.syncing = True
        box_stop = self.box.set_sync

        def refuse_stop(active):
            if not active:
                return 503, self.box.status()
            return box_stop(active)

        self.box.set_sync = refuse_stop
        self.assertEqual(self.request("/api/lights/enroll",
                                      {"id": NEW, "room": room, "placed": True}),
                         (409, {"accepted": False, "reason": "sync_active"}))
        self.assertIn(NEW, self.room_rows(room))
        self.assertEqual(self.rooms_index().get(NEW), room)

    def connected_with_row(self):
        """NEW connected in a first room with its saved row; return it and a second."""
        first = self.request("/api/rooms/create", {"name": "Bedroom"})[1]["rooms"][1]["id"]
        second = self.request("/api/rooms/create", {"name": "Kitchen"})[1]["rooms"][2]["id"]
        self.connected_in(first)
        self.answers["/lights/enroll"] = (409, {"accepted": False, "reason": "enrolled"})
        return first, second

    def test_placing_a_connected_lamp_in_another_room_moves_it(self):
        first, second = self.connected_with_row()
        self.assertEqual(self.request("/api/lights/enroll",
                                      {"id": NEW, "room": second, "placed": True}),
                         (409, {"accepted": False, "reason": "enrolled"}))
        self.assertEqual(self.rooms_index().get(NEW), second)
        self.assertIn(NEW, self.room_rows(second), "its row moved with it")
        self.assertNotIn(NEW, self.room_rows(first))
        self.assertEqual(self.save_room_layout(second), 200)
        self.assertEqual(self.save_room_layout(first), 200)

    def test_a_move_the_room_rules_refuse_answers_with_their_refusal(self):
        first, second = self.connected_with_row()
        self.save_rows(second, lambda devices: devices.extend(
            {"id": f"virtual-{index}", "scale": 100, "orientation": "horizontal",
             "positionCm": {"x": 10 + 5 * index, "height": 60, "depth": 30},
             "shape": SHAPE, "name": "Lamp"} for index in range(12 - len(devices))))
        self.assertEqual(self.request("/api/lights/enroll",
                                      {"id": NEW, "room": second, "placed": True}),
                         (409, {"accepted": False, "reason": "layout_full"}))
        self.assertEqual(self.rooms_index().get(NEW), first)
        self.assertIn(NEW, self.room_rows(first))
        self.assertEqual(self.save_room_layout(first), 200)

    def test_a_refused_fallback_move_takes_back_the_row_the_placement_saved(self):
        first, second = self.connected_with_row()

        def page_saves_and_sync_starts(devices):
            # The page saves its row in the new room; Sync starts before the answer.
            devices.append(dict(DEVICE_ROW))
            self.box.syncing = True

        answer, _ = self.enroll_while_page_saves(
            second, (409, {"accepted": False, "reason": "enrolled"}),
            page_saves_and_sync_starts)
        self.assertEqual(answer, (409, {"accepted": False, "reason": "sync_active"}))
        self.assertEqual(self.rooms_index().get(NEW), first)
        self.assertNotIn(NEW, self.room_rows(second))
        self.assertIn(NEW, self.room_rows(first))
        self.assertEqual(self.save_room_layout(second), 200)
        self.assertEqual(self.save_room_layout(first), 200)

    def test_a_placement_never_started_does_no_cleanup(self):
        self.serve({**FAST, "queue_limit": 1})
        thread, result, gate = self.held_enroll(
            {"id": "device-" + "d" * 32}, (200, {"accepted": True, "restarting": True}))
        waiting = threading.Thread(target=lambda: self.request(
            "/api/lights/enroll", {"id": "device-" + "e" * 32}))
        waiting.start()
        self.queued(1)
        locks, discoveries = [], self.discoveries
        enter = EditLock.__enter__

        def counted(lock):
            locks.append(threading.current_thread().name)
            return enter(lock)

        with mock.patch.object(EditLock, "__enter__", counted):
            for body in ({"id": NEW, "placed": True},
                         {"id": NEW, "room": self.request("/api/rooms")[1]["rooms"][0]["id"],
                          "placed": True}):
                self.assertEqual(self.request("/api/lights/enroll", body),
                                 (503, {"error": "light change queue full"}))
        self.assertEqual((locks, self.discoveries), ([], discoveries))
        gate.set()
        thread.join(5)
        waiting.join(5)


if __name__ == "__main__":
    unittest.main()
