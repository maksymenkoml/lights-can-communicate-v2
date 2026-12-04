"""A fresh install in Light Studio: its first room and the setup card (#59)."""

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from test_desk_layout import layout
from test_light_registry import sample
from test_setup_studio import studio

from lights_can_communicate_v2_core.light_registry import LightRegistry

FIRST_ROOM = "room-00000001"
EMPTY = {"version": studio.LAYOUT_VERSION, "gridStepCm": 5, "room": "Office",
         "furniture": [], "devices": []}


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_first_run_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.gateway = {"clients": []}

    def start(self):
        real = studio._read_local_json

        def read(url, timeout, headers=None):
            if url.endswith("/probe/status"):
                if self.gateway is None:
                    raise OSError("gateway unavailable")
                return self.gateway
            return real(url, timeout, headers)

        patch = mock.patch.object(studio, "_read_local_json", read)
        patch.start()
        self.addCleanup(patch.stop)
        server = ThreadingHTTPServer(("127.0.0.1", 0), studio.handler_for(
            self.state / "missing-token", self.state,
            lights_post=lambda route, body: (200, {"accepted": True}),
            live_fetch=lambda: {}))
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        self.base = "http://127.0.0.1:" + str(server.server_port)

        def close():
            server.shutdown()
            server.server_close()
            worker.join(2)

        self.addCleanup(close)

    def request(self, path, body=None, **headers):
        request = urllib.request.Request(
            self.base + path, data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Origin": self.base, **headers})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as response:
            with response:
                return response.code, json.load(response)

    def test_a_fresh_install_saves_its_room_and_then_takes_the_sync_box(self):
        self.start()
        body = self.request("/api/rooms")[1]
        self.assertEqual((body["rooms"], body["sync"]),
                         ([{"id": FIRST_ROOM, "name": "Office"}], None))
        status, saved = self.request("/api/layout", EMPTY, **{"If-Match": '""'})
        self.assertEqual(status, 200)
        # The box samples a display, so the room needs one first.
        place = {"room": FIRST_ROOM}
        self.assertEqual(self.request("/api/rooms/sync-box", place)[1]["reason"], "no_screen")
        screen = {"inches": 32, "on": None, "positionCm": {"x": 80, "height": 110, "depth": 0}}
        status, _ = self.request("/api/layout", {**saved["layout"], "screen": screen},
                                 **{"If-Match": saved["revision"]})
        self.assertEqual(status, 200)
        self.assertEqual(self.request("/api/rooms/sync-box", place)[1]["sync"], FIRST_ROOM)

    def test_an_unreadable_layout_is_not_a_new_room(self):
        (self.state / "desk-layout.json").write_text("{")
        self.start()
        # The page must not replace it with an empty room.
        self.assertIsNone(self.request("/api/rooms")[1]["rooms"][0]["name"])

    def test_the_card_is_open_on_a_fresh_install_until_it_is_closed(self):
        self.start()
        card = {"open": True, "have": None, "skipped": [], "app": False, "box": False}
        self.assertEqual(self.request("/api/setup"), (200, card))
        self.gateway = {"clients": ["Hue#Owner's phone", "HueSyncBox#1"]}
        card = {"open": True, "have": ["govee", "home"], "skipped": ["hue"],
                "app": True, "box": True}
        self.request("/api/setup", {"have": ["govee", "home"]})
        # The client names name the owner's devices: only the two answers leave the server.
        self.assertEqual(self.request("/api/setup", {"skipped": ["hue"]}), (200, card))
        self.gateway = None
        self.assertEqual(self.request("/api/setup")[1], {**card, "app": False, "box": False})
        for bad in ({}, [], {"skipped": ["tv"]}, {"skipped": [[]]}, {"have": ["tv"]},
                    {"have": None}, {"have": [], "skipped": []}, {"closed": False},
                    {"closed": True, "skipped": []}):
            self.assertEqual(self.request("/api/setup", bad)[0], 400, bad)
        self.assertEqual(self.request("/api/setup", {"closed": True}), (200, {"open": False}))
        # A restart and a saved room do not bring it back.
        self.start()
        self.assertEqual(self.request("/api/setup")[1], {"open": False})

    def test_a_started_setup_stays_open_after_a_restart(self):
        self.start()
        self.request("/api/layout", EMPTY, **{"If-Match": '""'})
        LightRegistry.from_dict(sample()).save(self.state / "lights.json")
        self.start()
        self.assertTrue(self.request("/api/setup")[1]["open"])

    def test_an_existing_install_never_shows_the_card(self):
        for name, write in {
            "layout": lambda: (self.state / "desk-layout.json").write_text(json.dumps(layout())),
            "damaged layout": lambda: (self.state / "desk-layout.json").write_text("{"),
            "lamps": lambda: LightRegistry.from_dict(sample()).save(self.state / "lights.json"),
            "damaged registry": lambda: (self.state / "lights.json").write_text("{"),
        }.items():
            with self.subTest(name):
                for path in self.state.iterdir():
                    path.unlink()
                write()
                self.start()
                self.assertEqual(self.request("/api/setup")[1], {"open": False})

    def test_a_damaged_setup_file_keeps_the_card_closed(self):
        (self.state / "setup.json").write_text("{")
        self.start()
        self.assertEqual(self.request("/api/setup")[1], {"open": False})


if __name__ == "__main__":
    unittest.main()
