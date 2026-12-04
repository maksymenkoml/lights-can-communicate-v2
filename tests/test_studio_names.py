"""Light Studio's name route: one name per enrolled lamp, kept in the core name store."""

import errno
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
from desk_layout import validate_layout  # noqa: E402
from lamp_names import LampNames  # noqa: E402
from rooms import FIRST_ROOM  # noqa: E402
from test_desk_layout import layout  # noqa: E402
from test_light_registry import sample  # noqa: E402
from test_setup_studio import studio  # noqa: E402

from lights_can_communicate_v2_core.light_registry import LightRegistry  # noqa: E402

HUE = "play-left"
GOVEE = "govee-left"


class StudioNamesTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_studio_names_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / "desk-layout.json").write_text(json.dumps(validate_layout(layout())))
        LightRegistry.from_dict(sample()).save(self.state / "lights.json")
        self.start()

    def start(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), studio.handler_for(
            self.state / "missing-token", self.state, source_fetch=lambda: True))
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        self.base = "http://127.0.0.1:" + str(server.server_port)

        def close():
            server.shutdown()
            server.server_close()
            worker.join(2)

        self.addCleanup(close)

    def request(self, path, body=None, raw=None, kind="application/json", **headers):
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, data=data, method="GET" if data is None else "POST",
            headers={"Content-Type": kind, "Origin": self.base, **headers})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as response:
            with response:
                return response.code, json.load(response)

    def store(self):
        return LampNames(self.state / "lamp-names.json")

    def test_names_route_reads_and_renames(self):
        self.assertEqual(self.request("/api/names"), (200, {"names": {}}))
        status, body = self.request("/api/names", {"light": HUE, "name": "  Shelf  "})
        self.assertEqual((status, body), (200, {"names": {HUE: "Shelf"}}))
        self.assertEqual(self.request("/api/names"), (200, {"names": {HUE: "Shelf"}}))
        # The core's other processes read the same file, with the owner's source.
        self.assertEqual(self.store().entry(HUE)["source"], "studio")
        self.assertEqual(self.store().names(), {HUE: "Shelf"})
        # The same name again changes nothing and still answers with the names.
        self.assertEqual(self.request("/api/names", {"light": HUE, "name": "Shelf"})[0], 200)

    def test_a_too_long_hue_name_is_refused(self):
        self.assertEqual(self.request("/api/names", {"light": HUE, "name": "H" * 32})[0], 200)
        status, body = self.request("/api/names", {"light": HUE, "name": "H" * 33})
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        self.assertEqual(self.store().names(), {HUE: "H" * 32})

    def test_a_govee_name_may_have_64_characters(self):
        status, body = self.request("/api/names", {"light": GOVEE, "name": "G" * 64})
        self.assertEqual((status, body["names"][GOVEE]), (200, "G" * 64))
        self.assertEqual(self.request("/api/names", {"light": GOVEE, "name": "G" * 65})[0], 400)

    def test_an_invalid_body_or_name_is_400(self):
        for body in ({"light": HUE}, {"light": HUE, "name": "x", "extra": 1}, {"name": "x"},
                     {"light": HUE, "name": ""}, {"light": HUE, "name": "   "},
                     {"light": HUE, "name": 5}, {"light": 5, "name": "x"},
                     {"light": HUE, "name": "a\u0000b"}, {"light": HUE, "name": "a\nb"}, []):
            with self.subTest(body=body):
                self.assertEqual(self.request("/api/names", body)[0], 400)
        self.assertEqual(self.request("/api/names", raw=b"{not json")[0], 400)
        self.assertEqual(self.store().names(), {})

    def test_an_unknown_light_is_404(self):
        for light in ("device-" + "a" * 32, "virtual-abc", "nothing", "govee-gone"):
            with self.subTest(light=light):
                self.assertEqual(self.request("/api/names", {"light": light, "name": "x"})[0],
                                 404)
        self.assertEqual(self.store().names(), {})

    def test_a_drawn_lamp_stays_a_layout_edit(self):
        # A drawn (virtual) lamp is not in the registry and keeps its name in the layout.
        self.assertEqual(self.request("/api/names", {"light": "virtual-lamp1", "name": "x"})[0],
                         404)

    def test_names_route_takes_only_local_json(self):
        body = {"light": HUE, "name": "Shelf"}
        self.assertEqual(self.request("/api/names", body, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.request("/api/names", body, Host="evil.example")[0], 403)
        self.assertEqual(self.request("/api/names", body, kind="text/plain")[0], 415)
        self.assertEqual(self.request("/api/names", raw=b"x" * 2048)[0], 413)
        self.assertEqual(self.request("/api/names", None, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.store().names(), {})

    def test_an_unreadable_registry_or_store_is_503(self):
        (self.state / "lights.json").write_text("{broken")
        self.assertEqual(self.request("/api/names", {"light": HUE, "name": "x"}),
                         (503, {"error": "names unavailable"}))

    def test_a_failing_store_is_503_and_reads_still_answer(self):
        # A directory in place of the store file cannot be written or replaced.
        (self.state / "lamp-names.json").unlink()
        (self.state / "lamp-names.json").mkdir()
        status, body = self.request("/api/names", {"light": HUE, "name": "x"})
        self.assertEqual((status, body), (503, {"error": "names unavailable"}))
        self.assertEqual(self.request("/api/names")[0], 200)

    def test_a_held_up_rename_does_not_replace_a_newer_one(self):
        def rename(name, seq, client="a1"):
            return self.request("/api/names", {"light": HUE, "name": name,
                                               "client": client, "seq": seq})

        self.assertEqual(rename("Newer", 2), (200, {"names": {HUE: "Newer"}}))
        self.assertEqual(rename("Older", 1), (200, {"names": {HUE: "Newer"}}))
        # Another page and another lamp have their own order.
        self.assertEqual(rename("Other page", 1, "b2"), (200, {"names": {HUE: "Other page"}}))
        self.assertEqual(self.request("/api/names", {"light": GOVEE, "name": "Desk",
                                                     "client": "a1", "seq": 1})[0], 200)
        self.assertEqual(rename("Bad", "3")[0], 400)

    def test_a_directory_at_the_store_path_blocks_a_layout_save(self):
        folder = TemporaryDirectory(prefix="tmp_studio_names_old_")
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        LightRegistry.from_dict(sample()).save(self.state / "lights.json")
        data = validate_layout(layout())
        data["version"] = 9
        for row in data["devices"]:
            if row["id"] == HUE:
                row["name"] = "Window bar"
        path = self.state / "desk-layout.json"
        path.write_text(json.dumps(data))
        (self.state / "lamp-names.json").mkdir()
        self.start()
        current = self.request("/api/layout")[1]
        answer = self.request("/api/layout", current["layout"],
                              **{"If-Match": '"' + current["revision"] + '"'})
        self.assertEqual(answer, (503, {"error": "names unavailable"}))
        self.assertEqual(json.loads(path.read_text()), data)

    def test_the_first_read_takes_the_names_an_older_layout_stored(self):
        # A layout save before any read would erase these role names; the server reads
        # the store once at start, before it serves.
        folder = TemporaryDirectory(prefix="tmp_studio_names_old_")
        self.addCleanup(folder.cleanup)
        old = Path(folder.name)
        LightRegistry.from_dict(sample()).save(old / "lights.json")
        data = layout()
        data["version"] = 9
        for row in data["devices"]:
            if row["id"] == HUE:
                row["name"] = "Window bar"
        (old / "desk-layout.json").write_text(json.dumps(data))
        self.state = old
        self.start()
        self.assertEqual(self.store().names(), {HUE: "Window bar"})
        self.assertEqual(self.request("/api/names"), (200, {"names": {HUE: "Window bar"}}))

    def test_a_failed_seed_blocks_a_layout_save_until_the_names_are_stored(self):
        folder = TemporaryDirectory(prefix="tmp_studio_names_old_")
        self.addCleanup(folder.cleanup)
        old = Path(folder.name)
        LightRegistry.from_dict(sample()).save(old / "lights.json")
        data = validate_layout(layout())
        data["version"] = 9
        for row in data["devices"]:
            if row["id"] == HUE:
                row["name"] = "Window bar"
        (old / "desk-layout.json").write_text(json.dumps(data))
        self.state = old
        failing = mock.patch("lamp_names._write_json",
                             side_effect=OSError(errno.ENOSPC, "full"))
        with failing:
            self.start()
            status, current = self.request("/api/layout")
            revision = '"' + current["revision"] + '"'
            status, body = self.request("/api/layout", current["layout"],
                                        **{"If-Match": revision})
            self.assertEqual((status, body), (503, {"error": "names unavailable"}))
            # The older layout, with its role name, is still on disk.
            stored = json.loads((old / "desk-layout.json").read_text())
            self.assertEqual(stored["version"], 9)
            status, body = self.request("/api/rooms/rename",
                                        {"room": FIRST_ROOM, "name": "Den"})
            self.assertEqual((status, body), (503, {"error": "names unavailable"}))
        self.assertFalse((old / "lamp-names.json").exists())
        # The disk recovered: the save stores the names first, then the layout.
        status, body = self.request("/api/layout", current["layout"], **{"If-Match": revision})
        self.assertEqual(status, 200)
        self.assertEqual(self.store().names(), {HUE: "Window bar"})


if __name__ == "__main__":
    unittest.main()
