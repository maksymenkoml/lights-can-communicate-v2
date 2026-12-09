import importlib.util
import io
import json
import os
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

spec = importlib.util.spec_from_file_location(
    "setup_studio", Path(__file__).resolve().parents[1] / "studio/server.py"
)
studio = importlib.util.module_from_spec(spec)
spec.loader.exec_module(studio)

from lights_can_communicate_v2_core.lamp_types import TYPES  # noqa: E402


def layout():
    """A layout in the current format: older versions are refused on write."""
    from desk_layout import validate_layout
    from test_desk_layout import layout as stored

    return validate_layout(stored())


def catalog_device(**changes):
    return {
        "id": "device-" + "a" * 32, "provider": "govee", "name": "Third lamp",
        "model": "H6076", "shape": "floor", "zones": 7, "supported": True,
        "online": True, "selectable": True, "ambiguous": False, "blocked": None,
        "layout_id": None, "height_cm": 136, "width_cm": None, **changes,
    }


def placement(device=None):
    item = device or catalog_device()
    return {key: item[key] for key in ("id", "name", "model", "shape", "zones")} | {
        "scale": 80, "orientation": "horizontal",
        "positionCm": {"x": 100, "height": 60, "depth": 30},
    }


@contextmanager
def discovery_server(fetch):
    with TemporaryDirectory(prefix="tmp_studio_discovery_") as folder:
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            studio.handler_for(Path(folder) / "missing-token", catalog_fetch=fetch),
        )
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_port)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(path="/api/discovery", body=None, **headers):
            data = None if body is None else json.dumps(body).encode()
            if data is not None and "If-Match" not in headers:
                # Writes name the revision they edit; tests override it explicitly.
                headers["If-Match"] = '"' + (request("/api/layout")["revision"] or "") + '"'
            try:
                with opener.open(urllib.request.Request(
                    base + path, data=data,
                    headers={"Content-Type": "application/json", "Origin": base, **headers},
                )) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                error.close()
                raise

        try:
            yield request
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class StudioTests(unittest.TestCase):
    def test_zone_survives_older_client_save_and_explicit_null_resets_it(self):
        from test_floor_zone_contract import custom_zone

        with discovery_server(lambda: {}) as request:
            data = layout()
            data['syncZone'] = custom_zone()
            saved = request('/api/layout', data)
            older = layout()
            older['furniture'][0]['width'] = 180
            saved = request('/api/layout', older, **{'If-Match': saved['revision']})
            self.assertEqual(saved['layout']['syncZone'], data['syncZone'])
            older['syncZone'] = None
            reset = request('/api/layout', older, **{'If-Match': saved['revision']})
            self.assertNotIn('syncZone', reset['layout'])
            self.assertEqual(request('/api/layout'), reset)

    def test_scene_zone_and_fade_switches_round_trip_and_an_omitted_scene_zone_survives(self):
        from test_floor_zone_contract import custom_zone

        with discovery_server(lambda: {}) as request:
            data = layout() | {'sceneZone': custom_zone(), 'sceneFalloff': True,
                               'syncFalloff': False}
            data['devices'][0]['sceneScale'] = 40
            saved = request('/api/layout', data)
            self.assertEqual(saved['layout']['sceneZone'], data['sceneZone'])
            self.assertEqual(saved['layout']['devices'][0]['sceneScale'], 40)
            self.assertIs(saved['layout']['sceneFalloff'], True)
            self.assertIs(saved['layout']['syncFalloff'], False)
            older = layout() | {'sceneFalloff': True, 'syncFalloff': False}
            saved = request('/api/layout', older, **{'If-Match': saved['revision']})
            self.assertEqual(saved['layout']['sceneZone'], data['sceneZone'])
            older['sceneZone'] = None
            reset = request('/api/layout', older, **{'If-Match': saved['revision']})
            self.assertNotIn('sceneZone', reset['layout'])

    def test_discovery_proxy_preserves_public_metadata_and_hides_private_fields(self):
        snapshot = {"connected": True, "devices": [catalog_device(ip="private-ip")],
                    "providers": {"govee": "ready", "hue": "ready"}, "token": "secret"}
        with discovery_server(lambda: snapshot) as request:
            result = request()
            self.assertEqual(result["devices"], [catalog_device()])
            self.assertEqual(result["providers"], {"govee": "ready", "hue": "ready"})
            self.assertNotIn("private-ip", json.dumps(result))
            self.assertNotIn("secret", json.dumps(result))
            self.assertEqual(result["types"], TYPES)
            with self.assertRaises(urllib.error.HTTPError) as error:
                request(Origin="https://unrelated.example")
            self.assertEqual(error.exception.code, 403)

    def test_discovery_failures_are_recoverable_and_do_not_expose_exception_text(self):
        body = io.BytesIO(b"secret-body")
        for failure in (OSError("secret-token private-address"), RuntimeError("secret-callback"),
                        urllib.error.HTTPError("http://private/", 401, "secret-auth", {}, body)):
            def unavailable():
                raise failure
            with self.subTest(failure=type(failure)), discovery_server(unavailable) as request:
                result = request()
                self.assertFalse(result["connected"])
                self.assertEqual(result["devices"], [])
                self.assertEqual(result["types"], TYPES)
                self.assertNotIn("secret", json.dumps(result))
        self.assertTrue(body.closed)

    def test_discovery_projection_rejects_nested_metadata_and_keeps_provider_states(self):
        snapshot = {"connected": True, "devices": [
            catalog_device(name={"secret": "private-token"}),
            catalog_device(id="device-" + "b" * 32, supported=False, selectable=False,
                           shape=None, zones=None, model="plug", height_cm=None),
        ], "providers": {"govee": "discovering", "hue": "not_configured"}}
        with discovery_server(lambda: snapshot) as request:
            result = request()
            self.assertEqual(len(result["devices"]), 1)
            self.assertIsNone(result["devices"][0]["shape"])
            self.assertEqual(result["providers"],
                             {"govee": "discovering", "hue": "not_configured"})
            self.assertNotIn("private-token", json.dumps(result))

    def test_discovery_projection_keeps_every_lamp_type_and_lights_without_one(self):
        rows = [catalog_device(id="device-" + format(index, "032x"), shape=shape, zones=1,
                               height_cm=TYPES[shape]["height_cm"],
                               width_cm=TYPES[shape]["width_cm"])
                for index, shape in enumerate(TYPES)]
        rows.append(catalog_device(id="device-" + "b" * 32, model="H9ZZZ", shape=None, zones=1,
                                   height_cm=None, width_cm=None))
        rows.append(catalog_device(id="device-" + "c" * 32, model="H6093", shape=None, zones=1,
                                   height_cm=None, selectable=False, blocked="white_only"))
        rows.append(catalog_device(id="device-" + "d" * 32, ambiguous=True, selectable=False,
                                   blocked="ambiguous"))
        with discovery_server(lambda: {"connected": True, "devices": rows,
                                       "providers": {"govee": "ready"}}) as request:
            result = request()
        self.assertEqual(result["devices"], rows)
        self.assertIn("uplighter", result["types"])
        self.assertEqual(result["types"]["table"]["lens_cm"], 17)

    def test_discovery_projection_rejects_unknown_types_and_blocked_reasons(self):
        for changes in ({"shape": "socket"}, {"shape": "FLOOR"}, {"shape": 7},
                        {"blocked": "plug"}, {"blocked": True},
                        # A blocked light is never selectable; a light has zones.
                        {"blocked": "white_only"}, {"zones": None},
                        {"height_cm": 0}, {"width_cm": float("inf")}):
            with self.subTest(changes=changes):
                snapshot = {"connected": True, "devices": [catalog_device(**changes)],
                            "providers": {"govee": "ready"}}
                self.assertEqual(studio.public_catalog(snapshot)["devices"], [])

    def test_a_placement_names_the_type_the_owner_chose(self):
        state = {"connected": True, "devices": [catalog_device(
            model="H9ZZZ", shape=None, zones=1, height_cm=None)],
            "providers": {"govee": "ready", "hue": "ready"}}
        with discovery_server(lambda: state) as request:
            initial = request("/api/layout", layout())
            data = layout()
            data["devices"].append(placement(catalog_device(model="H9ZZZ", shape=None, zones=1)))
            with self.assertRaises(urllib.error.HTTPError):  # a placement needs a type
                request("/api/layout", data, **{"If-Match": initial["revision"]})
            data["devices"][-1]["shape"] = "uplighter"
            saved = request("/api/layout", data, **{"If-Match": initial["revision"]})
            self.assertEqual(saved["layout"]["devices"][-1]["shape"], "uplighter")
            data["devices"][-1]["shape"] = "spot"  # the owner changes it later
            saved = request("/api/layout", data, **{"If-Match": saved["revision"]})
            self.assertEqual(saved["layout"]["devices"][-1]["shape"], "spot")
            data["devices"][-1]["shape"] = "socket"
            with self.assertRaises(urllib.error.HTTPError):
                request("/api/layout", data, **{"If-Match": saved["revision"]})

    def test_a_hue_light_without_a_model_is_listed_and_placed(self):
        hue = catalog_device(provider="hue", name="Hue light", model="", shape="bulb",
                             zones=1, height_cm=12, width_cm=7)
        state = {"connected": True, "devices": [hue],
                 "providers": {"govee": "ready", "hue": "ready"}}
        self.assertEqual(studio.public_catalog(state)["devices"], [hue])
        # A Govee light is driven by its model; a model is still required, and no
        # model is ever longer than 64 characters or anything but text.
        for changes in ({"model": ""}, {"model": None}, {"model": "H" * 65},
                        {"provider": "hue", "model": None}):
            with self.subTest(changes=changes):
                rows = studio.public_catalog({"devices": [catalog_device(**changes)]})
                self.assertEqual(rows["devices"], [])
        with discovery_server(lambda: state) as request:
            initial = request("/api/layout", layout())
            data = layout()
            data["devices"].append(placement(hue))
            saved = request("/api/layout", data, **{"If-Match": initial["revision"]})
            row = saved["layout"]["devices"][-1]
            self.assertEqual((row["model"], row["shape"]), ("", "bulb"))
            self.assertEqual(request("/api/layout")["layout"]["devices"][-1]["model"], "")

    def test_discovery_projection_keeps_a_table_lamp(self):
        table = catalog_device(model="H6022", shape="table", zones=1, height_cm=26,
                               width_cm=16)
        with discovery_server(lambda: {"connected": True, "devices": [table],
                                       "providers": {"govee": "ready"}}) as request:
            self.assertEqual(request()["devices"][0]["shape"], "table")

    def test_malformed_layout_posts_return_validation_errors_without_losing_saved_geometry(self):
        with discovery_server(lambda: {}) as request:
            saved = request("/api/layout", layout())
            for body in (["bad"], {"devices": [None]}):
                with self.subTest(body=body), self.assertRaises(urllib.error.HTTPError) as error:
                    request("/api/layout", body)
                self.assertEqual(error.exception.code, 400)
                self.assertEqual(request("/api/layout"), saved)

    def test_only_selectable_canonical_new_bindings_are_accepted_and_saved_rows_edit_offline(self):
        state = {"connected": True, "devices": [catalog_device()],
                 "providers": {"govee": "ready", "hue": "ready"}}
        def fetch():
            if state is None:
                raise OSError("offline")
            return state
        with discovery_server(fetch) as request:
            initial = request("/api/layout", layout())
            data = layout()
            data["devices"].append(placement())
            for mutation in ("unknown", "metadata", "offline", "ambiguous", "legacy", "duplicate"):
                candidate = json.loads(json.dumps(data))
                state["devices"] = [catalog_device()]
                if mutation == "unknown":
                    candidate["devices"][-1]["id"] = "device-" + "b" * 32
                elif mutation == "metadata":
                    candidate["devices"][-1]["zones"] = 1
                elif mutation == "offline":
                    state["devices"][0].update(online=False, selectable=False)
                elif mutation == "ambiguous":
                    state["devices"][0].update(ambiguous=True)
                elif mutation == "legacy":
                    state["devices"][0]["layout_id"] = "govee-left"
                else:
                    candidate["devices"].append(placement())
                with self.subTest(mutation=mutation), self.assertRaises(urllib.error.HTTPError):
                    request("/api/layout", candidate, **{"If-Match": initial["revision"]})
                self.assertEqual(request("/api/layout"), initial)
            state["devices"] = [catalog_device()]
            saved = request("/api/layout", data, **{"If-Match": initial["revision"]})
            expected = {**placement(), "sceneScale": placement()["scale"]}
            self.assertEqual(saved["layout"]["devices"][-1], expected)
            state = None
            data["devices"][-1]["scale"] = 35
            edited = request("/api/layout", data, **{"If-Match": saved["revision"]})
            self.assertEqual(edited["layout"]["devices"][-1]["scale"], 35)
            data["devices"][-1]["model"] = "forged"
            with self.assertRaises(urllib.error.HTTPError):
                request("/api/layout", data)
            data["devices"].pop()
            self.assertEqual(len(request("/api/layout", data)["layout"]["devices"]), 6)

    def test_layout_api_persists_geometry_and_rejects_cross_origin_or_stale_writes(self):
        with TemporaryDirectory(prefix="tmp_studio_layout_") as folder:
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0), studio.handler_for(Path(folder) / "missing-token")
            )
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            base = "http://127.0.0.1:" + str(server.server_port)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def post(body, **headers):
                return opener.open(
                    urllib.request.Request(
                        base + "/api/layout",
                        data=json.dumps(body).encode(),
                        method="POST",
                        headers={"Content-Type": "application/json", "Origin": base, **headers},
                    )
                )

            try:
                with opener.open(base + "/api/layout") as response:
                    self.assertIsNone(json.load(response)["layout"])
                with post(layout(), **{"If-Match": '""'}) as response:
                    result = json.load(response)
                self.assertEqual(result["layout"]["furniture"][0]["width"], 160)
                current = {"If-Match": '"' + result["revision"] + '"'}
                with opener.open(base + "/api/layout") as response:
                    self.assertEqual(json.load(response), result)
                older = layout() | {"version": 3}
                previous = layout() | {"version": 8}
                for body, headers, code in [
                    (layout(), {**current, "Origin": "https://unrelated.example"}, 403),
                    (layout(), {**current, "Host": "unrelated.example"}, 403),
                    (layout(), {}, 428),
                    (layout(), {"If-Match": "stale-revision"}, 409),
                    (older, current, 400),
                    (previous, current, 400),
                ]:
                    with (
                        self.subTest(headers=headers, version=body["version"]),
                        self.assertRaises(urllib.error.HTTPError) as e,
                    ):
                        post(body, **headers)
                    self.assertEqual(e.exception.code, code)
                    e.exception.close()
                bad = layout()
                bad["devices"][0]["ip"] = "192.168.10.123"
                with self.assertRaises(urllib.error.HTTPError) as error:
                    post(bad, **current)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
                # The first write turns the single layout into the first room.
                self.assertEqual(
                    json.loads((Path(folder) / "rooms/room-00000001.json").read_text()),
                    result["layout"])
                self.assertFalse((Path(folder) / "desk-layout.json").exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_a_migrated_version_three_file_changes_the_revision_seen_by_old_pages(self):
        from desk_layout import LayoutStore
        from test_desk_layout import layout as stored

        with TemporaryDirectory(prefix="tmp_studio_migration_") as folder:
            path = Path(folder) / "desk-layout.json"
            older = stored() | {"version": 3}
            path.write_text(json.dumps(older))
            old_revision = LayoutStore.digest(older)
            store = LayoutStore(path)
            self.assertEqual(store.snapshot()["version"], 10)
            self.assertNotEqual(store.revision(), old_revision)

    def test_status_projection_excludes_keys_unselected_devices_and_raw_commands(self):
        result = studio.project_status(
            {
                "hue_key": "secret-key",
                "video": {"active": True, "ready": True, "frame_age": .1,
                          "session": "private-session"},
                "targets": [
                    {
                        "light": "govee-left",
                        "status_age": .1,
                        "native": {
                            "identity_verified": True,
                            "onOff": 1,
                            "brightness": 51,
                            "secret": "secret-token",
                        },
                    },
                    {"light": "third", "native": {"onOff": 1}},
                ],
                "hue_play": {
                    "hue_center": {
                        "healthy": True,
                        "native_age": .1,
                        "native_on": True,
                        "native_brightness": 39,
                        "last_payload": {"sensitive": "secret-body"},
                    }
                },
            }
        )
        encoded = json.dumps(result)
        self.assertEqual(result["mode"], "sync")
        self.assertEqual(
            {key: result["lamps"]["govee-left"][key] for key in ("online", "on", "brightness")},
            {"online": True, "on": True, "brightness": 51}
        )
        for forbidden in ("secret-", "private-session", "third", "last_payload"):
            self.assertNotIn(forbidden, encoded)

    def test_server_serves_only_public_assets_and_rejects_write_routes(self):
        with TemporaryDirectory(prefix="tmp_studio_") as folder:
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0), studio.handler_for(Path(folder) / "missing-token")
            )
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            base = "http://127.0.0.1:" + str(server.server_port)
            try:
                with opener.open(base + "/") as response:
                    self.assertIn(b"Light Studio", response.read())
                for path in (
                    "/.lighting-stream.json",
                    "/server.py",
                    "/../bridge/state/adapter-token",
                ):
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        opener.open(base + path)
                    self.assertEqual(err.exception.code, 404)
                    err.exception.close()
                with opener.open(base + "/api/live") as response:
                    self.assertFalse(json.load(response)["connected"])
                request = urllib.request.Request(base + "/command", method="POST", data=b"{}")
                with self.assertRaises(urllib.error.HTTPError) as err:
                    opener.open(request)
                self.assertEqual(err.exception.code, 405)
                err.exception.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


class AppleHomeRouteTests(unittest.TestCase):
    def setUp(self):
        # Light Studio put bridge/ on the import path when it was loaded above.
        import homekit_bridge

        self.bridge = homekit_bridge
        temp = TemporaryDirectory(prefix="tmp_studio_apple_home_")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.state = root / "state"
        self.state.mkdir()
        (self.state / "adapter-token").write_text("a" * 48 + "\n")
        self.dir = root / "homekit"
        self.reachable = True
        self.homekit = {"directory": self.dir, "authority": "homekit",
                        "address": "192.168.1.40"}
        handler = studio.handler_for(self.state / "adapter-token", self.state,
                                     hosts=("nas.local",), homekit=self.homekit,
                                     homekit_reachable=lambda address: self.reachable)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.archive = root / "backup.tar.gz"

    def call(self, path, body=None, data=None, content_type="application/json",
             host="127.0.0.1", origin=None):
        if body is not None:
            data = json.dumps(body).encode()
        headers = {"Content-Type": content_type, "Host": f"{host}:{self.port}"}
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                         method="GET" if data is None else "POST",
                                         headers=headers)
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def identity(self, paired):
        self.bridge.create_identity(self.dir, "192.168.1.40")
        name = json.loads((self.dir / "config.json").read_text())["bridge"]["username"]
        (self.dir / "persist").mkdir()
        (self.dir / "persist" / f"AccessoryInfo.{name.replace(':', '')}.json").write_text(
            json.dumps({"pincode": "031-45-154", "setupID": "ABCD", "signSk": "cd" * 64,
                        "pairedClients": {"x": "ab" * 32} if paired else {}}))

    def external(self):
        (self.state / "homebridge-pairing.json").write_text(
            json.dumps({"version": 1, "pairedAt": 1000.0, "revokedAt": None}))

    def backup(self):
        from test_homekit_bridge import build_backup
        build_backup(self.archive)
        return self.archive.read_bytes()

    def test_each_state(self):
        self.assertEqual(self.call("/api/homekit"),
                         (200, {"state": "not-running", "reason": "Starting."}))
        self.external()
        self.assertEqual(self.call("/api/homekit"), (200, {"state": "external"}))
        self.identity(paired=False)
        status, body = self.call("/api/homekit")
        self.assertEqual((status, body["state"], body["setupCode"]),
                         (200, "not-added", "031-45-154"))
        self.assertEqual(len(body["qr"]), len(body["qr"][0]))
        self.assertNotIn("setupUri", body)
        self.reachable = False
        self.assertEqual(self.call("/api/homekit")[1]["state"], "not-running")
        self.homekit["authority"] = "owner"
        self.assertEqual(self.call("/api/homekit"), (200, {"state": "off"}))

    def test_homekit_never_returns_keys(self):
        self.identity(paired=False)
        _, body = self.call("/api/homekit")
        self.assertNotIn("cd" * 64, json.dumps(body))

    def test_move_stages_the_backup(self):
        self.external()
        status, body = self.call("/api/homekit/move", data=self.backup(),
                                 content_type="application/gzip")
        self.assertEqual((status, body), (200, {"state": "waiting"}))
        self.assertTrue((self.dir / "staged" / "config.json").exists())
        self.assertEqual(list(self.state.glob("tmp*")), [])  # the upload is removed

    def test_move_accepts_octet_stream(self):
        self.external()
        status, _ = self.call("/api/homekit/move", data=self.backup(),
                              content_type="application/octet-stream")
        self.assertEqual(status, 200)

    def test_move_refusals(self):
        self.external()
        self.assertEqual(self.call("/api/homekit/move", data=b"not a backup",
                                   content_type="application/gzip"),
                         (409, {"error": "not-a-backup"}))
        self.identity(paired=True)
        self.assertEqual(self.call("/api/homekit/move", data=self.backup(),
                                   content_type="application/gzip"),
                         (409, {"error": "paired"}))
        self.assertEqual(list(self.state.glob("tmp*")), [])

    def test_move_too_large(self):
        self.external()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/homekit/move", data=b"x", method="POST",
            headers={"Content-Type": "application/gzip", "Host": f"127.0.0.1:{self.port}",
                     "Content-Length": str(studio.BACKUP_LIMIT + 1)})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.opener.open(request, timeout=5)
        with caught.exception as error:
            self.assertEqual((error.code, json.load(error)), (413, {"error": "too-large"}))

    def test_move_needs_local_origin_and_a_gzip_type(self):
        self.external()
        self.assertEqual(self.call("/api/homekit/move", data=self.backup(),
                                   content_type="application/gzip",
                                   host="evil.example")[0], 403)
        self.assertEqual(self.call("/api/homekit/move", data=self.backup(),
                                   content_type="text/plain")[0], 415)

    def test_move_refused_when_homekit_is_off(self):
        self.homekit["authority"] = "owner"
        self.assertEqual(self.call("/api/homekit/move", data=self.backup(),
                                   content_type="application/gzip"),
                         (409, {"error": "off"}))

    def test_add_as_new_only_from_the_external_plugin(self):
        self.assertEqual(self.call("/api/homekit/new", {}), (409, {"error": "state"}))
        self.external()
        self.assertEqual(self.call("/api/homekit/new", {}), (200, {"state": "waiting"}))
        self.assertTrue((self.dir / "staged" / "config.json").exists())
        self.assertEqual(self.call("/api/homekit/new", {"x": 1})[0], 400)

    def raw_upload(self, length, body=b""):
        import socket
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        connection.sendall((f"POST /api/homekit/move HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                            f"Content-Type: application/gzip\r\nContent-Length: {length}\r\n"
                            "\r\n").encode() + body)
        return connection

    def answer(self, connection):
        data = b""
        while b"\r\n\r\n" not in data or not data.rstrip().endswith(b"}"):
            chunk = connection.recv(4096)
            if not chunk:
                break
            data += chunk
        connection.close()
        head, _, body = data.partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(body)

    def test_eligibility_is_checked_before_the_body(self):
        self.external()
        self.bridge.stage_new(self.dir, "192.168.1.40")
        connection = self.raw_upload(studio.BACKUP_LIMIT)  # announced, never sent
        self.assertEqual(self.answer(connection), (409, {"error": "pending"}))

    def test_a_trickling_upload_ends_at_the_deadline(self):
        self.external()
        with unittest.mock.patch.object(studio, "UPLOAD_DEADLINE", 1.0):
            connection = self.raw_upload(1000, b"x")
            for _ in range(8):
                time.sleep(0.25)
                try:
                    connection.sendall(b"x")
                except OSError:
                    break
            self.assertEqual(self.answer(connection), (400, {"error": "not-a-backup"}))
        self.assertEqual(list(self.state.glob("tmp*")), [])

    def test_one_upload_at_a_time_and_a_stalled_one_ends(self):
        self.external()
        with unittest.mock.patch.object(studio, "UPLOAD_TIMEOUT", 1.0):
            first = self.raw_upload(1000, b"x" * 10)
            time.sleep(0.2)
            second = self.raw_upload(1000, b"x" * 10)
            self.assertEqual(self.answer(second), (409, {"error": "busy"}))
            self.assertEqual(self.answer(first), (400, {"error": "not-a-backup"}))
        self.assertEqual(list(self.state.glob("tmp*")), [])

    def test_no_second_upload_while_a_move_waits(self):
        self.external()
        self.assertEqual(self.call("/api/homekit/move", data=self.backup(),
                                   content_type="application/gzip")[0], 200)
        self.assertEqual(self.call("/api/homekit/move", data=self.backup(),
                                   content_type="application/gzip"),
                         (409, {"error": "pending"}))


class HomebridgeRouteTests(unittest.TestCase):
    def setUp(self):
        # Light Studio put bridge/ on the import path when it was loaded above.
        from homebridge_pairing import HomebridgePairing

        temp = TemporaryDirectory(prefix="tmp_studio_homebridge_")
        self.addCleanup(temp.cleanup)
        state = Path(temp.name)
        (state / "adapter-token").write_text("a" * 48 + "\n")
        (state / "power-owner-token").write_text("b" * 64 + "\n")
        self.adapter = {"power_owner": {"authority": "homekit", "last_seen": None}}
        letters = iter("7KQ4M2XD" * 8)
        pairing = HomebridgePairing(state, state / "power-owner-token",
                                    "http://172.30.250.3:19880",
                                    forbidden_file=state / "adapter-token",
                                    choice=lambda alphabet: next(letters))
        self.pairing = pairing
        handler = studio.handler_for(state / "adapter-token", state,
                                     live_fetch=lambda: self.adapter,
                                     hosts=("172.30.250.3",), pairing=pairing)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, path, body=None, host="127.0.0.1"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            method="GET" if body is None else "POST",
            headers={"Content-Type": "application/json", "Host": f"{host}:{self.port}"})
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_the_plugin_pairs_through_the_core_address_and_the_key_stays_out_of_status(self):
        status, code = self.call("/api/homebridge/code", {})
        self.assertEqual((status, code["code"]), (200, "7KQ4-M2XD"))
        self.assertEqual(self.call("/api/homebridge/pair", {"code": "WRONG-CODE"},
                                   host="172.30.250.3")[0], 403)
        status, paired = self.call("/api/homebridge/pair", {"code": "7kq4-m2xd"},
                                   host="172.30.250.3")
        self.assertEqual((status, paired), (200, {"version": 1, "token": "b" * 64,
                                                  "endpoint": "http://172.30.250.3:19880"}))
        self.adapter["power_owner"]["last_seen"] = 1234.5
        status, body = self.call("/api/homebridge")
        self.assertEqual((status, body["paired"], body["lastSeen"], body["authority"]),
                         (200, True, 1234.5, "homekit"))
        self.assertNotIn("b" * 64, json.dumps(body))

    def test_no_code_without_the_homekit_authority_or_the_adapter(self):
        self.adapter["power_owner"]["authority"] = "owner"
        self.assertEqual(self.call("/api/homebridge/code", {}),
                         (409, {"accepted": False, "reason": "authority"}))
        self.adapter = None
        self.assertEqual(self.call("/api/homebridge/code", {})[0], 503)

    def test_no_code_outside_the_core_network(self):
        self.pairing.address = None
        self.assertEqual(self.call("/api/homebridge/code", {}),
                         (409, {"accepted": False, "reason": "network"}))

    def test_revoke_writes_a_new_key_and_bad_requests_are_refused(self):
        self.call("/api/homebridge/code", {})
        self.call("/api/homebridge/pair", {"code": "7KQ4-M2XD"})
        status, body = self.call("/api/homebridge/revoke", {})
        self.assertEqual((status, body["paired"]), (200, False))
        self.assertEqual(self.call("/api/homebridge/revoke", {"extra": 1})[0], 400)
        self.assertEqual(self.call("/api/homebridge/pair", {"code": "x", "token": "y"})[0], 400)
        # Another Host (DNS rebinding) is refused like every other write.
        self.assertEqual(self.call("/api/homebridge/code", {}, host="evil.example")[0], 403)


class HueRuntimeStatusTests(unittest.TestCase):
    """A gateway stopped by the Hue runtime guard shows in the live status."""

    def setUp(self):
        temp = TemporaryDirectory(prefix="tmp_studio_hue_runtime_")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / "adapter-token").write_text("a" * 48 + "\n")
        self.adapter = {"version": 1, "connected": True, "mode": "scene",
                        "sync": {"state": "off", "reason": "explicit_stop"}, "lamps": {}}
        handler = studio.handler_for(self.state / "adapter-token", self.state,
                                     live_fetch=lambda: self.adapter, hosts=("127.0.0.1",))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def live(self):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/live",
                                         headers={"Host": f"127.0.0.1:{self.port}"})
        with self.opener.open(request, timeout=5) as response:
            return json.load(response)

    def write(self, text):
        (self.state / "hue-runtime.json").write_text(text)

    def test_a_changed_runtime_replaces_the_live_status(self):
        self.write(json.dumps({"version": 1, "state": "incompatible", "problems": [
            "HueObjects/Light.py:Light._setV1State: parameters changed",
            "HueObjects/Scene.py:Scene.activate: missing"]}))
        (self.state / "hue-runtime.json").rename(self.state / "hold.json")
        normal = self.live()
        (self.state / "hold.json").rename(self.state / "hue-runtime.json")
        # The adapter still runs: its lamps and power stay; only Sync reports the stop.
        self.assertEqual(self.live(), {
            **normal, "sync": {"state": "hue-runtime", "reason": "Light._setV1State"}})

    def test_the_normal_status_returns_after_the_guard_passes(self):
        normal = self.live()
        self.write(json.dumps({"version": 1, "state": "incompatible",
                               "problems": ["HueObjects/Light.py:Light.getV2Api: missing"]}))
        self.assertEqual(self.live()["sync"]["state"], "hue-runtime")
        (self.state / "hue-runtime.json").unlink()
        self.assertEqual(self.live(), normal)

    def test_an_unreadable_or_foreign_record_is_ignored(self):
        normal = self.live()
        self.assertNotEqual(normal["sync"]["state"], "hue-runtime")
        for text in ("{not json", "[" * 100000, json.dumps({"version": 1, "state": "other"}),
                     json.dumps(["incompatible"]),
                     json.dumps({"version": 1, "state": "incompatible", "problems": [7]})):
            with self.subTest(text=text):
                self.write(text)
                self.assertEqual(self.live(), normal)

    def test_a_link_or_an_oversized_record_is_ignored(self):
        normal = self.live()
        record = json.dumps({"version": 1, "state": "incompatible",
                             "problems": ["HueObjects/Light.py:Light.getV2Api: missing"]})
        (self.state / "elsewhere.json").write_text(record)
        (self.state / "hue-runtime.json").symlink_to(self.state / "elsewhere.json")
        self.assertEqual(self.live(), normal)
        (self.state / "hue-runtime.json").unlink()
        self.write(record[:-1] + " " * 70000 + "}")
        self.assertEqual(self.live(), normal)

    def test_a_folder_in_place_of_the_record_leaks_nothing(self):
        normal = self.live()
        (self.state / "hue-runtime.json").mkdir()
        before = len(os.listdir("/dev/fd"))
        for _ in range(20):
            self.assertEqual(self.live(), normal)
        self.assertLess(len(os.listdir("/dev/fd")) - before, 5)
